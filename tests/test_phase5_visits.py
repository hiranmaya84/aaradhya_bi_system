import sqlite3
import sys
from datetime import date, timedelta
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
    init_db,
    insert_field_visit,
    load_customer_assignments,
    load_field_visits,
    load_invoices,
    load_visit_followups,
    save_customer_assignment,
    save_snapshot,
    update_field_visit,
    update_visit_followup,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.sales_calculations import (
    STANDARD_VISIT_OUTCOMES,
    compute_rep_activity_dashboard,
    compute_territory_coverage,
    compute_visit_conversion,
)

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def test_visit_assignments_followups_and_closure(tmp_path: Path):
    """Verify customer assignments, visit creation/completion, and follow-up closure sync."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )

        save_customer_assignment(
            con,
            customer_code="C1",
            assigned_rep="Ramesh",
            territory="Padampur · Main Road",
            acting_user_id=uid,
        )
        asgn = load_customer_assignments(con)
        assert len(asgn) == 1
        assert asgn.iloc[0]["assigned_rep"] == "Ramesh"

        vid = insert_field_visit(
            con,
            visit_date="2026-10-01",
            representative="Ramesh",
            customer_code="C1",
            customer_name="Med Store 1",
            purpose="Replenishment discussion",
            status="Planned",
            outcome="Pending",
            order_value=0.0,
            next_followup="2026-10-08",
            notes="Scheduled check-in",
            snapshot_key="snap1",
            territory="Padampur · Main Road",
            priority="High",
            acting_user_id=uid,
        )
        assert vid > 0

        fups = load_visit_followups(con)
        assert len(fups) == 1
        assert fups.iloc[0]["status"] == "Pending"
        fid = int(fups.iloc[0]["followup_id"])

        update_field_visit(
            con,
            visit_id=vid,
            status="Completed",
            outcome="Order received",
            order_value=3500.0,
            notes="Order booked during visit",
            acting_user_id=uid,
        )
        update_visit_followup(
            con,
            followup_id=fid,
            status="Completed",
            assigned_to="Ramesh",
            followup_date="2026-10-08",
            priority="High",
            notes="Follow-up closed",
            closure_date="2026-10-08",
            acting_user_id=uid,
        )
        v_row = load_field_visits(con).iloc[0]
        assert v_row["status"] == "Completed"
        assert v_row["outcome"] == "Order received"
        assert v_row["followup_status"] == "Completed"
        assert v_row["followup_closed_at"] == "2026-10-08"
    finally:
        con.close()


def test_conversion_breakdowns_and_rep_activity_dashboard():
    """Verify conversion by purpose, territory, rep, avg days to purchase, and rep dashboard."""
    invdf = pd.DataFrame(
        [
            {"customer_code": "C1", "invoice_date": "2026-10-10", "final_amount": 4000.0, "invoice_key": "I1"},
            {"customer_code": "C2", "invoice_date": "2026-10-20", "final_amount": 1500.0, "invoice_key": "I2"},
        ]
    )
    visits = pd.DataFrame(
        [
            {
                "visit_id": 1,
                "visit_date": "2026-10-05",
                "representative": "Rep A",
                "customer_code": "C1",
                "customer_name": "Chemist 1",
                "territory": "Padampur",
                "purpose": "Order follow-up",
                "status": "Completed",
                "outcome": "Order received",
                "order_value": 4000.0,
            },
            {
                "visit_id": 2,
                "visit_date": "2026-10-06",
                "representative": "Rep B",
                "customer_code": "C3",
                "customer_name": "Chemist 3",
                "territory": "Bargarh",
                "purpose": "Reactivation / dormant customer",
                "status": "Completed",
                "outcome": "Follow-up required",
                "order_value": 0.0,
            },
            {
                "visit_id": 3,
                "visit_date": "2026-10-01",
                "representative": "Rep A",
                "customer_code": "C2",
                "customer_name": "Chemist 2",
                "territory": "Padampur",
                "purpose": "Routine relationship visit",
                "status": "Planned",
                "outcome": "Pending",
                "order_value": 0.0,
            },
        ]
    )
    followups = pd.DataFrame(
        [
            {"followup_id": 1, "assigned_to": "Rep A", "status": "Completed"},
            {"followup_id": 2, "assigned_to": "Rep B", "status": "Pending"},
        ]
    )

    comp = visits[visits["status"] == "Completed"]
    conv = compute_visit_conversion(invdf, comp, cutoff_date="2026-11-02", lookahead_days=14)
    assert conv["total_visits"] == 2
    assert conv["converted"] == 1
    assert conv["avg_days_to_purchase"] == 5.0
    assert len(conv["purpose_summary"]) == 2
    assert len(conv["territory_summary"]) == 2
    assert len(conv["rep_summary"]) == 2

    dash = compute_rep_activity_dashboard(visits, followups, conv, today=date(2026, 10, 15))
    rep_a = dash[dash["representative"] == "Rep A"].iloc[0]
    assert rep_a["visits_completed"] == 1
    assert rep_a["visits_planned"] == 1
    assert rep_a["visits_overdue"] == 1
    assert rep_a["followups_completed"] == 1
    assert rep_a["recorded_sales_following_visits"] == 4000.0

    # Territory coverage merges assignments cleanly
    cust = pd.DataFrame(
        [{"code": "C1", "customer_name": "Chemist 1", "city": "", "area": "", "total_sales": 4000.0, "invoice_count": 1, "segment": "Core regular", "growth_score": 80}]
    )
    asgn = pd.DataFrame([{"customer_code": "C1", "assigned_rep": "Rep A", "territory": "Padampur West"}])
    cov, area = compute_territory_coverage(cust, comp, today=date(2026, 10, 15), assignments=asgn)
    assert cov.iloc[0]["assigned_rep"] == "Rep A"
    assert cov.iloc[0]["territory"] == "Padampur West"
    assert "Order received" in STANDARD_VISIT_OUTCOMES


def test_apptest_phase5_visits_followups_and_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify Phase 5 Field visits, follow-up closure, conversion, and coverage UI in AppTest."""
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
        con = init_db(db_path, data_dir, archive_dir, backup_dir)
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
        inv = load_invoices(con, key)
        c_code = str(inv.iloc[0]["customer_code"])
        v_dt = (pd.Timestamp(inv.iloc[0]["invoice_date"]) - timedelta(days=1)).strftime("%Y-%m-%d")
        insert_field_visit(
            con,
            visit_date=v_dt,
            representative="Suresh",
            customer_code=c_code,
            customer_name="Sample Chemist",
            purpose="Replenishment discussion",
            status="Completed",
            outcome="Order received",
            order_value=2000.0,
            next_followup="2026-11-10",
            notes="Phase 5 UI check",
            snapshot_key=key,
            territory="Padampur",
            priority="High",
            acting_user_id=uid,
        )
        con.close()

        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        at.radio(key="main_nav_section").set_value("Sales Team & Territory").run()
        assert not at.exception, f"Phase 5 UI raised: {[e.value for e in at.exception]}"
        assert not at.error, f"Phase 5 UI error: {[e.value for e in at.error]}"
    finally:
        st.cache_resource.clear()
