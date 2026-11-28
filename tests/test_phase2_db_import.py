import io
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin
from core.backup_restore import (
    create_database_backup,
    create_full_backup_bundle,
    restore_from_backup_bytes,
    verify_sqlite_file,
)
from core.data_import import analyze_zip
from core.database import (
    delete_snapshot,
    init_db,
    load_audit_log,
    load_import_audit,
    load_invoice_lines,
    load_invoices,
    save_snapshot,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.sales_calculations import compare_snapshots_detailed

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def _make_zip_bytes(tables: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in tables.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_v15_to_v16_database_migration_preserves_data(tmp_path: Path):
    """Upgrade a v1.5 schema DB cleanly: take pre-migration backup, add v1.6 tables, preserve rows."""
    db_path = tmp_path / "data" / "legacy.sqlite"
    backup_dir = tmp_path / "backups"
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # Create legacy v1.5 schema (no schema_migrations, no v1.6 tables)
    con = sqlite3.connect(db_path)
    con.execute(
        """CREATE TABLE snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_key TEXT UNIQUE, source_file TEXT,
        sha256 TEXT, uploaded_at TEXT, cutoff_date TEXT, period_start TEXT, period_end TEXT,
        status TEXT, methodology TEXT, audit_json TEXT, warnings_json TEXT)"""
    )
    con.execute(
        "CREATE TABLE customer_metrics (snapshot_key TEXT, code TEXT, payload TEXT, PRIMARY KEY(snapshot_key,code))"
    )
    con.execute(
        "CREATE TABLE monthly_sales (snapshot_key TEXT, month TEXT, sales REAL, invoices INTEGER, customers INTEGER, PRIMARY KEY(snapshot_key,month))"
    )
    con.execute(
        "CREATE TABLE product_preferences (snapshot_key TEXT, code TEXT, payload TEXT, PRIMARY KEY(snapshot_key,code))"
    )
    con.execute(
        "CREATE TABLE invoice_sales (snapshot_key TEXT, invoice_key TEXT, customer_code TEXT, invoice_date TEXT, final_amount REAL, PRIMARY KEY(snapshot_key,invoice_key))"
    )
    con.execute(
        """CREATE TABLE field_visits (
        visit_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
        visit_date TEXT NOT NULL, representative TEXT NOT NULL, customer_code TEXT NOT NULL,
        customer_name TEXT NOT NULL, purpose TEXT NOT NULL, status TEXT NOT NULL,
        outcome TEXT NOT NULL, order_value REAL NOT NULL DEFAULT 0,
        next_followup TEXT, notes TEXT, snapshot_key TEXT)"""
    )
    con.execute(
        "INSERT INTO snapshots(snapshot_key,source_file,sha256,uploaded_at,cutoff_date,period_start,period_end,status,methodology,audit_json,warnings_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            "legacykey1234567",
            "LEGACY.zip",
            "abc123",
            "2026-11-01T10:00:00",
            "2026-11-01",
            "2026-04-01",
            "2026-11-01",
            "Validated",
            "1.0.0",
            "{}",
            "[]",
        ),
    )
    con.execute(
        "INSERT INTO field_visits(created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,order_value,snapshot_key) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            "2026-11-01T11:00:00",
            "2026-11-01",
            "Amit",
            "C001",
            "Legacy Medicos",
            "Routine relationship visit",
            "Completed",
            "Order placed",
            1200.0,
            "legacykey1234567",
        ),
    )
    con.commit()
    con.close()

    migrated = init_db(db_path, db_path.parent, tmp_path / "snapshots", backup_dir)
    try:
        assert get_schema_version(migrated) == CURRENT_SCHEMA_VERSION
        backups = list(backup_dir.glob("pre_migration_*.sqlite"))
        assert len(backups) == 1

        # Verify v1.5 rows survived and import_audit was backfilled
        assert migrated.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
        assert migrated.execute("SELECT COUNT(*) FROM field_visits").fetchone()[0] == 1
        assert migrated.execute("SELECT COUNT(*) FROM import_audit").fetchone()[0] == 1

        tables = {
            r[0]
            for r in migrated.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert {"customers", "products", "invoice_lines", "import_audit", "app_settings", "audit_log"}.issubset(tables)
    finally:
        migrated.close()


def test_import_validation_report_and_malformed_zip():
    """Verify validation report metrics, missing names count, and corrupt ZIP rejection."""
    with pytest.raises(ValueError, match="Invalid ZIP archive"):
        analyze_zip(b"not-a-valid-zip", "corrupt.zip")

    seed_res = analyze_zip(SEED_ZIP.read_bytes(), SEED_ZIP.name)
    report = {r["Validation"]: r["Result"] for r in seed_res["validation_report"]}
    assert report["ZIP integrity"] == "Pass"
    assert report["Sales invoice count"] == "1,196"
    assert report["Sales amount"] == "₹56,84,841"
    assert "Confirmed excluded" in report["Excluded customer AKYK"]

    # Blank customer/product names should be counted accurately
    blank_names_zip = _make_zip_bytes(
        {
            "mdis.csv": "TYPE,VCN,DATE,CODEP,FINAL\nS,1,10-10-2026,C1,500\nS,2,11-10-2026,C_UNMATCHED,300\n",
            "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\nP1,1,10-10-2026,C1,500\nP_MISS,1,10-10-2026,C1,50\n",
            "order.csv": "ORDNO,PARNAM\nC1,\n",
            "pro.csv": "CODE,PRODUCT\nP1,\n",
        }
    )
    res_blank = analyze_zip(blank_names_zip, "blank_names.zip")
    rep_blank = {r["Validation"]: r["Result"] for r in res_blank["validation_report"]}
    assert rep_blank["Unmatched customers"] == "1"
    assert rep_blank["Missing customer names"] == "1"
    assert rep_blank["Unmatched products"] == "1"
    assert rep_blank["Missing product names"] == "1"


def test_enhanced_snapshot_comparison_new_vs_historical_revision():
    """Distinguish post-cutoff new transactions from edited historical source data."""
    base_zip = _make_zip_bytes(
        {
            "mdis.csv": "TYPE,VCN,DATE,CODEP,FINAL\nS,1,10-10-2026,C1,1000\nS,2,20-10-2026,C2,2000\n",
            "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\nP1,1,10-10-2026,C1,1000\nP2,2,20-10-2026,C2,2000\n",
            "order.csv": "ORDNO,PARNAM\nC1,Shop One\nC2,Shop Two\n",
            "pro.csv": "CODE,PRODUCT\nP1,Prod One\nP2,Prod Two\n",
        }
    )
    # Case A: purely new transaction after 2026-10-20, zero historical drift
    new_only_zip = _make_zip_bytes(
        {
            "mdis.csv": "TYPE,VCN,DATE,CODEP,FINAL\nS,1,10-10-2026,C1,1000\nS,2,20-10-2026,C2,2000\nS,3,25-10-2026,C3,1500\n",
            "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\nP1,1,10-10-2026,C1,1000\nP2,2,20-10-2026,C2,2000\nP1,3,25-10-2026,C3,1500\n",
            "order.csv": "ORDNO,PARNAM\nC1,Shop One\nC2,Shop Two\nC3,Shop Three\n",
            "pro.csv": "CODE,PRODUCT\nP1,Prod One\nP2,Prod Two\n",
        }
    )
    # Case B: historical invoice VCN 1 on 10-10-2026 altered from 1000 -> 1400
    revised_hist_zip = _make_zip_bytes(
        {
            "mdis.csv": "TYPE,VCN,DATE,CODEP,FINAL\nS,1,10-10-2026,C1,1400\nS,2,20-10-2026,C2,2000\nS,3,25-10-2026,C3,1500\n",
            "dis.csv": "CODE,VCN,DATE,CODEP,AMMMOUNT\nP1,1,10-10-2026,C1,1400\nP2,2,20-10-2026,C2,2000\nP1,3,25-10-2026,C3,1500\n",
            "order.csv": "ORDNO,PARNAM\nC1,Shop One\nC2,Shop Two\nC3,Shop Three\n",
            "pro.csv": "CODE,PRODUCT\nP1,Prod One\nP2,Prod Two\n",
        }
    )

    r_base = analyze_zip(base_zip, "base.zip")
    r_new = analyze_zip(new_only_zip, "new.zip")
    r_rev = analyze_zip(revised_hist_zip, "rev.zip")

    cmp_new = compare_snapshots_detailed(
        latest_cust=r_new["customers"],
        prev_cust=r_base["customers"],
        latest_cutoff=r_new["cutoff"],
        prev_cutoff=r_base["cutoff"],
        latest_inv=r_new["invoices"],
        prev_inv=r_base["invoices"],
        latest_lines=r_new["invoice_lines"],
        prev_lines=r_base["invoice_lines"],
        latest_monthly=r_new["monthly"],
    )
    assert cmp_new["source_diff"]["has_historical_revision"] is False
    assert cmp_new["source_diff"]["new_period_sales"] == 1500.0
    assert "Newly active / added" in set(cmp_new["customer_diff"]["activity_status"])
    assert not cmp_new["quarterly"].empty
    assert not cmp_new["product_diff"].empty

    cmp_rev = compare_snapshots_detailed(
        latest_cust=r_rev["customers"],
        prev_cust=r_base["customers"],
        latest_cutoff=r_rev["cutoff"],
        prev_cutoff=r_base["cutoff"],
        latest_inv=r_rev["invoices"],
        prev_inv=r_base["invoices"],
        latest_lines=r_rev["invoice_lines"],
        prev_lines=r_base["invoice_lines"],
        latest_monthly=r_rev["monthly"],
    )
    assert cmp_rev["source_diff"]["has_historical_revision"] is True
    assert cmp_rev["source_diff"]["historical_sales_revision"] == 400.0


def test_backup_restore_and_snapshot_deletion(tmp_path: Path):
    """Test full backup creation, corrupt-backup rejection, restore recovery, and snapshot deletion."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "test.sqlite"

    con = init_db(db_path, data_dir, archive_dir, backup_dir)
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
        ok, snap_key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=uid)
        assert ok

        con.execute(
            "INSERT INTO field_visits(created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,order_value,snapshot_key) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("2026-11-02T10:00:00", "2026-11-02", "Rep", "C1", "Store", "Routine relationship visit", "Completed", "Order placed", 500.0, snap_key),
        )
        con.commit()

        # Backup DB only & full bundle
        db_bkp = create_database_backup(db_path, backup_dir, con=con, acting_user_id=uid)
        valid_bkp, _ = verify_sqlite_file(db_bkp)
        assert valid_bkp

        bundle_path, bundle_bytes = create_full_backup_bundle(
            db_path, archive_dir, backup_dir, con=con, acting_user_id=uid
        )
        assert bundle_path.exists()

        # Corrupt backup must be rejected cleanly
        with pytest.raises(ValueError):
            restore_from_backup_bytes(
                b"corrupt data", db_path, archive_dir, backup_dir, con=con, acting_user_id=uid
            )

        # Delete snapshot and verify operational field_visits survives
        ok_del, _ = delete_snapshot(
            con, archive_dir, snap_key, delete_archive_zip=True, acting_user_id=uid
        )
        assert ok_del
        assert con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM invoice_lines").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM field_visits").fetchone()[0] == 1
        assert con.execute("SELECT snapshot_key FROM field_visits").fetchone()[0] is None
        assert not load_audit_log(con).empty
    finally:
        con.close()

    # Restore from full backup bundle and verify snapshot + archive ZIP + field_visit return
    con_auth = init_db(db_path, data_dir, archive_dir, backup_dir)
    info = restore_from_backup_bytes(
        bundle_bytes,
        db_path,
        archive_dir,
        backup_dir,
        con=con_auth,
        acting_user_id=uid,
        active_con=con_auth,
    )
    assert info["snapshots"] == 1
    assert info["field_visits"] == 1
    assert info["restored_archive_zips"] == 1
    assert info["safety_backup"] is not None

    con2 = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        assert con2.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
        assert len(load_invoice_lines(con2, snap_key)) > 0
        assert len(load_invoices(con2, snap_key)) == 1196
        assert not load_import_audit(con2).empty
    finally:
        con2.close()


def test_apptest_phase2_audit_backup_and_comparison(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Data & Audit Centre UI renders validation report, comparison, and backup generation."""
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
        at = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
        assert not at.exception, f"First-run setup raised: {[e.value for e in at.exception]}"
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value("AdminPass#2026")
        at.text_input[3].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception, f"Load raised: {[e.value for e in at.exception]}"

        at.radio(key="main_nav_section").set_value("Data & Audit Centre").run()
        assert not at.exception, f"Data & Audit Centre raised: {[e.value for e in at.exception]}"

        # Trigger full backup creation button in Data & Audit Centre
        backup_btn = [b for b in at.button if "Generate full backup ZIP" in b.label][0]
        backup_btn.click().run()
        assert not at.exception, f"Backup button raised: {[e.value for e in at.exception]}"
        assert any("Backup verified" in s.value for s in at.success)
        assert len(list(backup_dir.glob("aaradhya_full_backup_*.zip"))) == 1
    finally:
        st.cache_resource.clear()
