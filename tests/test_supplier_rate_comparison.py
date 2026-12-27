"""Tests for Supplier Rate Comparison & Purchase Advisor."""

from __future__ import annotations

import io
import zipfile

import pandas as pd

from core.database import init_db
from core.supplier_rate_comparison import (
    build_sample_upload_template_excel,
    compare_suppliers_for_items,
    export_supplier_comparison_excel,
    export_supplier_comparison_pdf,
    load_supplier_purchase_rate_history,
    parse_uploaded_item_document,
)


def test_parse_uploaded_excel_csv_and_text() -> None:
    tmpl = build_sample_upload_template_excel()
    df_xlsx = parse_uploaded_item_document(tmpl, "items.xlsx")
    assert len(df_xlsx) == 3
    assert df_xlsx.iloc[0]["item_query"] == "LIVINAC P TAB"
    assert float(df_xlsx.iloc[0]["req_qty"]) == 100.0

    csv_bytes = b"Item Name,Qty,Quoted Rate\nPAN-D CAP,50,85.5\nAZITHRAL 500,20,\n"
    df_csv = parse_uploaded_item_document(csv_bytes, "order.csv")
    assert len(df_csv) == 2
    assert float(df_csv.iloc[0]["quoted_rate"]) == 85.5
    assert pd.isna(df_csv.iloc[1]["quoted_rate"])

    df_txt = parse_uploaded_item_document(pasted_text="LIVINAC P TAB, 40\nUNKNOWN ITEM")
    assert len(df_txt) == 2
    assert float(df_txt.iloc[0]["req_qty"]) == 40.0
    assert float(df_txt.iloc[1]["req_qty"]) == 1.0


def test_compare_suppliers_ranks_lowest_rate_and_exports() -> None:
    req_df = pd.DataFrame(
        [
            {"item_query": "LIVINAC P TAB", "product_code_hint": "", "req_qty": 100.0, "quoted_rate": 42.0},
            {"item_query": "PAN-D", "product_code_hint": "", "req_qty": 50.0, "quoted_rate": None},
            {"item_query": "NON EXISTENT MED", "product_code_hint": "", "req_qty": 10.0, "quoted_rate": None},
        ]
    )
    pur_hist = pd.DataFrame(
        [
            {
                "product_code": "P1",
                "product_name": "LIVINAC P TAB",
                "supplier_code": "SUP_A",
                "supplier_name": "J.S. DISTRIBUTORS",
                "invoice_date": "2026-11-10",
                "voucher": "P-101",
                "qty": 100.0,
                "free_qty": 10.0,
                "gross_rate": 44.0,
                "net_rate": 40.0,
                "disc_pct": 0.0,
                "line_amount": 4400.0,
            },
            {
                "product_code": "P1",
                "product_name": "LIVINAC P TAB",
                "supplier_code": "SUP_B",
                "supplier_name": "MAA PHARMACY WHOLESALE",
                "invoice_date": "2026-11-15",
                "voucher": "P-202",
                "qty": 50.0,
                "free_qty": 0.0,
                "gross_rate": 45.0,
                "net_rate": 43.0,
                "disc_pct": 4.44,
                "line_amount": 2150.0,
            },
            {
                "product_code": "P2",
                "product_name": "PAN-D CAPSULES",
                "supplier_code": "SUP_B",
                "supplier_name": "MAA PHARMACY WHOLESALE",
                "invoice_date": "2026-11-20",
                "voucher": "P-205",
                "qty": 100.0,
                "free_qty": 0.0,
                "gross_rate": 80.0,
                "net_rate": 76.0,
                "disc_pct": 5.0,
                "line_amount": 7600.0,
            },
        ]
    )
    res = compare_suppliers_for_items(req_df, pur_hist)
    assert res["kpis"]["items_uploaded"] == 3
    assert res["kpis"]["items_matched"] == 2
    assert res["kpis"]["suppliers_recommended"] == 2
    assert res["kpis"]["total_savings_vs_2nd"] == 300.0  # (43 - 40) * 100

    rec = res["recommendations"]
    assert rec.iloc[0]["Recommended Supplier"] == "J.S. DISTRIBUTORS"
    assert float(rec.iloc[0]["Best Net Rate (INR)"]) == 40.0
    assert rec.iloc[0]["2nd Best Supplier"] == "MAA PHARMACY WHOLESALE"
    assert rec.iloc[1]["Matched Product"] == "PAN-D CAPSULES"
    assert len(res["unmatched"]) == 1
    assert len(res["comparisons"]) == 3
    assert len(res["supplier_summary"]) == 2

    pdf_bytes = export_supplier_comparison_pdf(res, source_label="test.xlsx")
    assert pdf_bytes.startswith(b"%PDF")
    xlsx_bytes = export_supplier_comparison_excel(res, source_label="test.xlsx")
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        assert "xl/workbook.xml" in zf.namelist()


def test_load_supplier_purchase_rate_history_from_snapshot_zip(tmp_path) -> None:
    import hashlib

    con = init_db(tmp_path / "pur_hist.sqlite")
    archive_dir = tmp_path / "snapshots"
    archive_dir.mkdir(parents=True, exist_ok=True)

    zip_path = archive_dir / "test_snap.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("pro.csv", "CODE,NAME,PRATE\nP1,LIVINAC P TAB,40\n")
        zf.writestr("mdis.csv", "TYPE,CODEP,VCN,VOUCHER,DATE\nP,SUP1,V1,P100,2026-11-10\n")
        zf.writestr(
            "dis.csv",
            "CODEP,VCN,VOUCHER,DATE,CODE,QTY,FREE,RATE,LPRATE,DISC1,DISC2,AMMMOUNT\n"
            "SUP1,V1,P100,2026-11-10,P1,10,2,48,40,0,0,480\n",
        )
        zf.writestr("acm.csv", "CODE,NAME\nSUP1,J.S. DISTRIBUTORS\n")
        zf.writestr("order.csv", "CODE,NAME\n")

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, financial_year)
        VALUES ('snap_1', 'test_snap.zip', ?, '2026-11-10T00:00:00', '2026-11-10', 'Validated', 'FY26-27')
        """,
        (sha,),
    )
    con.execute(
        "INSERT INTO customers (snapshot_key, code, customer_name) VALUES ('snap_1', 'SUP1', 'J.S. DISTRIBUTORS')"
    )
    con.commit()

    hist = load_supplier_purchase_rate_history(con, archive_dir, "snap_1", all_snapshots=True)
    assert len(hist) == 1
    assert hist.iloc[0]["product_code"] == "P1"
    assert float(hist.iloc[0]["net_rate"]) == 40.0
    assert hist.iloc[0]["supplier_name"] == "J.S. DISTRIBUTORS"
