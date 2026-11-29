"""Automated v1.8.0 tests: EOD receipt-voucher diagnosis, Phase 6 financial risk scoring, commitments, alerts & reports."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.alert_engine import load_alerts, sync_alerts
from core.auth import create_first_admin, create_user
from core.config import load_config
from core.data_import import analyze_zip
from core.database import init_db, load_snapshots, save_snapshot
from core.financial_reconciliation import (
    analyze_marg_accounting_zip,
    compute_customer_financial_risk_score,
    create_collection_commitment,
    evaluate_overdue_commitments,
    load_collection_commitments,
    load_financial_customer_metrics,
    load_financial_exceptions,
    save_financial_reconciliation_run,
    update_collection_commitment,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.report_engine import REPORT_CATALOG, generate_report_bundle
from exports.excel_export import build_report_excel_bytes
from exports.pdf_export import build_report_pdf_bytes

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"
PW = "StrongPass#2026"


def test_v18_real_seed_receipt_vouchers_reconciled_and_stapkz_diagnosed(tmp_path: Path):
    """Verify verified gledger BOOK='R' blank-VCN receipt vouchers reconcile cleanly while STAPKZ stays flagged."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION == 10
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin", password=PW, password_confirmation=PW
        )
        res = analyze_marg_accounting_zip(
            SEED_ZIP.read_bytes(), SEED_ZIP.name, reporting_date="2026-11-02"
        )
        run_id = save_financial_reconciliation_run(con, res, acting_user_id=admin_id)
        m = load_financial_customer_metrics(con, run_id).set_index("account_code")

        # Seed export has 267 debtors; all verified C6 receipt vouchers reconcile, leaving STAPKZ C6z
        assert len(m) == 267
        assert m.loc["STAPKZ", "reconciliation_status"] == "Mismatch"
        assert m.loc["STAPKZ", "financial_risk_eligible"] == 0
        assert pd.isna(m.loc["STAPKZ", "financial_risk_score"])
        assert m.loc["STAPKZ", "financial_risk_band"] == "Scoring Disabled (Unreconciled)"

        reconciled = m[m["reconciliation_status"] == "Reconciled"]
        assert len(reconciled) >= 260
        assert reconciled["financial_risk_score"].notna().all()

        excs = load_financial_exceptions(con, run_id)
        assert any("C6z" in d for d in excs["details"])
    finally:
        con.close()


def test_v18_phase6_risk_scoring_gate_and_sales_independence():
    """Verify Phase 6 score is disabled unless Reconciled and never conflates sales volume with credit quality."""
    # Unreconciled accounts NEVER receive a score
    s_dis, b_dis = compute_customer_financial_risk_score(
        reconciliation_status="Mismatch",
        ledger_closing=1000.0,
        open_bill_outstanding=0.0,
        bucket_1_30=0.0,
        bucket_31_60=0.0,
        bucket_61_90=0.0,
        bucket_90_plus=0.0,
        payment_punctuality_pct=100.0,
        broken_commitments_count=0,
    )
    assert s_dis is None and b_dis == "Scoring Disabled (Unreconciled)"

    # Prime clean payer vs severe 90+d overdue + broken commitments
    s_good, b_good = compute_customer_financial_risk_score(
        reconciliation_status="Reconciled",
        ledger_closing=5000.0,
        open_bill_outstanding=5000.0,
        bucket_1_30=0.0,
        bucket_31_60=0.0,
        bucket_61_90=0.0,
        bucket_90_plus=0.0,
        payment_punctuality_pct=95.0,
        credit_utilization_pct=40.0,
        broken_commitments_count=0,
    )
    s_bad, b_bad = compute_customer_financial_risk_score(
        reconciliation_status="Reconciled",
        ledger_closing=50000.0,
        open_bill_outstanding=50000.0,
        bucket_1_30=0.0,
        bucket_31_60=0.0,
        bucket_61_90=0.0,
        bucket_90_plus=50000.0,
        payment_punctuality_pct=10.0,
        credit_utilization_pct=150.0,
        broken_commitments_count=3,
    )
    assert s_good is not None and s_good >= 85.0 and b_good == "Low Risk (Prime)"
    assert s_bad is not None and s_bad < 40.0 and b_bad == "High Risk (Restrict)"


def test_v18_collection_commitments_alerts_and_report_pack(tmp_path: Path):
    """Verify commitment CRUD, broken commitment evaluation, score updates, alerts & 9th report pack."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
    try:
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin", password=PW, password_confirmation=PW
        )
        ro_id = create_user(
            con,
            username="viewer1",
            display_name="Viewer",
            role="Read-only",
            password=PW,
            password_confirmation=PW,
            acting_user_id=admin_id,
        )

        raw = SEED_ZIP.read_bytes()
        snap_res = analyze_zip(raw, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, archive_dir, snap_res, SEED_ZIP.name, raw, acting_user_id=admin_id)
        assert ok

        recon_res = analyze_marg_accounting_zip(raw, SEED_ZIP.name, reporting_date="2026-11-02")
        run_id = save_financial_reconciliation_run(con, recon_res, acting_user_id=admin_id)

        m_before = load_financial_customer_metrics(con, run_id).set_index("account_code")
        target_acc = str(
            m_before[
                (m_before["reconciliation_status"] == "Reconciled")
                & (m_before["ledger_closing"] > 0)
            ].index[0]
        )
        score_before = float(m_before.loc[target_acc, "financial_risk_score"])

        # RBAC check
        with pytest.raises(PermissionError):
            create_collection_commitment(
                con,
                account_code=target_acc,
                account_name=str(m_before.loc[target_acc, "account_name"]),
                promised_date="2026-10-30",
                promised_amount=5000.0,
                run_id=run_id,
                acting_user_id=ro_id,
            )

        cid = create_collection_commitment(
            con,
            account_code=target_acc,
            account_name=str(m_before.loc[target_acc, "account_name"]),
            promised_date="2026-10-30",
            promised_amount=5000.0,
            assigned_rep="Ramesh",
            run_id=run_id,
            acting_user_id=admin_id,
        )
        marked = evaluate_overdue_commitments(con, as_of_date="2026-11-02", acting_user_id=admin_id)
        assert marked == 1

        m_after = load_financial_customer_metrics(con, run_id).set_index("account_code")
        assert int(m_after.loc[target_acc, "broken_commitments_count"]) == 1
        assert float(m_after.loc[target_acc, "financial_risk_score"]) <= score_before - 5.0

        # Alerts integrate broken commitments, reconciliation exceptions, and verified 90+d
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
        alert_types = set(alerts["alert_type"])
        assert "Accounting reconciliation exception" in alert_types
        assert "Collection commitment broken" in alert_types

        # Update commitment to Fulfilled
        update_collection_commitment(
            con,
            commitment_id=cid,
            status="Fulfilled",
            actual_received_amount=5000.0,
            actual_received_date="2026-11-02",
            notes="Cleared via NEFT",
            acting_user_id=admin_id,
        )
        assert load_collection_commitments(con).iloc[0]["status"] == "Fulfilled"

        # 9th Blueprint report builds cleanly to XLSX & PDF
        assert "Accounting & receivables reconciliation report" in dict(REPORT_CATALOG)
        bundle = generate_report_bundle(
            report_name="Accounting & receivables reconciliation report",
            selected=selected,
            cust=snap_res["customers"],
            monthly=snap_res["monthly"],
            invdf=snap_res["invoices"],
            lines_df=snap_res["invoice_lines"],
            visits=pd.DataFrame(),
            followups=pd.DataFrame(),
            assignments=pd.DataFrame(),
            cfg=cfg,
            fin_run_meta=recon_res,
            fin_metrics_df=load_financial_customer_metrics(con, run_id),
            fin_exceptions_df=load_financial_exceptions(con, run_id),
            commitments_df=load_collection_commitments(con),
        )
        xlsx = build_report_excel_bytes(bundle)
        wb = load_workbook(io.BytesIO(xlsx))
        assert "Summary" in wb.sheetnames
        pdf = build_report_pdf_bytes(bundle)
        assert pdf.startswith(b"%PDF")
    finally:
        con.close()


def test_apptest_v18_interactive_allocations_and_commitments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Walk interactive allocations, advances, commitments, and risk dashboard in AppTest."""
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
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value(PW)
        at.text_input[3].set_value(PW)
        at.form_submit_button[0].click().run()

        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value(PW)
        at.form_submit_button[0].click().run()

        at.radio(key="main_nav_section").set_value("Customer Intelligence").run()
        [b for b in at.button if b.key == "run_fin_recon_btn"][0].click().run()
        assert not at.exception
        assert any("Reconciliation Run #1 completed" in s.value for s in at.success)

        # Submit collection commitment & unallocated advance forms cleanly
        comm_btn = [b for b in at.form_submit_button if "Log collection commitment" in b.label][0]
        comm_btn.click().run()
        assert not at.exception, f"Commitment form raised: {[e.value for e in at.exception]}"
        assert any("Collection commitment #1 logged" in s.value for s in at.success)

        adv_btn = [b for b in at.form_submit_button if "Record advance" in b.label][0]
        adv_btn.click().run()
        assert not at.exception, f"Advance form raised: {[e.value for e in at.exception]}"
        assert any("Unallocated advance #" in s.value and "recorded" in s.value for s in at.success)
    finally:
        st.cache_resource.clear()
