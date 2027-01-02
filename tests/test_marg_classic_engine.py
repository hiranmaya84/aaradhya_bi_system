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

    cust_df = pd.DataFrame(
        [
            {"code": "C1", "customer_name": "Saisradha Medical Store", "segment": "Retailer", "days_since": 5, "first_purchase": "2026-01-10", "total_sales": 25000.0},
            {"code": "C2", "customer_name": "Sahu Medical Hall", "segment": "Stockists", "days_since": 1, "first_purchase": "2027-01-01", "total_sales": 25000.0},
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

    xlsx = export_marg_classic_excel(data, start_date="2026-12-24", end_date="2027-01-02")
    with zipfile.ZipFile(io.BytesIO(xlsx)) as zf:
        assert "xl/workbook.xml" in zf.namelist()
