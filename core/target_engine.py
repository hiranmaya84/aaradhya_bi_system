"""Sales representative & territory quota targets and mdis.FINAL attainment tracking."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pandas as pd

from core.auth import require_permission
from core.database import log_audit_event

TARGET_SCOPES = ("Representative", "Territory")
TARGET_PERIOD_TYPES = ("Monthly", "Quarterly")


def _normalize_period_label(period_type: str, period_label: str) -> str:
    clean = str(period_label or "").strip().upper()
    if period_type == "Quarterly" and len(clean) == 6 and clean[:4].isdigit() and clean[4] == "Q" and clean[5] in "1234":
        return f"{clean[:4]}-Q{clean[5]}"
    return clean


def upsert_sales_target(
    con: sqlite3.Connection,
    *,
    target_scope: str,
    scope_value: str,
    period_type: str,
    period_label: str,
    target_sales: float,
    target_visits: int = 0,
    notes: str = "",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Create or update a sales & visit target for a representative or territory."""
    acting_user = require_permission(con, acting_user_id, "manage_targets")
    eff_actor = (actor or acting_user["username"]).strip()

    if target_scope not in TARGET_SCOPES:
        raise ValueError(f"target_scope must be one of {TARGET_SCOPES}.")
    if period_type not in TARGET_PERIOD_TYPES:
        raise ValueError(f"period_type must be one of {TARGET_PERIOD_TYPES}.")
    clean_val = str(scope_value or "").strip()
    clean_period = _normalize_period_label(period_type, period_label)
    if not clean_val:
        raise ValueError("Target scope value (representative or territory name) is required.")
    if not clean_period:
        raise ValueError("Period label (e.g. 2026-10 or 2026-Q3) is required.")
    if float(target_sales) <= 0:
        raise ValueError("Target sales (₹) must be positive.")

    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO sales_targets
           (target_scope, scope_value, period_type, period_label, target_sales,
            target_visits, notes, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(target_scope, scope_value, period_type, period_label) DO UPDATE SET
               target_sales = excluded.target_sales,
               target_visits = excluded.target_visits,
               notes = excluded.notes,
               updated_at = excluded.updated_at""",
        (
            target_scope,
            clean_val,
            period_type,
            clean_period,
            float(target_sales),
            max(0, int(target_visits)),
            notes.strip(),
            eff_actor,
            now,
            now,
        ),
    )
    row = con.execute(
        """SELECT target_id FROM sales_targets
           WHERE target_scope=? AND scope_value=? AND period_type=? AND period_label=?""",
        (target_scope, clean_val, period_type, clean_period),
    ).fetchone()
    tid = int(row[0])
    log_audit_event(
        con,
        actor=eff_actor,
        action="sales_target_saved",
        entity_type="sales_target",
        entity_id=str(tid),
        details={
            "scope": target_scope,
            "value": clean_val,
            "period": clean_period,
            "target_sales": float(target_sales),
        },
    )
    con.commit()
    return tid


def delete_sales_target(
    con: sqlite3.Connection,
    target_id: int,
    *,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Delete an existing sales target record."""
    acting_user = require_permission(con, acting_user_id, "manage_targets")
    eff_actor = (actor or acting_user["username"]).strip()
    con.execute("DELETE FROM sales_targets WHERE target_id=?", (int(target_id),))
    log_audit_event(
        con,
        actor=eff_actor,
        action="sales_target_deleted",
        entity_type="sales_target",
        entity_id=str(target_id),
    )
    con.commit()


def load_sales_targets(con: sqlite3.Connection) -> pd.DataFrame:
    """Load all persisted sales targets ordered newest first."""
    return pd.read_sql_query(
        """SELECT target_id, target_scope, scope_value, period_type, period_label,
                  target_sales, target_visits, notes, created_by, updated_at
           FROM sales_targets
           ORDER BY period_label DESC, target_scope, scope_value""",
        con,
    )


def compute_target_attainment(
    targets_df: pd.DataFrame,
    invdf: pd.DataFrame,
    assignments_df: pd.DataFrame,
    visits_df: pd.DataFrame,
    cust_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    Evaluate target attainment against validated mdis.FINAL invoices attributed strictly via
    customer_assignments (or customer location for Territory targets when unassigned) and field_visits.
    """
    cols = [
        "target_id",
        "target_scope",
        "scope_value",
        "period_type",
        "period_label",
        "assigned_customers",
        "target_sales",
        "actual_sales_final",
        "variance_sales",
        "attainment_pct",
        "target_visits",
        "completed_visits",
        "visit_attainment_pct",
        "status_band",
    ]
    if targets_df is None or targets_df.empty:
        return pd.DataFrame(columns=cols)

    rep_map: dict[str, str] = {}
    terr_map: dict[str, str] = {}
    if cust_df is not None and not cust_df.empty:
        for _, cr in cust_df.iterrows():
            loc = str(cr.get("location", "") or "").strip()
            if loc:
                terr_map[str(cr["code"])] = loc
    if assignments_df is not None and not assignments_df.empty:
        for _, ar in assignments_df.iterrows():
            cc = str(ar["customer_code"])
            rep = str(ar.get("assigned_rep", "") or "").strip()
            terr = str(ar.get("territory", "") or "").strip()
            if rep:
                rep_map[cc] = rep
            if terr:
                terr_map[cc] = terr

    inv = invdf.copy() if invdf is not None and not invdf.empty else pd.DataFrame()
    if not inv.empty:
        inv["inv_dt"] = pd.to_datetime(inv["invoice_date"], errors="coerce")
        inv = inv[inv["inv_dt"].notna()].copy()
        inv["month_label"] = inv["inv_dt"].dt.to_period("M").astype(str)
        inv["quarter_label"] = inv["inv_dt"].dt.year.astype(str) + "-Q" + inv["inv_dt"].dt.quarter.astype(str)
        inv["rep_owner"] = inv["customer_code"].map(rep_map).fillna("")
        inv["terr_owner"] = inv["customer_code"].map(terr_map).fillna("")

    vis = visits_df.copy() if visits_df is not None and not visits_df.empty else pd.DataFrame()
    if not vis.empty:
        vis["v_dt"] = pd.to_datetime(vis["visit_date"], errors="coerce")
        vis = vis[(vis["status"] == "Completed") & vis["v_dt"].notna()].copy()
        vis["month_label"] = vis["v_dt"].dt.to_period("M").astype(str)
        vis["quarter_label"] = vis["v_dt"].dt.year.astype(str) + "-Q" + vis["v_dt"].dt.quarter.astype(str)

    rows: list[dict] = []
    for _, tr in targets_df.iterrows():
        scope = str(tr["target_scope"])
        val = str(tr["scope_value"]).strip()
        ptype = str(tr["period_type"])
        plabel = _normalize_period_label(ptype, str(tr["period_label"]))
        t_sales = float(tr["target_sales"])
        t_visits = int(tr.get("target_visits") or 0)

        pcol = "month_label" if ptype == "Monthly" else "quarter_label"
        owner_col = "rep_owner" if scope == "Representative" else "terr_owner"
        val_norm = val.lower()

        owner_dict = rep_map if scope == "Representative" else terr_map
        assigned_cnt = sum(1 for v in owner_dict.values() if v.strip().lower() == val_norm)

        actual_sales = 0.0
        if not inv.empty:
            sub_i = inv[
                (inv[pcol].str.upper() == plabel)
                & (inv[owner_col].fillna("").astype(str).str.strip().str.lower() == val_norm)
            ]
            actual_sales = float(sub_i["final_amount"].sum())

        completed_vis = 0
        if not vis.empty:
            v_col = "representative" if scope == "Representative" else "territory"
            sub_v = vis[
                (vis[pcol].str.upper() == plabel)
                & (vis[v_col].fillna("").astype(str).str.strip().str.lower() == val_norm)
            ]
            completed_vis = int(len(sub_v))

        att_pct = round(actual_sales / t_sales * 100.0, 1) if t_sales > 0 else 0.0
        vis_att = round(completed_vis / t_visits * 100.0, 1) if t_visits > 0 else None
        if att_pct >= 100.0:
            band = "Achieved"
        elif att_pct >= 80.0:
            band = "On pace / Near target"
        else:
            band = "Behind target"

        rows.append(
            {
                "target_id": int(tr["target_id"]),
                "target_scope": scope,
                "scope_value": val,
                "period_type": ptype,
                "period_label": plabel,
                "assigned_customers": assigned_cnt,
                "target_sales": round(t_sales, 2),
                "actual_sales_final": round(actual_sales, 2),
                "variance_sales": round(actual_sales - t_sales, 2),
                "attainment_pct": att_pct,
                "target_visits": t_visits,
                "completed_visits": completed_vis,
                "visit_attainment_pct": vis_att,
                "status_band": band,
            }
        )

    return pd.DataFrame(rows, columns=cols)


def compute_business_targets_and_collection_kpis(
    invdf: pd.DataFrame | None,
    fin_metrics_df: pd.DataFrame | None,
    *,
    cutoff_date: str = "",
    cfg: dict | None = None,
) -> dict:
    """
    Compute monthly TARGET SALE, FY2627 annual target (monthly * 12), and monthly COLLECTION TARGET:
    - Total Collection Target = Debtors outstanding > 30 days (31-60 + 61-90 + 90+)
    - Smooth-Run Clearance = Outstandings > 60 days (61-90 + 90+, target = 0)
    - Must Collect Value = Outstandings > 90 days (90+)
    """
    br = (cfg or {}).get("business_rules", {})
    monthly_target = float(br.get("monthly_sales_target", 900000.0) or 900000.0)
    fy_months = int(br.get("fy_target_months", 12) or 12)
    fy_target = round(monthly_target * fy_months, 2)

    ref_ts = pd.to_datetime(cutoff_date, errors="coerce") if cutoff_date else pd.NaT
    if pd.isna(ref_ts) and invdf is not None and not invdf.empty and "invoice_date" in invdf.columns:
        ref_ts = pd.to_datetime(invdf["invoice_date"], errors="coerce").max()
    if pd.isna(ref_ts):
        ref_ts = pd.Timestamp.today()

    cur_month_label = ref_ts.strftime("%Y-%m")
    # Indian FY (Apr - Mar): e.g. Apr 2026..Mar 2027 -> FY2627
    fy_start_year = ref_ts.year if ref_ts.month >= 4 else ref_ts.year - 1
    fy_end_year = fy_start_year + 1
    derived_fy_label = f"FY{str(fy_start_year)[-2:]}{str(fy_end_year)[-2:]}"
    fy_label = str(br.get("fy_label") or derived_fy_label)
    fy_start_ts = pd.Timestamp(year=fy_start_year, month=4, day=1)
    fy_end_ts = pd.Timestamp(year=fy_end_year, month=3, day=31, hour=23, minute=59, second=59)

    cur_month_sales = 0.0
    fy_achieved_sales = 0.0
    if invdf is not None and not invdf.empty and "invoice_date" in invdf.columns and "final_amount" in invdf.columns:
        iv = invdf.copy()
        iv["_dt"] = pd.to_datetime(iv["invoice_date"], errors="coerce")
        iv = iv[iv["_dt"].notna()]
        if not iv.empty:
            iv["_m"] = iv["_dt"].dt.strftime("%Y-%m")
            cur_month_sales = float(iv[iv["_m"] == cur_month_label]["final_amount"].sum())
            fy_achieved_sales = float(iv[(iv["_dt"] >= fy_start_ts) & (iv["_dt"] <= fy_end_ts)]["final_amount"].sum())

    monthly_att_pct = round((cur_month_sales / monthly_target * 100.0), 1) if monthly_target > 0 else 0.0
    fy_att_pct = round((fy_achieved_sales / fy_target * 100.0), 1) if fy_target > 0 else 0.0

    rec_available = False
    coll_gt_30 = 0.0
    smooth_gt_60 = 0.0
    must_collect_gt_90 = 0.0
    if fin_metrics_df is not None and not fin_metrics_df.empty and "reconciliation_status" in fin_metrics_df.columns:
        rec = fin_metrics_df[fin_metrics_df["reconciliation_status"] == "Reconciled"]
        if not rec.empty:
            rec_available = True
            b31 = float(pd.to_numeric(rec.get("bucket_31_60", 0.0), errors="coerce").fillna(0.0).sum())
            b61 = float(pd.to_numeric(rec.get("bucket_61_90", 0.0), errors="coerce").fillna(0.0).sum())
            b90 = float(pd.to_numeric(rec.get("bucket_90_plus", 0.0), errors="coerce").fillna(0.0).sum())
            coll_gt_30 = round(b31 + b61 + b90, 2)
            smooth_gt_60 = round(b61 + b90, 2)
            must_collect_gt_90 = round(b90, 2)

    return {
        "current_month_label": cur_month_label,
        "monthly_sales_target": round(monthly_target, 2),
        "current_month_sales": round(cur_month_sales, 2),
        "monthly_attainment_pct": monthly_att_pct,
        "fy_label": fy_label,
        "fy_sales_target": fy_target,
        "fy_achieved_sales": round(fy_achieved_sales, 2),
        "fy_attainment_pct": fy_att_pct,
        "reconciled_available": rec_available,
        "collection_target_gt_30d": coll_gt_30,
        "smooth_run_gt_60d": smooth_gt_60,
        "must_collect_gt_90d": must_collect_gt_90,
    }


def compute_customer_reward_status(total_sales: float | int | None) -> dict:
    """
    Customer purchases unlock rewards starting from 1 Lac (1,00,000) up to 20 Lacs (20,00,000).
    Each Lac unlocks a new gift (20 gift tiers total).
    """
    sales = max(0.0, float(total_sales or 0.0))
    lac = 100000.0
    tier = min(20, int(sales // lac))
    if tier <= 0:
        gift_lbl = "No gift unlocked yet"
    elif tier == 20:
        gift_lbl = "Tier 20 (₹20L) Grand Gift Unlocked"
    else:
        gift_lbl = f"Tier {tier} (₹{tier}L) Gift Unlocked"

    next_lacs = tier + 1 if tier < 20 else None
    amt_to_next = round((next_lacs * lac) - sales, 2) if next_lacs is not None else 0.0
    if amt_to_next < 0:
        amt_to_next = 0.0

    return {
        "reward_tier_lacs": tier,
        "unlocked_gifts_count": tier,
        "max_reward_tiers": 20,
        "current_gift_label": gift_lbl,
        "next_reward_lacs": next_lacs,
        "amount_to_next_reward": amt_to_next,
    }


def compute_associate_milestone_summary(
    *,
    is_rep_only: bool,
    rep_names: set[str],
    allowed_codes: set[str] | None,
    invdf: pd.DataFrame | None,
    mobile_orders_df: pd.DataFrame | None,
    targets_df: pd.DataFrame | None,
    rep_records: list[dict],
    today_date: str,
    cfg: dict | None = None,
) -> dict:
    """
    Compute role-aware Monthly, Quarterly Milestone, and Financial Year End Milestone progress:
    - Associates: targets assigned to the rep & order value from their assigned chemists
    - Administrators: generic company-wide targets & order value across all chemists
    """
    br = (cfg or {}).get("business_rules", {})
    default_monthly = float(br.get("monthly_sales_target", 900000.0) or 900000.0)
    fy_months = int(br.get("fy_target_months", 12) or 12)

    ref_ts = pd.to_datetime(today_date, errors="coerce")
    if pd.isna(ref_ts):
        ref_ts = pd.Timestamp.today()

    cur_month_label = ref_ts.strftime("%Y-%m")
    # Indian FY Quarter: Q1 (Apr-Jun), Q2 (Jul-Sep), Q3 (Oct-Dec), Q4 (Jan-Mar)
    m_num = ref_ts.month
    if 4 <= m_num <= 6:
        q_num, q_start_m, q_end_m = 1, 4, 6
        q_year_start = ref_ts.year
    elif 7 <= m_num <= 9:
        q_num, q_start_m, q_end_m = 2, 7, 9
        q_year_start = ref_ts.year
    elif 10 <= m_num <= 12:
        q_num, q_start_m, q_end_m = 3, 10, 12
        q_year_start = ref_ts.year
    else:
        q_num, q_start_m, q_end_m = 4, 1, 3
        q_year_start = ref_ts.year

    fy_start_year = ref_ts.year if m_num >= 4 else ref_ts.year - 1
    fy_end_year = fy_start_year + 1
    fy_label = str(br.get("fy_label") or f"FY{str(fy_start_year)[-2:]}{str(fy_end_year)[-2:]}")
    qtr_label = f"{fy_label} Q{q_num}"

    q_start_ts = pd.Timestamp(year=q_year_start, month=q_start_m, day=1)
    q_end_ts = (pd.Timestamp(year=q_year_start, month=q_end_m, day=1) + pd.offsets.MonthEnd(1)).replace(
        hour=23, minute=59, second=59
    )
    fy_start_ts = pd.Timestamp(year=fy_start_year, month=4, day=1)
    fy_end_ts = pd.Timestamp(year=fy_end_year, month=3, day=31, hour=23, minute=59, second=59)

    def _sum_period(df_in: pd.DataFrame | None, date_col: str, val_col: str, cust_col: str) -> tuple[float, float, float]:
        if df_in is None or df_in.empty or date_col not in df_in.columns or val_col not in df_in.columns:
            return 0.0, 0.0, 0.0
        sub = df_in.copy()
        if is_rep_only and allowed_codes is not None and cust_col in sub.columns:
            sub = sub[sub[cust_col].fillna("").astype(str).str.strip().str.upper().isin(allowed_codes)]
        if sub.empty:
            return 0.0, 0.0, 0.0
        sub["_dt"] = pd.to_datetime(sub[date_col], errors="coerce")
        sub = sub[sub["_dt"].notna()]
        if sub.empty:
            return 0.0, 0.0, 0.0
        vals = pd.to_numeric(sub[val_col], errors="coerce").fillna(0.0)
        m_val = float(vals[sub["_dt"].dt.strftime("%Y-%m") == cur_month_label].sum())
        q_val = float(vals[(sub["_dt"] >= q_start_ts) & (sub["_dt"] <= q_end_ts)].sum())
        fy_val = float(vals[(sub["_dt"] >= fy_start_ts) & (sub["_dt"] <= fy_end_ts)].sum())
        return m_val, q_val, fy_val

    inv_m, inv_q, inv_fy = _sum_period(invdf, "invoice_date", "final_amount", "customer_code")
    ord_m, ord_q, ord_fy = _sum_period(mobile_orders_df, "order_date", "estimated_net", "customer_code")
    m_ach = round(inv_m + ord_m, 2)
    q_ach = round(inv_q + ord_q, 2)
    fy_ach = round(inv_fy + ord_fy, 2)

    m_tgt: float | None = None
    q_tgt: float | None = None
    fy_tgt: float | None = None

    if is_rep_only:
        rep_norm = {r.strip().lower() for r in rep_names if r.strip()}
        if targets_df is not None and not targets_df.empty:
            rt = targets_df[
                (targets_df["target_scope"] == "Representative")
                & (targets_df["scope_value"].fillna("").astype(str).str.strip().str.lower().isin(rep_norm))
            ]
            if not rt.empty:
                rm = rt[(rt["period_type"] == "Monthly") & (rt["period_label"].astype(str).str.strip() == cur_month_label)]
                if not rm.empty:
                    m_tgt = round(float(rm["target_sales"].sum()), 2)
                else:
                    rm_any = rt[rt["period_type"] == "Monthly"]
                    if not rm_any.empty:
                        m_tgt = round(float(rm_any["target_sales"].mean()), 2)
                cal_q = f"{ref_ts.year}-Q{(ref_ts.month - 1) // 3 + 1}"
                rq = rt[(rt["period_type"] == "Quarterly") & (rt["period_label"].astype(str).str.strip().str.upper() == cal_q)]
                if not rq.empty:
                    q_tgt = round(float(rq["target_sales"].sum()), 2)
        if m_tgt is None:
            sc_tgts = [float(r["sales_target"]) for r in rep_records if r.get("sales_target") is not None]
            if sc_tgts:
                m_tgt = round(sum(sc_tgts), 2)
        if m_tgt is not None:
            if q_tgt is None:
                q_tgt = round(m_tgt * 3.0, 2)
            fy_tgt = round(m_tgt * fy_months, 2)
    else:
        m_tgt = round(default_monthly, 2)
        q_tgt = round(default_monthly * 3.0, 2)
        fy_tgt = round(default_monthly * fy_months, 2)

    def _pct(ach: float, tgt: float | None) -> float | None:
        if tgt is None or tgt <= 0:
            return None
        return round(min(150.0, (ach / tgt) * 100.0), 1)

    return {
        "scope_mode": "Associate" if is_rep_only else "Administrator (Company)",
        "month_label": cur_month_label,
        "monthly_target": m_tgt,
        "monthly_achieved": m_ach,
        "monthly_pct": _pct(m_ach, m_tgt),
        "quarter_label": qtr_label,
        "quarterly_target": q_tgt,
        "quarterly_achieved": q_ach,
        "quarterly_pct": _pct(q_ach, q_tgt),
        "fy_label": fy_label,
        "fy_target": fy_tgt,
        "fy_achieved": fy_ach,
        "fy_pct": _pct(fy_ach, fy_tgt),
    }
