"""Customer intelligence, lifecycle, comparison, growth ranking, preferences, and action plans."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.database import (
    get_customer_override_details,
    load_all_preferences,
    load_customer_preferences,
    load_invoice_lines,
    load_invoices,
    load_product_master,
    save_customer_profile_override,
)
from exports.customer_profile_export import (
    build_area_seasonal_popular_products_bundle,
    build_customer_fy_ledger_bundle,
    build_customer_fy_products_companies_bundle,
    build_customer_profile_bundle,
    build_customer_profile_excel,
    build_customer_profile_pdf,
    list_customer_financial_years,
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
    archive_dir=None,
    current_user: dict | None = None,
) -> None:
    """Render searchable customer intelligence, lifecycle stages, deep-dive, and comparison."""
    st.subheader(":material/search: Searchable customer intelligence & lifecycle")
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
        hide_index=True,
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

    lines_df_prof = load_invoice_lines(con, key) if (con is not None and key is not None) else pd.DataFrame()
    prods_df_prof = load_product_master(con, key) if (con is not None and key is not None) else pd.DataFrame()
    prof_bundle = build_customer_profile_bundle(
        con,
        snapshot_key=key,
        customer_row=row,
        inv_df=invdf,
        lines_df=lines_df_prof,
        prods_df=prods_df_prof,
    )
    dl1, dl2 = st.columns(2)
    dl1.download_button(
        "Download Customer Profile (PDF)",
        data=build_customer_profile_pdf(prof_bundle),
        file_name=f"customer_profile_{sel_cust}.pdf",
        mime="application/pdf",
        width="stretch",
        key=f"dl_cust_prof_pdf_{sel_cust}",
    )
    dl2.download_button(
        "Download Customer Profile (Excel)",
        data=build_customer_profile_excel(prof_bundle),
        file_name=f"customer_profile_{sel_cust}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key=f"dl_cust_prof_xlsx_{sel_cust}",
    )

    if con is not None:
        is_admin = bool(
            current_user
            and (
                str(current_user.get("role") or "") in ("Super Admin", "Administrator")
                or has_permission(str(current_user.get("role") or ""), "manage_users")
            )
        )
        if is_admin:
            with st.expander("Edit Customer Details (Admin)", expanded=False):
                cur_ov = get_customer_override_details(con, sel_cust)
                cur_name = cur_ov.get("customer_name") or str(row.get("customer_name") or "")
                cur_area = cur_ov.get("area") or str(row.get("area") or "")
                cur_city = cur_ov.get("city") or str(row.get("city") or "")
                cur_phone = cur_ov.get("phone") or str(row.get("phone") or "")
                cur_wa = cur_ov.get("whatsapp_number") or str(row.get("whatsapp_number") or "")
                cur_email = cur_ov.get("email") or str(row.get("email") or "")
                cur_gst = cur_ov.get("gstin") or str(row.get("gstin") or "")
                cur_addr = cur_ov.get("address") or str(row.get("address") or "")
                cur_notes = cur_ov.get("notes") or str(row.get("notes") or "")

                with st.form(f"admin_edit_cust_{sel_cust}"):
                    c1, c2, c3 = st.columns(3)
                    ed_name = c1.text_input("Customer Name", value=cur_name)
                    ed_area = c2.text_input("Area", value=cur_area)
                    ed_city = c3.text_input("City", value=cur_city)
                    c4, c5, c6 = st.columns(3)
                    ed_phone = c4.text_input("Phone Number", value=cur_phone)
                    ed_wa = c5.text_input("WhatsApp Number", value=cur_wa)
                    ed_email = c6.text_input("Email", value=cur_email)
                    c7, c8 = st.columns(2)
                    ed_gst = c7.text_input("GSTIN / Drug License", value=cur_gst)
                    ed_addr = c8.text_input("Address", value=cur_addr)
                    ed_notes = st.text_area("Admin Notes", value=cur_notes, height=70)

                    if st.form_submit_button("Save Customer Details", type="primary"):
                        try:
                            _raw_uid = current_user.get("user_id") or current_user.get("id")
                            uid = int(_raw_uid) if _raw_uid is not None else None
                            save_customer_profile_override(
                                con,
                                snapshot_key=str(key or ""),
                                customer_code=sel_cust,
                                customer_name=ed_name,
                                area=ed_area,
                                city=ed_city,
                                phone=ed_phone,
                                whatsapp_number=ed_wa,
                                email=ed_email,
                                address=ed_addr,
                                gstin=ed_gst,
                                notes=ed_notes,
                                acting_user_id=uid,
                            )
                            st.success(f"Updated customer details for {sel_cust}.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

        st.markdown("#### Financial Year & Seasonal Downloads")
        fy_opts = list_customer_financial_years(con, customer_code=sel_cust)
        sel_fy = st.selectbox(
            "Financial Year",
            fy_opts,
            index=0,
            key=f"cust_dl_fy_{sel_cust}",
        )
        fy_slug = str(sel_fy).lower().replace(" ", "_")

        ledger_bundle = build_customer_fy_ledger_bundle(
            con,
            customer_row=row,
            financial_year=sel_fy,
        )
        prod_comp_bundle = build_customer_fy_products_companies_bundle(
            con,
            customer_row=row,
            financial_year=sel_fy,
            archive_dir=archive_dir,
        )
        seasonal_bundle = build_area_seasonal_popular_products_bundle(
            con,
            customer_row=row,
            cust_df=cust,
            financial_year=sel_fy,
            archive_dir=archive_dir,
        )

        c_l1, c_l2 = st.columns(2)
        c_l1.download_button(
            f"Download Ledger ({sel_fy}) — PDF",
            data=build_customer_profile_pdf(ledger_bundle),
            file_name=f"customer_ledger_{sel_cust}_{fy_slug}.pdf",
            mime="application/pdf",
            width="stretch",
            key=f"dl_cust_ledger_pdf_{sel_cust}_{fy_slug}",
        )
        c_l2.download_button(
            f"Download Ledger ({sel_fy}) — Excel",
            data=build_customer_profile_excel(ledger_bundle),
            file_name=f"customer_ledger_{sel_cust}_{fy_slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dl_cust_ledger_xlsx_{sel_cust}_{fy_slug}",
        )

        c_p1, c_p2 = st.columns(2)
        c_p1.download_button(
            f"Download Ordered Products & Companies ({sel_fy}) — PDF",
            data=build_customer_profile_pdf(prod_comp_bundle),
            file_name=f"customer_products_companies_{sel_cust}_{fy_slug}.pdf",
            mime="application/pdf",
            width="stretch",
            key=f"dl_cust_prodcomp_pdf_{sel_cust}_{fy_slug}",
        )
        c_p2.download_button(
            f"Download Ordered Products & Companies ({sel_fy}) — Excel",
            data=build_customer_profile_excel(prod_comp_bundle),
            file_name=f"customer_products_companies_{sel_cust}_{fy_slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dl_cust_prodcomp_xlsx_{sel_cust}_{fy_slug}",
        )

        c_s1, c_s2 = st.columns(2)
        c_s1.download_button(
            f"Download Area Seasonal Popular Products ({sel_fy}) — PDF",
            data=build_customer_profile_pdf(seasonal_bundle),
            file_name=f"area_seasonal_popular_{sel_cust}_{fy_slug}.pdf",
            mime="application/pdf",
            width="stretch",
            key=f"dl_cust_seasonal_pdf_{sel_cust}_{fy_slug}",
        )
        c_s2.download_button(
            f"Download Area Seasonal Popular Products ({sel_fy}) — Excel",
            data=build_customer_profile_excel(seasonal_bundle),
            file_name=f"area_seasonal_popular_{sel_cust}_{fy_slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dl_cust_seasonal_xlsx_{sel_cust}_{fy_slug}",
        )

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
                st.dataframe(top_p, width="stretch", alt="Customer top purchased products", hide_index=True)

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
        st.dataframe(cmp_df, width="stretch", alt="Customer comparison table", hide_index=True)
        csv_download(cmp_df, "aaradhya_customer_comparison.csv", "Download customer comparison CSV")
    else:
        st.info("Select at least two customers to compare them side by side.")


def render_growth_ranking_tab(cust: pd.DataFrame) -> None:
    """Render growth opportunity ranking and segment-wise exports."""
    st.subheader(":material/trending_up: Growth opportunity ranking")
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
        hide_index=True,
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
    st.subheader(":material/science: Historical customer product preferences")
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
        st.dataframe(pref, width="stretch", alt="Selected customer product preferences", hide_index=True)
    else:
        st.info("No matched product-line history for this customer.")


def render_action_plans_tab(cust: pd.DataFrame) -> None:
    """Render customer-wise field action plan table."""
    st.subheader(":material/support_agent: Customer-wise field action plan")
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
    st.dataframe(actions, width="stretch", height=520, alt="Customer field action plan", hide_index=True)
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
    st.subheader(":material/history: Reorder cadence & overdue reorder intelligence")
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
    st.dataframe(view, width="stretch", height=440, alt="Customer reorder cadence table", hide_index=True)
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
    st.dataframe(rview, width="stretch", height=420, alt="Reconciled customer receivables", hide_index=True)
    csv_download(
        rview, "aaradhya_reconciled_receivables.csv", "Download reconciled receivables CSV"
    )


def render_customer_rewards_tab(
    con,
    cust: pd.DataFrame,
    *,
    current_user: dict,
    snapshot_key: str | None = None,
) -> None:
    """Render ₹1L–₹20L Customer Purchase Rewards tracker & gift delivery management."""
    from core.auth import has_permission
    from core.field_ops_engine import (
        load_customer_invoice_gifts,
        load_reward_deliveries,
        record_reward_delivery,
    )
    from core.target_engine import compute_customer_reward_status

    st.subheader(":material/redeem: Customer Purchase Rewards (₹1 Lac – ₹20 Lacs)")
    st.caption(
        "Each ₹1 Lac of cumulative purchase unlocks a new gift tier (Tier 1 to Tier 20), "
        "alongside tracked promotional gifts issued on invoices."
    )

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

    inv_gifts_df = load_customer_invoice_gifts(con, snapshot_key=snapshot_key)
    inv_gift_map: dict[str, tuple[int, str]] = {}
    if not inv_gifts_df.empty:
        for _, r in inv_gifts_df.iterrows():
            cu = str(r["customer_code"] or "").strip().upper()
            if cu:
                inv_gift_map[cu] = (int(r["gift_count"] or 0), str(r["gift_names"] or ""))

    rows = []
    for _, r in cust.sort_values("total_sales", ascending=False).iterrows():
        code = str(r["code"]).strip()
        tsales = float(r.get("total_sales") or 0.0)
        rw = compute_customer_reward_status(tsales)
        dt = sorted(set(deliv_map.get(code.upper(), [])))
        unlocked = int(rw["unlocked_gifts_count"])
        pending_cnt = max(0, unlocked - len(dt))
        g_cnt, g_names = inv_gift_map.get(code.upper(), (0, ""))
        rows.append(
            {
                "Code": code,
                "Customer": str(r.get("customer_name") or ""),
                "City": str(r.get("city") or ""),
                "Total Sales (₹)": round(tsales, 2),
                "Invoice Gift Count": g_cnt,
                "Invoice Gift Names": g_names,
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
    with st.grid(4, gap="small"):
        st.metric("Chemists ≥ ₹1L (Unlocked)", f"{int((rw_df['Unlocked Gifts'] > 0).sum()):,}", border=True, height="stretch")
        st.metric("Total Gifts Unlocked", f"{int(rw_df['Unlocked Gifts'].sum()):,}", border=True, height="stretch")
        st.metric("Pending Gift Deliveries", f"{int(rw_df['Pending Delivery'].sum()):,}", border=True, height="stretch")
        st.metric(
            "Invoice Gifts Issued",
            f"{int(rw_df['Invoice Gift Count'].sum()):,}",
            delta=f"{int((rw_df['Invoice Gift Count'] > 0).sum()):,} chemists",
            delta_color="off",
            border=True,
            height="stretch",
        )

    only_inv_gifts = st.checkbox(
        "Show only customers who received invoice gifts",
        value=False,
        key="rw_only_inv_gifts",
    )
    view_df = rw_df.drop(columns=["_delivered_tiers"])
    if only_inv_gifts:
        view_df = view_df[view_df["Invoice Gift Count"] > 0].sort_values(
            ["Invoice Gift Count", "Total Sales (₹)"], ascending=[False, False]
        )

    st.dataframe(
        view_df,
        column_config={
            "Total Sales (₹)": st.column_config.NumberColumn(format="₹%.0f"),
            "Invoice Gift Count": st.column_config.NumberColumn("Gift Count", format="%d", width="small"),
            "Invoice Gift Names": st.column_config.TextColumn("Gift Names", width="large"),
            "To Next Gift (₹)": st.column_config.NumberColumn(format="₹%.0f"),
        },
        width="stretch",
        height=360,
        hide_index=True,
        alt="Customer data table",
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


def render_customer_profit_tab(
    con,
    archive_dir,
    selected_snapshot,
    cust: pd.DataFrame,
    *,
    current_user: dict,
) -> None:
    """Admin-only view: per-customer profit from purchase rate (LPRATE/prate) vs sold rate."""
    if str(current_user.get("role") or "") not in ("Administrator", "Super Admin"):
        st.warning("Administrator privileges are required to view per-customer profit margins.")
        return

    from core.formatting import format_inr
    from core.sales_calculations import compute_customer_profit_from_snapshot

    st.subheader(":material/percent: Per-Customer Profit & Margin (Admin)")
    st.caption(
        "Calculated per matched invoice line: Sold Amount (`AMMMOUNT`) minus Purchase Cost (`(QTY + FREE) × LPRATE`, "
        "with catalog `prate` fallback)."
    )

    prof_df = compute_customer_profit_from_snapshot(con, archive_dir, selected_snapshot, cust)
    if prof_df.empty:
        st.info("No invoice line cost/sales data available for this snapshot.")
        return

    tot_sold = float(prof_df["sold_amount"].sum())
    tot_cost = float(prof_df["purchase_cost"].sum())
    tot_prof = float(prof_df["profit_amount"].sum())
    overall_margin = (tot_prof / tot_sold * 100.0) if tot_sold > 0 else 0.0
    neg_cnt = int((prof_df["profit_amount"] < 0).sum())

    with st.grid(4, gap="small"):
        st.metric("Total Sold Amount", format_inr(tot_sold), border=True, height="stretch")
        st.metric("Purchase Cost (incl. Free)", format_inr(tot_cost), border=True, height="stretch")
        st.metric(
            "Net Profit Amount",
            format_inr(tot_prof),
            delta=f"{overall_margin:.2f}% margin",
            delta_color="normal" if tot_prof >= 0 else "inverse",
            border=True,
            height="stretch",
        )
        st.metric(
            "Negative-Margin Customers",
            f"{neg_cnt:,}",
            delta=f"of {len(prof_df):,} customers",
            delta_color="off",
            border=True,
            height="stretch",
        )

    c_flt, c_srch, c_dl = st.columns([1.4, 1.8, 1.0], vertical_alignment="bottom")
    mode = c_flt.selectbox(
        "Filter",
        ["All Customers", "Profitable Only", "Negative Margin Only"],
        key="cust_prof_filter",
    )
    q = c_srch.text_input("Search customer or city", key="cust_prof_search").strip().lower()
    view = prof_df.copy()
    if mode == "Profitable Only":
        view = view[view["profit_amount"] > 0]
    elif mode == "Negative Margin Only":
        view = view[view["profit_amount"] < 0].sort_values("profit_amount", ascending=True)
    if q:
        view = view[
            view["customer_name"].astype(str).str.lower().str.contains(q, na=False)
            | view["customer_code"].astype(str).str.lower().str.contains(q, na=False)
            | view["city"].astype(str).str.lower().str.contains(q, na=False)
        ]

    c_dl.download_button(
        "Download CSV",
        data=view.to_csv(index=False).encode("utf-8"),
        file_name=f"customer_profit_{getattr(selected_snapshot, 'cutoff_date', 'snapshot')}.csv",
        mime="text/csv",
        width="stretch",
        key="cust_prof_csv_dl",
    )

    st.dataframe(
        view,
        column_config={
            "customer_code": st.column_config.TextColumn("Code", width="small"),
            "customer_name": st.column_config.TextColumn("Customer", width="medium"),
            "city": st.column_config.TextColumn("City", width="small"),
            "sold_lines": st.column_config.NumberColumn("Lines", format="%d"),
            "billed_qty": st.column_config.NumberColumn("Billed Qty", format="%.0f"),
            "free_qty": st.column_config.NumberColumn("Free Qty", format="%.0f"),
            "sold_amount": st.column_config.NumberColumn("Sold Amount (₹)", format="₹%.2f"),
            "purchase_cost": st.column_config.NumberColumn("Purchase Cost (₹)", format="₹%.2f"),
            "profit_amount": st.column_config.NumberColumn("Profit (₹)", format="₹%.2f"),
            "margin_pct": st.column_config.NumberColumn("Margin %", format="%.2f%%"),
        },
        width="stretch",
        height=420,
        hide_index=True,
        alt="Customer data table",
    )


def render_carnival_event_tab(
    con,
    key: str,
    cust: pd.DataFrame,
    *,
    archive_dir=None,
    current_user: dict | None = None,
) -> None:
    """Render Christmas-to-New-Year Carnival Event (Dec 25 - Dec 31) customer-specific offers & shareable PDF."""
    from core.auth import has_permission
    from core.carnival_event import (
        CARNIVAL_GIFT_URL,
        CARNIVAL_WINDOW_LABEL,
        build_carnival_offer_pdf,
        build_customer_carnival_offers,
        run_carnival_event_one_click,
    )
    from core.inventory_intelligence import load_company_product_catalog
    from core.messaging_engine import dispatch_waha_batch, load_messaging_webhook_settings

    st.subheader(":material/celebration: Christmas to New Year Carnival Event (25 Dec – 31 Dec)")
    st.info(
        f"**Grand Carnival Gift:** On a total order of **₹30,000+** within **{CARNIVAL_WINDOW_LABEL}**, "
        f"the customer gets **any gift worth ₹3,000** from {CARNIVAL_GIFT_URL}. "
        "All discounts enforce a **minimum 10% profit margin** over purchase price (`PRATE`)."
    )

    if cust is None or cust.empty:
        st.info("Upload a Marg snapshot first to generate customer-specific Carnival offers.")
        return

    c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
    sel_code = c1.selectbox(
        "Select customer",
        cust.sort_values("customer_name")["code"].tolist(),
        format_func=lambda x: f"{x} · {cust.loc[cust['code'].eq(x), 'customer_name'].iloc[0]}",
        key="carnival_cust_sel",
    )
    fast_disc = c2.number_input("Fast-moving disc %", min_value=0.0, max_value=25.0, value=5.0, step=0.5, key="carnival_fast_disc")
    high_disc = c3.number_input("High-stock disc %", min_value=0.0, max_value=25.0, value=10.0, step=0.5, key="carnival_high_disc")
    min_prof = c4.number_input("Min profit %", min_value=5.0, max_value=30.0, value=10.0, step=0.5, key="carnival_min_prof")

    can_launch = bool(current_user and has_permission(current_user.get("role"), "manage_field_visits"))
    if can_launch:
        with st.container(border=True):
            st.markdown("**Single-Click Carnival Event Launch (All Customers)**")
            l1, l2, l3 = st.columns([1.4, 1.4, 1.6], vertical_alignment="center")
            chk_wa = l1.checkbox("Send personalized offers via WhatsApp (WAHA)", value=True, key="carnival_1c_wa")
            chk_tasks = l2.checkbox("Assign Carnival tasks to Sales Reps", value=True, key="carnival_1c_tasks")
            if l3.button("Launch Carnival Event (1-Click All Customers)", type="primary", width="stretch", key="btn_carnival_1click"):
                with st.spinner("Generating customer-specific Carnival offers & launching..."):
                    launch_res = run_carnival_event_one_click(
                        con,
                        snapshot_key=key,
                        cust_df=cust,
                        archive_dir=archive_dir,
                        min_profit_pct=float(min_prof),
                        fast_disc_pct=float(fast_disc),
                        high_stock_disc_pct=float(high_disc),
                        dispatch_whatsapp=chk_wa,
                        create_rep_tasks=chk_tasks,
                        actor=str((current_user or {}).get("username") or "admin"),
                    )
                st.session_state["carnival_launch_res"] = launch_res

        if "carnival_launch_res" in st.session_state:
            lres = st.session_state["carnival_launch_res"]
            st.success(
                f"Carnival Event Launched! Customers matched: **{lres['customers_matched']}** | "
                f"WhatsApp Sent: **{lres['whatsapp_sent']}**, Queued: **{lres['whatsapp_queued']}**, "
                f"Failed: **{lres['whatsapp_failed']}**, No Phone: **{lres['skipped_no_phone']}** | "
                f"Rep Tasks Created: **{lres['tasks_created']}**"
            )
            sdf = lres.get("summary_df")
            if sdf is not None and not sdf.empty:
                with st.expander(f"All Customers Carnival Offer Summary ({len(sdf)} customers)", expanded=False):
                    st.dataframe(sdf, width="stretch", hide_index=True, alt="Sdf table (Customer)")
                    csv_download(sdf, "carnival_event_all_customers.csv", "Download All Customers Carnival CSV")

    inv_df = load_invoices(con, key)
    lines_df = load_invoice_lines(con, key)
    cat_df = load_company_product_catalog(con, key, archive_dir=archive_dir)
    cust_row = cust[cust["code"] == sel_code].iloc[0]

    bundle = build_customer_carnival_offers(
        con,
        snapshot_key=key,
        customer_row=cust_row,
        inv_df=inv_df,
        lines_df=lines_df,
        catalog_df=cat_df,
        archive_dir=archive_dir,
        min_profit_pct=float(min_prof),
        fast_disc_pct=float(fast_disc),
        high_stock_disc_pct=float(high_disc),
    )

    fast_df = bundle["tables"]["Fast-Moving Items (5% Off)"]
    high_df = bundle["tables"]["High-Stock Push Items (10% Off)"]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Fast-moving offers (5%)", len(fast_df))
    k2.metric("High-stock push (10%)", len(high_df))
    k3.metric("Carnival order target", "₹30,000")
    k4.metric("Gift worth", "₹3,000")

    b1, b2, b3 = st.columns(3)
    b1.download_button(
        "Download Customer Offer Document (PDF)",
        data=build_carnival_offer_pdf(bundle),
        file_name=f"carnival_offers_{sel_code}.pdf",
        mime="application/pdf",
        type="primary",
        width="stretch",
        key=f"dl_carnival_pdf_{sel_code}",
    )
    b2.link_button("Open in WhatsApp", bundle["whatsapp_url"], width="stretch")

    can_send = bool(current_user and has_permission(current_user.get("role"), "manage_field_visits"))
    wcfg = load_messaging_webhook_settings(con)
    if can_send and wcfg.get("webhook_enabled") and str(wcfg.get("gateway_mode") or "") == "waha" and bundle.get("whatsapp_number"):
        if b3.button("Send Offer via WAHA", width="stretch", key=f"send_carnival_waha_{sel_code}"):
            send_df = pd.DataFrame(
                [
                    {
                        "customer_code": sel_code,
                        "customer_name": bundle["customer_name"],
                        "whatsapp_number": bundle["whatsapp_number"],
                        "segment": str(cust_row.get("segment") or ""),
                        "campaign_type": "Carnival Event Offer",
                        "template_name": "Christmas-NewYear Carnival",
                        "rendered_message": bundle["whatsapp_message"],
                    }
                ]
            )
            res = dispatch_waha_batch(
                con,
                send_df,
                base_url=str(wcfg.get("waha_base_url") or ""),
                api_key=str(wcfg.get("waha_api_key") or ""),
                session=str(wcfg.get("waha_session") or "default"),
                actor=str(current_user.get("username") or "admin"),
                snapshot_key=key,
            )
            if res.get("sent", 0) > 0:
                st.success(f"Sent Carnival Offer to {bundle['customer_name']} via WhatsApp (WAHA)!")
            else:
                st.error(f"Could not send via WAHA (sent={res.get('sent')}, failed={res.get('failed')}).")
    else:
        b3.link_button("Browse Gift Store (₹3,000)", CARNIVAL_GIFT_URL, width="stretch")

    st.markdown(f"**1. Customer Fast-Moving Items — Flat {fast_disc:g}% Discount (Min {min_prof:g}% Profit)**")
    if fast_df.empty:
        st.info("No fast-moving items met the minimum 10% profit floor after 5% discount.")
    else:
        st.dataframe(fast_df, width="stretch", hide_index=True, alt="Fast table (Customer)")

    st.markdown(f"**2. High-Stock Push Items — Flat {high_disc:g}% Discount (Min {min_prof:g}% Profit)**")
    if high_df.empty:
        st.info("No additional high-stock items met the minimum 10% profit floor after 10% discount.")
    else:
        st.dataframe(high_df, width="stretch", hide_index=True, alt="High table (Customer)")

    with st.expander("Preview shareable WhatsApp message"):
        st.text_area("Carnival WhatsApp message", value=bundle["whatsapp_message"], height=220, key=f"carnival_wa_txt_{sel_code}")


