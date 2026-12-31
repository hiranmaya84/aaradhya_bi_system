"""SQLite database initialization, migrations, snapshot persistence, and audit logging."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.auth import require_permission
from core.data_import import analyze_zip
from core.marg_parser import METHOD_VERSION
from core.migrations import run_migrations
from core.visit_tickets import (
    _advance_recurring_schedule_on_visit,
    _ensure_open_visit_ticket,
    compute_recurring_visit_dates,
    load_visit_tickets,
    update_visit_ticket_outcome,
)


def get_app_paths(app_dir: Path | None = None) -> dict[str, Path]:
    """Resolve application directories and database path, honoring test env overrides."""
    root = app_dir or Path(__file__).resolve().parent.parent
    data_dir = Path(os.environ.get("AARADHYA_DATA_DIR", root / "data"))
    archive_dir = Path(os.environ.get("AARADHYA_ARCHIVE_DIR", root / "snapshots"))
    backup_dir = Path(os.environ.get("AARADHYA_BACKUP_DIR", root / "backups"))
    log_dir = Path(os.environ.get("AARADHYA_LOG_DIR", root / "logs"))
    db_path = Path(os.environ.get("AARADHYA_DB_PATH", data_dir / "aaradhya_intelligence.sqlite"))
    seed_zip = root / "seed" / "MARG-EXPORT021126.zip"
    return {
        "app_dir": root,
        "data_dir": data_dir,
        "archive_dir": archive_dir,
        "backup_dir": backup_dir,
        "log_dir": log_dir,
        "db_path": db_path,
        "seed_zip": seed_zip,
    }


def init_db(
    db_path: Path | str,
    data_dir: Path | str | None = None,
    archive_dir: Path | str | None = None,
    backup_dir: Path | str | None = None,
    *,
    skip_migrations: bool = False,
) -> sqlite3.Connection:
    """Create directories, enable WAL concurrency pragmas, run pending migrations, and return connection."""
    db_file = Path(db_path)
    if data_dir is not None:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
    if archive_dir is not None:
        Path(archive_dir).mkdir(parents=True, exist_ok=True)
    if backup_dir is not None:
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        from core.cloud_sync import restore_db_from_cloud_if_needed

        restore_db_from_cloud_if_needed(db_file)

    con = sqlite3.connect(str(db_file), check_same_thread=False, timeout=30.0)
    try:
        con.execute("PRAGMA busy_timeout=15000")
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    if not skip_migrations:
        run_migrations(con, db_path=db_file, backup_dir=Path(backup_dir) if backup_dir else None)
    return con


def log_audit_event(
    con: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    entity_type: str | None = None,
    entity_id: str | None = None,
    details: dict | None = None,
) -> None:
    """Record an operational or administrative event into audit_log."""
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            datetime.now().isoformat(timespec="seconds"),
            actor,
            action,
            entity_type,
            entity_id,
            json.dumps(details or {}, ensure_ascii=False),
        ),
    )
    con.commit()


def log_import_attempt(
    con: sqlite3.Connection,
    *,
    source_file: str,
    sha256: str | None,
    snapshot_key: str | None,
    status: str,
    error_message: str | None = None,
    validation: dict | list | None = None,
) -> None:
    """Record every snapshot import attempt (success, duplicate, or validation failure)."""
    con.execute(
        """INSERT INTO import_audit(attempted_at, source_file, sha256, snapshot_key, status, error_message, validation_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            datetime.now().isoformat(timespec="seconds"),
            source_file,
            sha256,
            snapshot_key,
            status,
            error_message,
            json.dumps(validation, ensure_ascii=False) if validation is not None else None,
        ),
    )
    con.commit()


def infer_financial_year(date_str: str) -> str:
    """Infer Indian Financial Year label (Apr-Mar, e.g. 'FY25-26') from a YYYY-MM-DD or YYYY-MM string."""
    dt = str(date_str or "").strip()[:10]
    parts = dt.split("-")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        y, m = int(parts[0]), int(parts[1])
        start_y = y if m >= 4 else y - 1
        return f"FY{start_y % 100:02d}-{(start_y + 1) % 100:02d}"
    return ""


def save_snapshot(
    con: sqlite3.Connection,
    archive_dir: Path,
    result: dict,
    filename: str,
    raw_bytes: bytes,
    *,
    acting_user_id: int | None = None,
    financial_year: str | None = None,
    is_historical_fy: bool = False,
) -> tuple[bool, str]:
    """Persist an analysed snapshot transactionally (requires upload_snapshot permission)."""
    acting_user = require_permission(con, acting_user_id, "upload_snapshot")
    key = result["sha256"][:16]
    if con.execute("SELECT 1 FROM snapshots WHERE sha256=?", (result["sha256"],)).fetchone():
        log_import_attempt(
            con,
            source_file=filename,
            sha256=result["sha256"],
            snapshot_key=key,
            status="Rejected (duplicate)",
            error_message="Duplicate SHA-256 ZIP upload rejected.",
            validation=result.get("audit"),
        )
        return False, "This exact ZIP has already been imported (duplicate snapshot)."

    archive_dir.mkdir(parents=True, exist_ok=True)
    archived = archive_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{Path(filename).name}"
    archived.write_bytes(raw_bytes)
    uploaded = datetime.now().isoformat(timespec="seconds")
    snap_status = "Validated with warnings" if result["warnings"] else "Validated"

    fy_label = (financial_year or "").strip() or infer_financial_year(str(result.get("cutoff") or ""))
    hist_flag = 1 if is_historical_fy else 0

    try:
        con.execute(
            "INSERT INTO snapshots(snapshot_key,source_file,sha256,uploaded_at,cutoff_date,period_start,period_end,status,methodology,audit_json,warnings_json,financial_year,is_historical_fy) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                filename,
                result["sha256"],
                uploaded,
                result["cutoff"],
                result["start"],
                result["end"],
                snap_status,
                METHOD_VERSION,
                json.dumps(result["audit"]),
                json.dumps(result["warnings"]),
                fy_label,
                hist_flag,
            ),
        )
        for _, r in result["customers"].iterrows():
            con.execute(
                "INSERT INTO customer_metrics VALUES(?,?,?)", (key, r["code"], r.to_json())
            )
        for _, r in result["monthly"].iterrows():
            con.execute(
                "INSERT INTO monthly_sales VALUES(?,?,?,?,?)",
                (key, r["MONTH"], float(r["sales"]), int(r["invoices"]), int(r["customers"])),
            )
        for r in result["preferences"]:
            con.execute(
                "INSERT INTO product_preferences VALUES(?,?,?)",
                (key, r["code"], json.dumps(r["preferences"], ensure_ascii=False)),
            )
        for _, r in result["invoices"].iterrows():
            con.execute(
                "INSERT INTO invoice_sales VALUES(?,?,?,?,?)",
                (key, r.invoice_key, r.customer_code, r.invoice_date, float(r.final_amount)),
            )

        if "customer_master" in result and not result["customer_master"].empty:
            con.executemany(
                "INSERT OR IGNORE INTO customers(snapshot_key, code, customer_name, city, area, is_unmatched) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        key,
                        str(r.code),
                        str(r.customer_name),
                        str(r.city or ""),
                        str(r.area or ""),
                        int(r.is_unmatched),
                    )
                    for _, r in result["customer_master"].iterrows()
                ],
            )
        if "product_master" in result and not result["product_master"].empty:
            con.executemany(
                "INSERT OR IGNORE INTO products(snapshot_key, code, product_name) VALUES (?, ?, ?)",
                [
                    (key, str(r.code), str(r.product_name))
                    for _, r in result["product_master"].iterrows()
                ],
            )
        if "product_catalog" in result and not result["product_catalog"].empty:
            con.executemany(
                """INSERT OR REPLACE INTO product_commercial_catalog
                   (snapshot_key, product_code, product_name, packing, unit, mrp, rate_ptr,
                    prate, deal_qty, free_qty, half_scheme, gcode, balance_qty, free_balance_qty)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        key,
                        str(r.product_code),
                        str(r.product_name),
                        str(r.packing or ""),
                        str(r.unit or ""),
                        float(r.mrp or 0.0),
                        float(r.rate_ptr or 0.0),
                        float(r.prate or 0.0),
                        float(r.deal_qty or 0.0),
                        float(r.free_qty or 0.0),
                        int(r.half_scheme or 0),
                        str(r.gcode or ""),
                        float(r.balance_qty or 0.0),
                        float(r.free_balance_qty or 0.0),
                    )
                    for _, r in result["product_catalog"].iterrows()
                ],
            )
        if "invoice_lines" in result and not result["invoice_lines"].empty:
            con.executemany(
                "INSERT INTO invoice_lines(snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount, is_unmatched_product) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        key,
                        str(r.invoice_key),
                        str(r.customer_code),
                        str(r.invoice_date),
                        str(r.product_code),
                        str(r.product_name),
                        float(r.line_amount),
                        int(r.is_unmatched_product),
                    )
                    for _, r in result["invoice_lines"].iterrows()
                ],
            )

        con.execute(
            """INSERT INTO import_audit(attempted_at, source_file, sha256, snapshot_key, status, error_message, validation_json)
               VALUES (?, ?, ?, ?, ?, NULL, ?)""",
            (
                uploaded,
                filename,
                result["sha256"],
                key,
                snap_status,
                json.dumps(result["audit"], ensure_ascii=False),
            ),
        )
        con.execute(
            """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                uploaded,
                acting_user["username"],
                "snapshot_imported",
                "snapshot",
                key,
                json.dumps({"source_file": filename, "cutoff": result["cutoff"]}),
            ),
        )
        con.commit()
    except Exception:
        con.rollback()
        if archived.exists():
            archived.unlink()
        raise
    return True, key


def delete_snapshot(
    con: sqlite3.Connection,
    archive_dir: Path,
    snapshot_key: str,
    *,
    delete_archive_zip: bool = False,
    acting_user_id: int | None = None,
) -> tuple[bool, str]:
    """
    Delete a snapshot and its snapshot-scoped derived records inside one transaction.
    Requires delete_snapshot permission. Preserves field_visits and logs deletion to audit_log.
    """
    acting_user = require_permission(con, acting_user_id, "delete_snapshot")
    row = con.execute(
        "SELECT source_file, sha256 FROM snapshots WHERE snapshot_key=?", (snapshot_key,)
    ).fetchone()
    if not row:
        return False, "Snapshot not found."
    source_file, sha256 = row

    try:
        con.execute("UPDATE field_visits SET snapshot_key=NULL WHERE snapshot_key=?", (snapshot_key,))
        con.execute("UPDATE actions SET snapshot_key=NULL WHERE snapshot_key=?", (snapshot_key,))
        con.execute("UPDATE opportunities SET snapshot_key=NULL WHERE snapshot_key=?", (snapshot_key,))
        for tbl in (
            "customer_metrics",
            "monthly_sales",
            "product_preferences",
            "product_metrics",
            "invoice_sales",
            "customers",
            "products",
            "invoice_lines",
        ):
            con.execute(f"DELETE FROM {tbl} WHERE snapshot_key=?", (snapshot_key,))
        con.execute("DELETE FROM snapshots WHERE snapshot_key=?", (snapshot_key,))
        con.execute(
            """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                datetime.now().isoformat(timespec="seconds"),
                acting_user["username"],
                "snapshot_deleted",
                "snapshot",
                snapshot_key,
                json.dumps({"source_file": source_file, "sha256": sha256}),
            ),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    if delete_archive_zip and archive_dir.exists():
        for path in archive_dir.glob("*.zip"):
            try:
                if hashlib.sha256(path.read_bytes()).hexdigest() == sha256:
                    path.unlink()
            except Exception:
                continue

    return True, f"Deleted snapshot {snapshot_key} ({source_file})."


def load_snapshots(con: sqlite3.Connection) -> pd.DataFrame:
    """Return snapshots ordered newest cutoff-date first so historical FY uploads do not displace active FY."""
    return pd.read_sql_query("SELECT * FROM snapshots ORDER BY cutoff_date DESC, uploaded_at DESC", con)


def load_customers(con: sqlite3.Connection, key: str) -> pd.DataFrame:
    """Load calculated customer metrics for a snapshot, overlaid with admin customer_profile_overrides."""
    rows = con.execute(
        "SELECT payload FROM customer_metrics WHERE snapshot_key=?", (key,)
    ).fetchall()
    df = pd.DataFrame([json.loads(x[0]) for x in rows])
    if df.empty or "code" not in df.columns:
        return df

    ov_map: dict[str, dict[str, str]] = {}
    try:
        for r in con.execute(
            """SELECT customer_code, customer_name, area, city, phone, whatsapp_number, email, address, gstin, notes
               FROM customer_profile_overrides"""
        ).fetchall():
            ov_map[str(r[0]).strip()] = {
                "customer_name": str(r[1] or "").strip(),
                "area": str(r[2] or "").strip(),
                "city": str(r[3] or "").strip(),
                "phone": str(r[4] or "").strip(),
                "whatsapp_number": str(r[5] or "").strip(),
                "email": str(r[6] or "").strip(),
                "address": str(r[7] or "").strip(),
                "gstin": str(r[8] or "").strip(),
                "notes": str(r[9] or "").strip(),
            }
    except sqlite3.Error:
        pass

    wa_map: dict[str, str] = {}
    try:
        for cc, wa in con.execute(
            "SELECT customer_code, COALESCE(whatsapp_number, '') FROM customer_assignments"
        ).fetchall():
            if str(wa or "").strip():
                wa_map[str(cc).strip()] = str(wa).strip()
    except sqlite3.Error:
        pass

    for col in ("phone", "whatsapp_number", "email", "address", "gstin", "notes"):
        if col not in df.columns:
            df[col] = ""

    if ov_map or wa_map:
        for idx, row in df.iterrows():
            cc = str(row.get("code") or "").strip()
            ov = ov_map.get(cc)
            if ov:
                for fld in ("customer_name", "area", "city", "phone", "whatsapp_number", "email", "address", "gstin", "notes"):
                    if ov.get(fld):
                        df.at[idx, fld] = ov[fld]
            if not str(df.at[idx, "whatsapp_number"] or "").strip() and cc in wa_map:
                df.at[idx, "whatsapp_number"] = wa_map[cc]
            if not str(df.at[idx, "phone"] or "").strip() and str(df.at[idx, "whatsapp_number"] or "").strip():
                df.at[idx, "phone"] = df.at[idx, "whatsapp_number"]
    return df


def get_customer_override_details(con: sqlite3.Connection, customer_code: str) -> dict[str, str]:
    """Return merged admin-editable customer details for a customer_code."""
    cc = str(customer_code or "").strip()
    out = {
        "customer_name": "",
        "area": "",
        "city": "",
        "phone": "",
        "whatsapp_number": "",
        "email": "",
        "address": "",
        "gstin": "",
        "notes": "",
    }
    try:
        row = con.execute(
            """SELECT customer_name, area, city, phone, whatsapp_number, email, address, gstin, notes
               FROM customer_profile_overrides WHERE customer_code = ?""",
            (cc,),
        ).fetchone()
        if row:
            for k, v in zip(out.keys(), row):
                out[k] = str(v or "").strip()
    except sqlite3.Error:
        pass
    try:
        wa_row = con.execute(
            "SELECT COALESCE(whatsapp_number, ''), COALESCE(territory, '') FROM customer_assignments WHERE customer_code = ?",
            (cc,),
        ).fetchone()
        if wa_row:
            if not out["whatsapp_number"] and str(wa_row[0] or "").strip():
                out["whatsapp_number"] = str(wa_row[0]).strip()
            if not out["phone"] and out["whatsapp_number"]:
                out["phone"] = out["whatsapp_number"]
            if not out["area"] and str(wa_row[1] or "").strip():
                out["area"] = str(wa_row[1]).strip()
    except sqlite3.Error:
        pass
    return out


def save_customer_profile_override(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    customer_code: str,
    customer_name: str = "",
    area: str = "",
    city: str = "",
    phone: str = "",
    whatsapp_number: str = "",
    email: str = "",
    address: str = "",
    gstin: str = "",
    notes: str = "",
    acting_user_id: int | None = None,
) -> None:
    """Persist admin edits to customer details across overrides, customers, customer_metrics, and assignments."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    now = datetime.now().isoformat(timespec="seconds")
    cc = str(customer_code or "").strip()
    cname = str(customer_name or "").strip()
    carea = str(area or "").strip()
    ccity = str(city or "").strip()
    cphone = str(phone or "").strip()
    cwa = str(whatsapp_number or "").strip() or cphone
    cemail = str(email or "").strip()
    caddr = str(address or "").strip()
    cgst = str(gstin or "").strip()
    cnotes = str(notes or "").strip()

    con.execute(
        """INSERT INTO customer_profile_overrides
           (customer_code, customer_name, area, city, phone, whatsapp_number, email, address, gstin, notes, updated_at, updated_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(customer_code) DO UPDATE SET
               customer_name=excluded.customer_name,
               area=excluded.area,
               city=excluded.city,
               phone=excluded.phone,
               whatsapp_number=excluded.whatsapp_number,
               email=excluded.email,
               address=excluded.address,
               gstin=excluded.gstin,
               notes=excluded.notes,
               updated_at=excluded.updated_at,
               updated_by=excluded.updated_by""",
        (cc, cname, carea, ccity, cphone, cwa, cemail, caddr, cgst, cnotes, now, acting_user["username"]),
    )

    if snapshot_key:
        con.execute(
            """UPDATE customers
               SET customer_name = CASE WHEN ? <> '' THEN ? ELSE customer_name END,
                   area = CASE WHEN ? <> '' THEN ? ELSE area END,
                   city = CASE WHEN ? <> '' THEN ? ELSE city END
               WHERE snapshot_key = ? AND code = ?""",
            (cname, cname, carea, carea, ccity, ccity, snapshot_key, cc),
        )
        m_row = con.execute(
            "SELECT payload FROM customer_metrics WHERE snapshot_key = ? AND code = ?",
            (snapshot_key, cc),
        ).fetchone()
        if m_row:
            payload = json.loads(m_row[0])
            if cname:
                payload["customer_name"] = cname
            if carea:
                payload["area"] = carea
            if ccity:
                payload["city"] = ccity
            payload["phone"] = cphone
            payload["whatsapp_number"] = cwa
            payload["email"] = cemail
            payload["address"] = caddr
            payload["gstin"] = cgst
            payload["notes"] = cnotes
            con.execute(
                "UPDATE customer_metrics SET payload = ? WHERE snapshot_key = ? AND code = ?",
                (json.dumps(payload), snapshot_key, cc),
            )

    if cwa or carea or ccity:
        eff_terr = carea or ccity
        con.execute(
            """INSERT INTO customer_assignments (customer_code, assigned_rep, territory, whatsapp_number, updated_at)
               VALUES (?, '', ?, ?, ?)
               ON CONFLICT(customer_code) DO UPDATE SET
                   territory = CASE WHEN excluded.territory <> '' THEN excluded.territory ELSE customer_assignments.territory END,
                   whatsapp_number = CASE WHEN excluded.whatsapp_number <> '' THEN excluded.whatsapp_number ELSE customer_assignments.whatsapp_number END,
                   updated_at = excluded.updated_at""",
            (cc, eff_terr, cwa, now),
        )

    log_audit_event(
        con,
        actor=acting_user["username"],
        action="customer_profile_updated",
        entity_type="customer",
        entity_id=cc,
        details={"snapshot_key": snapshot_key, "customer_name": cname, "area": carea, "city": ccity, "phone": cphone, "whatsapp_number": cwa},
    )
    con.commit()


def load_monthly(con: sqlite3.Connection, key: str) -> pd.DataFrame:
    """Load monthly sales summary for a snapshot."""
    return pd.read_sql_query(
        "SELECT month,sales,invoices,customers FROM monthly_sales WHERE snapshot_key=? ORDER BY month",
        con,
        params=(key,),
    )


def load_all_preferences(
    con: sqlite3.Connection, key: str, name_lookup: dict[str, str]
) -> list[dict]:
    """Flatten all product preference records for a snapshot."""
    all_pref: list[dict] = []
    for pc, payload in con.execute(
        "SELECT code,payload FROM product_preferences WHERE snapshot_key=?", (key,)
    ).fetchall():
        for item in json.loads(payload):
            all_pref.append(
                {"customer_code": pc, "customer_name": name_lookup.get(pc, ""), **item}
            )
    return all_pref


def load_customer_preferences(con: sqlite3.Connection, key: str, code: str) -> pd.DataFrame:
    """Load product preferences for a single customer in a snapshot."""
    raw = con.execute(
        "SELECT payload FROM product_preferences WHERE snapshot_key=? AND code=?", (key, code)
    ).fetchone()
    return pd.DataFrame(json.loads(raw[0])) if raw else pd.DataFrame()


def load_invoices(con: sqlite3.Connection, key: str) -> pd.DataFrame:
    """Load invoice-level sales for a snapshot."""
    return pd.read_sql_query(
        "SELECT customer_code,invoice_date,final_amount,invoice_key FROM invoice_sales WHERE snapshot_key=?",
        con,
        params=(key,),
        parse_dates=["invoice_date"],
    )


def load_invoice_lines(con: sqlite3.Connection, key: str) -> pd.DataFrame:
    """Load matched invoice-line records for a snapshot (unreconciled dis.AMMMOUNT)."""
    return pd.read_sql_query(
        "SELECT invoice_key, customer_code, invoice_date, product_code, product_name, line_amount, is_unmatched_product FROM invoice_lines WHERE snapshot_key=?",
        con,
        params=(key,),
    )


def load_product_master(con: sqlite3.Connection, key: str) -> pd.DataFrame:
    """Load product master merged with approved manual catalog overrides."""
    return pd.read_sql_query(
        """SELECT
               p.code,
               p.product_name,
               COALESCE(NULLIF(o.category, ''), p.category) AS category,
               COALESCE(NULLIF(o.therapeutic_category, ''), p.therapeutic_category) AS therapeutic_category,
               COALESCE(NULLIF(o.brand, ''), p.brand) AS brand,
               COALESCE(NULLIF(o.manufacturer, ''), p.manufacturer) AS manufacturer,
               COALESCE(NULLIF(o.product_form, ''), p.product_form) AS product_form,
               COALESCE(NULLIF(o.strength, ''), p.strength) AS strength,
               COALESCE(NULLIF(o.pack_size, ''), p.pack_size) AS pack_size,
               COALESCE(NULLIF(o.composition, ''), p.composition) AS composition
           FROM products p
           LEFT JOIN product_catalog_overrides o ON o.product_code = p.code
           WHERE p.snapshot_key = ?
           ORDER BY p.product_name, p.code""",
        con,
        params=(key,),
    )


def save_product_master_mapping(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    product_code: str,
    category: str = "",
    therapeutic_category: str = "",
    brand: str = "",
    manufacturer: str = "",
    product_form: str = "",
    strength: str = "",
    pack_size: str = "",
    composition: str = "",
    acting_user_id: int | None = None,
) -> None:
    """Persist approved manual product master metadata (requires manage_field_visits permission)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO product_catalog_overrides
           (product_code, category, therapeutic_category, brand, manufacturer, product_form, strength, pack_size, composition, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(product_code) DO UPDATE SET
               category=excluded.category,
               therapeutic_category=excluded.therapeutic_category,
               brand=excluded.brand,
               manufacturer=excluded.manufacturer,
               product_form=excluded.product_form,
               strength=excluded.strength,
               pack_size=excluded.pack_size,
               composition=excluded.composition,
               updated_at=excluded.updated_at""",
        (
            product_code,
            category.strip(),
            therapeutic_category.strip(),
            brand.strip(),
            manufacturer.strip(),
            product_form.strip(),
            strength.strip(),
            pack_size.strip(),
            composition.strip(),
            now,
        ),
    )
    con.execute(
        """UPDATE products
           SET category=?, therapeutic_category=?, brand=?, manufacturer=?, product_form=?, strength=?, pack_size=?, composition=?
           WHERE snapshot_key=? AND code=?""",
        (
            category.strip(),
            therapeutic_category.strip(),
            brand.strip(),
            manufacturer.strip(),
            product_form.strip(),
            strength.strip(),
            pack_size.strip(),
            composition.strip(),
            snapshot_key,
            product_code,
        ),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            now,
            acting_user["username"],
            "product_master_updated",
            "product",
            product_code,
            json.dumps({"category": category.strip(), "brand": brand.strip()}),
        ),
    )
    con.commit()


def load_snapshot_zip_bytes(
    archive_dir: Path, source_file: str, sha256: str
) -> bytes | None:
    """Locate archived Marg ZIP bytes matching sha256 cleanly."""
    if not archive_dir.exists():
        return None
    for path in sorted(archive_dir.glob("*.zip")):
        try:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() == sha256:
                return raw
        except Exception:
            continue
    return None


def ensure_invoice_detail(
    con: sqlite3.Connection, archive_dir: Path, snapshot_row
) -> int:
    """Ensure invoice_sales rows exist for snapshot_row, rebuilding from archived ZIP if needed."""
    key = snapshot_row.snapshot_key
    count = con.execute(
        "SELECT COUNT(*) FROM invoice_sales WHERE snapshot_key=?", (key,)
    ).fetchone()[0]
    lines_count = con.execute(
        "SELECT COUNT(*) FROM invoice_lines WHERE snapshot_key=?", (key,)
    ).fetchone()[0]
    if count and lines_count:
        return int(count)

    candidates = list(archive_dir.glob("*.zip"))
    for path in candidates:
        try:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != snapshot_row.sha256:
                continue
            result = analyze_zip(raw, path.name)
            if not count:
                for _, r in result["invoices"].iterrows():
                    con.execute(
                        "INSERT OR IGNORE INTO invoice_sales VALUES(?,?,?,?,?)",
                        (key, r.invoice_key, r.customer_code, r.invoice_date, float(r.final_amount)),
                    )
            if not lines_count and "invoice_lines" in result and not result["invoice_lines"].empty:
                con.executemany(
                    "INSERT INTO invoice_lines(snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount, is_unmatched_product) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            key,
                            str(r.invoice_key),
                            str(r.customer_code),
                            str(r.invoice_date),
                            str(r.product_code),
                            str(r.product_name),
                            float(r.line_amount),
                            int(r.is_unmatched_product),
                        )
                        for _, r in result["invoice_lines"].iterrows()
                    ],
                )
            cat_count = con.execute(
                "SELECT COUNT(*) FROM product_commercial_catalog WHERE snapshot_key=?", (key,)
            ).fetchone()[0]
            if not cat_count and "product_catalog" in result and not result["product_catalog"].empty:
                con.executemany(
                    """INSERT OR IGNORE INTO product_commercial_catalog
                       (snapshot_key, product_code, product_name, packing, unit, gcode,
                        rate_ptr, mrp, prate, deal_qty, free_qty, half_scheme, balance_qty, free_balance_qty)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        (
                            key,
                            str(r.product_code),
                            str(r.product_name),
                            str(r.packing),
                            str(r.unit),
                            str(r.gcode),
                            float(r.rate_ptr),
                            float(r.mrp),
                            float(r.prate),
                            float(r.deal_qty),
                            float(r.free_qty),
                            int(r.half_scheme),
                            float(r.balance_qty),
                            float(r.free_balance_qty),
                        )
                        for _, r in result["product_catalog"].iterrows()
                    ],
                )
            con.commit()
            return int(
                con.execute(
                    "SELECT COUNT(*) FROM invoice_sales WHERE snapshot_key=?", (key,)
                ).fetchone()[0]
            )
        except Exception:
            continue
    return int(count)


def ensure_commercial_catalog(
    con: sqlite3.Connection, archive_dir: Path, snapshot_row
) -> int:
    """Ensure product_commercial_catalog rows exist for snapshot_row, rebuilding from archived ZIP if needed."""
    key = str(getattr(snapshot_row, "snapshot_key", None) or snapshot_row["snapshot_key"])
    cnt = int(
        con.execute(
            "SELECT COUNT(*) FROM product_commercial_catalog WHERE snapshot_key=?", (key,)
        ).fetchone()[0]
    )
    if cnt > 0:
        return cnt
    sha = str(getattr(snapshot_row, "sha256", None) or snapshot_row["sha256"])
    raw = load_snapshot_zip_bytes(archive_dir, "", sha)
    if not raw:
        return 0
    try:
        result = analyze_zip(raw, "archived_snapshot.zip")
    except Exception:
        return 0
    cat_df = result.get("product_catalog")
    if cat_df is not None and not cat_df.empty:
        con.executemany(
            """INSERT OR IGNORE INTO product_commercial_catalog
               (snapshot_key, product_code, product_name, packing, unit, gcode,
                rate_ptr, mrp, prate, deal_qty, free_qty, half_scheme, balance_qty, free_balance_qty)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    key,
                    str(r.product_code),
                    str(r.product_name),
                    str(r.packing),
                    str(r.unit),
                    str(r.gcode),
                    float(r.rate_ptr),
                    float(r.mrp),
                    float(r.prate),
                    float(r.deal_qty),
                    float(r.free_qty),
                    int(r.half_scheme),
                    float(r.balance_qty),
                    float(r.free_balance_qty),
                )
                for _, r in cat_df.iterrows()
            ],
        )
        con.commit()
    return int(
        con.execute(
            "SELECT COUNT(*) FROM product_commercial_catalog WHERE snapshot_key=?", (key,)
        ).fetchone()[0]
    )


def load_import_audit(con: sqlite3.Connection) -> pd.DataFrame:
    """Load snapshot import attempts (successes, duplicates, and failures)."""
    return pd.read_sql_query(
        "SELECT id, attempted_at, source_file, snapshot_key, status, error_message, sha256 FROM import_audit ORDER BY id DESC",
        con,
    )


def load_audit_log(con: sqlite3.Connection, limit: int = 100) -> pd.DataFrame:
    """Load recent application audit events."""
    return pd.read_sql_query(
        "SELECT id, event_at, actor, action, entity_type, entity_id, details_json FROM audit_log ORDER BY id DESC LIMIT ?",
        con,
        params=(limit,),
    )


def insert_field_visit(
    con: sqlite3.Connection,
    *,
    visit_date: str,
    representative: str,
    customer_code: str,
    customer_name: str,
    purpose: str,
    status: str,
    outcome: str,
    order_value: float,
    next_followup: str | None,
    notes: str,
    snapshot_key: str,
    territory: str = "",
    priority: str = "Medium",
    checkin_lat: float | None = None,
    checkin_lng: float | None = None,
    checkin_accuracy_m: float | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Insert a manual field visit record (requires manage_field_visits permission)."""
    from core.field_ops_engine import evaluate_checkin_gps

    require_permission(con, acting_user_id, "manage_field_visits")
    dist_m, gps_status = evaluate_checkin_gps(
        con,
        customer_code=customer_code,
        checkin_lat=checkin_lat,
        checkin_lng=checkin_lng,
    )
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO field_visits
           (created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,
            order_value,next_followup,notes,snapshot_key,territory,priority,followup_status,
            checkin_lat,checkin_lng,checkin_accuracy_m,distance_from_store_m,gps_status)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            now,
            visit_date,
            representative,
            customer_code,
            customer_name,
            purpose,
            status,
            outcome,
            float(order_value),
            next_followup,
            notes,
            snapshot_key,
            territory.strip(),
            priority,
            "Open" if next_followup else "None",
            checkin_lat,
            checkin_lng,
            checkin_accuracy_m,
            dist_m,
            gps_status,
        ),
    )
    visit_id = int(cur.lastrowid)
    if next_followup:
        f_status = "Cancelled" if status == "Cancelled" else "Pending"
        con.execute(
            """INSERT INTO visit_followups
               (visit_id, customer_code, customer_name, followup_date, priority, assigned_to,
                status, closure_date, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)""",
            (
                visit_id,
                customer_code,
                customer_name,
                next_followup,
                priority,
                representative,
                f_status,
                notes,
                now,
                now,
            ),
        )
    if status == "Completed":
        _advance_recurring_schedule_on_visit(
            con,
            customer_code=customer_code,
            customer_name=customer_name,
            completed_visit_date=visit_date,
            representative=representative,
            snapshot_key=snapshot_key,
            territory=territory,
        )
    con.commit()
    return visit_id


def update_field_visit(
    con: sqlite3.Connection,
    *,
    visit_id: int,
    status: str,
    outcome: str,
    order_value: float,
    notes: str,
    next_followup: str | None = None,
    checkin_lat: float | None = None,
    checkin_lng: float | None = None,
    checkin_accuracy_m: float | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Update status, outcome, order value, GPS check-in, and notes on an existing field visit."""
    from core.field_ops_engine import evaluate_checkin_gps

    require_permission(con, acting_user_id, "manage_field_visits")
    row = con.execute(
        """SELECT customer_code, customer_name, visit_date, representative, snapshot_key, territory, priority
           FROM field_visits WHERE visit_id=?""",
        (int(visit_id),),
    ).fetchone()
    if not row:
        raise ValueError(f"Visit #{visit_id} not found.")
    ccode, cname, vdate, rep, snap_k, terr, prio = row
    nf_clean = str(next_followup).strip() if next_followup else None
    dist_m, gps_status = evaluate_checkin_gps(
        con,
        customer_code=str(ccode),
        checkin_lat=checkin_lat,
        checkin_lng=checkin_lng,
    )
    con.execute(
        """UPDATE field_visits
           SET status=?, outcome=?, order_value=?, notes=?,
               next_followup=COALESCE(?, next_followup),
               followup_status=CASE WHEN ? IS NOT NULL THEN 'Open' ELSE followup_status END,
               checkin_lat=COALESCE(?, checkin_lat),
               checkin_lng=COALESCE(?, checkin_lng),
               checkin_accuracy_m=COALESCE(?, checkin_accuracy_m),
               distance_from_store_m=CASE WHEN ? IS NOT NULL THEN ? ELSE distance_from_store_m END,
               gps_status=CASE WHEN ? IS NOT NULL THEN ? ELSE gps_status END
           WHERE visit_id=?""",
        (
            status,
            outcome,
            float(order_value),
            notes.strip(),
            nf_clean,
            nf_clean,
            checkin_lat,
            checkin_lng,
            checkin_accuracy_m,
            checkin_lat,
            dist_m,
            checkin_lat,
            gps_status,
            int(visit_id),
        ),
    )
    if nf_clean:
        has_fup = con.execute(
            "SELECT 1 FROM visit_followups WHERE visit_id=? AND followup_date=?",
            (int(visit_id), nf_clean),
        ).fetchone()
        if not has_fup:
            now = datetime.now().isoformat(timespec="seconds")
            con.execute(
                """INSERT INTO visit_followups
                   (visit_id, customer_code, customer_name, followup_date, priority, assigned_to,
                    status, closure_date, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'Pending', NULL, ?, ?, ?)""",
                (int(visit_id), ccode, cname, nf_clean, prio or "Medium", rep, notes.strip(), now, now),
            )
    if status == "Completed":
        _advance_recurring_schedule_on_visit(
            con,
            customer_code=str(ccode),
            customer_name=str(cname),
            completed_visit_date=str(vdate),
            representative=str(rep),
            snapshot_key=str(snap_k or ""),
            territory=str(terr or ""),
        )
    con.commit()


def load_visit_followups(con: sqlite3.Connection) -> pd.DataFrame:
    """Load structured visit follow-ups ordered by status and due date."""
    return pd.read_sql_query(
        "SELECT * FROM visit_followups ORDER BY followup_date ASC, followup_id DESC", con
    )


def update_visit_followup(
    con: sqlite3.Connection,
    *,
    followup_id: int,
    status: str,
    assigned_to: str,
    followup_date: str,
    priority: str,
    notes: str,
    closure_date: str | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Update a visit follow-up record (requires manage_field_visits permission)."""
    require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    closed_val = (
        closure_date or now[:10] if status in ("Completed", "Cancelled") else None
    )
    row = con.execute(
        "SELECT visit_id FROM visit_followups WHERE followup_id=?", (int(followup_id),)
    ).fetchone()
    if not row:
        raise ValueError(f"Follow-up #{followup_id} not found.")
    visit_id = int(row[0])

    con.execute(
        """UPDATE visit_followups
           SET status=?, assigned_to=?, followup_date=?, priority=?, notes=?, closure_date=?, updated_at=?
           WHERE followup_id=?""",
        (
            status,
            assigned_to.strip(),
            followup_date,
            priority,
            notes.strip(),
            closed_val,
            now,
            int(followup_id),
        ),
    )
    con.execute(
        """UPDATE field_visits
           SET followup_status=?, followup_closed_at=?
           WHERE visit_id=?""",
        (status, closed_val, visit_id),
    )
    con.commit()


PARTY_ASSIGNMENT_STATUSES = (
    "Pending",
    "In Progress",
    "Contacted",
    "Order Received",
    "Payment Promised",
    "Completed",
    "Deferred",
)


def save_customer_assignment(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    assigned_rep: str,
    territory: str,
    assignment_status: str | None = None,
    assignment_notes: str | None = None,
    first_visit_date: str | None = None,
    visit_gap_days: int | None = None,
    whatsapp_number: str | None = None,
    customer_name: str = "",
    snapshot_key: str = "",
    schedule_count: int = 6,
    acting_user_id: int | None = None,
) -> list[str]:
    """Assign a store/party to an executive, optionally auto-calculating & scheduling recurring visits."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    if assignment_status is not None and assignment_status not in PARTY_ASSIGNMENT_STATUSES:
        raise ValueError(f"Unsupported party assignment status: {assignment_status}")
    now = datetime.now().isoformat(timespec="seconds")
    rep_clean = assigned_rep.strip()
    terr_clean = territory.strip()
    eff_status = assignment_status or "Pending"
    eff_notes = assignment_notes.strip() if assignment_notes is not None else ""
    actor = str(acting_user["username"])
    fvd_clean = str(first_visit_date).strip()[:10] if first_visit_date else None
    gap_val = max(0, int(visit_gap_days or 0)) if visit_gap_days is not None else None
    wa_clean = whatsapp_number.strip() if whatsapp_number is not None else None

    scheduled_dates: list[str] = []
    next_vd: str | None = None
    if fvd_clean:
        eff_gap = gap_val if gap_val is not None else 0
        scheduled_dates = compute_recurring_visit_dates(fvd_clean, eff_gap, count=schedule_count)
        today_iso = date.today().isoformat()
        next_vd = next((d for d in scheduled_dates if d >= today_iso), scheduled_dates[0] if scheduled_dates else fvd_clean)

    con.execute(
        """INSERT INTO customer_assignments
               (customer_code, assigned_rep, territory, updated_at,
                assignment_status, assignment_notes, status_updated_at, status_updated_by,
                first_visit_date, visit_gap_days, next_visit_date, whatsapp_number)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(customer_code) DO UPDATE SET
               assigned_rep=excluded.assigned_rep,
               territory=excluded.territory,
               updated_at=excluded.updated_at,
               assignment_status=CASE
                   WHEN ? IS NOT NULL THEN excluded.assignment_status
                   WHEN LOWER(TRIM(customer_assignments.assigned_rep)) != LOWER(TRIM(excluded.assigned_rep)) THEN 'Pending'
                   ELSE customer_assignments.assignment_status
               END,
               assignment_notes=CASE
                   WHEN ? IS NOT NULL THEN excluded.assignment_notes
                   ELSE customer_assignments.assignment_notes
               END,
               status_updated_at=CASE
                   WHEN ? IS NOT NULL OR LOWER(TRIM(customer_assignments.assigned_rep)) != LOWER(TRIM(excluded.assigned_rep))
                       THEN excluded.status_updated_at
                   ELSE customer_assignments.status_updated_at
               END,
               status_updated_by=CASE
                   WHEN ? IS NOT NULL OR LOWER(TRIM(customer_assignments.assigned_rep)) != LOWER(TRIM(excluded.assigned_rep))
                       THEN excluded.status_updated_by
                   ELSE customer_assignments.status_updated_by
               END,
               first_visit_date=COALESCE(?, customer_assignments.first_visit_date),
               visit_gap_days=COALESCE(?, customer_assignments.visit_gap_days),
               next_visit_date=COALESCE(?, customer_assignments.next_visit_date),
               whatsapp_number=COALESCE(?, customer_assignments.whatsapp_number)""",
        (
            customer_code,
            rep_clean,
            terr_clean,
            now,
            eff_status,
            eff_notes,
            now,
            actor,
            fvd_clean,
            gap_val if gap_val is not None else 0,
            next_vd,
            wa_clean or "",
            assignment_status,
            assignment_notes,
            assignment_status,
            assignment_status,
            fvd_clean,
            gap_val,
            next_vd,
            wa_clean,
        ),
    )

    if scheduled_dates and rep_clean:
        cname = customer_name.strip()
        if not cname:
            crow = con.execute(
                "SELECT customer_name FROM customers WHERE code=? ORDER BY rowid DESC LIMIT 1",
                (customer_code,),
            ).fetchone()
            cname = str(crow[0]) if crow else customer_code
        eff_gap = gap_val if gap_val is not None else 0
        # Replace future unvisited AutoBeat schedule rows for this party so rescheduling stays clean
        con.execute(
            """DELETE FROM field_visits
               WHERE UPPER(TRIM(customer_code)) = UPPER(?)
                 AND schedule_source = 'AutoBeat'
                 AND status = 'Planned'
                 AND visit_date >= ?""",
            (customer_code.strip(), fvd_clean),
        )
        first_visit_id: int | None = None
        for idx, sd in enumerate(scheduled_dates):
            vrow = con.execute(
                """SELECT visit_id FROM field_visits
                   WHERE UPPER(TRIM(customer_code)) = UPPER(?) AND visit_date = ? AND status != 'Cancelled'""",
                (customer_code.strip(), sd),
            ).fetchone()
            if vrow:
                vid_here = int(vrow[0])
            else:
                cur_v = con.execute(
                    """INSERT INTO field_visits
                       (created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,
                        order_value,next_followup,notes,snapshot_key,territory,priority,followup_status,schedule_source)
                       VALUES(?,?,?,?,?,?,?,?,0,NULL,?,?,?, 'Medium', 'None', 'AutoBeat')""",
                    (
                        now,
                        sd,
                        rep_clean,
                        customer_code.strip(),
                        cname,
                        "Routine relationship visit",
                        "Planned",
                        "Pending",
                        f"Auto-scheduled beat (every {eff_gap}d)" if eff_gap > 0 else "Assigned store visit date",
                        snapshot_key or "",
                        terr_clean,
                    ),
                )
                vid_here = int(cur_v.lastrowid)
            if idx == 0:
                first_visit_id = vid_here

        # Cancel stale unvisited open tickets for future dates when rescheduling, then create primary active Visit Ticket
        con.execute(
            """UPDATE visit_tickets
               SET status='Cancelled', updated_at=?, updated_by=?
               WHERE UPPER(TRIM(customer_code)) = UPPER(?) AND status = 'Open' AND scheduled_date != ?""",
            (now, actor, customer_code.strip(), scheduled_dates[0]),
        )
        _ensure_open_visit_ticket(
            con,
            customer_code=customer_code.strip(),
            customer_name=cname,
            associate_name=rep_clean,
            territory=terr_clean,
            scheduled_date=scheduled_dates[0],
            gap_days=eff_gap,
            visit_id=first_visit_id,
        )

    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'customer_assigned', 'customer_assignment', ?, ?)""",
        (
            now,
            actor,
            customer_code,
            json.dumps(
                {
                    "assigned_rep": rep_clean,
                    "territory": terr_clean,
                    "assignment_status": eff_status,
                    "first_visit_date": fvd_clean,
                    "visit_gap_days": gap_val,
                    "scheduled_visits": len(scheduled_dates),
                }
            ),
        ),
    )
    con.commit()
    return scheduled_dates


def update_customer_assignment_status(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    status: str,
    notes: str = "",
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> None:
    """Update an executive's status and remark for an assigned party."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    if status not in PARTY_ASSIGNMENT_STATUSES:
        raise ValueError(f"Unsupported party assignment status: {status}")
    ccode = customer_code.strip()
    if not ccode:
        raise ValueError("customer_code is required.")

    row = con.execute(
        "SELECT customer_code, assigned_rep, assignment_status FROM customer_assignments WHERE UPPER(TRIM(customer_code)) = UPPER(?)",
        (ccode,),
    ).fetchone()
    if not row:
        raise ValueError(f"Party '{ccode}' is not currently assigned to an executive.")

    stored_code = str(row[0])
    assigned_rep = str(row[1] or "").strip()
    old_status = str(row[2] or "Pending")

    if acting_user["role"] == "Sales Representative":
        identities = {
            str(acting_user.get("username", "")).strip().lower(),
            str(acting_user.get("display_name", "")).strip().lower(),
        } - {""}
        if assigned_rep.lower() not in identities:
            raise PermissionError(
                f"Party '{stored_code}' is assigned to '{assigned_rep or 'Unassigned'}', not to your account."
            )

    now = datetime.now().isoformat(timespec="seconds")
    eff_actor = actor or str(acting_user["username"])
    notes_clean = notes.strip()
    con.execute(
        """UPDATE customer_assignments
           SET assignment_status=?, assignment_notes=?, status_updated_at=?, status_updated_by=?
           WHERE customer_code=?""",
        (status, notes_clean, now, eff_actor, stored_code),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'party_assignment_status_updated', 'customer_assignment', ?, ?)""",
        (
            now,
            eff_actor,
            stored_code,
            json.dumps(
                {
                    "old_status": old_status,
                    "new_status": status,
                    "assigned_rep": assigned_rep,
                    "notes": notes_clean,
                }
            ),
        ),
    )
    con.commit()


def load_customer_assignments(con: sqlite3.Connection) -> pd.DataFrame:
    """Load customer-to-representative/territory assignments and executive status."""
    return pd.read_sql_query("SELECT * FROM customer_assignments", con)


def load_field_visits(con: sqlite3.Connection, completed_only: bool = False) -> pd.DataFrame:
    """Load field visit records."""
    if completed_only:
        return pd.read_sql_query(
            "SELECT * FROM field_visits WHERE status='Completed' ORDER BY visit_date,visit_id",
            con,
        )
    return pd.read_sql_query(
        "SELECT * FROM field_visits ORDER BY visit_date DESC, visit_id DESC", con
    )
