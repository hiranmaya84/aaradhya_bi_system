"""Tests for Customer Profile PDF & Excel export (ordering pattern, payment pattern, most ordered items)."""

from __future__ import annotations

import io
import zipfile

import pandas as pd

from core.database import init_db
from exports.customer_profile_export import (
    build_customer_profile_bundle,
    build_customer_profile_excel,
    build_customer_profile_pdf,
)


def test_customer_profile_pdf_and_excel_export(tmp_path) -> None:
    con = init_db(tmp_path / "cust_prof.sqlite")
    cust_row = {
        "code": "C101",
        "customer_name": "Solonika Medical Store",
        "city": "Diptipur",
        "area": "Diptipur",
        "segment": "Growth customer",
        "lifecycle_stage": "Growing",
        "behaviour_score": 82,
        "trend_pct": 14.5,
        "total_sales": 125000.0,
        "invoice_count": 6,
        "avg_bill": 20833.0,
        "product_breadth": 12,
        "last_purchase": "2026-12-15",
        "days_since": 8,
        "recommended_actions": "Offer 10+2 scheme",
    }
    inv_df = pd.DataFrame(
        [
            {"customer_code": "C101", "invoice_date": "2026-11-10", "invoice_no": "INV-1", "final_amount": 40000.0},
            {"customer_code": "C101", "invoice_date": "2026-11-25", "invoice_no": "INV-2", "final_amount": 35000.0},
            {"customer_code": "C101", "invoice_date": "2026-12-15", "invoice_no": "INV-3", "final_amount": 50000.0},
        ]
    )
    lines_df = pd.DataFrame(
        [
            {"customer_code": "C101", "invoice_key": "INV-1", "product_code": "P1", "product_name": "LIVINAC P TAB", "qty": 20, "line_amount": 15000.0},
            {"customer_code": "C101", "invoice_key": "INV-2", "product_code": "P1", "product_name": "LIVINAC P TAB", "qty": 30, "line_amount": 22500.0},
            {"customer_code": "C101", "invoice_key": "INV-3", "product_code": "P2", "product_name": "PAN-D CAP", "qty": 10, "line_amount": 8000.0},
        ]
    )
    prods_df = pd.DataFrame(
        [
            {"code": "P1", "category": "Tablets", "brand": "Livin"},
            {"code": "P2", "category": "Capsules", "brand": "Alkem"},
        ]
    )

    bundle = build_customer_profile_bundle(
        con,
        snapshot_key="snap1",
        customer_row=cust_row,
        inv_df=inv_df,
        lines_df=lines_df,
        prods_df=prods_df,
    )
    assert "Ordering Cadence" in bundle["summary_metrics"]
    assert "Every ~" in bundle["summary_metrics"]["Ordering Cadence"]
    assert not bundle["tables"]["Ordering Pattern (Monthly)"].empty
    assert not bundle["tables"]["Payment & Ageing Pattern"].empty
    top_items = bundle["tables"]["Most Ordered Items (Top 20)"]
    assert top_items.iloc[0]["Product Name"] == "LIVINAC P TAB"
    assert int(top_items.iloc[0]["Orders"]) == 2

    pdf_bytes = build_customer_profile_pdf(bundle)
    assert pdf_bytes.startswith(b"%PDF")

    xlsx_bytes = build_customer_profile_excel(bundle)
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        assert "xl/workbook.xml" in zf.namelist()
