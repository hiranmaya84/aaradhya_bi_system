"""Management Dashboard: consolidated business overview, KPIs, alerts/actions pulse, and daily ops."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app_modules.operations_reports_view import render_daily_operations_tab
from app_modules.overview_view import render_overview_kpis, render_overview_tab
from core.action_engine import compute_action_metrics, load_actions
from core.alert_engine import load_alerts, sync_alerts
from core.database import (
    load_field_visits,
    load_import_audit,
    load_invoices,
    load_visit_followups,
)


def render_management_dashboard(
    con,
    selected,
    key: str,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    cfg: dict,
) -> None:
    """Render consolidated Management Dashboard combining overview, ops pulse, and daily control."""
    sales, invoices, n = render_overview_kpis(cust, selected)

    invdf = load_invoices(con, key)
    visits = load_field_visits(con)
    followups = load_visit_followups(con)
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

    actions_df = load_actions(con)
    act_metrics = compute_action_metrics(actions_df)
    active_alerts = load_alerts(con, active_only=True)

    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Active alerts", f"{len(active_alerts):,}")
    p2.metric("Critical alerts", f"{int((active_alerts['severity'] == 'Critical').sum()) if not active_alerts.empty else 0:,}")
    p3.metric("Open actions", f"{act_metrics['total_open']:,}")
    p4.metric("High/Critical open actions", f"{act_metrics['high_priority_open']:,}")

    sub_tabs = st.tabs(["Business overview", "Daily operations control"])
    with sub_tabs[0]:
        render_overview_tab(cust, monthly, selected)
    with sub_tabs[1]:
        render_daily_operations_tab(con, cust, sales)
