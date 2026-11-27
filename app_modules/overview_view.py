"""Overview KPI header and Overview tab UI."""

from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

from core.formatting import format_inr
from core.marg_parser import complete_month_cutoff


def render_overview_kpis(cust: pd.DataFrame, selected) -> tuple[float, int, int]:
    """Render top-level snapshot KPI metrics and return (sales, invoices, customer_count)."""
    sales = float(cust.total_sales.sum())
    invoices = int(cust.invoice_count.sum())
    n = len(cust)
    repeat = int((cust.invoice_count > 1).sum())

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Recorded sales", format_inr(sales))
    c2.metric("Sales invoices", f"{invoices:,}")
    c3.metric("Customers", f"{n:,}")
    c4.metric("Repeat purchasers", f"{repeat:,}")
    c5.metric("Avg behaviour score", f"{cust.behaviour_score.mean():.1f}/100")

    c6, c7, c8 = st.columns(3)
    c6.metric("Avg growth opportunity", f"{cust.growth_score.mean():.1f}/100")
    c7.metric("Data cutoff", selected.cutoff_date)
    c8.metric("Snapshot status", selected.status)
    return sales, invoices, n


def render_overview_tab(cust: pd.DataFrame, monthly: pd.DataFrame, selected) -> None:
    """Render the Overview tab (monthly sales trend, segmentation, and MoM comparison)."""
    left, right = st.columns([1.5, 1])
    with left:
        st.subheader("Monthly sales trend")
        if not monthly.empty:
            st.bar_chart(monthly.set_index("month")["sales"], alt="Monthly recorded sales trend")
        st.caption(
            "Monthly sales use mdis.FINAL. Incomplete months are displayed but should not be compared as full months."
        )
    with right:
        st.subheader("Customer segmentation")
        seg = (
            cust.groupby("segment")
            .agg(customers=("code", "count"), sales=("total_sales", "sum"))
            .sort_values("customers", ascending=False)
        )
        st.dataframe(
            seg.style.format({"sales": lambda v: format_inr(v)}),
            width="stretch",
            alt="Customer segmentation summary",
        )

    st.subheader("Latest complete-month comparison")
    complete = monthly[monthly.month <= complete_month_cutoff(selected.cutoff_date)]
    if len(complete) >= 2:
        a = complete.iloc[-2]
        b = complete.iloc[-1]
        pct = (b.sales - a.sales) / a.sales * 100 if a.sales else np.nan
        x, y, z = st.columns(3)
        x.metric(f"{a.month} sales", format_inr(a.sales))
        y.metric(f"{b.month} sales", format_inr(b.sales))
        z.metric("Month-on-month", f"{pct:+.1f}%" if pd.notna(pct) else "N/A")
