"""Sales intelligence UI: trends, concentration, stability, customer mix, and growth decomposition."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from app_modules.common import csv_download
from core.database import ensure_invoice_detail, load_invoice_lines, load_invoices
from core.formatting import format_inr
from core.sales_calculations import (
    classify_period_customer_mix,
    compute_growth_decomposition,
    compute_multi_fy_company_growth_and_forecast,
    compute_multi_fy_customer_growth_and_forecast,
    compute_multi_fy_growth_and_forecast,
    compute_multi_fy_product_growth_and_forecast,
    compute_quarterly_growth_and_product_demand,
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
    st.subheader(":material/analytics: Advanced sales intelligence")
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

    st.markdown(":material/trending_up: Sales trend view")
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
        st.dataframe(tdf, width="stretch", alt=f"{granularity} sales trend table", hide_index=True)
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
        st.markdown(":material/groups: Top 20 customers by recorded sales")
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
                hide_index=True,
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
                hide_index=True,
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
            hide_index=True,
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

    st.divider()
    st.subheader(":material/auto_graph: Multi-FY Growth & Revenue Prediction")
    st.caption(
        "Combines all uploaded Financial Year snapshots (deduplicated by latest snapshot per month) "
        "to compare year-over-year performance and project future monthly revenue."
    )
    fc_horizon = st.selectbox(
        "Forecast horizon (months ahead)",
        [3, 6, 12],
        index=1,
        key="multi_fy_fc_horizon",
    )
    mfy = compute_multi_fy_growth_and_forecast(con, forecast_months=int(fc_horizon))
    fy_df = mfy["fy_summary"]
    m_all = mfy["monthly_series"]
    fc_df = mfy["forecast"]

    if fy_df.empty:
        st.info("No monthly sales snapshots available yet.")
        return

    with st.grid(4, gap="small"):
        st.metric("Financial Years Loaded", f"{len(fy_df):,}", border=True, height="stretch")
        st.metric("Historical Months", f"{len(m_all):,}", border=True, height="stretch")
        latest_yoy = fy_df["yoy_growth_pct"].dropna()
        st.metric(
            "Latest FY Run-Rate YoY",
            f"{float(latest_yoy.iloc[-1]):+.1f}%" if not latest_yoy.empty else "Upload prior FY",
            border=True,
            height="stretch",
        )
        st.metric(
            f"Projected {mfy['current_fy']} Total",
            format_inr(mfy["projected_current_fy_sales"]),
            delta=f"YTD {format_inr(mfy['current_fy_ytd_sales'])}",
            delta_color="off",
            border=True,
            height="stretch",
        )

    c_fy, c_fc = st.columns(2, gap="medium")
    with c_fy:
        with st.container(border=True):
            st.markdown("**Financial Year Comparison (Apr–Mar)**")
            fig_fy = px.line(
                m_all.sort_values(["financial_year", "fy_month_num"]),
                x="fy_month_label",
                y="sales",
                color="financial_year",
                markers=True,
                labels={"fy_month_label": "Month", "sales": "Sales (₹)", "financial_year": "FY"},
            )
            fig_fy.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig_fy, width="stretch", config={"displayModeBar": False})

    with c_fc:
        with st.container(border=True):
            st.markdown(f"**Actual vs {fc_horizon}-Month Seasonal Prediction**")
            fig_pred = go.Figure()
            fig_pred.add_trace(
                go.Scatter(
                    x=m_all["month"],
                    y=m_all["sales"],
                    mode="lines+markers",
                    name="Actual",
                    line=dict(color="#2563EB", width=2.5),
                )
            )
            if not fc_df.empty:
                fig_pred.add_trace(
                    go.Scatter(
                        x=fc_df["month"],
                        y=fc_df["predicted_sales"],
                        mode="lines+markers",
                        name="Predicted",
                        line=dict(color="#16A34A", width=2.5, dash="dash"),
                    )
                )
                fig_pred.add_trace(
                    go.Scatter(
                        x=list(fc_df["month"]) + list(fc_df["month"])[::-1],
                        y=list(fc_df["upper_bound"]) + list(fc_df["lower_bound"])[::-1],
                        fill="toself",
                        fillcolor="rgba(22, 163, 74, 0.12)",
                        line=dict(color="rgba(255,255,255,0)"),
                        name="80% Band",
                        showlegend=True,
                    )
                )
            fig_pred.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig_pred, width="stretch", config={"displayModeBar": False})

    st.markdown("**Financial Year Summary**")
    st.dataframe(
        fy_df,
        column_config={
            "total_sales": st.column_config.NumberColumn("Total Sales (₹)", format="₹%.0f"),
            "avg_monthly_sales": st.column_config.NumberColumn("Avg Monthly (₹)", format="₹%.0f"),
            "annualized_sales": st.column_config.NumberColumn("Annualized Run-Rate (₹)", format="₹%.0f"),
            "yoy_growth_pct": st.column_config.NumberColumn("YoY Run-Rate %", format="%.1f%%"),
        },
        width="stretch",
        hide_index=True,
        alt="Sales Intelligence data table",
    )
    if not fc_df.empty:
        with st.expander(f"Predicted Monthly Revenue Table ({fc_horizon} months)", expanded=False):
            st.dataframe(
                fc_df,
                column_config={
                    "predicted_sales": st.column_config.NumberColumn("Predicted (₹)", format="₹%.0f"),
                    "lower_bound": st.column_config.NumberColumn("Low Est (₹)", format="₹%.0f"),
                    "upper_bound": st.column_config.NumberColumn("High Est (₹)", format="₹%.0f"),
                },
                width="stretch",
                hide_index=True,
                alt="Sales Intelligence data table",
            )
            csv_download(fc_df, f"aaradhya_revenue_forecast_{fc_horizon}m.csv", "Download forecast CSV")

    def _render_entity_fy_section(res: dict, *, code_col: str, name_col: str, label: str, key_prefix: str) -> None:
        sdf = res["summary"]
        mdf_e = res["monthly_series"]
        fdf_e = res["forecast"]
        if sdf.empty:
            st.info(f"No multi-FY {label.lower()} invoice data available yet.")
            return
        with st.grid(3, gap="small"):
            st.metric(f"{label}s Tracked", f"{len(sdf):,}", border=True, height="stretch")
            yoy_vals = sdf["yoy_run_rate_pct"].dropna()
            st.metric(
                f"Growing {label}s (YoY > 0%)",
                f"{int((yoy_vals > 0).sum()):,}" if not yoy_vals.empty else "Upload prior FY",
                border=True,
                height="stretch",
            )
            st.metric(
                f"Predicted Next {fc_horizon}m ({label}s)",
                format_inr(float(sdf["predicted_next_sales"].sum())),
                border=True,
                height="stretch",
            )
        st.dataframe(
            sdf,
            column_config={
                code_col: st.column_config.TextColumn("Code", width="small"),
                name_col: st.column_config.TextColumn(label, width="medium"),
                "total_sales": st.column_config.NumberColumn("Total Sales (₹)", format="₹%.0f"),
                "prior_fy_sales": st.column_config.NumberColumn(f"Prior FY ({res['prior_fy'] or '-'})", format="₹%.0f"),
                "current_fy_ytd": st.column_config.NumberColumn(f"Current FY ({res['current_fy'] or '-'})", format="₹%.0f"),
                "yoy_run_rate_pct": st.column_config.NumberColumn("YoY Run-Rate %", format="%.1f%%"),
                "predicted_next_sales": st.column_config.NumberColumn(f"Next {fc_horizon}m Pred (₹)", format="₹%.0f"),
                "projected_current_fy": st.column_config.NumberColumn("Projected FY Total (₹)", format="₹%.0f"),
            },
            width="stretch",
            height=340,
            hide_index=True,
            alt="Sdf table (Sales Intelligence)",
        )
        csv_download(sdf, f"aaradhya_multi_fy_{label.lower()}_forecast.csv", f"Download {label.lower()} growth & forecast CSV")

        sel_code = st.selectbox(
            f"Inspect {label} Actual vs {fc_horizon}-Month Prediction",
            sdf[code_col].tolist(),
            format_func=lambda c: f"{c} · {sdf.loc[sdf[code_col].eq(c), name_col].iloc[0]}",
            key=f"{key_prefix}_pick",
        )
        act_e = mdf_e[mdf_e[code_col] == sel_code].sort_values("month")
        fc_e = fdf_e[fdf_e[code_col] == sel_code].sort_values("month")
        fig_e = go.Figure()
        if not act_e.empty:
            fig_e.add_trace(go.Scatter(x=act_e["month"], y=act_e["sales"], mode="lines+markers", name="Actual", line=dict(color="#2563EB", width=2.5)))
        if not fc_e.empty:
            fig_e.add_trace(go.Scatter(x=fc_e["month"], y=fc_e["predicted_sales"], mode="lines+markers", name="Predicted", line=dict(color="#16A34A", width=2.5, dash="dash")))
        fig_e.update_layout(height=280, margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig_e, width="stretch", config={"displayModeBar": False})

    tab_comp_fy, tab_qtr_fy, tab_cust_fy, tab_prod_fy = st.tabs(
        [
            ":material/apartment: Company-Wise Growth & Forecast",
            ":material/date_range: Quarterly Growth & Product Demands",
            ":material/group: Customer Growth & Revenue Prediction",
            ":material/inventory_2: Product Growth & Revenue Prediction",
        ]
    )
    with tab_comp_fy:
        comp_fy_res = compute_multi_fy_company_growth_and_forecast(
            con, archive_dir=archive_dir, forecast_months=int(fc_horizon)
        )
        _render_entity_fy_section(
            comp_fy_res,
            code_col="company_code",
            name_col="company_name",
            label="Company",
            key_prefix="mfy_comp",
        )
    with tab_qtr_fy:
        qd = compute_quarterly_growth_and_product_demand(con, archive_dir=archive_dir)
        ov_q = qd["overall_quarterly"]
        if ov_q.empty:
            st.info("No quarterly invoice-line data available yet.")
        else:
            q1, q2 = st.columns(2, gap="medium")
            with q1:
                fig_oq = px.bar(
                    ov_q,
                    x="fy_quarter",
                    y="sales",
                    text_auto=".2s",
                    title="Quarterly Sales Progression (Apr–Mar Indian FY)",
                    labels={"fy_quarter": "Quarter", "sales": "Sales (₹)"},
                )
                fig_oq.update_layout(height=300, margin=dict(l=10, r=10, t=36, b=10))
                st.plotly_chart(fig_oq, width="stretch", config={"displayModeBar": False})
            with q2:
                st.markdown("**Overall Quarterly Growth (QoQ & YoY)**")
                st.dataframe(
                    ov_q,
                    column_config={
                        "fy_quarter": st.column_config.TextColumn("Quarter"),
                        "sales": st.column_config.NumberColumn("Sales (₹)", format="₹%.0f"),
                        "qoq_growth_pct": st.column_config.NumberColumn("QoQ %", format="%.1f%%"),
                        "yoy_quarter_pct": st.column_config.NumberColumn("YoY Qtr %", format="%.1f%%"),
                    },
                    width="stretch",
                    height=280,
                    hide_index=True,
                    alt="Ov Q table (Sales Intelligence)",
                )

            cq_df = qd["company_quarterly"]
            if not cq_df.empty:
                st.markdown("**Company-Wise Quarterly Sales & Growth**")
                comp_opts = ["All Companies"] + sorted(cq_df["company_name"].dropna().unique().tolist())
                sel_cq = st.selectbox("Filter by Company", comp_opts, key="qtr_comp_filter")
                cq_view = cq_df if sel_cq == "All Companies" else cq_df[cq_df["company_name"] == sel_cq]
                st.dataframe(
                    cq_view.sort_values(["fy_quarter", "sales"], ascending=[False, False]),
                    column_config={
                        "sales": st.column_config.NumberColumn("Sales (₹)", format="₹%.0f"),
                        "qoq_growth_pct": st.column_config.NumberColumn("QoQ %", format="%.1f%%"),
                    },
                    width="stretch",
                    height=260,
                    hide_index=True,
                    alt="Cq View table (Sales Intelligence)",
                )

            pq_sum = qd["product_quarterly_summary"]
            pq_piv = qd["product_quarterly_pivot"]
            if not pq_sum.empty:
                st.markdown(
                    f"**Quarterly Product Demands** *(Latest: `{qd.get('latest_quarter', '')}` vs Prior: `{qd.get('prev_quarter', '-')}`)*"
                )
                st.dataframe(
                    pq_sum,
                    column_config={
                        "product_code": st.column_config.TextColumn("Code", width="small"),
                        "product_name": st.column_config.TextColumn("Product", width="medium"),
                        "company_name": st.column_config.TextColumn("Company", width="medium"),
                        "latest_q_sales": st.column_config.NumberColumn(f"{qd.get('latest_quarter', 'Latest')} (₹)", format="₹%.0f"),
                        "prev_q_sales": st.column_config.NumberColumn(f"{qd.get('prev_quarter', 'Prior')} (₹)", format="₹%.0f"),
                        "qoq_demand_pct": st.column_config.NumberColumn("QoQ Demand %", format="%.1f%%"),
                        "total_sales": st.column_config.NumberColumn("Total Sales (₹)", format="₹%.0f"),
                    },
                    width="stretch",
                    height=340,
                    hide_index=True,
                    alt="Pq Sum table (Sales Intelligence)",
                )
                csv_download(pq_piv, "aaradhya_quarterly_product_demands.csv", "Download Quarterly Product Demands CSV")
    with tab_cust_fy:
        cust_fy_res = compute_multi_fy_customer_growth_and_forecast(con, forecast_months=int(fc_horizon))
        _render_entity_fy_section(
            cust_fy_res,
            code_col="customer_code",
            name_col="customer_name",
            label="Customer",
            key_prefix="mfy_cust",
        )
    with tab_prod_fy:
        prod_fy_res = compute_multi_fy_product_growth_and_forecast(con, forecast_months=int(fc_horizon))
        _render_entity_fy_section(
            prod_fy_res,
            code_col="product_code",
            name_col="product_name",
            label="Product",
            key_prefix="mfy_prod",
        )
