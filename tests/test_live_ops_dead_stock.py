"""Unit tests for Dead-Stock Live Ops (>90d liquidation, Friday evening loop, Saturday showcase, Rep auto-assign)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from core.action_engine import load_actions
from core.database import init_db
from core.live_ops_engine import (
    approve_and_assign_live_ops_plan,
    load_live_ops_plan_items,
    load_live_ops_plans,
    run_friday_live_ops_loop,
)


def test_live_ops_friday_loop_strategy_and_rep_assignment(tmp_path: Path):
    con = init_db(tmp_path / "test_live_ops.sqlite")
    try:
        con.execute(
            """INSERT INTO snapshots(snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status)
               VALUES ('s1', 'seed.zip', 'abc', '2026-12-18T10:00:00', '2026-12-18', 'Active')"""
        )
        con.executemany(
            """INSERT INTO inventory_products(
                   snapshot_key, product_code, product_name, category, unit,
                   opening_qty, purchase_qty, sales_qty, sales_return_qty, purchase_return_qty,
                   closing_qty, expected_closing_qty, stock_difference, quantity_confidence,
                   sales_days_90d, sales_qty_90d, movement_class, stock_coverage_days,
                   stock_alert_severity, suggested_reorder_qty, stock_value,
                   calculation_version, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                ("s1", "P_DEAD", "Dead Cipla Syrup", "Syrup", "BOT", 50, 0, 0, 0, 0, 50, 50, 0, "Exact", 0, 0, "Dead / Non-moving", 999, "Normal", 0, 5000, "2.0", "2026-12-18"),
                ("s1", "P_LIVIN", "Livinac Stuck Tab", "Tab", "TAB", 40, 0, 0, 0, 0, 40, 40, 0, "Exact", 0, 0, "Dead / Non-moving", 999, "Normal", 0, 4000, "2.0", "2026-12-18"),
                ("s1", "P_FAST", "Fast Mover", "Tab", "TAB", 10, 100, 90, 0, 0, 20, 20, 0, "Exact", 25, 90, "Fast moving", 15, "Normal", 10, 1000, "2.0", "2026-12-18"),
            ],
        )
        con.executemany(
            """INSERT INTO product_commercial_catalog(
                   snapshot_key, product_code, product_name, gcode, prate, rate_ptr, mrp, balance_qty
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                ("s1", "P_DEAD", "Dead Cipla Syrup", "CIPLA", 80.0, 100.0, 130.0, 50.0),
                ("s1", "P_LIVIN", "Livinac Stuck Tab", "LIVIN", 80.0, 100.0, 130.0, 40.0),
                ("s1", "P_FAST", "Fast Mover", "CIPLA", 40.0, 50.0, 70.0, 20.0),
            ],
        )
        con.executemany(
            """INSERT INTO customers(snapshot_key, code, customer_name)
               VALUES (?, ?, ?)""",
            [
                ("s1", "C_GOOD", "Sri Sai Medical"),
                ("s1", "C_RISK", "Late Pay Pharmacy"),
            ],
        )
        con.executemany(
            """INSERT INTO customer_metrics(snapshot_key, code, payload)
               VALUES (?, ?, ?)""",
            [
                ("s1", "C_GOOD", '{"code":"C_GOOD","customer_name":"Sri Sai Medical","total_sales":50000.0,"days_since":10,"segment":"Core regular"}'),
                ("s1", "C_RISK", '{"code":"C_RISK","customer_name":"Late Pay Pharmacy","total_sales":20000.0,"days_since":25,"segment":"At risk"}'),
            ],
        )
        con.executemany(
            """INSERT INTO customer_assignments(customer_code, assigned_rep, updated_at)
               VALUES (?, ?, '2026-12-01')""",
            [("C_GOOD", "Rep_A"), ("C_RISK", "Rep_B")],
        )
        con.executemany(
            """INSERT INTO invoice_lines(snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                ("s1", "INV1", "C_GOOD", "2026-06-01", "P_DEAD", "Dead Cipla Syrup", 1200.0),
                ("s1", "INV2", "C_RISK", "2026-06-15", "P_LIVIN", "Livinac Stuck Tab", 800.0),
            ],
        )
        con.execute(
            """INSERT INTO financial_reconciliation_runs(
                   run_at, run_by, snapshot_key, source_file, source_sha256, reporting_date,
                   method_version, tolerance_rs, debtor_account_count, reconciled_accounts,
                   exception_accounts, total_debtor_ledger, total_bill_outstanding,
                   total_unallocated_credits, total_unallocated_advances, quarantined_pending_rows, status
               ) VALUES (
                   '2026-12-18', 'admin', 's1', 'fin.zip', 'abc', '2026-12-18',
                   'v1', 10.0, 2, 2, 0, 15000.0, 15000.0, 0.0, 0.0, 0, 'Completed'
               )"""
        )
        rid = int(con.execute("SELECT MAX(run_id) FROM financial_reconciliation_runs").fetchone()[0])
        con.executemany(
            """INSERT INTO financial_customer_metrics(
                   run_id, account_code, account_name, account_group, control_category,
                   excluded_from_customer_ci, ledger_opening, ledger_debits, ledger_credits,
                   ledger_closing, open_bill_outstanding, unallocated_advances, unallocated_credits,
                   other_adjustments, reconciliation_diff, bucket_not_due, bucket_current,
                   bucket_1_30, bucket_31_60, bucket_61_90, bucket_90_plus,
                   reconciliation_status, financial_risk_eligible, credit_limit,
                   payment_events, broken_commitments_count, avg_days_to_pay, financial_risk_band
               ) VALUES (?, ?, ?, 'SUNDRY DEBTORS', 'Debtor', 0, 0, 0, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, 0, ?, 'Reconciled', 1, 50000, 5, 0, ?, ?)""",
            [
                (rid, "C_GOOD", "Sri Sai Medical", 0.0, 0.0, 12.0, "Low"),
                (rid, "C_RISK", "Late Pay Pharmacy", 15000.0, 9000.0, 68.0, "Critical"),
            ],
        )
        con.commit()

        # Thursday -> should NOT auto-run
        thu = datetime(2026, 12, 17, 19, 0)
        assert run_friday_live_ops_loop(con, snapshot_key="s1", now_dt=thu, force=False)["ran"] is False

        # Friday 18:30 -> MUST auto-run for Saturday showcase (2026-12-19) and Monday execution (2026-12-21)
        fri = datetime(2026, 12, 18, 18, 30)
        res = run_friday_live_ops_loop(con, snapshot_key="s1", now_dt=fri, force=False)
        assert res["ran"] is True
        assert res["showcase_date"] == "2026-12-19"
        assert res["execution_start_date"] == "2026-12-21"
        assert res["stuck_sku_count"] == 2  # P_FAST excluded

        plans = load_live_ops_plans(con)
        assert len(plans) == 1
        pid = int(plans.iloc[0]["plan_id"])
        items = load_live_ops_plan_items(con, pid)
        assert set(items["product_code"].unique()) == {"P_DEAD", "P_LIVIN"}

        # LIVIN must NOT get schemes (excluded brand policy)
        livin_rows = items[items["product_code"] == "P_LIVIN"]
        assert (livin_rows["scheme_eligible"] == 0).all()
        assert livin_rows["selling_strategy"].str.contains("No Scheme").all()

        # P_DEAD mapped to C_GOOD gets Loyalty Restock Offer
        dead_good = items[(items["product_code"] == "P_DEAD") & (items["customer_code"] == "C_GOOD")]
        assert len(dead_good) == 1
        assert "Loyalty Restock" in dead_good.iloc[0]["selling_strategy"]

        # Approve & Auto-Assign to Reps -> creates tasks in `actions`
        app = approve_and_assign_live_ops_plan(con, plan_id=pid, approved_by="admin1")
        assert app["actions_created"] == len(items)
        acts = load_actions(con)
        assert set(acts["action_category"].unique()) == {"Dead-Stock Live Ops"}
        assert set(acts["assigned_to"].unique()) == {"Rep_A", "Rep_B"}
        assert (acts["due_date"] == "2026-12-21").all()
    finally:
        con.close()
