"""Customer intelligence, lifecycle, comparison, growth ranking, preferences, and action plans."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.database import (
    load_all_preferences,
    load_customer_preferences,
    load_invoice_lines,
    load_invoices,
    load_product_master,
)
from core.formatting import format_inr
from core.sales_calculations import build_customer_comparison, classify_customer_lifecycle


def render_customer_intelligence_tab(
    cust: pd.DataFrame,
    *,
    con=None,
    key: str | None = None,
    cutoff_date: str | None = None,
    cfg: dict | None = None,
) -> None:
    """Render searchable customer intelligence, lifecycle stages, deep-dive, and comparison."""
    st.subheader("Searchable customer intelligence & lifecycle")
    invdf = load_invoices(con, key) if (con is not None and key is not None) else pd.DataFrame()
    thresholds = (cfg or {}).get("thresholds", {})
    if cutoff_date:
        cust_lc = classify_customer_lifecycle(
            cust,
            invdf,
            cutoff_date,
            new_window_days=int(thresholds.get("new_customer_window_days", 30)),
            dormant_days=int(thresholds.get("dormant_days", 60)),
            reactivated_gap_days=int(thresholds.get("reactivated_gap_days", 60)),
            growth_pct=float(thresholds.get("growth_threshold_pct", 20.0)),
            decline_pct=float(thresholds.get("decline_threshold_pct", 20.0)),
        )
    else:
        cust_lc = cust.copy()
        cust_lc["lifecycle_stage"] = "Active"

    q = st.text_input("Search customer name, code, city or area")
    f1, f2 = st.columns(2)
    segs = sorted(cust_lc.segment.unique().tolist())
    chosen = f1.multiselect("Behavioural segments", segs, default=segs)
    lifecycles = sorted(cust_lc.lifecycle_stage.unique().tolist())
    chosen_lc = f2.multiselect("Lifecycle stages", lifecycles, default=lifecycles)
    minscore, maxscore = st.slider("Behaviour score range", 0, 100, (0, 100))

    view = cust_lc[
        cust_lc.segment.isin(chosen)
        & cust_lc.lifecycle_stage.isin(chosen_lc)
        & cust_lc.behaviour_score.between(minscore, maxscore)
    ].copy()
    if q:
        haystack = (
            view["code"].fillna("").astype(str)
            + " "
            + view["customer_name"].fillna("").astype(str)
            + " "
            + view["city"].fillna("").astype(str)
            + " "
            + view["area"].fillna("").astype(str)
        )
        view = view[haystack.str.contains(q, case=False, na=False)]

    st.caption(
        "Lifecycle stage (`New`, `Reactivated`, `Dormant`, `Declining`, `Growing`, `Active`) complements "
        "existing behavioural segments without replacing them."
    )
    cols = [
        "code",
        "customer_name",
        "city",
        "area",
        "segment",
        "lifecycle_stage",
        "behaviour_score",
        "growth_score",
        "growth_rank",
        "total_sales",
        "invoice_count",
        "avg_bill",
        "last_purchase",
        "days_since",
        "trend_pct",
        "product_breadth",
        "recommended_actions",
    ]
    st.dataframe(
        view[cols].sort_values("total_sales", ascending=False),
        width="stretch",
        height=460,
        alt="Filtered customer intelligence",
    )
    csv_download(
        view[cols],
        "aaradhya_filtered_customer_intelligence.csv",
        "Download filtered customer CSV",
    )
    csv_download(
        cust_lc,
        "aaradhya_complete_customer_intelligence.csv",
        "Download complete customer intelligence CSV",
    )

    st.divider()
    st.markdown("**Customer purchase behaviour deep-dive**")
    sel_cust = st.selectbox(
        "Inspect customer profile",
        cust_lc.sort_values("customer_name").code.tolist(),
        format_func=lambda x: f"{x} · {cust_lc.loc[cust_lc.code.eq(x), 'customer_name'].iloc[0]}",
        key="cust_profile_select",
    )
    row = cust_lc[cust_lc.code.eq(sel_cust)].iloc[0]
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Total sales", format_inr(row.total_sales))
    m2.metric("Invoices", f"{int(row.invoice_count):,}")
    m3.metric("Avg invoice", format_inr(row.avg_bill))
    m4.metric("Product breadth", f"{int(row.product_breadth):,}")
    m5.metric("Lifecycle / segment", f"{row.lifecycle_stage} · {row.segment}")

    if not invdf.empty:
        cinv = invdf[invdf["customer_code"] == sel_cust].copy()
        if not cinv.empty:
            cinv["month"] = pd.to_datetime(cinv["invoice_date"], errors="coerce").dt.to_period("M").astype(str)
            cm = cinv.groupby("month", as_index=False)["final_amount"].sum().sort_values("month")
            fig = px.bar(
                cm,
                x="month",
                y="final_amount",
                title=f"Monthly sales — {row.customer_name} ({sel_cust})",
                labels={"month": "Month", "final_amount": "Sales (₹)"},
            )
            fig.update_layout(height=280, margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig, width="stretch")

    if con is not None and key is not None:
        lines_df = load_invoice_lines(con, key)
        if not lines_df.empty:
            clines = lines_df[lines_df["customer_code"] == sel_cust]
            if not clines.empty:
                prods_df = load_product_master(con, key)
                top_p = (
                    clines.groupby(["product_code", "product_name"], as_index=False)
                    .agg(invoices=("invoice_key", "nunique"), unreconciled_line_amount=("line_amount", "sum"))
                    .sort_values(["invoices", "unreconciled_line_amount"], ascending=False)
                    .head(10)
                )
                if not prods_df.empty:
                    top_p = top_p.merge(
                        prods_df[["code", "category", "brand"]],
                        left_on="product_code",
                        right_on="code",
                        how="left",
                    ).drop(columns=["code"])
                st.markdown("**Top purchased products (unreconciled dis.AMMMOUNT)**")
                st.dataframe(top_p, width="stretch", alt="Customer top purchased products")

    st.divider()
    st.markdown("**Customer side-by-side comparison**")
    default_cmp = cust_lc.sort_values("total_sales", ascending=False)["code"].head(2).tolist()
    cmp_codes = st.multiselect(
        "Select 2 or more customers to compare",
        cust_lc.sort_values("customer_name").code.tolist(),
        default=default_cmp,
        format_func=lambda x: f"{x} · {cust_lc.loc[cust_lc.code.eq(x), 'customer_name'].iloc[0]}",
        key="cust_compare_multiselect",
    )
    if len(cmp_codes) >= 2:
        cmp_df = build_customer_comparison(cust_lc, cmp_codes)
        st.dataframe(cmp_df, width="stretch", alt="Customer comparison table")
        csv_download(cmp_df, "aaradhya_customer_comparison.csv", "Download customer comparison CSV")
    else:
        st.info("Select at least two customers to compare them side by side.")


def render_growth_ranking_tab(cust: pd.DataFrame) -> None:
    """Render growth opportunity ranking and segment-wise exports."""
    st.subheader("Growth opportunity ranking")
    rank = cust.sort_values(["growth_score", "total_sales"], ascending=[False, False])
    st.dataframe(
        rank[
            [
                "growth_rank",
                "code",
                "customer_name",
                "city",
                "segment",
                "growth_score",
                "behaviour_score",
                "total_sales",
                "invoice_count",
                "avg_bill",
                "trend_pct",
                "product_breadth",
            ]
        ],
        width="stretch",
        height=520,
        alt="Customer growth opportunity ranking",
    )
    csv_download(rank, "aaradhya_growth_opportunity_ranking.csv", "Download growth ranking CSV")
    seg_export = cust[
        [
            "code",
            "customer_name",
            "city",
            "area",
            "segment",
            "total_sales",
            "behaviour_score",
            "growth_score",
            "growth_rank",
        ]
    ].sort_values(["segment", "total_sales"], ascending=[True, False])
    csv_download(
        seg_export,
        "aaradhya_segment_customer_lists.csv",
        "Download segment-wise customer lists CSV",
    )


def render_product_preferences_tab(con, key: str, cust: pd.DataFrame) -> None:
    """Render historical customer product preferences using unreconciled dis.AMMMOUNT."""
    st.subheader("Historical customer product preferences")
    name_lookup = cust.set_index("code")["customer_name"].to_dict()
    all_pref = load_all_preferences(con, key, name_lookup)
    if all_pref:
        csv_download(
            pd.DataFrame(all_pref),
            "aaradhya_product_preferences.csv",
            "Download all-customer product preference CSV",
        )
    code = st.selectbox(
        "Select customer",
        cust.sort_values("customer_name").code.tolist(),
        format_func=lambda x: f"{x} · {cust.loc[cust.code.eq(x), 'customer_name'].iloc[0]}",
    )
    pref = load_customer_preferences(con, key, code)
    if not pref.empty:
        st.dataframe(pref, width="stretch", alt="Selected customer product preferences")
    else:
        st.info("No matched product-line history for this customer.")


def render_action_plans_tab(cust: pd.DataFrame) -> None:
    """Render customer-wise field action plan table."""
    st.subheader("Customer-wise field action plan")
    actions = cust[
        [
            "code",
            "customer_name",
            "city",
            "area",
            "segment",
            "behaviour_score",
            "growth_score",
            "growth_rank",
            "total_sales",
            "invoice_count",
            "avg_bill",
            "last_purchase",
            "days_since",
            "recommended_actions",
        ]
    ].sort_values(["days_since", "growth_score"], ascending=[False, False])
    st.dataframe(actions, width="stretch", height=520, alt="Customer field action plan")
    csv_download(actions, "aaradhya_customer_action_plan.csv", "Download customer action-plan CSV")
