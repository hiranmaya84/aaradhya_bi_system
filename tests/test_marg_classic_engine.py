"""Tests for Marg ERP AI+ Classic Executive Dashboard engine."""

from __future__ import annotations

import io
import zipfile

import pandas as pd

from core.database import init_db
from core.marg_classic_engine import (
    compute_marg_classic_dashboard_data,
    export_marg_classic_excel,
)


def test_marg_classic_dashboard_data_and_excel_export(tmp_path) -> None:
    con = init_db(tmp_path / "marg_classic.sqlite")
    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, financial_year)
        VALUES ('snap_1', 's.zip', 'sha1', '2027-01-02T00:00:00', '2027-01-02', 'Validated', 'FY26-27')
        """
    )
    pd.DataFrame(
        [
            {"snapshot_key": "snap_1", "invoice_key": "INV-1", "customer_code": "C1", "invoice_date": "2026-12-15", "final_amount": 10000.0},
            {"snapshot_key": "snap_1", "invoice_key": "INV-2", "customer_code": "C1", "invoice_date": "2026-12-28", "final_amount": 15000.0},
            {"snapshot_key": "snap_1", "invoice_key": "INV-3", "customer_code": "C2", "invoice_date": "2027-01-01", "final_amount": 25000.0},
        ]
    ).to_sql("invoice_sales", con, if_exists="replace", index=False)
    pd.DataFrame(
        [
            {"snapshot_key": "snap_1", "invoice_key": "INV-2", "customer_code": "C1", "invoice_date": "2026-12-28", "product_code": "P1", "product_name": "MED A", "line_amount": 15000.0},
            {"snapshot_key": "snap_1", "invoice_key": "INV-3", "customer_code": "C2", "invoice_date": "2027-01-01", "product_code": "P2", "product_name": "MED B", "line_amount": 25000.0},
        ]
    ).to_sql("invoice_lines", con, if_exists="replace", index=False)
    con.executemany(
        """
        INSERT INTO inventory_movements (
            snapshot_key, movement_date, product_code, batch_number, movement_type,
            source_voucher, quantity_in, quantity_out, signed_quantity, unit,
            customer_code, supplier_code, confidence, source_key
        ) VALUES (?, ?, ?, '', 'Sale', ?, 0, ?, ?, 'PCS', ?, NULL, 'Validated', ?)
        """,
        [
            ("snap_1", "2026-12-28", "P1", "INV-2", 50.0, -50.0, "C1", "S|1"),
            ("snap_1", "2027-01-01", "P2", "INV-3", 100.0, -100.0, "C2", "S|2"),
        ],
    )
    con.commit()

    # Add financial reconciliation run & customer metrics to test O/S & Aging buckets
    con.execute(
        """
        INSERT INTO financial_reconciliation_runs (
            run_id, run_at, run_by, snapshot_key, source_file, source_sha256, reporting_date,
            method_version, debtor_account_count, reconciled_accounts, exception_accounts,
            total_debtor_ledger, total_bill_outstanding, total_unallocated_credits,
            total_unallocated_advances, quarantined_pending_rows, status
        ) VALUES (
            1, '2027-01-02T00:00:00', 'test', 'snap_1', 'fin.zip', 'finsha', '2027-01-02',
            'v1', 1, 1, 0, 100000.0, 100000.0, 0.0, 0.0, 0, 'COMPLETED'
        )
        """
    )
    con.execute(
        """
        INSERT INTO financial_customer_metrics (
            run_id, account_code, account_name, account_group, control_category,
            excluded_from_customer_ci, ledger_opening, ledger_debits, ledger_credits,
            ledger_closing, open_bill_outstanding, unallocated_advances, unallocated_credits,
            other_adjustments, reconciliation_diff, reconciliation_status,
            bucket_not_due, bucket_current, bucket_1_30, bucket_31_60, bucket_61_90, bucket_90_plus
        ) VALUES (
            1, 'C1', 'Saisradha Medical Store', 'SUNDRY DEBTORS', 'RECEIVABLE',
            0, 0, 100000, 0, 100000, 100000, 0, 0, 0, 0, 'Reconciled',
            20000, 10000, 25000, 15000, 10000, 20000
        )
        """
    )
    con.commit()

    # Intentionally omit first_purchase from cust_df to verify invoice_sales fallback
    cust_df = pd.DataFrame(
        [
            {"code": "C1", "customer_name": "Saisradha Medical Store", "segment": "Retailer", "days_since": 5, "total_sales": 25000.0},
            {"code": "C2", "customer_name": "Sahu Medical Hall", "segment": "Stockists", "days_since": 1, "total_sales": 25000.0},
        ]
    )

    data = compute_marg_classic_dashboard_data(
        con,
        "snap_1",
        cust_df,
        start_date="2026-12-24",
        end_date="2027-01-02",
        cmp_start_date="2026-12-14",
        cmp_end_date="2026-12-23",
    )
    assert data["cur"]["customers"] == 2
    assert data["cur"]["sales"] == 40000.0
    assert data["cur"]["bills"] == 2
    assert data["cmp"]["sales"] == 10000.0
    assert data["deltas"]["sales"] == 300.0
    assert len(data["top_customers_df"]) == 2
    assert len(data["new_customers_df"]) == 1
    assert data["new_customers_df"].iloc[0]["Customer Name"] == "Sahu Medical Hall"
    assert "Qty" in data["recent_invoices_df"].columns
    assert int(data["recent_invoices_df"]["Qty"].sum()) == 150
    assert not data["trend_df"].empty
    assert len(data["spark_sales"]) > 0
    assert data["os_info"]["total_os"] == 100000.0
    assert data["os_info"]["overdue_os"] == 70000.0
    assert data["os_info"]["buckets"]["0 - 30 Days"] == 55000.0
    assert data["os_info"]["buckets"]["Above 90 days"] == 20000.0

    xlsx = export_marg_classic_excel(data, start_date="2026-12-24", end_date="2027-01-02")
    with zipfile.ZipFile(io.BytesIO(xlsx)) as zf:
        assert "xl/workbook.xml" in zf.namelist()
