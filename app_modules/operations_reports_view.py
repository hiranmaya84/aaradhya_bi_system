"""Daily operations control and automated reports & alerts tabs."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.database import ensure_invoice_detail, load_field_visits, load_invoices
from core.formatting import format_inr
from core.sales_calculations import (
    compute_alert_register,
    compute_management_attention,
    compute_report_period_metrics,
)
from exports.csv_export import build_management_report_text


def render_daily_operations_tab(con, cust: pd.DataFrame, sales: float) -> None:
    """Render daily sales operations & management control centre."""
    st.subheader("Daily sales operations & management control centre")
    st.caption(
        "A daily operating view combining the selected Marg snapshot with field-visit records. Sales are from mdis.FINAL; visit activity is manually recorded."
    )
    visits = load_field_visits(con)
    today = pd.Timestamp(date.today())
    if not visits.empty:
        visits["visit_date"] = pd.to_datetime(visits["visit_date"], errors="coerce")
        visits["next_followup"] = pd.to_datetime(visits["next_followup"], errors="coerce")

    due = (
        pd.DataFrame()
        if visits.empty
        else visits[
            (visits.next_followup.notna())
            & (visits.next_followup <= today)
            & (~visits.status.eq("Cancelled"))
        ]
    )
    todays = (
        pd.DataFrame() if visits.empty else visits[(visits.visit_date.dt.date == date.today())]
    )
    overdue_customers = cust[cust.days_since > 30].copy()
    reactivation = cust[cust.days_since > 60].copy()

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Recorded sales", format_inr(sales))
    k2.metric("Customers needing contact", len(overdue_customers))
    k3.metric("Reactivation priorities", len(reactivation))
    k4.metric("Follow-ups due", len(due))
    k5.metric("Today's visit records", len(todays))

    st.markdown("**Management attention list**")
    priorities = compute_management_attention(cust)
    showcols = [
        c
        for c in [
            "code",
            "customer_name",
            "city",
            "area",
            "total_sales",
            "invoice_count",
            "last_purchase",
            "days_since",
            "segment",
            "growth_score",
            "management_reason",
        ]
        if c in priorities.columns
    ]
    if priorities.empty:
        st.success("No customers currently meet these contact-priority rules.")
    else:
        st.dataframe(priorities[showcols], width="stretch", height=330, alt="Management attention list", hide_index=True)
    csv_download(
        priorities[showcols],
        "aaradhya_daily_management_attention.csv",
        "Download management attention list",
    )

    left, right = st.columns(2)
    with left:
        st.markdown("**Today's planned / recorded visits**")
        if todays.empty:
            st.info("No visit records dated today.")
        else:
            todays_display = todays[
                ["visit_date", "representative", "customer_code", "customer_name", "status", "outcome", "next_followup"]
            ].copy()
            todays_display["visit_date"] = todays_display.visit_date.dt.strftime("%Y-%m-%d")
            todays_display["next_followup"] = todays_display.next_followup.dt.strftime("%Y-%m-%d")
            st.dataframe(todays_display, width="stretch", alt="Today's visit records", hide_index=True)

    with right:
        st.markdown("**Follow-ups due or overdue**")
        if due.empty:
            st.success("No follow-ups currently due.")
        else:
            due_ops_display = due[
                ["visit_date", "representative", "customer_code", "customer_name", "status", "outcome", "next_followup"]
            ].copy()
            due_ops_display["visit_date"] = due_ops_display.visit_date.dt.strftime("%Y-%m-%d")
            due_ops_display["next_followup"] = due_ops_display.next_followup.dt.strftime("%Y-%m-%d")
            st.dataframe(due_ops_display, width="stretch", alt="Follow-ups due or overdue", hide_index=True)

    st.markdown("**Representative activity summary**")
    if visits.empty:
        st.info("No field-visit activity has been recorded yet.")
    else:
        rep_summary = (
            visits.groupby("representative")
            .agg(
                visit_records=("visit_id", "count"),
                completed_visits=("status", lambda x: int((x == "Completed").sum())),
                planned_visits=("status", lambda x: int((x == "Planned").sum())),
                reported_order_value=("order_value", "sum"),
            )
            .sort_values("completed_visits", ascending=False)
        )
        st.dataframe(
            rep_summary.style.format({"reported_order_value": lambda v: format_inr(v)}),
            width="stretch",
            alt="Representative activity summary",
            hide_index=True,
        )
        csv_download(
            rep_summary.reset_index(),
            "aaradhya_representative_daily_activity.csv",
            "Download representative activity CSV",
        )
    st.caption(
        "This is a management queue, not a credit or employee-performance score. Reported visit order values are not verified sales. A customer contact priority is a transaction-derived prompt, not evidence of customer dissatisfaction or competitor activity."
    )


def render_reports_alerts_tab(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    sales: float,
    invoices: int,
    n: int,
) -> None:
    """Render automated business reports & management alerts tab."""
    st.subheader("Automated business reports & management alerts")
    st.caption(
        "Builds a downloadable report from the selected snapshot and manually recorded visit register. Alerts are prompts for review, not diagnoses of customer intent."
    )
    report_type = (
        st.segmented_control(
            "Reporting period",
            ["Daily operations", "Weekly review", "Monthly review"],
            default="Daily operations",
        )
        or "Daily operations"
    )
    alert_drop = st.slider(
        "Flag customer sales decline at or below (%)", min_value=10, max_value=60, value=20, step=5
    )

    invdf = None
    if report_type == "Weekly review":
        inv_count = ensure_invoice_detail(con, archive_dir, selected)
        if inv_count > 0:
            invdf = load_invoices(con, key)

    period_label, period_sales, period_invoices, period_customers = compute_report_period_metrics(
        report_type=report_type,
        cutoff_date=selected.cutoff_date,
        monthly=monthly,
        total_sales=sales,
        total_invoices=invoices,
        total_customers=n,
        invdf=invdf,
    )

    a, b, c = st.columns(3)
    a.metric("Report sales", format_inr(period_sales))
    b.metric("Report invoices", f"{period_invoices:,}")
    c.metric("Customers with sales", f"{period_customers:,}")

    alert_df = compute_alert_register(cust, alert_drop)
    st.markdown("**Management alert register**")
    if alert_df.empty:
        st.success("No customers meet the selected alert rules.")
    else:
        st.dataframe(
            alert_df.sort_values("days_since_purchase", ascending=False),
            width="stretch",
            height=330,
            alt="Management alert register",
            hide_index=True,
        )
    csv_download(
        alert_df, "aaradhya_management_alert_register.csv", "Download alert register CSV"
    )

    v = load_field_visits(con)
    if not v.empty:
        v["visit_date"] = pd.to_datetime(v["visit_date"], errors="coerce")
        v["next_followup"] = pd.to_datetime(v["next_followup"], errors="coerce")
        due_v = v[
            (v.next_followup.notna())
            & (v.next_followup <= pd.Timestamp(date.today()))
            & (v.status != "Cancelled")
        ]
        completed_v = v[v.status == "Completed"]
    else:
        due_v = pd.DataFrame()
        completed_v = pd.DataFrame()

    st.markdown("**Field activity summary**")
    x, y, z = st.columns(3)
    x.metric("Visit records", len(v))
    y.metric("Completed visits", len(completed_v))
    z.metric("Follow-ups due/overdue", len(due_v))

    report_text = build_management_report_text(
        period_label=period_label,
        source_file=selected.source_file,
        cutoff_date=selected.cutoff_date,
        total_sales=sales,
        total_invoices=invoices,
        total_customers=n,
        period_sales=period_sales,
        period_invoices=period_invoices,
        period_customers=period_customers,
        alert_df=alert_df,
        visit_count=len(v),
        completed_count=len(completed_v),
        due_count=len(due_v),
    )
    st.download_button(
        "Download management report (TXT)",
        report_text.encode("utf-8"),
        file_name="aaradhya_management_report.txt",
        mime="text/plain",
    )
    st.caption(
        "Daily report sales use the full selected snapshot. Weekly values use invoice dates in the final seven days through the snapshot cutoff. Monthly values use the latest complete month only. Alerts are generated from transaction-derived recency/trend and recorded visit data; they do not infer motivation, satisfaction, creditworthiness or causation."
    )
