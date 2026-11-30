"""Management Dashboard: Unified Command Centre, Business Overview, Daily Ops & Briefings."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app_modules.operations_reports_view import render_daily_operations_tab
from app_modules.overview_view import render_overview_kpis, render_overview_tab
from core.action_engine import compute_action_metrics, load_actions
from core.alert_engine import load_alerts, sync_alerts
from core.auth import has_permission
from core.command_centre import (
    BI_ALERT_STATUSES,
    build_command_centre_snapshot,
    build_daily_briefing_text,
    load_bi_action_log,
    load_bi_alerts,
    sync_bi_alerts,
    update_bi_alert_status,
)
from core.database import (
    load_customer_assignments,
    load_field_visits,
    load_import_audit,
    load_invoices,
    load_visit_followups,
)
from core.financial_reconciliation import (
    load_collection_commitments,
    load_financial_customer_metrics,
    load_financial_reconciliation_runs,
)
from core.formatting import format_inr
from core.inventory_intelligence import load_inventory_batches, load_inventory_products
from core.rep_intelligence import compute_rep_scorecard
from core.target_engine import load_sales_targets


def render_management_dashboard(
    con,
    selected,
    key: str,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    cfg: dict,
    *,
    current_user: dict | None = None,
) -> None:
    """Render consolidated Management Dashboard combining overview, command centre, briefings, and ops."""
    sales, invoices, n = render_overview_kpis(cust, selected)

    invdf = load_invoices(con, key)
    visits = load_field_visits(con)
    followups = load_visit_followups(con)
    assignments = load_customer_assignments(con)
    import_audit_df = load_import_audit(con)
    sync_alerts(
        con,
        snapshot_row=selected,
        cust=cust,
        monthly=monthly,
        invdf=invdf,
        visits=visits,
        followups=followups,
        import_audit_df=import_audit_df,
        cfg=cfg,
    )

    inv_products = load_inventory_products(con, key)
    inv_batches = load_inventory_batches(con, key)
    fin_runs = load_financial_reconciliation_runs(con)
    fin_metrics = (
        load_financial_customer_metrics(con, int(fin_runs.iloc[0]["run_id"]))
        if not fin_runs.empty
        else pd.DataFrame()
    )
    commitments = load_collection_commitments(con)
    targets = load_sales_targets(con)
    rep_df = compute_rep_scorecard(
        cust_df=cust,
        invdf=invdf,
        visits_df=visits,
        followups_df=followups,
        assignments_df=assignments,
        targets_df=targets,
        fin_metrics_df=fin_metrics,
        cutoff_date=str(selected.cutoff_date),
        cfg=cfg,
    )
    sync_bi_alerts(
        con,
        snapshot_key=key,
        cutoff_date=str(selected.cutoff_date),
        cust_df=cust,
        inv_products_df=inv_products,
        inv_batches_df=inv_batches,
        fin_metrics_df=fin_metrics,
        commitments_df=commitments,
        followups_df=followups,
        cfg=cfg,
    )

    actions_df = load_actions(con)
    act_metrics = compute_action_metrics(actions_df)
    active_alerts = load_alerts(con, active_only=True)
    bi_active = load_bi_alerts(con, active_only=True)
    cmd_snap = build_command_centre_snapshot(
        selected=selected,
        cust_df=cust,
        invdf=invdf,
        inv_products_df=inv_products,
        inv_batches_df=inv_batches,
        fin_metrics_df=fin_metrics,
        rep_df=rep_df,
        commitments_df=commitments,
        alerts_df=bi_active,
    )

    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Active alerts", f"{len(active_alerts):,}")
    p2.metric("Critical alerts", f"{int((active_alerts['severity'] == 'Critical').sum()) if not active_alerts.empty else 0:,}")
    p3.metric("Open actions", f"{act_metrics['total_open']:,}")
    p4.metric("Unified priority alerts", f"{len(bi_active):,}")

    sub_tabs = st.tabs(
        [
            "Business overview",
            "Unified command centre",
            "Daily briefing & action log",
            "Daily operations control",
        ]
    )
    with sub_tabs[0]:
        render_overview_tab(cust, monthly, selected)

    with sub_tabs[1]:
        st.markdown("**Unified Management Command Centre (Section 12)**")
        cc1, cc2, cc3, cc4 = st.columns(4)
        mom = cmd_snap["mom_growth_pct"]
        cc1.metric(
            "Latest month sales",
            format_inr(cmd_snap["latest_month_sales"]),
            delta=f"{mom:+.1f}% MoM" if mom is not None else "MoM N/A",
        )
        cc2.metric(
            "Validated outstanding",
            format_inr(cmd_snap["validated_outstanding"])
            if cmd_snap["financial_validated"]
            else "Validation required",
        )
        cc3.metric(
            "Expiry risk (expired / <=90d)",
            f"{cmd_snap['expired_batches']} / {cmd_snap['near_expiry_batches']}"
            if cmd_snap["inventory_available"]
            else "Unavailable",
        )
        cc4.metric(
            "Assigned rep coverage",
            f"{cmd_snap['rep_coverage_pct']:.1f}%"
            if cmd_snap["rep_coverage_pct"] is not None
            else "N/A",
        )
        if not cmd_snap["financial_validated"]:
            st.warning(
                "Financial validation required: run Marg accounting reconciliation under Customer Intelligence to unlock validated receivables KPIs."
            )
        if not cmd_snap["inventory_available"]:
            st.info(
                "Inventory source not yet synced for this snapshot — open Inventory Intelligence once to populate stock & batch metrics."
            )

        st.markdown("**Today's priority actions**")
        if bi_active.empty:
            st.success("Zero unresolved cross-module priority alerts.")
        else:
            st.dataframe(
                bi_active[["id", "severity", "alert_type", "title", "recommended_action", "assigned_to", "status"]],
                width="stretch",
                height=300,
                hide_index=True,
                alt="Unified cross-module priority alerts",
            )
            can_manage = bool(current_user and has_permission(current_user.get("role"), "manage_field_visits"))
            if can_manage:
                amap = bi_active.set_index("id").to_dict("index")
                with st.form("bi_alert_update_form", clear_on_submit=True):
                    ua1, ua2, ua3 = st.columns(3)
                    sel_al = ua1.selectbox(
                        "Select alert",
                        bi_active["id"].tolist(),
                        format_func=lambda aid: f"#{aid} · [{amap[aid]['severity']}] {amap[aid]['title'][:45]}",
                        key="cc_sel_alert_id",
                    )
                    new_st = ua2.selectbox("New status", list(BI_ALERT_STATUSES), index=1, key="cc_new_st")
                    assignee = ua3.text_input("Assigned user", key="cc_assign_in")
                    res_note = st.text_input("Resolution / action note", key="cc_note_in")
                    if st.form_submit_button("Update alert & log action"):
                        update_bi_alert_status(
                            con,
                            alert_id=int(sel_al),
                            new_status=new_st,
                            assigned_to=assignee or None,
                            resolution_notes=res_note or None,
                            acting_user_id=int(current_user["user_id"]),
                            actor=str(current_user["username"]),
                        )
                        st.success(f"Updated alert #{sel_al} -> {new_st}.")
                        st.rerun()

    with sub_tabs[2]:
        briefing_txt = build_daily_briefing_text(
            selected=selected,
            cmd_snap=cmd_snap,
            cust_df=cust,
            visits_df=visits,
        )
        st.code(briefing_txt, language=None)
        st.download_button(
            "Download daily briefing (.txt)",
            data=briefing_txt.encode("utf-8"),
            file_name=f"aaradhya_daily_briefing_{selected.cutoff_date}.txt",
            mime="text/plain",
            key="dl_daily_briefing_btn",
        )
        act_log_df = load_bi_action_log(con)
        if not act_log_df.empty:
            st.markdown("**Unified cross-module action log**")
            st.dataframe(act_log_df, width="stretch", hide_index=True, alt="Unified BI action log")

    with sub_tabs[3]:
        render_daily_operations_tab(con, cust, sales)
