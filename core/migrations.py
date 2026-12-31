"""Controlled SQLite schema versioning and safe upgrade migrations from v1.5 to v1.6."""

from __future__ import annotations

import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

CURRENT_SCHEMA_VERSION = 24
_MIGRATION_LOCK = threading.RLock()


def _ensure_migrations_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )"""
    )


def get_schema_version(con: sqlite3.Connection) -> int:
    """Return the highest applied schema migration version (0 if none)."""
    _ensure_migrations_table(con)
    row = con.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0]) if row else 0


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    return row is not None


def _backup_before_migration(con: sqlite3.Connection, db_path: Path, backup_dir: Path | None) -> Path | None:
    """Create an online SQLite backup before applying migrations on an existing database."""
    if not db_path.exists() or db_path.stat().st_size == 0:
        return None
    if not _table_exists(con, "snapshots"):
        return None
    snap_count = con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    if snap_count == 0:
        return None

    target_dir = backup_dir or (db_path.parent.parent / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = target_dir / f"pre_migration_{stamp}_{db_path.name}"
    dst_con = sqlite3.connect(str(dest))
    try:
        con.backup(dst_con)
    finally:
        dst_con.close()
    return dest


def _migration_1_v15_baseline_indexes(con: sqlite3.Connection) -> None:
    """Ensure v1.5 baseline tables exist and add query indexes."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_key TEXT UNIQUE, source_file TEXT,
        sha256 TEXT, uploaded_at TEXT, cutoff_date TEXT, period_start TEXT, period_end TEXT,
        status TEXT, methodology TEXT, audit_json TEXT, warnings_json TEXT)"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS customer_metrics (
        snapshot_key TEXT, code TEXT, payload TEXT, PRIMARY KEY(snapshot_key,code))"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS monthly_sales (
        snapshot_key TEXT, month TEXT, sales REAL, invoices INTEGER, customers INTEGER,
        PRIMARY KEY(snapshot_key,month))"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_preferences (
        snapshot_key TEXT, code TEXT, payload TEXT, PRIMARY KEY(snapshot_key,code))"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS invoice_sales (
        snapshot_key TEXT, invoice_key TEXT, customer_code TEXT, invoice_date TEXT, final_amount REAL,
        PRIMARY KEY(snapshot_key,invoice_key))"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS field_visits (
        visit_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
        visit_date TEXT NOT NULL, representative TEXT NOT NULL, customer_code TEXT NOT NULL,
        customer_name TEXT NOT NULL, purpose TEXT NOT NULL, status TEXT NOT NULL,
        outcome TEXT NOT NULL, order_value REAL NOT NULL DEFAULT 0,
        next_followup TEXT, notes TEXT, snapshot_key TEXT)"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_snapshots_uploaded ON snapshots(uploaded_at DESC)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_invoice_sales_snap_cust_date ON invoice_sales(snapshot_key, customer_code, invoice_date)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_field_visits_cust_status_date ON field_visits(customer_code, status, visit_date)"
    )


def _migration_2_v16_phase2_tables(con: sqlite3.Connection) -> None:
    """Add normalized customer/product/line tables, import_audit, app_settings, and audit_log."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS customers (
            snapshot_key TEXT NOT NULL,
            code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            area TEXT NOT NULL DEFAULT '',
            is_unmatched INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(snapshot_key, code),
            FOREIGN KEY(snapshot_key) REFERENCES snapshots(snapshot_key) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS products (
            snapshot_key TEXT NOT NULL,
            code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            therapeutic_category TEXT NOT NULL DEFAULT '',
            brand TEXT NOT NULL DEFAULT '',
            manufacturer TEXT NOT NULL DEFAULT '',
            product_form TEXT NOT NULL DEFAULT '',
            strength TEXT NOT NULL DEFAULT '',
            pack_size TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(snapshot_key, code),
            FOREIGN KEY(snapshot_key) REFERENCES snapshots(snapshot_key) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS invoice_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            invoice_key TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            invoice_date TEXT NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            line_amount REAL NOT NULL DEFAULT 0,
            is_unmatched_product INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(snapshot_key) REFERENCES snapshots(snapshot_key) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_invoice_lines_snap_prod ON invoice_lines(snapshot_key, product_code)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_invoice_lines_snap_cust ON invoice_lines(snapshot_key, customer_code)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS import_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempted_at TEXT NOT NULL,
            source_file TEXT NOT NULL,
            sha256 TEXT,
            snapshot_key TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            validation_json TEXT
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_import_audit_time ON import_audit(attempted_at DESC)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS app_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT,
            entity_id TEXT,
            details_json TEXT
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_log_time ON audit_log(event_at DESC)"
    )

    # Backfill import_audit for pre-existing v1.5 snapshots when import_audit is empty.
    existing_audit_count = con.execute("SELECT COUNT(*) FROM import_audit").fetchone()[0]
    if existing_audit_count == 0:
        snaps = con.execute(
            "SELECT snapshot_key, source_file, sha256, uploaded_at, status, audit_json FROM snapshots ORDER BY id"
        ).fetchall()
        for snap_key, source_file, sha256, uploaded_at, status, audit_json in snaps:
            con.execute(
                """INSERT INTO import_audit(attempted_at, source_file, sha256, snapshot_key, status, error_message, validation_json)
                   VALUES (?, ?, ?, ?, ?, NULL, ?)""",
                (uploaded_at, source_file, sha256, snap_key, status or "Imported", audit_json),
            )


def _migration_3_v16_product_intelligence(con: sqlite3.Connection) -> None:
    """Add product_metrics table and approved manual product_catalog_overrides table."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_metrics (
            snapshot_key TEXT NOT NULL,
            code TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY(snapshot_key, code),
            FOREIGN KEY(snapshot_key) REFERENCES snapshots(snapshot_key) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_catalog_overrides (
            product_code TEXT PRIMARY KEY,
            category TEXT NOT NULL DEFAULT '',
            therapeutic_category TEXT NOT NULL DEFAULT '',
            brand TEXT NOT NULL DEFAULT '',
            manufacturer TEXT NOT NULL DEFAULT '',
            product_form TEXT NOT NULL DEFAULT '',
            strength TEXT NOT NULL DEFAULT '',
            pack_size TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )"""
    )


def _migration_4_v16_action_centre_and_opportunities(con: sqlite3.Connection) -> None:
    """Add actions, action_history, and opportunities tables with deduplication index."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS actions (
            action_id INTEGER PRIMARY KEY AUTOINCREMENT,
            dedup_key TEXT NOT NULL,
            snapshot_key TEXT,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            action_category TEXT NOT NULL,
            reason TEXT NOT NULL,
            priority TEXT NOT NULL,
            suggested_action TEXT NOT NULL,
            assigned_to TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            due_date TEXT,
            status TEXT NOT NULL DEFAULT 'Open',
            completed_at TEXT,
            outcome TEXT NOT NULL DEFAULT '',
            dismiss_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_actions_active_dedup
           ON actions(dedup_key)
           WHERE status IN ('Open', 'Assigned', 'In Progress')"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_actions_status_prio_due ON actions(status, priority, due_date)"
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_actions_cust ON actions(customer_code)")

    con.execute(
        """CREATE TABLE IF NOT EXISTS action_history (
            history_id INTEGER PRIMARY KEY AUTOINCREMENT,
            action_id INTEGER NOT NULL,
            changed_at TEXT NOT NULL,
            changed_by TEXT NOT NULL,
            old_status TEXT,
            new_status TEXT NOT NULL,
            assigned_to TEXT,
            note TEXT,
            FOREIGN KEY(action_id) REFERENCES actions(action_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_action_history_aid ON action_history(action_id, changed_at DESC)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS opportunities (
            opportunity_id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            snapshot_key TEXT,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            opportunity_type TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium',
            assigned_rep TEXT NOT NULL DEFAULT '',
            proposed_action TEXT NOT NULL,
            followup_date TEXT,
            outcome TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Identified',
            completed_at TEXT,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_opportunities_status_cust ON opportunities(status, customer_code)"
    )


def _migration_5_v16_sales_team_enhancements(con: sqlite3.Connection) -> None:
    """Extend field_visits and add customer_assignments, visit_followups, and visit_sales_conversion."""
    existing_cols = {
        row[1] for row in con.execute("PRAGMA table_info(field_visits)").fetchall()
    }
    if "territory" not in existing_cols:
        con.execute("ALTER TABLE field_visits ADD COLUMN territory TEXT NOT NULL DEFAULT ''")
    if "priority" not in existing_cols:
        con.execute("ALTER TABLE field_visits ADD COLUMN priority TEXT NOT NULL DEFAULT 'Medium'")
    if "followup_status" not in existing_cols:
        con.execute(
            "ALTER TABLE field_visits ADD COLUMN followup_status TEXT NOT NULL DEFAULT 'Open'"
        )
    if "followup_closed_at" not in existing_cols:
        con.execute("ALTER TABLE field_visits ADD COLUMN followup_closed_at TEXT")

    con.execute(
        """CREATE TABLE IF NOT EXISTS customer_assignments (
            customer_code TEXT PRIMARY KEY,
            assigned_rep TEXT NOT NULL DEFAULT '',
            territory TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS visit_followups (
            followup_id INTEGER PRIMARY KEY AUTOINCREMENT,
            visit_id INTEGER NOT NULL,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            followup_date TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium',
            assigned_to TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            closure_date TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(visit_id) REFERENCES field_visits(visit_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_visit_followups_status_date ON visit_followups(status, followup_date)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS visit_sales_conversion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            lookahead_days INTEGER NOT NULL,
            visit_id INTEGER NOT NULL,
            customer_code TEXT NOT NULL,
            subsequent_invoices INTEGER NOT NULL,
            subsequent_sales REAL NOT NULL,
            first_invoice_date TEXT,
            days_to_purchase INTEGER,
            computed_at TEXT NOT NULL,
            UNIQUE(snapshot_key, lookahead_days, visit_id)
        )"""
    )

    # Backfill visit_followups for existing field_visits with next_followup when table is empty.
    f_count = con.execute("SELECT COUNT(*) FROM visit_followups").fetchone()[0]
    if f_count == 0:
        rows = con.execute(
            """SELECT visit_id, customer_code, customer_name, next_followup, priority,
                      representative, status, notes, created_at
               FROM field_visits
               WHERE next_followup IS NOT NULL AND TRIM(next_followup) != ''"""
        ).fetchall()
        for vid, ccode, cname, nfup, prio, rep, vstatus, vnotes, created_at in rows:
            f_status = "Cancelled" if vstatus == "Cancelled" else "Pending"
            con.execute(
                """INSERT INTO visit_followups
                   (visit_id, customer_code, customer_name, followup_date, priority, assigned_to,
                    status, closure_date, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)""",
                (
                    vid,
                    ccode,
                    cname,
                    nfup,
                    prio or "Medium",
                    rep,
                    f_status,
                    vnotes or "",
                    created_at,
                    created_at,
                ),
            )


def _migration_6_v16_alerts_reports_users(con: sqlite3.Connection) -> None:
    """Add alerts, report_history, and users tables for Phase 6."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS alerts (
            alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
            dedup_key TEXT NOT NULL,
            snapshot_key TEXT,
            alert_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            customer_code TEXT,
            customer_name TEXT,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Active',
            created_at TEXT NOT NULL,
            acknowledged_at TEXT,
            acknowledged_by TEXT
        )"""
    )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_active_dedup
           ON alerts(dedup_key)
           WHERE status = 'Active'"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_alerts_status_sev ON alerts(status, severity)")

    con.execute(
        """CREATE TABLE IF NOT EXISTS report_history (
            report_id INTEGER PRIMARY KEY AUTOINCREMENT,
            generated_at TEXT NOT NULL,
            generated_by TEXT NOT NULL,
            report_name TEXT NOT NULL,
            frequency TEXT NOT NULL,
            snapshot_key TEXT,
            period_label TEXT NOT NULL,
            export_format TEXT NOT NULL,
            summary_json TEXT
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )


def _migration_7_v17_targets_and_ledger(con: sqlite3.Connection) -> None:
    """Add v1.7 sales_targets, ledger_imports, and customer_receivables tables."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS sales_targets (
            target_id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_scope TEXT NOT NULL,
            scope_value TEXT NOT NULL,
            period_type TEXT NOT NULL,
            period_label TEXT NOT NULL,
            target_sales REAL NOT NULL,
            target_visits INTEGER NOT NULL DEFAULT 0,
            notes TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(target_scope, scope_value, period_type, period_label)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_targets_scope_period ON sales_targets(target_scope, period_type, period_label)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS ledger_imports (
            ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
            imported_at TEXT NOT NULL,
            imported_by TEXT NOT NULL,
            source_file TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            as_of_date TEXT NOT NULL,
            snapshot_key TEXT,
            customer_count INTEGER NOT NULL DEFAULT 0,
            total_outstanding REAL NOT NULL DEFAULT 0,
            overdue_amount REAL NOT NULL DEFAULT 0,
            reconciled_pct REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            audit_json TEXT,
            UNIQUE(sha256, as_of_date)
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS customer_receivables (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ledger_id INTEGER NOT NULL,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            outstanding_amount REAL NOT NULL,
            bucket_0_30 REAL NOT NULL DEFAULT 0,
            bucket_31_60 REAL NOT NULL DEFAULT 0,
            bucket_61_90 REAL NOT NULL DEFAULT 0,
            bucket_90_plus REAL NOT NULL DEFAULT 0,
            oldest_bill_date TEXT,
            max_overdue_days INTEGER NOT NULL DEFAULT 0,
            snapshot_sales REAL NOT NULL DEFAULT 0,
            exposure_to_sales_pct REAL,
            reconciliation_status TEXT NOT NULL,
            credit_risk_band TEXT NOT NULL,
            UNIQUE(ledger_id, customer_code),
            FOREIGN KEY(ledger_id) REFERENCES ledger_imports(ledger_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_receivables_ledger_band ON customer_receivables(ledger_id, credit_risk_band)"
    )


def _migration_8_v17_accounting_reconciliation(con: sqlite3.Connection) -> None:
    """Add immutable accounting reconciliation control, open-bill, adjustment, allocation, and exception tables."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_reconciliation_runs (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_at TEXT NOT NULL,
            run_by TEXT NOT NULL,
            snapshot_key TEXT,
            source_file TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            reporting_date TEXT NOT NULL,
            method_version TEXT NOT NULL,
            tolerance_rs REAL NOT NULL DEFAULT 0.01,
            debtor_account_count INTEGER NOT NULL,
            reconciled_accounts INTEGER NOT NULL,
            exception_accounts INTEGER NOT NULL,
            total_debtor_ledger REAL NOT NULL,
            total_bill_outstanding REAL NOT NULL,
            total_unallocated_credits REAL NOT NULL,
            total_unallocated_advances REAL NOT NULL,
            quarantined_pending_rows INTEGER NOT NULL,
            status TEXT NOT NULL,
            notes TEXT,
            UNIQUE(source_sha256, reporting_date)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_account_controls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            account_code TEXT NOT NULL,
            account_name TEXT NOT NULL,
            account_group TEXT NOT NULL,
            account_group_desc TEXT NOT NULL,
            control_category TEXT NOT NULL,
            opening_balance TEXT NOT NULL,
            ledger_debits TEXT NOT NULL,
            ledger_credits TEXT NOT NULL,
            calculated_closing TEXT NOT NULL,
            marg_order_balance TEXT NOT NULL,
            ledger_difference TEXT NOT NULL,
            ledger_control_passed INTEGER NOT NULL,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE CASCADE,
            UNIQUE(run_id, account_code)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_open_items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            account_code TEXT NOT NULL,
            account_name TEXT NOT NULL,
            account_group TEXT NOT NULL,
            bill_identity TEXT NOT NULL,
            vcn TEXT,
            voucher TEXT,
            invtype TEXT,
            invoice_date TEXT,
            due_date TEXT,
            original_amount REAL NOT NULL,
            outstanding_balance REAL NOT NULL,
            overdue_days INTEGER NOT NULL,
            ageing_bucket TEXT NOT NULL,
            item_classification TEXT NOT NULL,
            quarantine_reason TEXT,
            snapshot_key TEXT,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_fin_open_items_run_acc ON financial_open_items(run_id, account_code, item_classification)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_adjustments (
            adj_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            account_code TEXT NOT NULL,
            voucher TEXT NOT NULL,
            vcn TEXT,
            tx_date TEXT,
            book_code TEXT,
            tx_type TEXT,
            classification TEXT NOT NULL,
            signed_amount REAL NOT NULL,
            allocated_amount REAL NOT NULL,
            unallocated_amount REAL NOT NULL,
            source_file TEXT NOT NULL,
            reconciliation_status TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_allocations (
            alloc_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            account_code TEXT NOT NULL,
            voucher TEXT NOT NULL,
            adj_voucher TEXT NOT NULL,
            vcn TEXT,
            tx_date TEXT,
            allocation_type TEXT NOT NULL,
            allocated_amount REAL NOT NULL,
            source_file TEXT NOT NULL,
            is_reversed INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_reconciliation_exceptions (
            exc_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            account_code TEXT,
            account_name TEXT,
            account_group TEXT,
            exception_scope TEXT NOT NULL,
            exception_type TEXT NOT NULL,
            difference_amount REAL NOT NULL DEFAULT 0,
            details TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS financial_customer_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            account_code TEXT NOT NULL,
            account_name TEXT NOT NULL,
            account_group TEXT NOT NULL,
            control_category TEXT NOT NULL,
            excluded_from_customer_ci INTEGER NOT NULL DEFAULT 0,
            ledger_opening REAL NOT NULL,
            ledger_debits REAL NOT NULL,
            ledger_credits REAL NOT NULL,
            ledger_closing REAL NOT NULL,
            open_bill_outstanding REAL NOT NULL,
            unallocated_advances REAL NOT NULL,
            unallocated_credits REAL NOT NULL,
            other_adjustments REAL NOT NULL,
            reconciliation_diff REAL NOT NULL,
            bucket_not_due REAL NOT NULL,
            bucket_current REAL NOT NULL,
            bucket_1_30 REAL NOT NULL,
            bucket_31_60 REAL NOT NULL,
            bucket_61_90 REAL NOT NULL,
            bucket_90_plus REAL NOT NULL,
            reconciliation_status TEXT NOT NULL,
            financial_risk_eligible INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE CASCADE,
            UNIQUE(run_id, account_code)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_fin_cust_metrics_run_status ON financial_customer_metrics(run_id, reconciliation_status)"
    )


def _migration_9_v18_commitments_and_financial_scoring(con: sqlite3.Connection) -> None:
    """Add v1.8 collection_commitments table and verified financial risk score columns."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS collection_commitments (
            commitment_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER,
            account_code TEXT NOT NULL,
            account_name TEXT NOT NULL,
            promised_date TEXT NOT NULL,
            promised_amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open',
            actual_received_amount REAL NOT NULL DEFAULT 0,
            actual_received_date TEXT,
            assigned_rep TEXT,
            notes TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES financial_reconciliation_runs(run_id) ON DELETE SET NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_coll_commitments_acc_status ON collection_commitments(account_code, status, promised_date)"
    )

    existing_cols = {
        r[1] for r in con.execute("PRAGMA table_info(financial_customer_metrics)").fetchall()
    }
    add_cols = [
        ("credit_limit", "REAL NOT NULL DEFAULT 0"),
        ("credit_utilization_pct", "REAL"),
        ("avg_days_to_pay", "REAL"),
        ("median_days_to_pay", "REAL"),
        ("payment_events", "INTEGER NOT NULL DEFAULT 0"),
        ("payment_punctuality_pct", "REAL"),
        ("broken_commitments_count", "INTEGER NOT NULL DEFAULT 0"),
        ("financial_risk_score", "REAL"),
        ("financial_risk_band", "TEXT"),
    ]
    for cname, ctype in add_cols:
        if cname not in existing_cols:
            con.execute(f"ALTER TABLE financial_customer_metrics ADD COLUMN {cname} {ctype}")


def _migration_10_v19_data_foundation(con: sqlite3.Connection) -> None:
    """Add v1.9 Phase 1 data governance, unit conversions, calculation audit, and module config tables."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_unit_conversions (
            conversion_id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_code TEXT NOT NULL,
            source_unit TEXT NOT NULL,
            target_unit TEXT NOT NULL,
            multiplier REAL NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            approved_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(product_code, source_unit, target_unit, valid_from)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_unit_conv_prod_status ON product_unit_conversions(product_code, status)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS module_config (
            config_key TEXT PRIMARY KEY,
            config_value TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            config_version TEXT NOT NULL
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS calculation_audit (
            audit_calc_id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            module TEXT NOT NULL,
            calculation_name TEXT NOT NULL,
            calculation_version TEXT NOT NULL,
            source_table TEXT NOT NULL,
            source_row_count INTEGER NOT NULL,
            excluded_row_count INTEGER NOT NULL,
            run_status TEXT NOT NULL,
            error_summary TEXT,
            run_by TEXT NOT NULL,
            run_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_calc_audit_snap_mod ON calculation_audit(snapshot_key, module, run_at DESC)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS snapshot_data_quality (
            dq_id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            module TEXT NOT NULL,
            quality_pct REAL NOT NULL,
            confidence_band TEXT NOT NULL,
            numerator INTEGER NOT NULL,
            denominator INTEGER NOT NULL,
            summary_json TEXT NOT NULL,
            exceptions_json TEXT NOT NULL,
            computed_at TEXT NOT NULL,
            calculation_version TEXT NOT NULL,
            UNIQUE(snapshot_key, module, calculation_version)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_snap_dq_key ON snapshot_data_quality(snapshot_key)"
    )


def _migration_11_v20_inventory_and_batches(con: sqlite3.Connection) -> None:
    """Add v2.0 Phase 2 inventory_products, inventory_batches, and inventory_movements tables."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS inventory_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            category TEXT,
            unit TEXT,
            opening_qty REAL NOT NULL,
            purchase_qty REAL NOT NULL,
            sales_qty REAL NOT NULL,
            sales_return_qty REAL NOT NULL,
            purchase_return_qty REAL NOT NULL,
            closing_qty REAL NOT NULL,
            expected_closing_qty REAL NOT NULL,
            stock_difference REAL NOT NULL,
            stock_value REAL,
            quantity_confidence TEXT NOT NULL,
            movement_class TEXT NOT NULL,
            sales_days_90d INTEGER NOT NULL DEFAULT 0,
            sales_qty_90d REAL NOT NULL DEFAULT 0,
            stock_coverage_days REAL,
            suggested_reorder_qty REAL NOT NULL DEFAULT 0,
            stock_alert_severity TEXT,
            calculation_version TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(snapshot_key, product_code)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_inv_prod_snap_class ON inventory_products(snapshot_key, movement_class)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS inventory_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            batch_number TEXT NOT NULL,
            expiry_date TEXT,
            days_to_expiry INTEGER,
            expiry_bucket TEXT NOT NULL,
            quantity REAL NOT NULL,
            unit TEXT,
            purchase_date TEXT,
            supplier_code TEXT,
            unit_cost REAL,
            batch_value REAL,
            batch_source_id TEXT,
            quality_status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_inv_bat_snap_bucket ON inventory_batches(snapshot_key, expiry_bucket)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS inventory_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            movement_date TEXT NOT NULL,
            product_code TEXT NOT NULL,
            batch_number TEXT,
            movement_type TEXT NOT NULL,
            source_voucher TEXT,
            quantity_in REAL NOT NULL,
            quantity_out REAL NOT NULL,
            signed_quantity REAL NOT NULL,
            unit TEXT,
            customer_code TEXT,
            supplier_code TEXT,
            confidence TEXT NOT NULL,
            source_key TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_inv_mov_snap_prod ON inventory_movements(snapshot_key, product_code)"
    )


def _migration_12_v20_sales_rep_collections_command(con: sqlite3.Connection) -> None:
    """Add v2.0 Phases 3-6 sales_metrics, customer_sales_cycles, rep_performance_metrics, bi_alerts, bi_action_log, bi_targets."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS sales_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            period_type TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            customer_code TEXT,
            product_code TEXT,
            category TEXT,
            salesman_code TEXT,
            invoice_count INTEGER NOT NULL,
            quantity REAL,
            validated_sales REAL,
            line_sales_unreconciled REAL,
            return_amount REAL,
            calculation_version TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_sales_metrics_snap_period ON sales_metrics(snapshot_key, period_type, period_start)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS customer_sales_cycles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            product_code TEXT,
            first_purchase_date TEXT NOT NULL,
            last_purchase_date TEXT NOT NULL,
            purchase_count INTEGER NOT NULL,
            avg_days_between_orders REAL,
            expected_next_purchase_date TEXT,
            observed_cycle_days REAL,
            cycle_confidence TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(snapshot_key, customer_code)
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS rep_performance_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT NOT NULL,
            salesman_code TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            assigned_customer_count INTEGER NOT NULL,
            visited_customer_count INTEGER NOT NULL,
            productive_visit_count INTEGER NOT NULL,
            sales_customer_count INTEGER NOT NULL,
            validated_sales REAL NOT NULL,
            invoice_count INTEGER NOT NULL,
            collection_amount REAL,
            collection_target REAL,
            visit_target REAL,
            customer_coverage_pct REAL NOT NULL,
            visit_productivity_pct REAL,
            sales_per_productive_visit REAL,
            target_achievement_pct REAL,
            rep_score REAL,
            rep_band TEXT NOT NULL,
            calculation_version TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(snapshot_key, salesman_code, period_start, period_end)
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS bi_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_key TEXT,
            dedup_key TEXT NOT NULL,
            alert_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_code TEXT,
            alert_date TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            assigned_to TEXT,
            status TEXT NOT NULL DEFAULT 'New',
            created_at TEXT NOT NULL,
            closed_at TEXT,
            resolution_notes TEXT
        )"""
    )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_bi_alerts_active_dedup
           ON bi_alerts(dedup_key)
           WHERE status IN ('New', 'Acknowledged', 'In progress')"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS bi_action_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id INTEGER,
            module TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_code TEXT,
            action TEXT NOT NULL,
            assigned_user TEXT NOT NULL,
            due_date TEXT,
            priority TEXT NOT NULL,
            status TEXT NOT NULL,
            outcome TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(alert_id) REFERENCES bi_alerts(id) ON DELETE SET NULL
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS bi_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_type TEXT NOT NULL,
            target_period TEXT NOT NULL,
            entity_code TEXT,
            target_value REAL NOT NULL,
            target_unit TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )


def _migration_13_v21_mobile_companion(con: sqlite3.Connection) -> None:
    """Add v2.1 mobile_sessions and idempotent mobile_sync_log tables."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS mobile_sessions (
            token_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            device_label TEXT,
            token_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_mobile_sessions_user ON mobile_sessions(user_id, revoked)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS mobile_sync_log (
            sync_id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_uuid TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            synced_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_mobile_sync_user_time ON mobile_sync_log(user_id, synced_at DESC)"
    )


def _migration_14_v21_impersonation(con: sqlite3.Connection) -> None:
    """Add impersonated_by_user_id tracking column to mobile_sessions for audited Admin impersonation."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(mobile_sessions)").fetchall()}
    if "impersonated_by_user_id" not in cols:
        con.execute("ALTER TABLE mobile_sessions ADD COLUMN impersonated_by_user_id INTEGER")


def _migration_15_v21_executive_party_status(con: sqlite3.Connection) -> None:
    """Add executive party assignment status, notes, and status update audit columns to customer_assignments."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(customer_assignments)").fetchall()}
    add_cols = [
        ("assignment_status", "TEXT NOT NULL DEFAULT 'Pending'"),
        ("assignment_notes", "TEXT NOT NULL DEFAULT ''"),
        ("status_updated_at", "TEXT"),
        ("status_updated_by", "TEXT NOT NULL DEFAULT ''"),
    ]
    for cname, ctype in add_cols:
        if cname not in cols:
            con.execute(f"ALTER TABLE customer_assignments ADD COLUMN {cname} {ctype}")


def _migration_16_v24_visit_schedule_and_messaging(con: sqlite3.Connection) -> None:
    """Add recurring store visit scheduling columns and automated segment messaging tables."""
    asgn_cols = {r[1] for r in con.execute("PRAGMA table_info(customer_assignments)").fetchall()}
    for cname, ctype in [
        ("first_visit_date", "TEXT"),
        ("visit_gap_days", "INTEGER NOT NULL DEFAULT 0"),
        ("next_visit_date", "TEXT"),
        ("whatsapp_number", "TEXT NOT NULL DEFAULT ''"),
    ]:
        if cname not in asgn_cols:
            con.execute(f"ALTER TABLE customer_assignments ADD COLUMN {cname} {ctype}")

    fv_cols = {r[1] for r in con.execute("PRAGMA table_info(field_visits)").fetchall()}
    if "schedule_source" not in fv_cols:
        con.execute("ALTER TABLE field_visits ADD COLUMN schedule_source TEXT NOT NULL DEFAULT 'Manual'")
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_field_visits_rep_status ON field_visits(representative, status, visit_date)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS message_templates (
            template_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            campaign_type TEXT NOT NULL,
            target_segment TEXT NOT NULL DEFAULT 'ALL',
            message_body TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS message_dispatch_log (
            msg_id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_uuid TEXT UNIQUE,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            recipient_phone TEXT NOT NULL DEFAULT '',
            segment TEXT NOT NULL DEFAULT '',
            campaign_type TEXT NOT NULL,
            template_name TEXT NOT NULL DEFAULT '',
            message_text TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'WhatsApp',
            status TEXT NOT NULL DEFAULT 'Queued',
            dispatched_by TEXT NOT NULL,
            dispatched_at TEXT NOT NULL,
            snapshot_key TEXT,
            error_message TEXT NOT NULL DEFAULT ''
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_msg_dispatch_cust ON message_dispatch_log(customer_code, dispatched_at DESC)"
    )


def _migration_17_v25_visit_tickets_and_automation(con: sqlite3.Connection) -> None:
    """Add recurring visit_tickets and server-side campaign_automation_rules tables."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS visit_tickets (
            ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            associate_name TEXT NOT NULL,
            territory TEXT NOT NULL DEFAULT '',
            scheduled_date TEXT NOT NULL,
            gap_days INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'Open',
            visit_outcome TEXT NOT NULL DEFAULT 'Pending',
            order_value REAL NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            visit_id INTEGER,
            next_ticket_id INTEGER,
            completed_at TEXT,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_visit_tickets_assoc ON visit_tickets(associate_name, status, scheduled_date)"
    )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_visit_tickets_open_unique
           ON visit_tickets(customer_code, scheduled_date)
           WHERE status IN ('Open', 'In Progress', 'Rescheduled')"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS campaign_automation_rules (
            rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            campaign_type TEXT NOT NULL,
            area_filter TEXT NOT NULL DEFAULT '',
            segment_filter TEXT NOT NULL DEFAULT '',
            min_growth_pct REAL,
            max_growth_pct REAL,
            min_overdue REAL NOT NULL DEFAULT 0,
            min_days_since INTEGER NOT NULL DEFAULT 0,
            max_days_since INTEGER,
            template_name TEXT NOT NULL DEFAULT '',
            scheme_details TEXT NOT NULL DEFAULT '',
            offer_skus TEXT NOT NULL DEFAULT '',
            schedule_type TEXT NOT NULL DEFAULT 'Daily',
            run_day TEXT NOT NULL DEFAULT 'ALL',
            run_time TEXT NOT NULL DEFAULT '09:30',
            delivery_mode TEXT NOT NULL DEFAULT 'Queue & Webhook If Enabled',
            create_followup_task INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 1,
            last_run_at TEXT,
            last_run_status TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )


def _migration_18_v30_orders_gps_receipts_returns(con: sqlite3.Connection) -> None:
    """Add commercial SKU catalog, mobile orders, GPS audit columns, field receipts, and return claims."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_commercial_catalog (
            snapshot_key TEXT NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            packing TEXT NOT NULL DEFAULT '',
            unit TEXT NOT NULL DEFAULT '',
            mrp REAL NOT NULL DEFAULT 0,
            rate_ptr REAL NOT NULL DEFAULT 0,
            prate REAL NOT NULL DEFAULT 0,
            deal_qty REAL NOT NULL DEFAULT 0,
            free_qty REAL NOT NULL DEFAULT 0,
            half_scheme INTEGER NOT NULL DEFAULT 0,
            gcode TEXT NOT NULL DEFAULT '',
            balance_qty REAL NOT NULL DEFAULT 0,
            free_balance_qty REAL NOT NULL DEFAULT 0,
            PRIMARY KEY(snapshot_key, product_code)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_comm_catalog_name ON product_commercial_catalog(snapshot_key, product_name)"
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS mobile_orders (
            order_id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_uuid TEXT UNIQUE,
            order_date TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            associate_name TEXT NOT NULL,
            ticket_id INTEGER,
            visit_id INTEGER,
            gross_amount REAL NOT NULL DEFAULT 0,
            estimated_net REAL NOT NULL DEFAULT 0,
            total_free_qty REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'Submitted',
            notes TEXT NOT NULL DEFAULT '',
            snapshot_key TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            exported_at TEXT
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_mobile_orders_cust ON mobile_orders(customer_code, order_date DESC)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS mobile_order_lines (
            line_id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            qty REAL NOT NULL DEFAULT 0,
            free_qty REAL NOT NULL DEFAULT 0,
            rate_ptr REAL NOT NULL DEFAULT 0,
            mrp REAL NOT NULL DEFAULT 0,
            line_total REAL NOT NULL DEFAULT 0,
            is_near_expiry INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(order_id) REFERENCES mobile_orders(order_id) ON DELETE CASCADE
        )"""
    )

    con.execute(
        """CREATE TABLE IF NOT EXISTS field_receipts (
            receipt_id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_uuid TEXT UNIQUE,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            associate_name TEXT NOT NULL,
            collected_date TEXT NOT NULL,
            payment_mode TEXT NOT NULL DEFAULT 'UPI',
            amount REAL NOT NULL DEFAULT 0,
            reference_no TEXT NOT NULL DEFAULT '',
            commitment_id INTEGER,
            attachment_rel_path TEXT NOT NULL DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'Pending',
            notes TEXT NOT NULL DEFAULT '',
            snapshot_key TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS return_claims (
            claim_id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_uuid TEXT UNIQUE,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            associate_name TEXT NOT NULL,
            claim_date TEXT NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            batch_number TEXT NOT NULL DEFAULT '',
            expiry_date TEXT NOT NULL DEFAULT '',
            qty REAL NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT 'Expired',
            attachment_rel_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Open',
            notes TEXT NOT NULL DEFAULT '',
            snapshot_key TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )"""
    )

    asgn_cols = {r[1] for r in con.execute("PRAGMA table_info(customer_assignments)").fetchall()}
    for cname, ctype in [
        ("store_lat", "REAL"),
        ("store_lng", "REAL"),
        ("geofence_radius_m", "INTEGER NOT NULL DEFAULT 150"),
    ]:
        if cname not in asgn_cols:
            con.execute(f"ALTER TABLE customer_assignments ADD COLUMN {cname} {ctype}")

    for tbl in ("field_visits", "visit_tickets"):
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({tbl})").fetchall()}
        for cname, ctype in [
            ("checkin_lat", "REAL"),
            ("checkin_lng", "REAL"),
            ("checkin_accuracy_m", "REAL"),
            ("distance_from_store_m", "REAL"),
            ("gps_status", "TEXT NOT NULL DEFAULT 'Unavailable'"),
        ]:
            if cname not in cols:
                con.execute(f"ALTER TABLE {tbl} ADD COLUMN {cname} {ctype}")


def _migration_19_v30_reward_deliveries(con: sqlite3.Connection) -> None:
    """Add v3.0 customer_reward_deliveries table for 1-20 Lac gift fulfilment tracking."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS customer_reward_deliveries (
            delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL DEFAULT '',
            tier_lacs INTEGER NOT NULL,
            gift_label TEXT NOT NULL DEFAULT '',
            delivered_by TEXT NOT NULL DEFAULT '',
            delivered_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            client_uuid TEXT,
            UNIQUE(customer_code, tier_lacs)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_reward_deliv_cust ON customer_reward_deliveries(customer_code)"
    )


def _migration_20_v30_performance_indexes(con: sqlite3.Connection) -> None:
    """Add composite indexes for fast My Day, milestone, task, and stock discount queries."""
    existing_tbls = {
        r[0]
        for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    for tbl, stmt in (
        ("invoices", "CREATE INDEX IF NOT EXISTS idx_inv_snap_dt_cust ON invoices(snapshot_key, invoice_date, customer_code)"),
        ("actions", "CREATE INDEX IF NOT EXISTS idx_actions_st_rep_due ON actions(status, assigned_to, due_date)"),
        ("visit_tickets", "CREATE INDEX IF NOT EXISTS idx_vt_st_dt_rep ON visit_tickets(status, scheduled_date, associate_name)"),
        ("inventory_batches", "CREATE INDEX IF NOT EXISTS idx_inv_bat_snap_exp_pur ON inventory_batches(snapshot_key, expiry_bucket, purchase_date)"),
    ):
        if tbl in existing_tbls:
            con.execute(stmt)


def _migration_21_v30_password_reset_requests(con: sqlite3.Connection) -> None:
    """Add v3.0 password_reset_requests table for Forgot Password & one-time reset codes."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS password_reset_requests (
            request_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            user_id INTEGER,
            note TEXT NOT NULL DEFAULT '',
            reset_code_hash TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Pending',
            requested_at TEXT NOT NULL,
            expires_at TEXT,
            resolved_by TEXT NOT NULL DEFAULT '',
            resolved_at TEXT
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_pwr_user_status ON password_reset_requests(username, status)"
    )


def _migration_22_v30_super_admin_otp(con: sqlite3.Connection) -> None:
    """Add otp_only flag on users and otp_challenges table for Super Admin OTP-only login."""
    u_cols = {r[1] for r in con.execute("PRAGMA table_info(users)").fetchall()}
    if "otp_only" not in u_cols:
        con.execute("ALTER TABLE users ADD COLUMN otp_only INTEGER NOT NULL DEFAULT 0")
    con.execute(
        """CREATE TABLE IF NOT EXISTS otp_challenges (
            challenge_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            otp_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_otp_user_used ON otp_challenges(username, used)"
    )


def _migration_23_v30_super_admin_otp_phone(con: sqlite3.Connection) -> None:
    """Add otp_phone column to users for Super Admin OTP delivery (+919533762508)."""
    u_cols = {r[1] for r in con.execute("PRAGMA table_info(users)").fetchall()}
    if "otp_phone" not in u_cols:
        con.execute("ALTER TABLE users ADD COLUMN otp_phone TEXT NOT NULL DEFAULT ''")


def _migration_24_v30_snapshot_financial_year(con: sqlite3.Connection) -> None:
    """Add financial_year and is_historical_fy columns to snapshots and backfill from cutoff_date."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(snapshots)").fetchall()}
    if "financial_year" not in cols:
        con.execute("ALTER TABLE snapshots ADD COLUMN financial_year TEXT NOT NULL DEFAULT ''")
    if "is_historical_fy" not in cols:
        con.execute("ALTER TABLE snapshots ADD COLUMN is_historical_fy INTEGER NOT NULL DEFAULT 0")
    rows = con.execute("SELECT id, cutoff_date, financial_year FROM snapshots").fetchall()
    for sid, cutoff, fy in rows:
        if str(fy or "").strip():
            continue
        dt_str = str(cutoff or "").strip()[:10]
        parts = dt_str.split("-")
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            y, m = int(parts[0]), int(parts[1])
            start_y = y if m >= 4 else y - 1
            inferred = f"FY{start_y % 100:02d}-{(start_y + 1) % 100:02d}"
            con.execute("UPDATE snapshots SET financial_year=? WHERE id=?", (inferred, sid))


def _migration_25_v31_mr_company_assignments(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS mr_company_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            company_name TEXT NOT NULL,
            supplier_name TEXT NOT NULL DEFAULT '',
            assigned_at TEXT NOT NULL,
            assigned_by TEXT,
            UNIQUE(user_id, company_name, supplier_name),
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_mr_company_user ON mr_company_assignments(user_id)"
    )


def _migration_26_v31_mr_supplier_scope(con: sqlite3.Connection) -> None:
    cols = {r[1] for r in con.execute("PRAGMA table_info(mr_company_assignments)").fetchall()}
    if not cols:
        _migration_25_v31_mr_company_assignments(con)
        return
    if "supplier_name" in cols:
        return
    con.execute(
        """CREATE TABLE mr_company_assignments_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            company_name TEXT NOT NULL,
            supplier_name TEXT NOT NULL DEFAULT '',
            assigned_at TEXT NOT NULL,
            assigned_by TEXT,
            UNIQUE(user_id, company_name, supplier_name),
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    con.execute(
        """INSERT INTO mr_company_assignments_new(id, user_id, company_name, supplier_name, assigned_at, assigned_by)
           SELECT id, user_id, company_name, '', assigned_at, assigned_by
           FROM mr_company_assignments"""
    )
    con.execute("DROP TABLE mr_company_assignments")
    con.execute("ALTER TABLE mr_company_assignments_new RENAME TO mr_company_assignments")
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_mr_company_user ON mr_company_assignments(user_id)"
    )


def _migration_27_v31_product_photos(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS product_photos (
            product_code TEXT PRIMARY KEY,
            product_name TEXT NOT NULL DEFAULT '',
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            image_blob BLOB NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT ''
        )"""
    )


def _migration_28_v31_scheme_eligibility(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS scheme_eligibility_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            config_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT ''
        )"""
    )


def _migration_29_v31_live_ops_dead_stock(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS live_ops_plans (
            plan_id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_key TEXT UNIQUE NOT NULL,
            snapshot_key TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            trigger_mode TEXT NOT NULL DEFAULT 'Manual Run',
            showcase_date TEXT NOT NULL,
            execution_start_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Ready for Saturday Showcase',
            stuck_sku_count INTEGER NOT NULL DEFAULT 0,
            total_stuck_value REAL NOT NULL DEFAULT 0.0,
            mapped_items_count INTEGER NOT NULL DEFAULT 0,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_at TEXT NOT NULL DEFAULT ''
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS live_ops_plan_items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            company TEXT NOT NULL,
            closing_qty REAL NOT NULL,
            stock_value REAL NOT NULL,
            days_stuck INTEGER NOT NULL,
            expiry_bucket TEXT NOT NULL DEFAULT '',
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            assigned_rep TEXT NOT NULL DEFAULT '',
            customer_persona TEXT NOT NULL DEFAULT '',
            payment_cycle_profile TEXT NOT NULL DEFAULT '',
            purchase_affinity TEXT NOT NULL DEFAULT '',
            selling_strategy TEXT NOT NULL,
            scheme_eligible INTEGER NOT NULL DEFAULT 1,
            recommended_qty REAL NOT NULL DEFAULT 0.0,
            target_value REAL NOT NULL DEFAULT 0.0,
            assigned_action_id INTEGER,
            FOREIGN KEY(plan_id) REFERENCES live_ops_plans(plan_id) ON DELETE CASCADE
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_live_ops_items_plan ON live_ops_plan_items(plan_id)")


def _migration_30_v31_product_composition(con: sqlite3.Connection) -> None:
    """Add composition column to products and product_catalog_overrides."""
    for tbl in ("products", "product_catalog_overrides"):
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "composition" not in cols:
            con.execute(f"ALTER TABLE {tbl} ADD COLUMN composition TEXT NOT NULL DEFAULT ''")


def _migration_31_v31_customer_profile_overrides(con: sqlite3.Connection) -> None:
    """Add persistent admin customer_profile_overrides table for area, phone, and contact details."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS customer_profile_overrides (
            customer_code TEXT PRIMARY KEY,
            customer_name TEXT NOT NULL DEFAULT '',
            area TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            whatsapp_number TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            gstin TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT ''
        )"""
    )


def _migration_32_v31_broadcast_campaigns(con: sqlite3.Connection) -> None:
    """Add broadcast_campaigns table for ad-hoc and scheduled WhatsApp image/text broadcasts."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS broadcast_campaigns (
            broadcast_id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL DEFAULT '',
            message_text TEXT NOT NULL,
            image_bytes BLOB,
            image_filename TEXT NOT NULL DEFAULT '',
            image_mime TEXT NOT NULL DEFAULT '',
            phone_numbers_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Scheduled',
            scheduled_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            sent_at TEXT NOT NULL DEFAULT '',
            sent_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            skipped_count INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT ''
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_broadcast_status_sched ON broadcast_campaigns(status, scheduled_at)"
    )


MIGRATIONS: list[tuple[int, str, callable]] = [
    (1, "v1.5 baseline tables and query indexes", _migration_1_v15_baseline_indexes),
    (2, "v1.6 phase 2 normalized master/lines and audit tables", _migration_2_v16_phase2_tables),
    (3, "v1.6 phase 3 product_metrics and approved catalog overrides", _migration_3_v16_product_intelligence),
    (4, "v1.6 phase 4 actions, action_history, and opportunities", _migration_4_v16_action_centre_and_opportunities),
    (5, "v1.6 phase 5 sales team assignments, follow-ups, and conversion cache", _migration_5_v16_sales_team_enhancements),
    (6, "v1.6 phase 6 alerts, report_history, and users", _migration_6_v16_alerts_reports_users),
    (7, "v1.7 sales targets and ledger receivables reconciliation", _migration_7_v17_targets_and_ledger),
    (8, "v1.7.1 accounting reconciliation run, control, open-item, and allocation tables", _migration_8_v17_accounting_reconciliation),
    (9, "v1.8 collection commitments and Phase 6 verified financial risk scoring", _migration_9_v18_commitments_and_financial_scoring),
    (10, "v1.9 phase 1 data foundation, unit conversions, calculation audit, and quality scoring", _migration_10_v19_data_foundation),
    (11, "v2.0 phase 2 inventory_products, inventory_batches, and inventory_movements", _migration_11_v20_inventory_and_batches),
    (12, "v2.0 phases 3-6 sales cycles, rep scorecard, collection centre, and command centre tables", _migration_12_v20_sales_rep_collections_command),
    (13, "v2.1 mobile field companion sessions and idempotent offline sync queue", _migration_13_v21_mobile_companion),
    (14, "v2.1 administrator impersonation tracking on mobile sessions", _migration_14_v21_impersonation),
    (15, "v2.1 executive status tracking on assigned parties", _migration_15_v21_executive_party_status),
    (16, "v2.4 recurring store visit scheduling and automated segment messaging", _migration_16_v24_visit_schedule_and_messaging),
    (17, "v2.5 recurring visit tickets and server campaign automation rules", _migration_17_v25_visit_tickets_and_automation),
    (18, "v3.0 commercial catalog, mobile order cart, GPS geofencing, field receipts, and return claims", _migration_18_v30_orders_gps_receipts_returns),
    (19, "v3.0 customer 1-20 Lac reward gift fulfilment tracking", _migration_19_v30_reward_deliveries),
    (20, "v3.0 composite performance indexes for invoices, actions, tickets, and batches", _migration_20_v30_performance_indexes),
    (21, "v3.0 forgot password requests and one-time reset codes", _migration_21_v30_password_reset_requests),
    (22, "v3.0 super admin otp_only flag and otp_challenges", _migration_22_v30_super_admin_otp),
    (23, "v3.0 super admin otp_phone for SMS/WhatsApp OTP delivery", _migration_23_v30_super_admin_otp_phone),
    (24, "v3.0 snapshot financial_year and historical FY flag", _migration_24_v30_snapshot_financial_year),
    (25, "v3.1 MR role company assignments", _migration_25_v31_mr_company_assignments),
    (26, "v3.1 MR role optional supplier scope", _migration_26_v31_mr_supplier_scope),
    (27, "v3.1 product photos table", _migration_27_v31_product_photos),
    (28, "v3.1 scheme eligibility config", _migration_28_v31_scheme_eligibility),
    (29, "v3.1 live ops dead stock liquidation plans", _migration_29_v31_live_ops_dead_stock),
    (30, "v3.1 product composition column", _migration_30_v31_product_composition),
    (31, "v3.1 admin customer profile overrides", _migration_31_v31_customer_profile_overrides),
    (32, "v3.1 broadcast campaigns table", _migration_32_v31_broadcast_campaigns),
]


def run_migrations(
    con: sqlite3.Connection,
    db_path: Path | None = None,
    backup_dir: Path | None = None,
) -> list[int]:
    """Run any pending schema migrations inside transactions with pre-migration backup."""
    with _MIGRATION_LOCK:
        con.execute("PRAGMA foreign_keys = ON")
        _ensure_migrations_table(con)
        current = get_schema_version(con)
        pending = [(v, name, fn) for (v, name, fn) in MIGRATIONS if v > current]
        if not pending:
            return []

        if db_path is not None:
            _backup_before_migration(con, db_path, backup_dir)

        applied: list[int] = []
        for version, name, fn in pending:
            try:
                fn(con)
                con.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, datetime.now().isoformat(timespec="seconds")),
                )
                con.commit()
                applied.append(version)
            except Exception:
                con.rollback()
                raise
        return applied
