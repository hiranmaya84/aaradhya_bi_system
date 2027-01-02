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


def _svg_sparkline(values: list[float], stroke: str) -> str:
    """Render a crisp 56x16 inline SVG sparkline with endpoint dots."""
    if not values or len(values) < 2:
        return ""
    w, h = 56, 16
    vmin = min(values)
    vmax = max(values)
    span = (vmax - vmin) if vmax > vmin else 1.0
    pts: list[str] = []
    for i, v in enumerate(values):
        x = 2 + (w - 4) * (i / (len(values) - 1))
        y = (h - 3) - ((v - vmin) / span) * (h - 6)
        pts.append(f"{x:.1f},{y:.1f}")
    last_x, last_y = pts[-1].split(",")
    return (
        f"<svg width='{w}' height='{h}' viewBox='0 0 {w} {h}' style='vertical-align:middle;'>"
        f"<polyline fill='none' stroke='{stroke}' stroke-width='1.6' points='{' '.join(pts)}'/>"
        f"<circle cx='{last_x}' cy='{last_y}' r='2' fill='{stroke}'/>"
        "</svg>"
    )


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
        f"<div style='background:#ffffff;border:1px solid #cbd5e1;border-top:3px solid {title_color};border-radius:7px;"
        "padding:9px 10px 8px 10px;box-shadow:0 1px 3px rgba(15,23,42,0.06);min-height:114px;"
        "font-variant-numeric:tabular-nums;'>"
        f"<div style='text-align:center;color:{title_color};font-weight:700;font-size:12px;margin-bottom:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;'>{_html.escape(title)}</div>"
        "<div style='display:flex;align-items:center;justify-content:space-between;gap:6px;border-bottom:1px solid #e2e8f0;padding-bottom:6px;margin-bottom:6px;'>"
        f"<div style='width:34px;height:34px;border-radius:50%;background:{icon_bg};display:flex;align-items:center;justify-content:center;font-size:16px;flex-shrink:0;'>{icon_emoji}</div>"
        f"<div style='font-size:15.5px;font-weight:800;color:#0f172a;text-align:right;'>{_html.escape(val_str)}</div>"
        "</div>"
        "<div style='display:flex;justify-content:space-between;align-items:center;font-size:10.5px;gap:4px;'>"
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
    fy_lbl = str(getattr(selected, "financial_year", "") or "").strip()

    # Marg ERP AI+ Top Window Strip
    st.markdown(
        "<div style='background:linear-gradient(90deg,#1e3a8a 0%,#2563eb 100%);color:#ffffff;"
        "padding:8px 14px;border-radius:6px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center;'>"
        f"<span style='font-weight:700;font-size:13px;letter-spacing:0.3px;'>MARG ERP AI+ · AARADHYA PHARMACEUTICALS {('· ' + _html.escape(fy_lbl)) if fy_lbl else ''}</span>"
        f"<span style='font-size:11.5px;color:#dbeafe;'>Snapshot Cutoff: {_html.escape(str(end_default))}</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    # Top Filter Bar
    with st.container(border=True):
        f1, f2, f3, f4, f5, f6, f7, f8, f9 = st.columns([1.15, 1.05, 1.05, 1.15, 1.05, 1.05, 0.75, 0.9, 0.75], vertical_alignment="bottom")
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

        f7.button("Submit", type="primary", width="stretch", key="marg_ui_submit")
        show_other_graphs = f8.toggle("Other Graphs", value=False, key="marg_ui_other_graphs")
        if f9.button("Refresh", width="stretch", key="marg_ui_refresh"):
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
    m1, m2, m3, m4 = st.columns([1.05, 1.55, 1.35, 1.05])
    co = data["customer_overview"]
    osi = data["os_info"]

    def _kv_card(title: str, icon: str, rows: list[tuple[str, str, str]]) -> str:
        trs = "".join(
            f"<tr><td style='padding:5px 4px;border-bottom:1px solid #f1f5f9;color:#334155;font-size:12px;'>{_html.escape(lbl)}</td>"
            f"<td style='padding:5px 4px;border-bottom:1px solid #f1f5f9;text-align:right;font-weight:700;color:{colr};font-size:12px;font-variant-numeric:tabular-nums;'>{_html.escape(val)}</td></tr>"
            for lbl, val, colr in rows
        )
        return (
            "<div style='background:#ffffff;border:1px solid #cbd5e1;border-radius:6px;padding:10px;min-height:285px;'>"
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
            tc_hdr, tc_exp = st.columns([2.2, 1.0])
            tc_hdr.markdown("**👑 Top Customers by sales**")
            tc_exp.download_button(
                "Export",
                data=export_marg_classic_excel(data, start_date=str(start_dt), end_date=str(end_dt)),
                file_name=f"marg_classic_dashboard_{end_dt}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
                key="marg_ui_export",
            )
            top_df = data["top_customers_df"]
            if not top_df.empty:
                st.dataframe(top_df, height=205, width="stretch", hide_index=True)
                tot_pct = float(top_df["% of Total"].sum())
                st.markdown(
                    "<div style='display:flex;justify-content:space-between;padding:4px 8px;background:#f8fafc;"
                    "border-top:1px solid #cbd5e1;font-size:12px;font-weight:700;color:#0f172a;'>"
                    f"<span>Total (Top {len(top_df)})</span>"
                    f"<span>₹{float(top_df['Sales (₹)'].sum()):,.2f} ({tot_pct:.1f}%)</span>"
                    "</div>",
                    unsafe_allow_html=True,
                )
            else:
                st.caption("No sales in selected date range.")

    with m3:
        sp_sales_green = _svg_sparkline(data.get("spark_sales") or [], "#059669")
        sp_sales_red = _svg_sparkline(data.get("spark_sales") or [], "#dc2626")
        sp_bills = _svg_sparkline(data.get("spark_bills") or [], "#dc2626")

        def _sa_row(lbl: str, val: str, delta: float | None = None, spark: str = "") -> str:
            d_html = _fmt_delta(delta) if delta is not None else ""
            return (
                "<tr>"
                f"<td style='padding:4.5px 3px;border-bottom:1px solid #f1f5f9;color:#334155;font-size:11.5px;'>{_html.escape(lbl)}</td>"
                f"<td style='padding:4.5px 3px;border-bottom:1px solid #f1f5f9;text-align:right;font-weight:700;color:#0f172a;font-size:11.5px;font-variant-numeric:tabular-nums;'>{_html.escape(val)}</td>"
                f"<td style='padding:4.5px 3px;border-bottom:1px solid #f1f5f9;text-align:right;font-size:10.5px;white-space:nowrap;'>{d_html}</td>"
                f"<td style='padding:4.5px 2px;border-bottom:1px solid #f1f5f9;text-align:right;'>{spark}</td>"
                "</tr>"
            )

        sa_rows = "".join(
            [
                _sa_row("Total Sales", f"{cur['sales']:,.2f}", dlt["sales"], sp_sales_green if (dlt["sales"] or 0) >= 0 else sp_sales_red),
                _sa_row("Per Customer Sale", f"{cur['per_customer']:,.2f}", dlt["per_customer"], sp_sales_red if (dlt["per_customer"] or 0) < 0 else sp_sales_green),
                _sa_row("Per Bill Sale", f"{cur['per_bill']:,.2f}", dlt["per_bill"], sp_sales_green if (dlt["per_bill"] or 0) >= 0 else sp_sales_red),
                _sa_row("Total Bills", f"{cur['bills']:,}", dlt["bills"], sp_bills),
                _sa_row("Total Quantity", f"{int(cur['total_qty']):,}"),
                _sa_row("Total Items", f"{cur['total_items']:,}"),
                _sa_row("Average Items Per Bill", f"{int(cur['avg_items_bill']):,}"),
                _sa_row("Average Quantity Per Bill", f"{int(cur['avg_qty_bill']):,}"),
            ]
        )
        st.markdown(
            "<div style='background:#ffffff;border:1px solid #cbd5e1;border-radius:6px;padding:10px;min-height:285px;'>"
            "<div style='font-weight:700;color:#1e3a8a;font-size:13px;margin-bottom:8px;'>📈 Sales Analysis</div>"
            f"<table style='width:100%;border-collapse:collapse;'>{sa_rows}</table></div>",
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
            st.markdown(f"**📈 Sales Trend Analysis** · `{start_dt.strftime('%d-%m-%Y')} - {end_dt.strftime('%d-%m-%Y')}`")
            tdf = data["trend_df"]
            fig_t = go.Figure()
            if not tdf.empty:
                fig_t.add_trace(
                    go.Scatter(
                        x=tdf["DayLabel"],
                        y=tdf["Current Sales"],
                        mode="lines+markers",
                        name=f"{start_dt.strftime('%d-%m-%Y')} - {end_dt.strftime('%d-%m-%Y')}",
                        line=dict(color="#1d4ed8", width=2.5),
                        marker=dict(size=6),
                    )
                )
                fig_t.add_trace(
                    go.Scatter(
                        x=tdf["DayLabel"],
                        y=tdf["Compare Sales"],
                        mode="lines+markers",
                        name=f"{cmp_start_dt.strftime('%d-%m-%Y')} - {cmp_end_dt.strftime('%d-%m-%Y')}",
                        line=dict(color="#dc2626", width=2),
                        marker=dict(size=5),
                    )
                )
            fig_t.update_layout(
                height=250,
                margin=dict(l=10, r=10, t=24, b=10),
                legend=dict(orientation="h", y=1.16, font=dict(size=10)),
                yaxis=dict(tickprefix="₹", gridcolor="#f1f5f9"),
                xaxis=dict(gridcolor="#f8fafc"),
            )
            st.plotly_chart(fig_t, width="stretch", key="marg_ui_trend_chart")

    with c2:
        with st.container(border=True):
            st.markdown("**🍩 Sales by Customer Type**")
            tot_lakh = cur["sales"] / 100000.0
            fig_s = px.pie(
                data["seg_df"],
                values="Sales",
                names="Customer Type",
                hole=0.60,
                color_discrete_sequence=["#7e22ce", "#1d4ed8", "#059669", "#d97706", "#0f766e"],
            )
            fig_s.update_traces(textinfo="none", hovertemplate="%{label}: ₹%{value:,.2f} (%{percent})<extra></extra>")
            fig_s.update_layout(
                height=250,
                margin=dict(l=4, r=4, t=8, b=8),
                legend=dict(orientation="v", y=0.5, font=dict(size=10)),
                annotations=[dict(text=f"Total<br><b>₹ {tot_lakh:,.2f} L</b>", x=0.5, y=0.5, font_size=12, showarrow=False)],
            )
            st.plotly_chart(fig_s, width="stretch", key="marg_ui_seg_donut")

    with c3:
        with st.container(border=True):
            st.markdown("**🍩 Outstanding Aging Analysis**")
            os_lakh = osi["total_os"] / 100000.0
            b_df = pd.DataFrame([{"Bucket": k, "Amount": v} for k, v in osi["buckets"].items()])
            fig_o = px.pie(
                b_df,
                values="Amount",
                names="Bucket",
                hole=0.60,
                color="Bucket",
                color_discrete_map={
                    "0 - 30 Days": "#16a34a",
                    "31 - 60 Days": "#2563eb",
                    "61 - 90 Days": "#f59e0b",
                    "Above 90 days": "#dc2626",
                },
            )
            fig_o.update_traces(textinfo="none", hovertemplate="%{label}: ₹%{value:,.2f} (%{percent})<extra></extra>")
            fig_o.update_layout(
                height=250,
                margin=dict(l=4, r=4, t=8, b=8),
                legend=dict(orientation="v", y=0.5, font=dict(size=10)),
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
