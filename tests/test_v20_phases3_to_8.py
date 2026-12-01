"""v2.0.0 Acceptance Tests covering Phases 3-8: Sales Cycles, Rep Scorecard, Collection Centre, Command Centre & Security."""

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

from core.auth import create_first_admin, create_user
from core.command_centre import (
    build_command_centre_snapshot,
    build_daily_briefing_text,
    load_bi_action_log,
    load_bi_alerts,
    load_bi_targets,
    sync_bi_alerts,
    update_bi_alert_status,
    upsert_bi_target,
)
from core.config import load_config
from core.data_import import analyze_zip
from core.database import (
    init_db,
    insert_field_visit,
    load_customer_assignments,
    load_customers,
    load_field_visits,
    load_invoice_lines,
    load_invoices,
    load_snapshots,
    load_visit_followups,
    save_customer_assignment,
    save_snapshot,
)
from core.financial_reconciliation import (
    analyze_marg_accounting_zip,
    compute_collection_action_summary,
    create_collection_commitment,
    load_collection_commitments,
    load_financial_account_controls,
    load_financial_customer_metrics,
    save_financial_reconciliation_run,
)
from core.inventory_intelligence import (
    analyze_marg_inventory_zip,
    load_inventory_batches,
    load_inventory_products,
    save_inventory_for_snapshot,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.rep_intelligence import (
    classify_rep_band,
    compute_rep_scorecard,
    filter_dataframe_for_rep_role,
    save_rep_performance_metrics,
)
from core.sales_calculations import (
    classify_cycle_confidence,
    compute_sales_concentration,
    compute_sales_trends,
    load_customer_sales_cycles,
    load_sales_metrics,
    sync_phase3_sales_and_cycles,
)
from core.target_engine import upsert_sales_target

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"
STRONG_PW = "StrongPass#2026"


def test_phases_3_to_8_engines_command_centre_and_permissions(tmp_path: Path):
    """Verify P3..P7 engines: cycles, rep scorecard normalization, collection gates, command centre dedup & RBAC."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION >= 12
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin One", password=STRONG_PW, password_confirmation=STRONG_PW
        )
        rep_id = create_user(
            con,
            username="ramesh",
            display_name="Ramesh",
            role="Sales Representative",
            password=STRONG_PW,
            password_confirmation=STRONG_PW,
            acting_user_id=admin_id,
        )
        ro_id = create_user(
            con,
            username="viewer1",
            display_name="Viewer",
            role="Read-only",
            password=STRONG_PW,
            password_confirmation=STRONG_PW,
            acting_user_id=admin_id,
        )

        raw = SEED_ZIP.read_bytes()
        res = analyze_zip(raw, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=admin_id)
        assert ok

        sel = load_snapshots(con).iloc[0]
        cust = load_customers(con, snap_key)
        invdf = load_invoices(con, snap_key)
        lines_df = load_invoice_lines(con, snap_key)

        # Phase 3 checks (P3-08, P3-12..15)
        assert classify_cycle_confidence(2, 0.2) == "Insufficient"
        assert classify_cycle_confidence(7, 0.3) == "High"
        assert classify_cycle_confidence(5, 0.6) == "Medium"
        assert classify_cycle_confidence(3, 0.9) == "Low"

        conc = compute_sales_concentration(cust)
        assert "top_5_share_pct" in conc and conc["top_5_share_pct"] <= conc["top_10_share_pct"] <= conc["top_20_share_pct"]
        assert "AKYK" not in set(cust["code"])

        zero_prior_inv = pd.DataFrame(
            [
                {"invoice_key": "k1", "customer_code": "C1", "invoice_date": "2026-10-10", "final_amount": 0.0},
                {"invoice_key": "k2", "customer_code": "C1", "invoice_date": "2026-11-15", "final_amount": 500.0},
            ]
        )
        tr_zero = compute_sales_trends(zero_prior_inv, "2026-11-30")
        assert tr_zero["ytd_summary"]["mom_growth_pct"] is None  # P3-08: N/A rather than infinity

        p3_counts = sync_phase3_sales_and_cycles(
            con,
            snapshot_key=snap_key,
            cust_df=cust,
            invdf=invdf,
            lines_df=lines_df,
            cutoff_date=str(sel.cutoff_date),
            run_by="admin1",
        )
        assert p3_counts["sales_metrics"] > 0
        assert p3_counts["customer_sales_cycles"] == len(cust)
        assert not load_sales_metrics(con, snap_key).empty
        assert not load_customer_sales_cycles(con, snap_key).empty

        # Phase 4 checks (P4-01..P4-14)
        sample_codes = cust["code"].head(2).tolist()
        save_customer_assignment(con, customer_code=sample_codes[0], assigned_rep="Ramesh", territory="Padampur", acting_user_id=admin_id)
        save_customer_assignment(con, customer_code=sample_codes[1], assigned_rep="Suresh", territory="Bargarh", acting_user_id=admin_id)
        inv_for_c0 = invdf[invdf["customer_code"] == sample_codes[0]].sort_values("invoice_date")
        visit_dt = (pd.to_datetime(inv_for_c0.iloc[-1]["invoice_date"]) - pd.Timedelta(days=3)).strftime("%Y-%m-%d")
        insert_field_visit(
            con,
            visit_date=visit_dt,
            representative="Ramesh",
            customer_code=sample_codes[0],
            customer_name=str(cust[cust["code"] == sample_codes[0]].iloc[0]["customer_name"]),
            purpose="Order collection",
            status="Completed",
            outcome="Order placed",
            order_value=1000.0,
            next_followup=None,
            notes="Verified visit",
            snapshot_key=snap_key,
            acting_user_id=admin_id,
        )
        # Duplicate visit within conversion window must not duplicate conversion
        insert_field_visit(
            con,
            visit_date=visit_dt,
            representative="Ramesh",
            customer_code=sample_codes[0],
            customer_name=str(cust[cust["code"] == sample_codes[0]].iloc[0]["customer_name"]),
            purpose="Follow-up",
            status="Completed",
            outcome="Order placed",
            order_value=500.0,
            next_followup=None,
            notes="Dup visit",
            snapshot_key=snap_key,
            acting_user_id=admin_id,
        )
        upsert_sales_target(
            con,
            target_scope="Representative",
            scope_value="Ramesh",
            period_type="Monthly",
            period_label="2026-10",
            target_sales=50000.0,
            target_visits=5,
            actor="admin1",
            acting_user_id=admin_id,
        )

        assign_df = load_customer_assignments(con)
        visits_df = load_field_visits(con)
        fups_df = load_visit_followups(con)
        rep_df = compute_rep_scorecard(
            cust_df=cust,
            invdf=invdf,
            visits_df=visits_df,
            followups_df=fups_df,
            assignments_df=assign_df,
            cutoff_date=str(sel.cutoff_date),
            window_days=14,
            cfg=cfg,
        )
        assert "Unassigned" in set(rep_df["salesman_code"])  # P4-02
        ramesh_row = rep_df[rep_df["salesman_code"] == "Ramesh"].iloc[0]
        suresh_row = rep_df[rep_df["salesman_code"] == "Suresh"].iloc[0]
        assert pd.isna(ramesh_row["target_achievement_pct"])  # No targets passed -> None (P4-11), normalized cleanly!
        assert ramesh_row["rep_score"] is not None  # P4-12 normalized weight scoring works
        assert suresh_row["productive_visit_count"] == 0 and pd.isna(suresh_row["sales_per_productive_visit"])  # P4-10
        assert classify_rep_band(None) == "Data insufficient"

        # P4-13: Sales Representative scoped to own row only; Manager sees team
        rep_scoped = filter_dataframe_for_rep_role(rep_df, current_user={"role": "Sales Representative", "username": "ramesh", "display_name": "Ramesh"})
        assert set(rep_scoped["salesman_code"]) == {"Ramesh"}
        mgr_scoped = filter_dataframe_for_rep_role(rep_df, current_user={"role": "Sales Manager", "username": "mgr1"})
        assert len(mgr_scoped) == len(rep_df)

        save_rep_performance_metrics(con, snapshot_key=snap_key, rep_df=rep_df, period_start=str(sel.period_start), period_end=str(sel.period_end), run_by="admin1")

        # Phase 5 & Phase 6 validation gates before reconciliation (P5-02, P6-02, P6-03)
        blocked_coll = compute_collection_action_summary(
            metrics_df=pd.DataFrame([{"account_code": "X", "reconciliation_status": "Mismatch"}]),
            period_sales=1000.0,
        )
        assert blocked_coll["validated_available"] is False  # P5-02

        cmd_before = build_command_centre_snapshot(
            selected=sel, cust_df=cust, invdf=invdf, rep_df=rep_df
        )
        assert cmd_before["financial_validated"] is False  # P6-03
        assert cmd_before["inventory_available"] is False  # P6-02

        # Run Phase 2 inventory + v1.7 accounting reconciliation and check full Phase 5 & Phase 6 wiring
        inv_res = analyze_marg_inventory_zip(raw, reference_date=str(sel.cutoff_date), cfg=cfg)
        save_inventory_for_snapshot(con, snapshot_key=snap_key, inv_result=inv_res, run_by="admin1")
        fin_res = analyze_marg_accounting_zip(raw, SEED_ZIP.name, reporting_date=str(sel.cutoff_date), snapshot_key=snap_key)
        run_id = save_financial_reconciliation_run(con, fin_res, acting_user_id=admin_id)
        fin_m = load_financial_customer_metrics(con, run_id)
        fin_ctrl = load_financial_account_controls(con, run_id)

        rec_acc = fin_m[fin_m["reconciliation_status"] == "Reconciled"].iloc[0]
        create_collection_commitment(
            con,
            run_id=run_id,
            account_code=str(rec_acc["account_code"]),
            account_name=str(rec_acc["account_name"]),
            promised_date="2026-11-15",
            promised_amount=5000.0,
            assigned_rep="Ramesh",
            acting_user_id=admin_id,
        )
        comm_df = load_collection_commitments(con)
        coll_ok = compute_collection_action_summary(
            metrics_df=fin_m,
            account_controls_df=fin_ctrl,
            commitments_df=comm_df,
            assignments_df=assign_df,
            period_sales=float(cust["total_sales"].sum()),
            collection_base_mode="Opening + Period debits",
            cfg=cfg,
        )
        assert coll_ok["validated_available"] is True
        assert coll_ok["collection_efficiency_pct"] is not None
        assert not coll_ok["action_queue"].empty
        assert "Review" in set(coll_ok["action_queue"]["collection_priority"])  # STAPKZ

        # Phase 6-8 Alert deduplication & reopen-on-recurrence (P6-08..P6-09)
        inv_p = load_inventory_products(con, snap_key)
        inv_b = load_inventory_batches(con, snap_key)
        s1 = sync_bi_alerts(
            con,
            snapshot_key=snap_key,
            cutoff_date=str(sel.cutoff_date),
            cust_df=cust,
            inv_products_df=inv_p,
            inv_batches_df=inv_b,
            fin_metrics_df=fin_m,
            commitments_df=comm_df,
            followups_df=fups_df,
            cfg=cfg,
        )
        assert s1["created"] > 0
        s2 = sync_bi_alerts(
            con,
            snapshot_key=snap_key,
            cutoff_date=str(sel.cutoff_date),
            cust_df=cust,
            inv_products_df=inv_p,
            inv_batches_df=inv_b,
            fin_metrics_df=fin_m,
            commitments_df=comm_df,
            followups_df=fups_df,
            cfg=cfg,
        )
        assert s2["created"] == 0  # P6-08: zero duplicates

        alerts_now = load_bi_alerts(con, active_only=True)
        aid = int(alerts_now.iloc[0]["id"])
        # P7-07 & P7-08: Read-only blocked server-side
        with pytest.raises(PermissionError):
            update_bi_alert_status(con, alert_id=aid, new_status="Resolved", acting_user_id=ro_id)
        with pytest.raises(PermissionError):
            upsert_bi_target(con, target_type="Collection", target_period="2026-11", entity_code="Ramesh", target_value=10000, target_unit="INR", acting_user_id=rep_id)

        update_bi_alert_status(
            con, alert_id=aid, new_status="Resolved", assigned_to="Ramesh", resolution_notes="Fixed", acting_user_id=admin_id
        )
        assert not load_bi_action_log(con).empty
        s3 = sync_bi_alerts(
            con,
            snapshot_key=snap_key,
            cutoff_date=str(sel.cutoff_date),
            cust_df=cust,
            inv_products_df=inv_p,
            inv_batches_df=inv_b,
            fin_metrics_df=fin_m,
            commitments_df=comm_df,
            followups_df=fups_df,
            cfg=cfg,
        )
        assert s3["created"] == 1  # P6-09: resolved issue reopens when still active in snapshot

        upsert_bi_target(con, target_type="Collection", target_period="2026-11", entity_code="Ramesh", target_value=10000, target_unit="INR", acting_user_id=admin_id)
        assert not load_bi_targets(con).empty

        cmd_full = build_command_centre_snapshot(
            selected=sel,
            cust_df=cust,
            invdf=invdf,
            inv_products_df=inv_p,
            inv_batches_df=inv_b,
            fin_metrics_df=fin_m,
            rep_df=rep_df,
            commitments_df=comm_df,
            alerts_df=load_bi_alerts(con, active_only=True),
        )
        assert cmd_full["financial_validated"] is True
        assert cmd_full["inventory_available"] is True
        brief = build_daily_briefing_text(selected=sel, cmd_snap=cmd_full, cust_df=cust, visits_df=visits_df)
        assert "AARADHYA BI — DAILY MANAGEMENT BRIEFING" in brief
        assert "TODAY'S TOP 5 PRIORITY ACTIONS" in brief
    finally:
        con.close()


def test_apptest_v20_command_centre_and_rep_scorecard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Management Dashboard Command Centre + Daily Briefing & Sales Rep Scorecard render cleanly."""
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

        # Management Dashboard includes Unified Command Centre + Daily Briefing cleanly
        assert any("Unified priority alerts" in m.label for m in at.metric)
        assert any("Download daily briefing (.txt)" in b.label for b in at.download_button)

        at.radio(key="main_nav_section").set_value("Sales Team & Territory").run()
        assert not at.exception
        assert any("Sales representative scorecard & attribution" in s.value for s in at.subheader)
    finally:
        st.cache_resource.clear()
