"""Tests for v2.1.0 Supporting Mobile Field Companion (Migration v13, Sync Engine, ASGI, AppTest)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
import streamlit as st
from starlette.applications import Starlette
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from asgi_app import build_mobile_routes
from core.auth import (
    create_first_admin,
    create_user,
    impersonate_user,
    stop_impersonation,
    update_user_role,
    validate_session_user,
)
from core.config import load_config
from core.data_import import analyze_zip
from core.database import (
    init_db,
    load_customers,
    load_field_visits,
    load_visit_followups,
    save_customer_assignment,
    save_snapshot,
)
from core.financial_reconciliation import load_collection_commitments
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.mobile_sync import (
    build_mobile_bootstrap_payload,
    issue_mobile_session_token,
    process_mobile_sync_batch,
    revoke_mobile_token,
    validate_mobile_token,
)

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


def _seed_env(tmp_path: Path):
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"
    con = init_db(db_path, data_dir=data_dir, archive_dir=archive_dir, backup_dir=backup_dir)
    admin_id = create_first_admin(
        con,
        username="admin1",
        display_name="Admin One",
        password="AdminPass#2026",
        password_confirmation="AdminPass#2026",
    )
    raw = SEED_ZIP.read_bytes()
    res = analyze_zip(raw, SEED_ZIP.name)
    ok, snap_key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=admin_id)
    assert ok
    return con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key


def test_migration_v14_and_token_lifecycle(tmp_path: Path):
    con, _, _, _, _, admin_id, _ = _seed_env(tmp_path)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION == 14
        tables = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"mobile_sessions", "mobile_sync_log"}.issubset(tables)

        rep_id = create_user(
            con,
            username="rep_rahul",
            display_name="Rahul Sharma",
            role="Sales Representative",
            password="RepPass#2026",
            password_confirmation="RepPass#2026",
            acting_user_id=admin_id,
        )
        assert rep_id > 0

        sess = issue_mobile_session_token(
            con, username="rep_rahul", password="RepPass#2026", device_label="Redmi Note"
        )
        assert sess is not None
        token = sess["token"]
        validated = validate_mobile_token(con, token)
        assert validated is not None
        assert validated["username"] == "rep_rahul"
        assert validated["role"] == "Sales Representative"

        # Deactivating user invalidates existing mobile bearer token immediately
        update_user_role(
            con,
            username="rep_rahul",
            role="Sales Representative",
            is_active=False,
            acting_user_id=admin_id,
        )
        assert validate_mobile_token(con, token) is None

        # Reactivate and explicitly revoke token
        update_user_role(
            con,
            username="rep_rahul",
            role="Sales Representative",
            is_active=True,
            acting_user_id=admin_id,
        )
        assert validate_mobile_token(con, token) is not None
        assert revoke_mobile_token(con, token, actor="rep_rahul") is True
        assert validate_mobile_token(con, token) is None
    finally:
        con.close()


def test_rep_scoping_reconciled_guardrail_and_idempotent_sync(tmp_path: Path):
    con, _, _, archive_dir, _, admin_id, snap_key = _seed_env(tmp_path)
    cfg = load_config()
    try:
        create_user(
            con,
            username="rep_a",
            display_name="Rep Alpha",
            role="Sales Representative",
            password="RepAlpha#2026",
            password_confirmation="RepAlpha#2026",
            acting_user_id=admin_id,
        )
        cust_df = load_customers(con, snap_key)
        c1 = str(cust_df.iloc[0]["code"])
        c1_name = str(cust_df.iloc[0]["customer_name"])
        c2 = str(cust_df.iloc[1]["code"])
        c2_name = str(cust_df.iloc[1]["customer_name"])

        save_customer_assignment(
            con, customer_code=c1, assigned_rep="Rep Alpha", territory="Padampur", acting_user_id=admin_id
        )
        save_customer_assignment(
            con, customer_code=c2, assigned_rep="Rep Beta", territory="Bargarh", acting_user_id=admin_id
        )

        # Insert a synthetic Reconciled vs Mismatched ledger metric run for c1
        con.execute(
            """INSERT INTO financial_reconciliation_runs
               (run_at, run_by, snapshot_key, source_file, source_sha256, reporting_date,
                method_version, tolerance_rs, debtor_account_count, reconciled_accounts,
                exception_accounts, total_debtor_ledger, total_bill_outstanding,
                total_unallocated_credits, total_unallocated_advances, quarantined_pending_rows, status)
               VALUES ('2026-11-30T10:00:00', 'admin1', ?, 'TEST.ZIP', 'sha-test', '2026-11-30',
                       '1.0.0', 0.01, 1, 1, 0, 12000.0, 12000.0, 0.0, 0.0, 0, 'Balanced')""",
            (snap_key,),
        )
        run_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        con.execute(
            """INSERT INTO financial_customer_metrics
               (run_id, account_code, account_name, account_group, control_category,
                excluded_from_customer_ci, ledger_opening, ledger_debits, ledger_credits,
                ledger_closing, open_bill_outstanding, unallocated_advances, unallocated_credits,
                other_adjustments, reconciliation_diff, bucket_not_due, bucket_current,
                bucket_1_30, bucket_31_60, bucket_61_90, bucket_90_plus, reconciliation_status,
                financial_risk_eligible, credit_limit, credit_utilization_pct, avg_days_to_pay,
                median_days_to_pay, payment_events, payment_punctuality_pct, broken_commitments_count,
                financial_risk_score, financial_risk_band)
               VALUES (?, ?, ?, 'C6', 'Sundry Debtors', 0, 0.0, 12000.0, 0.0,
                       12000.0, 12000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2000.0,
                       5000.0, 3000.0, 1000.0, 1000.0, 'Reconciled',
                       1, 50000.0, 24.0, 18.0, 15.0, 2, 100.0, 0, 82.0, 'Low Risk')""",
            (run_id, c1, c1_name),
        )
        con.execute(
            """INSERT INTO financial_allocations
               (run_id, account_code, voucher, adj_voucher, vcn, tx_date, allocation_type,
                allocated_amount, source_file, is_reversed)
               VALUES (?, ?, 'RCPT901', '78001', 'AP26000501', '2026-10-20',
                       'Receipt allocated to invoice', 3500.0, 'TEST.ZIP', 0)""",
            (run_id, c1),
        )
        con.commit()

        sess = issue_mobile_session_token(con, username="rep_a", password="RepAlpha#2026")
        assert sess is not None
        rep_user = sess["user"]

        pack = build_mobile_bootstrap_payload(
            con, user=rep_user, snapshot_key=snap_key, cfg=cfg, archive_dir=archive_dir
        )
        codes = {c["code"] for c in pack["customers"]}
        assert codes == {c1}
        assert pack["customers"][0]["reconciliation_status"] == "Reconciled"
        assert pack["customers"][0]["verified_overdue"] == 10000.0
        # Auto-materialized 0-90d near-expiry stock from seed snapshot ZIP + scoped party_ledgers
        assert len(pack["priority_expiry_batches"]) > 0
        assert {b["expiry_bucket"] for b in pack["priority_expiry_batches"]}.issubset(
            {"0-30 days", "31-60 days", "61-90 days"}
        )
        assert {l["account_code"] for l in pack["party_ledgers"]} == {c1}
        pl0 = pack["party_ledgers"][0]
        assert pl0["ledger_closing"] == 12000.0
        assert pl0["buckets"]["d90_plus"] == 1000.0
        assert pl0["last_payment"] is not None
        assert pl0["last_payment"]["amount"] == 3500.0
        assert pl0["last_payment"]["date"] == "2026-10-20"
        assert pl0["last_payment"]["bill_no"] == "AP26000501"
        assert pl0["last_payment"]["days"] >= 0
        assert pl0["last_order"] is not None
        assert pl0["last_order"]["bill_no"]
        assert pl0["last_order"]["date"]
        assert pl0["last_order"]["days"] >= 0

        # If ledger reconciliation status is not Reconciled, verified_overdue must be None
        con.execute(
            "UPDATE financial_customer_metrics SET reconciliation_status='Mismatched' WHERE account_code=?",
            (c1,),
        )
        con.commit()
        pack_mismatched = build_mobile_bootstrap_payload(con, user=rep_user, snapshot_key=snap_key, cfg=cfg)
        assert pack_mismatched["customers"][0]["verified_overdue"] is None
        assert pack_mismatched["customers"][0]["financial_risk_band"] == "Scoring Disabled"

        # Offline sync batch: valid visit + duplicate retry + unauthorized customer rejection + commitment
        sync_items = [
            {
                "client_uuid": "uuid-visit-1",
                "entity_type": "visit",
                "payload": {
                    "visit_date": "2026-11-30",
                    "customer_code": c1,
                    "customer_name": c1_name,
                    "purpose": "Order collection",
                    "status": "Completed",
                    "outcome": "Order received",
                    "order_value": 4500.0,
                    "next_followup": "2026-12-07",
                    "priority": "High",
                    "notes": "Offline visit test",
                },
            },
            {
                "client_uuid": "uuid-visit-other-rep",
                "entity_type": "visit",
                "payload": {
                    "visit_date": "2026-11-30",
                    "customer_code": c2,
                    "customer_name": c2_name,
                    "purpose": "Order collection",
                    "status": "Completed",
                    "outcome": "No order",
                    "order_value": 0.0,
                },
            },
            {
                "client_uuid": "uuid-comm-1",
                "entity_type": "commitment",
                "payload": {
                    "account_code": c1,
                    "account_name": c1_name,
                    "promised_date": "2026-12-05",
                    "promised_amount": 5000.0,
                    "notes": "UPI on Friday",
                },
            },
        ]
        res1 = process_mobile_sync_batch(con, user=rep_user, items=sync_items, snapshot_key=snap_key)
        assert res1["applied"] == 2
        assert res1["rejected"] == 1
        assert res1["duplicates"] == 0

        # Idempotent retry of the first visit & commitment
        res2 = process_mobile_sync_batch(con, user=rep_user, items=[sync_items[0], sync_items[2]], snapshot_key=snap_key)
        assert res2["applied"] == 0
        assert res2["duplicates"] == 2
        assert len(load_field_visits(con)) == 1
        assert len(load_visit_followups(con)) == 1
        assert len(load_collection_commitments(con)) == 1

        # Complete the generated follow-up via followup_update sync
        fup_id = int(load_visit_followups(con).iloc[0]["followup_id"])
        res3 = process_mobile_sync_batch(
            con,
            user=rep_user,
            items=[
                {
                    "client_uuid": "uuid-fup-complete-1",
                    "entity_type": "followup_update",
                    "payload": {"followup_id": fup_id, "status": "Completed", "notes": "Done"},
                }
            ],
            snapshot_key=snap_key,
        )
        assert res3["applied"] == 1
        assert str(load_visit_followups(con).iloc[0]["status"]) == "Completed"
    finally:
        con.close()


def _asgi_request(
    asgi_app,
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Invoke a Starlette ASGI application directly with zero extra HTTP client packages."""
    raw_headers = []
    body_bytes = b""
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        raw_headers.append((b"content-type", b"application/json"))
        raw_headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))
    for k, v in (headers or {}).items():
        raw_headers.append((k.lower().encode("ascii"), v.encode("ascii")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("localhost", 8501),
    }

    sent = False
    status_code = 500
    resp_headers: dict[str, str] = {}
    resp_chunks: list[bytes] = []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code, resp_headers
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            resp_headers = {
                k.decode("latin1").lower(): v.decode("latin1")
                for k, v in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            resp_chunks.append(message.get("body", b""))

    asyncio.run(asgi_app(scope, receive, send))
    return status_code, resp_headers, b"".join(resp_chunks)


def test_asgi_mobile_pwa_and_api_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key = _seed_env(tmp_path)
    cust_df = load_customers(con, snap_key)
    c1 = str(cust_df.iloc[0]["code"])
    c1_name = str(cust_df.iloc[0]["customer_name"])
    con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())

    # Static offline-first PWA shell routes
    st_idx, _, idx_body = _asgi_request(api_app, "GET", "/mobile/")
    assert st_idx == 200
    assert "Aaradhya Field Companion" in idx_body.decode("utf-8")
    assert _asgi_request(api_app, "GET", "/mobile/app.js")[0] == 200
    assert _asgi_request(api_app, "GET", "/mobile/sw.js")[0] == 200
    assert _asgi_request(api_app, "GET", "/mobile/manifest.webmanifest")[0] == 200

    # Login
    st_login, _, login_body = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "admin1", "password": "AdminPass#2026", "device_label": "Pixel Test"},
    )
    assert st_login == 200
    token = json.loads(login_body)["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Bootstrap pack
    st_boot, _, boot_body = _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=headers)
    assert st_boot == 200
    boot = json.loads(boot_body)
    assert boot["snapshot"]["snapshot_key"] == snap_key
    assert len(boot["customers"]) == len(cust_df)

    # Sync visit + duplicate check
    sync_payload = {
        "snapshot_key": snap_key,
        "items": [
            {
                "client_uuid": "http-visit-001",
                "entity_type": "visit",
                "payload": {
                    "visit_date": "2026-11-30",
                    "customer_code": c1,
                    "customer_name": c1_name,
                    "purpose": "Order collection",
                    "status": "Completed",
                    "outcome": "Order received",
                    "order_value": 2500.0,
                },
            }
        ],
    }
    st_s1, _, s1_body = _asgi_request(
        api_app, "POST", "/api/mobile/sync", json_body=sync_payload, headers=headers
    )
    assert st_s1 == 200
    assert json.loads(s1_body)["applied"] == 1

    st_s2, _, s2_body = _asgi_request(
        api_app, "POST", "/api/mobile/sync", json_body=sync_payload, headers=headers
    )
    assert st_s2 == 200
    assert json.loads(s2_body)["duplicates"] == 1

    # Logout revokes bearer token
    st_out, _, out_body = _asgi_request(api_app, "POST", "/api/mobile/logout", headers=headers)
    assert st_out == 200
    assert json.loads(out_body)["revoked"] is True
    assert _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=headers)[0] == 401

    # Native Android APK route & project structure
    assert (PROJECT_ROOT / "mobile_android" / "app" / "build.gradle.kts").exists()
    assert (PROJECT_ROOT / "mobile_android" / "app" / "src" / "main" / "AndroidManifest.xml").exists()
    st_apk, apk_hdrs, _ = _asgi_request(api_app, "GET", "/mobile/download/apk")
    apk_file = PROJECT_ROOT / "dist" / "AaradhyaFieldCompanion-v2.1.0.apk"
    if apk_file.exists():
        assert st_apk == 200
        assert "application/vnd.android.package-archive" in apk_hdrs.get("content-type", "")
    else:
        assert st_apk == 404


def test_streamlit_mobile_field_app_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("AdminPass#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception

        at.radio(key="main_nav_section").set_value("Mobile Field App").run()
        assert not at.exception
        assert not at.error
        assert any("Mobile Field Companion" in s.value for s in at.subheader)
    finally:
        st.cache_resource.clear()


def test_admin_impersonation_web_and_mobile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify audited Administrator impersonation across core/auth, mobile ASGI API, and scoping."""
    con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key = _seed_env(tmp_path)
    cust_df = load_customers(con, snap_key)
    c1 = str(cust_df.iloc[0]["code"])
    c2 = str(cust_df.iloc[1]["code"])
    rep_id = create_user(
        con,
        username="rep_imp",
        display_name="Impersonated Rep",
        role="Sales Representative",
        password="RepImpPass#2026",
        password_confirmation="RepImpPass#2026",
        acting_user_id=admin_id,
    )
    save_customer_assignment(
        con, customer_code=c1, assigned_rep="Impersonated Rep", territory="North", acting_user_id=admin_id
    )
    save_customer_assignment(
        con, customer_code=c2, assigned_rep="Other Rep", territory="South", acting_user_id=admin_id
    )

    # Non-Administrator must be blocked from impersonating
    with pytest.raises(PermissionError):
        impersonate_user(con, acting_user_id=rep_id, target_username="admin1")

    # Core impersonation + validation + stop + audit logging
    imp_sess = impersonate_user(con, acting_user_id=admin_id, target_username="rep_imp")
    assert imp_sess["username"] == "rep_imp"
    assert imp_sess["role"] == "Sales Representative"
    assert imp_sess["impersonated_by_username"] == "admin1"

    validated_imp = validate_session_user(con, imp_sess)
    assert validated_imp is not None
    assert validated_imp["impersonated_by_user_id"] == admin_id

    restored = stop_impersonation(con, session_user=validated_imp)
    assert restored["username"] == "admin1"
    assert "impersonated_by_user_id" not in restored

    actions = [
        r[0]
        for r in con.execute("SELECT action FROM audit_log ORDER BY id DESC LIMIT 5").fetchall()
    ]
    assert "admin_impersonation_started" in actions
    assert "admin_impersonation_stopped" in actions
    con.close()

    # Mobile ASGI impersonation + row scoping + return to Admin
    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())
    st_l, _, b_l = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "admin1", "password": "AdminPass#2026"},
    )
    assert st_l == 200
    admin_tok = json.loads(b_l)["token"]

    st_imp, _, b_imp = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/impersonate",
        json_body={"target_username": "rep_imp"},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert st_imp == 200
    imp_data = json.loads(b_imp)
    imp_tok = imp_data["token"]
    assert imp_data["user"]["username"] == "rep_imp"
    assert imp_data["user"]["impersonated_by_username"] == "admin1"

    # Bootstrap under impersonation sees ONLY c1 (Rep's scoped customer), not all customers
    st_boot, _, b_boot = _asgi_request(
        api_app, "GET", "/api/mobile/bootstrap", headers={"Authorization": f"Bearer {imp_tok}"}
    )
    assert st_boot == 200
    boot = json.loads(b_boot)
    assert {c["code"] for c in boot["customers"]} == {c1}
    assert any(u["username"] == "admin1" for u in boot["impersonatable_users"])

    # Exit impersonation back to Administrator token
    st_stop, _, b_stop = _asgi_request(
        api_app, "POST", "/api/mobile/stop_impersonate", headers={"Authorization": f"Bearer {imp_tok}"}
    )
    assert st_stop == 200
    stop_data = json.loads(b_stop)
    assert stop_data["user"]["username"] == "admin1"
    assert "impersonated_by_username" not in stop_data["user"]
    # Old impersonation token is now revoked
    assert _asgi_request(
        api_app, "GET", "/api/mobile/bootstrap", headers={"Authorization": f"Bearer {imp_tok}"}
    )[0] == 401
    # Restored admin token sees full customer list
    st_boot_adm, _, b_boot_adm = _asgi_request(
        api_app,
        "GET",
        "/api/mobile/bootstrap",
        headers={"Authorization": f"Bearer {stop_data['token']}"},
    )
    assert st_boot_adm == 200
    assert len(json.loads(b_boot_adm)["customers"]) == len(cust_df)
