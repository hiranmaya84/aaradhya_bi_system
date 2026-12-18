"""Phase 2 Inventory Reconciliation, Batch Expiry, Movement Velocity, Coverage & Stock-Out Engine."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from core.data_quality import (
    check_unit_compatibility,
    load_unit_conversions,
    normalize_unit_label,
    record_calculation_audit,
)
from core.marg_parser import norm, num, parse_dates
from core.marg_schema_map import discover_marg_zip_schema

INVENTORY_CALC_VERSION = "2.0.0"

EXPIRY_BUCKETS_ORDER = (
    "Expired",
    "0-30 days",
    "31-60 days",
    "61-90 days",
    "91-180 days",
    "181-365 days",
    "Beyond 365 days",
    "Unknown",
)


def classify_expiry_bucket(
    expiry_dt: pd.Timestamp | None,
    reference_ts: pd.Timestamp,
) -> tuple[int | None, str]:
    """
    Classify batch expiry strictly against reference_ts (Section 8.2, P2-05..P2-10).
    Returns (days_to_expiry, bucket_name).
    """
    if expiry_dt is None or pd.isna(expiry_dt):
        return None, "Unknown"
    exp_norm = pd.Timestamp(expiry_dt).normalize()
    ref_norm = pd.Timestamp(reference_ts).normalize()
    days = int((exp_norm - ref_norm).days)
    if days < 0:
        return days, "Expired"
    if days <= 30:
        return days, "0-30 days"
    if days <= 60:
        return days, "31-60 days"
    if days <= 90:
        return days, "61-90 days"
    if days <= 180:
        return days, "91-180 days"
    if days <= 365:
        return days, "181-365 days"
    return days, "Beyond 365 days"


def classify_movement_speed(
    sales_days_window: int,
    *,
    has_sufficient_history: bool,
    cfg: dict | None = None,
) -> str:
    """Classify stock velocity strictly from distinct sales days in the trailing window (Section 8.4)."""
    if not has_sufficient_history:
        return "New/insufficient history"
    inv_cfg = (cfg or {}).get("inventory", {})
    fast_min = int(inv_cfg.get("fast_moving_min_days", 8))
    moving_min = int(inv_cfg.get("moving_min_days", 4))
    slow_min = int(inv_cfg.get("slow_moving_min_days", 1))
    if sales_days_window >= fast_min:
        return "Fast moving"
    if sales_days_window >= moving_min:
        return "Moving"
    if sales_days_window >= slow_min:
        return "Slow moving"
    return "Non-moving"


def compute_expiry_exposure_summary(
    batches_df: pd.DataFrame,
    *,
    horizon_days: int = 90,
    conversions_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """
    Summarize positive-stock expiry exposure separately from already-expired batches.
    Enforces P2-11 (zero stock excluded), P2-14 (mixed unapproved units suppress %/qty sum),
    and P2-15 (invalid/missing cost suppresses valuation).
    """
    if batches_df is None or batches_df.empty:
        return {
            "available": False,
            "expired_batches": 0,
            "near_expiry_batches": 0,
            "negative_batches": 0,
            "duplicate_batches": 0,
            "unknown_expiry_batches": 0,
            "expiry_risk_pct": None,
            "expiry_risk_qty": None,
            "expiry_risk_value": None,
            "unit_label": None,
            "valuation_status": "No batch data",
        }

    pos = batches_df[batches_df["quantity"] > 0].copy()
    expired_df = pos[pos["expiry_bucket"] == "Expired"]
    near_df = pos[
        pos["days_to_expiry"].notna()
        & (pos["days_to_expiry"] >= 0)
        & (pos["days_to_expiry"] <= int(horizon_days))
    ]
    neg_count = int((batches_df["quantity"] < 0).sum())
    dup_count = int((batches_df["quality_status"] == "Duplicate batch exception").sum())
    unk_count = int((pos["expiry_bucket"] == "Unknown").sum())

    if pos.empty:
        return {
            "available": True,
            "expired_batches": 0,
            "near_expiry_batches": 0,
            "negative_batches": neg_count,
            "duplicate_batches": dup_count,
            "unknown_expiry_batches": 0,
            "expiry_risk_pct": 0.0,
            "expiry_risk_qty": 0.0,
            "expiry_risk_value": 0.0,
            "unit_label": None,
            "valuation_status": "Validated (zero positive stock)",
        }

    # Check unit compatibility across positive stock (P2-14)
    all_units = pos["unit"].fillna("").astype(str).tolist()
    distinct_units = sorted({normalize_unit_label(u) for u in all_units if normalize_unit_label(u)})
    qty_compatible = len(distinct_units) == 1
    if not qty_compatible and len(distinct_units) > 1 and conversions_df is not None and not conversions_df.empty:
        # Only aggregate across mixed units when EVERY product present has valid conversion to a single common unit
        target_u = distinct_units[0]
        all_ok = True
        for pcode, grp in pos.groupby("product_code"):
            chk = check_unit_compatibility(
                grp["unit"].fillna("").astype(str).tolist(),
                product_code=str(pcode),
                conversions_df=conversions_df,
                target_unit=target_u,
            )
            if not chk["compatible"]:
                all_ok = False
                break
        qty_compatible = all_ok

    if qty_compatible:
        total_pos_qty = float(pos["quantity"].sum())
        near_qty = float(near_df["quantity"].sum()) if not near_df.empty else 0.0
        risk_pct = round((near_qty / total_pos_qty * 100.0), 2) if total_pos_qty > 0 else 0.0
        unit_lbl = distinct_units[0]
    else:
        near_qty = None
        risk_pct = None
        unit_lbl = None

    # Valuation check (P2-15): suppress if any near-expiry positive batch (or positive stock) lacks valid cost
    near_has_all_cost = near_df.empty or bool(near_df["batch_value"].notna().all())
    if near_has_all_cost:
        risk_val = round(float(near_df["batch_value"].sum()), 2) if not near_df.empty else 0.0
        val_status = "Validated"
    else:
        risk_val = None
        val_status = "Expiry exposure — quantity-based, valuation unavailable"

    return {
        "available": True,
        "expired_batches": int(len(expired_df)),
        "near_expiry_batches": int(len(near_df)),
        "negative_batches": neg_count,
        "duplicate_batches": dup_count,
        "unknown_expiry_batches": unk_count,
        "expiry_risk_pct": risk_pct,
        "expiry_risk_qty": round(near_qty, 3) if near_qty is not None else None,
        "expiry_risk_value": risk_val,
        "unit_label": unit_lbl,
        "valuation_status": val_status,
    }


def _link_dis_to_mdis(mdis: pd.DataFrame, dis: pd.DataFrame) -> pd.DataFrame:
    """Attach validated mdis voucher TYPE and fallback DATE to dis lines without fabricating matches."""
    if dis.empty or mdis.empty:
        out = dis.copy()
        out["TX_TYPE"] = ""
        out["TX_DATE"] = pd.NaT
        return out

    m = mdis.copy()
    m["TYPE_N"] = norm(m["TYPE"]) if "TYPE" in m.columns else ""
    m["CODEP_N"] = norm(m["CODEP"]) if "CODEP" in m.columns else ""
    m["VCN_N"] = norm(m["VCN"]) if "VCN" in m.columns else ""
    m["VOUCHER_N"] = norm(m["VOUCHER"]) if "VOUCHER" in m.columns else ""
    m["DATE_N"] = parse_dates(m["DATE"]) if "DATE" in m.columns else pd.NaT

    d = dis.copy()
    d["CODEP_N"] = norm(d["CODEP"]) if "CODEP" in d.columns else ""
    d["VCN_N"] = norm(d["VCN"]) if "VCN" in d.columns else ""
    d["VOUCHER_N"] = norm(d["VOUCHER"]) if "VOUCHER" in d.columns else ""
    d["DATE_N"] = parse_dates(d["DATE"]) if "DATE" in d.columns else pd.NaT

    m_s = (
        m[m["TYPE_N"] == "S"][["CODEP_N", "VCN_N", "DATE_N", "TYPE_N"]]
        .dropna(subset=["DATE_N"])
        .drop_duplicates(subset=["CODEP_N", "VCN_N", "DATE_N"])
    )
    joined_s = d.merge(m_s, on=["CODEP_N", "VCN_N", "DATE_N"], how="left")

    unm_mask = joined_s["TYPE_N"].isna()
    if unm_mask.any():
        m_other = (
            m[m["TYPE_N"].isin(["P", "B", "R"]) & (m["VOUCHER_N"] != "")][["CODEP_N", "VOUCHER_N", "TYPE_N", "DATE_N"]]
            .drop_duplicates(subset=["CODEP_N", "VOUCHER_N"])
            .rename(columns={"TYPE_N": "OTHER_TYPE", "DATE_N": "MDIS_DATE"})
        )
        rem = joined_s.loc[unm_mask].drop(columns=["TYPE_N"]).merge(m_other, on=["CODEP_N", "VOUCHER_N"], how="left")
        joined_s.loc[unm_mask, "TYPE_N"] = rem["OTHER_TYPE"].values
        missing_d = joined_s.loc[unm_mask, "DATE_N"].isna()
        if missing_d.any():
            idx_missing = joined_s.loc[unm_mask].index[missing_d]
            joined_s.loc[idx_missing, "DATE_N"] = rem.loc[missing_d.values, "MDIS_DATE"].values

    joined_s["TX_TYPE"] = joined_s["TYPE_N"].fillna("")
    joined_s["TX_DATE"] = joined_s["DATE_N"]
    return joined_s


def analyze_marg_inventory_zip(
    zip_bytes: bytes,
    *,
    reference_date: str,
    cfg: dict | None = None,
    conversions_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """
    Compute full Phase 2 Inventory Reconciliation, Batch Expiry, Movement Velocity, Coverage,
    and Reorder recommendations from an archived Marg export ZIP.
    """
    disc = discover_marg_zip_schema(zip_bytes, cfg=cfg)
    if disc["missing_required"]:
        raise ValueError(f"Missing required Marg CSV file(s): {', '.join(disc['missing_required'])}")

    tables = disc["tables"]
    pro = tables["pro"].copy()
    mdis = tables["mdis"].copy()
    dis = tables["dis"].copy()
    probat = tables.get("probat")
    if probat is None or probat.empty:
        return {
            "available": False,
            "reason": "Optional batch stock table (probat.csv) is not available in this export.",
            "products": pd.DataFrame(),
            "batches": pd.DataFrame(),
            "movements": pd.DataFrame(),
            "expiry_summary": compute_expiry_exposure_summary(pd.DataFrame()),
        }
    probat = probat.copy()

    ref_ts = pd.Timestamp(reference_date).normalize()
    inv_cfg = (cfg or {}).get("inventory", {})
    window_days = int(inv_cfg.get("slow_moving_window_days", 90))
    win_start = ref_ts - timedelta(days=window_days - 1)
    lead_days = int(inv_cfg.get("estimated_lead_time_days", 7))
    safety_days = int(inv_cfg.get("safety_stock_days", 14))
    cov_crit = float(inv_cfg.get("stock_coverage_critical_days", 14))
    cov_warn = float(inv_cfg.get("stock_coverage_warning_days", 30))

    # 1. Link dis lines to mdis voucher types cleanly
    linked = _link_dis_to_mdis(mdis, dis)
    linked["PROD_CODE"] = norm(linked["CODE"]) if "CODE" in linked.columns else ""
    linked["QTY_TOT"] = (
        (num(linked["QTY"]) if "QTY" in linked.columns else 0.0)
        + (num(linked["FREE"]) if "FREE" in linked.columns else 0.0)
    )
    valid_moves = linked[(linked["PROD_CODE"] != "") & (linked["TX_TYPE"].isin(["S", "P", "B", "R"]))].copy()

    # History span check (P2-17)
    all_tx_dates = parse_dates(mdis.loc[norm(mdis["TYPE"]) == "S", "DATE"]) if "DATE" in mdis.columns else pd.Series(dtype="datetime64[ns]")
    all_tx_dates = all_tx_dates.dropna()
    history_span_days = int((ref_ts - all_tx_dates.min().normalize()).days + 1) if not all_tx_dates.empty else 0
    has_sufficient_history = history_span_days >= window_days

    mov_piv = (
        valid_moves.pivot_table(index="PROD_CODE", columns="TX_TYPE", values="QTY_TOT", aggfunc="sum", fill_value=0.0)
        if not valid_moves.empty
        else pd.DataFrame()
    )

    sales_win = valid_moves[
        (valid_moves["TX_TYPE"] == "S")
        & valid_moves["TX_DATE"].notna()
        & (valid_moves["TX_DATE"].dt.normalize() >= win_start)
        & (valid_moves["TX_DATE"].dt.normalize() <= ref_ts)
        & (valid_moves["QTY_TOT"] > 0)
    ].copy()
    if not sales_win.empty:
        sales_win["TX_DAY"] = sales_win["TX_DATE"].dt.strftime("%Y-%m-%d")
        win_agg = (
            sales_win.groupby("PROD_CODE", as_index=False)
            .agg(sales_days_90d=("TX_DAY", "nunique"), sales_qty_90d=("QTY_TOT", "sum"))
            .set_index("PROD_CODE")
        )
    else:
        win_agg = pd.DataFrame(columns=["sales_days_90d", "sales_qty_90d"])

    # 2. Build Batch Expiry table from probat.csv
    probat["PROD_CODE"] = norm(probat["CODE"]) if "CODE" in probat.columns else ""
    probat["PROD_NAME"] = norm(probat["PRODUCT"]) if "PRODUCT" in probat.columns else ""
    probat["BATCH_NO_N"] = norm(probat["BATCHNO"]) if "BATCHNO" in probat.columns else ""
    probat["UNIT_N"] = (
        probat["UNIT"].map(normalize_unit_label) if "UNIT" in probat.columns else ""
    )
    probat["BAL_TOT"] = (
        (num(probat["BALANCE"]) if "BALANCE" in probat.columns else 0.0)
        + (num(probat["FREEBAL"]) if "FREEBAL" in probat.columns else 0.0)
    )
    probat["EXP_DT"] = parse_dates(probat["EXP"]) if "EXP" in probat.columns else pd.NaT
    probat["SUP_DT"] = parse_dates(probat["SUPDAT"]) if "SUPDAT" in probat.columns else pd.NaT
    probat["SUP_CODE_N"] = norm(probat["SUPCODE"]) if "SUPCODE" in probat.columns else ""
    prate_s = pd.to_numeric(probat["PRATE"], errors="coerce") if "PRATE" in probat.columns else pd.Series(float("nan"), index=probat.index)
    lprate_s = pd.to_numeric(probat["LPRATE"], errors="coerce") if "LPRATE" in probat.columns else pd.Series(float("nan"), index=probat.index)

    dup_batch_mask = (
        (probat["PROD_CODE"] != "") & (probat["BATCH_NO_N"] != "")
    ) & probat.duplicated(subset=["PROD_CODE", "BATCH_NO_N"], keep=False)

    pro_prate_map: dict[str, float] = {}
    if "CODE" in pro.columns and "PRATE" in pro.columns:
        for pc, pr in zip(norm(pro["CODE"]), pd.to_numeric(pro["PRATE"], errors="coerce")):
            if pc and pd.notna(pr) and float(pr) > 0:
                pro_prate_map[pc] = float(pr)

    batch_rows: list[dict[str, Any]] = []
    batch_sum_by_prod: dict[str, float] = {}
    batch_val_by_prod: dict[str, float | None] = {}
    for idx, row in probat.iterrows():
        pcode = str(row["PROD_CODE"])
        if not pcode:
            continue
        qty = float(row["BAL_TOT"])
        days_exp, bucket = classify_expiry_bucket(row["EXP_DT"], ref_ts)
        raw_cost = prate_s.loc[idx] if pd.notna(prate_s.loc[idx]) and float(prate_s.loc[idx]) > 0 else (
            lprate_s.loc[idx] if pd.notna(lprate_s.loc[idx]) and float(lprate_s.loc[idx]) > 0 else pro_prate_map.get(pcode)
        )
        unit_cost = float(raw_cost) if raw_cost is not None and pd.notna(raw_cost) and float(raw_cost) > 0 else None
        bval = round(qty * unit_cost, 2) if (qty > 0 and unit_cost is not None) else (0.0 if qty == 0 else None)

        if qty < 0:
            q_stat = "Negative stock exception"
        elif bool(dup_batch_mask.loc[idx]):
            q_stat = "Duplicate batch exception"
        elif bucket == "Unknown":
            q_stat = "Missing expiry"
        else:
            q_stat = "Valid"

        batch_sum_by_prod[pcode] = batch_sum_by_prod.get(pcode, 0.0) + qty
        if qty > 0:
            if pcode not in batch_val_by_prod:
                batch_val_by_prod[pcode] = bval
            elif batch_val_by_prod[pcode] is None or bval is None:
                batch_val_by_prod[pcode] = None
            else:
                batch_val_by_prod[pcode] = round(float(batch_val_by_prod[pcode]) + float(bval), 2)

        batch_rows.append(
            {
                "product_code": pcode,
                "product_name": str(row["PROD_NAME"]),
                "batch_number": str(row["BATCH_NO_N"]) or "<BLANK>",
                "expiry_date": row["EXP_DT"].strftime("%Y-%m-%d") if pd.notna(row["EXP_DT"]) else None,
                "days_to_expiry": days_exp,
                "expiry_bucket": bucket,
                "quantity": round(qty, 4),
                "unit": str(row["UNIT_N"]) or "UNKNOWN",
                "purchase_date": row["SUP_DT"].strftime("%Y-%m-%d") if pd.notna(row["SUP_DT"]) else None,
                "supplier_code": str(row["SUP_CODE_N"]) or None,
                "unit_cost": unit_cost,
                "batch_value": bval,
                "batch_source_id": f"{pcode}|{str(row['BATCH_NO_N']) or idx}|{idx}",
                "quality_status": q_stat,
            }
        )
    batches_df = pd.DataFrame(batch_rows)

    # 3. Build Product-level Inventory Stock Reconciliation & Coverage
    pro["PROD_CODE"] = norm(pro["CODE"]) if "CODE" in pro.columns else ""
    pro["PROD_NAME"] = norm(pro["PRODUCT"]) if "PRODUCT" in pro.columns else ""
    pro["GCODE_N"] = norm(pro["GCODE"]) if "GCODE" in pro.columns else ""
    pro["UNIT_N"] = pro["UNIT"].map(normalize_unit_label) if "UNIT" in pro.columns else ""
    pro["OPEN_TOT"] = (num(pro["OPENING"]) if "OPENING" in pro.columns else 0.0) + (num(pro["FREEOPE"]) if "FREEOPE" in pro.columns else 0.0)
    pro["CLOSE_TOT"] = (num(pro["BALANCE"]) if "BALANCE" in pro.columns else 0.0) + (num(pro["FREEBAL"]) if "FREEBAL" in pro.columns else 0.0)

    prod_rows: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for _, row in pro.iterrows():
        pcode = str(row["PROD_CODE"])
        if not pcode or pcode in seen_codes:
            continue
        seen_codes.add(pcode)
        opening_q = float(row["OPEN_TOT"])
        actual_close = float(row["CLOSE_TOT"])
        p_qty = float(mov_piv.loc[pcode, "P"]) if (not mov_piv.empty and pcode in mov_piv.index and "P" in mov_piv.columns) else 0.0
        s_qty = float(mov_piv.loc[pcode, "S"]) if (not mov_piv.empty and pcode in mov_piv.index and "S" in mov_piv.columns) else 0.0
        sr_qty = float(mov_piv.loc[pcode, "R"]) if (not mov_piv.empty and pcode in mov_piv.index and "R" in mov_piv.columns) else 0.0
        pr_qty = float(mov_piv.loc[pcode, "B"]) if (not mov_piv.empty and pcode in mov_piv.index and "B" in mov_piv.columns) else 0.0

        expected_close = round(opening_q + p_qty + sr_qty - s_qty - pr_qty, 4)
        diff = round(actual_close - expected_close, 4)
        bat_diff = abs(actual_close - batch_sum_by_prod.get(pcode, 0.0))

        if actual_close < 0:
            q_conf = "Negative stock exception"
        elif bat_diff > 0.01:
            q_conf = "Incomplete source"
        elif abs(diff) <= 0.001:
            q_conf = "Reconciled"
        elif abs(diff) <= 0.01:
            q_conf = "Reconciled with minor rounding"
        else:
            q_conf = "Mismatch"

        s_days = int(win_agg.loc[pcode, "sales_days_90d"]) if (not win_agg.empty and pcode in win_agg.index) else 0
        s_q90 = float(win_agg.loc[pcode, "sales_qty_90d"]) if (not win_agg.empty and pcode in win_agg.index) else 0.0
        prod_sufficient = has_sufficient_history
        mov_cls = classify_movement_speed(s_days, has_sufficient_history=prod_sufficient, cfg=cfg)

        avg_daily = s_q90 / float(window_days) if window_days > 0 else 0.0
        if actual_close >= 0 and avg_daily > 0:
            cov_days: float | None = round(actual_close / avg_daily, 1)
            target_stock = avg_daily * float(lead_days + safety_days)
            reorder_qty = round(max(0.0, target_stock - actual_close), 2)
        else:
            cov_days = None
            reorder_qty = 0.0

        if actual_close < 0:
            alert_sev = "Exception"
        elif actual_close == 0 and s_q90 > 0:
            alert_sev = "Critical"
        elif cov_days is not None and cov_days <= cov_crit:
            alert_sev = "High"
        elif cov_days is not None and cov_days <= cov_warn:
            alert_sev = "Medium"
        elif reorder_qty > 0:
            alert_sev = "Information"
        else:
            alert_sev = "Healthy"

        sval = batch_val_by_prod.get(pcode) if actual_close > 0 else (0.0 if actual_close == 0 else None)

        prod_rows.append(
            {
                "product_code": pcode,
                "product_name": str(row["PROD_NAME"]),
                "category": str(row["GCODE_N"]),
                "unit": str(row["UNIT_N"]) or "UNKNOWN",
                "opening_qty": round(opening_q, 4),
                "purchase_qty": round(p_qty, 4),
                "sales_qty": round(s_qty, 4),
                "sales_return_qty": round(sr_qty, 4),
                "purchase_return_qty": round(pr_qty, 4),
                "closing_qty": round(actual_close, 4),
                "expected_closing_qty": expected_close,
                "stock_difference": diff,
                "stock_value": sval,
                "quantity_confidence": q_conf,
                "movement_class": mov_cls,
                "sales_days_90d": s_days,
                "sales_qty_90d": round(s_q90, 4),
                "stock_coverage_days": cov_days,
                "suggested_reorder_qty": reorder_qty,
                "stock_alert_severity": alert_sev,
            }
        )
    products_df = pd.DataFrame(prod_rows)

    # 4. Movements ledger rows
    move_type_map = {"P": "Purchase", "S": "Sale", "R": "Sales Return", "B": "Purchase Return"}
    move_rows: list[dict[str, Any]] = []
    unit_by_prod = dict(zip(products_df["product_code"], products_df["unit"])) if not products_df.empty else {}
    if not valid_moves.empty:
        valid_moves["BATCH_N"] = norm(valid_moves["BATCH"]) if "BATCH" in valid_moves.columns else ""
    for idx, row in valid_moves.iterrows():
        tcode = str(row["TX_TYPE"])
        qty = float(row["QTY_TOT"])
        is_in = tcode in ("P", "R")
        q_in = qty if is_in else 0.0
        q_out = 0.0 if is_in else qty
        s_qty = q_in - q_out
        mdate = row["TX_DATE"].strftime("%Y-%m-%d") if pd.notna(row["TX_DATE"]) else str(reference_date)
        pcode = str(row["PROD_CODE"])
        party = str(row["CODEP_N"])
        move_rows.append(
            {
                "movement_date": mdate,
                "product_code": pcode,
                "batch_number": str(row["BATCH_N"]) or None,
                "movement_type": move_type_map.get(tcode, tcode),
                "source_voucher": str(row["VCN_N"] or row["VOUCHER_N"] or ""),
                "quantity_in": round(q_in, 4),
                "quantity_out": round(q_out, 4),
                "signed_quantity": round(s_qty, 4),
                "unit": unit_by_prod.get(pcode, "UNKNOWN"),
                "customer_code": party if tcode in ("S", "R") else None,
                "supplier_code": party if tcode in ("P", "B") else None,
                "confidence": "Validated" if pd.notna(row["TX_DATE"]) else "Date fallback",
                "source_key": f"{tcode}|{party}|{row['VCN_N']}|{row['VOUCHER_N']}|{pcode}|{idx}",
            }
        )
    movements_df = pd.DataFrame(move_rows)

    exp_summary = compute_expiry_exposure_summary(
        batches_df,
        horizon_days=int(inv_cfg.get("expiry_medium_days", 90)),
        conversions_df=conversions_df,
    )

    return {
        "available": True,
        "reference_date": str(reference_date),
        "calculation_version": INVENTORY_CALC_VERSION,
        "history_span_days": history_span_days,
        "products": products_df,
        "batches": batches_df,
        "movements": movements_df,
        "expiry_summary": exp_summary,
    }


def save_inventory_for_snapshot(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    inv_result: dict[str, Any],
    run_by: str = "system",
) -> None:
    """Persist Phase 2 inventory_products, inventory_batches, and inventory_movements idempotently."""
    now = datetime.now().isoformat(timespec="seconds")
    calc_ver = str(inv_result.get("calculation_version", INVENTORY_CALC_VERSION))

    con.execute("DELETE FROM inventory_products WHERE snapshot_key=?", (snapshot_key,))
    con.execute("DELETE FROM inventory_batches WHERE snapshot_key=?", (snapshot_key,))
    con.execute("DELETE FROM inventory_movements WHERE snapshot_key=?", (snapshot_key,))

    prods: pd.DataFrame = inv_result.get("products", pd.DataFrame())
    bats: pd.DataFrame = inv_result.get("batches", pd.DataFrame())
    movs: pd.DataFrame = inv_result.get("movements", pd.DataFrame())

    if not prods.empty:
        con.executemany(
            """INSERT INTO inventory_products
               (snapshot_key, product_code, product_name, category, unit, opening_qty,
                purchase_qty, sales_qty, sales_return_qty, purchase_return_qty, closing_qty,
                expected_closing_qty, stock_difference, stock_value, quantity_confidence,
                movement_class, sales_days_90d, sales_qty_90d, stock_coverage_days,
                suggested_reorder_qty, stock_alert_severity, calculation_version, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    snapshot_key,
                    str(r["product_code"]),
                    str(r["product_name"]),
                    str(r["category"] or ""),
                    str(r["unit"] or ""),
                    float(r["opening_qty"]),
                    float(r["purchase_qty"]),
                    float(r["sales_qty"]),
                    float(r["sales_return_qty"]),
                    float(r["purchase_return_qty"]),
                    float(r["closing_qty"]),
                    float(r["expected_closing_qty"]),
                    float(r["stock_difference"]),
                    None if pd.isna(r["stock_value"]) else float(r["stock_value"]),
                    str(r["quantity_confidence"]),
                    str(r["movement_class"]),
                    int(r["sales_days_90d"]),
                    float(r["sales_qty_90d"]),
                    None if pd.isna(r["stock_coverage_days"]) else float(r["stock_coverage_days"]),
                    float(r["suggested_reorder_qty"]),
                    str(r["stock_alert_severity"]),
                    calc_ver,
                    now,
                )
                for _, r in prods.iterrows()
            ],
        )

    if not bats.empty:
        con.executemany(
            """INSERT INTO inventory_batches
               (snapshot_key, product_code, product_name, batch_number, expiry_date,
                days_to_expiry, expiry_bucket, quantity, unit, purchase_date, supplier_code,
                unit_cost, batch_value, batch_source_id, quality_status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    snapshot_key,
                    str(r["product_code"]),
                    str(r["product_name"]),
                    str(r["batch_number"]),
                    r["expiry_date"],
                    None if pd.isna(r["days_to_expiry"]) else int(r["days_to_expiry"]),
                    str(r["expiry_bucket"]),
                    float(r["quantity"]),
                    str(r["unit"] or ""),
                    r["purchase_date"],
                    r["supplier_code"],
                    None if pd.isna(r["unit_cost"]) else float(r["unit_cost"]),
                    None if pd.isna(r["batch_value"]) else float(r["batch_value"]),
                    r["batch_source_id"],
                    str(r["quality_status"]),
                    now,
                )
                for _, r in bats.iterrows()
            ],
        )

    if not movs.empty:
        con.executemany(
            """INSERT INTO inventory_movements
               (snapshot_key, movement_date, product_code, batch_number, movement_type,
                source_voucher, quantity_in, quantity_out, signed_quantity, unit,
                customer_code, supplier_code, confidence, source_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    snapshot_key,
                    str(r["movement_date"]),
                    str(r["product_code"]),
                    r["batch_number"],
                    str(r["movement_type"]),
                    r["source_voucher"],
                    float(r["quantity_in"]),
                    float(r["quantity_out"]),
                    float(r["signed_quantity"]),
                    str(r["unit"] or ""),
                    r["customer_code"],
                    r["supplier_code"],
                    str(r["confidence"]),
                    str(r["source_key"]),
                )
                for _, r in movs.iterrows()
            ],
        )

    con.commit()
    record_calculation_audit(
        con,
        snapshot_key=snapshot_key,
        module="Inventory & Batch Expiry",
        calculation_name="inventory_and_expiry_sync",
        calculation_version=calc_ver,
        source_table="pro.csv + probat.csv + dis.csv + mdis.csv",
        source_row_count=len(prods) + len(bats),
        excluded_row_count=int((prods["quantity_confidence"] != "Reconciled").sum()) if not prods.empty else 0,
        run_status="Success" if inv_result.get("available") else "Unavailable",
        run_by=run_by,
    )


def load_inventory_products(con: sqlite3.Connection, snapshot_key: str) -> pd.DataFrame:
    """Load persisted inventory_products rows for snapshot_key."""
    return pd.read_sql_query(
        """SELECT product_code, product_name, category, unit, opening_qty, purchase_qty,
                  sales_qty, sales_return_qty, purchase_return_qty, closing_qty,
                  expected_closing_qty, stock_difference, stock_value, quantity_confidence,
                  movement_class, sales_days_90d, sales_qty_90d, stock_coverage_days,
                  suggested_reorder_qty, stock_alert_severity, calculation_version
           FROM inventory_products WHERE snapshot_key=? ORDER BY closing_qty DESC, product_name""",
        con,
        params=(snapshot_key,),
    )


def load_inventory_batches(con: sqlite3.Connection, snapshot_key: str) -> pd.DataFrame:
    """Load persisted inventory_batches rows for snapshot_key."""
    return pd.read_sql_query(
        """SELECT product_code, product_name, batch_number, expiry_date, days_to_expiry,
                  expiry_bucket, quantity, unit, purchase_date, supplier_code,
                  unit_cost, batch_value, quality_status
           FROM inventory_batches WHERE snapshot_key=?
           ORDER BY COALESCE(days_to_expiry, 999999), quantity DESC""",
        con,
        params=(snapshot_key,),
    )


def load_inventory_movements(
    con: sqlite3.Connection,
    snapshot_key: str,
    product_code: str | None = None,
    *,
    product_codes: list[str] | tuple[str, ...] | set[str] | None = None,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Load persisted inventory_movements rows enriched with product_name, customer_name, and supplier_name."""
    base_sql = """SELECT m.movement_date,
                         m.product_code,
                         COALESCE(NULLIF(TRIM(p.product_name), ''), m.product_code) AS product_name,
                         m.batch_number,
                         m.movement_type,
                         m.source_voucher,
                         m.quantity_in,
                         m.quantity_out,
                         m.signed_quantity,
                         m.unit,
                         m.customer_code,
                         m.supplier_code,
                         m.confidence
                  FROM inventory_movements m
                  LEFT JOIN inventory_products p
                    ON p.snapshot_key = m.snapshot_key AND p.product_code = m.product_code"""
    if product_code:
        df = pd.read_sql_query(
            f"{base_sql} WHERE m.snapshot_key=? AND m.product_code=? ORDER BY m.movement_date DESC, m.id DESC",
            con,
            params=(snapshot_key, product_code),
        )
    elif product_codes:
        clean_codes = sorted({str(c).strip() for c in product_codes if str(c or "").strip()})
        if not clean_codes:
            df = pd.DataFrame()
        else:
            placeholders = ",".join("?" for _ in clean_codes)
            df = pd.read_sql_query(
                f"{base_sql} WHERE m.snapshot_key=? AND TRIM(m.product_code) IN ({placeholders}) ORDER BY m.movement_date DESC, m.id DESC",
                con,
                params=[snapshot_key, *clean_codes],
            )
    else:
        df = pd.read_sql_query(
            f"{base_sql} WHERE m.snapshot_key=? ORDER BY m.movement_date DESC, m.id DESC LIMIT 1000",
            con,
            params=(snapshot_key,),
        )
    if df.empty:
        df["customer_name"] = pd.Series(dtype=str)
        df["supplier_name"] = pd.Series(dtype=str)
        return df

    party_names = _build_supplier_name_map(con, snapshot_key, archive_dir=archive_dir)
    prod_to_sup: dict[str, str] = {}
    try:
        for pcode, scode in con.execute(
            """SELECT product_code, supplier_code
               FROM inventory_movements
               WHERE snapshot_key=? AND movement_type='Purchase'
                 AND TRIM(COALESCE(supplier_code, '')) <> ''
               GROUP BY product_code, supplier_code
               ORDER BY SUM(quantity_in) DESC""",
            (snapshot_key,),
        ).fetchall():
            pk = str(pcode or "").strip()
            sk = str(scode or "").strip()
            if pk and sk and pk not in prod_to_sup:
                prod_to_sup[pk] = sk
    except sqlite3.Error:
        pass
    try:
        for pcode, scode in con.execute(
            """SELECT product_code, supplier_code
               FROM inventory_batches
               WHERE snapshot_key=? AND TRIM(COALESCE(supplier_code, '')) <> ''""",
            (snapshot_key,),
        ).fetchall():
            pk = str(pcode or "").strip()
            sk = str(scode or "").strip()
            if pk and sk and pk not in prod_to_sup:
                prod_to_sup[pk] = sk
    except sqlite3.Error:
        pass

    c_raw = df["customer_code"].fillna("").astype(str).str.strip()
    s_raw = df["supplier_code"].fillna("").astype(str).str.strip()
    eff_sup = s_raw.where(s_raw != "", df["product_code"].astype(str).str.strip().map(prod_to_sup).fillna(""))
    df["customer_name"] = c_raw.str.upper().map(party_names).fillna(c_raw)
    df["supplier_name"] = eff_sup.str.upper().map(party_names).fillna(eff_sup)
    return df


def build_purchase_order_proposals(
    con: sqlite3.Connection,
    snapshot_key: str,
    *,
    cfg: dict | None = None,
) -> pd.DataFrame:
    """
    Build Company Purchase Order (PO) proposals by joining inventory_products
    reorder quantities against product_commercial_catalog PRATE & unit metadata.
    """
    inv_df = load_inventory_products(con, snapshot_key)
    if inv_df.empty:
        return pd.DataFrame()
    reord = inv_df[pd.to_numeric(inv_df["suggested_reorder_qty"], errors="coerce").fillna(0.0) > 0].copy()
    if reord.empty:
        return pd.DataFrame()

    cat_df = pd.read_sql_query(
        """SELECT product_code, prate, rate_ptr, mrp, gcode, packing
           FROM product_commercial_catalog WHERE snapshot_key=?""",
        con,
        params=(snapshot_key,),
    )
    if not cat_df.empty:
        reord = reord.merge(cat_df, on="product_code", how="left")
    else:
        reord["prate"] = 0.0
        reord["rate_ptr"] = 0.0
        reord["mrp"] = 0.0
        reord["gcode"] = ""
        reord["packing"] = ""

    reord["prate"] = pd.to_numeric(reord["prate"], errors="coerce").fillna(0.0)
    reord["suggested_reorder_qty"] = pd.to_numeric(reord["suggested_reorder_qty"], errors="coerce").fillna(0.0)
    # Fallback estimate if PRATE missing: approximate unit cost from closing stock_value/closing_qty or 75% PTR
    close_q = pd.to_numeric(reord["closing_qty"], errors="coerce").astype(float)
    stock_v = pd.to_numeric(reord["stock_value"], errors="coerce").fillna(0.0).astype(float)
    unit_val = pd.Series(0.0, index=reord.index, dtype=float)
    pos_mask = close_q > 0
    unit_val.loc[pos_mask] = (stock_v.loc[pos_mask] / close_q.loc[pos_mask]).fillna(0.0)
    reord["est_purchase_rate"] = reord["prate"].where(
        reord["prate"] > 0,
        unit_val.where(unit_val > 0, pd.to_numeric(reord["rate_ptr"], errors="coerce").fillna(0.0) * 0.75),
    ).round(2)
    reord["est_po_value"] = (reord["suggested_reorder_qty"] * reord["est_purchase_rate"]).round(2)
    reord["gcode"] = reord["gcode"].fillna("").astype(str).replace("", "UNASSIGNED")
    reord = reord.sort_values(
        by=["stock_alert_severity", "est_po_value"],
        ascending=[True, False],
    ).reset_index(drop=True)
    return reord


def compute_batch_clearance_discounts(
    batches_df: pd.DataFrame | None,
    *,
    reference_date: str = "",
    cfg: dict | None = None,
) -> pd.DataFrame:
    """
    Apply Aaradhya stock dilution & clearance discount policy on positive-stock batches:
    - Purchased stock should be diluted within 60 days (else return or discount-sell)
    - Stock lying 60-90 days old -> 5% discount
    - Stock lying > 90 days old -> 8% discount
    - Expiry within 3 months (<= 90 days, not yet expired) -> 10% discount
    """
    if batches_df is None or batches_df.empty:
        return pd.DataFrame()

    br = (cfg or {}).get("business_rules", {})
    dilute_days = int(br.get("stock_dilution_max_days", 60) or 60)
    disc_60_90 = float(br.get("stock_age_60_90_discount_pct", 5.0) or 5.0)
    disc_90_plus = float(br.get("stock_age_90_plus_discount_pct", 8.0) or 8.0)
    disc_exp_3m = float(br.get("near_expiry_3m_discount_pct", 10.0) or 10.0)

    df = batches_df.copy()
    if "quantity" in df.columns:
        df = df[pd.to_numeric(df["quantity"], errors="coerce").fillna(0.0) > 0].copy()
    if df.empty:
        return df

    ref_ts = pd.to_datetime(reference_date, errors="coerce") if reference_date else pd.Timestamp.today()
    if pd.isna(ref_ts):
        ref_ts = pd.Timestamp.today()

    pur_ts = pd.to_datetime(df.get("purchase_date"), errors="coerce")
    age_days = (ref_ts.normalize() - pur_ts.dt.normalize()).dt.days

    days_exp = pd.to_numeric(df.get("days_to_expiry"), errors="coerce")
    exp_bucket = df.get("expiry_bucket", pd.Series("", index=df.index)).fillna("").astype(str)

    age_buckets: list[str] = []
    age_discs: list[float] = []
    exp_discs: list[float] = []
    rec_discs: list[float] = []
    rules: list[str] = []

    for i in df.index:
        ad = age_days.loc[i] if i in age_days.index else None
        de = days_exp.loc[i] if i in days_exp.index else None
        eb = exp_bucket.loc[i]

        if pd.notna(ad) and float(ad) >= 0:
            ad_i = int(ad)
            if ad_i > 90:
                ab = "> 90 days"
                a_d = disc_90_plus
            elif ad_i >= dilute_days:
                ab = "60-90 days"
                a_d = disc_60_90
            else:
                ab = "0-60 days"
                a_d = 0.0
        else:
            ab = "Unknown"
            a_d = 0.0

        is_expired = (eb == "Expired") or (pd.notna(de) and float(de) < 0)
        is_exp_3m = (not is_expired) and (
            eb in {"0-30 days", "31-60 days", "61-90 days"}
            or (pd.notna(de) and 0 <= float(de) <= 90)
        )
        e_d = disc_exp_3m if is_exp_3m else 0.0
        rec_d = max(a_d, e_d)

        if is_expired:
            rule = "Expired — Quarantine / Return to Supplier"
        elif e_d > 0 and e_d >= a_d:
            rule = f"{int(e_d)}% Disc (Expiry <= 3m)"
        elif a_d >= disc_90_plus:
            rule = f"{int(a_d)}% Disc (Stock > 90d)"
        elif a_d >= disc_60_90:
            rule = f"{int(a_d)}% Disc (Stock 60-90d — Return/Dilute)"
        else:
            rule = "Standard (<= 60d)"

        age_buckets.append(ab)
        age_discs.append(a_d)
        exp_discs.append(e_d)
        rec_discs.append(rec_d)
        rules.append(rule)

    df["stock_age_days"] = age_days.astype("Int64")
    df["stock_age_bucket"] = age_buckets
    df["age_discount_pct"] = age_discs
    df["expiry_discount_pct"] = exp_discs
    df["recommended_discount_pct"] = rec_discs
    df["clearance_rule"] = rules
    return df.sort_values(
        by=["recommended_discount_pct", "days_to_expiry", "stock_age_days"],
        ascending=[False, True, False],
        na_position="last",
    ).reset_index(drop=True)


def _build_supplier_name_map(
    con: sqlite3.Connection,
    snapshot_key: str,
    archive_dir: Path | None = None,
) -> dict[str, str]:
    """Resolve supplier/company codes (ORDNO) to human-readable names from DB and snapshot order.csv."""
    names: dict[str, str] = {}
    try:
        for code, cname in con.execute(
            "SELECT code, customer_name FROM customers WHERE snapshot_key=? AND TRIM(COALESCE(customer_name, '')) <> ''",
            (snapshot_key,),
        ).fetchall():
            k = str(code or "").strip().upper()
            v = str(cname or "").strip()
            if k and v:
                names[k] = v
    except sqlite3.Error:
        pass

    try:
        for code, cname in con.execute(
            "SELECT account_code, account_name FROM financial_customer_metrics WHERE TRIM(COALESCE(account_name, '')) <> ''"
        ).fetchall():
            k = str(code or "").strip().upper()
            v = str(cname or "").strip()
            if k and v and k not in names:
                names[k] = v
    except sqlite3.Error:
        pass

    if archive_dir is not None:
        try:
            row = con.execute(
                "SELECT source_file, sha256 FROM snapshots WHERE snapshot_key=?",
                (snapshot_key,),
            ).fetchone()
            if row:
                from core.database import load_snapshot_zip_bytes

                raw_zip = load_snapshot_zip_bytes(archive_dir, str(row[0]), str(row[1]))
                if raw_zip:
                    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                        ord_entry = next(
                            (n for n in zf.namelist() if n.lower().endswith("/order.csv") or n.lower() == "order.csv"),
                            None,
                        )
                        if ord_entry:
                            with zf.open(ord_entry) as fh:
                                reader = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", errors="ignore"))
                                for r in reader:
                                    k = str(r.get("ORDNO") or "").strip().upper()
                                    v = str(r.get("PARNAM") or "").strip()
                                    if k and v:
                                        names[k] = v
        except Exception:
            pass
    return names


def load_company_purchase_sale_movements(
    con: sqlite3.Connection,
    snapshot_key: str,
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Load movement rows enriched with resolved company name, item name, rates, and date/month/year."""
    df = pd.read_sql_query(
        """SELECT m.movement_date,
                  m.product_code,
                  COALESCE(NULLIF(TRIM(p.product_name), ''), m.product_code) AS product_name,
                  COALESCE(NULLIF(TRIM(p.category), ''), 'Uncategorized') AS category,
                  COALESCE(NULLIF(TRIM(m.unit), ''), COALESCE(p.unit, '')) AS unit,
                  COALESCE(NULLIF(TRIM(c.gcode), ''), '') AS gcode,
                  COALESCE(NULLIF(TRIM(m.supplier_code), ''), '') AS supplier_code,
                  m.movement_type,
                  m.quantity_in,
                  m.quantity_out,
                  COALESCE(c.prate, 0.0) AS prate,
                  COALESCE(c.rate_ptr, 0.0) AS rate_ptr
           FROM inventory_movements m
           LEFT JOIN inventory_products p
             ON p.snapshot_key = m.snapshot_key AND p.product_code = m.product_code
           LEFT JOIN product_commercial_catalog c
             ON c.snapshot_key = m.snapshot_key AND c.product_code = m.product_code
           WHERE m.snapshot_key = ?""",
        con,
        params=(snapshot_key,),
    )
    if df.empty:
        return df

    # Map each product_code to its primary supplier_code from Purchase movements
    purch_rows = df[(df["movement_type"].astype(str).str.strip() == "Purchase") & (df["supplier_code"].astype(str).str.strip() != "")]
    prod_to_sup: dict[str, str] = {}
    if not purch_rows.empty:
        top_sup = (
            purch_rows.groupby(["product_code", "supplier_code"], as_index=False)["quantity_in"]
            .sum()
            .sort_values("quantity_in", ascending=False)
            .drop_duplicates("product_code")
        )
        prod_to_sup = dict(zip(top_sup["product_code"].astype(str), top_sup["supplier_code"].astype(str)))

    sup_names = _build_supplier_name_map(con, snapshot_key, archive_dir=archive_dir)
    eff_sup = df["supplier_code"].astype(str).str.strip()
    eff_sup = eff_sup.where(eff_sup != "", df["product_code"].astype(str).map(prod_to_sup).fillna(""))
    resolved_sup_names = eff_sup.str.upper().map(sup_names).fillna("")

    df["supplier_code"] = eff_sup
    df["supplier_name"] = resolved_sup_names.where(resolved_sup_names != "", eff_sup).replace("", "UNASSIGNED")

    from core.sales_calculations import load_product_company_map

    prod_comp_map = load_product_company_map(con, archive_dir=archive_dir)
    pcodes_upper = df["product_code"].astype(str).str.strip().str.upper()
    gcodes_clean = df["gcode"].astype(str).str.strip()
    df["company_code"] = [
        prod_comp_map[pc][0] if pc in prod_comp_map else (gc.upper() if gc else "UNASSIGNED")
        for pc, gc in zip(pcodes_upper, gcodes_clean)
    ]
    df["company"] = [
        prod_comp_map[pc][1] if pc in prod_comp_map else (gc if gc else "UNASSIGNED")
        for pc, gc in zip(pcodes_upper, gcodes_clean)
    ]
    mtype = df["movement_type"].astype(str).str.strip()
    qin = pd.to_numeric(df["quantity_in"], errors="coerce").fillna(0.0)
    qout = pd.to_numeric(df["quantity_out"], errors="coerce").fillna(0.0)
    prate = pd.to_numeric(df["prate"], errors="coerce").fillna(0.0)
    ptr = pd.to_numeric(df["rate_ptr"], errors="coerce").fillna(0.0)

    df["purchase_qty"] = qin.where(mtype == "Purchase", 0.0)
    df["purchase_return_qty"] = qout.where(mtype == "Purchase Return", 0.0)
    df["net_purchase_qty"] = df["purchase_qty"] - df["purchase_return_qty"]
    df["est_purchase_value"] = (df["net_purchase_qty"] * prate).round(2)

    df["sale_qty"] = qout.where(mtype == "Sale", 0.0)
    df["sales_return_qty"] = qin.where(mtype == "Sales Return", 0.0)
    df["net_sale_qty"] = df["sale_qty"] - df["sales_return_qty"]
    df["cogs_value"] = (df["net_sale_qty"] * prate).round(2)

    dt = pd.to_datetime(df["movement_date"], errors="coerce")
    df["date"] = dt.dt.strftime("%Y-%m-%d").fillna(df["movement_date"].astype(str).str.slice(0, 10))
    df["month"] = dt.dt.strftime("%Y-%m").fillna(df["movement_date"].astype(str).str.slice(0, 7))
    df["year"] = dt.dt.strftime("%Y").fillna(df["movement_date"].astype(str).str.slice(0, 4))

    # Actual sale value from invoice_lines (dis.AMMMOUNT) allocated proportionally per (date, product_code)
    inv_lines_df = pd.read_sql_query(
        """SELECT invoice_date AS date,
                  product_code,
                  SUM(line_amount) AS actual_line_amount
           FROM invoice_lines
           WHERE snapshot_key = ?
           GROUP BY invoice_date, product_code""",
        con,
        params=(snapshot_key,),
    )
    if not inv_lines_df.empty:
        inv_lines_df["date"] = inv_lines_df["date"].astype(str).str.slice(0, 10)
        inv_lines_df["product_code"] = inv_lines_df["product_code"].astype(str).str.strip()
        df["product_code"] = df["product_code"].astype(str).str.strip()

        sale_totals = (
            df.groupby(["date", "product_code"], as_index=False)["sale_qty"]
            .sum()
            .rename(columns={"sale_qty": "_day_sale_qty"})
        )
        df = df.merge(sale_totals, on=["date", "product_code"], how="left")
        df = df.merge(inv_lines_df, on=["date", "product_code"], how="left")
        day_amt = pd.to_numeric(df["actual_line_amount"], errors="coerce").fillna(0.0)
        day_qty = pd.to_numeric(df["_day_sale_qty"], errors="coerce").fillna(0.0)
        share = (df["sale_qty"] / day_qty).where(day_qty > 0, 0.0)
        df["actual_sale_value"] = (day_amt * share).round(2)
        df.drop(columns=["_day_sale_qty", "actual_line_amount"], inplace=True)
    else:
        df["actual_sale_value"] = 0.0

    # Keep est_sale_value alias if any caller references it, backed by actual_sale_value
    df["est_sale_value"] = df["actual_sale_value"]
    return df


def compute_item_profitability(item_df: pd.DataFrame) -> pd.DataFrame:
    """Compute item gross profit using COGS of sold qty (net_sale_qty * PRATE) vs actual_sale_value."""
    out = item_df.copy()
    if out.empty:
        out["cogs_value"] = pd.Series(dtype=float)
        out["profit_value"] = pd.Series(dtype=float)
        out["profit_pct"] = pd.Series(dtype=float)
        out["profitability_status"] = pd.Series(dtype=str)
        return out

    sale_v = pd.to_numeric(out["actual_sale_value"], errors="coerce").fillna(0.0)
    purch_v = pd.to_numeric(out["est_purchase_value"], errors="coerce").fillna(0.0)
    net_sale_q = pd.to_numeric(out.get("net_sale_qty", 0.0), errors="coerce").fillna(0.0)
    net_purch_q = pd.to_numeric(out.get("net_purchase_qty", 0.0), errors="coerce").fillna(0.0)

    if "cogs_value" in out.columns:
        cogs_v = pd.to_numeric(out["cogs_value"], errors="coerce").fillna(0.0)
    else:
        cogs_v = pd.Series(0.0, index=out.index, dtype=float)

    # Fallback unit cost from est_purchase_value / net_purchase_qty when catalog PRATE was missing
    fallback_mask = (cogs_v <= 0.0) & (net_sale_q > 0.0) & (net_purch_q > 0.0) & (purch_v > 0.0)
    cogs_v.loc[fallback_mask] = (net_sale_q.loc[fallback_mask] * (purch_v.loc[fallback_mask] / net_purch_q.loc[fallback_mask])).round(2)

    has_cost = cogs_v > 0.0
    is_prof = has_cost & (sale_v > cogs_v)

    profit_val = (sale_v - cogs_v).where(is_prof, 0.0).round(2)
    profit_pct = pd.Series(float("nan"), index=out.index, dtype=float)
    profit_pct.loc[is_prof] = (((sale_v.loc[is_prof] - cogs_v.loc[is_prof]) / cogs_v.loc[is_prof]) * 100.0).round(2)

    status = pd.Series("Below Cost (Sale <= COGS)", index=out.index, dtype=str)
    status.loc[~has_cost & (sale_v > 0.0)] = "Cost (PRATE) Unavailable"
    status.loc[is_prof] = "Profitable"

    out["cogs_value"] = cogs_v.round(2)
    out["profit_value"] = profit_val
    out["profit_pct"] = profit_pct
    out["profitability_status"] = status
    return out


def _ensure_product_photos_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_photos (
            product_code TEXT PRIMARY KEY,
            product_name TEXT NOT NULL DEFAULT '',
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            image_blob BLOB NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT ''
        )"""
    )


def save_product_photo(
    con: sqlite3.Connection,
    *,
    product_code: str,
    product_name: str,
    filename: str,
    mime_type: str,
    image_bytes: bytes,
    updated_by: str = "",
) -> dict[str, Any]:
    """Persist or replace a product photo in SQLite (and trigger cloud sync)."""
    pcode = str(product_code or "").strip().upper()
    if not pcode:
        raise ValueError("product_code is required.")
    if not image_bytes:
        raise ValueError("Uploaded image is empty.")

    # Resize/compress large uploads using Pillow if available so SQLite stays fast
    final_bytes = image_bytes
    final_mime = str(mime_type or "image/jpeg").strip() or "image/jpeg"
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            if max(img.size) > 1200 or len(image_bytes) > 512_000:
                rgb = img.convert("RGB")
                rgb.thumbnail((1200, 1200))
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=85, optimize=True)
                final_bytes = buf.getvalue()
                final_mime = "image/jpeg"
    except Exception:
        pass

    _ensure_product_photos_table(con)
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO product_photos(product_code, product_name, filename, mime_type, image_blob, updated_at, updated_by)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(product_code) DO UPDATE SET
               product_name = excluded.product_name,
               filename = excluded.filename,
               mime_type = excluded.mime_type,
               image_blob = excluded.image_blob,
               updated_at = excluded.updated_at,
               updated_by = excluded.updated_by""",
        (pcode, str(product_name or ""), str(filename or f"{pcode}.jpg"), final_mime, final_bytes, now, str(updated_by or "")),
    )
    con.commit()
    try:
        from core.cloud_sync import trigger_cloud_sync_async

        row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(row[2] or "").strip() if row and len(row) >= 3 else ""
        if db_file and db_file != ":memory:":
            trigger_cloud_sync_async(db_file)
    except Exception:
        pass
    return {
        "product_code": pcode,
        "product_name": str(product_name or ""),
        "filename": str(filename or f"{pcode}.jpg"),
        "mime_type": final_mime,
        "size_bytes": len(final_bytes),
        "updated_at": now,
    }


def get_product_photo(con: sqlite3.Connection, product_code: str) -> dict[str, Any] | None:
    """Return stored photo row for a product_code, or None."""
    _ensure_product_photos_table(con)
    pcode = str(product_code or "").strip().upper()
    if not pcode:
        return None
    row = con.execute(
        """SELECT product_code, product_name, filename, mime_type, image_blob, updated_at, updated_by
           FROM product_photos WHERE UPPER(product_code)=?""",
        (pcode,),
    ).fetchone()
    if not row:
        return None
    return {
        "product_code": str(row[0]),
        "product_name": str(row[1]),
        "filename": str(row[2]),
        "mime_type": str(row[3]),
        "image_blob": bytes(row[4]),
        "updated_at": str(row[5]),
        "updated_by": str(row[6]),
    }


def delete_product_photo(con: sqlite3.Connection, product_code: str) -> bool:
    """Delete a product photo by product_code."""
    _ensure_product_photos_table(con)
    pcode = str(product_code or "").strip().upper()
    cur = con.execute("DELETE FROM product_photos WHERE UPPER(product_code)=?", (pcode,))
    con.commit()
    try:
        from core.cloud_sync import trigger_cloud_sync_async

        row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(row[2] or "").strip() if row and len(row) >= 3 else ""
        if db_file and db_file != ":memory:":
            trigger_cloud_sync_async(db_file)
    except Exception:
        pass
    return cur.rowcount > 0


def list_product_photos(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all uploaded product photos ordered by most recently updated."""
    _ensure_product_photos_table(con)
    rows = con.execute(
        """SELECT product_code, product_name, filename, mime_type, image_blob, updated_at, updated_by
           FROM product_photos ORDER BY updated_at DESC"""
    ).fetchall()
    return [
        {
            "product_code": str(r[0]),
            "product_name": str(r[1]),
            "filename": str(r[2]),
            "mime_type": str(r[3]),
            "image_blob": bytes(r[4]),
            "updated_at": str(r[5]),
            "updated_by": str(r[6]),
        }
        for r in rows
    ]


def load_company_product_catalog(
    con: sqlite3.Connection,
    snapshot_key: str,
    *,
    companies: list[str] | tuple[str, ...] | None = None,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Return products with company, mrp, packing (pack size), rate_ptr, prate, and balance_qty."""
    df = pd.read_sql_query(
        """SELECT c.product_code,
                  COALESCE(NULLIF(TRIM(c.product_name), ''), COALESCE(p.product_name, c.product_code)) AS product_name,
                  COALESCE(NULLIF(TRIM(c.packing), ''), '') AS packing,
                  COALESCE(NULLIF(TRIM(c.unit), ''), COALESCE(p.unit, '')) AS unit,
                  COALESCE(c.mrp, 0.0) AS mrp,
                  COALESCE(c.rate_ptr, 0.0) AS rate_ptr,
                  COALESCE(c.prate, 0.0) AS prate,
                  COALESCE(NULLIF(TRIM(c.gcode), ''), '') AS gcode,
                  COALESCE(c.balance_qty, COALESCE(p.closing_qty, 0.0)) AS balance_qty
           FROM product_commercial_catalog c
           LEFT JOIN inventory_products p
             ON p.snapshot_key = c.snapshot_key AND p.product_code = c.product_code
           WHERE c.snapshot_key = ?
           ORDER BY product_name""",
        con,
        params=(snapshot_key,),
    )
    if df.empty:
        df = pd.read_sql_query(
            """SELECT product_code,
                      COALESCE(NULLIF(TRIM(product_name), ''), product_code) AS product_name,
                      '' AS packing,
                      COALESCE(unit, '') AS unit,
                      0.0 AS mrp,
                      0.0 AS rate_ptr,
                      0.0 AS prate,
                      COALESCE(category, '') AS gcode,
                      COALESCE(closing_qty, 0.0) AS balance_qty
               FROM inventory_products
               WHERE snapshot_key = ?
               ORDER BY product_name""",
            con,
            params=(snapshot_key,),
        )
    if df.empty:
        return df

    from core.sales_calculations import load_product_company_map

    prod_comp_map = load_product_company_map(con, archive_dir=archive_dir)
    pcodes_upper = df["product_code"].astype(str).str.strip().str.upper()
    gcodes_clean = df["gcode"].astype(str).str.strip()
    df["company_code"] = [
        prod_comp_map[pc][0] if pc in prod_comp_map else (gc.upper() if gc else "UNASSIGNED")
        for pc, gc in zip(pcodes_upper, gcodes_clean)
    ]
    df["company"] = [
        prod_comp_map[pc][1] if pc in prod_comp_map else (gc if gc else "UNASSIGNED")
        for pc, gc in zip(pcodes_upper, gcodes_clean)
    ]
    if companies:
        allowed = {str(c or "").strip().upper() for c in companies if str(c or "").strip()}
        mask = (
            df["company"].astype(str).str.strip().str.upper().isin(allowed)
            | df["company_code"].astype(str).str.strip().str.upper().isin(allowed)
        )
        df = df[mask].reset_index(drop=True)
    return df


def _resize_image_bytes_for_export(blob: bytes, max_px: int = 120) -> io.BytesIO | None:
    """Convert any stored image blob into a compact PNG BytesIO for PDF/Excel embedding."""
    if not blob:
        return None
    try:
        from PIL import Image as PilImage

        with PilImage.open(io.BytesIO(blob)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((max_px, max_px))
            out = io.BytesIO()
            rgb.save(out, format="PNG")
            out.seek(0)
            return out
    except Exception:
        return None


def export_product_catalog_excel_bytes(
    df: pd.DataFrame,
    photo_map: dict[str, dict[str, Any]],
) -> bytes:
    """Export product catalog DataFrame with embedded product images as an .xlsx byte stream."""
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XlImage
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Product Catalog"

    headers = [
        "Image",
        "Company",
        "Product Code",
        "Product Name",
        "Pack Size",
        "MRP",
        "Rate (PTR)",
        "Purchase Rate",
        "Stock",
    ]
    ws.append(headers)
    hdr_fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
    hdr_font = Font(bold=True, color="FFFFFF")
    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(vertical="center")

    ws.column_dimensions["A"].width = 13
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 34
    ws.column_dimensions["E"].width = 14
    ws.column_dimensions["F"].width = 12
    ws.column_dimensions["G"].width = 12
    ws.column_dimensions["H"].width = 14
    ws.column_dimensions["I"].width = 10

    _img_refs: list[io.BytesIO] = []
    for row_idx, r in enumerate(df.to_dict("records"), start=2):
        pcode = str(r.get("product_code") or "").strip().upper()
        pname = str(r.get("product_name") or pcode)
        pack = str(r.get("packing") or "").strip() or str(r.get("unit") or "")
        ws.append(
            [
                "",
                str(r.get("company") or ""),
                pcode,
                pname,
                pack,
                round(float(r.get("mrp") or 0.0), 2),
                round(float(r.get("rate_ptr") or 0.0), 2),
                round(float(r.get("prate") or 0.0), 2),
                round(float(r.get("balance_qty") or 0.0), 2),
            ]
        )
        for col_idx in range(1, len(headers) + 1):
            ws.cell(row=row_idx, column=col_idx).alignment = Alignment(vertical="center", wrap_text=True)

        ph = photo_map.get(pcode)
        if ph is not None:
            bio = _resize_image_bytes_for_export(ph.get("image_blob", b""), max_px=72)
            if bio is not None:
                _img_refs.append(bio)
                xl_img = XlImage(bio)
                xl_img.width = 56
                xl_img.height = 56
                ws.row_dimensions[row_idx].height = 46
                ws.add_image(xl_img, f"A{row_idx}")
                continue
        ws.row_dimensions[row_idx].height = 24

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_product_catalog_pdf_bytes(
    df: pd.DataFrame,
    photo_map: dict[str, dict[str, Any]],
    *,
    title: str = "Aaradhya Product Catalog",
) -> bytes:
    """Export product catalog DataFrame with embedded product images as a PDF byte stream."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Image as RlImage
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=24, rightMargin=24, topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()
    elements: list[Any] = [
        Paragraph(f"<b>{title}</b>", styles["Title"]),
        Paragraph(f"Total Products: {len(df):,} | Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}", styles["Normal"]),
        Spacer(1, 12),
    ]

    table_data: list[list[Any]] = [
        ["Image", "Product & Company", "Pack", "MRP", "Rate (PTR)", "Stock"]
    ]
    _img_refs: list[io.BytesIO] = []
    for r in df.to_dict("records"):
        pcode = str(r.get("product_code") or "").strip().upper()
        pname = str(r.get("product_name") or pcode)
        comp = str(r.get("company") or "")
        pack = str(r.get("packing") or "").strip() or str(r.get("unit") or "—")
        mrp = float(r.get("mrp") or 0.0)
        ptr = float(r.get("rate_ptr") or 0.0)
        bal = float(r.get("balance_qty") or 0.0)

        img_cell: Any = Paragraph("<font size=8 color='#64748B'>No Photo</font>", styles["Normal"])
        ph = photo_map.get(pcode)
        if ph is not None:
            bio = _resize_image_bytes_for_export(ph.get("image_blob", b""), max_px=96)
            if bio is not None:
                _img_refs.append(bio)
                img_cell = RlImage(bio, width=42, height=42)

        desc_cell = Paragraph(
            f"<b>{pname}</b><br/><font size=8 color='#475569'>{comp} · {pcode}</font>",
            styles["Normal"],
        )
        table_data.append(
            [
                img_cell,
                desc_cell,
                Paragraph(pack, styles["Normal"]),
                Paragraph(f"Rs.{mrp:,.2f}", styles["Normal"]),
                Paragraph(f"Rs.{ptr:,.2f}", styles["Normal"]),
                Paragraph(f"{bal:,.0f}", styles["Normal"]),
            ]
        )

    tbl = Table(table_data, colWidths=[56, 220, 62, 68, 72, 50], repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1D4ED8")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(tbl)
    doc.build(elements)
    return buf.getvalue()
