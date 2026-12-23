"""Customer Profile export builder (PDF & Excel): ordering pattern, payment pattern & most ordered items."""

from __future__ import annotations

import io
import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from core.database import (
    load_customer_assignments,
    load_invoice_lines,
    load_invoices,
    load_product_master,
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
