"""Marg ERP AI+ Classic Executive Dashboard UI (selectable via UI Switcher)."""

from __future__ import annotations

import html as _html
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from core.database import ensure_invoice_detail
from core.marg_classic_engine import (
    compute_marg_classic_dashboard_data,
    export_marg_classic_excel,
)


def _fmt_delta(pct: float | None) -> str:
    if pct is None:
        return "<span style='color:#64748b;'>—</span>"
    if pct >= 0:
        return f"<span style='color:#059669;font-weight:700;'>▲ {abs(pct):.2f}%</span>"
    return f"<span style='color:#dc2626;font-weight:700;'>▼ {abs(pct):.2f}%</span>"


def _kpi_card_html(
    title: str,
    title_color: str,
    icon_bg: str,
    icon_emoji: str,
    val_str: str,
    vs_str: str,
    delta_pct: float | None,
) -> str:
    return (
        "<div style='background:#ffffff;border:1px solid #cbd5e1;border-radius:6px;padding:10px 10px 8px 10px;"
        "box-shadow:0 1px 2px rgba(15,23,42,0.05);min-height:112px;'>"
        f"<div style='text-align:center;color:{title_color};font-weight:700;font-size:12px;margin-bottom:6px;'>{_html.escape(title)}</div>"
        "<div style='display:flex;align-items:center;justify-content:space-between;gap:6px;border-bottom:1px solid #e2e8f0;padding-bottom:6px;margin-bottom:6px;'>"
        f"<div style='width:34px;height:34px;border-radius:50%;background:{icon_bg};display:flex;align-items:center;justify-content:center;font-size:16px;flex-shrink:0;'>{icon_emoji}</div>"
        f"<div style='font-size:16px;font-weight:800;color:#0f172a;text-align:right;'>{_html.escape(val_str)}</div>"
        "</div>"
        "<div style='display:flex;justify-content:space-between;align-items:center;font-size:11px;'>"
        f"<span style='color:#334155;'><b>vs</b> {_html.escape(vs_str)}</span>"
        f"{_fmt_delta(delta_pct)}"
        "</div>"
        "</div>"
    )


def render_marg_classic_dashboard(
    con,
    selected,
    key: str,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    cfg: dict,
    *,
    current_user: dict | None = None,
    archive_dir: Path | None = None,
) -> None:
    """Render the Marg ERP AI+ Classic Dashboard layout matching the user's screenshot."""
    if archive_dir is not None:
        ensure_invoice_detail(con, archive_dir, selected)

    cutoff_dt = pd.to_datetime(getattr(selected, "cutoff_date", None), errors="coerce")
    if pd.isna(cutoff_dt):
        cutoff_dt = pd.Timestamp.today()
    end_default = cutoff_dt.date()

    # Top Filter Bar
    with st.container(border=True):
        f1, f2, f3, f4, f5, f6, f7, f8, f9 = st.columns([1.15, 1.1, 1.1, 1.15, 1.1, 1.1, 0.75, 0.85, 0.75])
        preset = f1.selectbox(
            "Select",
            ["Last 10 Days", "Last 30 Days", "This Month", "Full FY / Snapshot", "Custom"],
            index=1,
            key="marg_ui_preset",
        )
        if preset == "Last 10 Days":
            start_default = end_default - timedelta(days=9)
        elif preset == "Last 30 Days":
            start_default = end_default - timedelta(days=29)
        elif preset == "This Month":
            start_default = end_default.replace(day=1)
        elif preset == "Full FY / Snapshot":
            fy_start_y = end_default.year if end_default.month >= 4 else end_default.year - 1
            start_default = date(fy_start_y, 4, 1)
        else:
            start_default = end_default - timedelta(days=9)

        start_dt = f2.date_input("From", value=start_default, key="marg_ui_from")
        end_dt = f3.date_input("To", value=end_default, key="marg_ui_to")

        cmp_mode = f4.selectbox("Compare", ["Previous Period", "Last Year", "Custom"], index=0, key="marg_ui_cmp")
        span_days = max(1, (end_dt - start_dt).days + 1)
        if cmp_mode == "Previous Period":
            cmp_end_def = start_dt - timedelta(days=1)
            cmp_start_def = cmp_end_def - timedelta(days=span_days - 1)
        elif cmp_mode == "Last Year":
            cmp_start_def = start_dt - timedelta(days=365)
            cmp_end_def = end_dt - timedelta(days=365)
        else:
            cmp_start_def = start_dt - timedelta(days=span_days)
            cmp_end_def = start_dt - timedelta(days=1)

        cmp_start_dt = f5.date_input("Compare From", value=cmp_start_def, key="marg_ui_cfrom")
        cmp_end_dt = f6.date_input("Compare To", value=cmp_end_def, key="marg_ui_cto")

        with f7:
            st.write("")
            st.button("Submit", type="primary", width="stretch", key="marg_ui_submit")
        with f8:
            st.write("")
            show_other_graphs = st.toggle("Other Graphs", value=False, key="marg_ui_other_graphs")
        with f9:
            st.write("")
            if st.button("Refresh", width="stretch", key="marg_ui_refresh"):
                st.rerun()

    data = compute_marg_classic_dashboard_data(
        con,
        key,
        cust,
        start_date=start_dt.strftime("%Y-%m-%d"),
        end_date=end_dt.strftime("%Y-%m-%d"),
        cmp_start_date=cmp_start_dt.strftime("%Y-%m-%d"),
        cmp_end_date=cmp_end_dt.strftime("%Y-%m-%d"),
    )
    cur = data["cur"]
    cmp_s = data["cmp"]
    dlt = data["deltas"]

    # Export bar right aligned
    ex1, ex2 = st.columns([5, 1])
    ex2.download_button(
        "Export Excel",
        data=export_marg_classic_excel(data, start_date=str(start_dt), end_date=str(end_dt)),
        file_name=f"marg_classic_dashboard_{end_dt}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key="marg_ui_export",
    )

    # Row 1: 7 KPI Cards
    kcols = st.columns(7)
    cards = [
        ("Total Customers", "#1d4ed8", "#dbeafe", "👥", f"{cur['customers']:,}", f"{cmp_s['customers']:,}", dlt["customers"]),
        ("Total Sales", "#15803d", "#dcfce7", "💰", f"{cur['sales']:,.2f}", f"{cmp_s['sales']:,.2f}", dlt["sales"]),
        ("Per Customer Sale", "#d97706", "#fef3c7", "🛒", f"{cur['per_customer']:,.2f}", f"{cmp_s['per_customer']:,.2f}", dlt["per_customer"]),
        ("Per Bill Sale", "#7e22ce", "#f3e8ff", "🧾", f"{cur['per_bill']:,.2f}", f"{cmp_s['per_bill']:,.2f}", dlt["per_bill"]),
        ("Total Bills", "#b91c1c", "#fee2e2", "📋", f"{cur['bills']:,}", f"{cmp_s['bills']:,}", dlt["bills"]),
        ("Avg Qty Bill Wise", "#0f766e", "#ccfbf1", "📦", f"{int(cur['avg_qty_bill']):,}", f"{int(cmp_s['avg_qty_bill']):,}", dlt["avg_qty_bill"]),
        ("Avg Items Bill Wise", "#b45309", "#ffedd5", "💊", f"{int(cur['avg_items_bill']):,}", f"{int(cmp_s['avg_items_bill']):,}", dlt["avg_items_bill"]),
    ]
    for col, cinfo in zip(kcols, cards):
        col.markdown(_kpi_card_html(*cinfo), unsafe_allow_html=True)

    st.write("")

    # Row 2: 4-Column Middle Grid (Customer Overview | Top Customers by sales | Sales Analysis | O/S Information)
    m1, m2, m3, m4 = st.columns([1.05, 1.55, 1.2, 1.05])
    co = data["customer_overview"]
    osi = data["os_info"]

    def _kv_card(title: str, icon: str, rows: list[tuple[str, str, str]]) -> str:
        trs = "".join(
            f"<tr><td style='padding:5px 4px;border-bottom:1px solid #f1f5f9;color:#334155;font-size:12px;'>{_html.escape(lbl)}</td>"
            f"<td style='padding:5px 4px;border-bottom:1px solid #f1f5f9;text-align:right;font-weight:700;color:{colr};font-size:12px;'>{_html.escape(val)}</td></tr>"
            for lbl, val, colr in rows
        )
        return (
            "<div style='background:#ffffff;border:1px solid #cbd5e1;border-radius:6px;padding:10px;height:100%;'>"
            f"<div style='font-weight:700;color:#1e3a8a;font-size:13px;margin-bottom:8px;'>{icon} {_html.escape(title)}</div>"
            f"<table style='width:100%;border-collapse:collapse;'>{trs}</table></div>"
        )

    with m1:
        ret_str = f"{co['retention_pct']:.1f}%" if co["retention_pct"] is not None else "--"
        st.markdown(
            _kv_card(
                "Customer Overview",
                "👥",
                [
                    ("Active Customers", f"{co['active_customers']:,}", "#0f172a"),
                    ("Inactive Customers", f"{co['inactive_customers']:,}", "#0f172a"),
                    ("New customers (this period)", f"{co['new_customers']:,}", "#0f172a"),
                    ("Repeat Customers", f"{co['repeat_customers']:,}", "#0f172a"),
                    ("Avg days since last purchase", f"{co['avg_days_since']:,}", "#0f172a"),
                    ("Customer Retention Rate", ret_str, "#1d4ed8"),
                ],
            ),
            unsafe_allow_html=True,
        )

    with m2:
        with st.container(border=True):
            st.markdown("**👑 Top Customers by sales**")
            if not data["top_customers_df"].empty:
                st.dataframe(data["top_customers_df"], height=240, width="stretch", hide_index=True)
            else:
                st.caption("No sales in selected date range.")

    with m3:
        st.markdown(
            _kv_card(
                "Sales Analysis",
                "📈",
                [
                    ("Total Sales", f"{cur['sales']:,.2f}", "#0f172a"),
                    ("Per Customer Sale", f"{cur['per_customer']:,.2f}", "#0f172a"),
                    ("Per Bill Sale", f"{cur['per_bill']:,.2f}", "#0f172a"),
                    ("Total Bills", f"{cur['bills']:,}", "#0f172a"),
                    ("Total Quantity", f"{int(cur['total_qty']):,}", "#0f172a"),
                    ("Total Items", f"{cur['total_items']:,}", "#0f172a"),
                    ("Average Items Per Bill", f"{int(cur['avg_items_bill']):,}", "#0f172a"),
                    ("Average Quantity Per Bill", f"{int(cur['avg_qty_bill']):,}", "#0f172a"),
                ],
            ),
            unsafe_allow_html=True,
        )

    with m4:
        st.markdown(
            _kv_card(
                "O/S Information",
                "💳",
                [
                    ("Total O/S Amount", f"{osi['total_os']:,.2f}", "#dc2626"),
                    ("Overdue O/S Amount", f"{osi['overdue_os']:,.2f}" if osi["overdue_os"] > 0 else "--", "#dc2626"),
                    ("Current O/S Amount", f"{osi['current_os']:,.2f}", "#0f172a"),
                    ("O/S Customers", f"{osi['os_customers']:,}", "#0f172a"),
                    ("Overdue Customers", f"{osi['overdue_customers']:,}" if osi["overdue_customers"] > 0 else "--", "#0f172a"),
                    ("% of Overdue", f"{osi['overdue_pct']:.2f}%" if osi["overdue_pct"] > 0 else "--", "#dc2626"),
                ],
            ),
            unsafe_allow_html=True,
        )

    # Row 3: 3-Column Visual Charts
    c1, c2, c3 = st.columns([1.45, 1.0, 1.0])
    with c1:
        with st.container(border=True):
            st.markdown(f"**📈 Sales Trend Analysis** · `{start_dt}` to `{end_dt}` vs `{cmp_start_dt}` to `{cmp_end_dt}`")
            fig_t = go.Figure()
            if not data["cur_trend"].empty:
                fig_t.add_trace(
                    go.Scatter(
                        x=data["cur_trend"]["Date"],
                        y=data["cur_trend"]["Current Sales"],
                        mode="lines+markers",
                        name=f"{start_dt} - {end_dt}",
                        line=dict(color="#1d4ed8", width=2.5),
                    )
                )
            if not data["cmp_trend"].empty:
                fig_t.add_trace(
                    go.Scatter(
                        x=data["cmp_trend"]["Date"],
                        y=data["cmp_trend"]["Compare Sales"],
                        mode="lines+markers",
                        name=f"{cmp_start_dt} - {cmp_end_dt}",
                        line=dict(color="#dc2626", width=2, dash="dot"),
                    )
                )
            fig_t.update_layout(height=250, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=1.12))
            st.plotly_chart(fig_t, width="stretch", key="marg_ui_trend_chart")

    with c2:
        with st.container(border=True):
            st.markdown("**🍩 Sales by Customer Type**")
            tot_lakh = cur["sales"] / 100000.0
            fig_s = px.pie(
                data["seg_df"],
                values="Sales",
                names="Customer Type",
                hole=0.58,
                color_discrete_sequence=["#7e22ce", "#1d4ed8", "#059669", "#d97706", "#0f766e"],
            )
            fig_s.update_layout(
                height=250,
                margin=dict(l=10, r=10, t=10, b=10),
                annotations=[dict(text=f"Total<br><b>₹ {tot_lakh:,.2f} L</b>", x=0.5, y=0.5, font_size=12, showarrow=False)],
            )
            st.plotly_chart(fig_s, width="stretch", key="marg_ui_seg_donut")

    with c3:
        with st.container(border=True):
            st.markdown("**🍩 Outstanding Aging Analysis**")
            os_lakh = osi["total_os"] / 100000.0
            b_df = pd.DataFrame(
                [{"Bucket": k, "Amount": v} for k, v in osi["buckets"].items()]
            )
            fig_o = px.pie(
                b_df,
                values="Amount",
                names="Bucket",
                hole=0.58,
                color="Bucket",
                color_discrete_map={
                    "0 - 30 Days": "#16a34a",
                    "31 - 60 Days": "#2563eb",
                    "61 - 90 Days": "#f59e0b",
                    "Above 90 days": "#dc2626",
                },
            )
            fig_o.update_layout(
                height=250,
                margin=dict(l=10, r=10, t=10, b=10),
                annotations=[dict(text=f"Total O/S<br><b>₹ {os_lakh:,.2f} L</b>", x=0.5, y=0.5, font_size=12, showarrow=False)],
            )
            st.plotly_chart(fig_o, width="stretch", key="marg_ui_os_donut")

    if show_other_graphs and monthly is not None and not monthly.empty:
        with st.container(border=True):
            st.markdown("**📊 Monthly Sales Trajectory (Full Snapshot)**")
            fig_m = px.bar(monthly, x="month", y="sales", color_discrete_sequence=["#1d4ed8"])
            fig_m.update_layout(height=230, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig_m, width="stretch", key="marg_ui_monthly_bar")

    # Row 4: 3-Column Bottom Grid
    b1, b2, b3 = st.columns([1.45, 1.15, 0.9])
    with b1:
        with st.container(border=True):
            st.markdown("**🧾 Recent Top Sales Invoices**")
            if not data["recent_invoices_df"].empty:
                st.dataframe(data["recent_invoices_df"], height=210, width="stretch", hide_index=True)
            else:
                st.caption("No invoices in selected date range.")

    with b2:
        with st.container(border=True):
            st.markdown("**👥 Recent Top 5 New Customers**")
            if not data["new_customers_df"].empty:
                st.dataframe(data["new_customers_df"], height=210, width="stretch", hide_index=True)
            else:
                st.caption("No new customers onboarded in this date range.")

    with b3:
        st.markdown(
            _kv_card(
                "Customer Overview",
                "👥",
                [
                    ("Active Customers", f"{co['active_customers']:,}", "#0f172a"),
                    ("Inactive Customers", f"{co['inactive_customers']:,}", "#0f172a"),
                    ("New customers (this period)", f"{co['new_customers']:,}", "#0f172a"),
                    ("Repeat Customers", f"{co['repeat_customers']:,}", "#0f172a"),
                ],
            ),
            unsafe_allow_html=True,
        )
