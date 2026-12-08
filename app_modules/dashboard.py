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

    p1_cnt = len(active_alerts)
    crit_cnt = int((active_alerts["severity"] == "Critical").sum()) if not active_alerts.empty else 0
    sub_tabs = st.tabs(
        [
            "Unified command centre",
            "Business overview",
            "Daily briefing & action log",
            "Daily operations control",
        ]
    )
    with sub_tabs[1]:
        render_overview_tab(cust, monthly, selected)

    with sub_tabs[0]:
        st.markdown("**Executive pulse & priority queue**")
        mom = cmd_snap["mom_growth_pct"]
        monthly_spark = (
            [float(v) for v in monthly["sales"].tail(6).tolist()]
            if monthly is not None and not monthly.empty
            else None
        )
        with st.grid(4, gap="small"):
            st.metric(
                "Latest month sales",
                format_inr(cmd_snap["latest_month_sales"]),
                delta=f"{mom:+.1f}% MoM" if mom is not None else None,
                border=True,
                height="stretch",
                chart_data=monthly_spark,
                chart_type="area" if monthly_spark else "line",
            )
            st.metric(
                "Validated overdue",
                format_inr(cmd_snap["validated_outstanding"])
                if cmd_snap["financial_validated"]
                else "Validation pending",
                delta="Reconciled ledger" if cmd_snap["financial_validated"] else "Run ledger recon",
                delta_color="off",
                border=True,
                height="stretch",
            )
            st.metric(
                "Expiry risk (expired / <=90d)",
                f"{cmd_snap['expired_batches']} / {cmd_snap['near_expiry_batches']}"
                if cmd_snap["inventory_available"]
                else "Unavailable",
                delta="Batch monitor" if cmd_snap["inventory_available"] else "Sync inventory",
                delta_color="off",
                border=True,
                height="stretch",
            )
            st.metric(
                "Unified priority alerts",
                f"{len(bi_active):,}",
                delta=f"{act_metrics['total_open']:,} actions · {crit_cnt:,} critical",
                delta_color="off",
                border=True,
                height="stretch",
            )
        if not cmd_snap["financial_validated"]:
            st.warning(
                "Financial validation required: run Marg accounting reconciliation under Customer Intelligence to unlock validated receivables KPIs.",
                title="Receivables reconciliation pending",
            )
        if not cmd_snap["inventory_available"]:
            st.info(
                "Inventory source not yet synced for this snapshot — open Inventory Intelligence once to populate stock & batch metrics.",
                title="Inventory cache not built yet",
            )

        st.divider()
        with st.container(border=True):
            st.markdown("**:material/bolt: Fast-Moving Items (High Velocity SKUs)**")
            if inv_products.empty or "movement_class" not in inv_products.columns:
                st.info("Sync Inventory Intelligence once to view Fast-Moving SKUs.")
            else:
                fm_df = inv_products[inv_products["movement_class"] == "Fast moving"].copy()
                if fm_df.empty:
                    fm_df = inv_products[inv_products["movement_class"].isin(["Fast moving", "Moving"])].copy()
                if fm_df.empty:
                    st.info("No fast-moving SKUs classified in this snapshot.")
                else:
                    fm_df = fm_df.sort_values(
                        ["sales_days_90d", "sales_qty_90d", "closing_qty"],
                        ascending=[False, False, False],
                        na_position="last",
                    ).head(25)
                    st.dataframe(
                        fm_df[
                            [
                                "product_code",
                                "product_name",
                                "unit",
                                "sales_days_90d",
                                "sales_qty_90d",
                                "closing_qty",
                                "stock_coverage_days",
                                "suggested_reorder_qty",
                                "stock_alert_severity",
                            ]
                        ],
                        column_config={
                            "product_code": st.column_config.TextColumn("Code", width="small"),
                            "product_name": st.column_config.TextColumn("Product"),
                            "sales_days_90d": st.column_config.NumberColumn("90d Sale Days", format="%d"),
                            "sales_qty_90d": st.column_config.NumberColumn("90d Sold Qty", format="%.1f"),
                            "closing_qty": st.column_config.NumberColumn("Closing Stock", format="%.1f"),
                            "stock_coverage_days": st.column_config.NumberColumn("Coverage (d)", format="%.1f d"),
                            "suggested_reorder_qty": st.column_config.NumberColumn("Reorder Qty", format="%.1f"),
                        },
                        width="stretch",
                        height=300,
                        hide_index=True,
                        alt="Fast-moving SKUs",
                    )

        st.divider()
        @st.fragment
        def _render_command_alert_queue() -> None:
            with st.container(border=True):
                st.markdown("**Today's priority actions**")
                live_alerts = load_bi_alerts(con, active_only=True)
                if live_alerts.empty:
                    st.success("Zero unresolved cross-module priority alerts.")
                    return
                sel_evt = st.dataframe(
                    live_alerts[["id", "severity", "alert_type", "title", "recommended_action", "assigned_to", "status"]],
                    column_config={
                        "id": st.column_config.NumberColumn("#", format="%d", width="small"),
                        "severity": st.column_config.TextColumn("Severity", width="small"),
                        "status": st.column_config.TextColumn("Status", width="small"),
                    },
                    on_select="rerun",
                    selection_mode="single-row",
                    width="stretch",
                    height=300,
                    hide_index=True,
                    alt="Unified cross-module priority alerts",
                )
                can_manage = bool(current_user and has_permission(current_user.get("role"), "manage_field_visits"))
                if can_manage:
                    amap = live_alerts.set_index("id").to_dict("index")
                    sel_rows = getattr(getattr(sel_evt, "selection", None), "rows", []) or []
                    default_aid = int(live_alerts.iloc[sel_rows[0]]["id"]) if sel_rows else int(live_alerts.iloc[0]["id"])
                    aid_list = live_alerts["id"].tolist()
                    with st.form("bi_alert_update_form", clear_on_submit=True):
                        ua1, ua2, ua3 = st.columns(3, vertical_alignment="bottom")
                        sel_al = ua1.selectbox(
                            "Select alert (or click row above)",
                            aid_list,
                            index=aid_list.index(default_aid) if default_aid in aid_list else 0,
                            format_func=lambda aid: f"#{aid} · [{amap[aid]['severity']}] {amap[aid]['title'][:42]}",
                            key="cc_sel_alert_id",
                        )
                        new_st = ua2.selectbox("New status", list(BI_ALERT_STATUSES), index=1, key="cc_new_st")
                        assignee = ua3.text_input("Assigned user", key="cc_assign_in")
                        res_note = st.text_input("Resolution / action note", key="cc_note_in")
                        if st.form_submit_button("Update alert & log action", type="primary"):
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

        _render_command_alert_queue()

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
