"""Data engine for the Marg ERP AI+ Classic Executive Dashboard UI."""

from __future__ import annotations

import io
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd


def _pct_delta(cur: float, prev: float) -> float | None:
    if prev == 0:
        return None if cur == 0 else 100.0
    return round(((cur - prev) / abs(prev)) * 100.0, 2)


def _load_period_sales_and_lines(
    con: sqlite3.Connection,
    snapshot_key: str,
    start_date: str,
    end_date: str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Load deduplicated invoice_sales, invoice_lines, and sale movements within [start_date, end_date]."""
    try:
        inv = pd.read_sql_query(
            """SELECT invoice_key, customer_code, invoice_date, final_amount
               FROM invoice_sales
               WHERE snapshot_key = ? AND invoice_date >= ? AND invoice_date <= ?""",
            con,
            params=(snapshot_key, start_date, end_date),
        )
    except Exception:
        inv = pd.DataFrame(columns=["invoice_key", "customer_code", "invoice_date", "final_amount"])

    if not inv.empty:
        inv = inv.drop_duplicates(subset=["invoice_key"], keep="first").copy()
        inv["final_amount"] = pd.to_numeric(inv["final_amount"], errors="coerce").fillna(0.0)
        inv["customer_code"] = inv["customer_code"].fillna("").astype(str).str.strip()
        inv["invoice_date"] = inv["invoice_date"].fillna("").astype(str).str[:10]

    try:
        lines = pd.read_sql_query(
            """SELECT invoice_key, customer_code, invoice_date, product_code, product_name, line_amount
               FROM invoice_lines
               WHERE snapshot_key = ? AND invoice_date >= ? AND invoice_date <= ?""",
            con,
            params=(snapshot_key, start_date, end_date),
        )
    except Exception:
        lines = pd.DataFrame(columns=["invoice_key", "customer_code", "invoice_date", "product_code", "product_name", "line_amount"])

    if not lines.empty:
        lines = lines.drop_duplicates(subset=["invoice_key", "product_code"], keep="first").copy()
        lines["line_amount"] = pd.to_numeric(lines["line_amount"], errors="coerce").fillna(0.0)

    try:
        mov = pd.read_sql_query(
            """SELECT movement_date, source_voucher, customer_code, product_code, quantity_out
               FROM inventory_movements
               WHERE snapshot_key = ? AND movement_type = 'Sale'
                 AND movement_date >= ? AND movement_date <= ?""",
            con,
            params=(snapshot_key, start_date, end_date),
        )
    except Exception:
        mov = pd.DataFrame(columns=["movement_date", "source_voucher", "customer_code", "product_code", "quantity_out"])

    if not mov.empty:
        mov["quantity_out"] = pd.to_numeric(mov["quantity_out"], errors="coerce").fillna(0.0)

    return inv, lines, mov


def compute_marg_classic_dashboard_data(
    con: sqlite3.Connection,
    snapshot_key: str,
    cust_df: pd.DataFrame,
    *,
    start_date: str,
    end_date: str,
    cmp_start_date: str,
    cmp_end_date: str,
) -> dict[str, Any]:
    """Compute all KPIs, tables, and charts for the Marg ERP AI+ Classic UI."""
    cur_inv, cur_lines, cur_mov = _load_period_sales_and_lines(con, snapshot_key, start_date, end_date)
    cmp_inv, cmp_lines, cmp_mov = _load_period_sales_and_lines(con, snapshot_key, cmp_start_date, cmp_end_date)

    # Customer lookups
    c_name_map: dict[str, str] = {}
    c_type_map: dict[str, str] = {}
    if cust_df is not None and not cust_df.empty:
        for _, r in cust_df.iterrows():
            cc = str(r.get("code") or r.get("customer_code") or "").strip()
            if not cc:
                continue
            c_name_map[cc] = str(r.get("customer_name") or cc).strip()
            seg = str(r.get("segment") or "Others").strip() or "Others"
            c_type_map[cc] = seg

    def _period_stats(inv: pd.DataFrame, lines: pd.DataFrame, mov: pd.DataFrame) -> dict[str, Any]:
        bills = int(inv["invoice_key"].nunique()) if not inv.empty else 0
        sales = float(inv["final_amount"].sum()) if not inv.empty else 0.0
        custs = int(inv["customer_code"].nunique()) if not inv.empty else 0
        tot_qty = float(mov["quantity_out"].sum()) if not mov.empty else float(len(lines))
        tot_items = int(len(lines)) if not lines.empty else 0
        per_cust = (sales / custs) if custs > 0 else 0.0
        per_bill = (sales / bills) if bills > 0 else 0.0
        avg_qty_bill = (tot_qty / bills) if bills > 0 else 0.0
        avg_items_bill = (tot_items / bills) if bills > 0 else 0.0
        return {
            "customers": custs,
            "sales": round(sales, 2),
            "per_customer": round(per_cust, 2),
            "per_bill": round(per_bill, 2),
            "bills": bills,
            "total_qty": round(tot_qty, 0),
            "total_items": tot_items,
            "avg_qty_bill": round(avg_qty_bill, 0),
            "avg_items_bill": round(avg_items_bill, 0),
        }

    cur_s = _period_stats(cur_inv, cur_lines, cur_mov)
    cmp_s = _period_stats(cmp_inv, cmp_lines, cmp_mov)

    # Customer Overview
    total_master_custs = len(cust_df) if cust_df is not None else 0
    active_custs = cur_s["customers"]
    inactive_custs = max(0, total_master_custs - active_custs)

    new_custs_df = pd.DataFrame(columns=["Customer Name", "Date", "Type", "Amount (INR)"])
    repeat_custs = 0
    avg_days_since = 0.0
    retention_pct = None

    if not cur_inv.empty:
        ord_cnts = cur_inv.groupby("customer_code")["invoice_key"].nunique()
        repeat_custs = int((ord_cnts >= 2).sum())
        if cmp_s["customers"] > 0:
            cur_set = set(cur_inv["customer_code"].unique())
            cmp_set = set(cmp_inv["customer_code"].unique())
            retention_pct = round(len(cur_set & cmp_set) / len(cmp_set) * 100.0, 1)

    # New customers in [start_date, end_date] from invoice_sales MIN(invoice_date)
    try:
        all_cust_first = pd.read_sql_query(
            """SELECT customer_code, MIN(invoice_date) AS first_date, SUM(final_amount) AS total_sales
               FROM invoice_sales
               WHERE snapshot_key = ?
               GROUP BY customer_code""",
            con,
            params=(snapshot_key,),
        )
    except Exception:
        all_cust_first = pd.DataFrame(columns=["customer_code", "first_date", "total_sales"])

    if not all_cust_first.empty:
        all_cust_first["first_date"] = all_cust_first["first_date"].fillna("").astype(str).str[:10]
        nc_rows = all_cust_first[
            (all_cust_first["first_date"] >= start_date) & (all_cust_first["first_date"] <= end_date)
        ].copy()
        if not nc_rows.empty:
            nc_rows["total_sales"] = pd.to_numeric(nc_rows["total_sales"], errors="coerce").fillna(0.0)
            nc_rows = nc_rows.sort_values(["first_date", "total_sales"], ascending=[False, False]).head(5)
            new_custs_df = pd.DataFrame(
                {
                    "Customer Name": nc_rows["customer_code"].map(c_name_map).fillna(nc_rows["customer_code"]),
                    "Date": nc_rows["first_date"],
                    "Type": nc_rows["customer_code"].map(c_type_map).fillna("Retailer"),
                    "Amount (INR)": nc_rows["total_sales"].round(2),
                }
            )

    if cust_df is not None and not cust_df.empty:
        if "days_since" in cust_df.columns:
            ds = pd.to_numeric(cust_df["days_since"], errors="coerce").dropna()
            if not ds.empty:
                avg_days_since = round(float(ds.mean()), 0)
        if new_custs_df.empty and "first_purchase" in cust_df.columns:
            fp = cust_df["first_purchase"].fillna("").astype(str).str[:10]
            nc_mask = (fp >= start_date) & (fp <= end_date)
            nc = cust_df[nc_mask].copy()
            if not nc.empty:
                nc = nc.sort_values("total_sales", ascending=False).head(5)
                new_custs_df = pd.DataFrame(
                    {
                        "Customer Name": nc["customer_name"].astype(str),
                        "Date": nc["first_purchase"].astype(str).str[:10],
                        "Type": nc.get("segment", pd.Series("Retailer", index=nc.index)).astype(str),
                        "Amount (INR)": pd.to_numeric(nc.get("total_sales", 0.0), errors="coerce").fillna(0.0).round(2),
                    }
                )

    # Top Customers by sales
    if not cur_inv.empty:
        top_c = (
            cur_inv.groupby("customer_code", as_index=False)["final_amount"]
            .sum()
            .sort_values("final_amount", ascending=False)
            .head(20)
            .reset_index(drop=True)
        )
        tot_cur_sales = cur_s["sales"] or 1.0
        top_c["#"] = range(1, len(top_c) + 1)
        top_c["Customer Name"] = top_c["customer_code"].map(c_name_map).fillna(top_c["customer_code"])
        top_c["Sales (₹)"] = top_c["final_amount"].round(2)
        top_c["% of Total"] = ((top_c["final_amount"] / tot_cur_sales) * 100.0).round(2)
        top_customers_df = top_c[["#", "Customer Name", "Sales (₹)", "% of Total"]]
    else:
        top_customers_df = pd.DataFrame(columns=["#", "Customer Name", "Sales (₹)", "% of Total"])

    # O/S Information & Outstanding Aging Analysis from latest financial_reconciliation_runs
    os_info = {
        "total_os": 0.0,
        "overdue_os": 0.0,
        "current_os": 0.0,
        "os_customers": 0,
        "overdue_customers": 0,
        "overdue_pct": 0.0,
        "buckets": {"0 - 30 Days": 0.0, "31 - 60 Days": 0.0, "61 - 90 Days": 0.0, "Above 90 days": 0.0},
    }
    try:
        from core.financial_reconciliation import load_financial_customer_metrics

        fcm = load_financial_customer_metrics(con)
        if not fcm.empty:
            for col in (
                "open_bill_outstanding",
                "bucket_not_due",
                "bucket_current",
                "bucket_1_30",
                "bucket_31_60",
                "bucket_61_90",
                "bucket_90_plus",
            ):
                if col not in fcm.columns:
                    fcm[col] = 0.0
                fcm[col] = pd.to_numeric(fcm[col], errors="coerce").fillna(0.0)
            pos = fcm[fcm["open_bill_outstanding"] > 0]
            b_not_due = float((pos["bucket_not_due"] + pos["bucket_current"]).sum())
            b_1_30 = float(pos["bucket_1_30"].sum())
            b_0_30 = b_not_due + b_1_30
            b_31_60 = float(pos["bucket_31_60"].sum())
            b_61_90 = float(pos["bucket_61_90"].sum())
            b_90_plus = float(pos["bucket_90_plus"].sum())
            tot_os = float(pos["open_bill_outstanding"].sum())
            overdue_os = b_1_30 + b_31_60 + b_61_90 + b_90_plus
            os_info = {
                "total_os": round(tot_os, 2),
                "overdue_os": round(overdue_os, 2),
                "current_os": round(b_not_due, 2),
                "os_customers": int(len(pos)),
                "overdue_customers": int((pos["bucket_1_30"] + pos["bucket_31_60"] + pos["bucket_61_90"] + pos["bucket_90_plus"] > 0).sum()),
                "overdue_pct": round((overdue_os / tot_os * 100.0), 2) if tot_os > 0 else 0.0,
                "buckets": {
                    "0 - 30 Days": round(b_0_30, 2),
                    "31 - 60 Days": round(b_31_60, 2),
                    "61 - 90 Days": round(b_61_90, 2),
                    "Above 90 days": round(b_90_plus, 2),
                },
            }
    except Exception:
        pass

    # Sales Trend Analysis (daily, aligned by day offset so Current vs Compare overlay cleanly)
    cur_dates = pd.date_range(start_date, end_date, freq="D")
    cmp_dates = pd.date_range(cmp_start_date, cmp_end_date, freq="D")

    cur_daily_map = (
        cur_inv.groupby("invoice_date")["final_amount"].sum().to_dict()
        if not cur_inv.empty
        else {}
    )
    cmp_daily_map = (
        cmp_inv.groupby("invoice_date")["final_amount"].sum().to_dict()
        if not cmp_inv.empty
        else {}
    )
    trend_rows: list[dict[str, Any]] = []
    for idx_d, d_cur in enumerate(cur_dates):
        d_cur_str = d_cur.strftime("%Y-%m-%d")
        d_cmp_str = cmp_dates[idx_d].strftime("%Y-%m-%d") if idx_d < len(cmp_dates) else ""
        trend_rows.append(
            {
                "DayLabel": d_cur.strftime("%d %b"),
                "Date": d_cur_str,
                "Current Sales": round(float(cur_daily_map.get(d_cur_str, 0.0)), 2),
                "Compare Sales": round(float(cmp_daily_map.get(d_cmp_str, 0.0)), 2) if d_cmp_str else 0.0,
            }
        )
    trend_df = pd.DataFrame(trend_rows)

    # Sparkline series for Sales Analysis (daily sales & daily bills)
    cur_bills_map = (
        cur_inv.groupby("invoice_date")["invoice_key"].nunique().to_dict()
        if not cur_inv.empty
        else {}
    )
    spark_sales = [float(cur_daily_map.get(d.strftime("%Y-%m-%d"), 0.0)) for d in cur_dates[-10:]]
    spark_bills = [float(cur_bills_map.get(d.strftime("%Y-%m-%d"), 0)) for d in cur_dates[-10:]]

    # Sales by Customer Type (Segment)
    if not cur_inv.empty:
        tmp_seg = cur_inv.copy()
        tmp_seg["Customer Type"] = tmp_seg["customer_code"].map(c_type_map).fillna("Others")
        seg_df = (
            tmp_seg.groupby("Customer Type", as_index=False)["final_amount"]
            .sum()
            .sort_values("final_amount", ascending=False)
            .rename(columns={"final_amount": "Sales"})
        )
    else:
        seg_df = pd.DataFrame({"Customer Type": ["Others"], "Sales": [0.0]})

    # Recent Top Sales Invoices (including Items & Qty)
    if not cur_inv.empty:
        line_agg = (
            cur_lines.groupby("invoice_key", as_index=False).agg(Items=("product_code", "nunique"))
            if not cur_lines.empty
            else pd.DataFrame(columns=["invoice_key", "Items"])
        )
        qty_by_vouch: dict[str, float] = {}
        if not cur_mov.empty and "source_voucher" in cur_mov.columns:
            for v, q in zip(cur_mov["source_voucher"].astype(str).str.strip(), cur_mov["quantity_out"]):
                if v:
                    qty_by_vouch[v] = qty_by_vouch.get(v, 0.0) + float(q or 0.0)

        inv_top = cur_inv.sort_values(["invoice_date", "final_amount"], ascending=[False, False]).head(15).copy()
        if not line_agg.empty:
            inv_top = inv_top.merge(line_agg, on="invoice_key", how="left")
        else:
            inv_top["Items"] = 0
        inv_top["Items"] = pd.to_numeric(inv_top["Items"], errors="coerce").fillna(0).astype(int)
        # Match voucher part of invoice_key (e.g. '2026-12-28|INV-2' or 'INV-2')
        inv_top["Qty"] = inv_top["invoice_key"].astype(str).map(
            lambda ik: int(round(qty_by_vouch.get(ik, qty_by_vouch.get(ik.split("|")[-1].strip(), 0.0))))
        )
        recent_invoices_df = pd.DataFrame(
            {
                "Invoice No.": inv_top["invoice_key"].astype(str),
                "Date": inv_top["invoice_date"].astype(str),
                "Customer Name": inv_top["customer_code"].map(c_name_map).fillna(inv_top["customer_code"]),
                "Amount (₹)": inv_top["final_amount"].round(2),
                "Items": inv_top["Items"],
                "Qty": inv_top["Qty"],
            }
        )
    else:
        recent_invoices_df = pd.DataFrame(columns=["Invoice No.", "Date", "Customer Name", "Amount (₹)", "Items", "Qty"])

    return {
        "cur": cur_s,
        "cmp": cmp_s,
        "deltas": {
            "customers": _pct_delta(cur_s["customers"], cmp_s["customers"]),
            "sales": _pct_delta(cur_s["sales"], cmp_s["sales"]),
            "per_customer": _pct_delta(cur_s["per_customer"], cmp_s["per_customer"]),
            "per_bill": _pct_delta(cur_s["per_bill"], cmp_s["per_bill"]),
            "bills": _pct_delta(cur_s["bills"], cmp_s["bills"]),
            "avg_qty_bill": _pct_delta(cur_s["avg_qty_bill"], cmp_s["avg_qty_bill"]),
            "avg_items_bill": _pct_delta(cur_s["avg_items_bill"], cmp_s["avg_items_bill"]),
        },
        "customer_overview": {
            "active_customers": active_custs,
            "inactive_customers": inactive_custs,
            "new_customers": len(new_custs_df),
            "repeat_customers": repeat_custs,
            "avg_days_since": int(avg_days_since),
            "retention_pct": retention_pct,
        },
        "top_customers_df": top_customers_df,
        "os_info": os_info,
        "trend_df": trend_df,
        "spark_sales": spark_sales,
        "spark_bills": spark_bills,
        "seg_df": seg_df,
        "recent_invoices_df": recent_invoices_df,
        "new_customers_df": new_custs_df,
    }


def export_marg_classic_excel(data: dict[str, Any], *, start_date: str, end_date: str) -> bytes:
    """Export the Marg Classic Dashboard tables to Excel."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        summary_rows = [
            {"Metric": "Period", "Value": f"{start_date} to {end_date}"},
            {"Metric": "Total Customers", "Value": data["cur"]["customers"]},
            {"Metric": "Total Sales (INR)", "Value": data["cur"]["sales"]},
            {"Metric": "Per Customer Sale (INR)", "Value": data["cur"]["per_customer"]},
            {"Metric": "Per Bill Sale (INR)", "Value": data["cur"]["per_bill"]},
            {"Metric": "Total Bills", "Value": data["cur"]["bills"]},
            {"Metric": "Total Quantity", "Value": data["cur"]["total_qty"]},
            {"Metric": "Total O/S Amount (INR)", "Value": data["os_info"]["total_os"]},
            {"Metric": "Overdue O/S Amount (INR)", "Value": data["os_info"]["overdue_os"]},
        ]
        pd.DataFrame(summary_rows).to_excel(writer, sheet_name="Summary", index=False)
        data["top_customers_df"].to_excel(writer, sheet_name="Top Customers", index=False)
        data["recent_invoices_df"].to_excel(writer, sheet_name="Recent Invoices", index=False)
        data["new_customers_df"].to_excel(writer, sheet_name="New Customers", index=False)
    return buf.getvalue()
