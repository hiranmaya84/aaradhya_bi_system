"""Phase 1 Data Governance, Validation Framework, Confidence Scoring, Unit Conversions, and Calculation Audit."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from core.auth import require_permission
from core.marg_parser import norm, parse_dates
from core.marg_schema_map import SCHEMA_MAPPING_VERSION, discover_marg_zip_schema

DATA_QUALITY_CALC_VERSION = "1.9.0"

UNIT_CASE_EQUIVALENTS: dict[str, str] = {
    "PCS": "PCS",
    "PC": "PCS",
    "1PC": "PCS",
    "PCSS": "PCS",
    "STRP": "STRIP",
    "STR": "STRIP",
    "STRIP": "STRIP",
    "BOTT": "BOTTLE",
    "BOT": "BOTTLE",
    "BOX": "BOX",
    "TAB": "TABLET",
    "VIAL": "VIAL",
    "INJ": "INJECTION",
    "TUBE": "TUBE",
    "UNIT": "UNIT",
    "CASE": "CASE",
}


def classify_confidence_band(quality_pct: float, cfg: dict | None = None) -> str:
    """Map a 0-100 quality score to Section 5.2 confidence bands."""
    dq_cfg = (cfg or {}).get("data_quality", {})
    high_min = float(dq_cfg.get("high_confidence_min", 95.0))
    rev_min = float(dq_cfg.get("review_confidence_min", 80.0))
    if quality_pct >= high_min:
        return "High confidence"
    if quality_pct >= rev_min:
        return "Review recommended"
    return "Restricted"


def normalize_unit_label(raw_unit: object) -> str:
    """Normalize exact formatting variations (e.g. PCS / Pcs -> PCS) without fabricating conversions."""
    if raw_unit is None or pd.isna(raw_unit):
        return ""
    u = str(raw_unit).strip().upper()
    return UNIT_CASE_EQUIVALENTS.get(u, u)


def upsert_product_unit_conversion(
    con: sqlite3.Connection,
    *,
    product_code: str,
    source_unit: str,
    target_unit: str,
    multiplier: float,
    valid_from: str,
    valid_to: str | None = None,
    status: str = "Active",
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> int:
    """Save an approved product unit conversion rule (requires change_thresholds permission)."""
    acting_user = require_permission(con, acting_user_id, "change_thresholds")
    pcode = str(product_code).strip().upper()
    su = normalize_unit_label(source_unit)
    tu = normalize_unit_label(target_unit)
    if not pcode or not su or not tu:
        raise ValueError("Product code, source unit, and target unit are required.")
    if su == tu:
        raise ValueError("Source unit and target unit must differ.")
    mult = float(multiplier)
    if mult <= 0:
        raise ValueError("Conversion multiplier must be strictly positive.")
    if status not in ("Active", "Inactive"):
        raise ValueError("Status must be Active or Inactive.")

    now = datetime.now().isoformat(timespec="seconds")
    approver = actor or acting_user["username"]
    con.execute(
        """INSERT INTO product_unit_conversions
           (product_code, source_unit, target_unit, multiplier, valid_from, valid_to, approved_by, status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(product_code, source_unit, target_unit, valid_from)
           DO UPDATE SET multiplier=excluded.multiplier,
                         valid_to=excluded.valid_to,
                         approved_by=excluded.approved_by,
                         status=excluded.status,
                         updated_at=excluded.updated_at""",
        (pcode, su, tu, mult, valid_from.strip(), valid_to.strip() if valid_to else None, approver, status, now, now),
    )
    row = con.execute(
        """SELECT conversion_id FROM product_unit_conversions
           WHERE product_code=? AND source_unit=? AND target_unit=? AND valid_from=?""",
        (pcode, su, tu, valid_from.strip()),
    ).fetchone()
    cid = int(row[0])
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'unit_conversion_saved', 'product_unit_conversion', ?, ?)""",
        (now, approver, str(cid), json.dumps({"product_code": pcode, "source_unit": su, "target_unit": tu, "multiplier": mult, "status": status})),
    )
    con.commit()
    return cid


def load_unit_conversions(con: sqlite3.Connection, active_only: bool = False) -> pd.DataFrame:
    """Return configured product unit conversion rules."""
    q = "SELECT conversion_id, product_code, source_unit, target_unit, multiplier, valid_from, valid_to, approved_by, status, updated_at FROM product_unit_conversions"
    if active_only:
        q += " WHERE status='Active'"
    q += " ORDER BY product_code, conversion_id DESC"
    return pd.read_sql_query(q, con)


def check_unit_compatibility(
    units: list[str],
    *,
    product_code: str = "",
    conversions_df: pd.DataFrame | None = None,
    target_unit: str | None = None,
) -> dict[str, Any]:
    """
    Verify whether observed units can be safely summed.
    Suppresses aggregation when multiple distinct units lack active approved conversions (P1-11).
    """
    cleaned = [normalize_unit_label(u) for u in units if normalize_unit_label(u)]
    distinct = sorted(set(cleaned))
    if not distinct:
        return {"compatible": False, "reason": "No valid unit present", "distinct_units": []}
    if len(distinct) == 1:
        return {"compatible": True, "target_unit": distinct[0], "distinct_units": distinct, "multipliers": {distinct[0]: 1.0}}

    chosen_target = normalize_unit_label(target_unit) if target_unit else distinct[0]
    pcode = str(product_code).strip().upper()
    multipliers: dict[str, float] = {chosen_target: 1.0}
    if conversions_df is not None and not conversions_df.empty:
        active = conversions_df[
            (conversions_df["status"] == "Active")
            & (conversions_df["product_code"].astype(str).str.upper() == pcode)
            & (conversions_df["target_unit"].astype(str).str.upper() == chosen_target)
        ]
        for _, r in active.iterrows():
            su = normalize_unit_label(r["source_unit"])
            if su and float(r["multiplier"]) > 0:
                multipliers[su] = float(r["multiplier"])

    missing = [u for u in distinct if u not in multipliers]
    if missing:
        return {
            "compatible": False,
            "reason": f"Incompatible units {distinct}; unapproved conversion for {missing}.",
            "distinct_units": distinct,
            "missing_units": missing,
        }
    return {
        "compatible": True,
        "target_unit": chosen_target,
        "distinct_units": distinct,
        "multipliers": multipliers,
    }


def set_module_config(
    con: sqlite3.Connection,
    *,
    config_key: str,
    config_value: Any,
    config_version: str = DATA_QUALITY_CALC_VERSION,
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> None:
    """Persist a central versioned module_config setting with permission & audit check."""
    acting_user = require_permission(con, acting_user_id, "change_thresholds")
    key = config_key.strip()
    if not key:
        raise ValueError("Configuration key is required.")
    now = datetime.now().isoformat(timespec="seconds")
    val_s = json.dumps(config_value) if not isinstance(config_value, str) else config_value
    upd_by = actor or acting_user["username"]
    con.execute(
        """INSERT INTO module_config(config_key, config_value, updated_by, updated_at, config_version)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(config_key) DO UPDATE SET
             config_value=excluded.config_value,
             updated_by=excluded.updated_by,
             updated_at=excluded.updated_at,
             config_version=excluded.config_version""",
        (key, val_s, upd_by, now, config_version),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'module_config_updated', 'module_config', ?, ?)""",
        (now, upd_by, key, json.dumps({"value": val_s, "version": config_version})),
    )
    con.commit()


def load_module_config(con: sqlite3.Connection) -> pd.DataFrame:
    """Load persisted module_config settings."""
    return pd.read_sql_query(
        "SELECT config_key, config_value, config_version, updated_by, updated_at FROM module_config ORDER BY config_key",
        con,
    )


def record_calculation_audit(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    module: str,
    calculation_name: str,
    calculation_version: str,
    source_table: str,
    source_row_count: int,
    excluded_row_count: int,
    run_status: str = "Success",
    error_summary: str | None = None,
    run_by: str = "system",
) -> int:
    """Record a deterministic calculation audit entry."""
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO calculation_audit
           (snapshot_key, module, calculation_name, calculation_version, source_table,
            source_row_count, excluded_row_count, run_status, error_summary, run_by, run_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            snapshot_key,
            module,
            calculation_name,
            calculation_version,
            source_table,
            int(source_row_count),
            int(excluded_row_count),
            run_status,
            error_summary,
            run_by,
            now,
        ),
    )
    con.commit()
    return int(cur.lastrowid)


def load_calculation_audit(con: sqlite3.Connection, snapshot_key: str | None = None, limit: int = 100) -> pd.DataFrame:
    """Load recent calculation_audit rows."""
    if snapshot_key:
        return pd.read_sql_query(
            """SELECT audit_calc_id, snapshot_key, module, calculation_name, calculation_version,
                      source_table, source_row_count, excluded_row_count, run_status, error_summary, run_by, run_at
               FROM calculation_audit WHERE snapshot_key=? ORDER BY audit_calc_id DESC LIMIT ?""",
            con,
            params=(snapshot_key, int(limit)),
        )
    return pd.read_sql_query(
        """SELECT audit_calc_id, snapshot_key, module, calculation_name, calculation_version,
                  source_table, source_row_count, excluded_row_count, run_status, error_summary, run_by, run_at
           FROM calculation_audit ORDER BY audit_calc_id DESC LIMIT ?""",
        con,
        params=(int(limit),),
    )


def _dec(v: object) -> Decimal:
    if v is None or pd.isna(v):
        return Decimal("0")
    s = str(v).strip().replace(",", "")
    if not s:
        return Decimal("0")
    try:
        return Decimal(s)
    except Exception:
        return Decimal("0")


def evaluate_snapshot_data_quality(
    zip_bytes: bytes,
    *,
    cfg: dict | None = None,
    con: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """
    Evaluate Section 5 data governance rules and module confidence indicators on a Marg export ZIP.
    Does not mutate source data or suppress exceptions silently.
    """
    disc = discover_marg_zip_schema(zip_bytes, cfg=cfg)
    if disc["missing_required"]:
        raise ValueError(f"Missing required Marg CSV file(s): {', '.join(disc['missing_required'])}")

    tables = disc["tables"]
    pro = tables["pro"].copy()
    mdis = tables["mdis"].copy()
    dis = tables["dis"].copy()
    order = tables["order"].copy()
    probat = tables.get("probat")
    if probat is not None:
        probat = probat.copy()

    modules: list[dict[str, Any]] = []
    exceptions: list[dict[str, Any]] = []

    # 1. Sales & Invoices Governance
    mdis_type = mdis["TYPE"].fillna("").astype(str).str.strip() if "TYPE" in mdis.columns else pd.Series("", index=mdis.index)
    mdis_s = mdis[mdis_type == "S"].copy()
    s_total = len(mdis_s)
    s_dates = parse_dates(mdis_s["DATE"]) if "DATE" in mdis_s.columns else pd.Series(pd.NaT, index=mdis_s.index)
    s_vcn = norm(mdis_s["VCN"]) if "VCN" in mdis_s.columns else pd.Series("", index=mdis_s.index)
    s_codep = norm(mdis_s["CODEP"]) if "CODEP" in mdis_s.columns else pd.Series("", index=mdis_s.index)
    s_final = pd.to_numeric(mdis_s["FINAL"], errors="coerce") if "FINAL" in mdis_s.columns else pd.Series(dtype=float)

    bad_date_s = int(s_dates.isna().sum())
    blank_vcn_s = int((s_vcn == "").sum())
    blank_cust_s = int((s_codep == "").sum())
    bad_num_s = int(s_final.isna().sum()) if s_total else 0

    inv_keys = pd.Series(
        [f"{c}|{d.strftime('%Y-%m-%d') if pd.notna(d) else ''}|{v}" for c, d, v in zip(s_codep, s_dates, s_vcn)],
        index=mdis_s.index,
    )
    dup_inv_s = int(inv_keys[(s_vcn != "") & (s_codep != "") & s_dates.notna()].duplicated(keep=False).sum())
    valid_s_mask = (s_dates.notna()) & (s_vcn != "") & (s_codep != "") & (s_final.notna())
    valid_s_count = int(valid_s_mask.sum()) - dup_inv_s
    valid_s_count = max(0, valid_s_count)

    if dup_inv_s:
        exceptions.append({"module": "Sales & Invoices", "rule": "Duplicate invoice identity", "count": dup_inv_s, "action": "Quarantine/review source"})
    if bad_date_s:
        exceptions.append({"module": "Sales & Invoices", "rule": "Invalid invoice date", "count": bad_date_s, "action": "Exclude from date-dependent calculation"})
    if blank_vcn_s:
        exceptions.append({"module": "Sales & Invoices", "rule": "Missing invoice VCN", "count": blank_vcn_s, "action": "Exclude from strict matching"})

    sales_pct = round((valid_s_count / s_total * 100.0), 2) if s_total else 0.0
    modules.append(
        {
            "module": "Sales & Invoices",
            "available": True,
            "quality_pct": sales_pct,
            "confidence_band": classify_confidence_band(sales_pct, cfg),
            "numerator": valid_s_count,
            "denominator": s_total,
            "details": {
                "invalid_dates": bad_date_s,
                "missing_vcn": blank_vcn_s,
                "missing_customer_code": blank_cust_s,
                "invalid_numeric_final": bad_num_s,
                "duplicate_invoice_keys": dup_inv_s,
            },
        }
    )

    # 2. Product Master & Stock Control Governance
    p_total = len(pro)
    p_code = norm(pro["CODE"]) if "CODE" in pro.columns else pd.Series("", index=pro.index)
    p_name = norm(pro["PRODUCT"]) if "PRODUCT" in pro.columns else pd.Series("", index=pro.index)
    p_bal = pd.to_numeric(pro["BALANCE"], errors="coerce") if "BALANCE" in pro.columns else pd.Series(dtype=float)

    missing_pcode = int((p_code == "").sum())
    missing_pname = int((p_name == "").sum())
    dup_pcode = int(p_code[p_code != ""].duplicated(keep=False).sum())
    bad_pbal = int(p_bal.isna().sum()) if p_total else 0
    neg_stock_pro = int((p_bal < 0).sum()) if p_total else 0

    if missing_pcode or dup_pcode:
        exceptions.append({"module": "Inventory & Stock", "rule": "Missing or duplicate product code", "count": missing_pcode + dup_pcode, "action": "Quarantine affected row"})
    if neg_stock_pro:
        exceptions.append({"module": "Inventory & Stock", "rule": "Negative product stock balance", "count": neg_stock_pro, "action": "Exception; investigate Marg stock"})

    # Check pro vs probat stock reconciliation if probat exists
    stock_reconciled = 0
    stock_mismatch = 0
    if probat is not None and not probat.empty:
        bat_by_code: dict[str, Decimal] = {}
        pb_codes = norm(probat["CODE"]) if "CODE" in probat.columns else pd.Series("", index=probat.index)
        pb_bals = probat["BALANCE"] if "BALANCE" in probat.columns else pd.Series(0, index=probat.index)
        for c_val, b_val in zip(pb_codes, pb_bals):
            if c_val:
                bat_by_code[c_val] = bat_by_code.get(c_val, Decimal("0")) + _dec(b_val)

        for c_val, raw_b in zip(p_code, pro["BALANCE"] if "BALANCE" in pro.columns else pd.Series(0, index=pro.index)):
            if not c_val:
                continue
            p_dec = _dec(raw_b)
            b_dec = bat_by_code.get(c_val, Decimal("0"))
            if abs(p_dec - b_dec) <= Decimal("0.001"):
                stock_reconciled += 1
            else:
                stock_mismatch += 1

        if stock_mismatch:
            exceptions.append({"module": "Inventory & Stock", "rule": "pro.BALANCE vs SUM(probat.BALANCE) mismatch", "count": stock_mismatch, "action": "Flag stock reconciliation mismatch"})

        valid_stock = max(0, stock_reconciled - neg_stock_pro - bad_pbal)
        stock_pct = round((valid_stock / p_total * 100.0), 2) if p_total else 0.0
        modules.append(
            {
                "module": "Inventory & Stock Control",
                "available": True,
                "quality_pct": stock_pct,
                "confidence_band": classify_confidence_band(stock_pct, cfg),
                "numerator": valid_stock,
                "denominator": p_total,
                "details": {
                    "pro_vs_probat_matched": stock_reconciled,
                    "pro_vs_probat_mismatched": stock_mismatch,
                    "negative_stock_products": neg_stock_pro,
                    "missing_product_code": missing_pcode,
                    "duplicate_product_code": dup_pcode,
                },
            }
        )
    else:
        modules.append(
            {
                "module": "Inventory & Stock Control",
                "available": False,
                "quality_pct": 0.0,
                "confidence_band": "Unavailable (probat.csv missing)",
                "numerator": 0,
                "denominator": p_total,
                "details": {"reason": "Optional batch stock table probat.csv is missing or empty."},
            }
        )

    # 3. Batch & Expiry Governance
    if probat is not None and not probat.empty:
        b_total = len(probat)
        b_code = norm(probat["CODE"]) if "CODE" in probat.columns else pd.Series("", index=probat.index)
        b_no = norm(probat["BATCHNO"]) if "BATCHNO" in probat.columns else pd.Series("", index=probat.index)
        b_exp = parse_dates(probat["EXP"]) if "EXP" in probat.columns else pd.Series(pd.NaT, index=probat.index)
        b_bal = pd.to_numeric(probat["BALANCE"], errors="coerce") if "BALANCE" in probat.columns else pd.Series(dtype=float)

        missing_batch_no = int((b_no == "").sum())
        missing_exp = int(b_exp.isna().sum())
        neg_batch_bal = int((b_bal < 0).sum())
        dup_batch = int(
            pd.Series([f"{c}|{bn}" for c, bn in zip(b_code, b_no)], index=probat.index)[(b_code != "") & (b_no != "")]
            .duplicated(keep=False)
            .sum()
        )
        valid_exp_rows = int(((b_code != "") & (b_no != "") & b_exp.notna()).sum())
        exp_pct = round((valid_exp_rows / b_total * 100.0), 2) if b_total else 0.0

        if missing_exp:
            exceptions.append({"module": "Batch & Expiry", "rule": "Missing or unparseable EXP date", "count": missing_exp, "action": "Classify expiry as Unknown"})
        if neg_batch_bal:
            exceptions.append({"module": "Batch & Expiry", "rule": "Negative batch stock balance", "count": neg_batch_bal, "action": "Exception; investigate source"})
        if dup_batch:
            exceptions.append({"module": "Batch & Expiry", "rule": "Duplicate (CODE, BATCHNO) rows", "count": dup_batch, "action": "Flag duplicate batch identity"})

        modules.append(
            {
                "module": "Batch & Expiry",
                "available": True,
                "quality_pct": exp_pct,
                "confidence_band": classify_confidence_band(exp_pct, cfg),
                "numerator": valid_exp_rows,
                "denominator": b_total,
                "details": {
                    "missing_expiry_rows": missing_exp,
                    "missing_batch_number": missing_batch_no,
                    "negative_batch_balance": neg_batch_bal,
                    "duplicate_batch_identities": dup_batch,
                },
            }
        )
    else:
        modules.append(
            {
                "module": "Batch & Expiry",
                "available": False,
                "quality_pct": 0.0,
                "confidence_band": "Unavailable (probat.csv missing)",
                "numerator": 0,
                "denominator": 0,
                "details": {"reason": "Optional batch stock table probat.csv is missing or empty."},
            }
        )

    # 4. Sales Representative / Salesman Attribution Governance
    # Note: In Marg export, RSM=1 constant placeholder is NOT a rep mapping; check MR or BI customer_assignments
    mr_vals = norm(mdis_s["MR"]) if "MR" in mdis_s.columns else pd.Series("", index=mdis_s.index)
    assigned_codes: set[str] = set()
    if con is not None:
        try:
            assigned_codes = {
                str(r[0]).strip().upper()
                for r in con.execute("SELECT customer_code FROM customer_assignments WHERE COALESCE(TRIM(assigned_rep), '') != ''").fetchall()
            }
        except Exception:
            assigned_codes = set()
    mapped_rep_mask = (mr_vals != "") | s_codep.isin(assigned_codes)
    mapped_rep_count = int(mapped_rep_mask.sum())
    unmapped_rep_count = s_total - mapped_rep_count
    rep_pct = round((mapped_rep_count / s_total * 100.0), 2) if s_total else 0.0
    if unmapped_rep_count:
        exceptions.append({"module": "Salesman Attribution", "rule": "Unmapped salesman / missing customer assignment", "count": unmapped_rep_count, "action": "Route to Unassigned bucket (P1-10)"})
    modules.append(
        {
            "module": "Salesman Attribution",
            "available": True,
            "quality_pct": rep_pct,
            "confidence_band": classify_confidence_band(rep_pct, cfg),
            "numerator": mapped_rep_count,
            "denominator": s_total,
            "details": {
                "mapped_invoices": mapped_rep_count,
                "unassigned_invoices": unmapped_rep_count,
                "mr_populated_in_marg": int((mr_vals != "").sum()),
                "bi_customer_assignments": len(assigned_codes),
            },
        }
    )

    # 5. Accounting & Receivables Completeness
    acc_tables = ["acgroup", "order", "gledger", "pendings", "pend"]
    present_acc = sum(1 for t in acc_tables if t in tables and not tables[t].empty)
    acc_pct = round((present_acc / len(acc_tables) * 100.0), 2)
    modules.append(
        {
            "module": "Accounting & Receivables Source",
            "available": present_acc == len(acc_tables),
            "quality_pct": acc_pct,
            "confidence_band": classify_confidence_band(acc_pct, cfg),
            "numerator": present_acc,
            "denominator": len(acc_tables),
            "details": {"present_tables": [t for t in acc_tables if t in tables and not tables[t].empty]},
        }
    )

    return {
        "schema_mapping_version": SCHEMA_MAPPING_VERSION,
        "calculation_version": DATA_QUALITY_CALC_VERSION,
        "discovery": disc,
        "modules": pd.DataFrame(modules),
        "exceptions": pd.DataFrame(exceptions),
    }


def save_snapshot_data_quality(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    dq_result: dict[str, Any],
    run_by: str = "system",
) -> None:
    """Persist evaluated data quality metrics and calculation_audit rows deterministically."""
    now = datetime.now().isoformat(timespec="seconds")
    mod_df: pd.DataFrame = dq_result["modules"]
    exc_df: pd.DataFrame = dq_result["exceptions"]
    calc_ver = str(dq_result.get("calculation_version", DATA_QUALITY_CALC_VERSION))

    for _, row in mod_df.iterrows():
        mod_name = str(row["module"])
        mod_exc = exc_df[exc_df["module"] == mod_name].to_dict("records") if not exc_df.empty else []
        con.execute(
            """INSERT INTO snapshot_data_quality
               (snapshot_key, module, quality_pct, confidence_band, numerator, denominator,
                summary_json, exceptions_json, computed_at, calculation_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(snapshot_key, module, calculation_version)
               DO UPDATE SET quality_pct=excluded.quality_pct,
                             confidence_band=excluded.confidence_band,
                             numerator=excluded.numerator,
                             denominator=excluded.denominator,
                             summary_json=excluded.summary_json,
                             exceptions_json=excluded.exceptions_json,
                             computed_at=excluded.computed_at""",
            (
                snapshot_key,
                mod_name,
                float(row["quality_pct"]),
                str(row["confidence_band"]),
                int(row["numerator"]),
                int(row["denominator"]),
                json.dumps(row["details"], ensure_ascii=False),
                json.dumps(mod_exc, ensure_ascii=False),
                now,
                calc_ver,
            ),
        )
        den = int(row["denominator"])
        num_val = int(row["numerator"])
        con.execute(
            """INSERT INTO calculation_audit
               (snapshot_key, module, calculation_name, calculation_version, source_table,
                source_row_count, excluded_row_count, run_status, error_summary, run_by, run_at)
               VALUES (?, ?, 'data_quality_evaluation', ?, 'marg_zip', ?, ?, 'Success', NULL, ?, ?)""",
            (snapshot_key, mod_name, calc_ver, den, max(0, den - num_val), run_by, now),
        )
    con.commit()


def load_snapshot_data_quality(con: sqlite3.Connection, snapshot_key: str) -> pd.DataFrame:
    """Load persisted snapshot_data_quality rows for a snapshot."""
    return pd.read_sql_query(
        """SELECT dq_id, snapshot_key, module, quality_pct, confidence_band, numerator, denominator,
                  summary_json, exceptions_json, computed_at, calculation_version
           FROM snapshot_data_quality WHERE snapshot_key=? ORDER BY dq_id""",
        con,
        params=(snapshot_key,),
    )
