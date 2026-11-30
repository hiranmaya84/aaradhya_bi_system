"""Automated unit, security, and AppTest verification for v1.7 features."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.alert_engine import load_alerts, sync_alerts
from core.auth import create_first_admin, create_user
from core.config import load_config
from core.data_import import analyze_zip
from core.database import init_db, insert_field_visit, load_snapshots, save_customer_assignment, save_snapshot
from core.ledger_reconciliation import (
    delete_ledger_import,
    load_customer_receivables,
    load_ledger_imports,
    parse_and_reconcile_ledger,
    save_ledger_reconciliation,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.product_calculations import (
    compute_cross_sell_gaps,
    compute_product_basket_affinity,
    compute_product_repeat_stability,
)
from core.sales_calculations import compute_customer_reorder_cadence
from core.target_engine import (
    compute_target_attainment,
    delete_sales_target,
    load_sales_targets,
    upsert_sales_target,
)

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"
PW = "StrongPass#2026"


def test_v17_migration_and_reorder_cadence(tmp_path: Path):
    """Verify schema v7 tables and per-customer reorder cadence / early churn calculations."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION >= 11
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert {"sales_targets", "ledger_imports", "customer_receivables"}.issubset(tables)

        cust = pd.DataFrame(
            [
                {"code": "C_CHURN", "customer_name": "Churn Chemist", "segment": "Core regular", "total_sales": 30000.0, "last_purchase": "2026-09-01", "days_since": 62},
                {"code": "C_DUE", "customer_name": "Due Chemist", "segment": "Core regular", "total_sales": 20000.0, "last_purchase": "2026-10-18", "days_since": 15},
                {"code": "C_NEW", "customer_name": "New Chemist", "segment": "Developing customer", "total_sales": 3000.0, "last_purchase": "2026-10-25", "days_since": 8},
            ]
        )
        # Same-day split bills for C_CHURN on 2026-08-02 collapse to 1 order date
        invdf = pd.DataFrame(
            [
                {"customer_code": "C_CHURN", "invoice_date": "2026-07-03", "final_amount": 5000.0},
                {"customer_code": "C_CHURN", "invoice_date": "2026-07-18", "final_amount": 5000.0},
                {"customer_code": "C_CHURN", "invoice_date": "2026-08-02", "final_amount": 2500.0},
                {"customer_code": "C_CHURN", "invoice_date": "2026-08-02", "final_amount": 2500.0},
                {"customer_code": "C_CHURN", "invoice_date": "2026-08-17", "final_amount": 5000.0},
                {"customer_code": "C_CHURN", "invoice_date": "2026-09-01", "final_amount": 10000.0},
                {"customer_code": "C_DUE", "invoice_date": "2026-09-18", "final_amount": 6000.0},
                {"customer_code": "C_DUE", "invoice_date": "2026-10-03", "final_amount": 7000.0},
                {"customer_code": "C_DUE", "invoice_date": "2026-10-18", "final_amount": 7000.0},
                {"customer_code": "C_NEW", "invoice_date": "2026-10-25", "final_amount": 3000.0},
            ]
        )
        res = compute_customer_reorder_cadence(
            cust, invdf, "2026-11-02", overdue_factor=1.5, min_invoices=3
        )
        detail = res["detail"].set_index("code")
        assert detail.loc["C_CHURN", "median_cycle_days"] == 15.0
        assert detail.loc["C_CHURN", "cadence_status"] == "Early churn risk"
        assert detail.loc["C_DUE", "cadence_status"] == "Due soon"
        assert detail.loc["C_NEW", "cadence_status"] == "Insufficient history"
        assert res["summary"]["early_churn_risk"] == 1
        assert res["summary"]["eligible_repeat_customers"] == 2

        # Real seed ZIP cadence verification
        seed_res = analyze_zip(SEED_ZIP.read_bytes(), SEED_ZIP.name)
        seed_cad = compute_customer_reorder_cadence(
            seed_res["customers"], seed_res["invoices"], seed_res["cutoff"]
        )
        assert seed_cad["summary"]["eligible_repeat_customers"] > 0
        assert len(seed_cad["detail"]) == 143
    finally:
        con.close()


def test_v17_product_stability_basket_affinity_and_cross_sell():
    """Verify SKU repeat stability, basket support/confidence/lift, and conservative cross-sell gaps."""
    cust = pd.DataFrame(
        [
            {"code": "C1", "customer_name": "Alpha Med", "segment": "Core regular", "total_sales": 25000.0},
            {"code": "C2", "customer_name": "Beta Med", "segment": "Core regular", "total_sales": 20000.0},
            {"code": "C3", "customer_name": "Gamma Med", "segment": "Growth customer", "total_sales": 15000.0},
        ]
    )
    # 5 invoices: I1..I3 contain P1+P2 across 4 distinct months; C3 buys P1 twice (I4, I5) without P2
    lines = pd.DataFrame(
        [
            {"invoice_key": "I1", "customer_code": "C1", "invoice_date": "2026-04-10", "product_code": "P1", "product_name": "Prod 1", "line_amount": 500.0},
            {"invoice_key": "I1", "customer_code": "C1", "invoice_date": "2026-04-10", "product_code": "P2", "product_name": "Prod 2", "line_amount": 400.0},
            {"invoice_key": "I2", "customer_code": "C1", "invoice_date": "2026-05-12", "product_code": "P1", "product_name": "Prod 1", "line_amount": 500.0},
            {"invoice_key": "I2", "customer_code": "C1", "invoice_date": "2026-05-12", "product_code": "P2", "product_name": "Prod 2", "line_amount": 400.0},
            {"invoice_key": "I3", "customer_code": "C2", "invoice_date": "2026-06-15", "product_code": "P1", "product_name": "Prod 1", "line_amount": 500.0},
            {"invoice_key": "I3", "customer_code": "C2", "invoice_date": "2026-06-15", "product_code": "P2", "product_name": "Prod 2", "line_amount": 400.0},
            {"invoice_key": "I4", "customer_code": "C3", "invoice_date": "2026-07-18", "product_code": "P1", "product_name": "Prod 1", "line_amount": 500.0},
            {"invoice_key": "I5", "customer_code": "C3", "invoice_date": "2026-08-20", "product_code": "P1", "product_name": "Prod 1", "line_amount": 500.0},
            {"invoice_key": "I6", "customer_code": "C2", "invoice_date": "2026-08-22", "product_code": "P3", "product_name": "Prod 3", "line_amount": 300.0},
        ]
    )
    stab = compute_product_repeat_stability(lines, min_customers=2).set_index("product_code")
    assert stab.loc["P1", "repeat_customers"] == 2
    assert stab.loc["P1", "stability_band"] == "Core anchor SKU"

    aff = compute_product_basket_affinity(lines, min_co_invoices=3, top_n=10)
    assert len(aff) == 1
    assert aff.iloc[0]["co_invoices"] == 3
    assert aff.iloc[0]["lift"] > 1.0

    gaps = compute_cross_sell_gaps(lines, cust, aff, min_confidence_pct=40.0, min_lift=1.1)
    assert len(gaps) == 1
    assert gaps.iloc[0]["customer_code"] == "C3"
    assert gaps.iloc[0]["companion_product_code"] == "P2"


def test_v17_sales_targets_rbac_and_mdis_final_attainment(tmp_path: Path):
    """Verify Monthly/Quarterly sales targets, RBAC manage_targets gate, and mdis.FINAL attribution."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    try:
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin", password=PW, password_confirmation=PW
        )
        mgr_id = create_user(
            con,
            username="mgr1",
            display_name="Manager",
            role="Sales Manager",
            password=PW,
            password_confirmation=PW,
            acting_user_id=admin_id,
        )
        rep_id = create_user(
            con,
            username="rep1",
            display_name="Rep",
            role="Sales Representative",
            password=PW,
            password_confirmation=PW,
            acting_user_id=admin_id,
        )

        # Sales Representative cannot mutate targets
        with pytest.raises(PermissionError):
            upsert_sales_target(
                con,
                target_scope="Representative",
                scope_value="Ramesh",
                period_type="Monthly",
                period_label="2026-10",
                target_sales=50000.0,
                acting_user_id=rep_id,
            )

        save_customer_assignment(
            con, customer_code="C1", assigned_rep="Ramesh", territory="Padampur", acting_user_id=mgr_id
        )
        insert_field_visit(
            con,
            visit_date="2026-10-12",
            representative="Ramesh",
            customer_code="C1",
            customer_name="Chem 1",
            purpose="Order follow-up",
            status="Completed",
            outcome="Order received",
            order_value=25000.0,
            next_followup=None,
            notes="Visited",
            snapshot_key="s1",
            territory="Padampur",
            acting_user_id=rep_id,
        )

        tid_m = upsert_sales_target(
            con,
            target_scope="Representative",
            scope_value="Ramesh",
            period_type="Monthly",
            period_label="2026-10",
            target_sales=40000.0,
            target_visits=2,
            acting_user_id=mgr_id,
        )
        tid_q = upsert_sales_target(
            con,
            target_scope="Territory",
            scope_value="Padampur",
            period_type="Quarterly",
            period_label="2026-Q4",
            target_sales=50000.0,
            target_visits=1,
            acting_user_id=mgr_id,
        )
        assert tid_m > 0 and tid_q > 0

        invdf = pd.DataFrame(
            [
                {"customer_code": "C1", "invoice_date": "2026-10-15", "final_amount": 36000.0},
                {"customer_code": "C1", "invoice_date": "2026-11-05", "final_amount": 18000.0},
                {"customer_code": "UNASSIGNED", "invoice_date": "2026-10-20", "final_amount": 99000.0},
            ]
        )
        targets = load_sales_targets(con)
        asgn = pd.read_sql_query("SELECT customer_code, assigned_rep, territory FROM customer_assignments", con)
        visits = pd.read_sql_query("SELECT visit_date, representative, territory, status FROM field_visits", con)
        att = compute_target_attainment(targets, invdf, asgn, visits).set_index("target_id")

        assert att.loc[tid_m, "actual_sales_final"] == 36000.0
        assert att.loc[tid_m, "attainment_pct"] == 90.0
        assert att.loc[tid_m, "status_band"] == "On pace / Near target"
        assert att.loc[tid_m, "completed_visits"] == 1

        assert att.loc[tid_q, "actual_sales_final"] == 54000.0
        assert att.loc[tid_q, "status_band"] == "Achieved"

        delete_sales_target(con, tid_m, acting_user_id=mgr_id)
        assert len(load_sales_targets(con)) == 1
    finally:
        con.close()


def test_v17_ledger_reconciliation_ageing_and_alerts(tmp_path: Path):
    """Verify Marg Outstanding/Ledger parsing, AKYK exclusion, ageing buckets, alerts & RBAC."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
    try:
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin", password=PW, password_confirmation=PW
        )
        rep_id = create_user(
            con,
            username="rep1",
            display_name="Rep",
            role="Sales Representative",
            password=PW,
            password_confirmation=PW,
            acting_user_id=admin_id,
        )
        raw_snap = SEED_ZIP.read_bytes()
        snap_res = analyze_zip(raw_snap, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, archive_dir, snap_res, SEED_ZIP.name, raw_snap, acting_user_id=admin_id)
        assert ok

        sample_cust = str(
            snap_res["customers"][snap_res["customers"]["total_sales"] > 0].iloc[0]["code"]
        )
        csv_text = (
            "CODEP,PARNAM,DATE,BALANCE\n"
            f"{sample_cust},Matched Store,01-07-2026,15000\n"
            f"{sample_cust},Matched Store,25-10-2026,5000\n"
            "AKYK,CASH SALE,01-01-2026,99999\n"
            "UNKNOWN_P,Unmatched Shop,15-10-2026,4000\n"
        ).encode("utf-8")

        rec = parse_and_reconcile_ledger(
            csv_text,
            "marg_outstanding.csv",
            as_of_date="2026-11-02",
            snapshot_key=snap_key,
            cust_df=snap_res["customers"],
        )
        assert rec["total_outstanding"] == 24000.0
        assert "AKYK" not in set(rec["receivables"]["customer_code"])
        row_m = rec["receivables"][rec["receivables"]["customer_code"] == sample_cust].iloc[0]
        assert row_m["bucket_90_plus"] == 15000.0
        assert row_m["bucket_0_30"] == 5000.0
        assert row_m["credit_risk_band"] == "Critical overdue (90+d)"
        assert row_m["reconciliation_status"] == "Matched"

        with pytest.raises(PermissionError):
            save_ledger_reconciliation(con, rec, acting_user_id=rep_id)

        lid = save_ledger_reconciliation(con, rec, acting_user_id=admin_id)
        assert lid > 0
        assert len(load_ledger_imports(con)) == 1
        assert len(load_customer_receivables(con, lid)) == 2

        # Duplicate checksum + as_of_date rejected
        with pytest.raises(ValueError, match="duplicate"):
            save_ledger_reconciliation(con, rec, acting_user_id=admin_id)

        # Alerts integrate 90+d ledger overdue automatically
        selected = load_snapshots(con).iloc[0]
        sync_alerts(
            con,
            snapshot_row=selected,
            cust=snap_res["customers"],
            monthly=snap_res["monthly"],
            invdf=snap_res["invoices"],
            visits=pd.DataFrame(),
            followups=pd.DataFrame(),
            import_audit_df=pd.DataFrame(),
            cfg=cfg,
        )
        alerts = load_alerts(con, active_only=True)
        assert "Receivables 90+ days overdue" in set(alerts["alert_type"])

        with pytest.raises(PermissionError):
            delete_ledger_import(con, lid, acting_user_id=rep_id)
        delete_ledger_import(con, lid, acting_user_id=admin_id)
        assert load_ledger_imports(con).empty
    finally:
        con.close()


def test_apptest_v17_new_tabs_render_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end AppTest verifying AUTH-02 flow and all new v1.7 sub-tabs render cleanly."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert any("Initial Administrator Setup Required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value(PW)
        at.text_input[3].set_value(PW)
        at.form_submit_button[0].click().run()

        # AUTH-02 strict return to login screen after first admin setup
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value(PW)
        at.form_submit_button[0].click().run()
        assert not at.exception

        for sec in (
            "Customer Intelligence",
            "Product Intelligence",
            "Sales Team & Territory",
            "Data & Audit Centre",
            "Settings & Administration",
        ):
            at.radio(key="main_nav_section").set_value(sec).run()
            assert not at.exception, f"{sec} raised: {[e.value for e in at.exception]}"
            assert not at.error, f"{sec} error: {[e.value for e in at.error]}"
    finally:
        st.cache_resource.clear()
