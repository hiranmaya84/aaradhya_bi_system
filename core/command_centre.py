"""Phases 6-8 Unified Management Command Centre, Cross-Module Priority Alerts, Action Log & Daily Briefing."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from core.auth import require_permission
from core.formatting import format_inr
from core.sales_calculations import compute_sales_trends

BI_ALERT_STATUSES = ("New", "Acknowledged", "In progress", "Resolved", "Dismissed")
BI_ACTIVE_STATUSES = ("New", "Acknowledged", "In progress")

_PRIORITY_RANK = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Info": 4}


def generate_unified_priority_alerts(
    *,
    snapshot_key: str,
    cutoff_date: str,
    cust_df: pd.DataFrame,
    inv_products_df: pd.DataFrame | None = None,
    inv_batches_df: pd.DataFrame | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    followups_df: pd.DataFrame | None = None,
    cfg: dict | None = None,
) -> list[dict[str, Any]]:
    """Build Section 12.3 deduplicated priority alert candidates across all modules."""
    out: list[dict[str, Any]] = []
    coll_cfg = (cfg or {}).get("collections", {})
    high_overdue = float(coll_cfg.get("high_overdue_threshold", 25000.0))

    # 1. Financial reconciliation exceptions (highest priority)
    if fin_metrics_df is not None and not fin_metrics_df.empty:
        excs = fin_metrics_df[fin_metrics_df["reconciliation_status"] != "Reconciled"]
        for _, r in excs.head(15).iterrows():
            ac = str(r["account_code"])
            out.append(
                {
                    "dedup_key": f"cc_fin_exc::{ac}",
                    "alert_type": "Financial reconciliation exception",
                    "severity": "Critical",
                    "entity_type": "customer",
                    "entity_code": ac,
                    "title": f"Reconciliation exception: {r['account_name']} ({ac})",
                    "description": f"Status '{r['reconciliation_status']}' with variance {format_inr(float(r.get('reconciliation_diff', 0) or 0))}. Risk score suppressed.",
                    "recommended_action": "Investigate ledger vs pending bills in Accounting Reconciliation tab.",
                }
            )

    # 2 & 3. Expired & critical 0-30 day positive-stock batches
    if inv_batches_df is not None and not inv_batches_df.empty:
        pos_b = inv_batches_df[inv_batches_df["quantity"] > 0]
        for _, r in pos_b[pos_b["expiry_bucket"] == "Expired"].head(15).iterrows():
            pc = str(r["product_code"])
            bn = str(r["batch_number"])
            out.append(
                {
                    "dedup_key": f"cc_expired::{pc}::{bn}",
                    "alert_type": "Expired stock batch",
                    "severity": "Critical",
                    "entity_type": "batch",
                    "entity_code": f"{pc}|{bn}",
                    "title": f"Expired batch: {r['product_name']} ({bn})",
                    "description": f"Positive balance {float(r['quantity']):g} {r['unit']} expired on {r['expiry_date']}.",
                    "recommended_action": "Quarantine expired stock and verify supplier return policy.",
                }
            )
        for _, r in pos_b[pos_b["expiry_bucket"] == "0-30 days"].head(15).iterrows():
            pc = str(r["product_code"])
            bn = str(r["batch_number"])
            out.append(
                {
                    "dedup_key": f"cc_exp30::{pc}::{bn}",
                    "alert_type": "Critical expiry exposure (0-30d)",
                    "severity": "High",
                    "entity_type": "batch",
                    "entity_code": f"{pc}|{bn}",
                    "title": f"Expiring <=30d: {r['product_name']} ({bn})",
                    "description": f"Qty {float(r['quantity']):g} {r['unit']} expires in {r.get('days_to_expiry')} days.",
                    "recommended_action": "Prioritize eligible liquidation or stop replenishment.",
                }
            )

    # 4. Critical stock-outs (zero stock + trailing demand)
    if inv_products_df is not None and not inv_products_df.empty:
        crit_so = inv_products_df[inv_products_df["stock_alert_severity"] == "Critical"]
        for _, r in crit_so.head(15).iterrows():
            pc = str(r["product_code"])
            out.append(
                {
                    "dedup_key": f"cc_stockout::{pc}",
                    "alert_type": "Stock-out of active product",
                    "severity": "Critical",
                    "entity_type": "product",
                    "entity_code": pc,
                    "title": f"Stock-out: {r['product_name']} ({pc})",
                    "description": f"Closing stock 0 {r['unit']} with {float(r['sales_qty_90d']):g} sold in trailing 90d.",
                    "recommended_action": f"Review suggested reorder qty ({float(r['suggested_reorder_qty']):g}).",
                }
            )

    # 5. Broken commitments
    if commitments_df is not None and not commitments_df.empty:
        for _, r in commitments_df[commitments_df["status"] == "Broken"].head(15).iterrows():
            cid = int(r["commitment_id"])
            out.append(
                {
                    "dedup_key": f"cc_broken_comm::{cid}",
                    "alert_type": "Broken collection commitment",
                    "severity": "High",
                    "entity_type": "commitment",
                    "entity_code": str(r["account_code"]),
                    "title": f"Broken commitment #{cid}: {r['account_name']}",
                    "description": f"Promised {format_inr(float(r['promised_amount']))} due {r['promised_date']} remains unpaid.",
                    "recommended_action": "Follow up immediately with customer & assigned rep.",
                }
            )

    # 6. Significant overdue exposure (Reconciled accounts only)
    if fin_metrics_df is not None and not fin_metrics_df.empty:
        rec = fin_metrics_df[fin_metrics_df["reconciliation_status"] == "Reconciled"].copy()
        if not rec.empty:
            rec["ov_sum"] = (
                rec["bucket_1_30"] + rec["bucket_31_60"] + rec["bucket_61_90"] + rec["bucket_90_plus"]
            )
            for _, r in rec[rec["ov_sum"] >= high_overdue].sort_values("ov_sum", ascending=False).head(15).iterrows():
                ac = str(r["account_code"])
                out.append(
                    {
                        "dedup_key": f"cc_overdue::{ac}",
                        "alert_type": "Significant overdue exposure",
                        "severity": "High",
                        "entity_type": "customer",
                        "entity_code": ac,
                        "title": f"Overdue balance: {r['account_name']} ({ac})",
                        "description": f"Verified overdue {format_inr(float(r['ov_sum']))} (90+d: {format_inr(float(r['bucket_90_plus']))}).",
                        "recommended_action": "Log collection commitment or assign follow-up.",
                    }
                )

    # 7. Customer decline / dormant >60d
    if cust_df is not None and not cust_df.empty:
        dorm = cust_df[cust_df["days_since"] > 60].sort_values("total_sales", ascending=False).head(10)
        for _, r in dorm.iterrows():
            code = str(r["code"])
            out.append(
                {
                    "dedup_key": f"cc_dormant::{code}",
                    "alert_type": "Customer reactivation opportunity",
                    "severity": "Medium",
                    "entity_type": "customer",
                    "entity_code": code,
                    "title": f"Dormant >60d: {r['customer_name']} ({code})",
                    "description": f"Last purchase {r['last_purchase']} ({int(r['days_since'])} days ago).",
                    "recommended_action": "Schedule reactivation call or field visit.",
                }
            )

    # 8. Overdue follow-ups
    if followups_df is not None and not followups_df.empty:
        pend_f = followups_df[
            (followups_df["status"] == "Pending")
            & (followups_df["followup_date"].fillna("") <= str(cutoff_date))
        ]
        for _, r in pend_f.head(10).iterrows():
            fid = int(r["followup_id"])
            out.append(
                {
                    "dedup_key": f"cc_followup::{fid}",
                    "alert_type": "Pending/overdue rep follow-up",
                    "severity": "Medium",
                    "entity_type": "followup",
                    "entity_code": str(r["customer_code"]),
                    "title": f"Follow-up due: {r['customer_name']} ({r['assigned_to']})",
                    "description": f"Scheduled {r['followup_date']} ({r['priority']} priority).",
                    "recommended_action": "Complete visit follow-up and record outcome.",
                }
            )

    return out


def sync_bi_alerts(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    cutoff_date: str,
    cust_df: pd.DataFrame,
    inv_products_df: pd.DataFrame | None = None,
    inv_batches_df: pd.DataFrame | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    followups_df: pd.DataFrame | None = None,
    cfg: dict | None = None,
) -> dict[str, int]:
    """
    Sync candidate alerts into bi_alerts respecting partial unique index idx_bi_alerts_active_dedup:
    - Unresolved matching dedup_key is never duplicated (P6-08).
    - Previously Resolved/Dismissed issue that recurs creates a new alert (P6-09).
    """
    candidates = generate_unified_priority_alerts(
        snapshot_key=snapshot_key,
        cutoff_date=cutoff_date,
        cust_df=cust_df,
        inv_products_df=inv_products_df,
        inv_batches_df=inv_batches_df,
        fin_metrics_df=fin_metrics_df,
        commitments_df=commitments_df,
        followups_df=followups_df,
        cfg=cfg,
    )
    now = datetime.now().isoformat(timespec="seconds")
    existing_active = {
        str(r[0])
        for r in con.execute(
            "SELECT dedup_key FROM bi_alerts WHERE status IN ('New', 'Acknowledged', 'In progress')"
        ).fetchall()
    }
    created = 0
    skipped = 0
    for c in candidates:
        dk = str(c["dedup_key"])
        if dk in existing_active:
            skipped += 1
            continue
        con.execute(
            """INSERT INTO bi_alerts
               (snapshot_key, dedup_key, alert_type, severity, entity_type, entity_code,
                alert_date, title, description, recommended_action, assigned_to, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'New', ?)""",
            (
                snapshot_key,
                dk,
                str(c["alert_type"]),
                str(c["severity"]),
                str(c["entity_type"]),
                str(c["entity_code"]),
                str(cutoff_date),
                str(c["title"]),
                str(c["description"]),
                str(c["recommended_action"]),
                now,
            ),
        )
        existing_active.add(dk)
        created += 1
    con.commit()
    return {"created": created, "skipped": skipped}


def update_bi_alert_status(
    con: sqlite3.Connection,
    *,
    alert_id: int,
    new_status: str,
    assigned_to: str | None = None,
    resolution_notes: str | None = None,
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> None:
    """Update alert status/assignment and log to bi_action_log (requires manage_field_visits or manage_targets)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    if new_status not in BI_ALERT_STATUSES:
        raise ValueError(f"Unsupported alert status: {new_status}")
    row = con.execute(
        "SELECT alert_type, entity_type, entity_code, title, status FROM bi_alerts WHERE id=?",
        (int(alert_id),),
    ).fetchone()
    if not row:
        raise ValueError(f"Alert #{alert_id} not found.")
    now = datetime.now().isoformat(timespec="seconds")
    closed_at = now if new_status in ("Resolved", "Dismissed") else None
    eff_actor = actor or acting_user["username"]
    con.execute(
        """UPDATE bi_alerts
           SET status=?, assigned_to=COALESCE(?, assigned_to),
               resolution_notes=COALESCE(?, resolution_notes), closed_at=?
           WHERE id=?""",
        (new_status, assigned_to.strip() if assigned_to else None, resolution_notes, closed_at, int(alert_id)),
    )
    con.execute(
        """INSERT INTO bi_action_log
           (alert_id, module, entity_type, entity_code, action, assigned_user, due_date,
            priority, status, outcome, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, NULL, 'High', ?, ?, ?, ?, ?)""",
        (
            int(alert_id),
            str(row[0]),
            str(row[1]),
            str(row[2] or ""),
            str(row[3]),
            (assigned_to or eff_actor).strip(),
            new_status,
            resolution_notes or f"Alert moved to {new_status}",
            eff_actor,
            now,
            now,
        ),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'bi_alert_updated', 'bi_alert', ?, ?)""",
        (now, eff_actor, str(alert_id), json.dumps({"status": new_status, "assigned_to": assigned_to})),
    )
    con.commit()


def load_bi_alerts(con: sqlite3.Connection, active_only: bool = True) -> pd.DataFrame:
    """Load unified bi_alerts ordered by severity and recency."""
    q = """SELECT id, snapshot_key, dedup_key, alert_type, severity, entity_type, entity_code,
                  alert_date, title, description, recommended_action, assigned_to, status,
                  created_at, closed_at, resolution_notes
           FROM bi_alerts"""
    if active_only:
        q += " WHERE status IN ('New', 'Acknowledged', 'In progress')"
    df = pd.read_sql_query(q, con)
    if df.empty:
        return df
    df["_rank"] = df["severity"].map(_PRIORITY_RANK).fillna(9)
    return df.sort_values(["_rank", "id"], ascending=[True, False]).drop(columns=["_rank"]).reset_index(drop=True)


def load_bi_action_log(con: sqlite3.Connection, limit: int = 100) -> pd.DataFrame:
    """Load cross-module bi_action_log audit entries."""
    return pd.read_sql_query(
        """SELECT id, alert_id, module, entity_type, entity_code, action, assigned_user,
                  due_date, priority, status, outcome, created_by, updated_at
           FROM bi_action_log ORDER BY id DESC LIMIT ?""",
        con,
        params=(int(limit),),
    )


def upsert_bi_target(
    con: sqlite3.Connection,
    *,
    target_type: str,
    target_period: str,
    entity_code: str | None,
    target_value: float,
    target_unit: str,
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> int:
    """Create a management target in bi_targets (requires manage_targets permission)."""
    acting_user = require_permission(con, acting_user_id, "manage_targets")
    if float(target_value) <= 0:
        raise ValueError("Target value must be positive.")
    now = datetime.now().isoformat(timespec="seconds")
    creator = actor or acting_user["username"]
    cur = con.execute(
        """INSERT INTO bi_targets(target_type, target_period, entity_code, target_value, target_unit, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (target_type.strip(), target_period.strip(), entity_code.strip() if entity_code else None, float(target_value), target_unit.strip(), creator, now),
    )
    con.commit()
    return int(cur.lastrowid)


def load_bi_targets(con: sqlite3.Connection) -> pd.DataFrame:
    """Load bi_targets records."""
    return pd.read_sql_query(
        "SELECT id, target_type, target_period, entity_code, target_value, target_unit, created_by, created_at FROM bi_targets ORDER BY id DESC",
        con,
    )


def build_command_centre_snapshot(
    *,
    selected,
    cust_df: pd.DataFrame,
    invdf: pd.DataFrame,
    inv_products_df: pd.DataFrame | None = None,
    inv_batches_df: pd.DataFrame | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    rep_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    alerts_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Assemble Section 12 unified KPI metrics cleanly preserving all validation gates (P6-01..P6-03)."""
    trends = compute_sales_trends(invdf, str(selected.cutoff_date))
    ytd = trends["ytd_summary"]
    monthly_df = trends["monthly"]
    latest_month_sales = float(monthly_df.iloc[-1]["sales"]) if not monthly_df.empty else 0.0

    # Collections gate (P6-03)
    fin_valid = bool(
        fin_metrics_df is not None
        and not fin_metrics_df.empty
        and (fin_metrics_df["reconciliation_status"] == "Reconciled").any()
    )
    if fin_valid:
        rec = fin_metrics_df[fin_metrics_df["reconciliation_status"] == "Reconciled"]
        validated_outstanding: float | None = float(rec["ledger_closing"].sum())
        validated_overdue: float | None = float(
            (rec["bucket_1_30"] + rec["bucket_31_60"] + rec["bucket_61_90"] + rec["bucket_90_plus"]).sum()
        )
    else:
        validated_outstanding = None
        validated_overdue = None

    # Inventory availability (P6-02)
    inv_available = inv_products_df is not None and not inv_products_df.empty
    if inv_batches_df is not None and not inv_batches_df.empty:
        pos_b = inv_batches_df[inv_batches_df["quantity"] > 0]
        near_exp_cnt: int | None = int(pos_b["expiry_bucket"].isin(["0-30 days", "31-60 days", "61-90 days"]).sum())
        expired_cnt: int | None = int((pos_b["expiry_bucket"] == "Expired").sum())
    else:
        near_exp_cnt = None if not inv_available else 0
        expired_cnt = None if not inv_available else 0

    stockout_cnt = (
        int((inv_products_df["stock_alert_severity"] == "Critical").sum())
        if inv_available
        else None
    )

    if rep_df is not None and not rep_df.empty:
        assigned_reps = rep_df[rep_df["salesman_code"] != "Unassigned"]
        tot_ass = int(assigned_reps["assigned_customer_count"].sum()) if not assigned_reps.empty else 0
        tot_vis = int(assigned_reps["visited_customer_count"].sum()) if not assigned_reps.empty else 0
        cov_pct: float | None = round(tot_vis / tot_ass * 100.0, 1) if tot_ass > 0 else 0.0
    else:
        cov_pct = None

    broken_comm = (
        int((commitments_df["status"] == "Broken").sum())
        if commitments_df is not None and not commitments_df.empty
        else 0
    )
    open_comm_today = (
        int(
            (
                (commitments_df["status"] == "Open")
                & (commitments_df["promised_date"] == str(selected.cutoff_date))
            ).sum()
        )
        if commitments_df is not None and not commitments_df.empty
        else 0
    )

    top5 = alerts_df.head(5) if alerts_df is not None and not alerts_df.empty else pd.DataFrame()
    return {
        "latest_month_sales": latest_month_sales,
        "mom_growth_pct": ytd.get("mom_growth_pct"),
        "financial_validated": fin_valid,
        "validated_outstanding": validated_outstanding,
        "validated_overdue": validated_overdue,
        "inventory_available": inv_available,
        "expired_batches": expired_cnt,
        "near_expiry_batches": near_exp_cnt,
        "stockout_critical_count": stockout_cnt,
        "rep_coverage_pct": cov_pct,
        "broken_commitments": broken_comm,
        "commitments_due_today": open_comm_today,
        "top_5_actions": top5,
    }


def build_daily_briefing_text(
    *,
    selected,
    cmd_snap: dict[str, Any],
    cust_df: pd.DataFrame,
    visits_df: pd.DataFrame,
) -> str:
    """Build Phase 8 Daily Briefing plain-text digest from verified snapshot & action records."""
    mom = cmd_snap["mom_growth_pct"]
    mom_s = f"{mom:+.1f}%" if mom is not None else "N/A"
    out_s = (
        format_inr(cmd_snap["validated_outstanding"])
        if cmd_snap["financial_validated"]
        else "Financial validation required (suppressed)"
    )
    exp_s = (
        f"{cmd_snap['expired_batches']} expired / {cmd_snap['near_expiry_batches']} expiring <=90d; "
        f"{cmd_snap['stockout_critical_count']} critical stock-outs"
        if cmd_snap["inventory_available"]
        else "Inventory source unavailable"
    )
    cov_s = f"{cmd_snap['rep_coverage_pct']:.1f}%" if cmd_snap["rep_coverage_pct"] is not None else "N/A"
    dorm_60 = int((cust_df["days_since"] > 60).sum()) if cust_df is not None and not cust_df.empty else 0
    comp_v = int((visits_df["status"] == "Completed").sum()) if visits_df is not None and not visits_df.empty else 0

    lines = [
        f"AARADHYA BI — DAILY MANAGEMENT BRIEFING (Cutoff: {selected.cutoff_date})",
        f"Snapshot: {selected.source_file} ({selected.snapshot_key})",
        "",
        "1. SALES",
        f"   - Latest month sales (mdis.FINAL): {format_inr(cmd_snap['latest_month_sales'])} (MoM: {mom_s})",
        "",
        "2. CUSTOMERS",
        f"   - Active customer cohort (AKYK excluded): {len(cust_df):,}",
        f"   - Dormant >60d requiring outreach review: {dorm_60:,}",
        "",
        "3. INVENTORY & EXPIRY",
        f"   - Status: {exp_s}",
        "",
        "4. COLLECTIONS",
        f"   - Validated debtor outstanding: {out_s}",
        f"   - Commitments due today: {cmd_snap['commitments_due_today']} | Broken commitments: {cmd_snap['broken_commitments']}",
        "",
        "5. SALES TEAM",
        f"   - Assigned customer coverage: {cov_s} | Completed visits logged: {comp_v:,}",
        "",
        "6. TODAY'S TOP 5 PRIORITY ACTIONS",
    ]
    top5: pd.DataFrame = cmd_snap["top_5_actions"]
    if top5.empty:
        lines.append("   - Zero unresolved priority actions.")
    else:
        for i, (_, r) in enumerate(top5.iterrows(), start=1):
            lines.append(f"   {i}. [{r['severity']}] {r['title']} — {r['recommended_action']}")
    return "\n".join(lines)
