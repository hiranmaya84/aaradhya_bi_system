"""Tests for Christmas-to-New-Year Carnival Event customer-specific offers & PDF export."""

from __future__ import annotations

import pandas as pd

from core.carnival_event import (
    CARNIVAL_GIFT_URL,
    build_carnival_offer_pdf,
    build_customer_carnival_offers,
    run_carnival_event_one_click,
)
from core.database import init_db


def test_carnival_offers_respect_10pct_profit_floor_and_export_pdf(tmp_path) -> None:
    con = init_db(tmp_path / "carnival.sqlite")
    cust_row = {
        "code": "C101",
        "customer_name": "Solonika Medical Store",
        "area": "Diptipur",
        "segment": "Growth customer",
    }
    lines_df = pd.DataFrame(
        [
            # Real invoice_lines has no qty column; line_amount=1000 is total for multiple units, while unit rate_ptr=100
            {"customer_code": "C101", "invoice_key": "I1", "product_code": "P1", "product_name": "FAST MED A", "line_amount": 1000.0},
            {"customer_code": "C101", "invoice_key": "I2", "product_code": "P2", "product_name": "LOW MARGIN B", "line_amount": 1000.0},
        ]
    )
    catalog_df = pd.DataFrame(
        [
            {"product_code": "P1", "product_name": "FAST MED A", "company": "CIPLA", "rate_ptr": 100.0, "prate": 80.0, "balance_qty": 200.0},
            {"product_code": "P2", "product_name": "LOW MARGIN B", "company": "CIPLA", "rate_ptr": 100.0, "prate": 90.0, "balance_qty": 150.0},
            # High-stock P3 (not fast-moving): ptr = 100, prate = 75 -> 10% off = 90 -> profit = (90-75)/75 = 20% >= 10% (ELIGIBLE)
            {"product_code": "P3", "product_name": "HIGH STOCK C", "company": "SUN", "rate_ptr": 100.0, "prate": 75.0, "balance_qty": 500.0},
            # High-stock P4: ptr = 100, prate = 85 -> 10% off = 90 -> profit = 5.88% < 10% (BLOCKED)
            {"product_code": "P4", "product_name": "TIGHT STOCK D", "company": "SUN", "rate_ptr": 100.0, "prate": 85.0, "balance_qty": 900.0},
        ]
    )

    bundle = build_customer_carnival_offers(
        con,
        snapshot_key="snap1",
        customer_row=cust_row,
        inv_df=pd.DataFrame(),
        lines_df=lines_df,
        catalog_df=catalog_df,
        respect_protected_brands=True,
    )

    fast_df = bundle["tables"]["Fast-Moving Items (5% Off)"]
    high_df = bundle["tables"]["High-Stock Push Items (10% Off)"]

    assert fast_df["Product Name"].tolist() == ["FAST MED A"]
    assert list(fast_df.columns) == [
        "Product Name",
        "Company",
        "Available Stock",
        "Sale Price (INR)",
        "Discount %",
        "Carnival Price (INR)",
    ]
    assert float(fast_df.iloc[0]["Available Stock"]) == 200.0
    assert float(fast_df.iloc[0]["Carnival Price (INR)"]) == 95.0

    assert high_df["Product Name"].tolist() == ["HIGH STOCK C"]
    assert list(high_df.columns) == [
        "Product Name",
        "Company",
        "Stock Qty",
        "Sale Price (INR)",
        "Discount %",
        "Carnival Price (INR)",
    ]
    assert float(high_df.iloc[0]["Carnival Price (INR)"]) == 90.0

    assert CARNIVAL_GIFT_URL in bundle["whatsapp_message"]
    assert "30,000" in bundle["whatsapp_message"]
    assert "3,000" in bundle["whatsapp_message"]

    pdf_bytes = build_carnival_offer_pdf(bundle)
    assert pdf_bytes.startswith(b"%PDF")


def test_carnival_one_click_launch_creates_tasks_and_queues_whatsapp(tmp_path) -> None:
    con = init_db(tmp_path / "carnival_1c.sqlite")
    con.execute(
        "INSERT INTO customer_assignments(customer_code, assigned_rep, territory, whatsapp_number, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("C101", "Tushar", "Diptipur", "9876543210", "2026-12-24"),
    )
    con.execute(
        "INSERT INTO product_commercial_catalog(snapshot_key, product_code, product_name, packing, unit, mrp, rate_ptr, prate, gcode, balance_qty) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("snap1", "P3", "HIGH STOCK C", "1x10", "TAB", 120.0, 100.0, 75.0, "SUN", 500.0),
    )
    con.commit()

    cust_df = pd.DataFrame(
        [{"code": "C101", "customer_name": "Solonika Medical Store", "area": "Diptipur", "segment": "Growth customer"}]
    )
    res = run_carnival_event_one_click(
        con,
        snapshot_key="snap1",
        cust_df=cust_df,
        dispatch_whatsapp=True,
        create_rep_tasks=True,
        respect_protected_brands=False,
        actor="admin1",
    )
    assert res["customers_matched"] == 1
    assert res["tasks_created"] == 1
    assert res["whatsapp_queued"] == 1
    assert not res["summary_df"].empty
