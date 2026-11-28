"""Marg ERP9 Outstanding / Ledger CSV reconciliation and receivables ageing support."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import datetime

import pandas as pd

from core.auth import require_permission
from core.database import log_audit_event
from core.marg_parser import EXCLUDED, norm, num, parse_dates

_CODE_COLS = ("CODEP", "ORDNO", "CUSTOMER_CODE", "AC_CODE", "PARTY_CODE", "CODE")
_NAME_COLS = ("PARNAM", "CUSTOMER_NAME", "PARTY_NAME", "CUSTOMER", "NAME")
_BAL_COLS = ("OUTSTANDING", "BALANCE", "NET_BAL", "CLOSING", "PENDING", "AMOUNT", "FINAL")
_DATE_COLS = ("BILL_DATE", "DUE_DATE", "DATE", "VDT")


def _extract_ledger_csv(raw_bytes: bytes, filename: str) -> tuple[pd.DataFrame, str]:
    """Read a Marg Outstanding/Ledger CSV directly or from inside a ZIP bundle."""
    digest = hashlib.sha256(raw_bytes).hexdigest()
    if zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise ValueError(f"Corrupt ledger ZIP entry: {bad}")
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            preferred = [
                n
                for n in csv_names
                if any(tok in n.lower() for tok in ("outstanding", "ledger", "ageing", "aging", "receiv", "bill_os", "os"))
            ]
            target = preferred[0] if preferred else (csv_names[0] if csv_names else None)
            if not target:
                raise ValueError("ZIP file does not contain a ledger/outstanding CSV table.")
            csv_bytes = zf.read(target)
    else:
        csv_bytes = raw_bytes

    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            df = pd.read_csv(io.BytesIO(csv_bytes), encoding=enc, dtype=str)
            df.columns = [str(c).strip().upper() for c in df.columns]
            return df, digest
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Unable to decode ledger file '{filename}' with supported CSV encodings.")


def _pick_column(cols: list[str], candidates: tuple[str, ...]) -> str | None:
    col_set = set(cols)
    for cand in candidates:
        if cand in col_set:
            return cand
    return None


def parse_and_reconcile_ledger(
    raw_bytes: bytes,
    filename: str,
    *,
    as_of_date: str,
    snapshot_key: str | None = None,
    cust_df: pd.DataFrame | None = None,
) -> dict:
    """
    Parse an official Marg Outstanding/Ledger CSV (or ZIP), exclude AKYK, bucket ageing
    relative to as_of_date, and reconcile against snapshot customer sales.
    """
    df, digest = _extract_ledger_csv(raw_bytes, filename)
    if df.empty:
        raise ValueError("Ledger file contains no rows.")

    code_col = _pick_column(list(df.columns), _CODE_COLS)
    bal_col = _pick_column(list(df.columns), _BAL_COLS)
    if not code_col or not bal_col:
        raise ValueError(
            f"Ledger file requires customer code ({_CODE_COLS}) and balance ({_BAL_COLS}) columns; found {list(df.columns)}."
        )
    name_col = _pick_column(list(df.columns), _NAME_COLS)
    date_col = _pick_column(list(df.columns), _DATE_COLS)

    work = pd.DataFrame()
    work["customer_code"] = norm(df[code_col])
    work = work[work["customer_code"].ne("") & (~work["customer_code"].isin(EXCLUDED))].copy()
    if work.empty:
        raise ValueError("No valid non-excluded customer ledger records found.")

    if name_col:
        work["customer_name"] = norm(df.loc[work.index, name_col])
    else:
        work["customer_name"] = ""
    work["balance"] = num(df.loc[work.index, bal_col])

    # Pre-bucketed columns supported if present alongside summary export
    pre_b0 = _pick_column(list(df.columns), ("0_30", "B_0_30", "AGE_0_30"))
    pre_b31 = _pick_column(list(df.columns), ("31_60", "B_31_60", "AGE_31_60"))
    pre_b61 = _pick_column(list(df.columns), ("61_90", "B_61_90", "AGE_61_90"))
    pre_b90 = _pick_column(list(df.columns), ("90_PLUS", "B_90_PLUS", "AGE_90_PLUS"))
    has_prebuckets = all([pre_b0, pre_b31, pre_b61, pre_b90])

    as_of_ts = pd.Timestamp(as_of_date).normalize()
    if date_col:
        work["bill_dt"] = parse_dates(df.loc[work.index, date_col])
        work["age_days"] = (
            (as_of_ts - work["bill_dt"]).dt.days.clip(lower=0).fillna(0).astype(int)
        )
        ageing_mode = "Bill-wise"
    elif has_prebuckets:
        work["b0"] = num(df.loc[work.index, pre_b0])
        work["b31"] = num(df.loc[work.index, pre_b31])
        work["b61"] = num(df.loc[work.index, pre_b61])
        work["b90"] = num(df.loc[work.index, pre_b90])
        work["bill_dt"] = pd.NaT
        work["age_days"] = 0
        ageing_mode = "Pre-bucketed summary"
    else:
        work["bill_dt"] = pd.NaT
        work["age_days"] = 0
        ageing_mode = "Customer summary (no bill dates)"

    if not has_prebuckets:
        bal = work["balance"]
        age = work["age_days"]
        work["b0"] = bal.where(age <= 30, 0.0)
        work["b31"] = bal.where((age >= 31) & (age <= 60), 0.0)
        work["b61"] = bal.where((age >= 61) & (age <= 90), 0.0)
        work["b90"] = bal.where(age > 90, 0.0)

    cust_sales_map: dict[str, tuple[str, float]] = {}
    if cust_df is not None and not cust_df.empty:
        for _, cr in cust_df.iterrows():
            cust_sales_map[str(cr["code"])] = (
                str(cr.get("customer_name", "") or ""),
                float(cr.get("total_sales", 0.0) or 0.0),
            )

    rec_rows: list[dict] = []
    for ccode, grp in work.groupby("customer_code"):
        out_amt = round(float(grp["balance"].sum()), 2)
        b0 = round(float(grp["b0"].sum()), 2)
        b31 = round(float(grp["b31"].sum()), 2)
        b61 = round(float(grp["b61"].sum()), 2)
        b90 = round(float(grp["b90"].sum()), 2)
        valid_dts = grp["bill_dt"].dropna()
        oldest_str = valid_dts.min().strftime("%Y-%m-%d") if not valid_dts.empty else None
        max_age = int(grp["age_days"].max()) if not valid_dts.empty else (
            91 if b90 > 0 else (61 if b61 > 0 else (31 if b31 > 0 else 0))
        )

        snap_info = cust_sales_map.get(ccode)
        raw_name = next((n for n in grp["customer_name"].tolist() if str(n).strip()), "")
        if snap_info is not None:
            cname = raw_name or snap_info[0] or ccode
            snap_sales = snap_info[1]
            rec_status = "Matched" if snap_sales > 0 else "Zero snapshot sales"
            exp_pct = round(out_amt / snap_sales * 100.0, 1) if snap_sales > 0 else None
        else:
            cname = raw_name or ccode
            snap_sales = 0.0
            rec_status = "Unmatched in sales snapshot"
            exp_pct = None

        if out_amt <= 0:
            band = "Settled / Credit"
        elif b90 > 0:
            band = "Critical overdue (90+d)"
        elif b61 > 0:
            band = "Elevated overdue (61-90d)"
        elif b31 > 0:
            band = "Watchlist (31-60d)"
        else:
            band = "Current (0-30d)"

        rec_rows.append(
            {
                "customer_code": ccode,
                "customer_name": cname,
                "outstanding_amount": out_amt,
                "bucket_0_30": b0,
                "bucket_31_60": b31,
                "bucket_61_90": b61,
                "bucket_90_plus": b90,
                "oldest_bill_date": oldest_str,
                "max_overdue_days": max_age,
                "snapshot_sales": round(snap_sales, 2),
                "exposure_to_sales_pct": exp_pct,
                "reconciliation_status": rec_status,
                "credit_risk_band": band,
            }
        )

    rec_df = pd.DataFrame(rec_rows).sort_values("outstanding_amount", ascending=False).reset_index(drop=True)
    matched_cnt = int((rec_df["reconciliation_status"] == "Matched").sum())
    reconciled_pct = round(matched_cnt / max(len(rec_df), 1) * 100.0, 1)
    total_out = round(float(rec_df["outstanding_amount"].sum()), 2)
    overdue_amt = round(float((rec_df["bucket_31_60"] + rec_df["bucket_61_90"] + rec_df["bucket_90_plus"]).sum()), 2)

    return {
        "source_file": filename,
        "sha256": digest,
        "as_of_date": as_of_ts.strftime("%Y-%m-%d"),
        "snapshot_key": snapshot_key,
        "customer_count": int(len(rec_df)),
        "total_outstanding": total_out,
        "overdue_amount": overdue_amt,
        "reconciled_pct": reconciled_pct,
        "ageing_mode": ageing_mode,
        "audit": {
            "rows_parsed": int(len(work)),
            "matched_customers": matched_cnt,
            "unmatched_customers": int((rec_df["reconciliation_status"] == "Unmatched in sales snapshot").sum()),
            "ageing_mode": ageing_mode,
        },
        "receivables": rec_df,
    }


def save_ledger_reconciliation(
    con: sqlite3.Connection,
    reconciled: dict,
    *,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Persist a verified Marg Outstanding/Ledger reconciliation import."""
    acting_user = require_permission(con, acting_user_id, "upload_snapshot")
    eff_actor = (actor or acting_user["username"]).strip()

    dup = con.execute(
        "SELECT ledger_id FROM ledger_imports WHERE sha256=? AND as_of_date=?",
        (reconciled["sha256"], reconciled["as_of_date"]),
    ).fetchone()
    if dup is not None:
        raise ValueError(
            f"Exact duplicate ledger import already recorded for as-of date {reconciled['as_of_date']}."
        )

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO ledger_imports
           (imported_at, imported_by, source_file, sha256, as_of_date, snapshot_key,
            customer_count, total_outstanding, overdue_amount, reconciled_pct, status, audit_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Reconciled', ?)""",
        (
            now,
            eff_actor,
            reconciled["source_file"],
            reconciled["sha256"],
            reconciled["as_of_date"],
            reconciled.get("snapshot_key"),
            int(reconciled["customer_count"]),
            float(reconciled["total_outstanding"]),
            float(reconciled["overdue_amount"]),
            float(reconciled["reconciled_pct"]),
            json.dumps(reconciled["audit"]),
        ),
    )
    ledger_id = int(cur.lastrowid)

    rec_df: pd.DataFrame = reconciled["receivables"]
    if not rec_df.empty:
        con.executemany(
            """INSERT INTO customer_receivables
               (ledger_id, customer_code, customer_name, outstanding_amount,
                bucket_0_30, bucket_31_60, bucket_61_90, bucket_90_plus,
                oldest_bill_date, max_overdue_days, snapshot_sales,
                exposure_to_sales_pct, reconciliation_status, credit_risk_band)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    ledger_id,
                    r["customer_code"],
                    r["customer_name"],
                    float(r["outstanding_amount"]),
                    float(r["bucket_0_30"]),
                    float(r["bucket_31_60"]),
                    float(r["bucket_61_90"]),
                    float(r["bucket_90_plus"]),
                    r["oldest_bill_date"],
                    int(r["max_overdue_days"]),
                    float(r["snapshot_sales"]),
                    float(r["exposure_to_sales_pct"]) if r["exposure_to_sales_pct"] is not None else None,
                    r["reconciliation_status"],
                    r["credit_risk_band"],
                )
                for _, r in rec_df.iterrows()
            ],
        )

    log_audit_event(
        con,
        actor=eff_actor,
        action="ledger_imported",
        entity_type="ledger_import",
        entity_id=str(ledger_id),
        details={
            "source_file": reconciled["source_file"],
            "as_of_date": reconciled["as_of_date"],
            "total_outstanding": float(reconciled["total_outstanding"]),
            "reconciled_pct": float(reconciled["reconciled_pct"]),
        },
    )
    con.commit()
    return ledger_id


def load_ledger_imports(con: sqlite3.Connection) -> pd.DataFrame:
    """Load persisted ledger reconciliation imports newest first."""
    return pd.read_sql_query(
        """SELECT ledger_id, imported_at, imported_by, source_file, as_of_date,
                  snapshot_key, customer_count, total_outstanding, overdue_amount,
                  reconciled_pct, status, sha256
           FROM ledger_imports
           ORDER BY as_of_date DESC, ledger_id DESC""",
        con,
    )


def load_customer_receivables(
    con: sqlite3.Connection, ledger_id: int | None = None
) -> pd.DataFrame:
    """Load reconciled customer receivables for a given ledger_id or latest import."""
    if ledger_id is None:
        row = con.execute(
            "SELECT ledger_id FROM ledger_imports ORDER BY as_of_date DESC, ledger_id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return pd.DataFrame()
        ledger_id = int(row[0])
    return pd.read_sql_query(
        """SELECT customer_code, customer_name, outstanding_amount, bucket_0_30,
                  bucket_31_60, bucket_61_90, bucket_90_plus, oldest_bill_date,
                  max_overdue_days, snapshot_sales, exposure_to_sales_pct,
                  reconciliation_status, credit_risk_band
           FROM customer_receivables
           WHERE ledger_id = ?
           ORDER BY outstanding_amount DESC""",
        con,
        params=(int(ledger_id),),
    )


def delete_ledger_import(
    con: sqlite3.Connection,
    ledger_id: int,
    *,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Delete a ledger reconciliation batch (Administrator only)."""
    acting_user = require_permission(con, acting_user_id, "delete_snapshot")
    eff_actor = (actor or acting_user["username"]).strip()
    con.execute("DELETE FROM ledger_imports WHERE ledger_id=?", (int(ledger_id),))
    log_audit_event(
        con,
        actor=eff_actor,
        action="ledger_deleted",
        entity_type="ledger_import",
        entity_id=str(ledger_id),
    )
    con.commit()
