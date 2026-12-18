"""Unit tests for company-wise purchase & sale analytics."""

from __future__ import annotations

from pathlib import Path

from core.database import init_db
from core.inventory_intelligence import (
    compute_item_profitability,
    load_company_purchase_sale_movements,
    load_inventory_movements,
)


def test_load_company_purchase_sale_movements(tmp_path: Path):
    con = init_db(tmp_path / "test_cps.sqlite")
    try:
        con.execute(
            """INSERT INTO snapshots(snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status)
               VALUES ('s1', 'seed.zip', 'abc', '2026-12-15T10:00:00', '2026-12-15', 'Active')"""
        )
        con.execute(
            """INSERT INTO inventory_products(
                   snapshot_key, product_code, product_name, category, unit,
                   opening_qty, purchase_qty, sales_qty, sales_return_qty, purchase_return_qty,
                   closing_qty, expected_closing_qty, stock_difference, quantity_confidence,
                   sales_days_90d, sales_qty_90d, movement_class, stock_coverage_days,
                   stock_alert_severity, suggested_reorder_qty, stock_value,
                   calculation_version, created_at
               ) VALUES (
                   's1', 'P001', 'Paracetamol 650', 'Analgesics', 'TAB',
                   10, 100, 40, 5, 10, 65, 65, 0, 'Exact', 10, 40, 'Fast moving', 30, 'Normal', 0, 650,
                   '2.0', '2026-12-15T10:00:00'
               )"""
        )
        con.execute(
            """INSERT INTO product_commercial_catalog(
                   snapshot_key, product_code, product_name, gcode, prate, rate_ptr, mrp
               ) VALUES ('s1', 'P001', 'Paracetamol 650', 'CIPLA', 10.0, 15.0, 20.0)"""
        )
        con.execute(
            """INSERT INTO customers(snapshot_key, code, customer_name)
               VALUES ('s1', 'SUP1', 'Cipla Distributors Pvt Ltd')"""
        )
        con.executemany(
            """INSERT INTO inventory_movements(
                   snapshot_key, movement_date, product_code, batch_number, movement_type,
                   source_voucher, quantity_in, quantity_out, signed_quantity, unit,
                   customer_code, supplier_code, confidence, source_key
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                ("s1", "2026-11-10", "P001", "B1", "Purchase", "PV1", 100.0, 0.0, 100.0, "TAB", None, "SUP1", "Exact", "k1"),
                ("s1", "2026-11-12", "P001", "B1", "Purchase Return", "PR1", 0.0, 10.0, -10.0, "TAB", None, "SUP1", "Exact", "k2"),
                ("s1", "2026-12-01", "P001", "B1", "Sale", "SV1", 0.0, 40.0, -40.0, "TAB", "C001", None, "Exact", "k3"),
                ("s1", "2026-12-02", "P001", "B1", "Sales Return", "SR1", 5.0, 0.0, 5.0, "TAB", "C001", None, "Exact", "k4"),
            ],
        )
        con.execute(
            """INSERT INTO invoice_lines(
                   snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount
               ) VALUES ('s1', 'SV1', 'C001', '2026-12-01', 'P001', 'Paracetamol 650', 540.0)"""
        )
        con.commit()

        df = load_company_purchase_sale_movements(con, "s1")
        assert len(df) == 4
        assert set(df["company"].unique()) == {"CIPLA"}
        assert set(df["supplier_name"].unique()) == {"Cipla Distributors Pvt Ltd"}
        assert df["net_purchase_qty"].sum() == 90.0
        assert df["est_purchase_value"].sum() == 900.0
        assert df["net_sale_qty"].sum() == 35.0
        assert df["actual_sale_value"].sum() == 540.0
        assert set(df["month"].unique()) == {"2026-11", "2026-12"}
        assert set(df["year"].unique()) == {"2026"}
        assert "2026-11-10" in set(df["date"].unique())

        con.execute(
            """INSERT INTO customers(snapshot_key, code, customer_name)
               VALUES ('s1', 'C001', 'Sri Sai Medical')"""
        )
        con.commit()
        mov = load_inventory_movements(con, "s1")
        assert set(mov["product_name"].unique()) == {"Paracetamol 650"}
        assert set(mov["supplier_name"].unique()) == {"Cipla Distributors Pvt Ltd"}
        sale_rows = mov[mov["movement_type"] == "Sale"]
        assert sale_rows.iloc[0]["customer_name"] == "Sri Sai Medical"
        assert sale_rows.iloc[0]["supplier_name"] == "Cipla Distributors Pvt Ltd"
    finally:
        con.close()


def test_compute_item_profitability_cogs_matched():
    import math
    import pandas as pd

    df = pd.DataFrame(
        [
            # Purchase qty (20) < Sale qty (80) from opening stock: COGS = 80 * 10 = 800, Sale = 1000 -> 25% profit
            {"product_code": "P1", "net_purchase_qty": 20.0, "est_purchase_value": 200.0, "net_sale_qty": 80.0, "cogs_value": 800.0, "actual_sale_value": 1000.0},
            # Sale <= COGS -> Below Cost
            {"product_code": "P2", "net_purchase_qty": 100.0, "est_purchase_value": 1000.0, "net_sale_qty": 40.0, "cogs_value": 400.0, "actual_sale_value": 350.0},
            # Missing PRATE (cogs=0) -> fallback from est_purchase_value / net_purchase_qty = 10/unit -> 50 * 10 = 500 -> 20% profit
            {"product_code": "P3", "net_purchase_qty": 100.0, "est_purchase_value": 1000.0, "net_sale_qty": 50.0, "cogs_value": 0.0, "actual_sale_value": 600.0},
        ]
    )
    res = compute_item_profitability(df)
    assert res.loc[0, "profitability_status"] == "Profitable"
    assert res.loc[0, "cogs_value"] == 800.0
    assert res.loc[0, "profit_value"] == 200.0
    assert res.loc[0, "profit_pct"] == 25.0

    assert res.loc[1, "profitability_status"] == "Below Cost (Sale <= COGS)"
    assert res.loc[1, "profit_value"] == 0.0
    assert math.isnan(res.loc[1, "profit_pct"])

    assert res.loc[2, "profitability_status"] == "Profitable"
    assert res.loc[2, "cogs_value"] == 500.0
    assert res.loc[2, "profit_value"] == 100.0
    assert res.loc[2, "profit_pct"] == 20.0


def test_product_photo_crud(tmp_path: Path):
    from core.inventory_intelligence import (
        delete_product_photo,
        get_product_photo,
        list_product_photos,
        save_product_photo,
    )

    con = init_db(tmp_path / "test_photos.sqlite")
    try:
        # Minimal valid 1x1 PNG bytes
        png_1x1 = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
            b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        res = save_product_photo(
            con,
            product_code="P001",
            product_name="Paracetamol 650",
            filename="p001.png",
            mime_type="image/png",
            image_bytes=png_1x1,
            updated_by="admin1",
        )
        assert res["product_code"] == "P001"
        got = get_product_photo(con, "p001")
        assert got is not None
        assert got["product_name"] == "Paracetamol 650"
        assert got["image_blob"] == png_1x1
        assert len(list_product_photos(con)) == 1
        assert delete_product_photo(con, "P001") is True
        assert get_product_photo(con, "P001") is None
    finally:
        con.close()


def test_load_company_product_catalog(tmp_path: Path):
    from core.inventory_intelligence import load_company_product_catalog

    con = init_db(tmp_path / "test_cat.sqlite")
    try:
        con.execute(
            """INSERT INTO snapshots(snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status)
               VALUES ('s1', 'seed.zip', 'abc', '2026-12-15T10:00:00', '2026-12-15', 'Active')"""
        )
        con.executemany(
            """INSERT INTO product_commercial_catalog(
                   snapshot_key, product_code, product_name, packing, unit, mrp, rate_ptr, prate, gcode, balance_qty
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                ("s1", "P1", "Cipla Tab 10", "10x10", "TAB", 120.0, 85.0, 60.0, "CIPLA", 50.0),
                ("s1", "P2", "Sun Cap 20", "1x15", "CAP", 200.0, 140.0, 100.0, "SUN", 25.0),
            ],
        )
        con.commit()

        all_df = load_company_product_catalog(con, "s1")
        assert len(all_df) == 2
        cipla_df = load_company_product_catalog(con, "s1", companies=["CIPLA"])
        assert len(cipla_df) == 1
        assert cipla_df.iloc[0]["product_name"] == "Cipla Tab 10"
        assert cipla_df.iloc[0]["packing"] == "10x10"
        assert cipla_df.iloc[0]["mrp"] == 120.0
        assert cipla_df.iloc[0]["rate_ptr"] == 85.0

        from core.inventory_intelligence import (
            export_product_catalog_excel_bytes,
            export_product_catalog_pdf_bytes,
            list_product_photos,
            save_product_photo,
        )

        png_1x1 = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
            b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        save_product_photo(
            con,
            product_code="P1",
            product_name="Cipla Tab 10",
            filename="p1.png",
            mime_type="image/png",
            image_bytes=png_1x1,
        )
        pmap = {p["product_code"]: p for p in list_product_photos(con)}
        pdf_bytes = export_product_catalog_pdf_bytes(cipla_df, pmap, title="CIPLA Catalog")
        assert pdf_bytes.startswith(b"%PDF")
        xl_bytes = export_product_catalog_excel_bytes(cipla_df, pmap)
        assert len(xl_bytes) > 1000
    finally:
        con.close()
