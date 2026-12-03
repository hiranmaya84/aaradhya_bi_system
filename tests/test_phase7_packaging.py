import hashlib
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import RELEASE_ROOT_NAME
from core.data_import import analyze_zip
from core.database import init_db, load_import_audit, load_snapshots, load_visit_followups
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from scripts.build_release_zip import build_release_zip

SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def test_full_v15_upgrade_through_schema_v6(tmp_path: Path):
    """Verify full v1.5 -> v1.6 upgrade preserves all legacy tables and backfills v1.6 records."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"
    data_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)

    raw_seed = SEED_ZIP.read_bytes()
    res = analyze_zip(raw_seed, SEED_ZIP.name)
    snap_key = res["sha256"][:16]
    (archive_dir / f"20261126_125514_{SEED_ZIP.name}").write_bytes(raw_seed)

    # Build a populated v1.5 SQLite DB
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
            snap_key,
            SEED_ZIP.name,
            res["sha256"],
            "2026-11-26T12:55:14",
            res["cutoff"],
            res["start"],
            res["end"],
            "Validated with warnings",
            "1.0.0",
            json.dumps(res["audit"]),
            json.dumps(res["warnings"]),
        ),
    )
    for _, r in res["customers"].iterrows():
        con.execute("INSERT INTO customer_metrics VALUES (?,?,?)", (snap_key, r["code"], r.to_json()))
    for _, r in res["monthly"].iterrows():
        con.execute(
            "INSERT INTO monthly_sales VALUES (?,?,?,?,?)",
            (snap_key, r["MONTH"], float(r["sales"]), int(r["invoices"]), int(r["customers"])),
        )
    for r in res["preferences"]:
        con.execute(
            "INSERT INTO product_preferences VALUES (?,?,?)",
            (snap_key, r["code"], json.dumps(r["preferences"], ensure_ascii=False)),
        )
    for _, r in res["invoices"].iterrows():
        con.execute(
            "INSERT INTO invoice_sales VALUES (?,?,?,?,?)",
            (snap_key, r.invoice_key, r.customer_code, r.invoice_date, float(r.final_amount)),
        )
    con.execute(
        "INSERT INTO field_visits(created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,order_value,next_followup,notes,snapshot_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "2026-11-26T13:00:00",
            "2026-11-20",
            "Ramesh",
            str(res["customers"].iloc[0]["code"]),
            str(res["customers"].iloc[0]["customer_name"]),
            "Order follow-up",
            "Completed",
            "Order placed",
            4500.0,
            "2026-11-28",
            "Legacy v1.5 follow-up",
            snap_key,
        ),
    )
    con.commit()
    con.close()

    upgraded = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        assert get_schema_version(upgraded) == CURRENT_SCHEMA_VERSION >= 11
        assert len(list(backup_dir.glob("pre_migration_*.sqlite"))) == 1
        assert len(load_snapshots(upgraded)) == 1
        assert upgraded.execute("SELECT COUNT(*) FROM customer_metrics").fetchone()[0] == 143
        assert upgraded.execute("SELECT COUNT(*) FROM invoice_sales").fetchone()[0] == 1196
        assert upgraded.execute("SELECT COUNT(*) FROM field_visits").fetchone()[0] == 1
        assert len(load_import_audit(upgraded)) == 1
        fups = load_visit_followups(upgraded)
        assert len(fups) == 1
        assert fups.iloc[0]["followup_date"] == "2026-11-28"
    finally:
        upgraded.close()


def test_release_zip_contents_and_fresh_install_apptest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Build release ZIP, verify manifest/exclusions, extract fresh install, and run AppTest."""
    zip_path = build_release_zip(PROJECT_ROOT, tmp_path / f"{RELEASE_ROOT_NAME}.zip")
    assert zip_path.exists()

    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        assert f"{RELEASE_ROOT_NAME}/app.py" in names
        assert f"{RELEASE_ROOT_NAME}/asgi_app.py" in names
        assert f"{RELEASE_ROOT_NAME}/mobile_pwa/index.html" in names
        assert f"{RELEASE_ROOT_NAME}/mobile_pwa/app.js" in names
        assert f"{RELEASE_ROOT_NAME}/mobile_pwa/sw.js" in names
        assert f"{RELEASE_ROOT_NAME}/README.md" in names
        assert f"{RELEASE_ROOT_NAME}/CHANGELOG.md" in names
        assert f"{RELEASE_ROOT_NAME}/RELEASE_NOTES_v2.5.0.md" in names
        assert f"{RELEASE_ROOT_NAME}/RELEASE_NOTES_v3.0.0.md" in names
        assert f"{RELEASE_ROOT_NAME}/docs/DATABASE_SCHEMA.md" in names
        assert f"{RELEASE_ROOT_NAME}/docs/USER_REPORTS_HELP.md" in names
        assert f"{RELEASE_ROOT_NAME}/config.yaml" in names
        assert f"{RELEASE_ROOT_NAME}/requirements.txt" in names
        assert f"{RELEASE_ROOT_NAME}/run_windows.bat" in names
        assert f"{RELEASE_ROOT_NAME}/run_mac_linux.sh" in names
        assert f"{RELEASE_ROOT_NAME}/scripts/recover_admin.py" in names
        assert f"{RELEASE_ROOT_NAME}/seed/MARG-EXPORT021126.zip" in names

        # Ensure no runtime SQLite, backups, logs, or pycache leaked into distribution
        assert not any(
            n.endswith(".sqlite") or "__pycache__" in n or "/.kotlin/" in n or n.endswith(".pyc")
            for n in names
        )
        assert not any("/backups/pre_migration_" in n for n in names)

        # Verify seed ZIP integrity matches workspace seed ZIP
        packaged_seed = zf.read(f"{RELEASE_ROOT_NAME}/seed/MARG-EXPORT021126.zip")
        assert hashlib.sha256(packaged_seed).hexdigest() == hashlib.sha256(SEED_ZIP.read_bytes()).hexdigest()

        extract_root = tmp_path / "fresh_install"
        zf.extractall(extract_root)

    fresh_dir = extract_root / RELEASE_ROOT_NAME
    monkeypatch.setenv("AARADHYA_DATA_DIR", str(fresh_dir / "data"))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(fresh_dir / "snapshots"))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(fresh_dir / "backups"))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(fresh_dir / "logs"))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(fresh_dir / "data" / "aaradhya_intelligence.sqlite"))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(fresh_dir / "app.py"), default_timeout=45).run()
        assert not at.exception, f"Fresh extracted install first-run raised: {[e.value for e in at.exception]}"
        assert any("Initial Administrator Setup Required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value("AdminPass#2026")
        at.text_input[3].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception, f"Fresh extracted install raised: {[e.value for e in at.exception]}"
        assert not at.error
        metric_map = {m.label: m.value for m in at.metric}
        assert metric_map["Recorded sales"] == "₹56,84,841"
        assert metric_map["Sales invoices"] == "1,196"
        assert metric_map["Customers"] == "143"
        assert metric_map["Repeat purchasers"] == "111"
    finally:
        st.cache_resource.clear()
