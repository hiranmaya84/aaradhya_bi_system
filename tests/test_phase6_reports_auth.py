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

from app_modules.help_view import REPORT_HELP_GUIDE
from core.alert_engine import acknowledge_alert, load_alerts, sync_alerts
from core.auth import (
    NAV_SECTIONS,
    ROLES,
    authenticate_user,
    create_first_admin,
    create_user,
    get_allowed_sections,
    hash_password,
    is_rbac_enabled,
    list_users,
    set_rbac_enabled,
    update_user_role,
    verify_password,
)
from core.config import load_config
from core.data_import import analyze_zip
from core.database import (
    init_db,
    load_customer_assignments,
    load_field_visits,
    load_import_audit,
    load_invoice_lines,
    load_invoices,
    load_monthly,
    load_product_master,
    load_snapshots,
    load_visit_followups,
    log_import_attempt,
    save_snapshot,
)
from core.report_engine import (
    REPORT_CATALOG,
    generate_report_bundle,
    load_report_history,
    record_report_history,
    send_report_email,
)
from exports.excel_export import build_report_excel_bytes
from exports.pdf_export import build_report_pdf_bytes

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def test_all_eight_reports_excel_pdf_and_history(tmp_path: Path):
    """Verify all 8 Blueprint reports export valid Excel & PDF files and log to report_history."""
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

        selected = load_snapshots(con).iloc[0]
        monthly = load_monthly(con, key)
        invdf = load_invoices(con, key)
        lines_df = load_invoice_lines(con, key)
        visits = load_field_visits(con)
        followups = load_visit_followups(con)
        assignments = load_customer_assignments(con)
        products_df = load_product_master(con, key)

        for report_name, freq in REPORT_CATALOG:
            bundle = generate_report_bundle(
                report_name=report_name,
                selected=selected,
                cust=res["customers"],
                monthly=monthly,
                invdf=invdf,
                lines_df=lines_df,
                visits=visits,
                followups=followups,
                assignments=assignments,
                products_df=products_df,
                cfg=cfg,
            )
            assert bundle["title"] == report_name
            assert bundle["frequency"] == freq

            xlsx = build_report_excel_bytes(bundle)
            wb = load_workbook(io.BytesIO(xlsx))
            assert "Summary" in wb.sheetnames

            pdf = build_report_pdf_bytes(bundle)
            assert pdf.startswith(b"%PDF")

            rid = record_report_history(con, bundle=bundle, export_format="XLSX", generated_by="tester")
            assert rid > 0

        hist = load_report_history(con)
        assert len(hist) == len(REPORT_CATALOG)

        # Email delivery never falsely reports success when SMTP is missing/unreachable
        ok_mail, err_msg = send_report_email(
            smtp_host="",
            smtp_port=587,
            username="",
            password="",
            sender="",
            recipient="",
            subject="Test",
            body_text="Test",
        )
        assert ok_mail is False
        assert "required" in err_msg.lower()
    finally:
        con.close()


def test_alerts_generation_deduplication_and_acknowledgement(tmp_path: Path):
    """Verify in-app alert generation, deduplication across refreshes, and acknowledgement."""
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

        log_import_attempt(
            con,
            source_file="BAD.zip",
            sha256="deadbeef",
            snapshot_key=None,
            status="Failed",
            error_message="Missing pro.csv",
        )
        selected = load_snapshots(con).iloc[0]
        monthly = load_monthly(con, key)
        invdf = load_invoices(con, key)
        visits = load_field_visits(con)
        followups = load_visit_followups(con)
        imp_df = load_import_audit(con)

        s1 = sync_alerts(
            con,
            snapshot_row=selected,
            cust=res["customers"],
            monthly=monthly,
            invdf=invdf,
            visits=visits,
            followups=followups,
            import_audit_df=imp_df,
            cfg=cfg,
        )
        assert s1["created"] > 0

        s2 = sync_alerts(
            con,
            snapshot_row=selected,
            cust=res["customers"],
            monthly=monthly,
            invdf=invdf,
            visits=visits,
            followups=followups,
            import_audit_df=imp_df,
            cfg=cfg,
        )
        assert s2["created"] == 0

        alerts = load_alerts(con, active_only=True)
        assert "Snapshot import failure" in set(alerts["alert_type"])
        assert "Data quality warning" in set(alerts["alert_type"])

        aid = int(alerts.iloc[0]["alert_id"])
        acknowledge_alert(con, aid, actor="manager1")
        active_after = load_alerts(con, active_only=True)
        assert aid not in set(active_after["alert_id"])
    finally:
        con.close()


def test_rbac_password_hashing_roles_and_apptest_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify salted PBKDF2 hashing, mandatory authentication, role permissions, and login gate."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    con = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        pw_hash = hash_password("Secret#2026!Strong")
        assert "Secret#2026!Strong" not in pw_hash
        assert pw_hash.startswith("pbkdf2_sha256$")
        assert verify_password("Secret#2026!Strong", pw_hash) is True
        assert verify_password("wrong", pw_hash) is False

        # Mandatory authentication cannot be disabled
        assert is_rbac_enabled(con) is True
        with pytest.raises(ValueError, match="(?i)mandatory"):
            set_rbac_enabled(con, False)

        admin_id = create_first_admin(
            con,
            username="admin1",
            display_name="Admin User",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        create_user(
            con,
            username="rep1",
            display_name="Field Rep",
            role="Sales Representative",
            password="RepPass#2026!",
            password_confirmation="RepPass#2026!",
            acting_user_id=admin_id,
        )

        # Verify password hashes are never exposed by list_users
        users_df = list_users(con)
        assert "password_hash" not in users_df.columns

        assert authenticate_user(con, "admin1", "AdminPass#2026")["role"] == "Administrator"
        assert authenticate_user(con, "admin1", "badpass") is None

        assert "Settings & Administration" in get_allowed_sections("Administrator")
        assert "Settings & Administration" not in get_allowed_sections("Sales Representative")
        assert "Data & Audit Centre" not in get_allowed_sections("Read-only")

        update_user_role(
            con,
            username="rep1",
            role="Sales Manager",
            is_active=True,
            acting_user_id=admin_id,
        )
        assert authenticate_user(con, "rep1", "RepPass#2026!")["role"] == "Sales Manager"
        assert is_rbac_enabled(con) is True
    finally:
        con.close()

    # AppTest gates unauthenticated user, then allows login
    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert not at.exception
        assert any("Sign in required" in s.value for s in at.subheader)

        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception
        assert list(at.radio(key="main_nav_section").options) == list(NAV_SECTIONS)
    finally:
        st.cache_resource.clear()


def test_apptest_navigate_all_nine_sections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Walk all 9 Blueprint navigation sections after Administrator sign-in with zero exceptions."""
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
        assert not at.exception
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value("AdminPass#2026")
        at.text_input[3].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception
        for section in NAV_SECTIONS:
            at.radio(key="main_nav_section").set_value(section).run()
            assert not at.exception, f"Section '{section}' raised: {[e.value for e in at.exception]}"
            assert not at.error, f"Section '{section}' error: {[e.value for e in at.error]}"
    finally:
        st.cache_resource.clear()


def test_help_report_guide_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Help & Report Guide covers every report pack, loads docs/USER_REPORTS_HELP.md, and filters cleanly."""
    help_doc = PROJECT_ROOT / "docs" / "USER_REPORTS_HELP.md"
    assert help_doc.exists()
    doc_text = help_doc.read_text(encoding="utf-8")

    help_names = {str(item["name"]) for item in REPORT_HELP_GUIDE}
    for report_name, _ in REPORT_CATALOG:
        assert report_name in help_names
        assert report_name in doc_text

    for role in ROLES:
        assert "Help & Report Guide" in get_allowed_sections(role)

    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    log_dir = tmp_path / "logs"
    db_path = data_dir / "aaradhya_intelligence.sqlite"
    con = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        admin_id = create_first_admin(
            con,
            username="admin1",
            display_name="Admin User",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        create_user(
            con,
            username="viewer1",
            display_name="Viewer",
            role="Read-only",
            password="ViewerPass#2026",
            password_confirmation="ViewerPass#2026",
            acting_user_id=admin_id,
        )
    finally:
        con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("viewer1")
        at.text_input[1].set_value("ViewerPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception

        # Works even when snapshots are empty
        at.radio(key="main_nav_section").set_value("Help & Report Guide").run()
        assert not at.exception
        assert not at.error
        assert any("Help & report guide" in s.value for s in at.subheader)

        # Filter by Weekly cadence and search query
        at.segmented_control(key="help_report_freq_filter").set_value("Weekly").run()
        assert not at.exception
        at.text_input(key="help_report_search").set_value("reconciliation").run()
        assert not at.exception
        assert any("Accounting & receivables reconciliation report" in e.label for e in at.expander)
    finally:
        st.cache_resource.clear()
