"""Overview KPI header and Overview tab UI."""

from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

from core.formatting import format_inr
from core.marg_parser import complete_month_cutoff


def render_overview_kpis(cust: pd.DataFrame, selected) -> tuple[float, int, int]:
    """Render compact top-level snapshot KPI summary cards and return (sales, invoices, customer_count)."""
    sales = float(cust.total_sales.sum())
    invoices = int(cust.invoice_count.sum())
    n = len(cust)
    repeat = int((cust.invoice_count > 1).sum())
    repeat_pct = (repeat / n * 100.0) if n > 0 else 0.0

    with st.grid(4, gap="small"):
        st.metric("Recorded sales", format_inr(sales), border=True, height="stretch")
        st.metric("Sales invoices", f"{invoices:,}", border=True, height="stretch")
        st.metric(
            "Customers",
            f"{n:,}",
            delta=f"Behaviour {cust.behaviour_score.mean():.0f} · Growth {cust.growth_score.mean():.0f}",
            delta_color="off",
            border=True,
            height="stretch",
        )
        st.metric(
            "Repeat purchasers",
            f"{repeat:,}",
            delta=f"{repeat_pct:.0f}% repeat · Cutoff {selected.cutoff_date}",
            delta_color="off",
            border=True,
            height="stretch",
        )
    return sales, invoices, n


def render_overview_tab(cust: pd.DataFrame, monthly: pd.DataFrame, selected) -> None:
    """Render the Overview tab (monthly sales trend, segmentation, and MoM comparison)."""
    left, right = st.columns([1.45, 1], gap="medium")
    with left:
        with st.container(border=True):
            st.subheader(":material/bar_chart: Monthly sales trend")
            if not monthly.empty:
                st.bar_chart(monthly.set_index("month")["sales"], alt="Monthly recorded sales trend")
            st.caption(
                "Monthly sales use validated mdis.FINAL amounts. Partial trailing months are shown for run-rate visibility."
            )
    with right:
        with st.container(border=True):
            st.subheader(":material/pie_chart: Customer segments")
            seg = (
                cust.groupby("segment", as_index=False)
                .agg(customers=("code", "count"), sales=("total_sales", "sum"))
                .sort_values("customers", ascending=False)
            )
            seg_display = seg.copy()
            seg_display["sales"] = seg_display["sales"].map(format_inr)
            st.dataframe(
                seg_display,
                column_config={
                    "segment": st.column_config.TextColumn("Segment"),
                    "customers": st.column_config.NumberColumn("Chemists", format="%d"),
                    "sales": st.column_config.TextColumn("Recorded sales"),
                },
                hide_index=True,
                width="stretch",
                alt="Customer segmentation summary",
            )

    complete = monthly[monthly.month <= complete_month_cutoff(selected.cutoff_date)]
    if len(complete) >= 2:
        a = complete.iloc[-2]
        b = complete.iloc[-1]
        pct = (b.sales - a.sales) / a.sales * 100 if a.sales else np.nan
        with st.container(border=True):
            st.markdown("**Latest complete-month comparison**")
            with st.grid(3, gap="small"):
                st.metric(f"{a.month} sales", format_inr(a.sales), border=True, height="stretch")
                st.metric(f"{b.month} sales", format_inr(b.sales), border=True, height="stretch")
                st.metric("Month-on-month change", f"{pct:+.1f}%" if pd.notna(pct) else "N/A", border=True, height="stretch")
