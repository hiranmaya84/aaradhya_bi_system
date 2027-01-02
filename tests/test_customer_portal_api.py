"""Tests for customer-centric B2B mobile app backend APIs."""

from __future__ import annotations

import pandas as pd

from core.customer_portal_api import (
    authenticate_customer,
    get_customer_catalog_payload,
    get_customer_dashboard_payload,
    get_customer_ledger_payload,
    get_customer_orders_payload,
    place_customer_order,
    validate_customer_token,
)
from core.database import init_db


def test_customer_portal_auth_catalog_order_ledger(tmp_path) -> None:
    con = init_db(tmp_path / "cust_portal.sqlite")
    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, financial_year)
        VALUES ('snap_1', 's.zip', 'sha1', '2027-01-02T00:00:00', '2027-01-02', 'Validated', 'FY26-27')
        """
    )
    con.execute(
        """
        INSERT INTO customer_metrics (snapshot_key, payload)
        VALUES ('snap_1', '{"customer_code": "C101", "customer_name": "LifeCare Chemist", "area": "Padampur", "phone": "9876543210", "credit_limit": 250000}')
        """
    )
    con.execute(
        """
        INSERT INTO product_commercial_catalog (
            snapshot_key, product_code, product_name, packing, unit, mrp, rate_ptr, prate,
            deal_qty, free_qty, half_scheme, gcode, balance_qty, free_balance_qty
        ) VALUES (
            'snap_1', 'P1', 'Calpol 650+ Tablet', '15 Tabs / Strip', 'Strip', 38.50, 26.80, 22.00,
            10, 2, 0, 'GSK Pharma', 150.0, 20.0
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS product_compositions (
            product_code TEXT PRIMARY KEY,
            composition TEXT
        )
        """
    )
    con.execute(
        "INSERT INTO product_compositions (product_code, composition) VALUES ('P1', 'Paracetamol - 500 mg + Caffeine - 65 mg')"
    )
    con.commit()

    auth = authenticate_customer(con, identifier="9876543210", passcode="3210")
    assert auth is not None
    assert auth["customer"]["customer_code"] == "C101"
    token = auth["token"]
    validated = validate_customer_token(con, token)
    assert validated is not None
    assert validated["customer_name"] == "LifeCare Chemist"

    catalog = get_customer_catalog_payload(con, query="Calpol")
    assert len(catalog) == 1
    assert catalog[0]["scheme_label"] == "10+2"
    assert catalog[0]["composition"] == "Paracetamol - 500 mg + Caffeine - 65 mg"
    assert catalog[0]["stock_status"] == "In Stock"

    order = place_customer_order(
        con,
        customer_code="C101",
        customer_name="LifeCare Chemist",
        delivery_mode="Express",
        payment_mode="Credit",
        items=[{"product_code": "P1", "product_name": "Calpol 650+ Tablet", "qty": 10, "free_qty": 2, "ptr": 26.80, "gst_pct": 12.0}],
    )
    assert order["status"] == "Pending"
    assert order["amount"] == 300.16

    orders = get_customer_orders_payload(con, customer_code="C101")
    assert len(orders) >= 1
    assert orders[0]["id"] == order["id"]

    dash = get_customer_dashboard_payload(con, customer=auth["customer"])
    assert dash["kpis"]["active_orders"] >= 1
    assert dash["hot_scheme"]["product_code"] == "P1"

    ledger = get_customer_ledger_payload(con, customer_code="C101")
    assert "total_payable" in ledger
    assert "bills" in ledger
