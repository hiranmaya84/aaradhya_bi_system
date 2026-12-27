"""Customer Profile export builder (PDF & Excel): ordering pattern, payment pattern & most ordered items."""

from __future__ import annotations

import io
import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from core.database import (
    infer_financial_year,
    load_customer_assignments,
    load_invoice_lines,
    load_invoices,
    load_product_master,
    load_snapshots,
)
from core.financial_reconciliation import (
    load_financial_customer_metrics,
    load_financial_reconciliation_runs,
)
from core.formatting import format_inr
from exports.pdf_export import build_report_pdf_bytes


def build_customer_profile_bundle(
    con: sqlite3.Connection | None,
    *,
    snapshot_key: str | None,
    customer_row: pd.Series | dict[str, Any],
    inv_df: pd.DataFrame | None = None,
    lines_df: pd.DataFrame | None = None,
    prods_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Assemble structured Customer Profile data (overview, ordering pattern, payment pattern, top items)."""
    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()

    if inv_df is None and con is not None and snapshot_key:
        inv_df = load_invoices(con, snapshot_key)
    if lines_df is None and con is not None and snapshot_key:
        lines_df = load_invoice_lines(con, snapshot_key)
    if prods_df is None and con is not None and snapshot_key:
        prods_df = load_product_master(con, snapshot_key)

    # Assignment / contact metadata
    rep_name = "-"
    territory = str(r.get("area") or r.get("city") or "-")
    wa_num = "-"
    if con is not None:
        try:
            asgn = load_customer_assignments(con)
            if not asgn.empty:
                m = asgn[asgn["customer_code"].astype(str).str.strip() == ccode]
                if not m.empty:
                    ar = m.iloc[0]
                    rep_name = str(ar.get("assigned_rep") or "-").strip() or "-"
                    territory = str(ar.get("territory") or territory).strip() or territory
                    wa_num = str(ar.get("whatsapp_number") or "-").strip() or "-"
        except Exception:
            pass

    # Ordering Pattern
    cinv = pd.DataFrame()
    if inv_df is not None and not inv_df.empty and "customer_code" in inv_df.columns:
        cinv = inv_df[inv_df["customer_code"].astype(str).str.strip() == ccode].copy()

    monthly_pattern = pd.DataFrame(columns=["Month", "Orders", "Sales (INR)", "Avg Order (INR)"])
    recent_invoices = pd.DataFrame(columns=["Invoice Date", "Invoice No", "Amount (INR)"])
    avg_gap_days: float | None = None
    preferred_day = "-"

    if not cinv.empty:
        cinv["_dt"] = pd.to_datetime(cinv["invoice_date"], errors="coerce")
        cinv["_amt"] = pd.to_numeric(cinv["final_amount"], errors="coerce").fillna(0.0)
        valid_dt = cinv.dropna(subset=["_dt"]).sort_values("_dt")
        if not valid_dt.empty:
            valid_dt["Month"] = valid_dt["_dt"].dt.to_period("M").astype(str)
            mgrp = (
                valid_dt.groupby("Month", as_index=False)
                .agg(Orders=("_amt", "count"), Sales=("_amt", "sum"))
                .sort_values("Month", ascending=False)
            )
            mgrp["Avg Order (INR)"] = (mgrp["Sales"] / mgrp["Orders"].clip(lower=1)).round(0).astype(int)
            mgrp["Sales (INR)"] = mgrp["Sales"].round(0).astype(int)
            monthly_pattern = mgrp[["Month", "Orders", "Sales (INR)", "Avg Order (INR)"]].head(12)

            uniq_dates = valid_dt["_dt"].dt.normalize().drop_duplicates().sort_values()
            if len(uniq_dates) >= 2:
                diffs = uniq_dates.diff().dropna().dt.days
                avg_gap_days = round(float(diffs.mean()), 1)
            preferred_day = str(valid_dt["_dt"].dt.day_name().mode().iloc[0])

            rec = valid_dt.sort_values("_dt", ascending=False).head(15)
            inv_no_col = "invoice_no" if "invoice_no" in rec.columns else ("invoice_key" if "invoice_key" in rec.columns else None)
            recent_invoices = pd.DataFrame(
                {
                    "Invoice Date": rec["_dt"].dt.strftime("%Y-%m-%d"),
                    "Invoice No": rec[inv_no_col].astype(str) if inv_no_col else "-",
                    "Amount (INR)": rec["_amt"].round(0).astype(int),
                }
            )

    # Payment Pattern (from Financial Reconciliation + Commitments)
    closing_bal = 0.0
    verified_overdue = 0.0
    risk_tier = "Unknown"
    b_0_30 = b_31_60 = b_61_90 = b_90_plus = 0.0
    open_bills = 0
    max_overdue_days = 0
    if con is not None:
        try:
            runs = load_financial_reconciliation_runs(con)
            if not runs.empty:
                rid = int(runs.iloc[0]["run_id"])
                fdf = load_financial_customer_metrics(con, rid)
                if not fdf.empty:
                    fm = fdf[fdf["account_code"].astype(str).str.strip().str.upper() == ccode.upper()]
                    if not fm.empty:
                        fr = fm.iloc[0]
                        closing_bal = float(fr.get("ledger_closing") or 0.0)
                        b_0_30 = float(fr.get("bucket_1_30") or 0.0)
                        b_31_60 = float(fr.get("bucket_31_60") or 0.0)
                        b_61_90 = float(fr.get("bucket_61_90") or 0.0)
                        b_90_plus = float(fr.get("bucket_90_plus") or 0.0)
                        verified_overdue = b_0_30 + b_31_60 + b_61_90 + b_90_plus
                        risk_tier = str(fr.get("risk_tier") or "Low")
                        open_bills = int(fr.get("open_bill_count") or fr.get("bill_count") or 0)
                        max_overdue_days = int(fr.get("max_overdue_days") or fr.get("oldest_overdue_days") or 0)
        except Exception:
            pass

    payment_pattern = pd.DataFrame(
        [
            {"Payment Metric": "Ledger Closing Balance", "Value": format_inr(closing_bal)},
            {"Payment Metric": "Verified Overdue Total", "Value": format_inr(verified_overdue)},
            {"Payment Metric": "Financial Risk Tier", "Value": risk_tier},
            {"Payment Metric": "Open Bills / Oldest Overdue", "Value": f"{open_bills} bills / {max_overdue_days} days"},
            {"Payment Metric": "Overdue 1-30 Days", "Value": format_inr(b_0_30)},
            {"Payment Metric": "Overdue 31-60 Days", "Value": format_inr(b_31_60)},
            {"Payment Metric": "Overdue 61-90 Days", "Value": format_inr(b_61_90)},
            {"Payment Metric": "Must Collect (>90 Days)", "Value": format_inr(b_90_plus)},
        ]
    )

    # Most Ordered Items
    top_items = pd.DataFrame(columns=["Product Code", "Product Name", "Category", "Brand", "Orders", "Qty", "Amount (INR)"])
    if lines_df is not None and not lines_df.empty and "customer_code" in lines_df.columns:
        clines = lines_df[lines_df["customer_code"].astype(str).str.strip() == ccode].copy()
        if not clines.empty:
            qty_col = "qty" if "qty" in clines.columns else ("quantity" if "quantity" in clines.columns else None)
            agg_spec: dict[str, tuple[str, str]] = {
                "Orders": ("invoice_key", "nunique") if "invoice_key" in clines.columns else ("product_code", "count"),
                "Amount": ("line_amount", "sum"),
            }
            if qty_col:
                clines[qty_col] = pd.to_numeric(clines[qty_col], errors="coerce").fillna(0.0)
                agg_spec["Qty"] = (qty_col, "sum")
            grp = (
                clines.groupby(["product_code", "product_name"], as_index=False)
                .agg(**agg_spec)
                .sort_values(["Orders", "Amount"], ascending=False)
                .head(20)
            )
            if prods_df is not None and not prods_df.empty and "code" in prods_df.columns:
                grp = grp.merge(
                    prods_df[["code", "category", "brand"]],
                    left_on="product_code",
                    right_on="code",
                    how="left",
                ).drop(columns=["code"])
            else:
                grp["category"] = "-"
                grp["brand"] = "-"
            top_items = pd.DataFrame(
                {
                    "Product Code": grp["product_code"].astype(str),
                    "Product Name": grp["product_name"].astype(str),
                    "Category": grp["category"].fillna("-").astype(str),
                    "Brand": grp["brand"].fillna("-").astype(str),
                    "Orders": grp["Orders"].astype(int),
                    "Qty": grp["Qty"].round(1) if "Qty" in grp.columns else grp["Orders"].astype(int),
                    "Amount (INR)": pd.to_numeric(grp["Amount"], errors="coerce").fillna(0.0).round(0).astype(int),
                }
            )

    summary_metrics = {
        "Customer": f"{cname} ({ccode})",
        "Area / Territory": f"{r.get('city') or '-'} / {territory}",
        "Assigned Representative": rep_name,
        "WhatsApp / Mobile": wa_num,
        "Segment & Lifecycle": f"{r.get('segment') or '-'} / {r.get('lifecycle_stage') or 'Active'}",
        "Behaviour Score & Growth": f"{int(r.get('behaviour_score') or 0)}/100 (Trend: {float(r.get('trend_pct') or 0.0):+.1f}%)",
        "Total Sales & Invoices": f"{format_inr(float(r.get('total_sales') or 0.0))} across {int(r.get('invoice_count') or 0)} invoices",
        "Avg Invoice & Breadth": f"{format_inr(float(r.get('avg_bill') or 0.0))} | {int(r.get('product_breadth') or 0)} SKUs",
        "Ordering Cadence": (
            f"Every ~{avg_gap_days} days (Preferred: {preferred_day}) | Last order: {r.get('last_purchase') or '-'} ({int(r.get('days_since') or 0)}d ago)"
            if avg_gap_days is not None
            else f"Preferred day: {preferred_day} | Last order: {r.get('last_purchase') or '-'} ({int(r.get('days_since') or 0)}d ago)"
        ),
        "Verified Overdue & Risk": f"{format_inr(verified_overdue)} ({risk_tier} risk | >90d: {format_inr(b_90_plus)})",
    }

    highlights = [
        f"Recommended Action: {r.get('recommended_actions') or 'Maintain regular beat follow-up'}",
        f"Top Ordered SKU: {top_items.iloc[0]['Product Name']} ({top_items.iloc[0]['Orders']} orders)" if not top_items.empty else "No SKU line items recorded in snapshot.",
    ]

    return {
        "title": f"Customer Profile — {cname} ({ccode})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": summary_metrics,
        "highlights": highlights,
        "tables": {
            "Ordering Pattern (Monthly)": monthly_pattern,
            "Payment & Ageing Pattern": payment_pattern,
            "Most Ordered Items (Top 20)": top_items,
            "Recent Invoices": recent_invoices,
        },
    }


def build_customer_profile_pdf(bundle: dict[str, Any]) -> bytes:
    """Render a Customer Profile bundle into a formatted A4 PDF."""
    return build_report_pdf_bytes(bundle, max_rows_per_table=30)


def build_customer_profile_excel(bundle: dict[str, Any]) -> bytes:
    """Render a Customer Profile bundle into a multi-sheet Excel workbook (.xlsx)."""
    buf = io.BytesIO()
    summary_df = pd.DataFrame(
        [{"Field": k, "Value": v} for k, v in (bundle.get("summary_metrics") or {}).items()]
    )
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        summary_df.to_excel(writer, sheet_name="Customer Overview", index=False)
        for sheet_title, df in (bundle.get("tables") or {}).items():
            safe_sheet = "".join(ch for ch in sheet_title if ch not in r"[]:*?/\\")[:31] or "Sheet"
            (df if df is not None else pd.DataFrame()).to_excel(writer, sheet_name=safe_sheet, index=False)
    return buf.getvalue()


def list_customer_financial_years(con: sqlite3.Connection | None, customer_code: str | None = None) -> list[str]:
    """Return ['All Time', ...] with all distinct Financial Years from snapshots and invoices."""
    fys: set[str] = set()
    if con is not None:
        try:
            snaps = load_snapshots(con)
            if not snaps.empty and "financial_year" in snaps.columns:
                for fy in snaps["financial_year"].dropna().astype(str).tolist():
                    if fy.strip():
                        fys.add(fy.strip())
        except Exception:
            pass
        try:
            q = "SELECT DISTINCT substr(invoice_date, 1, 7) FROM invoice_sales"
            params: tuple[Any, ...] = ()
            if customer_code:
                q += " WHERE customer_code = ?"
                params = (customer_code.strip(),)
            for (ym,) in con.execute(q, params).fetchall():
                fy = infer_financial_year(str(ym or ""))
                if fy:
                    fys.add(fy)
        except Exception:
            pass
    ordered = sorted(fys, reverse=True)
    return ["All Time"] + ordered


def _season_from_date(date_str: str) -> str:
    dt = pd.to_datetime(date_str, errors="coerce")
    if pd.isna(dt):
        return "Unknown"
    m = int(dt.month)
    if m in (11, 12, 1, 2):
        return "Winter (Nov-Feb)"
    if m in (3, 4, 5, 6):
        return "Summer (Mar-Jun)"
    return "Monsoon (Jul-Oct)"


def build_customer_fy_ledger_bundle(
    con: sqlite3.Connection,
    *,
    customer_row: pd.Series | dict[str, Any],
    financial_year: str = "All Time",
) -> dict[str, Any]:
    """Build Customer Ledger bundle (invoices, payments/adjustments, open bills) for a Financial Year or All Time."""
    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()
    fy_sel = str(financial_year or "All Time").strip()

    # 1. Invoices across all snapshots (deduplicated by invoice_key)
    try:
        inv_df = pd.read_sql_query(
            """SELECT invoice_key, invoice_date, final_amount, snapshot_key
               FROM invoice_sales
               WHERE customer_code = ?
               ORDER BY invoice_date DESC""",
            con,
            params=(ccode,),
        )
    except Exception:
        inv_df = pd.DataFrame(columns=["invoice_key", "invoice_date", "final_amount", "snapshot_key"])
    if not inv_df.empty:
        inv_df = inv_df.drop_duplicates(subset=["invoice_key"], keep="first").copy()
        inv_df["Financial Year"] = inv_df["invoice_date"].astype(str).map(infer_financial_year)
        if fy_sel != "All Time":
            inv_df = inv_df[inv_df["Financial Year"] == fy_sel].copy()

    # 2. Financial open items & adjustments from latest reconciliation run
    open_df = pd.DataFrame()
    adj_df = pd.DataFrame()
    fin_summary = {"Opening": 0.0, "Debits": 0.0, "Credits": 0.0, "Closing": 0.0, "Overdue": 0.0}
    try:
        runs = load_financial_reconciliation_runs(con)
        if not runs.empty:
            rid = int(runs.iloc[0]["run_id"])
            fdf = load_financial_customer_metrics(con, rid)
            if not fdf.empty:
                fm = fdf[fdf["account_code"].astype(str).str.strip().str.upper() == ccode.upper()]
                if not fm.empty:
                    fr = fm.iloc[0]
                    fin_summary = {
                        "Opening": float(fr.get("ledger_opening") or 0.0),
                        "Debits": float(fr.get("ledger_debits") or 0.0),
                        "Credits": float(fr.get("ledger_credits") or 0.0),
                        "Closing": float(fr.get("ledger_closing") or 0.0),
                        "Overdue": float(
                            float(fr.get("bucket_1_30") or 0.0)
                            + float(fr.get("bucket_31_60") or 0.0)
                            + float(fr.get("bucket_61_90") or 0.0)
                            + float(fr.get("bucket_90_plus") or 0.0)
                        ),
                    }
            open_df = pd.read_sql_query(
                """SELECT invoice_date, due_date, voucher, vcn, invtype, original_amount,
                          outstanding_balance, overdue_days, ageing_bucket
                   FROM financial_open_items
                   WHERE run_id = ? AND UPPER(TRIM(account_code)) = ?
                   ORDER BY overdue_days DESC, invoice_date DESC""",
                con,
                params=(rid, ccode.upper()),
            )
            if not open_df.empty and fy_sel != "All Time":
                open_df["_fy"] = open_df["invoice_date"].astype(str).map(infer_financial_year)
                open_df = open_df[open_df["_fy"] == fy_sel].drop(columns=["_fy"])

            adj_df = pd.read_sql_query(
                """SELECT tx_date, voucher, vcn, tx_type, classification, signed_amount,
                          allocated_amount, unallocated_amount
                   FROM financial_adjustments
                   WHERE run_id = ? AND UPPER(TRIM(account_code)) = ?
                   ORDER BY tx_date DESC""",
                con,
                params=(rid, ccode.upper()),
            )
            if not adj_df.empty and fy_sel != "All Time":
                adj_df["_fy"] = adj_df["tx_date"].astype(str).map(infer_financial_year)
                adj_df = adj_df[adj_df["_fy"] == fy_sel].drop(columns=["_fy"])
    except Exception:
        pass

    inv_out = pd.DataFrame(
        {
            "Date": inv_df["invoice_date"].astype(str),
            "FY": inv_df["Financial Year"].astype(str),
            "Invoice No": inv_df["invoice_key"].astype(str),
            "Amount (INR)": pd.to_numeric(inv_df["final_amount"], errors="coerce").fillna(0.0).round(2),
        }
    ) if not inv_df.empty else pd.DataFrame(columns=["Date", "FY", "Invoice No", "Amount (INR)"])

    tot_billed = float(inv_out["Amount (INR)"].sum()) if not inv_out.empty else 0.0
    summary_metrics = {
        "Customer": f"{cname} ({ccode})",
        "Financial Year Scope": fy_sel,
        "Invoices in Period": f"{len(inv_out)} invoices | Total Billed: {format_inr(tot_billed)}",
        "Latest Ledger Opening / Closing": f"{format_inr(fin_summary['Opening'])} / {format_inr(fin_summary['Closing'])}",
        "Latest Verified Overdue": format_inr(fin_summary["Overdue"]),
        "Open Bills / Adjustments": f"{len(open_df)} open bills | {len(adj_df)} ledger entries",
    }
    return {
        "header_title": "AARADHYA PHARMACEUTICALS - CUSTOMER LEDGER",
        "title": f"Customer Ledger ({fy_sel}) — {cname} ({ccode})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": summary_metrics,
        "tables": {
            "Invoices": inv_out,
            "Open Bills": open_df,
            "Payments & Ledger Adjustments": adj_df,
        },
    }


def build_customer_fy_products_companies_bundle(
    con: sqlite3.Connection,
    *,
    customer_row: pd.Series | dict[str, Any],
    financial_year: str = "All Time",
    archive_dir: Any = None,
) -> dict[str, Any]:
    """Build Customer's Ordered Products & Companies summary for a Financial Year or All Time."""
    from core.sales_calculations import load_product_company_map

    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()
    fy_sel = str(financial_year or "All Time").strip()

    try:
        lines_df = pd.read_sql_query(
            """SELECT invoice_key, invoice_date, product_code, product_name, line_amount
               FROM invoice_lines
               WHERE customer_code = ?""",
            con,
            params=(ccode,),
        )
    except Exception:
        lines_df = pd.DataFrame(columns=["invoice_key", "invoice_date", "product_code", "product_name", "line_amount"])
    if not lines_df.empty:
        lines_df = lines_df.drop_duplicates(subset=["invoice_key", "product_code"], keep="first").copy()
        lines_df["FY"] = lines_df["invoice_date"].astype(str).map(infer_financial_year)
        if fy_sel != "All Time":
            lines_df = lines_df[lines_df["FY"] == fy_sel].copy()

    prod_comp_map = load_product_company_map(con, archive_dir=archive_dir)
    if lines_df.empty:
        prod_summary = pd.DataFrame(columns=["Product Code", "Product Name", "Company", "FY", "Orders", "Amount (INR)"])
        comp_summary = pd.DataFrame(columns=["Company", "Products", "Orders", "Amount (INR)", "Share %"])
    else:
        lines_df["_amt"] = pd.to_numeric(lines_df["line_amount"], errors="coerce").fillna(0.0)
        lines_df["Company"] = [
            prod_comp_map.get(str(pc or "").strip().upper(), ("", "Unassigned"))[1] or "Unassigned"
            for pc in lines_df["product_code"]
        ]
        prod_summary = (
            lines_df.groupby(["product_code", "product_name", "Company", "FY"], as_index=False)
            .agg(Orders=("invoice_key", "nunique"), Amount=("_amt", "sum"))
            .sort_values(["Amount", "Orders"], ascending=False)
        )
        prod_summary = prod_summary.rename(
            columns={"product_code": "Product Code", "product_name": "Product Name"}
        )
        prod_summary["Amount (INR)"] = prod_summary["Amount"].round(2)
        prod_summary = prod_summary[["Product Code", "Product Name", "Company", "FY", "Orders", "Amount (INR)"]]

        comp_summary = (
            lines_df.groupby("Company", as_index=False)
            .agg(
                Products=("product_code", "nunique"),
                Orders=("invoice_key", "nunique"),
                Amount=("_amt", "sum"),
            )
            .sort_values("Amount", ascending=False)
        )
        tot_amt = float(comp_summary["Amount"].sum()) or 1.0
        comp_summary["Amount (INR)"] = comp_summary["Amount"].round(2)
        comp_summary["Share %"] = ((comp_summary["Amount"] / tot_amt) * 100.0).round(1)
        comp_summary = comp_summary[["Company", "Products", "Orders", "Amount (INR)", "Share %"]]

    tot_spend = float(comp_summary["Amount (INR)"].sum()) if not comp_summary.empty else 0.0
    summary_metrics = {
        "Customer": f"{cname} ({ccode})",
        "Financial Year Scope": fy_sel,
        "Total Ordered Amount": format_inr(tot_spend),
        "Distinct Companies": f"{len(comp_summary)}",
        "Distinct Products": f"{prod_summary['Product Code'].nunique() if not prod_summary.empty else 0}",
    }
    return {
        "header_title": "AARADHYA PHARMACEUTICALS - ORDERED PRODUCTS & COMPANIES",
        "title": f"Ordered Products & Companies ({fy_sel}) — {cname} ({ccode})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": summary_metrics,
        "tables": {
            "Companies Summary": comp_summary,
            "Ordered Products List": prod_summary,
        },
    }


def build_area_seasonal_popular_products_bundle(
    con: sqlite3.Connection,
    *,
    customer_row: pd.Series | dict[str, Any],
    cust_df: pd.DataFrame,
    financial_year: str = "All Time",
    archive_dir: Any = None,
) -> dict[str, Any]:
    """Build Area-wise Season-wise Popular Products bundle for the selected customer's area."""
    from core.sales_calculations import load_product_company_map

    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()
    target_area = str(r.get("area") or r.get("city") or "").strip()
    fy_sel = str(financial_year or "All Time").strip()

    area_codes: list[str] = [ccode]
    if cust_df is not None and not cust_df.empty and target_area:
        t_low = target_area.lower()
        mask = (
            cust_df.get("area", pd.Series(dtype=str)).fillna("").astype(str).str.strip().str.lower().eq(t_low)
            | cust_df.get("city", pd.Series(dtype=str)).fillna("").astype(str).str.strip().str.lower().eq(t_low)
        )
        matched = cust_df.loc[mask, "code"].dropna().astype(str).str.strip().tolist()
        if matched:
            area_codes = sorted(set(matched))

    placeholders = ",".join("?" for _ in area_codes)
    try:
        lines_df = pd.read_sql_query(
            f"""SELECT customer_code, invoice_key, invoice_date, product_code, product_name, line_amount
                FROM invoice_lines
                WHERE customer_code IN ({placeholders})""",
            con,
            params=tuple(area_codes),
        )
    except Exception:
        lines_df = pd.DataFrame(columns=["customer_code", "invoice_key", "invoice_date", "product_code", "product_name", "line_amount"])
    if not lines_df.empty:
        lines_df = lines_df.drop_duplicates(subset=["invoice_key", "product_code"], keep="first").copy()
        lines_df["FY"] = lines_df["invoice_date"].astype(str).map(infer_financial_year)
        if fy_sel != "All Time":
            lines_df = lines_df[lines_df["FY"] == fy_sel].copy()

    prod_comp_map = load_product_company_map(con, archive_dir=archive_dir)
    tables: dict[str, pd.DataFrame] = {}
    seasons_order = ["Winter (Nov-Feb)", "Summer (Mar-Jun)", "Monsoon (Jul-Oct)"]

    if lines_df.empty:
        for s_lbl in seasons_order:
            tables[s_lbl] = pd.DataFrame(columns=["Product Code", "Product Name", "Company", "Buying Stores", "Orders", "Amount (INR)"])
    else:
        lines_df["_amt"] = pd.to_numeric(lines_df["line_amount"], errors="coerce").fillna(0.0)
        lines_df["Season"] = lines_df["invoice_date"].astype(str).map(_season_from_date)
        lines_df["Company"] = [
            prod_comp_map.get(str(pc or "").strip().upper(), ("", "Unassigned"))[1] or "Unassigned"
            for pc in lines_df["product_code"]
        ]
        for s_lbl in seasons_order:
            sub = lines_df[lines_df["Season"] == s_lbl]
            if sub.empty:
                tables[s_lbl] = pd.DataFrame(columns=["Product Code", "Product Name", "Company", "Buying Stores", "Orders", "Amount (INR)"])
                continue
            grp = (
                sub.groupby(["product_code", "product_name", "Company"], as_index=False)
                .agg(
                    **{
                        "Buying Stores": ("customer_code", "nunique"),
                        "Orders": ("invoice_key", "nunique"),
                        "Amount": ("_amt", "sum"),
                    }
                )
                .sort_values(["Buying Stores", "Orders", "Amount"], ascending=False)
                .head(20)
            )
            grp["Amount (INR)"] = grp["Amount"].round(2)
            grp = grp.rename(columns={"product_code": "Product Code", "product_name": "Product Name"})
            tables[s_lbl] = grp[["Product Code", "Product Name", "Company", "Buying Stores", "Orders", "Amount (INR)"]]

    summary_metrics = {
        "Customer": f"{cname} ({ccode})",
        "Area / City": target_area or "General",
        "Stores in Area": f"{len(area_codes)} stores",
        "Financial Year Scope": fy_sel,
        "Seasons Covered": "Winter (Nov-Feb) | Summer (Mar-Jun) | Monsoon (Jul-Oct)",
    }
    return {
        "header_title": "AARADHYA PHARMACEUTICALS - AREA SEASONAL POPULAR PRODUCTS",
        "title": f"Area Popular Products Season-Wise ({target_area or 'General'} · {fy_sel})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": summary_metrics,
        "tables": tables,
    }
