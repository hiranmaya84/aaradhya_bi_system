"""MR Portal: Company-scoped stock traceability, customer persona/worth forecast, and monthly demand prediction."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.auth import get_mr_assignments, list_users
from core.database import ensure_invoice_detail
from core.formatting import format_inr
from core.inventory_intelligence import (
    compute_item_profitability,
    load_company_purchase_sale_movements,
)
from core.mr_intelligence import (
    forecast_mr_customer_worth,
    load_mr_scoped_purchase_sale,
    load_mr_stock_traceability,
    predict_mr_monthly_product_demand,
)


def render_mr_portal_tab(
    con,
    archive_dir: Path,
    selected,
    *,
    current_user: dict,
) -> None:
    """Render company-scoped MR Portal for MR users (and preview mode for Admins/Managers)."""
    snapshot_key = str(selected.snapshot_key)
    role = str(current_user.get("role", ""))
    user_id = int(current_user["user_id"])

    st.subheader(":material/medical_services: MR Company & Stock Intelligence Portal")
    ensure_invoice_detail(con, archive_dir, selected)

    if role == "MR":
        assigned = get_mr_assignments(con, user_id)
        if not assigned:
            st.warning(
                "No companies or suppliers are assigned to your MR account yet. "
                "Ask your Administrator to configure MR Traits under Settings & Administration."
            )
            return
        trait_labels = [
            f"{t['company_name']} ({t['supplier_name'] or 'All Suppliers'})"
            for t in assigned
        ]
        st.info(f"**Assigned MR Traits ({len(assigned)}):** {', '.join(trait_labels)}")
    else:
        all_cps = load_company_purchase_sale_movements(con, snapshot_key, archive_dir=archive_dir)
        all_companies = sorted(all_cps["company"].dropna().astype(str).unique().tolist()) if not all_cps.empty else []
        users_df = list_users(con)
        mr_users = users_df[users_df["role"] == "MR"] if not users_df.empty else pd.DataFrame()

        c1, c2 = st.columns([1, 1.5])
        preview_opts = ["Manual company selection"] + (
            [f"MR: {r['display_name']} ({r['username']})" for _, r in mr_users.iterrows()]
            if not mr_users.empty
            else []
        )
        sel_preview = c1.selectbox("Preview scope", preview_opts, key="mr_portal_preview_mode")
        if sel_preview != "Manual company selection" and not mr_users.empty:
            uname = sel_preview.rsplit("(", 1)[-1].rstrip(")")
            uid = int(mr_users[mr_users["username"] == uname].iloc[0]["user_id"])
            assigned = get_mr_assignments(con, uid)
            trait_labels = [
                f"{t['company_name']} ({t['supplier_name'] or 'All Suppliers'})"
                for t in assigned
            ]
            c2.caption(f"Assigned to **{uname}**: {', '.join(trait_labels) if trait_labels else 'None'}")
            if not assigned:
                st.warning(f"MR '{uname}' has no assigned companies/suppliers yet.")
                return
        else:
            assigned = c2.multiselect(
                "Select companies to inspect as MR",
                all_companies,
                default=all_companies[:2] if len(all_companies) >= 2 else all_companies,
                key="mr_portal_manual_comps",
            )
            if not assigned:
                st.info("Select one or more companies above to preview the MR Portal.")
                return

    scoped = load_mr_scoped_purchase_sale(con, snapshot_key, assigned, archive_dir=archive_dir)
    if scoped.empty:
        st.info("No purchase or sale movement records found for the assigned companies in this snapshot.")
        return

    tabs = st.tabs(
        [
            "Purchase, Sale & Traceability",
            "Customer Persona & Worth Forecast",
            "Monthly Product Demand Prediction",
            "Item Profitability",
            "Company Product Catalog",
        ]
    )

    with tabs[0]:
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Net Purchase Qty", f"{scoped['net_purchase_qty'].sum():,.0f}")
        k2.metric("Purchase Value (PRATE)", format_inr(float(scoped["est_purchase_value"].sum())))
        k3.metric("Net Sale Qty", f"{scoped['net_sale_qty'].sum():,.0f}")
        k4.metric("Actual Sale Value", format_inr(float(scoped["actual_sale_value"].sum())))

        gran = st.segmented_control(
            "Time view",
            ["Date-wise", "Month-wise", "Year-wise"],
            default="Month-wise",
            key="mr_trace_gran",
        ) or "Month-wise"
        tcol = {"Date-wise": "date", "Month-wise": "month", "Year-wise": "year"}[gran]
        t_agg = scoped.groupby(tcol, as_index=False)[["net_purchase_qty", "net_sale_qty"]].sum().sort_values(tcol)
        t_long = t_agg.melt(id_vars=[tcol], value_vars=["net_purchase_qty", "net_sale_qty"], var_name="Type", value_name="Qty")
        t_long["Type"] = t_long["Type"].map({"net_purchase_qty": "Purchase Qty", "net_sale_qty": "Sale Qty"})
        fig = px.bar(t_long, x=tcol, y="Qty", color="Type", barmode="group", title=f"Assigned Company Purchase vs Sale ({gran})")
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, width="stretch")

        st.markdown("**End-to-End Stock Traceability (Distributor Purchased From → Product → Customer Sold To)**")
        trace_df = load_mr_stock_traceability(con, snapshot_key, assigned, archive_dir=archive_dir)
        if trace_df.empty:
            st.info("No movement ledger rows available.")
        else:
            q_trace = st.text_input("Filter by product, distributor, or customer", key="mr_trace_q").strip().lower()
            if q_trace:
                trace_df = trace_df[
                    trace_df["product_name"].astype(str).str.lower().str.contains(q_trace, na=False)
                    | trace_df["supplier_name"].astype(str).str.lower().str.contains(q_trace, na=False)
                    | trace_df["customer_name"].astype(str).str.lower().str.contains(q_trace, na=False)
                ]
            t_cols = [
                "movement_date", "company", "supplier_name", "product_name", "batch_number",
                "movement_type", "quantity_in", "quantity_out", "customer_name", "source_voucher",
            ]
            show_t = trace_df[[c for c in t_cols if c in trace_df.columns]]
            st.dataframe(show_t, width="stretch", height=380, hide_index=True, alt="Show T table (Mr Portal)")
            csv_download(show_t, "mr_stock_traceability.csv", "Download Traceability CSV")

    with tabs[1]:
        cust_fc = forecast_mr_customer_worth(con, snapshot_key, assigned, archive_dir=archive_dir)
        if cust_fc.empty:
            st.info("No customer invoice-line history found for the assigned companies.")
        else:
            p1, p2, p3, p4 = st.columns(4)
            p1.metric("Active Customers", f"{len(cust_fc):,}")
            p2.metric("Forecast Monthly Worth", format_inr(float(cust_fc["avg_monthly_worth"].sum())))
            p3.metric("Forecast Yearly Worth", format_inr(float(cust_fc["projected_yearly_worth"].sum())))
            prio_cnt = int((cust_fc["investment_priority"] == "High — Priority Investment").sum())
            p4.metric("Priority Investment Accounts", f"{prio_cnt:,}")

            persona_agg = (
                cust_fc.groupby("customer_persona", as_index=False)
                .agg(customers=("customer_code", "count"), yearly_worth=("projected_yearly_worth", "sum"))
            )
            fig_p = px.pie(
                persona_agg,
                names="customer_persona",
                values="yearly_worth",
                hole=0.45,
                title="Projected Yearly Worth by Customer Persona",
            )
            fig_p.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_p, width="stretch")

            st.markdown("**Customer Persona, Monthly/Yearly Worth & Investment Plan**")
            st.dataframe(
                cust_fc,
                column_config={
                    "total_actual_sales": st.column_config.NumberColumn("Total Actual Sales", format="₹%.2f"),
                    "avg_monthly_worth": st.column_config.NumberColumn("Monthly Worth", format="₹%.2f"),
                    "projected_yearly_worth": st.column_config.NumberColumn("Yearly Worth", format="₹%.2f"),
                    "recent_3m_avg": st.column_config.NumberColumn("Recent 3m Avg", format="₹%.2f"),
                    "trend_pct": st.column_config.NumberColumn("Trend %", format="%.1f%%"),
                    "suggested_scheme": st.column_config.TextColumn("Suggested Offer / Scheme"),
                    "eligible_scheme_skus": st.column_config.TextColumn("Eligible Scheme SKUs"),
                },
                width="stretch",
                height=380,
                hide_index=True,
                alt="Cust Fc table (Mr Portal)",
            )
            csv_download(cust_fc, "mr_customer_worth_forecast.csv", "Download Customer Forecast CSV")

    with tabs[2]:
        dem_df = predict_mr_monthly_product_demand(con, snapshot_key, assigned, archive_dir=archive_dir)
        if dem_df.empty:
            st.info("No product movement history available for demand prediction.")
        else:
            d1, d2, d3 = st.columns(3)
            urg_cnt = int(dem_df["stockist_action"].str.startswith("Urgent").sum())
            plan_cnt = int(dem_df["stockist_action"].str.startswith("Plan Restock").sum())
            d1.metric("Tracked SKUs", f"{len(dem_df):,}")
            d2.metric("Urgent Stockist Approach (<0.5m)", f"{urg_cnt:,}")
            d3.metric("Recommended Stockist Order Qty", f"{dem_df['recommended_stockist_order_qty'].sum():,.0f}")

            top_dem = dem_df.head(15).melt(
                id_vars=["product_name"],
                value_vars=["predicted_next_month_demand", "current_closing_stock"],
                var_name="Metric",
                value_name="Qty",
            )
            top_dem["Metric"] = top_dem["Metric"].map(
                {"predicted_next_month_demand": "Predicted Monthly Demand", "current_closing_stock": "Closing Stock"}
            )
            fig_d = px.bar(
                top_dem,
                x="product_name",
                y="Qty",
                color="Metric",
                barmode="group",
                title="Top 15 SKUs: Predicted Monthly Demand vs Closing Stock",
            )
            fig_d.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_d, width="stretch")

            st.markdown("**Monthly Product Demand Prediction & Stockist Replenishment Plan**")
            st.dataframe(dem_df, width="stretch", height=380, hide_index=True, alt="Dem table (Mr Portal)")
            csv_download(dem_df, "mr_monthly_demand_prediction.csv", "Download Demand Forecast CSV")

    with tabs[3]:
        item_agg = (
            scoped.groupby(["company", "product_code", "product_name", "unit"], as_index=False)[
                ["net_purchase_qty", "est_purchase_value", "net_sale_qty", "cogs_value", "actual_sale_value"]
            ]
            .sum()
            .sort_values("actual_sale_value", ascending=False)
        )
        item_agg = compute_item_profitability(item_agg)
        st.dataframe(
            item_agg,
            column_config={
                "est_purchase_value": st.column_config.NumberColumn("Purchase Value", format="₹%.2f"),
                "cogs_value": st.column_config.NumberColumn("Sold Cost (COGS)", format="₹%.2f"),
                "actual_sale_value": st.column_config.NumberColumn("Actual Sale Value", format="₹%.2f"),
                "profit_value": st.column_config.NumberColumn("Gross Profit (₹)", format="₹%.2f"),
                "profit_pct": st.column_config.NumberColumn("Profit %", format="%.2f%%"),
            },
            width="stretch",
            height=380,
            hide_index=True,
            alt="Item Agg table (Mr Portal)",
        )
        csv_download(item_agg, "mr_item_profitability.csv", "Download MR Profitability CSV")

    with tabs[4]:
        from app_modules.inventory_view import render_company_product_catalog_dashboard

        mr_companies = (
            sorted({t["company_name"] for t in assigned})
            if assigned and isinstance(assigned[0], dict)
            else list(assigned)
        )
        render_company_product_catalog_dashboard(
            con,
            selected,
            archive_dir=archive_dir,
            allowed_companies=mr_companies,
            key_prefix="mr_cat",
        )
