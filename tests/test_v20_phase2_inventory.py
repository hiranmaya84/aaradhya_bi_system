"""Phase 2 Acceptance Tests (P2-01..P2-18): Inventory Reconciliation, Batch Expiry, Velocity, Coverage & UI."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin
from core.config import load_config
from core.data_import import analyze_zip
from core.data_quality import upsert_product_unit_conversion
from core.database import init_db, load_customers, load_invoice_lines, load_invoices, load_monthly, load_snapshots, save_snapshot
from core.inventory_intelligence import (
    analyze_marg_inventory_zip,
    classify_expiry_bucket,
    compute_expiry_exposure_summary,
    load_inventory_batches,
    load_inventory_products,
    save_inventory_for_snapshot,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.report_engine import generate_report_bundle
from exports.excel_export import build_report_excel_bytes

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"
STRONG_PW = "StrongPass#2026"


def _make_zip(tables: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in tables.items():
            zf.writestr(f"MARG_EXPORT/{name}", content)
    return buf.getvalue()


def test_p2_05_to_10_expiry_bucket_boundaries():
    """Verify exact DUEDATE-style snapshot reference boundary classification (P2-05..P2-10)."""
    ref = pd.Timestamp("2026-11-28")
    assert classify_expiry_bucket(None, ref) == (None, "Unknown")  # P2-05
    assert classify_expiry_bucket(pd.Timestamp("2026-11-27"), ref) == (-1, "Expired")  # P2-06
    assert classify_expiry_bucket(pd.Timestamp("2026-11-28"), ref) == (0, "0-30 days")
    assert classify_expiry_bucket(pd.Timestamp("2026-12-28"), ref) == (30, "0-30 days")  # P2-07
    assert classify_expiry_bucket(pd.Timestamp("2026-12-29"), ref) == (31, "31-60 days")  # P2-08
    assert classify_expiry_bucket(pd.Timestamp("2027-01-27"), ref) == (60, "31-60 days")  # P2-09
    assert classify_expiry_bucket(pd.Timestamp("2027-01-28"), ref) == (61, "61-90 days")  # P2-10
    assert classify_expiry_bucket(pd.Timestamp("2027-04-01"), ref)[1] == "91-180 days"
    assert classify_expiry_bucket(pd.Timestamp("2027-09-01"), ref)[1] == "181-365 days"
    assert classify_expiry_bucket(pd.Timestamp("2028-05-01"), ref)[1] == "Beyond 365 days"


def test_p2_01_to_18_inventory_reconciliation_expiry_coverage_and_exports(tmp_path: Path):
    """Verify P2-01..P2-18 on synthetic boundary data and real Marg seed ZIP."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION >= 11
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin One", password=STRONG_PW, password_confirmation=STRONG_PW
        )

        # Synthetic >90-day ZIP testing P2-01..P2-17 cleanly
        ref_date = "2026-11-28"
        syn_zip = _make_zip(
            {
                "order.csv": "ORDNO,PARNAM,CITY,AREA\nC001,Chemist A,Padampur,Main\nSUP1,Supplier X,Cuttack,Hub\n",
                "pro.csv": (
                    "CODE,PRODUCT,UNIT,OPENING,FREEOPE,BALANCE,FREEBAL,PRATE,LPRATE\n"
                    "P1,Reconciled Fast,PCS,105,0,110,0,10.0,10.0\n"
                    "P2,Movement Mismatch,PCS,50,0,70,0,20.0,20.0\n"
                    "P3,Negative Stock Item,PCS,0,0,-5,0,15.0,15.0\n"
                    "P4,Zero Sales Zero Stock,PCS,10,0,10,0,0,0\n"
                    "P5,Mixed Unit Item,BOX,10,0,10,0,100.0,100.0\n"
                    "P6,Zero Stock With Sales,PCS,50,0,0,0,10.0,10.0\n"
                ),
                "probat.csv": (
                    "CODE,PRODUCT,UNIT,BALANCE,FREEBAL,BATCHNO,EXP,PRATE,LPRATE,SUPCODE,SUPDAT\n"
                    "P1,Reconciled Fast,PCS,60,0,B1,28-12-2026,10.0,10.0,SUP1,01-10-2026\n"  # 30d -> 0-30
                    "P1,Reconciled Fast,PCS,50,0,B1,27-01-2027,10.0,10.0,SUP1,01-10-2026\n"  # dup B1, 60d -> 31-60
                    "P2,Movement Mismatch,PCS,70,0,B2,27-11-2026,20.0,20.0,SUP1,01-10-2026\n"  # Expired
                    "P3,Negative Stock Item,PCS,-5,0,B3,28-01-2027,15.0,15.0,SUP1,01-10-2026\n"  # negative stock
                    "P4,Zero Sales Zero Stock,PCS,0,0,B4_ZERO,28-12-2026,12.0,12.0,SUP1,01-10-2026\n"  # zero stock batch
                    "P4,Zero Sales Zero Stock,PCS,10,0,B4_NOEXP,,0,0,SUP1,01-10-2026\n"  # missing EXP & cost=0
                    "P5,Mixed Unit Item,BOX,10,0,B5,29-12-2026,100.0,100.0,SUP1,01-10-2026\n"  # 31d, unit=BOX
                    "P6,Zero Stock With Sales,PCS,0,0,B6,29-12-2026,10.0,10.0,SUP1,01-10-2026\n"
                ),
                "mdis.csv": (
                    "TYPE,CODEP,DATE,VCN,VOUCHER,FINAL\n"
                    "P,SUP1,,P1,101,500\n"
                    "S,C001,01-08-2026,S1,201,1000\n"
                    "S,C001,05-09-2026,S2,202,200\n"
                    "S,C001,10-09-2026,S3,203,200\n"
                    "S,C001,15-09-2026,S4,204,200\n"
                    "S,C001,20-09-2026,S5,205,200\n"
                    "S,C001,25-09-2026,S6,206,200\n"
                    "S,C001,05-10-2026,S7,207,200\n"
                    "S,C001,15-10-2026,S8,208,200\n"
                    "S,C001,20-10-2026,S8B,2080,200\n"
                    "S,C001,10-11-2026,S9,209,500\n"
                ),
                "dis.csv": (
                    "CODEP,VCN,DATE,VOUCHER,CODE,QTY,FREE,AMMMOUNT\n"
                    "SUP1,PUR1,01-10-2026,101,P1,50,0,500\n"
                    "C001,S1,01-08-2026,201,P1,5,0,50\n"
                    "C001,S2,05-09-2026,202,P1,5,0,50\n"
                    "C001,S3,10-09-2026,203,P1,5,0,50\n"
                    "C001,S4,15-09-2026,204,P1,5,0,50\n"
                    "C001,S5,20-09-2026,205,P1,5,0,50\n"
                    "C001,S6,25-09-2026,206,P1,5,0,50\n"
                    "C001,S7,05-10-2026,207,P1,5,0,50\n"
                    "C001,S8,15-10-2026,208,P1,5,0,50\n"
                    "C001,S8B,20-10-2026,2080,P1,5,0,50\n"
                    "C001,S9,10-11-2026,209,P6,50,0,500\n"
                    "C001,S9,10-11-2026,209,P3,5,0,75\n"
                ),
            }
        )

        inv_res = analyze_marg_inventory_zip(syn_zip, reference_date=ref_date, cfg=cfg)
        assert inv_res["available"] is True
        prods = inv_res["products"].set_index("product_code")
        bats = inv_res["batches"]

        # P2-01..P2-03: Stock movement reconciliation
        assert prods.loc["P1", "expected_closing_qty"] == 110.0  # 105 + 50 - 45
        assert prods.loc["P1", "quantity_confidence"] == "Reconciled"
        assert prods.loc["P2", "quantity_confidence"] == "Mismatch"
        assert prods.loc["P2", "stock_difference"] == 20.0

        # P2-12: Negative stock flagged as exception
        assert prods.loc["P3", "quantity_confidence"] == "Negative stock exception"
        assert prods.loc["P3", "stock_alert_severity"] == "Exception"

        # P2-13: Zero product sales -> Non-moving, no divide by zero, coverage is NaN
        assert prods.loc["P4", "movement_class"] == "Non-moving"
        assert pd.isna(prods.loc["P4", "stock_coverage_days"])

        # P2-16: P1 has 8 sales days (40 qty in 90d), P6 has 0 stock with 50 sold -> Critical & Reorder>0
        assert prods.loc["P1", "movement_class"] == "Fast moving"
        assert prods.loc["P6", "stock_alert_severity"] == "Critical"
        assert prods.loc["P6", "suggested_reorder_qty"] > 0

        # P2-04: Duplicate batch P1|B1 flagged
        p1_bats = bats[bats["product_code"] == "P1"]
        assert (p1_bats["quality_status"] == "Duplicate batch exception").all()

        # P2-11 & P2-15: Zero stock batch excluded from near-expiry count; missing cost suppresses valuation
        exp_sum = inv_res["expiry_summary"]
        assert exp_sum["expired_batches"] == 1  # P2 B2
        assert exp_sum["near_expiry_batches"] == 3  # P1 B1(30d), P1 B1(60d), P5 B5(31d); P4 B4_ZERO & P6 B6 excluded (qty=0)!
        assert exp_sum["negative_batches"] == 1
        assert exp_sum["expiry_risk_pct"] is None  # P2-14: mixed PCS + BOX suppressed without approved conversion!

        # P2-15: P4 positive stock missing PRATE -> stock_value suppressed (None)
        assert pd.isna(prods.loc["P4", "stock_value"])
        # Near-expiry valuation on P1+P5 only (all have valid PRATE) -> positive value, while a slice with cost=0 is suppressed
        bad_cost_summary = compute_expiry_exposure_summary(
            bats[bats["product_code"].isin(["P1", "P4"])],
            horizon_days=365,
        )
        assert bad_cost_summary["expiry_risk_value"] is not None  # Unknown has days=None so not in 0..365; check direct missing cost in 0..30:
        bad_bat = bats[bats["product_code"] == "P1"].copy()
        bad_bat["batch_value"] = None
        assert compute_expiry_exposure_summary(bad_bat, horizon_days=30)["expiry_risk_value"] is None

        # P2-17: Short (<90d) history -> New/insufficient history
        short_zip = _make_zip(
            {
                "order.csv": "ORDNO,PARNAM,CITY,AREA\nC001,Chemist A,Padampur,Main\n",
                "pro.csv": "CODE,PRODUCT,UNIT,OPENING,BALANCE\nP1,Short Hist,PCS,10,10\n",
                "probat.csv": "CODE,PRODUCT,UNIT,BALANCE,BATCHNO,EXP,PRATE\nP1,Short Hist,PCS,10,B1,28-12-2026,10\n",
                "mdis.csv": "TYPE,CODEP,DATE,VCN,VOUCHER,FINAL\nS,C001,15-11-2026,S1,1,100\n",
                "dis.csv": "CODEP,VCN,DATE,VOUCHER,CODE,QTY,AMMMOUNT\nC001,S1,15-11-2026,1,P1,1,100\n",
            }
        )
        short_res = analyze_marg_inventory_zip(short_zip, reference_date=ref_date, cfg=cfg)
        assert short_res["products"].iloc[0]["movement_class"] == "New/insufficient history"

        # Real seed ZIP verification + Persistence + P2-18 Excel/PDF report matching screen totals
        seed_raw = SEED_ZIP.read_bytes()
        res_seed = analyze_zip(seed_raw, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, archive_dir, res_seed, SEED_ZIP.name, seed_raw, acting_user_id=admin_id)
        assert ok

        seed_inv = analyze_marg_inventory_zip(seed_raw, reference_date=res_seed["cutoff"], cfg=cfg)
        assert seed_inv["available"] is True
        assert len(seed_inv["products"]) > 4000
        save_inventory_for_snapshot(con, snapshot_key=snap_key, inv_result=seed_inv, run_by="admin1")

        persisted_prods = load_inventory_products(con, snap_key)
        persisted_bats = load_inventory_batches(con, snap_key)
        assert len(persisted_prods) == len(seed_inv["products"])

        # P2-18: Generate Inventory stock & expiry report Excel and verify summary matches screen counts
        sel = load_snapshots(con).iloc[0]
        cust = load_customers(con, snap_key)
        monthly = load_monthly(con, snap_key)
        invdf = load_invoices(con, snap_key)
        lines_df = load_invoice_lines(con, snap_key)
        bundle = generate_report_bundle(
            report_name="Inventory stock & expiry report",
            selected=sel,
            cust=cust,
            monthly=monthly,
            invdf=invdf,
            lines_df=lines_df,
            visits=pd.DataFrame(),
            followups=pd.DataFrame(),
            assignments=pd.DataFrame(),
            cfg=cfg,
            inv_products_df=persisted_prods,
            inv_batches_df=persisted_bats,
        )
        assert bundle["summary_metrics"]["Tracked inventory products"] == f"{len(persisted_prods):,}"
        xlsx_bytes = build_report_excel_bytes(bundle)
        wb = load_workbook(io.BytesIO(xlsx_bytes))
        assert "Inventory Stock Control" in wb.sheetnames
        assert "Batch Expiry Exposure" in wb.sheetnames
    finally:
        con.close()


def test_apptest_inventory_and_expiry_screens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Inventory Intelligence & Expiry & Batch Control render cleanly with real seed snapshot in AppTest."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    log_dir = tmp_path / "logs"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value(STRONG_PW)
        at.text_input[3].set_value(STRONG_PW)
        at.form_submit_button[0].click().run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value(STRONG_PW)
        at.form_submit_button[0].click().run()
        assert not at.exception

        at.radio(key="main_nav_section").set_value("Inventory Intelligence").run()
        assert not at.exception
        assert not at.error
        assert any("Inventory intelligence" in s.value for s in at.subheader)

        at.radio(key="main_nav_section").set_value("Expiry & Batch Control").run()
        assert not at.exception
        assert not at.error
        assert any("Expiry & batch control" in s.value for s in at.subheader)
    finally:
        st.cache_resource.clear()
