import io
import sqlite3
import sys
import zipfile
from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin
from core.data_import import analyze_zip
from core.database import (
    ensure_invoice_detail,
    init_db,
    load_invoices,
    load_monthly,
    load_snapshots,
    save_snapshot,
)
from core.formatting import format_inr
from core.marg_parser import complete_month_cutoff
from core.sales_calculations import (
    compare_snapshots,
    compute_report_period_metrics,
    compute_visit_conversion,
)

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def _make_zip_bytes(tables: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in tables.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_core_modules_have_no_streamlit_dependency():
    """Verify core business logic remains independent of Streamlit."""
    core_dir = PROJECT_ROOT / "core"
    for py_file in core_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "import streamlit" not in text, f"{py_file.name} should not import streamlit"


def test_format_inr_indian_numbering():
    """Verify Indian Rupee digit grouping formatting."""
    assert format_inr(5684841) == "₹56,84,841"
    assert format_inr(5684841, decimals=2) == "₹56,84,841.00"
    assert format_inr(12345) == "₹12,345"
    assert format_inr(999) == "₹999"
    assert format_inr(0) == "₹0"
    assert format_inr(-250000) == "-₹2,50,000"
    assert format_inr(None) == "₹0"


def test_seed_zip_baseline_regression_targets():
    """Verify exact v1.5 baseline numbers for 3 April - 2 November 2026 seed export."""
    assert SEED_ZIP.exists(), f"Missing seed ZIP at {SEED_ZIP}"
    res = analyze_zip(SEED_ZIP.read_bytes(), SEED_ZIP.name)
    cust = res["customers"]

    assert round(float(cust["total_sales"].sum()), 2) == 5684841.00
    assert int(cust["invoice_count"].sum()) == 1196
    assert len(cust) == 143
    assert int((cust["invoice_count"] > 1).sum()) == 111
    assert res["start"] == "2026-04-03"
    assert res["cutoff"] == "2026-11-02"

    # Core business rules: AKYK excluded everywhere
    assert "AKYK" not in set(cust["code"])
    assert "AKYK" not in set(res["invoices"]["customer_code"])
    assert "AKYK" not in {p["code"] for p in res["preferences"]}
    assert res["audit"]["excluded_customer_records"] > 0

    warnings_text = " ".join(res["warnings"])
    assert "Credit intelligence disabled" in warnings_text
    assert "dis.AMMMOUNT" in warnings_text


def test_seed_zip_under_pandas3_infer_string():
    """Verify analyze_zip works cleanly under pandas 3 StringDtype (infer_string=True)."""
    prev = pd.options.future.infer_string
    pd.options.future.infer_string = True
    try:
        res = analyze_zip(SEED_ZIP.read_bytes(), SEED_ZIP.name)
        cust = res["customers"]
        assert round(float(cust["total_sales"].sum()), 2) == 5684841.00
        assert int(cust["invoice_count"].sum()) == 1196
        assert len(cust) == 143
    finally:
        pd.options.future.infer_string = prev


def test_duplicate_zip_rejection_and_snapshot_immutability(tmp_path: Path):
    """Verify duplicate SHA-256 ZIP uploads are rejected and snapshots are append-only."""
    archive_dir = tmp_path / "snapshots"
    con = init_db(tmp_path / "data" / "test.sqlite", tmp_path / "data", archive_dir)
    try:
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        raw = SEED_ZIP.read_bytes()
        res = analyze_zip(raw, SEED_ZIP.name)
        ok1, key1 = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=uid)
        assert ok1 is True
        assert len(key1) == 16

        ok2, msg2 = save_snapshot(
            con, archive_dir, res, "COPY_OF_SEED.zip", raw, acting_user_id=uid
        )
        assert ok2 is False
        assert "duplicate snapshot" in msg2.lower()

        snap_count = con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
        assert snap_count == 1
        assert len(list(archive_dir.glob("*.zip"))) == 1
    finally:
        con.close()


def test_invalid_and_missing_csv_validation():
    """Verify missing CSV tables, missing fields, and empty TYPE S headers raise ValueError."""
    missing_table_zip = _make_zip_bytes({"mdis.csv": "TYPE,VCN,DATE,CODEP,FINAL\n"})
    with pytest.raises(ValueError, match="Missing required CSV tables"):
        analyze_zip(missing_table_zip, "bad1.zip")

    missing_col_zip = _make_zip_bytes(
        {
            "mdis.csv": "TYPE,VCN,DATE,CODEP\nS,1,01-10-2026,C1\n",
            "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\n",
            "order.csv": "ORDNO,PARNAM\n",
            "pro.csv": "CODE,PRODUCT\n",
        }
    )
    with pytest.raises(ValueError, match="mdis.csv missing fields"):
        analyze_zip(missing_col_zip, "bad2.zip")

    empty_sales_zip = _make_zip_bytes(
        {
            "mdis.csv": "TYPE,VCN,DATE,CODEP,FINAL\nP,1,01-10-2026,C1,100\n",
            "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\n",
            "order.csv": "ORDNO,PARNAM\nC1,Shop 1\n",
            "pro.csv": "CODE,PRODUCT\nP1,Med 1\n",
        }
    )
    with pytest.raises(ValueError, match="No dated TYPE S sales headers"):
        analyze_zip(empty_sales_zip, "bad3.zip")


def test_complete_month_cutoff_helper():
    """Verify complete-month boundary handles both mid-month and end-of-month cutoffs."""
    assert complete_month_cutoff("2026-11-02") == "2026-10"
    assert complete_month_cutoff("2026-11-30") == "2026-11"
    assert complete_month_cutoff("2026-02-28") == "2026-02"


def test_ensure_invoice_detail_and_weekly_report_calc(tmp_path: Path):
    """Verify ensure_invoice_detail rebuilds rows and weekly report computes 7-day totals."""
    archive_dir = tmp_path / "snapshots"
    con = init_db(tmp_path / "data" / "test.sqlite", tmp_path / "data", archive_dir)
    try:
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        raw = SEED_ZIP.read_bytes()
        res = analyze_zip(raw, SEED_ZIP.name)
        ok, key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=uid)
        assert ok

        con.execute("DELETE FROM invoice_sales WHERE snapshot_key=?", (key,))
        con.commit()

        snaps = load_snapshots(con)
        count = ensure_invoice_detail(con, archive_dir, snaps.iloc[0])
        assert isinstance(count, int)
        assert count == 1196

        invdf = load_invoices(con, key)
        monthly = load_monthly(con, key)
        label, sales_7d, inv_7d, cust_7d = compute_report_period_metrics(
            report_type="Weekly review",
            cutoff_date=snaps.iloc[0].cutoff_date,
            monthly=monthly,
            total_sales=5684841.0,
            total_invoices=1196,
            total_customers=143,
            invdf=invdf,
        )
        assert "2026-11-02" in label
        assert sales_7d > 0
        assert inv_7d > 0
        assert cust_7d > 0
    finally:
        con.close()


def test_visit_conversion_and_snapshot_comparison_pure_logic():
    """Verify visit attribution windowing and type-safe snapshot comparison."""
    invdf = pd.DataFrame(
        [
            {"customer_code": "C1", "invoice_date": "2026-10-10", "final_amount": 1500.0, "invoice_key": "K1"},
            {"customer_code": "C1", "invoice_date": "2026-10-20", "final_amount": 2500.0, "invoice_key": "K2"},
        ]
    )
    vdf = pd.DataFrame(
        [
            {
                "visit_id": 1,
                "visit_date": "2026-10-05",
                "representative": "Rep A",
                "customer_code": "C1",
                "customer_name": "Chemist 1",
                "purpose": "Replenishment discussion",
                "outcome": "Order placed",
            },
            {
                "visit_id": 2,
                "visit_date": "2026-10-28",
                "representative": "Rep A",
                "customer_code": "C2",
                "customer_name": "Chemist 2",
                "purpose": "Routine relationship visit",
                "outcome": "Requirement identified",
            },
        ]
    )
    conv = compute_visit_conversion(invdf, vdf, cutoff_date="2026-11-02", lookahead_days=14)
    # Visit 1 (Oct 5 + 14d = Oct 19 <= Nov 2) is mature and catches K1 (Oct 10), not K2 (Oct 20).
    # Visit 2 (Oct 28 + 14d = Nov 11 > Nov 2) is immature.
    assert conv["total_visits"] == 1
    assert conv["converted"] == 1
    assert conv["immature"] == 1
    assert conv["subsequent_sales"] == 1500.0

    c_latest = pd.DataFrame(
        [{"code": "C1", "customer_name": "One", "total_sales": 1000.0, "invoice_count": 2, "behaviour_score": 80, "growth_score": 70, "segment": "Core regular"}]
    )
    c_prev = pd.DataFrame(
        [{"code": "C2", "customer_name": "Two", "total_sales": 500.0, "invoice_count": 1, "behaviour_score": 50, "growth_score": 40, "segment": "Developing customer"}]
    )
    diff = compare_snapshots(c_latest, c_prev)
    assert len(diff) == 2
    assert diff["segment_latest"].dtype == object
    assert set(diff["customer_name"]) == {"One", "Two"}


def test_apptest_known_bugs_and_end_to_end_tabs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Regression test via Streamlit AppTest in an isolated temp database:
    - Fresh install seed import & Indian Rupee KPI formatting
    - Bug A: Visit-to-sales conversion with a completed visit
    - Bug B: Weekly review report branch
    - Snapshot comparison with non-overlapping customers
    """
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
        assert not at.exception, f"First-run gate raised: {[e.value for e in at.exception]}"
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value("AdminPass#2026")
        at.text_input[3].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception, f"Fresh install raised: {[e.value for e in at.exception]}"
        assert not at.error, f"Fresh install error: {[e.value for e in at.error]}"

        metric_map = {m.label: m.value for m in at.metric}
        assert metric_map["Recorded sales"] == "₹56,84,841"
        assert metric_map["Sales invoices"] == "1,196"
        assert metric_map["Customers"] == "143"
        assert metric_map["Repeat purchasers"] == "111"

        con = sqlite3.connect(db_path)
        try:
            sample_cust = con.execute(
                "SELECT customer_code, MIN(invoice_date) FROM invoice_sales GROUP BY customer_code LIMIT 1"
            ).fetchone()
            assert sample_cust is not None
            cust_code, first_inv_date = sample_cust
            visit_dt = (pd.Timestamp(first_inv_date) - timedelta(days=1)).strftime("%Y-%m-%d")
            snap_key = con.execute("SELECT snapshot_key FROM snapshots LIMIT 1").fetchone()[0]
            con.execute(
                """INSERT INTO field_visits
                   (created_at, visit_date, representative, customer_code, customer_name,
                    purpose, status, outcome, order_value, next_followup, notes, snapshot_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "2026-10-01T10:00:00",
                    visit_dt,
                    "Test Rep",
                    cust_code,
                    "Test Chemist",
                    "Replenishment discussion",
                    "Completed",
                    "Order placed",
                    2500.0,
                    None,
                    "Phase 1 regression check",
                    snap_key,
                ),
            )
            con.commit()
        finally:
            con.close()

        at = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception, f"Visit conversion raised: {[e.value for e in at.exception]}"

        at.radio(key="main_nav_section").set_value("Sales Team & Territory").run()
        assert not at.exception, f"Sales Team section raised: {[e.value for e in at.exception]}"

        at.radio(key="main_nav_section").set_value("Customer Intelligence").run()
        at.text_input[0].set_value("MEDICAL").run()
        assert not at.exception, f"Customer filter raised: {[e.value for e in at.exception]}"

        at.radio(key="main_nav_section").set_value("Reports & Alerts").run()
        at.segmented_control[0].set_value("Weekly review").run()
        assert not at.exception, f"Weekly review raised: {[e.value for e in at.exception]}"

        at.segmented_control[0].set_value("Monthly review").run()
        assert not at.exception, f"Monthly review raised: {[e.value for e in at.exception]}"

        # Import a second synthetic snapshot to exercise Snapshot comparison
        con = init_db(db_path, data_dir, archive_dir)
        try:
            uid = int(con.execute("SELECT user_id FROM users WHERE username='admin1'").fetchone()[0])
            snap2_bytes = _make_zip_bytes(
                {
                    "mdis.csv": (
                        "TYPE,VCN,DATE,CODEP,FINAL\n"
                        "S,V100,15-11-2026,NEWC1,5000\n"
                        "S,V101,16-11-2026,AKYK,9999\n"
                    ),
                    "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\nP1,V100,15-11-2026,NEWC1,5000\n",
                    "order.csv": "ORDNO,PARNAM,CITY,AREA\nNEWC1,NEW CHEMIST,Padampur,Main Road\n",
                    "pro.csv": "CODE,PRODUCT\nP1,PARACETAMOL 500\n",
                }
            )
            res2 = analyze_zip(snap2_bytes, "SYNTH_SNAP2.zip")
            ok2, _ = save_snapshot(
                con, archive_dir, res2, "SYNTH_SNAP2.zip", snap2_bytes, acting_user_id=uid
            )
            assert ok2
        finally:
            con.close()

        at = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        at.radio(key="main_nav_section").set_value("Data & Audit Centre").run()
        assert not at.exception, f"Snapshot comparison raised: {[e.value for e in at.exception]}"
    finally:
        st.cache_resource.clear()
