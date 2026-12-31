"""Tests for Admin editing of customer details (area, phone, WhatsApp, and contact overrides)."""

from __future__ import annotations

import json

import pytest

from core.auth import create_first_admin, create_user
from core.database import (
    get_customer_override_details,
    init_db,
    load_customers,
    save_customer_profile_override,
)


def test_admin_can_edit_customer_details_and_non_admin_blocked(tmp_path) -> None:
    con = init_db(tmp_path / "cust_edit.sqlite")
    admin_id = int(
        create_first_admin(
            con,
            username="admin",
            display_name="Admin",
            password="Password123!",
            password_confirmation="Password123!",
        )
    )
    rep_id = int(
        create_user(
            con,
            username="rep1",
            display_name="Rep One",
            role="Sales Representative",
            password="Password123!",
            acting_user_id=admin_id,
        )
    )

    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, financial_year)
        VALUES ('snap_1', 's.zip', 'sha1', '2026-12-31T00:00:00', '2026-12-31', 'Validated', 'FY26-27')
        """
    )
    con.execute(
        """
        INSERT INTO customers (snapshot_key, code, customer_name, city, area, is_unmatched)
        VALUES ('snap_1', 'C101', 'Solonika Medical Store', 'OldCity', 'OldArea', 0)
        """
    )
    payload = {
        "code": "C101",
        "customer_name": "Solonika Medical Store",
        "city": "OldCity",
        "area": "OldArea",
        "total_sales": 50000.0,
        "invoice_count": 5,
    }
    con.execute(
        "INSERT INTO customer_metrics (snapshot_key, code, payload) VALUES ('snap_1', 'C101', ?)",
        (json.dumps(payload),),
    )
    con.commit()

    # Non-admin must be blocked
    with pytest.raises(PermissionError):
        save_customer_profile_override(
            con,
            snapshot_key="snap_1",
            customer_code="C101",
            area="UnauthorizedArea",
            acting_user_id=rep_id,
        )

    # Admin updates area, phone, WhatsApp, email, address, gstin, notes
    save_customer_profile_override(
        con,
        snapshot_key="snap_1",
        customer_code="C101",
        customer_name="Solonika Medical & Surgical",
        area="Diptipur Main Road",
        city="Bargarh",
        phone="9876543210",
        whatsapp_number="",
        email="solonika@example.com",
        address="Plot 12, Diptipur",
        gstin="21ABCDE1234F1Z5",
        notes="Prefers morning delivery",
        acting_user_id=admin_id,
    )

    df = load_customers(con, "snap_1")
    row = df[df["code"] == "C101"].iloc[0]
    assert row["customer_name"] == "Solonika Medical & Surgical"
    assert row["area"] == "Diptipur Main Road"
    assert row["city"] == "Bargarh"
    assert row["phone"] == "9876543210"
    assert row["whatsapp_number"] == "9876543210"
    assert row["email"] == "solonika@example.com"
    assert row["gstin"] == "21ABCDE1234F1Z5"

    # Verify customer_assignments also synced
    asgn = con.execute(
        "SELECT territory, whatsapp_number FROM customer_assignments WHERE customer_code='C101'"
    ).fetchone()
    assert asgn == ("Diptipur Main Road", "9876543210")

    ov = get_customer_override_details(con, "C101")
    assert ov["notes"] == "Prefers morning delivery"
