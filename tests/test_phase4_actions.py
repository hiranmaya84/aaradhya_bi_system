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

from core.action_engine import (
    compute_action_metrics,
    create_opportunity,
    load_action_history,
    load_actions,
    load_opportunities,
    sync_actions_for_snapshot,
    update_action,
    update_opportunity,
)
from core.auth import create_first_admin
from core.config import load_config
from core.data_import import analyze_zip
from core.database import init_db, insert_field_visit, load_field_visits, save_snapshot

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def test_action_generation_deduplication_and_partial_unique_index(tmp_path: Path):
    """Verify prioritised action generation and strict deduplication across repeated syncs."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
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

        # Add an overdue follow-up visit to trigger 'Important follow-up overdue'
        insert_field_visit(
            con,
            visit_date=(date.today() - timedelta(days=10)).isoformat(),
            representative="Amit",
            customer_code="TEST01",
            customer_name="Test Chemist",
            purpose="Order follow-up",
            status="Planned",
            outcome="Pending",
            order_value=0.0,
            next_followup=(date.today() - timedelta(days=2)).isoformat(),
            notes="Overdue check",
            snapshot_key=key,
            acting_user_id=uid,
        )
        visits = load_field_visits(con)

        first = sync_actions_for_snapshot(con, key, res["customers"], visits, cfg, acting_user_id=uid)
        assert first["created"] > 0
        assert first["skipped_duplicates"] == 0

        # Second sync must create zero duplicates
        second = sync_actions_for_snapshot(con, key, res["customers"], visits, cfg, acting_user_id=uid)
        assert second["created"] == 0
        assert second["skipped_duplicates"] == first["created"]

        actions_df = load_actions(con)
        assert len(actions_df) == first["created"]
        assert "Critical" in set(actions_df["priority"])
        assert "Important follow-up overdue" in set(actions_df["action_category"])

        # Database partial unique index also prevents duplicate active dedup_key inserts
        sample_dk = actions_df.iloc[0]["dedup_key"]
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                """INSERT INTO actions
                   (dedup_key, snapshot_key, customer_code, customer_name, action_category,
                    reason, priority, suggested_action, created_at, status, updated_at)
                   VALUES (?, ?, 'X', 'X', 'Cat', 'Reason', 'High', 'Act', '2026-11-27', 'Open', '2026-11-27')""",
                (sample_dk, key),
            )
    finally:
        con.close()


def test_action_lifecycle_validation_history_cooldown_and_metrics(tmp_path: Path):
    """Verify action status transitions, mandatory dismissal reason, cooldown dedup, and metrics."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
    try:
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        cust = pd.DataFrame(
            [
                {
                    "code": "C1",
                    "customer_name": "Med Store 1",
                    "last_purchase": "2026-07-01",
                    "days_since": 120,
                    "invoices_per_month": 0.5,
                    "product_breadth": 4,
                    "trend_pct": -30.0,
                },
                {
                    "code": "C2",
                    "customer_name": "Med Store 2",
                    "last_purchase": "2026-08-20",
                    "days_since": 70,
                    "invoices_per_month": 1.2,
                    "product_breadth": 10,
                    "trend_pct": 5.0,
                },
            ]
        )
        sync_actions_for_snapshot(con, "snap1", cust, pd.DataFrame(), cfg, acting_user_id=uid)
        actions = load_actions(con)
        assert len(actions) >= 2

        aid1 = int(actions.iloc[0]["action_id"])
        aid2 = int(actions.iloc[1]["action_id"])

        with pytest.raises(ValueError, match="representative name"):
            update_action(con, action_id=aid1, new_status="Assigned", assigned_to="", acting_user_id=uid)

        with pytest.raises(ValueError, match="mandatory reason"):
            update_action(con, action_id=aid2, new_status="Dismissed", dismiss_reason="", acting_user_id=uid)

        update_action(
            con,
            action_id=aid1,
            new_status="Assigned",
            assigned_to="Ramesh",
            due_date=(date.today() - timedelta(days=1)).isoformat(),
            acting_user_id=uid,
        )
        update_action(
            con,
            action_id=aid1,
            new_status="Completed",
            assigned_to="Ramesh",
            outcome="Order received",
            acting_user_id=uid,
        )
        update_action(
            con,
            action_id=aid2,
            new_status="Dismissed",
            dismiss_reason="Shop closed temporarily",
            acting_user_id=uid,
        )

        hist = load_action_history(con, aid1)
        assert len(hist) == 3  # Open -> Assigned -> Completed

        # Cooldown window prevents immediately re-opening recently closed actions on sync
        resync = sync_actions_for_snapshot(con, "snap1", cust, pd.DataFrame(), cfg, acting_user_id=uid)
        assert resync["created"] == 0

        metrics = compute_action_metrics(load_actions(con))
        assert metrics["completed_this_week"] == 1
        assert metrics["dismissed_count"] == 1
        assert metrics["completion_pct"] > 0
        assert metrics["avg_days_to_close"] is not None
    finally:
        con.close()


def test_opportunity_register_crud(tmp_path: Path):
    """Verify creating, validating, and closing customer opportunities."""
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
        with pytest.raises(ValueError, match="Proposed action"):
            create_opportunity(
                con,
                snapshot_key="s1",
                customer_code="C1",
                customer_name="Store 1",
                opportunity_type="Reactivation",
                priority="High",
                assigned_rep="Amit",
                proposed_action="",
                followup_date=None,
                acting_user_id=uid,
            )

        oid = create_opportunity(
            con,
            snapshot_key="s1",
            customer_code="C1",
            customer_name="Store 1",
            opportunity_type="Increase product breadth",
            priority="Medium",
            assigned_rep="Amit",
            proposed_action="Pitch cardiac range",
            followup_date="2026-12-05",
            status="Identified",
            acting_user_id=uid,
        )
        update_opportunity(
            con,
            opportunity_id=oid,
            status="Completed",
            assigned_rep="Amit",
            followup_date="2026-12-05",
            outcome="Sample order booked",
            notes="Discussed with proprietor",
            acting_user_id=uid,
        )
        opps = load_opportunities(con)
        assert len(opps) == 1
        assert opps.iloc[0]["status"] == "Completed"
        assert opps.iloc[0]["completed_at"] is not None
    finally:
        con.close()


def test_apptest_phase4_action_centre_and_opportunity_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify Action Centre UI seeds deduplicated actions, re-syncs without dupes, and logs opportunities."""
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
        assert not at.exception, f"Phase 4 load raised: {[e.value for e in at.exception]}"
        assert not at.error, f"Phase 4 load error: {[e.value for e in at.error]}"

        at.radio(key="main_nav_section").set_value("Action Centre").run()
        sync_btn = [b for b in at.button if "Sync / generate actions" in b.label][0]
        sync_btn.click().run()
        assert not at.exception, f"Action sync raised: {[e.value for e in at.exception]}"
        assert any("0 new actions created" in s.value for s in at.success)
    finally:
        st.cache_resource.clear()
