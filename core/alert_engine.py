"""In-app management alert generation, deduplication, persistence, and acknowledgement."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

import pandas as pd

from core.financial_reconciliation import (
    load_collection_commitments,
    load_financial_customer_metrics,
)
from core.ledger_reconciliation import load_customer_receivables
from core.marg_parser import complete_month_cutoff
from core.sales_calculations import (
    classify_customer_lifecycle,
    compute_customer_reorder_cadence,
)

SEVERITY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Info": 3}


def generate_candidate_alerts(
    *,
    snapshot_row,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    invdf: pd.DataFrame,
    visits: pd.DataFrame,
    followups: pd.DataFrame,
    import_audit_df: pd.DataFrame,
    cfg: dict,
    receivables_df: pd.DataFrame | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    today: date | None = None,
) -> list[dict]:
    """Build candidate management alerts across all 8 Module 7 alert categories."""
    thresholds = cfg.get("thresholds", {})
    dormant_days = int(thresholds.get("dormant_days", 60))
    critical_days = int(thresholds.get("critical_inactive_days", 90))
    decline_pct = float(thresholds.get("decline_threshold_pct", 20.0))
    new_win_days = int(thresholds.get("new_customer_window_days", 30))
    react_gap_days = int(thresholds.get("reactivated_gap_days", 60))
    growth_pct = float(thresholds.get("growth_threshold_pct", 20.0))

    snap_key = str(snapshot_row.snapshot_key)
    cutoff_date = str(snapshot_row.cutoff_date)
    ref_day = today or date.today()
    candidates: list[dict] = []

    # 1. Sudden decline in recorded sales (MoM complete-month drop >= decline_pct)
    if monthly is not None and not monthly.empty:
        mcol = "month" if "month" in monthly.columns else "MONTH"
        comp_m = monthly[monthly[mcol] <= complete_month_cutoff(cutoff_date)].sort_values(mcol)
        if len(comp_m) >= 2:
            prev_s = float(comp_m.iloc[-2]["sales"])
            cur_s = float(comp_m.iloc[-1]["sales"])
            if prev_s > 0:
                mom_pct = (cur_s - prev_s) / prev_s * 100
                if mom_pct <= -decline_pct:
                    candidates.append(
                        {
                            "dedup_key": f"Sudden sales decline::{snap_key}::{comp_m.iloc[-1][mcol]}",
                            "alert_type": "Sudden decline in recorded sales",
                            "severity": "Critical",
                            "customer_code": None,
                            "customer_name": None,
                            "message": f"Complete month {comp_m.iloc[-1][mcol]} sales dropped {abs(mom_pct):.1f}% vs {comp_m.iloc[-2][mcol]}.",
                        }
                    )

    # 2, 3, 4, 5. Customer lifecycle & decline alerts
    if cust is not None and not cust.empty:
        lc = classify_customer_lifecycle(
            cust,
            invdf,
            cutoff_date,
            new_window_days=new_win_days,
            dormant_days=dormant_days,
            reactivated_gap_days=react_gap_days,
            growth_pct=growth_pct,
            decline_pct=decline_pct,
        )
        for _, r in lc.iterrows():
            code = str(r["code"])
            name = str(r["customer_name"])
            ds = int(r["days_since"])
            stage = str(r["lifecycle_stage"])
            t_val = pd.to_numeric(r.get("trend_pct"), errors="coerce")

            if ds > dormant_days:
                sev = "Critical" if ds > critical_days else "High"
                candidates.append(
                    {
                        "dedup_key": f"Customer inactive::{snap_key}::{code}",
                        "alert_type": "Customer inactive beyond threshold",
                        "severity": sev,
                        "customer_code": code,
                        "customer_name": name,
                        "message": f"{name} ({code}) has no recorded purchase for {ds} days (last {r['last_purchase']}).",
                    }
                )
            if stage == "Reactivated":
                candidates.append(
                    {
                        "dedup_key": f"Customer reactivated::{snap_key}::{code}",
                        "alert_type": "Customer reactivated",
                        "severity": "Info",
                        "customer_code": code,
                        "customer_name": name,
                        "message": f"{name} ({code}) resumed purchasing after an extended gap.",
                    }
                )
            if stage == "New":
                candidates.append(
                    {
                        "dedup_key": f"New customer::{snap_key}::{code}",
                        "alert_type": "New customer recorded",
                        "severity": "Info",
                        "customer_code": code,
                        "customer_name": name,
                        "message": f"New customer {name} ({code}) recorded first purchase on {r['first_purchase']}.",
                    }
                )
            if pd.notna(t_val) and float(t_val) <= -decline_pct:
                candidates.append(
                    {
                        "dedup_key": f"Major customer decline::{snap_key}::{code}",
                        "alert_type": "Major customer sales decline",
                        "severity": "High",
                        "customer_code": code,
                        "customer_name": name,
                        "message": f"{name} ({code}) 3-month sales declined {abs(float(t_val)):.1f}%.",
                    }
                )

    # 6. Follow-up overdue (structured visit_followups preferred, fallback field_visits)
    today_ts = pd.Timestamp(ref_day)
    if followups is not None and not followups.empty:
        f = followups.copy()
        f["f_dt"] = pd.to_datetime(f["followup_date"], errors="coerce")
        due_f = f[f["status"].isin(["Pending", "In Progress"]) & f["f_dt"].notna() & (f["f_dt"] <= today_ts)]
        for _, fr in due_f.iterrows():
            candidates.append(
                {
                    "dedup_key": f"Follow-up overdue::fup_{int(fr['followup_id'])}",
                    "alert_type": "Follow-up overdue",
                    "severity": "High",
                    "customer_code": str(fr["customer_code"]),
                    "customer_name": str(fr["customer_name"]),
                    "message": f"Follow-up #{int(fr['followup_id'])} for {fr['customer_name']} ({fr['assigned_to']}) due {fr['followup_date']}.",
                }
            )
    elif visits is not None and not visits.empty:
        v = visits.copy()
        v["nf_dt"] = pd.to_datetime(v["next_followup"], errors="coerce")
        due_v = v[v["nf_dt"].notna() & (v["nf_dt"] <= today_ts) & (~v["status"].eq("Cancelled"))]
        for _, vr in due_v.iterrows():
            candidates.append(
                {
                    "dedup_key": f"Follow-up overdue::visit_{int(vr['visit_id'])}",
                    "alert_type": "Follow-up overdue",
                    "severity": "High",
                    "customer_code": str(vr["customer_code"]),
                    "customer_name": str(vr["customer_name"]),
                    "message": f"Visit #{int(vr['visit_id'])} follow-up due {vr['nf_dt'].strftime('%Y-%m-%d')}.",
                }
            )

    # 7. Snapshot import failures
    if import_audit_df is not None and not import_audit_df.empty:
        failed = import_audit_df[import_audit_df["status"] == "Failed"]
        for _, ir in failed.head(10).iterrows():
            candidates.append(
                {
                    "dedup_key": f"Import failure::{int(ir['id'])}",
                    "alert_type": "Snapshot import failure",
                    "severity": "Critical",
                    "customer_code": None,
                    "customer_name": None,
                    "message": f"Import failed for {ir['source_file']}: {ir['error_message'] or 'Validation error'}",
                }
            )

    # 8. Data quality warning from snapshot audit_json
    try:
        audit_data = json.loads(snapshot_row.audit_json)
    except Exception:
        audit_data = {}
    invalid_d = int(audit_data.get("invalid_sales_header_dates_excluded", 0) or 0)
    unm_c = int(audit_data.get("unmatched_customer_invoice_headers", 0) or 0)
    unm_p = int(audit_data.get("unmatched_product_line_rows", 0) or 0)
    if invalid_d or unm_c or unm_p:
        candidates.append(
            {
                "dedup_key": f"Data quality::{snap_key}",
                "alert_type": "Data quality warning",
                "severity": "Medium",
                "customer_code": None,
                "customer_name": None,
                "message": (
                    f"Snapshot {snapshot_row.source_file}: {invalid_d} invalid dates excluded, "
                    f"{unm_c} unmatched customer headers, {unm_p} unmatched product lines."
                ),
            }
        )

    # 9. Reorder cycle overdue prompts (established repeat customers beyond usual interval)
    if cust is not None and not cust.empty and invdf is not None and not invdf.empty:
        cadence_res = compute_customer_reorder_cadence(
            cust,
            invdf,
            cutoff_date,
            overdue_factor=float(thresholds.get("reorder_overdue_factor", 1.5)),
            min_invoices=int(thresholds.get("reorder_min_invoices", 3)),
        )["detail"]
        overdue_cad = cadence_res[
            cadence_res["cadence_status"].isin(["Early churn risk", "Overdue reorder"])
        ]
        for _, cr in overdue_cad.head(25).iterrows():
            sev = "High" if cr["cadence_status"] == "Early churn risk" else "Medium"
            candidates.append(
                {
                    "dedup_key": f"Reorder overdue::{snap_key}::{cr['code']}",
                    "alert_type": "Reorder cycle overdue",
                    "severity": sev,
                    "customer_code": str(cr["code"]),
                    "customer_name": str(cr["customer_name"]),
                    "message": (
                        f"{cr['customer_name']} ({cr['code']}) usual reorder cycle ~{cr['median_cycle_days']}d; "
                        f"{int(cr['days_since_last'])}d since last order ({cr['overdue_ratio']}x cycle)."
                    ),
                }
            )

    # 10. Verified receivables 90+ days overdue (only when Marg Outstanding/Ledger CSV imported)
    if receivables_df is not None and not receivables_df.empty:
        r90 = receivables_df[receivables_df["bucket_90_plus"] > 0]
        for _, rr in r90.head(25).iterrows():
            candidates.append(
                {
                    "dedup_key": f"Receivables 90+d::{rr['customer_code']}",
                    "alert_type": "Receivables 90+ days overdue",
                    "severity": "Critical",
                    "customer_code": str(rr["customer_code"]),
                    "customer_name": str(rr["customer_name"]),
                    "message": (
                        f"{rr['customer_name']} ({rr['customer_code']}) has 90+ day ledger overdue "
                        f"(₹{float(rr['bucket_90_plus']):,.0f} of ₹{float(rr['outstanding_amount']):,.0f})."
                    ),
                }
            )

    # 11. Accounting reconciliation exceptions & verified 90+d debtor ageing (v1.8)
    if fin_metrics_df is not None and not fin_metrics_df.empty:
        exc_rows = fin_metrics_df[
            fin_metrics_df["reconciliation_status"].isin(["Mismatch", "Incomplete source"])
        ]
        for _, er in exc_rows.head(25).iterrows():
            candidates.append(
                {
                    "dedup_key": f"Accounting exception::{er['account_code']}",
                    "alert_type": "Accounting reconciliation exception",
                    "severity": "High",
                    "customer_code": str(er["account_code"]),
                    "customer_name": str(er["account_name"]),
                    "message": (
                        f"{er['account_name']} ({er['account_code']}) status={er['reconciliation_status']} "
                        f"(diff ₹{float(er['reconciliation_diff']):,.2f}); financial risk scoring disabled."
                    ),
                }
            )

        rec_90 = fin_metrics_df[
            (fin_metrics_df["reconciliation_status"] == "Reconciled")
            & (fin_metrics_df["bucket_90_plus"] > 0)
        ]
        for _, rr in rec_90.head(25).iterrows():
            candidates.append(
                {
                    "dedup_key": f"Verified 90+d::{rr['account_code']}",
                    "alert_type": "Verified receivables 90+ days overdue",
                    "severity": "Critical",
                    "customer_code": str(rr["account_code"]),
                    "customer_name": str(rr["account_name"]),
                    "message": (
                        f"Verified overdue >90d for {rr['account_name']} ({rr['account_code']}): "
                        f"₹{float(rr['bucket_90_plus']):,.2f} of ₹{float(rr['ledger_closing']):,.2f}."
                    ),
                }
            )

    # 12. Collection commitment overdue / broken (v1.8)
    if commitments_df is not None and not commitments_df.empty:
        today_iso = ref_day.isoformat()
        broken_c = commitments_df[
            (commitments_df["status"] == "Broken")
            | ((commitments_df["status"] == "Open") & (commitments_df["promised_date"].astype(str) < today_iso))
        ]
        for _, cr in broken_c.head(25).iterrows():
            candidates.append(
                {
                    "dedup_key": f"Collection commitment::{int(cr['commitment_id'])}",
                    "alert_type": "Collection commitment broken",
                    "severity": "High",
                    "customer_code": str(cr["account_code"]),
                    "customer_name": str(cr["account_name"]),
                    "message": (
                        f"Commitment #{int(cr['commitment_id'])} for {cr['account_name']} ({cr['account_code']}) "
                        f"of ₹{float(cr['promised_amount']):,.0f} due {cr['promised_date']} is broken/overdue."
                    ),
                }
            )

    return candidates


def sync_alerts(
    con: sqlite3.Connection,
    *,
    snapshot_row,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    invdf: pd.DataFrame,
    visits: pd.DataFrame,
    followups: pd.DataFrame,
    import_audit_df: pd.DataFrame,
    cfg: dict,
    receivables_df: pd.DataFrame | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    today: date | None = None,
) -> dict[str, int]:
    """Persist deduplicated active alerts into the alerts table."""
    eff_receivables = (
        receivables_df if receivables_df is not None else load_customer_receivables(con)
    )
    eff_fin = (
        fin_metrics_df if fin_metrics_df is not None else load_financial_customer_metrics(con)
    )
    eff_commits = (
        commitments_df if commitments_df is not None else load_collection_commitments(con)
    )
    candidates = generate_candidate_alerts(
        snapshot_row=snapshot_row,
        cust=cust,
        monthly=monthly,
        invdf=invdf,
        visits=visits,
        followups=followups,
        import_audit_df=import_audit_df,
        cfg=cfg,
        receivables_df=eff_receivables,
        fin_metrics_df=eff_fin,
        commitments_df=eff_commits,
        today=today,
    )
    existing_keys = {
        row[0]
        for row in con.execute("SELECT dedup_key FROM alerts").fetchall()
    }
    now = datetime.now().isoformat(timespec="seconds")
    created = 0
    skipped = 0
    snap_key = str(snapshot_row.snapshot_key)

    for item in candidates:
        dk = item["dedup_key"]
        if dk in existing_keys:
            skipped += 1
            continue
        con.execute(
            """INSERT INTO alerts
               (dedup_key, snapshot_key, alert_type, severity, customer_code, customer_name,
                message, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'Active', ?)""",
            (
                dk,
                snap_key,
                item["alert_type"],
                item["severity"],
                item["customer_code"],
                item["customer_name"],
                item["message"],
                now,
            ),
        )
        existing_keys.add(dk)
        created += 1

    con.commit()
    return {"created": created, "skipped": skipped}


def record_alert_if_missing(
    con: sqlite3.Connection,
    *,
    dedup_key: str,
    snapshot_key: str,
    alert_type: str,
    severity: str = "Info",
    customer_code: str | None = None,
    customer_name: str | None = None,
    message: str,
) -> int | None:
    """Persist an idempotent alert via canonical schema; returns alert_id if inserted."""
    if con.execute("SELECT 1 FROM alerts WHERE dedup_key=?", (dedup_key,)).fetchone():
        return None
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO alerts
           (dedup_key, snapshot_key, alert_type, severity, customer_code, customer_name,
            message, status, created_at, acknowledged_by, acknowledged_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'Active', ?, NULL, NULL)""",
        (
            dedup_key,
            snapshot_key,
            alert_type.strip(),
            severity.strip() or "Info",
            customer_code,
            customer_name,
            message.strip(),
            now,
        ),
    )
    return int(cur.lastrowid)


def load_alerts(con: sqlite3.Connection, active_only: bool = False) -> pd.DataFrame:
    """Load persisted alerts sorted by severity and recency."""
    sql = (
        "SELECT * FROM alerts WHERE status='Active' ORDER BY alert_id DESC"
        if active_only
        else "SELECT * FROM alerts ORDER BY alert_id DESC"
    )
    df = pd.read_sql_query(sql, con)
    if df.empty:
        return df
    df["_sev"] = df["severity"].map(SEVERITY_ORDER).fillna(9)
    return df.sort_values(["_sev", "alert_id"], ascending=[True, False]).drop(columns=["_sev"]).reset_index(drop=True)


def acknowledge_alert(con: sqlite3.Connection, alert_id: int, actor: str = "operator") -> None:
    """Mark an active alert as Acknowledged."""
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        "UPDATE alerts SET status='Acknowledged', acknowledged_at=?, acknowledged_by=? WHERE alert_id=?",
        (now, actor, int(alert_id)),
    )
    con.commit()
