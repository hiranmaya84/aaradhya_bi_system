"""SQLite database initialization, migrations, snapshot persistence, and audit logging."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

from core.auth import require_permission
from core.data_import import analyze_zip
from core.marg_parser import METHOD_VERSION
from core.migrations import run_migrations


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
) -> sqlite3.Connection:
    """Create directories, run pending SQLite schema migrations, and return connection."""
    db_file = Path(db_path)
    if data_dir is not None:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
    if archive_dir is not None:
        Path(archive_dir).mkdir(parents=True, exist_ok=True)
    if backup_dir is not None:
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
    db_file.parent.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(str(db_file), check_same_thread=False, timeout=30.0)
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


def save_snapshot(
    con: sqlite3.Connection,
    archive_dir: Path,
    result: dict,
    filename: str,
    raw_bytes: bytes,
    *,
    acting_user_id: int | None = None,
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

    try:
        con.execute(
            "INSERT INTO snapshots(snapshot_key,source_file,sha256,uploaded_at,cutoff_date,period_start,period_end,status,methodology,audit_json,warnings_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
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
    """Return snapshots ordered newest-first."""
    return pd.read_sql_query("SELECT * FROM snapshots ORDER BY uploaded_at DESC", con)


def load_customers(con: sqlite3.Connection, key: str) -> pd.DataFrame:
    """Load calculated customer metrics for a snapshot."""
    rows = con.execute(
        "SELECT payload FROM customer_metrics WHERE snapshot_key=?", (key,)
    ).fetchall()
    return pd.DataFrame([json.loads(x[0]) for x in rows])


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
               COALESCE(NULLIF(o.pack_size, ''), p.pack_size) AS pack_size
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
    acting_user_id: int | None = None,
) -> None:
    """Persist approved manual product master metadata (requires manage_field_visits permission)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO product_catalog_overrides
           (product_code, category, therapeutic_category, brand, manufacturer, product_form, strength, pack_size, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(product_code) DO UPDATE SET
               category=excluded.category,
               therapeutic_category=excluded.therapeutic_category,
               brand=excluded.brand,
               manufacturer=excluded.manufacturer,
               product_form=excluded.product_form,
               strength=excluded.strength,
               pack_size=excluded.pack_size,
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
            now,
        ),
    )
    con.execute(
        """UPDATE products
           SET category=?, therapeutic_category=?, brand=?, manufacturer=?, product_form=?, strength=?, pack_size=?
           WHERE snapshot_key=? AND code=?""",
        (
            category.strip(),
            therapeutic_category.strip(),
            brand.strip(),
            manufacturer.strip(),
            product_form.strip(),
            strength.strip(),
            pack_size.strip(),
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
            con.commit()
            return int(
                con.execute(
                    "SELECT COUNT(*) FROM invoice_sales WHERE snapshot_key=?", (key,)
                ).fetchone()[0]
            )
        except Exception:
            continue
    return int(count)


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
    acting_user_id: int | None = None,
) -> int:
    """Insert a manual field visit record (requires manage_field_visits permission)."""
    require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO field_visits
           (created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,order_value,next_followup,notes,snapshot_key,territory,priority,followup_status)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
    acting_user_id: int | None = None,
) -> None:
    """Update status, outcome, order value, and notes on an existing field visit."""
    require_permission(con, acting_user_id, "manage_field_visits")
    con.execute(
        """UPDATE field_visits
           SET status=?, outcome=?, order_value=?, notes=?
           WHERE visit_id=?""",
        (status, outcome, float(order_value), notes.strip(), int(visit_id)),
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


def save_customer_assignment(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    assigned_rep: str,
    territory: str,
    acting_user_id: int | None = None,
) -> None:
    """Assign a customer to a sales representative and territory."""
    require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO customer_assignments(customer_code, assigned_rep, territory, updated_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(customer_code) DO UPDATE SET
               assigned_rep=excluded.assigned_rep,
               territory=excluded.territory,
               updated_at=excluded.updated_at""",
        (customer_code, assigned_rep.strip(), territory.strip(), now),
    )
    con.commit()


def load_customer_assignments(con: sqlite3.Connection) -> pd.DataFrame:
    """Load customer-to-representative/territory assignments."""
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
