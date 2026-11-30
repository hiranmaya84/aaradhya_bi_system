"""Sales intelligence UI: trends, concentration, stability, customer mix, and growth decomposition."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.database import ensure_invoice_detail, load_invoice_lines, load_invoices
from core.formatting import format_inr
from core.sales_calculations import (
    classify_period_customer_mix,
    compute_growth_decomposition,
    compute_sales_concentration,
    compute_sales_stability,
    compute_sales_trends,
)


def render_sales_intelligence_tab(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    cfg: dict,
) -> None:
    """Render advanced sales trend, concentration, stability, mix, and decomposition views."""
    st.subheader("Advanced sales intelligence")
    st.caption(
        "Validated invoice-level sales using mdis.FINAL (customer code AKYK excluded). "
        "Growth decomposition identifies observed associations, not causal proof."
    )

    inv_count = ensure_invoice_detail(con, archive_dir, selected)
    if inv_count == 0:
        st.warning("Invoice-level detail is unavailable for this snapshot.")
        return

    invdf = load_invoices(con, key)
    lines_df = load_invoice_lines(con, key)
    thresholds = cfg.get("thresholds", {})

    trends = compute_sales_trends(invdf, selected.cutoff_date)
    ytd = trends["ytd_summary"]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"{ytd['fy_label']} sales", format_inr(ytd["fy_ytd_sales"]))
    k2.metric("Calendar YTD sales", format_inr(ytd["cal_ytd_sales"]))
    k3.metric(
        "Latest complete MoM",
        f"{ytd['mom_growth_pct']:+.1f}%" if ytd["mom_growth_pct"] is not None else "N/A",
    )
    k4.metric(
        "Latest quarter-on-quarter",
        f"{ytd['qoq_growth_pct']:+.1f}%" if ytd["qoq_growth_pct"] is not None else "N/A",
    )

    st.markdown("**Sales trend view**")
    granularity = st.selectbox(
        "Trend granularity",
        ["Monthly", "Weekly", "Daily", "Quarterly"],
        index=0,
        key="sales_trend_granularity",
    )
    if granularity == "Daily":
        tdf = trends["daily"]
        x_col = "date"
    elif granularity == "Weekly":
        tdf = trends["weekly"]
        x_col = "week_start"
    elif granularity == "Quarterly":
        tdf = trends["quarterly"]
        x_col = "quarter"
    else:
        tdf = trends["monthly"]
        x_col = "month"

    if not tdf.empty:
        fig = px.bar(
            tdf,
            x=x_col,
            y="sales",
            hover_data=["invoices", "customers"],
            title=f"{granularity} recorded sales (mdis.FINAL)",
            labels={x_col: granularity, "sales": "Sales (₹)"},
        )
        fig.update_layout(height=360, margin=dict(l=20, r=20, t=45, b=20))
        st.plotly_chart(fig, width="stretch")
        st.dataframe(tdf, width="stretch", alt=f"{granularity} sales trend table")
        csv_download(
            tdf, f"aaradhya_{granularity.lower()}_sales_trend.csv", f"Download {granularity.lower()} trend CSV"
        )

    st.divider()
    st.markdown("**Sales concentration & decline risk**")
    conc = compute_sales_concentration(cust)
    c0, c1, c2, c3 = st.columns(4)
    c0.metric("Top 5 customers share", f"{conc['top_5_share_pct']:.1f}%", delta=format_inr(conc["top_5_sales"]))
    c1.metric("Top 10 customers share", f"{conc['top_10_share_pct']:.1f}%", delta=format_inr(conc["top_10_sales"]))
    c2.metric("Top 20 customers share", f"{conc['top_20_share_pct']:.1f}%", delta=format_inr(conc["top_20_sales"]))
    c3.metric("Declining accounts (3m)", f"{len(conc['largest_declines']):,}")

    left, right = st.columns(2)
    with left:
        st.markdown("**Top 20 customers by recorded sales**")
        top_c = conc["top_customers"]
        if not top_c.empty:
            fig_top = px.bar(
                top_c.head(10).sort_values("total_sales"),
                x="total_sales",
                y="customer_name",
                orientation="h",
                labels={"total_sales": "Sales (₹)", "customer_name": "Customer"},
                title="Top 10 customers by recorded sales",
            )
            fig_top.update_layout(height=340, margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig_top, width="stretch")
            st.dataframe(
                top_c[["code", "customer_name", "total_sales", "sales_share_pct", "cumulative_share_pct", "invoice_count"]],
                width="stretch",
                alt="Top 20 customers concentration table",
            )
    with right:
        st.markdown("**Largest 3-month sales declines**")
        dec = conc["largest_declines"]
        if dec.empty:
            st.success("No customers show a 3-month sales decline.")
        else:
            st.dataframe(
                dec[["code", "customer_name", "prior3_sales", "recent3_sales", "sales_delta_3m", "days_since"]],
                width="stretch",
                alt="Customers with largest 3-month sales decline",
            )
            csv_download(dec, "aaradhya_largest_sales_declines.csv", "Download largest declines CSV")

    st.divider()
    st.markdown("**Sales stability (complete months)**")
    stab = compute_sales_stability(monthly, selected.cutoff_date)
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("Avg monthly sales", format_inr(stab["avg_monthly_sales"]))
    s2.metric("Monthly variation (CV)", f"{stab['cv_pct']:.1f}%")
    s3.metric("Highest month", stab["highest_month"], delta=format_inr(stab["highest_sales"]))
    s4.metric("Lowest month", stab["lowest_month"], delta=format_inr(stab["lowest_sales"]))
    st.caption(
        f"Based on {stab['complete_months']} complete months (consistency index {stab['consistency_score']:.1f}/100)."
    )

    st.divider()
    st.markdown("**New vs existing vs reactivated customer sales**")
    m1, m2 = st.columns(2)
    win_days = m1.selectbox(
        "Analysis window ending at cutoff (days)", [30, 60, 90], index=0, key="mix_win_days"
    )
    inactive_gap = int(
        m2.number_input(
            "Inactive gap threshold for reactivation (days)",
            min_value=15,
            max_value=180,
            value=int(thresholds.get("reactivated_gap_days", 60)),
            step=5,
            key="mix_inactive_gap",
        )
    )
    mix = classify_period_customer_mix(
        invdf, selected.cutoff_date, period_days=win_days, inactive_gap_days=inactive_gap
    )
    if not mix["summary"].empty:
        st.dataframe(
            mix["summary"].style.format({"sales": lambda v: format_inr(v)}),
            width="stretch",
            alt="New vs existing vs reactivated customer sales",
        )
        csv_download(
            mix["detail"],
            "aaradhya_period_customer_mix.csv",
            "Download period customer mix CSV",
        )
    else:
        st.info("No invoice activity within the selected window.")

    st.divider()
    st.markdown("**Sales growth decomposition (prior 3 complete months vs recent 3 complete months)**")
    audit_data = json.loads(selected.audit_json)
    prior_m = audit_data.get("trend_prior_months", [])
    recent_m = audit_data.get("trend_recent_months", [])
    decomp = compute_growth_decomposition(invdf, lines_df, prior_m, recent_m)
    if decomp.get("available"):
        d1, d2, d3, d4, d5 = st.columns(5)
        d1.metric("Sales change", format_inr(decomp["sales_delta"]))
        d2.metric(
            "Active customers",
            f"{decomp['recent']['active_customers']:,}",
            delta=f"{decomp['customer_delta']:+d}",
        )
        d3.metric(
            "Invoices / customer",
            f"{decomp['recent']['invoices_per_customer']:.2f}",
            delta=f"{decomp['frequency_delta']:+.2f}",
        )
        d4.metric(
            "Avg invoice value",
            format_inr(decomp["recent"]["avg_invoice_value"]),
            delta=format_inr(decomp["aov_delta"]),
        )
        d5.metric(
            "Avg product breadth",
            f"{decomp['recent']['avg_product_breadth']:.1f}",
            delta=f"{decomp['breadth_delta']:+.1f}",
        )
        st.caption(
            f"Comparing {', '.join(prior_m)} vs {', '.join(recent_m)}. "
            "Factor changes show observed associations across the cohort, not causal proof."
        )
    else:
        st.info("At least six complete months are needed for 3-month vs 3-month growth decomposition.")
