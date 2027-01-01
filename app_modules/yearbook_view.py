"""Aaradhya Pharmaceuticals — Yearbook 2026 UI & Downloads."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from core.auth import list_users
from core.database import ensure_invoice_detail
from core.formatting import format_inr
from core.yearbook_2026 import (
    build_associate_or_manager_yearbook_2026,
    build_company_yearbook_2026,
    build_customer_yearbook_2026,
    build_mr_yearbook_2026,
    compute_aaradhya_2026_milestones,
    export_yearbook_2026_excel,
    export_yearbook_2026_pdf,
    filter_yearbook_bundle_sections,
)


def _render_bundle_preview_and_downloads(bundle: dict, *, file_prefix: str, key_prefix: str) -> None:
    """Render summary metrics, section selector, PDF/Excel download buttons, and preview tables."""
    sm = bundle.get("summary_metrics") or {}
    items = list(sm.items())
    for i in range(0, len(items), 3):
        cols = st.columns(min(3, len(items) - i))
        for col, (k, v) in zip(cols, items[i : i + 3]):
            col.metric(k, str(v))

    all_table_names = list((bundle.get("tables") or {}).keys())
    excluded_by_default = {
        "Items Most Sold by Aaradhya Pharmaceuticals (All Parties)",
        "Your 2026 Monthly Ordering Journey",
    }
    default_tables = [t for t in all_table_names if t not in excluded_by_default]
    selected_tables = st.multiselect(
        "Select tables/sections to include in PDF & Excel download (pictorial charts stay included)",
        options=all_table_names,
        default=default_tables,
        key=f"{key_prefix}_dl_sections",
    )
    dl_bundle = filter_yearbook_bundle_sections(
        bundle,
        include_tables=selected_tables,
        include_charts=True,
    )

    d1, d2 = st.columns(2)
    d1.download_button(
        "Download Yearbook 2026 (PDF)",
        data=export_yearbook_2026_pdf(dl_bundle),
        file_name=f"{file_prefix}_yearbook_2026.pdf",
        mime="application/pdf",
        type="primary",
        width="stretch",
        key=f"{key_prefix}_pdf",
    )
    d2.download_button(
        "Download Yearbook 2026 (Excel)",
        data=export_yearbook_2026_excel(dl_bundle),
        file_name=f"{file_prefix}_yearbook_2026.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key=f"{key_prefix}_xlsx",
    )

    for tbl_name, df in (bundle.get("tables") or {}).items():
        st.markdown(f"**{tbl_name}**")
        if df is not None and not df.empty:
            if "Monthly" in tbl_name and "Month" in df.columns:
                val_c = next((c for c in df.columns if "Value" in c or "Revenue" in c or "Sales" in c), None)
                if val_c:
                    import plotly.express as px

                    fig = px.bar(df, x="Month", y=val_c, text_auto=".2s", color_discrete_sequence=["#1D4ED8"])
                    fig.update_layout(height=260, margin=dict(l=10, r=10, t=20, b=10))
                    st.plotly_chart(fig, width="stretch", key=f"{key_prefix}_chart_{tbl_name[:12]}")
            elif ("Top 10 Products" in tbl_name or "Most Sold" in tbl_name) and "Product Name" in df.columns:
                val_c = next((c for c in ("Amount (INR)", "Count Sold", "Sale Value (INR)") if c in df.columns), None)
                if val_c:
                    import plotly.express as px

                    sub = df.head(10).sort_values(val_c, ascending=True)
                    fig = px.bar(sub, x=val_c, y="Product Name", orientation="h", text_auto=".2s", color_discrete_sequence=["#0F766E"])
                    fig.update_layout(height=280, margin=dict(l=10, r=10, t=20, b=10))
                    st.plotly_chart(fig, width="stretch", key=f"{key_prefix}_chart_{tbl_name[:12]}")
            st.dataframe(df, width="stretch", hide_index=True, alt="Yearbook data table")
        else:
            st.caption("No records for this section in 2026.")


def render_yearbook_2026_section(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
    *,
    current_user: dict,
) -> None:
    """Render Yearbook 2026 with tailored downloads for Whole Company, Customers, Managers, Associates, and MRs."""
    st.subheader(":material/auto_stories: Aaradhya Pharmaceuticals — Yearbook 2026")
    st.caption(
        "Personalized 2026 Annual Yearbook celebrating achievements across Aaradhya Pharmaceuticals, "
        "Customers, Managers, Sales Associates, and Medical Representatives (MRs)."
    )

    ensure_invoice_detail(con, archive_dir, selected)
    milestones = compute_aaradhya_2026_milestones(con, cust, archive_dir=archive_dir, year="2026")
    k = milestones["org_kpis"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Companies Added (2026)", f"{k['companies_added_count']:,}")
    m2.metric("New Areas Explored (2026)", f"{k['new_areas_count']:,}")
    m3.metric("New Associations (2026)", f"{k['new_associations_count']:,}")
    m4.metric("Active Customers (2026)", f"{k['active_customers']:,}")

    role = str(current_user.get("role") or "")
    is_admin_or_mgr = role in ("Super Admin", "Administrator", "Management", "Sales Manager")
    is_mr = role == "MR"
    is_rep = role == "Sales Representative"

    all_users_df = list_users(con)
    if isinstance(all_users_df, pd.DataFrame):
        user_records = all_users_df.to_dict("records") if not all_users_df.empty else []
    else:
        user_records = list(all_users_df or [])
    active_users = [u for u in user_records if int(u.get("is_active", 1)) == 1]

    managers = [u for u in active_users if u.get("role") in ("Super Admin", "Administrator", "Management", "Sales Manager")]
    associates = [u for u in active_users if u.get("role") == "Sales Representative"]
    mrs = [u for u in active_users if u.get("role") == "MR"]

    tab_defs: list[tuple[str, str]] = []
    if is_admin_or_mgr:
        tab_defs.extend(
            [
                ("org", "Aaradhya Pharmaceuticals (Whole Org)"),
                ("customer", "Customer Yearbook 2026"),
                ("manager", "Managers Yearbook 2026"),
                ("associate", "Associates (Sales Reps) Yearbook 2026"),
                ("mr", "MR Yearbook 2026"),
            ]
        )
    elif is_rep:
        tab_defs.extend(
            [
                ("customer", "Customer Yearbook 2026"),
                ("associate", "My Yearbook 2026 (Associate)"),
            ]
        )
    elif is_mr:
        tab_defs.append(("mr", "My Yearbook 2026 (MR)"))
    else:
        tab_defs.append(("customer", "Customer Yearbook 2026"))

    tabs = st.tabs([label for _, label in tab_defs])
    tab_by_key = {k_tab: tab_obj for (k_tab, _), tab_obj in zip(tab_defs, tabs)}

    if "org" in tab_by_key:
        with tab_by_key["org"]:
            org_bundle = build_company_yearbook_2026(milestones)
            _render_bundle_preview_and_downloads(org_bundle, file_prefix="aaradhya_pharmaceuticals", key_prefix="yb_org")

    if "customer" in tab_by_key:
        with tab_by_key["customer"]:
            if cust is None or cust.empty:
                st.info("No customers available.")
            else:
                c_opts = cust["code"].astype(str).tolist()
                c_names = dict(zip(cust["code"].astype(str), cust["customer_name"].astype(str)))
                sel_c = st.selectbox(
                    "Select Customer",
                    c_opts,
                    format_func=lambda c: f"{c} · {c_names.get(c, c)}",
                    key="yb_cust_sel",
                )
                crow = cust[cust["code"].astype(str) == sel_c].iloc[0]
                cust_bundle = build_customer_yearbook_2026(milestones, customer_row=crow, con=con)
                _render_bundle_preview_and_downloads(
                    cust_bundle,
                    file_prefix=f"customer_{sel_c}",
                    key_prefix=f"yb_cust_{sel_c}",
                )

    if "manager" in tab_by_key:
        with tab_by_key["manager"]:
            if not managers:
                st.info("No active Manager / Admin accounts found.")
            else:
                m_map = {int(u["user_id"]): u for u in managers}
                sel_m = st.selectbox(
                    "Select Manager",
                    list(m_map.keys()),
                    format_func=lambda uid: f"{m_map[uid]['display_name']} ({m_map[uid]['role']})",
                    key="yb_mgr_sel",
                )
                mgr_bundle = build_associate_or_manager_yearbook_2026(con, milestones, user_row=m_map[sel_m])
                _render_bundle_preview_and_downloads(
                    mgr_bundle,
                    file_prefix=f"manager_{m_map[sel_m]['username']}",
                    key_prefix=f"yb_mgr_{sel_m}",
                )

    if "associate" in tab_by_key:
        with tab_by_key["associate"]:
            if not associates:
                st.info("No active Sales Representative (Associate) accounts found.")
            else:
                a_map = {int(u["user_id"]): u for u in associates}
                opts_a = list(a_map.keys())
                if is_rep:
                    uid_self = int(current_user.get("user_id") or 0)
                    opts_a = [uid_self] if uid_self in a_map else []
                if not opts_a:
                    st.info("Your Sales Representative profile is not active in the yearbook directory.")
                else:
                    sel_a = st.selectbox(
                        "Select Sales Associate",
                        opts_a,
                        format_func=lambda uid: f"{a_map[uid]['display_name']} ({a_map[uid]['username']})",
                        key="yb_assoc_sel",
                    )
                    assoc_bundle = build_associate_or_manager_yearbook_2026(con, milestones, user_row=a_map[sel_a])
                    _render_bundle_preview_and_downloads(
                        assoc_bundle,
                        file_prefix=f"associate_{a_map[sel_a]['username']}",
                        key_prefix=f"yb_assoc_{sel_a}",
                    )

    if "mr" in tab_by_key:
        with tab_by_key["mr"]:
            if not mrs:
                st.info("No active MR accounts found.")
            else:
                mr_map = {int(u["user_id"]): u for u in mrs}
                opts_mr = list(mr_map.keys())
                if is_mr:
                    uid_self = int(current_user.get("user_id") or 0)
                    opts_mr = [uid_self] if uid_self in mr_map else []
                if not opts_mr:
                    st.info("Your Medical Representative profile is not active in the yearbook directory.")
                else:
                    sel_mr = st.selectbox(
                        "Select Medical Representative (MR)",
                        opts_mr,
                        format_func=lambda uid: f"{mr_map[uid]['display_name']} ({mr_map[uid]['username']})",
                        key="yb_mr_sel",
                    )
                    mr_bundle = build_mr_yearbook_2026(con, milestones, user_row=mr_map[sel_mr])
                    _render_bundle_preview_and_downloads(
                        mr_bundle,
                        file_prefix=f"mr_{mr_map[sel_mr]['username']}",
                        key_prefix=f"yb_mr_{sel_mr}",
                    )
