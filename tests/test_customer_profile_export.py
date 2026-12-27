"""Tests for Customer Profile PDF & Excel export (ordering pattern, payment pattern, most ordered items)."""

from __future__ import annotations

import io
import zipfile

import pandas as pd

from core.database import init_db
from exports.customer_profile_export import (
    build_area_seasonal_popular_products_bundle,
    build_customer_fy_ledger_bundle,
    build_customer_fy_products_companies_bundle,
    build_customer_profile_bundle,
    build_customer_profile_excel,
    build_customer_profile_pdf,
    list_customer_financial_years,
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


def test_customer_fy_ledger_products_companies_and_area_seasonal_exports(tmp_path) -> None:
    con = init_db(tmp_path / "cust_fy.sqlite")
    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, financial_year)
        VALUES
          ('snap_25', 'fy25.zip', 'sha25', '2025-12-31T00:00:00', '2025-12-31', 'FY25-26'),
          ('snap_26', 'fy26.zip', 'sha26', '2026-12-31T00:00:00', '2026-12-31', 'FY26-27')
        """
    )
    # Invoices across two FYs and multiple seasons, plus another customer in same area
    pd.DataFrame(
        [
            {"snapshot_key": "snap_25", "invoice_key": "INV-25-1", "invoice_no": "INV-25-1", "invoice_date": "2025-05-10", "customer_code": "C101", "customer_name": "Solonika Medical Store", "final_amount": 12000.0},
            {"snapshot_key": "snap_25", "invoice_key": "INV-25-2", "invoice_no": "INV-25-2", "invoice_date": "2025-08-14", "customer_code": "C101", "customer_name": "Solonika Medical Store", "final_amount": 8000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-1", "invoice_no": "INV-26-1", "invoice_date": "2026-12-05", "customer_code": "C101", "customer_name": "Solonika Medical Store", "final_amount": 15000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-2", "invoice_no": "INV-26-2", "invoice_date": "2026-11-20", "customer_code": "C102", "customer_name": "Diptipur Pharmacy", "final_amount": 9000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-3", "invoice_no": "INV-26-3", "invoice_date": "2026-04-12", "customer_code": "C102", "customer_name": "Diptipur Pharmacy", "final_amount": 6000.0},
        ]
    ).to_sql("invoices", con, if_exists="replace", index=False)
    pd.DataFrame(
        [
            {"snapshot_key": "snap_25", "invoice_key": "INV-25-1", "invoice_date": "2025-05-10", "customer_code": "C101", "product_code": "P1", "product_name": "LIVINAC P TAB", "qty": 10, "line_amount": 12000.0},
            {"snapshot_key": "snap_25", "invoice_key": "INV-25-2", "invoice_date": "2025-08-14", "customer_code": "C101", "product_code": "P2", "product_name": "PAN-D CAP", "qty": 8, "line_amount": 8000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-1", "invoice_date": "2026-12-05", "customer_code": "C101", "product_code": "P1", "product_name": "LIVINAC P TAB", "qty": 15, "line_amount": 15000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-2", "invoice_date": "2026-11-20", "customer_code": "C102", "product_code": "P3", "product_name": "AZITHRAL 500", "qty": 12, "line_amount": 9000.0},
            {"snapshot_key": "snap_26", "invoice_key": "INV-26-3", "invoice_date": "2026-04-12", "customer_code": "C102", "product_code": "P1", "product_name": "LIVINAC P TAB", "qty": 5, "line_amount": 6000.0},
        ]
    ).to_sql("invoice_lines", con, if_exists="replace", index=False)
    pd.DataFrame(
        [
            {"code": "P1", "name": "LIVINAC P TAB", "manufacturer": "Livin Formulations", "brand": "Livin Formulations"},
            {"code": "P2", "name": "PAN-D CAP", "manufacturer": "Alkem Labs", "brand": "Alkem Labs"},
            {"code": "P3", "name": "AZITHRAL 500", "manufacturer": "Alembic Pharma", "brand": "Alembic Pharma"},
        ]
    ).to_sql("products", con, if_exists="replace", index=False)
    con.execute(
        """
        INSERT INTO financial_reconciliation_runs (
            run_id, run_at, run_by, snapshot_key, source_file, source_sha256, reporting_date,
            method_version, debtor_account_count, reconciled_accounts, exception_accounts,
            total_debtor_ledger, total_bill_outstanding, total_unallocated_credits,
            total_unallocated_advances, quarantined_pending_rows, status
        ) VALUES (
            1, '2026-12-31T00:00:00', 'test', 'snap_26', 'fin.zip', 'finsha', '2026-12-31',
            'v1', 1, 1, 0, 5000.0, 5000.0, 1000.0, 0.0, 0, 'COMPLETED'
        )
        """
    )
    con.execute(
        """
        INSERT INTO financial_open_items (
            run_id, account_code, account_name, account_group, bill_identity,
            voucher, invtype, invoice_date, due_date, original_amount,
            outstanding_balance, overdue_days, ageing_bucket, item_classification, snapshot_key
        ) VALUES (1, 'C101', 'Solonika Medical Store', 'SUNDRY DEBTORS', 'INV-26-1',
                  'INV-26-1', 'INV', '2026-12-05', '2027-01-04', 15000.0,
                  5000.0, 15, '1-30', 'RECEIVABLE_OPEN', 'snap_26')
        """
    )
    con.execute(
        """
        INSERT INTO financial_adjustments (
            run_id, account_code, voucher, tx_date, tx_type, classification,
            signed_amount, allocated_amount, unallocated_amount, source_file, reconciliation_status
        ) VALUES (1, 'C101', 'CN-10', '2026-12-10', 'CN', 'CREDIT_NOTE',
                  -1000.0, 0.0, -1000.0, 'adj.csv', 'UNALLOCATED')
        """
    )
    con.commit()

    cust_row = {
        "code": "C101",
        "customer_name": "Solonika Medical Store",
        "city": "Diptipur",
        "area": "Diptipur",
    }
    cust_df = pd.DataFrame(
        [
            {"code": "C101", "customer_name": "Solonika Medical Store", "city": "Diptipur", "area": "Diptipur"},
            {"code": "C102", "customer_name": "Diptipur Pharmacy", "city": "Diptipur", "area": "Diptipur"},
        ]
    )

    fys = list_customer_financial_years(con, customer_code="C101")
    assert fys[0] == "All Time"
    assert "FY25-26" in fys
    assert "FY26-27" in fys

    # 1. Ledger (FY25-26 & All Time)
    ledger_all = build_customer_fy_ledger_bundle(con, customer_row=cust_row, financial_year="All Time")
    assert len(ledger_all["tables"]["Invoices"]) == 3
    assert len(ledger_all["tables"]["Open Bills"]) == 1
    assert len(ledger_all["tables"]["Payments & Ledger Adjustments"]) == 1

    ledger_fy = build_customer_fy_ledger_bundle(con, customer_row=cust_row, financial_year="FY25-26")
    assert len(ledger_fy["tables"]["Invoices"]) == 2
    assert build_customer_profile_pdf(ledger_fy).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(build_customer_profile_excel(ledger_fy))) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    # 2. Ordered Products & Companies (FY & All Time)
    pc_all = build_customer_fy_products_companies_bundle(con, customer_row=cust_row, financial_year="All Time")
    comp_tbl = pc_all["tables"]["Companies Summary"]
    prod_tbl = pc_all["tables"]["Ordered Products List"]
    assert not comp_tbl.empty
    assert not prod_tbl.empty
    assert comp_tbl.iloc[0]["Company"] == "Livin Formulations"
    assert float(comp_tbl.iloc[0]["Amount (INR)"]) == 27000.0
    assert build_customer_profile_pdf(pc_all).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(build_customer_profile_excel(pc_all))) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    # 3. Area Popular Products Season-Wise
    seasonal = build_area_seasonal_popular_products_bundle(
        con,
        customer_row=cust_row,
        cust_df=cust_df,
        financial_year="All Time",
    )
    assert not seasonal["tables"]["Winter (Nov-Feb)"].empty
    assert not seasonal["tables"]["Summer (Mar-Jun)"].empty
    assert not seasonal["tables"]["Monsoon (Jul-Oct)"].empty
    assert build_customer_profile_pdf(seasonal).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(build_customer_profile_excel(seasonal))) as zf:
        assert "xl/workbook.xml" in zf.namelist()
