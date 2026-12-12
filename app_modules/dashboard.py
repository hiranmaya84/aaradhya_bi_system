"""Management Dashboard: Unified Command Centre, Business Overview, Daily Ops & Briefings."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from app_modules.operations_reports_view import render_daily_operations_tab
from app_modules.overview_view import render_overview_kpis, render_overview_tab
from core.action_engine import compute_action_metrics, load_actions
from core.alert_engine import sync_alerts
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
from core.marg_parser import complete_month_cutoff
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
    archive_dir=None,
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

    crit_cnt = (
        int((bi_active["severity"].astype(str).str.lower() == "critical").sum())
        if not bi_active.empty and "severity" in bi_active.columns
        else 0
    )
    sub_tabs = st.tabs(
        [
            "Unified command centre",
            "Business overview",
            "Daily briefing & action log",
            "Daily operations control",
            "Pain points & achievements",
            "BI KPI Scorecard",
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
        latest_month = (
            str(monthly.iloc[-1]["month"])
            if monthly is not None and not monthly.empty and "month" in monthly.columns
            else None
        )
        latest_complete_month = complete_month_cutoff(str(selected.cutoff_date)) if latest_month else None
        month_is_partial = bool(
            latest_month and latest_complete_month and latest_month > latest_complete_month
        )
        latest_label = (
            f"Latest month sales ({latest_month}{' MTD' if month_is_partial else ''})"
            if latest_month
            else "Latest month sales"
        )
        mom_delta = f"{mom:+.1f}% MoM" if mom is not None else None
        if mom_delta and month_is_partial:
            mom_delta += " · complete months"
        with st.grid(4, gap="small"):
            st.metric(
                latest_label,
                format_inr(cmd_snap["latest_month_sales"]),
                delta=mom_delta,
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

        # 2-Column Main Content Chart Split (Revenue Overview + Segment Donut)
        chart_left, chart_right = st.columns([1.45, 1.0], gap="medium")
        with chart_left:
            with st.container(border=True):
                st.markdown(":material/show_chart: Revenue Overview")
                if monthly is not None and not monthly.empty and "sales" in monthly.columns:
                    m_plot = monthly.copy()
                    x_col = "month" if "month" in m_plot.columns else m_plot.columns[0]
                    m_plot = m_plot.tail(12)
                    fig_rev = go.Figure()
                    fig_rev.add_trace(
                        go.Scatter(
                            x=m_plot[x_col].astype(str),
                            y=pd.to_numeric(m_plot["sales"], errors="coerce").fillna(0.0),
                            mode="lines+markers",
                            line=dict(color="#2563EB", width=3, shape="spline"),
                            marker=dict(size=6, color="#FFFFFF", line=dict(color="#2563EB", width=2)),
                            fill="tozeroy",
                            fillcolor="rgba(37, 99, 235, 0.14)",
                            hovertemplate="%{x}<br>₹%{y:,.0f}<extra></extra>",
                        )
                    )
                    fig_rev.update_layout(
                        height=280,
                        margin=dict(l=10, r=10, t=10, b=10),
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(0,0,0,0)",
                        xaxis=dict(showgrid=False, zeroline=False),
                        yaxis=dict(showgrid=True, gridcolor="#E2E8F0", zeroline=False),
                        showlegend=False,
                    )
                    st.plotly_chart(fig_rev, width="stretch", config={"displayModeBar": False})
                else:
                    st.info("Monthly revenue series unavailable for this snapshot.")

        with chart_right:
            with st.container(border=True):
                st.markdown(":material/group: Sales by Segment")
                seg_col = next(
                    (c for c in ("segment", "lifecycle_stage", "tier", "area") if c in cust.columns),
                    None,
                )
                val_col = next(
                    (c for c in ("total_sales", "sales_total", "net_sales", "sales") if c in cust.columns),
                    None,
                )
                if seg_col and val_col:
                    seg_df = (
                        cust.assign(**{
                            seg_col: cust[seg_col].fillna("Other").astype(str),
                            val_col: pd.to_numeric(cust[val_col], errors="coerce").fillna(0.0),
                        })
                        .groupby(seg_col, as_index=False)[val_col]
                        .sum()
                        .sort_values(val_col, ascending=False)
                    )
                    if len(seg_df) > 4:
                        top4 = seg_df.head(4)
                        other_val = float(seg_df.iloc[4:][val_col].sum())
                        seg_df = pd.concat(
                            [top4, pd.DataFrame([{seg_col: "Others", val_col: other_val}])],
                            ignore_index=True,
                        )
                    palette = ["#2563EB", "#7C3AED", "#16A34A", "#F59E0B", "#0EA5E9"]
                    fig_donut = go.Figure(
                        data=[
                            go.Pie(
                                labels=seg_df[seg_col],
                                values=seg_df[val_col],
                                hole=0.62,
                                marker=dict(colors=palette[: len(seg_df)]),
                                textinfo="none",
                                hovertemplate="%{label}: ₹%{value:,.0f} (%{percent})<extra></extra>",
                            )
                        ]
                    )
                    fig_donut.update_layout(
                        height=280,
                        margin=dict(l=5, r=5, t=10, b=10),
                        paper_bgcolor="rgba(0,0,0,0)",
                        legend=dict(orientation="v", yanchor="middle", y=0.5, xanchor="left", x=1.02),
                        annotations=[
                            dict(
                                text=f"<b>{n:,}</b><br>Chemists",
                                x=0.5,
                                y=0.5,
                                font=dict(size=13, color="#0F172A"),
                                showarrow=False,
                            )
                        ],
                    )
                    st.plotly_chart(fig_donut, width="stretch", config={"displayModeBar": False})
                else:
                    st.info("Customer segment breakdown unavailable.")

        search_q = str(st.session_state.get("global_search_query", "") or "").strip().lower()
        with st.container(border=True):
            fm_hdr, fm_btn = st.columns([3.5, 1.0], vertical_alignment="center")
            with fm_hdr:
                st.markdown(":material/bolt: Fast-Moving Items (High Velocity SKUs)")
            with fm_btn:
                if st.button("View All →", key="dash_fm_view_all", width="stretch"):
                    st.session_state["main_nav_section"] = "Product Intelligence"
                    st.rerun()
            if inv_products.empty or "movement_class" not in inv_products.columns:
                st.info("Sync Inventory Intelligence once to view Fast-Moving SKUs.")
            else:
                fm_df = inv_products[inv_products["movement_class"] == "Fast moving"].copy()
                if fm_df.empty:
                    fm_df = inv_products[inv_products["movement_class"].isin(["Fast moving", "Moving"])].copy()
                if search_q and not fm_df.empty:
                    fm_df = fm_df[
                        fm_df["product_name"].astype(str).str.lower().str.contains(search_q, na=False)
                        | fm_df["product_code"].astype(str).str.lower().str.contains(search_q, na=False)
                    ]
                if fm_df.empty:
                    st.info("No fast-moving SKUs match the current filter in this snapshot.")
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
                            "unit": st.column_config.TextColumn("Unit", width="small"),
                            "stock_alert_severity": st.column_config.TextColumn("Stock alert", width="small"),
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
                st.markdown(":material/warning: Today's priority actions")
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
            st.markdown(":material/sync_alt: Unified cross-module action log")
            st.dataframe(
                act_log_df,
                column_config={
                    "id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "alert_id": st.column_config.NumberColumn("Alert #", format="%d", width="small"),
                    "module": st.column_config.TextColumn("Module", width="small"),
                    "entity_type": st.column_config.TextColumn("Entity type", width="small"),
                    "entity_code": st.column_config.TextColumn("Entity code", width="small"),
                    "action": st.column_config.TextColumn("Action"),
                    "assigned_user": st.column_config.TextColumn("Assigned to"),
                    "due_date": st.column_config.TextColumn("Due"),
                    "priority": st.column_config.TextColumn("Priority", width="small"),
                    "status": st.column_config.TextColumn("Status", width="small"),
                    "outcome": st.column_config.TextColumn("Outcome"),
                    "created_by": st.column_config.TextColumn("Created by", width="small"),
                    "updated_at": st.column_config.TextColumn("Updated"),
                },
                width="stretch",
                hide_index=True,
                alt="Unified BI action log",
            )

    with sub_tabs[3]:
        render_daily_operations_tab(con, cust, sales)

    with sub_tabs[4]:
        render_pain_points_achievements_dashboard(
            con, cust, monthly, selected, cfg, current_user
        )

    with sub_tabs[5]:
        render_bi_kpi_justification_tab(
            con, archive_dir, selected, cust, monthly, cfg, current_user=current_user
        )


def render_pain_points_achievements_dashboard(
    con,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    selected,
    cfg: dict,
    current_user: dict | None = None,
) -> None:
    """Render a dedicated dashboard showcasing business pain points and achievements."""
    st.subheader(":material/warning: Business Pain Points & Achievements")
    st.caption("Visible insights into revenue leakage, receivables risk, customer health, and growth opportunities.")

    skey = str(getattr(selected, "snapshot_key", "") or "") if selected is not None else ""
    cutoff_str = str(getattr(selected, "cutoff_date", "") or "") if selected is not None else ""
    invdf = load_invoices(con, skey) if skey else pd.DataFrame()
    fin_runs = load_financial_reconciliation_runs(con)
    fin_metrics = (
        load_financial_customer_metrics(con, int(fin_runs.iloc[0]["run_id"]))
        if not fin_runs.empty
        else pd.DataFrame()
    )

    c1, c2 = st.columns(2)

    with c1:
        st.markdown("**🔴 Revenue Leakage & Validation**")
        if not invdf.empty:
            total_validated = float(pd.to_numeric(invdf["final_amount"], errors="coerce").fillna(0.0).sum())
            line_row = con.execute(
                "SELECT COALESCE(SUM(line_amount), 0) FROM invoice_lines WHERE snapshot_key=?",
                (skey,),
            ).fetchone()
            total_raw = float(line_row[0] or 0.0) if line_row else 0.0
            leakage_pct = ((total_raw - total_validated) / total_raw * 100.0) if total_raw > 0 else 0.0
            st.metric("Raw invoice-line total", format_inr(total_raw))
            st.metric(
                "Validated invoice sales",
                format_inr(total_validated),
                delta=f"{leakage_pct:+.1f}% vs line total",
                delta_color="off",
            )
            st.caption("Difference reflects round-offs, taxes, and unallocated line items between `dis` and `mdis`.")
        else:
            st.info("No invoice records loaded for this snapshot.")

        st.markdown("**🟡 Receivables & Reconciliation Risk**")
        reconciled_pct = 0.0
        overdue_30d = 0.0
        if not fin_runs.empty and not fin_metrics.empty:
            latest_run = fin_runs.iloc[0]
            tot_cnt = len(fin_metrics)
            rec_cnt = int((fin_metrics["reconciliation_status"] == "Reconciled").sum()) if "reconciliation_status" in fin_metrics.columns else 0
            reconciled_pct = (rec_cnt / tot_cnt * 100.0) if tot_cnt > 0 else 0.0
            overdue_30d = float(
                (
                    pd.to_numeric(fin_metrics.get("bucket_31_60", 0), errors="coerce").fillna(0.0)
                    + pd.to_numeric(fin_metrics.get("bucket_61_90", 0), errors="coerce").fillna(0.0)
                    + pd.to_numeric(fin_metrics.get("bucket_90_plus", 0), errors="coerce").fillna(0.0)
                ).sum()
            )
            st.metric("Ledger reconciliation run", f"#{int(latest_run['run_id'])}")
            st.metric("Reconciled accounts %", f"{reconciled_pct:.1f}%")
            st.metric("Overdue (>30d)", format_inr(overdue_30d))
        else:
            st.warning("No financial reconciliation runs found. Import ledger to unlock receivables KPIs.")

        st.markdown("**🔴 AKYK Customer Exclusion Impact**")
        if cust is not None and not cust.empty:
            akkyk_cust = cust[cust["code"] == "AKYK"]
            if not akkyk_cust.empty:
                st.metric("Excluded customer AKYK", f"{len(akkyk_cust)} record(s) filtered")
                st.caption("Customer code AKYK is excluded before all aggregations per business rule.")
            else:
                st.success("No AKYK records in current snapshot — exclusion rule active.")
        else:
            st.info("No customer data loaded.")

    with c2:
        st.markdown("**🟢 Customer Health & Lifecycle**")
        if cust is not None and not cust.empty:
            avg_behavior = cust["behaviour_score"].mean() if "behaviour_score" in cust.columns else None
            if avg_behavior is not None:
                st.metric("Avg. behaviour score", f"{avg_behavior:.1f} / 100")
            growth_avg = cust["growth_score"].mean() if "growth_score" in cust.columns else None
            if growth_avg is not None:
                st.metric("Avg. growth score", f"{growth_avg:.1f} / 100")
            lc_dist = cust["lifecycle_stage"].value_counts() if "lifecycle_stage" in cust.columns else {}
            if len(lc_dist) > 0:
                fig_lc = go.Figure(data=[go.Pie(labels=list(lc_dist.keys()), values=list(lc_dist.values()), hole=0.5)])
                fig_lc.update_layout(height=200, margin=dict(l=5, r=5, t=5, b=5), paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_lc, width="stretch", config={"displayModeBar": False})
            st.caption("Lifecycle: New | Reactivated | Dormant | Declining | Growing | Active")

        st.markdown("**🟢 Reorder Cadence & Churn Risk**")
        thresholds = cfg.get("thresholds", {}) if cfg else {}
        overdue_factor = float(thresholds.get("reorder_overdue_factor", 1.5))
        min_invoices = int(thresholds.get("reorder_min_invoices", 3))
        try:
            from core.sales_calculations import compute_customer_reorder_cadence
            res = compute_customer_reorder_cadence(
                cust, invdf, cutoff_str, overdue_factor=overdue_factor, min_invoices=min_invoices
            )
            summary = res["summary"]
            c1a, c1b = st.columns(2)
            c1a.metric("Eligible repeat buyers", f"{summary['eligible_repeat_customers']:,}")
            c1b.metric("Early churn risk", f"{summary['early_churn_risk']:,}")
            c2a, c2b = st.columns(2)
            c2a.metric("Overdue reorder", f"{summary['overdue_reorder']:,}")
            c2b.metric("Due soon", f"{summary['due_soon']:,}")
            st.caption(f"Overdue ratio > {overdue_factor:.1f}x median cycle → check-in prompt.")
        except Exception as e:
            st.error(f"Reorder cadence compute error: {e}")

        st.markdown("**🟡 Rep Scorecard & Target Attainment**")
        targets = load_sales_targets(con)
        visits_df = load_field_visits(con)
        followups_df = load_visit_followups(con)
        assignments_df = load_customer_assignments(con)
        try:
            rep_df = compute_rep_scorecard(
                cust_df=cust,
                invdf=invdf,
                visits_df=visits_df,
                followups_df=followups_df,
                assignments_df=assignments_df,
                targets_df=targets,
                fin_metrics_df=fin_metrics,
                cutoff_date=cutoff_str,
                cfg=cfg,
            )
            if not rep_df.empty and "target_attainment_pct" in rep_df.columns:
                att = pd.to_numeric(rep_df["target_attainment_pct"], errors="coerce").dropna()
                st.metric("Reps above 100% target", f"{int((att >= 100).sum())}" if not att.empty else "0")
                st.metric("Avg. target attainment", f"{att.mean():.1f}%" if not att.empty else "N/A")
            elif not rep_df.empty:
                st.metric("Active reps tracked", f"{len(rep_df)}")
        except Exception as e:
            st.caption(f"Rep scorecard error: {e}")

    st.markdown("---")
    st.markdown("**🏆 Key Achievements This Snapshot**")

    ach1, ach2, ach3 = st.columns(3)

    with ach1:
        st.markdown("**Revenue Growth**")
        if monthly is not None and not monthly.empty and "sales" in monthly.columns:
            mom = float(monthly["sales"].pct_change().iloc[-1]) * 100 if len(monthly) > 1 else 0.0
            st.metric("MoM sales growth", f"{mom:+.1f}%")
            st.caption("Month-over-month validated revenue trend.")
        else:
            st.info("Monthly series unavailable.")

    with ach2:
        st.markdown("**Customer Growth Opportunities**")
        if cust is not None and not cust.empty and "growth_score" in cust.columns:
            top_growers = cust.nlargest(3, "growth_score")[["code", "customer_name", "growth_score"]]
            for _, r in top_growers.iterrows():
                st.write(f"• **{r['code']}** – {r['customer_name']}: growth {r['growth_score']:.0f}")
        else:
            st.info("Growth data pending.")

    with ach3:
        st.markdown("**Inventory & Stock Health**")
        inv_products = load_inventory_products(con, skey) if skey else pd.DataFrame()
        inv_batches = load_inventory_batches(con, skey) if skey else pd.DataFrame()
        if not inv_products.empty:
            fast_inv = inv_products[inv_products["movement_class"] == "Fast moving"]
            near_exp = int(
                inv_batches["expiry_bucket"].isin(["Expired", "0-30 days", "31-60 days", "61-90 days"]).sum()
            ) if not inv_batches.empty and "expiry_bucket" in inv_batches.columns else 0
            st.metric("Fast-moving SKUs", f"{len(fast_inv):,}")
            st.metric("Expiry risk batches (≤90d)", f"{near_exp:,}")
            st.caption("Stock health from Inventory Intelligence module.")
        else:
            st.info("Sync Inventory Intelligence to populate stock metrics.")

    st.divider()
    st.markdown("**📋 Immediate Action Priorities**")
    priorities = []
    if fin_runs.empty or reconciled_pct < 80.0:
        priorities.append("🔴 Run Marg Outstanding/Ledger reconciliation → unlock full receivables KPIs")
    if inv_products.empty:
        priorities.append("🟡 Sync Inventory Intelligence → view fast-moving SKUs & expiry risk")
    if cust is not None and not cust.empty and "behaviour_score" in cust.columns:
        priorities.append("🟢 Review customer behaviour scores → identify churn risks & growth opportunities")
    if priorities:
        for p in priorities:
            st.write(p)
    else:
        st.success("All core metrics green — no immediate pain points detected for this snapshot.")


def render_bi_kpi_justification_tab(
    con,
    archive_dir,
    selected,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    cfg: dict,
    *,
    current_user: dict | None = None,
) -> None:
    """Render the 6-Pillar BI KPI Justification Scorecard & Walk-Forward Forecast Backtest."""
    from core.sales_calculations import compute_bi_kpi_justification_scorecard

    st.subheader(":material/fact_check: Executive BI KPI Justification Scorecard")
    st.caption(
        "Tracks Forecast Accuracy (walk-forward MAPE), Multi-FY Growth, Profit Margins, "
        "Credit Health, Inventory Dilution & Expiry Risk, and Field Execution."
    )

    kpis = compute_bi_kpi_justification_scorecard(con, archive_dir, selected, cust, monthly, cfg)
    is_admin = bool(current_user and str(current_user.get("role") or "") in ("Administrator", "Super Admin"))

    with st.grid(4, gap="small"):
        st.metric(
            "Forecast MAPE (Backtest)",
            f"{kpis['mape_pct']:.1f}%" if kpis["mape_pct"] is not None else "Need >=6m",
            delta=f"Bias {kpis['bias_pct']:+.1f}%" if kpis["bias_pct"] is not None else None,
            delta_color="off",
            border=True,
            height="stretch",
        )
        st.metric(
            "Projected FY Pace",
            f"{kpis['fy_pace_pct']:.1f}%",
            delta=format_inr(kpis["projected_fy_sales"]),
            delta_color="off",
            border=True,
            height="stretch",
        )
        st.metric(
            "Gross Margin (Snapshot)",
            f"{kpis['gross_margin_pct']:.2f}%" if is_admin else "Admin Only",
            delta=format_inr(kpis["gross_profit"]) if is_admin else None,
            delta_color="normal" if is_admin else "off",
            border=True,
            height="stretch",
        )
        st.metric(
            ">60d Overdue / <=90d Expiry",
            format_inr(kpis["overdue_gt_60"]),
            delta=f"Expiry risk: {format_inr(kpis['near_exp_val'])}",
            delta_color="off",
            border=True,
            height="stretch",
        )

    sc_df = kpis["scorecard_df"]
    if not is_admin:
        sc_df = sc_df[~sc_df["Pillar"].str.startswith("3. Profitability")]

    st.dataframe(
        sc_df,
        column_config={
            "Pillar": st.column_config.TextColumn("Pillar", width="medium"),
            "KPI": st.column_config.TextColumn("KPI", width="medium"),
            "Value": st.column_config.TextColumn("Current Value", width="medium"),
            "Target": st.column_config.TextColumn("Target", width="small"),
            "Status": st.column_config.TextColumn("Status", width="small"),
        },
        width="stretch",
        height=440,
        hide_index=True,
    )
    st.download_button(
        "Download BI KPI Scorecard CSV",
        data=sc_df.to_csv(index=False).encode("utf-8"),
        file_name=f"aaradhya_bi_kpi_scorecard_{getattr(selected, 'cutoff_date', 'snapshot')}.csv",
        mime="text/csv",
        key="dl_bi_kpi_scorecard_btn",
    )

    bt_df = kpis["backtest_df"]
    if not bt_df.empty:
        with st.expander("Forecast Accuracy Walk-Forward Backtest (Actual vs Predicted)", expanded=False):
            st.dataframe(
                bt_df,
                column_config={
                    "actual_sales": st.column_config.NumberColumn("Actual (₹)", format="₹%.0f"),
                    "predicted_sales": st.column_config.NumberColumn("Predicted (₹)", format="₹%.0f"),
                    "error_pct": st.column_config.NumberColumn("Abs Error %", format="%.1f%%"),
                    "in_80_band": st.column_config.CheckboxColumn("Within 80% Band"),
                },
                width="stretch",
                hide_index=True,
            )
