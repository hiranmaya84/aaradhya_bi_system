"""Phase 4 Sales Representative Intelligence, Coverage, Productive Visit Attribution & Normalized Scorecard."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from core.data_quality import record_calculation_audit
from core.sales_calculations import compute_visit_conversion

REP_CALC_VERSION = "2.0.0"


def classify_rep_band(score: float | None) -> str:
    """Map normalized 0-100 rep scorecard score to Section 10.5 performance bands."""
    if score is None or pd.isna(score):
        return "Data insufficient"
    val = float(score)
    if val >= 85.0:
        return "Top performer"
    if val >= 70.0:
        return "Strong"
    if val >= 55.0:
        return "On track"
    return "Improvement needed"


def filter_dataframe_for_rep_role(
    df: pd.DataFrame,
    *,
    current_user: dict | None,
    rep_col: str = "salesman_code",
) -> pd.DataFrame:
    """
    Enforce Section 15.2 / P4-13 Sales Representative scope restrictions cleanly.
    Managers, Management, and Administrators view all rows; Sales Representatives view only their own.
    """
    if df is None or df.empty or not current_user:
        return df
    if str(current_user.get("role", "")) != "Sales Representative":
        return df
    allowed_ids = {
        str(current_user.get("username", "")).strip().lower(),
        str(current_user.get("display_name", "")).strip().lower(),
    } - {""}
    if not allowed_ids or rep_col not in df.columns:
        return df.iloc[0:0].copy()
    mask = df[rep_col].fillna("").astype(str).str.strip().str.lower().isin(allowed_ids)
    return df[mask].copy()


def compute_rep_scorecard(
    *,
    cust_df: pd.DataFrame,
    invdf: pd.DataFrame,
    visits_df: pd.DataFrame,
    followups_df: pd.DataFrame,
    assignments_df: pd.DataFrame,
    targets_df: pd.DataFrame | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    marg_rep_map: dict[str, str] | None = None,
    cutoff_date: str = "",
    window_days: int = 14,
    cfg: dict | None = None,
) -> pd.DataFrame:
    """
    Compute per-representative performance metrics and normalized weighted scorecard (30/20/15/10/15/10).
    Unmapped customers/transactions always route cleanly to 'Unassigned' (P4-02).
    """
    sc_cfg = (cfg or {}).get("rep_scorecard", {})
    w_sales = float(sc_cfg.get("weight_sales_achievement", 30))
    w_cov = float(sc_cfg.get("weight_customer_coverage", 20))
    w_prod = float(sc_cfg.get("weight_productive_visit", 15))
    w_acq = float(sc_cfg.get("weight_acquisition_reactivation", 10))
    w_coll = float(sc_cfg.get("weight_collection_performance", 15))
    w_fup = float(sc_cfg.get("weight_followup_completion", 10))

    # Build strict customer -> rep map (BI assignments take precedence, then explicit Marg MR if provided)
    cust_rep_map: dict[str, str] = {}
    if marg_rep_map:
        for k, v in marg_rep_map.items():
            if str(k).strip() and str(v).strip():
                cust_rep_map[str(k).strip().upper()] = str(v).strip()
    if assignments_df is not None and not assignments_df.empty:
        for _, r in assignments_df.iterrows():
            ccode = str(r.get("customer_code", "")).strip().upper()
            rname = str(r.get("assigned_rep", "")).strip()
            if ccode and rname:
                cust_rep_map[ccode] = rname

    # Productive visit conversion using transparent conversion window (duplicate visits deduplicated cleanly)
    active_visits = (
        visits_df[visits_df["status"] != "Cancelled"].copy()
        if visits_df is not None and not visits_df.empty and "status" in visits_df.columns
        else pd.DataFrame()
    )
    if not active_visits.empty and invdf is not None and not invdf.empty:
        eff_cutoff = cutoff_date or str(pd.to_datetime(invdf["invoice_date"], errors="coerce").max().strftime("%Y-%m-%d"))
        conv_res = compute_visit_conversion(
            invdf,
            active_visits,
            eff_cutoff,
            lookahead_days=int(window_days),
            cust_df=cust_df,
        )
        visit_detail = conv_res.get("visit_out", pd.DataFrame())
    else:
        visit_detail = pd.DataFrame()

    # Collect all distinct representatives + Unassigned
    reps: set[str] = set(cust_rep_map.values())
    if visits_df is not None and not visits_df.empty and "representative" in visits_df.columns:
        reps.update(
            str(v).strip() for v in visits_df["representative"].dropna().tolist() if str(v).strip()
        )
    if targets_df is not None and not targets_df.empty and "target_scope" in targets_df.columns:
        rep_tgts = targets_df[targets_df["target_scope"] == "Representative"]
        reps.update(str(v).strip() for v in rep_tgts["scope_value"].dropna().tolist() if str(v).strip())
    reps.add("Unassigned")

    # Pre-index invoices
    iv = invdf.copy() if invdf is not None and not invdf.empty else pd.DataFrame(columns=["customer_code", "invoice_key", "final_amount"])
    if not iv.empty:
        iv["cust_u"] = iv["customer_code"].fillna("").astype(str).str.strip().str.upper()
        iv["rep_owner"] = iv["cust_u"].map(cust_rep_map).fillna("Unassigned")

    # Verified reconciled customer metrics (if any)
    has_verified_fin = (
        fin_metrics_df is not None
        and not fin_metrics_df.empty
        and "reconciliation_status" in fin_metrics_df.columns
        and (fin_metrics_df["reconciliation_status"] == "Reconciled").any()
    )

    rows: list[dict[str, Any]] = []
    for rep in sorted(reps, key=lambda x: (x == "Unassigned", x)):
        assigned_codes = {c for c, rname in cust_rep_map.items() if rname == rep}
        assigned_n = len(assigned_codes)

        # Sales metrics for rep
        rep_iv = iv[iv["rep_owner"] == rep] if not iv.empty else pd.DataFrame()
        val_sales = float(rep_iv["final_amount"].sum()) if not rep_iv.empty else 0.0
        inv_cnt = int(rep_iv["invoice_key"].nunique()) if not rep_iv.empty else 0
        sales_cust_cnt = int(rep_iv["cust_u"].nunique()) if not rep_iv.empty else 0

        # Visits & productive conversion
        if visits_df is not None and not visits_df.empty:
            rep_v = visits_df[
                (visits_df["representative"].fillna("").astype(str).str.strip() == rep)
                & (visits_df["status"] != "Cancelled")
            ]
            visited_cust_n = int(rep_v["customer_code"].astype(str).str.strip().str.upper().nunique()) if not rep_v.empty else 0
            total_rep_visits = len(rep_v)
        else:
            visited_cust_n = 0
            total_rep_visits = 0

        if not visit_detail.empty:
            rep_vd = visit_detail[visit_detail["representative"].fillna("").astype(str).str.strip() == rep]
            prod_visits = int((rep_vd["subsequent_invoices"] > 0).sum()) if not rep_vd.empty else 0
            assoc_sales = float(rep_vd["subsequent_sales"].sum()) if not rep_vd.empty else 0.0
            n_completed_vd = len(rep_vd)
        else:
            prod_visits = 0
            assoc_sales = 0.0
            n_completed_vd = 0

        cov_pct = round((visited_cust_n / assigned_n * 100.0), 1) if assigned_n > 0 else (None if rep == "Unassigned" else 0.0)
        prod_pct = round((prod_visits / n_completed_vd * 100.0), 1) if n_completed_vd > 0 else None
        sales_per_prod = round((assoc_sales / prod_visits), 2) if prod_visits > 0 else None

        # Follow-up completion
        if followups_df is not None and not followups_df.empty and "assigned_to" in followups_df.columns:
            rep_f = followups_df[
                (followups_df["assigned_to"].fillna("").astype(str).str.strip() == rep)
                & (followups_df["status"] != "Cancelled")
            ]
            if not rep_f.empty:
                f_comp = int((rep_f["status"] == "Completed").sum())
                fup_pct: float | None = round((f_comp / len(rep_f) * 100.0), 1)
            else:
                fup_pct = None
        else:
            fup_pct = None

        # Target achievement (P4-11: None when no target)
        tgt_sales_sum = 0.0
        visit_tgt_sum = 0.0
        if targets_df is not None and not targets_df.empty:
            rt = targets_df[
                (targets_df["target_scope"] == "Representative")
                & (targets_df["scope_value"].fillna("").astype(str).str.strip() == rep)
            ]
            if not rt.empty:
                tgt_sales_sum = float(rt["target_sales"].sum())
                visit_tgt_sum = float(rt["target_visits"].sum())
        tgt_ach_pct = round(min(150.0, val_sales / tgt_sales_sum * 100.0), 1) if tgt_sales_sum > 0 else None

        # Acquisition / Reactivation share among assigned customers
        acq_score: float | None = None
        if cust_df is not None and not cust_df.empty and assigned_codes:
            sub_c = cust_df[cust_df["code"].astype(str).str.upper().isin(assigned_codes)]
            if not sub_c.empty:
                growth_cnt = int(sub_c["segment"].isin(["Growth customer", "Core regular"]).sum())
                acq_score = round((growth_cnt / len(sub_c) * 100.0), 1)

        # Collection performance (gated to verified reconciled accounts only)
        coll_score: float | None = None
        if has_verified_fin and assigned_codes:
            sub_f = fin_metrics_df[
                (fin_metrics_df["reconciliation_status"] == "Reconciled")
                & (fin_metrics_df["account_code"].astype(str).str.upper().isin(assigned_codes))
            ]
            if not sub_f.empty:
                punct = pd.to_numeric(sub_f["payment_punctuality_pct"], errors="coerce").dropna()
                if not punct.empty:
                    coll_score = round(float(punct.mean()), 1)

        # Normalized weighted scorecard (P4-12)
        weighted_parts: list[tuple[float, float]] = []
        if tgt_ach_pct is not None:
            weighted_parts.append((min(100.0, tgt_ach_pct), w_sales))
        if cov_pct is not None and assigned_n > 0:
            weighted_parts.append((min(100.0, cov_pct), w_cov))
        if prod_pct is not None:
            weighted_parts.append((min(100.0, prod_pct), w_prod))
        if acq_score is not None:
            weighted_parts.append((min(100.0, acq_score), w_acq))
        if coll_score is not None:
            weighted_parts.append((min(100.0, coll_score), w_coll))
        if fup_pct is not None:
            weighted_parts.append((min(100.0, fup_pct), w_fup))

        total_avail_w = sum(w for _, w in weighted_parts)
        if total_avail_w > 0 and rep != "Unassigned":
            rep_score: float | None = round(sum(val * w for val, w in weighted_parts) / total_avail_w, 1)
        else:
            rep_score = None

        rows.append(
            {
                "salesman_code": rep,
                "assigned_customer_count": assigned_n,
                "visited_customer_count": visited_cust_n,
                "total_visits": total_rep_visits,
                "productive_visit_count": prod_visits,
                "sales_customer_count": sales_cust_cnt,
                "validated_sales": round(val_sales, 2),
                "invoice_count": inv_cnt,
                "customer_coverage_pct": 0.0 if cov_pct is None else float(cov_pct),
                "visit_productivity_pct": prod_pct,
                "sales_per_productive_visit": sales_per_prod,
                "sales_target": round(tgt_sales_sum, 2) if tgt_sales_sum > 0 else None,
                "target_achievement_pct": tgt_ach_pct,
                "collection_score_pct": coll_score,
                "followup_completion_pct": fup_pct,
                "visit_target": visit_tgt_sum if visit_tgt_sum > 0 else None,
                "rep_score": rep_score,
                "rep_band": classify_rep_band(rep_score),
                "available_weight_pct": round(total_avail_w, 1),
            }
        )

    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(
            ["validated_sales", "assigned_customer_count"], ascending=[False, False]
        ).reset_index(drop=True)
    return out


def save_rep_performance_metrics(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    rep_df: pd.DataFrame,
    period_start: str,
    period_end: str,
    run_by: str = "system",
) -> None:
    """Persist computed rep_performance_metrics deterministically for snapshot_key."""
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        "DELETE FROM rep_performance_metrics WHERE snapshot_key=? AND period_start=? AND period_end=?",
        (snapshot_key, period_start, period_end),
    )
    if not rep_df.empty:
        con.executemany(
            """INSERT INTO rep_performance_metrics
               (snapshot_key, salesman_code, period_start, period_end,
                assigned_customer_count, visited_customer_count, productive_visit_count,
                sales_customer_count, validated_sales, invoice_count, collection_amount,
                collection_target, visit_target, customer_coverage_pct, visit_productivity_pct,
                sales_per_productive_visit, target_achievement_pct, rep_score, rep_band,
                calculation_version, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    snapshot_key,
                    str(r["salesman_code"]),
                    period_start,
                    period_end,
                    int(r["assigned_customer_count"]),
                    int(r["visited_customer_count"]),
                    int(r["productive_visit_count"]),
                    int(r["sales_customer_count"]),
                    float(r["validated_sales"]),
                    int(r["invoice_count"]),
                    None if pd.isna(r["visit_target"]) else float(r["visit_target"]),
                    float(r["customer_coverage_pct"]),
                    None if pd.isna(r["visit_productivity_pct"]) else float(r["visit_productivity_pct"]),
                    None if pd.isna(r["sales_per_productive_visit"]) else float(r["sales_per_productive_visit"]),
                    None if pd.isna(r["target_achievement_pct"]) else float(r["target_achievement_pct"]),
                    None if pd.isna(r["rep_score"]) else float(r["rep_score"]),
                    str(r["rep_band"]),
                    REP_CALC_VERSION,
                    now,
                )
                for _, r in rep_df.iterrows()
            ],
        )
    con.commit()
    record_calculation_audit(
        con,
        snapshot_key=snapshot_key,
        module="Sales Representative Intelligence",
        calculation_name="rep_scorecard",
        calculation_version=REP_CALC_VERSION,
        source_table="invoice_sales + field_visits + customer_assignments",
        source_row_count=len(rep_df),
        excluded_row_count=0,
        run_status="Success",
        run_by=run_by,
    )
