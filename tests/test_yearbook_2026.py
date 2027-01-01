"""Tests for Aaradhya Pharmaceuticals Yearbook 2026."""

from __future__ import annotations

import io
import zipfile

import pandas as pd

from core.auth import create_first_admin, create_user, set_mr_assignments
from core.database import init_db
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


def test_yearbook_2026_all_roles_and_customer_privacy_scope(tmp_path) -> None:
    con = init_db(tmp_path / "yb2026.sqlite")
    admin_id = int(
        create_first_admin(
            con,
            username="admin",
            display_name="Hiranmaya",
            password="Password123!",
            password_confirmation="Password123!",
        )
    )
    rep_id = int(
        create_user(
            con,
            username="rahul",
            display_name="Rahul Rep",
            role="Sales Representative",
            password="Password123!",
            acting_user_id=admin_id,
        )
    )
    mr_id = int(
        create_user(
            con,
            username="tapas",
            display_name="Tapas MR",
            role="MR",
            password="Password123!",
            acting_user_id=admin_id,
        )
    )
    set_mr_assignments(con, user_id=mr_id, assignments=[("Livin Formulations", "")], acting_user_id=admin_id)

    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, financial_year)
        VALUES ('snap_26', 'yb26.zip', 'sha26', '2026-12-28T00:00:00', '2026-12-28', 'Validated', 'FY26-27')
        """
    )
    # Pre-2026 baseline + 2026 new company, new area, new customer
    pd.DataFrame(
        [
            {"snapshot_key": "snap_26", "invoice_key": "INV-25-1", "customer_code": "C101", "invoice_date": "2025-11-10", "final_amount": 10000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-1", "customer_code": "C101", "invoice_date": "2026-04-15", "final_amount": 25000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-2", "customer_code": "C102", "invoice_date": "2026-08-20", "final_amount": 18000.0},
        ]
    ).to_sql("invoice_sales", con, if_exists="replace", index=False)
    pd.DataFrame(
        [
            {"snapshot_key": "snap_26", "invoice_key": "INV-25-1", "customer_code": "C101", "invoice_date": "2025-11-10", "product_code": "P1", "product_name": "OLD MED", "line_amount": 10000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-1", "customer_code": "C101", "invoice_date": "2026-04-15", "product_code": "P2", "product_name": "LIVINAC P TAB", "line_amount": 25000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-1", "customer_code": "C101", "invoice_date": "2026-04-15", "product_code": "GIFT1", "product_name": "PROMO GIFT PEN", "line_amount": 0.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-2", "customer_code": "C102", "invoice_date": "2026-08-20", "product_code": "P2", "product_name": "LIVINAC P TAB", "line_amount": 18000.0},
        ]
    ).to_sql("invoice_lines", con, if_exists="replace", index=False)
    pd.DataFrame(
        [
            {"code": "P1", "name": "OLD MED", "manufacturer": "Old Pharma", "brand": "Old Pharma"},
            {"code": "P2", "name": "LIVINAC P TAB", "manufacturer": "Livin Formulations", "brand": "Livin Formulations"},
        ]
    ).to_sql("products", con, if_exists="replace", index=False)

    con.execute(
        "INSERT INTO customer_assignments (customer_code, assigned_rep, updated_at) VALUES ('C101', 'rahul', '2026-01-01')"
    )
    con.execute(
        """
        INSERT INTO field_visits (visit_date, representative, customer_code, customer_name, purpose, status, outcome, order_value, notes, created_at)
        VALUES ('2026-05-01', 'rahul', 'C101', 'Solonika Medical Store', 'Order', 'Completed', 'Order Booked', 12000.0, '', '2026-05-01')
        """
    )
    con.execute(
        """
        INSERT INTO field_receipts (customer_code, customer_name, associate_name, collected_date, payment_mode, amount, created_at)
        VALUES ('C101', 'Solonika Medical Store', 'rahul', '2026-05-10', 'UPI', 15000.0, '2026-05-10')
        """
    )
    con.commit()

    cust_df = pd.DataFrame(
        [
            {"code": "C101", "customer_name": "Solonika Medical Store", "area": "Diptipur", "city": "Diptipur"},
            {"code": "C102", "customer_name": "Padampur Care", "area": "Padampur", "city": "Padampur"},
        ]
    )

    milestones = compute_aaradhya_2026_milestones(con, cust_df, year="2026")
    assert milestones["org_kpis"]["total_sales"] == 43000.0
    assert "Livin Formulations" in milestones["companies_added_df"]["Company Added"].tolist()
    assert "Padampur" in milestones["new_areas_df"]["New Area Explored"].tolist()
    assert "Padampur Care" in milestones["new_associations_df"]["Partner / Entity Name"].tolist()

    # 1. Whole Company Yearbook
    org_yb = build_company_yearbook_2026(milestones)
    assert export_yearbook_2026_pdf(org_yb).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(export_yearbook_2026_excel(org_yb))) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    # 2. Customer Yearbook — must NOT contain Aaradhya internal total revenue or removed sections
    cust_yb = build_customer_yearbook_2026(milestones, customer_row=cust_df.iloc[0], con=con)
    assert "Aaradhya 2026 Total Revenue" not in cust_yb["summary_metrics"]
    assert "Total Amount Paid (Payment Receipt)" not in cust_yb["summary_metrics"]
    assert "Aaradhya 2026 — Companies Added" not in cust_yb["summary_metrics"]
    assert "Aaradhya 2026 — New Areas Explored" not in cust_yb["summary_metrics"]
    assert "Aaradhya 2026 — New Associations" not in cust_yb["summary_metrics"]
    assert "Aaradhya Pharmaceuticals — Companies Added (2026)" not in cust_yb["tables"]
    assert "Aaradhya Pharmaceuticals — New Areas Explored (2026)" not in cust_yb["tables"]
    assert "Aaradhya Pharmaceuticals — New Associations (2026)" not in cust_yb["tables"]

    assert cust_yb["summary_metrics"]["Association with Aaradhya Pharmaceuticals From"] == "2025-11-10"
    assert "35,000" in cust_yb["summary_metrics"]["Total Purchased from Aaradhya Pharmaceuticals"]
    assert "LIVINAC P TAB" in cust_yb["summary_metrics"]["Product in Almost Every Order"]
    assert "PROMO GIFT PEN" in cust_yb["summary_metrics"]["Gifts Received (Count & Names)"]
    assert "Top 10 Products Ordered in 2026" not in cust_yb["tables"]
    assert "Items Most Sold This Year (Top 10)" not in cust_yb["tables"]
    assert "Items Most Sold by Aaradhya Pharmaceuticals (All Parties)" in cust_yb["tables"]
    most_sold = cust_yb["tables"]["Items Most Sold by Aaradhya Pharmaceuticals (All Parties)"]
    assert not most_sold.empty
    assert most_sold.iloc[0]["Product Name"] == "LIVINAC P TAB"
    assert int(most_sold.iloc[0]["Parties Served"]) == 2
    assert int(most_sold.iloc[0]["Count Sold"]) == 2
    comp_keys = [k for k in cust_yb["tables"] if k.startswith("Total Companies Available at Aaradhya Pharmaceuticals")]
    assert len(comp_keys) == 1
    assert "Company (1)" in cust_yb["tables"][comp_keys[0]].columns
    assert "Company (4)" in cust_yb["tables"][comp_keys[0]].columns
    assert export_yearbook_2026_pdf(cust_yb).startswith(b"%PDF")

    # Verify Cash Bills (mdis.csv TYPE='S', CASH > 0) are included in Monthly Ordering Journey & Purchase Totals
    import hashlib

    arch_dir = tmp_path / "snapshots"
    arch_dir.mkdir(parents=True, exist_ok=True)
    zpath = arch_dir / "yb26.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("mdis.csv", "TYPE,CODEP,VOUCHER,DATE,CASH\nS,C101,C-99,2026-06-15,5000\n")
    sha_z = hashlib.sha256(zpath.read_bytes()).hexdigest()
    con.execute("UPDATE snapshots SET sha256 = ? WHERE snapshot_key = 'snap_26'", (sha_z,))
    con.commit()

    milestones_cash = compute_aaradhya_2026_milestones(con, cust_df, archive_dir=arch_dir, year="2026")
    cust_yb_cash = build_customer_yearbook_2026(milestones_cash, customer_row=cust_df.iloc[0], con=con)
    assert "40,000" in cust_yb_cash["summary_metrics"]["Total Purchased from Aaradhya Pharmaceuticals"]
    monthly_tbl = cust_yb_cash["tables"]["Your 2026 Monthly Ordering Journey"]
    june_row = monthly_tbl[monthly_tbl["Month"] == "2026-06"]
    assert not june_row.empty
    assert float(june_row.iloc[0]["Order Value (INR)"]) == 5000.0
    assert float(june_row.iloc[0]["Cash Bills (INR)"]) == 5000.0

    # Verify inventory_movements quantity_out is summed for Items Most Sold (instead of invoice line count)
    con.executemany(
        """
        INSERT INTO inventory_movements (
            snapshot_key, movement_date, product_code, batch_number, movement_type,
            source_voucher, quantity_in, quantity_out, signed_quantity, unit,
            customer_code, supplier_code, confidence, source_key
        ) VALUES (?, ?, ?, '', 'Sale', ?, 0, ?, ?, 'PCS', ?, NULL, 'Validated', ?)
        """,
        [
            ("snap_26", "2026-04-15", "P2", "V1", 400.0, -400.0, "C101", "S|C101|V1|P2|1"),
            ("snap_26", "2026-08-20", "P2", "V2", 350.0, -350.0, "C102", "S|C102|V2|P2|2"),
        ],
    )
    con.commit()
    milestones_qty = compute_aaradhya_2026_milestones(con, cust_df, archive_dir=arch_dir, year="2026")
    cust_yb_qty = build_customer_yearbook_2026(milestones_qty, customer_row=cust_df.iloc[0], con=con)
    ms_qty = cust_yb_qty["tables"]["Items Most Sold by Aaradhya Pharmaceuticals (All Parties)"]
    assert int(ms_qty.iloc[0]["Count Sold"]) == 750

    # Verify section filtering excludes raw tables while preserving chart rendering in PDF
    filtered_yb = filter_yearbook_bundle_sections(
        cust_yb_qty,
        include_tables=[k for k in cust_yb_qty["tables"] if k.startswith("Total Companies Available")],
        include_charts=True,
    )
    assert "Your 2026 Monthly Ordering Journey" not in filtered_yb["tables"]
    assert "Items Most Sold by Aaradhya Pharmaceuticals (All Parties)" not in filtered_yb["tables"]
    assert export_yearbook_2026_pdf(filtered_yb).startswith(b"%PDF")

    # 3. Manager & Associate Yearbooks
    mgr_yb = build_associate_or_manager_yearbook_2026(
        con, milestones, user_row={"user_id": admin_id, "username": "admin", "display_name": "Hiranmaya", "role": "Administrator"}
    )
    assert "Aaradhya 2026 Total Revenue" in mgr_yb["summary_metrics"]
    assert export_yearbook_2026_pdf(mgr_yb).startswith(b"%PDF")

    rep_yb = build_associate_or_manager_yearbook_2026(
        con, milestones, user_row={"user_id": rep_id, "username": "rahul", "display_name": "Rahul Rep", "role": "Sales Representative"}
    )
    assert "25,000" in rep_yb["summary_metrics"]["2026 Sales Delivered"]
    assert export_yearbook_2026_pdf(rep_yb).startswith(b"%PDF")

    # 4. MR Yearbook
    mr_yb = build_mr_yearbook_2026(
        con, milestones, user_row={"user_id": mr_id, "username": "tapas", "display_name": "Tapas MR", "role": "MR"}
    )
    assert "Livin Formulations" in mr_yb["summary_metrics"]["Assigned Companies"]
    assert "43,000" in mr_yb["summary_metrics"]["2026 Company Sale Value"]
    assert export_yearbook_2026_pdf(mr_yb).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(export_yearbook_2026_excel(mr_yb))) as zf:
        assert "xl/workbook.xml" in zf.namelist()
