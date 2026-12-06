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
from core.ledger_reconciliation import load_customer_receivables, load_ledger_imports
from core.sales_calculations import (
    build_customer_comparison,
    classify_customer_lifecycle,
    compute_customer_reorder_cadence,
)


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


def render_reorder_cadence_tab(
    con,
    key: str,
    cust: pd.DataFrame,
    *,
    cutoff_date: str,
    cfg: dict,
) -> None:
    """Render per-customer reorder cadence and early-churn overdue intelligence."""
    st.subheader("Reorder cadence & overdue reorder intelligence")
    st.caption(
        "Computes median inter-order intervals from distinct validated mdis.FINAL invoice dates "
        "to surface accounts overdue relative to their own buying rhythm."
    )
    invdf = load_invoices(con, key)
    thresholds = cfg.get("thresholds", {})
    overdue_factor = float(thresholds.get("reorder_overdue_factor", 1.5))
    min_invoices = int(thresholds.get("reorder_min_invoices", 3))

    res = compute_customer_reorder_cadence(
        cust,
        invdf,
        cutoff_date,
        overdue_factor=overdue_factor,
        min_invoices=min_invoices,
    )
    detail = res["detail"]
    summary = res["summary"]

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Eligible repeat buyers", f"{summary['eligible_repeat_customers']:,}")
    k2.metric("Early churn risk", f"{summary['early_churn_risk']:,}")
    k3.metric("Overdue reorder", f"{summary['overdue_reorder']:,}")
    k4.metric("Due soon", f"{summary['due_soon']:,}")
    k5.metric(
        "Median cycle (days)",
        f"{summary['median_portfolio_cycle_days']:.1f} d"
        if summary["median_portfolio_cycle_days"] is not None
        else "N/A",
    )

    if detail.empty:
        st.info("No customer cadence records available.")
        return

    all_statuses = [
        "Early churn risk",
        "Overdue reorder",
        "Due soon",
        "On schedule",
        "Insufficient history",
    ]
    present_statuses = [s for s in all_statuses if s in set(detail["cadence_status"])]
    default_sel = [
        s for s in ("Early churn risk", "Overdue reorder", "Due soon") if s in present_statuses
    ] or present_statuses
    chosen = st.multiselect(
        "Cadence status filter", present_statuses, default=default_sel, key="cadence_status_filter"
    )
    view = detail[detail["cadence_status"].isin(chosen)] if chosen else detail
    st.dataframe(view, width="stretch", height=440, alt="Customer reorder cadence table")
    csv_download(view, "aaradhya_reorder_cadence.csv", "Download reorder cadence CSV")
    st.caption(
        f"Requires at least {min_invoices} distinct invoice dates per customer. "
        f"Overdue ratio >= {overdue_factor:.1f}x median cycle indicates a check-in prompt, "
        "never evidence of customer dissatisfaction or competitor switching."
    )


def render_receivables_ageing_tab(con) -> None:
    """Render verified receivables & credit ageing from imported Marg Outstanding/Ledger exports."""
    st.subheader("Credit & receivables ageing (Marg ledger reconciliation)")
    imports = load_ledger_imports(con)
    if imports.empty:
        st.info(
            "Credit and receivables risk indicators remain disabled until an official Marg Outstanding / Ledger "
            "CSV or ZIP is imported and reconciled under Data & Audit Centre."
        )
        return

    imp_map = imports.set_index("ledger_id").to_dict("index")
    sel_lid = st.selectbox(
        "Select reconciled ledger import",
        imports["ledger_id"].tolist(),
        format_func=lambda lid: (
            f"#{lid} · As-of {imp_map[lid]['as_of_date']} · {imp_map[lid]['source_file']} "
            f"({imp_map[lid]['reconciled_pct']}% matched)"
        ),
        key="ledger_select_id",
    )
    meta = imp_map[sel_lid]
    rec = load_customer_receivables(con, int(sel_lid))

    r1, r2, r3, r4 = st.columns(4)
    r1.metric("As-of date", str(meta["as_of_date"]))
    r2.metric("Total outstanding", format_inr(float(meta["total_outstanding"])))
    r3.metric("Overdue (>30 days)", format_inr(float(meta["overdue_amount"])))
    r4.metric("Snapshot match rate", f"{float(meta['reconciled_pct']):.1f}%")

    if rec.empty:
        st.info("No customer receivables rows stored for this import.")
        return

    bucket_totals = pd.DataFrame(
        [
            {"Bucket": "0-30 days", "Amount": float(rec["bucket_0_30"].sum())},
            {"Bucket": "31-60 days", "Amount": float(rec["bucket_31_60"].sum())},
            {"Bucket": "61-90 days", "Amount": float(rec["bucket_61_90"].sum())},
            {"Bucket": "90+ days", "Amount": float(rec["bucket_90_plus"].sum())},
        ]
    )
    fig = px.bar(
        bucket_totals,
        x="Bucket",
        y="Amount",
        title=f"Reconciled receivables ageing breakdown (as of {meta['as_of_date']})",
        labels={"Amount": "Outstanding (₹)"},
    )
    fig.update_layout(height=280, margin=dict(l=20, r=20, t=40, b=20))
    st.plotly_chart(fig, width="stretch")

    f1, f2 = st.columns(2)
    bands = sorted(rec["credit_risk_band"].unique().tolist())
    sel_bands = f1.multiselect("Credit risk band", bands, default=bands, key="rec_band_f")
    r_stats = sorted(rec["reconciliation_status"].unique().tolist())
    sel_rstat = f2.multiselect("Reconciliation status", r_stats, default=r_stats, key="rec_stat_f")
    rview = rec[
        rec["credit_risk_band"].isin(sel_bands) & rec["reconciliation_status"].isin(sel_rstat)
    ]
    st.dataframe(rview, width="stretch", height=420, alt="Reconciled customer receivables")
    csv_download(
        rview, "aaradhya_reconciled_receivables.csv", "Download reconciled receivables CSV"
    )


def render_customer_rewards_tab(con, cust: pd.DataFrame, *, current_user: dict) -> None:
    """Render ₹1L–₹20L Customer Purchase Rewards tracker & gift delivery management."""
    from core.auth import has_permission
    from core.field_ops_engine import load_reward_deliveries, record_reward_delivery
    from core.target_engine import compute_customer_reward_status

    st.subheader(":material/redeem: Customer Purchase Rewards (₹1 Lac – ₹20 Lacs)")
    st.caption("Each ₹1 Lac of cumulative purchase unlocks a new gift tier (Tier 1 to Tier 20).")

    if cust is None or cust.empty:
        st.info("No customer sales records loaded.")
        return

    deliv_df = load_reward_deliveries(con)
    deliv_map: dict[str, list[int]] = {}
    if not deliv_df.empty:
        for _, r in deliv_df.iterrows():
            cu = str(r["customer_code"] or "").strip().upper()
            if cu:
                deliv_map.setdefault(cu, []).append(int(r["tier_lacs"]))

    rows = []
    for _, r in cust.sort_values("total_sales", ascending=False).iterrows():
        code = str(r["code"]).strip()
        tsales = float(r.get("total_sales") or 0.0)
        rw = compute_customer_reward_status(tsales)
        dt = sorted(set(deliv_map.get(code.upper(), [])))
        unlocked = int(rw["unlocked_gifts_count"])
        pending_cnt = max(0, unlocked - len(dt))
        rows.append(
            {
                "Code": code,
                "Customer": str(r.get("customer_name") or ""),
                "City": str(r.get("city") or ""),
                "Total Sales (₹)": round(tsales, 2),
                "Unlocked Gifts": unlocked,
                "Delivered": len(dt),
                "Pending Delivery": pending_cnt,
                "Current Gift Tier": rw["current_gift_label"],
                "Next Tier": f"₹{rw['next_reward_lacs']}L" if rw["next_reward_lacs"] else "Max (₹20L)",
                "To Next Gift (₹)": float(rw["amount_to_next_reward"]),
                "_delivered_tiers": dt,
            }
        )
    rw_df = pd.DataFrame(rows)
    with st.grid(3, gap="small"):
        st.metric("Chemists ≥ ₹1L (Unlocked)", f"{int((rw_df['Unlocked Gifts'] > 0).sum()):,}", border=True, height="stretch")
        st.metric("Total Gifts Unlocked", f"{int(rw_df['Unlocked Gifts'].sum()):,}", border=True, height="stretch")
        st.metric("Pending Gift Deliveries", f"{int(rw_df['Pending Delivery'].sum()):,}", border=True, height="stretch")

    st.dataframe(
        rw_df.drop(columns=["_delivered_tiers"]),
        column_config={
            "Total Sales (₹)": st.column_config.NumberColumn(format="₹%.0f"),
            "To Next Gift (₹)": st.column_config.NumberColumn(format="₹%.0f"),
        },
        width="stretch",
        height=340,
        hide_index=True,
    )

    can_manage = has_permission(current_user.get("role"), "manage_field_visits")
    eligible = rw_df[rw_df["Unlocked Gifts"] > 0]
    if can_manage and not eligible.empty:
        with st.container(border=True):
            st.markdown("**:material/local_shipping: Mark Reward Gift Delivered**")
            c1, c2, c3 = st.columns([2, 1, 2])
            cust_opts = eligible["Code"].tolist()
            cname_map = eligible.set_index("Code")["Customer"].to_dict()
            max_tier_map = eligible.set_index("Code")["Unlocked Gifts"].to_dict()
            sel_c = c1.selectbox(
                "Customer",
                cust_opts,
                format_func=lambda c: f"{cname_map.get(c, c)} ({c})",
                key="rw_deliv_cust",
            )
            max_t = max(1, int(max_tier_map.get(sel_c, 1)))
            sel_t = c2.number_input("Gift Tier (Lac)", min_value=1, max_value=max_t, value=max_t, step=1, key="rw_deliv_tier")
            deliv_note = c3.text_input("Delivery Note", placeholder="Handed over by rep", key="rw_deliv_note")
            if st.button("Mark Gift Delivered", type="primary", key="rw_deliv_btn"):
                did = record_reward_delivery(
                    con,
                    customer_code=sel_c,
                    customer_name=cname_map.get(sel_c, sel_c),
                    tier_lacs=int(sel_t),
                    delivered_by=str(current_user.get("username") or "admin"),
                    notes=deliv_note or "Delivered via Web BI",
                    acting_user_id=int(current_user["user_id"]),
                )
                st.success(f"Recorded delivery #{did}: Tier {int(sel_t)} (₹{int(sel_t)}L) Gift for {cname_map.get(sel_c, sel_c)}.")
                st.rerun()

