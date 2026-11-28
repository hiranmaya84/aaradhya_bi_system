import sys
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin
from core.config import load_config
from core.data_import import analyze_zip
from core.database import init_db, load_product_master, save_product_master_mapping, save_snapshot
from core.product_calculations import (
    build_customer_product_matrix,
    compute_product_analysis,
    identify_product_insights,
)
from core.sales_calculations import (
    build_customer_comparison,
    classify_customer_lifecycle,
    classify_period_customer_mix,
    compute_growth_decomposition,
    compute_sales_concentration,
    compute_sales_stability,
    compute_sales_trends,
)

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def test_config_loader_defaults_and_yaml(tmp_path: Path):
    """Verify config.yaml loads and missing file falls back to safe defaults."""
    cfg = load_config()
    assert cfg["thresholds"]["dormant_days"] == 60
    assert cfg["thresholds"]["narrow_breadth_threshold"] == 8

    fallback = load_config(tmp_path / "missing.yaml")
    assert fallback["thresholds"]["dormant_days"] == 60


def test_sales_trends_concentration_stability_mix_and_decomposition():
    """Verify Phase 3 advanced sales analytics on the baseline seed export."""
    res = analyze_zip(SEED_ZIP.read_bytes(), SEED_ZIP.name)
    cust = res["customers"]
    invdf = res["invoices"]
    lines = res["invoice_lines"]
    monthly = res["monthly"]
    cutoff = res["cutoff"]

    trends = compute_sales_trends(invdf, cutoff)
    assert not trends["daily"].empty
    assert not trends["weekly"].empty
    assert not trends["monthly"].empty
    assert not trends["quarterly"].empty
    assert round(trends["ytd_summary"]["fy_ytd_sales"], 2) == 5684841.00
    assert trends["ytd_summary"]["fy_ytd_invoices"] == 1196

    conc = compute_sales_concentration(cust)
    assert round(conc["total_sales"], 2) == 5684841.00
    assert 0 < conc["top_10_share_pct"] <= conc["top_20_share_pct"] <= 100.0
    assert len(conc["top_customers"]) == 20

    stab = compute_sales_stability(monthly, cutoff)
    assert stab["complete_months"] == 7
    assert stab["avg_monthly_sales"] > 0
    assert stab["highest_sales"] >= stab["lowest_sales"]

    mix = classify_period_customer_mix(invdf, cutoff, period_days=30, inactive_gap_days=60)
    assert not mix["summary"].empty
    assert set(mix["detail"]["customer_type"]).issubset({"New", "Existing", "Reactivated"})
    assert round(float(mix["summary"]["sales"].sum()), 2) == round(float(mix["detail"]["period_sales"].sum()), 2)

    decomp = compute_growth_decomposition(
        invdf,
        lines,
        res["audit"]["trend_prior_months"],
        res["audit"]["trend_recent_months"],
    )
    assert decomp["available"] is True
    assert decomp["prior"]["active_customers"] > 0
    assert decomp["recent"]["avg_invoice_value"] > 0


def test_customer_lifecycle_classification_and_comparison():
    """Verify all lifecycle stages and multi-customer side-by-side comparison."""
    cust = pd.DataFrame(
        [
            {"code": "C_NEW", "customer_name": "New Med", "segment": "Developing customer", "total_sales": 2000.0, "invoice_count": 1, "invoices_per_month": 0.3, "avg_bill": 2000.0, "product_breadth": 3, "monthly_cv": 0.5, "prior3_sales": 0.0, "recent3_sales": 2000.0, "trend_pct": None, "behaviour_score": 60, "growth_score": 55, "last_purchase": "2026-10-25", "days_since": 8},
            {"code": "C_REAC", "customer_name": "React Med", "segment": "Growth customer", "total_sales": 5000.0, "invoice_count": 2, "invoices_per_month": 0.5, "avg_bill": 2500.0, "product_breadth": 5, "monthly_cv": 0.8, "prior3_sales": 0.0, "recent3_sales": 4000.0, "trend_pct": None, "behaviour_score": 68, "growth_score": 70, "last_purchase": "2026-10-20", "days_since": 13},
            {"code": "C_DORM", "customer_name": "Dorm Med", "segment": "Reactivation priority", "total_sales": 3000.0, "invoice_count": 2, "invoices_per_month": 0.4, "avg_bill": 1500.0, "product_breadth": 4, "monthly_cv": 0.9, "prior3_sales": 3000.0, "recent3_sales": 0.0, "trend_pct": -100.0, "behaviour_score": 30, "growth_score": 25, "last_purchase": "2026-07-01", "days_since": 124},
            {"code": "C_DECL", "customer_name": "Decl Med", "segment": "At-risk / nurture", "total_sales": 8000.0, "invoice_count": 6, "invoices_per_month": 1.0, "avg_bill": 1333.0, "product_breadth": 6, "monthly_cv": 0.4, "prior3_sales": 6000.0, "recent3_sales": 2000.0, "trend_pct": -66.7, "behaviour_score": 55, "growth_score": 40, "last_purchase": "2026-10-15", "days_since": 18},
            {"code": "C_GROW", "customer_name": "Grow Med", "segment": "Core regular", "total_sales": 12000.0, "invoice_count": 10, "invoices_per_month": 2.0, "avg_bill": 1200.0, "product_breadth": 12, "monthly_cv": 0.2, "prior3_sales": 4000.0, "recent3_sales": 8000.0, "trend_pct": 100.0, "behaviour_score": 90, "growth_score": 88, "last_purchase": "2026-10-30", "days_since": 3},
            {"code": "C_ACT", "customer_name": "Act Med", "segment": "Core regular", "total_sales": 9000.0, "invoice_count": 8, "invoices_per_month": 1.5, "avg_bill": 1125.0, "product_breadth": 10, "monthly_cv": 0.1, "prior3_sales": 4500.0, "recent3_sales": 4500.0, "trend_pct": 0.0, "behaviour_score": 85, "growth_score": 65, "last_purchase": "2026-10-28", "days_since": 5},
        ]
    )
    invdf = pd.DataFrame(
        [
            {"customer_code": "C_NEW", "invoice_date": "2026-10-25", "final_amount": 2000.0, "invoice_key": "1"},
            {"customer_code": "C_REAC", "invoice_date": "2026-05-01", "final_amount": 1000.0, "invoice_key": "2"},
            {"customer_code": "C_REAC", "invoice_date": "2026-10-20", "final_amount": 4000.0, "invoice_key": "3"},
            {"customer_code": "C_DORM", "invoice_date": "2026-07-01", "final_amount": 3000.0, "invoice_key": "4"},
            {"customer_code": "C_DECL", "invoice_date": "2026-06-01", "final_amount": 6000.0, "invoice_key": "5"},
            {"customer_code": "C_DECL", "invoice_date": "2026-07-20", "final_amount": 1000.0, "invoice_key": "5b"},
            {"customer_code": "C_DECL", "invoice_date": "2026-09-05", "final_amount": 1000.0, "invoice_key": "5c"},
            {"customer_code": "C_DECL", "invoice_date": "2026-10-15", "final_amount": 2000.0, "invoice_key": "6"},
            {"customer_code": "C_GROW", "invoice_date": "2026-06-01", "final_amount": 4000.0, "invoice_key": "7"},
            {"customer_code": "C_GROW", "invoice_date": "2026-07-20", "final_amount": 2000.0, "invoice_key": "7b"},
            {"customer_code": "C_GROW", "invoice_date": "2026-09-10", "final_amount": 2000.0, "invoice_key": "7c"},
            {"customer_code": "C_GROW", "invoice_date": "2026-10-30", "final_amount": 8000.0, "invoice_key": "8"},
            {"customer_code": "C_ACT", "invoice_date": "2026-06-01", "final_amount": 4500.0, "invoice_key": "9"},
            {"customer_code": "C_ACT", "invoice_date": "2026-07-20", "final_amount": 1500.0, "invoice_key": "9b"},
            {"customer_code": "C_ACT", "invoice_date": "2026-09-10", "final_amount": 1500.0, "invoice_key": "9c"},
            {"customer_code": "C_ACT", "invoice_date": "2026-10-28", "final_amount": 4500.0, "invoice_key": "10"},
        ]
    )
    lc = classify_customer_lifecycle(cust, invdf, "2026-11-02")
    stage_map = lc.set_index("code")["lifecycle_stage"].to_dict()
    assert stage_map == {
        "C_NEW": "New",
        "C_REAC": "Reactivated",
        "C_DORM": "Dormant",
        "C_DECL": "Declining",
        "C_GROW": "Growing",
        "C_ACT": "Active",
    }
    # Original behavioural segments remain preserved
    assert lc.set_index("code")["segment"].to_dict()["C_GROW"] == "Core regular"

    cmp_df = build_customer_comparison(lc, ["C_GROW", "C_DECL"])
    assert len(cmp_df) == 2
    assert "lifecycle_stage" in cmp_df.columns


def test_product_intelligence_matrix_and_approved_master_mapping(tmp_path: Path):
    """Verify product aggregation, customer-product matrix, insights, and manual master mapping."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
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

        prods = load_product_master(con, key)
        assert not prods.empty
        sample_code = str(res["invoice_lines"].iloc[0]["product_code"])
        save_product_master_mapping(
            con,
            snapshot_key=key,
            product_code=sample_code,
            category="Antibiotics",
            therapeutic_category="Anti-infective",
            brand="ApprovedBrand",
            manufacturer="ApprovedMfr",
            product_form="Tablet",
            strength="500mg",
            pack_size="10x10",
            acting_user_id=uid,
        )
        prods_after = load_product_master(con, key)
        updated = prods_after[prods_after["code"] == sample_code].iloc[0]
        assert updated["category"] == "Antibiotics"
        assert updated["brand"] == "ApprovedBrand"

        prod_df = compute_product_analysis(
            res["invoice_lines"], total_customers=len(res["customers"]), products_df=prods_after
        )
        assert not prod_df.empty
        assert "unreconciled_line_amount" in prod_df.columns
        assert prod_df.loc[prod_df["product_code"] == sample_code, "category"].iloc[0] == "Antibiotics"

        matrix = build_customer_product_matrix(
            res["invoice_lines"], res["customers"], top_n_products=10
        )
        assert len(matrix) == 143
        assert matrix.shape[1] == 11  # Customer + 10 products

        insights = identify_product_insights(prod_df, res["customers"], narrow_breadth_threshold=8)
        assert not insights["broad_reach"].empty
        assert not insights["narrow_breadth_customers"].empty
    finally:
        con.close()


def test_apptest_phase3_all_tabs_render_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify full Streamlit app including Sales & Product Intelligence renders with zero errors."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value("AdminPass#2026")
        at.text_input[3].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception, f"Phase 3 load raised: {[e.value for e in at.exception]}"
        assert not at.error, f"Phase 3 load error: {[e.value for e in at.error]}"

        at.radio(key="main_nav_section").set_value("Sales Intelligence").run()
        at.selectbox(key="sales_trend_granularity").select("Quarterly").run()
        assert not at.exception, f"Quarterly trend raised: {[e.value for e in at.exception]}"
    finally:
        st.cache_resource.clear()
