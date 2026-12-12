"""Comprehensive v1.6.1 test suite covering AUTH, SESS, RBAC, REC, BACK, regression, and upgrades."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
import threading
import zipfile
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.backup_restore as backup_restore_mod
from core.action_engine import (
    create_opportunity,
    sync_actions_for_snapshot,
    update_action,
    update_opportunity,
)
from core.audit_engine import save_app_setting
from core.auth import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    ROLE_OPERATION_PERMISSIONS,
    authenticate_user,
    change_user_password,
    count_active_admins,
    count_users,
    create_first_admin,
    create_user,
    get_allowed_sections,
    get_user_by_id,
    has_permission,
    hash_password,
    is_rbac_enabled,
    list_users,
    recover_administrator_local,
    require_permission,
    set_rbac_enabled,
    update_user_role,
    validate_session_user,
    verify_password,
)
from core.backup_restore import (
    create_database_backup,
    create_full_backup_bundle,
    restore_from_backup_bytes,
)
from core.config import load_config
from core.data_import import analyze_zip
from core.database import (
    delete_snapshot,
    init_db,
    insert_field_visit,
    load_audit_log,
    load_snapshots,
    save_customer_assignment,
    save_product_master_mapping,
    save_snapshot,
    update_field_visit,
    update_visit_followup,
)
from scripts import recover_admin as recover_admin_cli

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"

STRONG_PW_A = "AdminStrong#2026"
STRONG_PW_B = "OperatorPass#2026"


def _init_env_db(tmp_path: Path, name: str = "aaradhya_intelligence.sqlite"):
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    log_dir = tmp_path / "logs"
    db_path = data_dir / name
    con = init_db(db_path, data_dir, archive_dir, backup_dir)
    return con, db_path, data_dir, archive_dir, backup_dir, log_dir


def _set_app_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db_path: Path):
    monkeypatch.setenv("AARADHYA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(tmp_path / "snapshots"))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()


# ---------------------------------------------------------------------------
# AUTH-01 .. AUTH-10: Mandatory authentication & password policy
# ---------------------------------------------------------------------------


def test_auth_01_to_09_mandatory_auth_password_policy_and_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AUTH-01..AUTH-09: mandatory auth, password lengths, confirmation, hashing, deactivation."""
    con, db_path, _, _, _, _ = _init_env_db(tmp_path)
    try:
        # AUTH-01: authentication is mandatory and cannot be disabled
        assert is_rbac_enabled(con) is True
        with pytest.raises(ValueError, match="(?i)mandatory"):
            set_rbac_enabled(con, False)

        # AUTH-02 & AUTH-03: password policy boundaries (12..128 chars)
        with pytest.raises(ValueError, match=str(MIN_PASSWORD_LENGTH)):
            create_first_admin(
                con,
                username="admin1",
                display_name="Admin One",
                password="a" * (MIN_PASSWORD_LENGTH - 1),
                password_confirmation="a" * (MIN_PASSWORD_LENGTH - 1),
            )
        with pytest.raises(ValueError, match=str(MAX_PASSWORD_LENGTH)):
            create_first_admin(
                con,
                username="admin1",
                display_name="Admin One",
                password="b" * (MAX_PASSWORD_LENGTH + 1),
                password_confirmation="b" * (MAX_PASSWORD_LENGTH + 1),
            )

        # AUTH-04: confirmation mismatch rejected
        with pytest.raises(ValueError, match="do not match"):
            create_first_admin(
                con,
                username="admin1",
                display_name="Admin One",
                password=STRONG_PW_A,
                password_confirmation=STRONG_PW_B,
            )

        # AUTH-05: blank username/display name rejected
        with pytest.raises(ValueError):
            create_first_admin(
                con,
                username="   ",
                display_name="Admin One",
                password=STRONG_PW_A,
                password_confirmation=STRONG_PW_A,
            )

        # Valid 128-char boundary accepted and creates initial Administrator
        pw_128 = "A" * MAX_PASSWORD_LENGTH
        admin_id = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password=pw_128,
            password_confirmation=pw_128,
        )
        assert admin_id > 0

        # AUTH-06 & AUTH-07: duplicate username rejected; salted PBKDF2 never leaks secrets
        with pytest.raises((ValueError, sqlite3.IntegrityError)):
            create_user(
                con,
                username="admin1",
                display_name="Dup",
                role="Read-only",
                password=STRONG_PW_B,
                password_confirmation=STRONG_PW_B,
                acting_user_id=admin_id,
            )
        with pytest.raises(ValueError, match="Unsupported role"):
            create_user(
                con,
                username="badrole",
                display_name="Bad Role",
                role="SuperHacker",
                password=STRONG_PW_B,
                password_confirmation=STRONG_PW_B,
                acting_user_id=admin_id,
            )

        stored_hash = con.execute(
            "SELECT password_hash FROM users WHERE user_id=?", (admin_id,)
        ).fetchone()[0]
        assert stored_hash.startswith("pbkdf2_sha256$200000$")
        assert pw_128 not in stored_hash
        assert "password_hash" not in (get_user_by_id(con, admin_id) or {})
        assert "password_hash" not in list_users(con).columns

        # AUTH-09: change_user_password rotates credentials cleanly
        change_user_password(
            con,
            username="admin1",
            new_password=STRONG_PW_A,
            password_confirmation=STRONG_PW_A,
            acting_user_id=admin_id,
        )
        assert authenticate_user(con, "admin1", pw_128) is None
        assert authenticate_user(con, "admin1", STRONG_PW_A)["user_id"] == admin_id

        # AUTH-08: deactivation blocks sign-in
        rep_id = create_user(
            con,
            username="rep_a",
            display_name="Rep A",
            role="Sales Representative",
            password=STRONG_PW_B,
            password_confirmation=STRONG_PW_B,
            acting_user_id=admin_id,
        )
        assert authenticate_user(con, "rep_a", STRONG_PW_B)["user_id"] == rep_id
        update_user_role(
            con,
            username="rep_a",
            role="Sales Representative",
            is_active=False,
            acting_user_id=admin_id,
        )
        assert authenticate_user(con, "rep_a", STRONG_PW_B) is None
    finally:
        con.close()

    # AUTH-01 + AUTH-10 UI verification via AppTest
    _set_app_env(monkeypatch, tmp_path, db_path)
    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert not at.exception
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value(STRONG_PW_A)
        at.form_submit_button[0].click().run()
        assert not at.exception

        at.radio(key="main_nav_section").set_value("Settings & Administration").run()
        assert not at.exception
        assert any("User Accounts & Access Control" in m.value for m in at.markdown)
        assert not any("Disable RBAC" in b.label or "Enable RBAC" in b.label for b in at.button)

        # Weak password via create_user_form triggers UI error without crash
        [t for t in at.text_input if t.label == "Username"][0].set_value("rep_ui")
        [t for t in at.text_input if t.label == "Display name"][0].set_value("Rep UI")
        [s for s in at.selectbox if s.label == "Role"][0].select("Sales Representative")
        [t for t in at.text_input if t.label.startswith("Password (")][0].set_value("short")
        [t for t in at.text_input if t.label == "Confirm password"][0].set_value("short")
        create_btn = [b for b in at.form_submit_button if "Create user" in b.label][0]
        create_btn.click().run()
        assert not at.exception
        assert any("12 characters" in e.value for e in at.error)
    finally:
        st.cache_resource.clear()


# ---------------------------------------------------------------------------
# SESS-01 .. SESS-06: First-admin concurrency & session revalidation
# ---------------------------------------------------------------------------


def test_sess_01_to_06_first_admin_race_and_session_revalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """SESS-01..SESS-06: concurrent first-admin atomicity, role refresh, deactivation, tampering, sign out."""
    con, db_path, data_dir, archive_dir, backup_dir, _ = _init_env_db(tmp_path)
    con.close()

    # SESS-02: two threads race create_first_admin simultaneously
    barrier = threading.Barrier(2)
    results: list[tuple[str, object]] = []
    lock = threading.Lock()

    def _worker(uname: str):
        wcon = init_db(db_path, data_dir, archive_dir, backup_dir)
        try:
            barrier.wait(timeout=10)
            uid = create_first_admin(
                wcon,
                username=uname,
                display_name=uname.upper(),
                password=STRONG_PW_A,
                password_confirmation=STRONG_PW_A,
            )
            with lock:
                results.append(("ok", uid))
        except Exception as exc:
            with lock:
                results.append(("err", str(exc)))
        finally:
            wcon.close()

    t1 = threading.Thread(target=_worker, args=("first_a",))
    t2 = threading.Thread(target=_worker, args=("first_b",))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    ok_res = [r for r in results if r[0] == "ok"]
    err_res = [r for r in results if r[0] == "err"]
    assert len(ok_res) == 1
    assert len(err_res) == 1

    con = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        assert count_users(con) == 1
        admin_id = int(ok_res[0][1])

        # SESS-01: subsequent create_first_admin always rejected
        with pytest.raises(ValueError, match="already complete"):
            create_first_admin(
                con,
                username="second_admin",
                display_name="Second",
                password=STRONG_PW_A,
                password_confirmation=STRONG_PW_A,
            )

        # SESS-03 & SESS-05: role change & tampered session state reset to DB role
        rep_id = create_user(
            con,
            username="rep1",
            display_name="Rep One",
            role="Read-only",
            password=STRONG_PW_B,
            password_confirmation=STRONG_PW_B,
            acting_user_id=admin_id,
        )
        tampered = {"user_id": rep_id, "username": "admin1", "role": "Administrator"}
        validated = validate_session_user(con, tampered)
        assert validated is not None
        assert validated["role"] == "Read-only"
        assert validated["username"] == "rep1"

        update_user_role(
            con,
            username="rep1",
            role="Sales Manager",
            is_active=True,
            acting_user_id=admin_id,
        )
        refreshed = validate_session_user(con, {"user_id": rep_id})
        assert refreshed is not None and refreshed["role"] == "Sales Manager"

        # SESS-04: deactivated or nonexistent user returns None
        update_user_role(
            con,
            username="rep1",
            role="Sales Manager",
            is_active=False,
            acting_user_id=admin_id,
        )
        assert validate_session_user(con, {"user_id": rep_id}) is None
        assert validate_session_user(con, {"user_id": 99999}) is None
    finally:
        con.close()

    # SESS-05 & SESS-06 in AppTest: tampered session dropped/corrected & Sign out returns to login
    _set_app_env(monkeypatch, tmp_path, db_path)
    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.session_state["current_user"] = {"user_id": 99999, "role": "Administrator"}
        at.run()
        assert any("Sign in required" in s.value for s in at.subheader)

        con_lookup = init_db(db_path, data_dir, archive_dir, backup_dir)
        uname = con_lookup.execute("SELECT username FROM users WHERE user_id=?", (admin_id,)).fetchone()[0]
        con_lookup.close()

        at.text_input[0].set_value(uname)
        at.text_input[1].set_value(STRONG_PW_A)
        at.form_submit_button[0].click().run()
        assert not at.exception
        assert any(b.label == "Sign out" for b in at.button)

        signout_btn = [b for b in at.button if b.label == "Sign out"][0]
        signout_btn.click().run()
        assert any("Sign in required" in s.value for s in at.subheader)
    finally:
        st.cache_resource.clear()


# ---------------------------------------------------------------------------
# RBAC-01 .. RBAC-10: Role permissions, Admin protection, server-side gates
# ---------------------------------------------------------------------------


def test_rbac_01_to_10_role_matrix_admin_protection_and_direct_core_denials(tmp_path: Path):
    """RBAC-01..RBAC-10: verify role permissions, last-admin lock, and server-side PermissionErrors."""
    con, db_path, _, archive_dir, backup_dir, _ = _init_env_db(tmp_path)
    cfg = load_config()
    try:
        admin1 = create_first_admin(
            con,
            username="admin1",
            display_name="Admin 1",
            password=STRONG_PW_A,
            password_confirmation=STRONG_PW_A,
        )
        mgmt_id = create_user(
            con,
            username="mgmt1",
            display_name="Management",
            role="Management",
            password=STRONG_PW_B,
            password_confirmation=STRONG_PW_B,
            acting_user_id=admin1,
        )
        mgr_id = create_user(
            con,
            username="mgr1",
            display_name="Sales Mgr",
            role="Sales Manager",
            password=STRONG_PW_B,
            password_confirmation=STRONG_PW_B,
            acting_user_id=admin1,
        )
        rep_id = create_user(
            con,
            username="rep1",
            display_name="Sales Rep",
            role="Sales Representative",
            password=STRONG_PW_B,
            password_confirmation=STRONG_PW_B,
            acting_user_id=admin1,
        )
        ro_id = create_user(
            con,
            username="viewer1",
            display_name="Read Only",
            role="Read-only",
            password=STRONG_PW_B,
            password_confirmation=STRONG_PW_B,
            acting_user_id=admin1,
        )

        # RBAC-01..08: permission matrix checks + sidebar visibility
        assert ROLE_OPERATION_PERMISSIONS["Read-only"] == frozenset({"view_dashboards"})
        assert has_permission("Sales Representative", "manage_field_visits") is True
        assert has_permission("Sales Representative", "upload_snapshot") is False
        assert has_permission("Sales Manager", "manage_field_visits") is True
        assert has_permission("Sales Manager", "upload_snapshot") is False
        assert has_permission("Management", "upload_snapshot") is True
        assert has_permission("Management", "view_audit_history") is True
        assert has_permission("Management", "backup_restore") is False
        assert has_permission("Administrator", "manage_users") is True

        assert "Settings & Administration" not in get_allowed_sections("Management")
        assert "Sales Team & Territory" not in get_allowed_sections("Read-only")

        # RBAC-09: sole active Administrator cannot be deactivated or demoted; confirm_admin_change check
        with pytest.raises(ValueError, match="last active Administrator"):
            update_user_role(
                con, username="admin1", role="Management", is_active=True, acting_user_id=admin1
            )
        with pytest.raises(ValueError, match="last active Administrator"):
            update_user_role(
                con, username="admin1", role="Administrator", is_active=False, acting_user_id=admin1
            )

        admin2 = create_user(
            con,
            username="admin2",
            display_name="Admin 2",
            role="Administrator",
            password=STRONG_PW_A,
            password_confirmation=STRONG_PW_A,
            acting_user_id=admin1,
        )
        assert count_active_admins(con) == 2
        with pytest.raises(ValueError, match="(?i)confirmation is required"):
            update_user_role(
                con,
                username="admin2",
                role="Management",
                is_active=True,
                acting_user_id=admin1,
                confirm_admin_change=False,
            )
        update_user_role(
            con,
            username="admin2",
            role="Management",
            is_active=True,
            acting_user_id=admin1,
            confirm_admin_change=True,
        )
        assert count_active_admins(con) == 1

        # RBAC-10: direct core mutating calls bypassing UI must raise PermissionError
        raw = SEED_ZIP.read_bytes()
        res = analyze_zip(raw, SEED_ZIP.name)
        ok, key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=admin1)
        assert ok

        with pytest.raises(PermissionError):
            require_permission(con, None, "view_dashboards")
        with pytest.raises(PermissionError):
            create_user(
                con,
                username="illegal",
                display_name="Illegal",
                role="Administrator",
                password=STRONG_PW_B,
                password_confirmation=STRONG_PW_B,
                acting_user_id=mgr_id,
            )
        with pytest.raises(PermissionError):
            save_snapshot(con, archive_dir, res, "unauth.zip", raw, acting_user_id=ro_id)
        with pytest.raises(PermissionError):
            delete_snapshot(con, archive_dir, key, acting_user_id=mgmt_id)
        with pytest.raises(PermissionError):
            insert_field_visit(
                con,
                visit_date="2026-11-01",
                representative="R",
                customer_code="C1",
                customer_name="Shop",
                purpose="Order follow-up",
                status="Planned",
                outcome="Pending",
                order_value=0.0,
                next_followup=None,
                notes="",
                snapshot_key=key,
                acting_user_id=ro_id,
            )
        with pytest.raises(PermissionError):
            save_customer_assignment(
                con, customer_code="C1", assigned_rep="R", territory="T", acting_user_id=ro_id
            )
        with pytest.raises(PermissionError):
            save_product_master_mapping(
                con, snapshot_key=key, product_code="P1", category="Cat", acting_user_id=ro_id
            )
        with pytest.raises(PermissionError):
            sync_actions_for_snapshot(
                con, key, res["customers"], pd.DataFrame(), cfg, acting_user_id=ro_id
            )
        with pytest.raises(PermissionError):
            update_action(con, action_id=1, new_status="Assigned", assigned_to="R", acting_user_id=ro_id)
        with pytest.raises(PermissionError):
            create_opportunity(
                con,
                snapshot_key=key,
                customer_code="C1",
                customer_name="Shop",
                opportunity_type="Reactivation",
                priority="High",
                assigned_rep="R",
                proposed_action="Call",
                followup_date=None,
                acting_user_id=ro_id,
            )
        with pytest.raises(PermissionError):
            update_opportunity(
                con,
                opportunity_id=1,
                status="Closed",
                assigned_rep="R",
                followup_date=None,
                outcome="",
                notes="",
                acting_user_id=ro_id,
            )
        with pytest.raises(PermissionError):
            update_field_visit(
                con, visit_id=1, status="Completed", outcome="Order placed", order_value=0.0, notes="", acting_user_id=ro_id
            )
        with pytest.raises(PermissionError):
            update_visit_followup(
                con,
                followup_id=1,
                status="Completed",
                assigned_to="R",
                followup_date="2026-11-10",
                priority="Medium",
                notes="",
                acting_user_id=ro_id,
            )
        with pytest.raises(PermissionError):
            save_app_setting(con, "k", "v", acting_user_id=mgr_id)
        with pytest.raises(PermissionError):
            create_database_backup(db_path, backup_dir, con=con, acting_user_id=mgmt_id)
        with pytest.raises(PermissionError):
            create_full_backup_bundle(db_path, archive_dir, backup_dir, con=con, acting_user_id=mgr_id)
        with pytest.raises(PermissionError):
            restore_from_backup_bytes(b"abc", db_path, archive_dir, backup_dir, con=con, acting_user_id=rep_id)
    finally:
        con.close()


# ---------------------------------------------------------------------------
# REC-01 .. REC-05: Local-machine Administrator recovery
# ---------------------------------------------------------------------------


def test_rec_01_to_05_local_admin_recovery_cli_and_lockout_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """REC-01..REC-05: host confirmation gate, recovery CLI, lockout notice, audit log."""
    con, db_path, data_dir, archive_dir, backup_dir, _ = _init_env_db(tmp_path)
    try:
        # REC-01: unconfirmed programmatic call denied
        with pytest.raises(PermissionError):
            recover_administrator_local(
                con,
                username="rec_admin",
                display_name="Recovered",
                password=STRONG_PW_A,
                password_confirmation=STRONG_PW_A,
                local_machine_confirmed=False,
            )

        # Create only non-admin user -> triggers active admin == 0 lockout scenario
        uid = create_first_admin(
            con,
            username="temp_admin",
            display_name="Temp",
            password=STRONG_PW_A,
            password_confirmation=STRONG_PW_A,
        )
        # Simulate external loss of active admin (e.g. direct DB modification or legacy disabled row)
        con.execute("UPDATE users SET is_active=0 WHERE user_id=?", (uid,))
        con.commit()
        assert count_active_admins(con) == 0
    finally:
        con.close()

    # REC-04: AppTest login screen displays recovery command & exposes NO unauthenticated registration
    _set_app_env(monkeypatch, tmp_path, db_path)
    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert not at.exception
        assert any("Sign in required" in s.value for s in at.subheader)
        assert any("scripts/recover_admin.py" in w.value for w in at.warning)
        assert not any("Create Administrator account" in b.label for b in at.form_submit_button)
    finally:
        st.cache_resource.clear()

    # REC-02, REC-03, REC-05: execute recovery CLI via host environment & inspect audit log
    answers = iter([STRONG_PW_A, STRONG_PW_A])
    monkeypatch.setattr(sys, "argv", ["recover_admin.py", "--username", "temp_admin", "--display-name", "Restored Admin"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(answers))
    rc = recover_admin_cli.main()
    assert rc == 0

    con2 = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        assert count_active_admins(con2) == 1
        user = authenticate_user(con2, "temp_admin", STRONG_PW_A)
        assert user is not None and user["role"] == "Administrator"
        alog = load_audit_log(con2)
        assert "admin_local_recovery" in set(alog["action"])
    finally:
        con2.close()


# ---------------------------------------------------------------------------
# BACK-01 .. BACK-08: Manifest checksum verification, stale cleanup, rollback
# ---------------------------------------------------------------------------


def _tamper_zip_bytes(bundle_bytes: bytes, *, replace: dict[str, bytes] | None = None, drop: set[str] | None = None) -> bytes:
    replace = replace or {}
    drop = drop or set()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as src, zipfile.ZipFile(
        out, "w", compression=zipfile.ZIP_DEFLATED
    ) as dst:
        for item in src.infolist():
            if item.filename in drop:
                continue
            data = replace.get(item.filename, src.read(item.filename))
            dst.writestr(item.filename, data)
        for k, v in replace.items():
            if k not in {i.filename for i in src.infolist()}:
                dst.writestr(k, v)
    return out.getvalue()


def test_back_01_to_08_manifest_checksums_stale_cleanup_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """BACK-01..BACK-08: manifest SHA-256 verification, extra/missing files, stale cleanup, rollback."""
    con, db_path, data_dir, archive_dir, backup_dir, _ = _init_env_db(tmp_path)
    try:
        admin_id = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password=STRONG_PW_A,
            password_confirmation=STRONG_PW_A,
        )
        raw = SEED_ZIP.read_bytes()
        res = analyze_zip(raw, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=admin_id)
        assert ok

        _, bundle_bytes = create_full_backup_bundle(
            db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
        )

        # BACK-01: manifest.json contains SHA-256 for database + snapshot ZIPs
        with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            snap_entries = manifest["snapshots"]
            assert len(snap_entries) == 1
            snap_entry_name = f"snapshots/{snap_entries[0]['name']}"
            assert manifest["database"]["sha256"] == hashlib.sha256(
                zf.read("data/aaradhya_intelligence.sqlite")
            ).hexdigest()

        # BACK-02: missing manifest rejected
        no_manifest = _tamper_zip_bytes(bundle_bytes, drop={"manifest.json"})
        with pytest.raises(ValueError, match="manifest.json"):
            restore_from_backup_bytes(
                no_manifest, db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )

        # BACK-03: corrupted database SHA-256 rejected
        bad_db = _tamper_zip_bytes(bundle_bytes, replace={"data/aaradhya_intelligence.sqlite": b"corrupted"})
        with pytest.raises(ValueError, match="checksum"):
            restore_from_backup_bytes(
                bad_db, db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )

        # BACK-04: corrupted snapshot ZIP, missing snapshot ZIP, extra snapshot ZIP all rejected
        bad_snap = _tamper_zip_bytes(bundle_bytes, replace={snap_entry_name: b"tampered-zip"})
        with pytest.raises(ValueError, match="checksum"):
            restore_from_backup_bytes(
                bad_snap, db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )

        missing_snap = _tamper_zip_bytes(bundle_bytes, drop={snap_entry_name})
        with pytest.raises(ValueError, match="(?i)missing snapshot"):
            restore_from_backup_bytes(
                missing_snap, db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )

        extra_snap = _tamper_zip_bytes(bundle_bytes, replace={"snapshots/EXTRA_ROGUE.zip": raw})
        with pytest.raises(ValueError, match="unmanifested snapshot"):
            restore_from_backup_bytes(
                extra_snap, db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )

        # BACK-05: snapshot DB SHA-256 mismatch rejected
        bad_manifest = dict(manifest)
        alt_raw = raw + b"\x00"
        bad_manifest["snapshots"] = [
            {
                "name": snap_entries[0]["name"],
                "sha256": hashlib.sha256(alt_raw).hexdigest(),
                "bytes": len(alt_raw),
            }
        ]
        mismatched_bundle = _tamper_zip_bytes(
            bundle_bytes,
            replace={
                snap_entry_name: alt_raw,
                "manifest.json": json.dumps(bad_manifest).encode("utf-8"),
            },
        )
        with pytest.raises(ValueError, match="inventory mismatch"):
            restore_from_backup_bytes(
                mismatched_bundle, db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )

        # BACK-06: stale ZIPs in live archive_dir removed upon valid restore
        stale_zip = archive_dir / "STALE_OLD_SNAPSHOT.zip"
        stale_zip.write_bytes(b"stale")
        assert stale_zip.exists()

        pre_db_bytes = db_path.read_bytes()
        pre_zips = sorted(p.name for p in archive_dir.glob("*.zip"))

        # BACK-07: simulated partial failure during _apply_staged_restore rolls back DB + archive_dir
        def _failing_apply(staged_db, staged_snapshots, target_db, target_archive):
            target_db.write_bytes(b"corrupt-partial-write")
            for p in list(target_archive.glob("*.zip")):
                p.unlink()
            raise RuntimeError("Simulated I/O failure mid-restore")

        with monkeypatch.context() as mp:
            mp.setattr(backup_restore_mod, "_apply_staged_restore", _failing_apply)
            with pytest.raises(RuntimeError, match="Simulated I/O failure"):
                restore_from_backup_bytes(
                    bundle_bytes,
                    db_path,
                    archive_dir,
                    backup_dir,
                    con=con,
                    acting_user_id=admin_id,
                    active_con=con,
                )

        assert db_path.read_bytes() != b"corrupt-partial-write"
        assert sorted(p.name for p in archive_dir.glob("*.zip")) == pre_zips

        # Re-open live connection after simulated active_con close, verify DB state rolled back, and perform clean restore
        con = init_db(db_path, data_dir, archive_dir, backup_dir)
        assert con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        info = restore_from_backup_bytes(
            bundle_bytes,
            db_path,
            archive_dir,
            backup_dir,
            con=con,
            acting_user_id=admin_id,
            active_con=con,
        )
        assert info["snapshots"] == 1
        assert info["restored_archive_zips"] == 1
        assert not stale_zip.exists()

        # BACK-08: raw SQLite backup restore + non-SQLite rejection
        con = init_db(db_path, data_dir, archive_dir, backup_dir)
        raw_bkp = create_database_backup(db_path, backup_dir, label="raw", con=con, acting_user_id=admin_id)
        with pytest.raises(ValueError):
            restore_from_backup_bytes(
                b"not-sqlite-or-zip", db_path, archive_dir, backup_dir, con=con, acting_user_id=admin_id
            )
        raw_info = restore_from_backup_bytes(
            raw_bkp.read_bytes(),
            db_path,
            archive_dir,
            backup_dir,
            con=con,
            acting_user_id=admin_id,
            active_con=con,
        )
        assert raw_info["snapshots"] == 1
    finally:
        try:
            con.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Upgrade parity from v1.6 database with pre-existing users
# ---------------------------------------------------------------------------


def test_v16_existing_users_upgrade_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Pre-existing v1.6 user accounts & hashes continue working under mandatory v1.6.1 login."""
    con, db_path, data_dir, archive_dir, backup_dir, _ = _init_env_db(tmp_path)
    try:
        # Simulate legacy v1.6 DB with existing user & app_setting rbac_enabled='0'
        legacy_hash = hash_password("LegacyStrong#2026")
        con.execute(
            """INSERT INTO users(username, display_name, role, password_hash, is_active, created_at, updated_at)
               VALUES ('legacy_admin', 'Legacy Admin', 'Administrator', ?, 1, '2026-11-20T10:00:00', '2026-11-20T10:00:00')""",
            (legacy_hash,),
        )
        con.execute(
            "INSERT OR REPLACE INTO app_settings(setting_key, setting_value, updated_at) VALUES ('rbac_enabled', '0', '2026-11-20')"
        )
        con.commit()
    finally:
        con.close()

    # Re-open via init_db: login is still mandatory even though legacy app_settings had rbac_enabled='0'
    con2 = init_db(db_path, data_dir, archive_dir, backup_dir)
    try:
        assert is_rbac_enabled(con2) is True
        user = authenticate_user(con2, "legacy_admin", "LegacyStrong#2026")
        assert user is not None and user["role"] == "Administrator"
        assert verify_password("LegacyStrong#2026", legacy_hash) is True
    finally:
        con2.close()

    _set_app_env(monkeypatch, tmp_path, db_path)
    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert any("Sign in required" in s.value for s in at.subheader)
        at.text_input[0].set_value("legacy_admin")
        at.text_input[1].set_value("LegacyStrong#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception
        con_check = init_db(db_path, data_dir, archive_dir, backup_dir)
        try:
            assert not load_snapshots(con_check).empty
        finally:
            con_check.close()
    finally:
        st.cache_resource.clear()


def test_credentials_persist_across_app_relaunch_and_admin_recovery_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Credentials created via UI/API persist across full cache clear and AppTest relaunch."""
    con, db_path, data_dir, archive_dir, backup_dir, _ = _init_env_db(tmp_path)
    con.close()

    _set_app_env(monkeypatch, tmp_path, db_path)
    try:
        # First launch: create initial Administrator via setup UI
        at1 = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert any("Initial Administrator Setup" in s.value for s in at1.subheader)
        at1.text_input[0].set_value("Aaradhya")
        at1.text_input[1].set_value("Hiranmaya Mohapatra")
        at1.text_input[2].set_value(STRONG_PW_A)
        at1.text_input[3].set_value(STRONG_PW_A)
        at1.form_submit_button[0].click().run()
        assert not at1.exception
        assert any("Sign in required" in s.value for s in at1.subheader)

        # Sign in and create a secondary user via Settings UI
        at1.text_input[0].set_value("  aaradhya ")
        at1.text_input[1].set_value(STRONG_PW_A)
        at1.form_submit_button[0].click().run()
        assert not at1.exception
        assert any(b.label == "Sign out" for b in at1.button)

        at1.radio(key="main_nav_section").set_value("Settings & Administration").run()
        [t for t in at1.text_input if t.label == "Username"][0].set_value("fieldrep1")
        [t for t in at1.text_input if t.label == "Display name"][0].set_value("Field Rep One")
        [s for s in at1.selectbox if s.label == "Role"][0].select("Sales Representative")
        [t for t in at1.text_input if t.label.startswith("Password (")][0].set_value(STRONG_PW_B)
        [t for t in at1.text_input if t.label == "Confirm password"][0].set_value(STRONG_PW_B)
        create_btn = [b for b in at1.form_submit_button if "Create user" in b.label][0]
        create_btn.click().run()
        assert not at1.exception

        # Simulate complete app restart / process relaunch
        st.cache_resource.clear()
        at2 = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        assert any("Sign in required" in s.value for s in at2.subheader)
        assert any(db_path.name in c.value for c in at2.caption)

        at2.text_input[0].set_value("AARADHYA")
        at2.text_input[1].set_value(STRONG_PW_A)
        at2.form_submit_button[0].click().run()
        assert not at2.exception
        assert any(b.label == "Sign out" for b in at2.button)

        # Also verify secondary user sign-in after another relaunch
        st.cache_resource.clear()
        at3 = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at3.text_input[0].set_value("fieldrep1")
        at3.text_input[1].set_value(STRONG_PW_B)
        at3.form_submit_button[0].click().run()
        assert not at3.exception
        assert any(b.label == "Sign out" for b in at3.button)
    finally:
        st.cache_resource.clear()
