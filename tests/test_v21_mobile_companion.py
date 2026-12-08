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
from core.action_engine import create_opportunity, load_actions, sync_actions_for_snapshot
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
    load_customer_assignments,
    load_customers,
    load_field_visits,
    load_visit_followups,
    save_customer_assignment,
    save_snapshot,
    update_customer_assignment_status,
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


def test_migration_v15_and_token_lifecycle(tmp_path: Path):
    con, _, _, _, _, admin_id, _ = _seed_env(tmp_path)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION == 23
        tables = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {
            "mobile_sessions",
            "mobile_sync_log",
            "message_templates",
            "message_dispatch_log",
            "visit_tickets",
            "campaign_automation_rules",
        }.issubset(tables)
        asgn_cols = {
            r[1] for r in con.execute("PRAGMA table_info(customer_assignments)").fetchall()
        }
        assert {
            "assignment_status",
            "assignment_notes",
            "status_updated_at",
            "status_updated_by",
            "first_visit_date",
            "visit_gap_days",
            "next_visit_date",
            "whatsapp_number",
        }.issubset(asgn_cols)
        fv_cols = {r[1] for r in con.execute("PRAGMA table_info(field_visits)").fetchall()}
        assert "schedule_source" in fv_cols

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
        assert isinstance(pack["customers"][0].get("top_skus"), list)
        assert "Fulfilled" in pack.get("commitment_status_options", [])
        assert pack["customers"][0]["reconciliation_status"] == "Reconciled"
        assert pack["customers"][0]["verified_overdue"] == 10000.0
        # Auto-materialized 0-90d near-expiry stock from seed snapshot ZIP + scoped party_ledgers
        assert len(pack["priority_expiry_batches"]) > 0
        assert {b["expiry_bucket"] for b in pack["priority_expiry_batches"]}.issubset(
            {"0-30 days", "31-60 days", "61-90 days"}
        )
        assert {l["account_code"] for l in pack["party_ledgers"]} == {c1}
        pl0 = pack["party_ledgers"][0]
        assert "total_open_bills" in pl0
        assert pl0["total_open_bills"] >= len(pl0["open_bills"])
        assert str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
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
    st_ping, _, ping_body = _asgi_request(api_app, "GET", "/api/mobile/ping")
    assert st_ping == 200
    assert json.loads(ping_body)["service"] == "aaradhya_bi"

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

    # Bootstrap pack + ETag 304 conditional check + GZip compression + single-ledger endpoint
    st_boot, boot_hdrs, boot_body = _asgi_request(
        api_app,
        "GET",
        "/api/mobile/bootstrap",
        headers={**headers, "Accept-Encoding": "gzip"},
    )
    assert st_boot == 200
    assert boot_hdrs.get("content-encoding") == "gzip"
    etag = boot_hdrs.get("etag")
    assert etag
    import gzip as _gzip
    boot = json.loads(_gzip.decompress(boot_body).decode("utf-8"))
    assert boot["snapshot"]["snapshot_key"] == snap_key
    assert len(boot["customers"]) == len(cust_df)

    st_304, _, body_304 = _asgi_request(
        api_app,
        "GET",
        "/api/mobile/bootstrap",
        headers={**headers, "If-None-Match": etag},
    )
    assert st_304 == 304
    assert body_304 == b""

    st_ld, _, ld_body = _asgi_request(
        api_app,
        "GET",
        f"/api/mobile/ledger/{c1}",
        headers=headers,
    )
    assert st_ld == 200
    assert json.loads(ld_body)["account_code"] == c1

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
    from core.config import APK_FILENAME
    assert (PROJECT_ROOT / "mobile_android" / "app" / "build.gradle.kts").exists()
    assert (PROJECT_ROOT / "mobile_android" / "app" / "src" / "main" / "AndroidManifest.xml").exists()
    st_apk, apk_hdrs, _ = _asgi_request(api_app, "GET", "/mobile/download/apk")
    apk_file = PROJECT_ROOT / "dist" / APK_FILENAME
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


def test_executive_assigned_party_status_and_action_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When a party/action is assigned to an executive, executive login sees it and can update status."""
    con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key = _seed_env(tmp_path)
    cfg = load_config()
    cust_df = load_customers(con, snap_key)
    sync_actions_for_snapshot(
        con, snap_key, cust_df, load_field_visits(con), cfg, include_normal=True, acting_user_id=admin_id
    )
    acts_df = load_actions(con)
    assert not acts_df.empty
    target_aid = int(acts_df.iloc[0]["action_id"])
    c1 = str(acts_df.iloc[0]["customer_code"])
    c2 = str(cust_df.loc[cust_df["code"] != c1, "code"].iloc[0])

    create_user(
        con,
        username="exec_rahul",
        display_name="Exec Rahul",
        role="Sales Representative",
        password="ExecRahul#2026",
        password_confirmation="ExecRahul#2026",
        acting_user_id=admin_id,
    )
    save_customer_assignment(
        con,
        customer_code=c1,
        assigned_rep="Exec Rahul",
        territory="Main Road",
        assignment_status="Pending",
        assignment_notes="Follow up on overdue balance",
        acting_user_id=admin_id,
    )
    save_customer_assignment(
        con,
        customer_code=c2,
        assigned_rep="Other Rep",
        territory="East Zone",
        acting_user_id=admin_id,
    )
    con.execute("UPDATE actions SET assigned_to='Exec Rahul', status='Assigned' WHERE action_id=?", (target_aid,))
    con.commit()
    con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())
    st_l, _, b_l = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "exec_rahul", "password": "ExecRahul#2026"},
    )
    assert st_l == 200
    tok = json.loads(b_l)["token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    st_b1, _, b1 = _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=hdrs)
    assert st_b1 == 200
    boot1 = json.loads(b1)
    assert [c["code"] for c in boot1["customers"]] == [c1]
    assert boot1["customers"][0]["assignment_status"] == "Pending"
    assert boot1["customers"][0]["assignment_notes"] == "Follow up on overdue balance"
    assert any(a["action_id"] == target_aid for a in boot1["assigned_actions"])

    # Update assigned party status & assigned action, while unauthorized c2 status update is rejected
    st_s, _, bs = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "exec-party-status-1",
                    "entity_type": "party_status",
                    "payload": {
                        "customer_code": c1,
                        "status": "Order Received",
                        "notes": "Confirmed replenishment order via phone",
                    },
                },
                {
                    "client_uuid": "exec-party-status-unauth",
                    "entity_type": "party_status",
                    "payload": {
                        "customer_code": c2,
                        "status": "Completed",
                        "notes": "Should fail RBAC",
                    },
                },
                {
                    "client_uuid": "exec-action-complete-1",
                    "entity_type": "action_update",
                    "payload": {
                        "action_id": target_aid,
                        "status": "Completed",
                        "outcome": "Order booked",
                        "notes": "Closed by executive",
                    },
                },
            ],
        },
    )
    assert st_s == 200
    sync_res = json.loads(bs)
    assert sync_res["applied"] == 2
    assert sync_res["rejected"] == 1

    st_b2, _, b2 = _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=hdrs)
    assert st_b2 == 200
    boot2 = json.loads(b2)
    assert boot2["customers"][0]["assignment_status"] == "Order Received"
    assert boot2["customers"][0]["assignment_notes"] == "Confirmed replenishment order via phone"
    assert boot2["customers"][0]["status_updated_by"] == "exec_rahul"
    assert not any(a["action_id"] == target_aid for a in boot2["assigned_actions"])

    # Create + update commitment and verify cross-rep rejection
    con_check = init_db(db_path, data_dir=data_dir, archive_dir=archive_dir, backup_dir=backup_dir)
    from core.financial_reconciliation import create_collection_commitment
    c2_comm_id = create_collection_commitment(
        con_check,
        account_code=c2,
        account_name="Other Rep Chemist",
        promised_date="2026-12-10",
        promised_amount=3000.0,
        assigned_rep="Other Rep",
        actor="admin1",
        acting_user_id=admin_id,
    )
    con_check.close()

    st_c1, _, _ = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "exec-comm-create-1",
                    "entity_type": "commitment",
                    "payload": {
                        "account_code": c1,
                        "account_name": boot1["customers"][0]["customer_name"],
                        "promised_date": "2026-12-08",
                        "promised_amount": 7500.0,
                        "notes": "NEFT promised",
                    },
                }
            ],
        },
    )
    assert st_c1 == 200
    st_bc, _, bc = _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=hdrs)
    assert st_bc == 200
    c1_comm_id = json.loads(bc)["open_commitments"][0]["commitment_id"]

    st_cu, _, bcu = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "exec-comm-fulfill-1",
                    "entity_type": "commitment_update",
                    "payload": {
                        "commitment_id": c1_comm_id,
                        "status": "Fulfilled",
                        "actual_received_amount": 7500.0,
                        "actual_received_date": "2026-12-01",
                        "notes": "Received via NEFT",
                    },
                },
                {
                    "client_uuid": "exec-comm-unauth-1",
                    "entity_type": "commitment_update",
                    "payload": {
                        "commitment_id": c2_comm_id,
                        "status": "Broken",
                    },
                },
            ],
        },
    )
    assert st_cu == 200
    res_cu = json.loads(bcu)
    assert res_cu["applied"] == 1
    assert res_cu["rejected"] == 1

    # Verify Streamlit executive login sees assigned party status & update form even with 0 visits
    st.cache_resource.clear()
    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("exec_rahul")
        at.text_input[1].set_value("ExecRahul#2026")
        at.form_submit_button[0].click().run()
        assert not at.exception
        at.radio(key="main_nav_section").set_value("Sales Team & Territory").run()
        assert not at.exception
        assert not at.error
        at.radio(key="main_nav_section").set_value("Mobile Field App").run()
        assert not at.exception
        assert not at.error
        at.radio(key="main_nav_section").set_value("Messaging & Campaigns").run()
        assert not at.exception
        assert not at.error
    finally:
        st.cache_resource.clear()


def test_recurring_visit_schedule_and_offline_visit_update_sync(tmp_path: Path, monkeypatch):
    from datetime import date, timedelta
    from core.database import compute_recurring_visit_dates, load_customer_assignments, load_field_visits

    d0 = date.today().isoformat()
    d1 = (date.today() + timedelta(days=10)).isoformat()
    d2 = (date.today() + timedelta(days=20)).isoformat()
    d3 = (date.today() + timedelta(days=30)).isoformat()

    assert compute_recurring_visit_dates("2026-12-01", 7, count=3) == [
        "2026-12-01",
        "2026-12-08",
        "2026-12-15",
    ]

    con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key = _seed_env(tmp_path)
    cust = load_customers(con, snap_key)
    c1, c2 = str(cust.iloc[0]["code"]), str(cust.iloc[1]["code"])
    n1, n2 = str(cust.iloc[0]["customer_name"]), str(cust.iloc[1]["customer_name"])

    create_user(
        con,
        username="beat_rep",
        display_name="Beat Rep",
        role="Sales Representative",
        password="BeatPass#2026",
        password_confirmation="BeatPass#2026",
        acting_user_id=admin_id,
    )
    created_dates = save_customer_assignment(
        con,
        customer_code=c1,
        assigned_rep="Beat Rep",
        territory="Beat A",
        first_visit_date=d0,
        visit_gap_days=10,
        whatsapp_number="9876543210",
        customer_name=n1,
        snapshot_key=snap_key,
        schedule_count=4,
        acting_user_id=admin_id,
    )
    assert created_dates == [d0, d1, d2, d3]

    save_customer_assignment(
        con,
        customer_code=c2,
        assigned_rep="Other Rep",
        territory="Beat B",
        first_visit_date=d0,
        visit_gap_days=7,
        customer_name=n2,
        snapshot_key=snap_key,
        schedule_count=2,
        acting_user_id=admin_id,
    )
    fv_df = load_field_visits(con)
    c1_first_vid = int(
        fv_df[(fv_df["customer_code"] == c1) & (fv_df["visit_date"] == d0)].iloc[0]["visit_id"]
    )
    c2_vid = int(fv_df[fv_df["customer_code"] == c2].iloc[0]["visit_id"])
    con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())
    _, _, b_l = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "beat_rep", "password": "BeatPass#2026"},
    )
    tok = json.loads(b_l)["token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    st_b, _, b_raw = _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=hdrs)
    assert st_b == 200
    boot = json.loads(b_raw)
    assert boot["customers"][0]["visit_gap_days"] == 10
    assert boot["customers"][0]["next_visit_date"] == d0
    assert boot["customers"][0]["whatsapp_number"] == "9876543210"
    assert len(boot["scheduled_visits"]) == 4
    assert len(boot["message_templates"]) >= 5

    # Offline visit_update marks d0 Completed and rejects cross-rep visit
    st_s, _, bs = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "offline-vu-1",
                    "entity_type": "visit_update",
                    "payload": {
                        "visit_id": c1_first_vid,
                        "status": "Completed",
                        "outcome": "Order received",
                        "order_value": 4850.0,
                        "notes": "Booked anti-infective replenishment",
                    },
                },
                {
                    "client_uuid": "offline-vu-unauth",
                    "entity_type": "visit_update",
                    "payload": {
                        "visit_id": c2_vid,
                        "status": "Completed",
                        "outcome": "No order",
                    },
                },
            ],
        },
    )
    assert st_s == 200
    s_res = json.loads(bs)
    assert s_res["applied"] == 1
    assert s_res["rejected"] == 1

    # Duplicate replay is deduplicated
    _, _, bs_dup = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "offline-vu-1",
                    "entity_type": "visit_update",
                    "payload": {"visit_id": c1_first_vid, "status": "Completed", "outcome": "Order received"},
                }
            ],
        },
    )
    assert json.loads(bs_dup)["duplicates"] == 1

    # Verify next_visit_date advanced to d1
    con2 = init_db(db_path, data_dir=data_dir, archive_dir=archive_dir, backup_dir=backup_dir)
    asg = load_customer_assignments(con2)
    row_c1 = asg[asg["customer_code"] == c1].iloc[0]
    assert row_c1["next_visit_date"] == d1
    con2.close()


def test_segment_messaging_automation_and_whatsapp_sync(tmp_path: Path, monkeypatch):
    import pandas as pd
    from core.messaging_engine import (
        build_campaign_audience,
        import_customer_whatsapp_numbers,
        load_message_dispatch_log,
        upsert_message_template,
    )

    con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key = _seed_env(tmp_path)
    cust = load_customers(con, snap_key)
    c1 = str(cust.iloc[0]["code"])
    seg1 = str(cust.iloc[0]["segment"])

    create_user(
        con,
        username="msg_rep",
        display_name="Msg Rep",
        role="Sales Representative",
        password="MsgPass#2026",
        password_confirmation="MsgPass#2026",
        acting_user_id=admin_id,
    )
    save_customer_assignment(
        con,
        customer_code=c1,
        assigned_rep="Msg Rep",
        territory="Zone X",
        first_visit_date="2026-12-03",
        visit_gap_days=7,
        acting_user_id=admin_id,
    )
    updated, errs = import_customer_whatsapp_numbers(
        con,
        pd.DataFrame([{"customer_code": c1, "whatsapp_number": "9988776655"}]),
        acting_user_id=admin_id,
    )
    assert updated == 1 and not errs

    upsert_message_template(
        con,
        name=f"Offer Scheme · {seg1}",
        campaign_type="Offer Scheme",
        target_segment=seg1,
        message_body="VIP {segment} offer for {customer_name}: {scheme_details} (Bal {closing_balance})",
        acting_user_id=admin_id,
        actor="admin1",
    )
    aud = build_campaign_audience(
        con,
        snap_key,
        cust,
        campaign_type="Offer Scheme",
        segment_filter=[seg1],
        scheme_details="10+2 Bonus",
    )
    assert not aud.empty
    r1 = aud[aud["customer_code"] == c1].iloc[0]
    assert r1["whatsapp_number"] == "919988776655"
    assert "10+2 Bonus" in r1["rendered_message"]
    assert r1["whatsapp_url"].startswith("https://wa.me/919988776655?text=")
    con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())
    _, _, b_l = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "msg_rep", "password": "MsgPass#2026"},
    )
    tok = json.loads(b_l)["token"]
    hdrs = {"Authorization": f"Bearer {tok}"}
    st_m, _, bm = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "offline-wa-log-1",
                    "entity_type": "message_log",
                    "payload": {
                        "customer_code": c1,
                        "recipient_phone": "9988776655",
                        "segment": seg1,
                        "campaign_type": "Offer Scheme",
                        "message_text": str(r1["rendered_message"]),
                        "channel": "WhatsApp Android",
                        "status": "Sent",
                    },
                }
            ],
        },
    )
    assert st_m == 200 and json.loads(bm)["applied"] == 1

    con2 = init_db(db_path, data_dir=data_dir, archive_dir=archive_dir, backup_dir=backup_dir)
    logs = load_message_dispatch_log(con2)
    assert len(logs) == 1
    assert logs.iloc[0]["recipient_phone"] == "919988776655"
    con2.close()


def test_scenario1_recurring_visit_tickets_offline_sync(tmp_path: Path, monkeypatch):
    from core.database import load_visit_tickets

    con, db_path, data_dir, archive_dir, backup_dir, admin_id, snap_key = _seed_env(tmp_path)
    cust = load_customers(con, snap_key)
    c1, c2 = str(cust.iloc[0]["code"]), str(cust.iloc[1]["code"])
    n1, n2 = str(cust.iloc[0]["customer_name"]), str(cust.iloc[1]["customer_name"])

    create_user(
        con,
        username="tushar",
        display_name="Tushar Mohanty",
        role="Sales Representative",
        password="TusharPass#2026",
        password_confirmation="TusharPass#2026",
        acting_user_id=admin_id,
    )
    save_customer_assignment(
        con,
        customer_code=c1,
        assigned_rep="Tushar Mohanty",
        territory="Beat East",
        first_visit_date="2026-12-09",
        visit_gap_days=7,
        customer_name=n1,
        snapshot_key=snap_key,
        acting_user_id=admin_id,
    )
    save_customer_assignment(
        con,
        customer_code=c2,
        assigned_rep="Other Associate",
        territory="Beat West",
        first_visit_date="2026-12-09",
        visit_gap_days=7,
        customer_name=n2,
        snapshot_key=snap_key,
        acting_user_id=admin_id,
    )
    tks = load_visit_tickets(con, associate_filter={"Tushar Mohanty"}, status_filter=("Open",))
    assert len(tks) == 1
    t1_id = int(tks.iloc[0]["ticket_id"])
    assert str(tks.iloc[0]["scheduled_date"]) == "2026-12-09"
    assert int(tks.iloc[0]["gap_days"]) == 7

    other_tks = load_visit_tickets(con, associate_filter={"Other Associate"}, status_filter=("Open",))
    t2_unauth_id = int(other_tks.iloc[0]["ticket_id"])
    con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())
    _, _, b_l = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "tushar", "password": "TusharPass#2026"},
    )
    tok = json.loads(b_l)["token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    st_b, _, b_raw = _asgi_request(api_app, "GET", "/api/mobile/bootstrap", headers=hdrs)
    assert st_b == 200
    boot = json.loads(b_raw)
    assert len(boot["visit_tickets"]) == 1
    assert boot["visit_tickets"][0]["ticket_id"] == t1_id
    assert boot["visit_tickets"][0]["scheduled_date"] == "2026-12-09"

    # Offline ticket outcome update closes t1 and auto-spawns next week's ticket (2026-12-16)
    st_s, _, bs = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "offline-ticket-1",
                    "entity_type": "ticket_update",
                    "payload": {
                        "ticket_id": t1_id,
                        "status": "Completed",
                        "visit_outcome": "Order received",
                        "order_value": 9200.0,
                        "notes": "Booked weekly stock indent",
                    },
                },
                {
                    "client_uuid": "offline-ticket-unauth",
                    "entity_type": "ticket_update",
                    "payload": {
                        "ticket_id": t2_unauth_id,
                        "status": "Completed",
                        "visit_outcome": "No order",
                    },
                },
            ],
        },
    )
    assert st_s == 200
    res_s = json.loads(bs)
    assert res_s["applied"] == 1
    assert res_s["rejected"] == 1

    # Duplicate offline replay must deduplicate without creating extra tickets
    _, _, bs_dup = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/sync",
        headers=hdrs,
        json_body={
            "snapshot_key": snap_key,
            "items": [
                {
                    "client_uuid": "offline-ticket-1",
                    "entity_type": "ticket_update",
                    "payload": {"ticket_id": t1_id, "status": "Completed", "visit_outcome": "Order received"},
                }
            ],
        },
    )
    assert json.loads(bs_dup)["duplicates"] == 1

    con2 = init_db(db_path, data_dir=data_dir, archive_dir=archive_dir, backup_dir=backup_dir)
    all_tks = load_visit_tickets(con2, associate_filter={"Tushar Mohanty"})
    open_tks = all_tks[all_tks["status"] == "Open"]
    done_tks = all_tks[all_tks["ticket_id"] == t1_id]
    assert len(open_tks) == 1
    assert str(open_tks.iloc[0]["scheduled_date"]) == "2026-12-16"
    assert str(open_tks.iloc[0]["associate_name"]) == "Tushar Mohanty"
    assert str(done_tks.iloc[0]["status"]) == "Completed"
    assert int(done_tks.iloc[0]["next_ticket_id"]) == int(open_tks.iloc[0]["ticket_id"])
    con2.close()


def test_scenario2_area_growth_segmentation_and_server_automation(tmp_path: Path):
    from datetime import datetime
    from core.action_engine import load_actions
    from core.messaging_engine import (
        build_campaign_audience,
        load_campaign_automation_rules,
        load_message_dispatch_log,
        run_due_server_campaign_automations,
        upsert_campaign_automation_rule,
    )

    con, _, _, _, _, admin_id, snap_key = _seed_env(tmp_path)
    cust = load_customers(con, snap_key)
    areas = sorted([str(a).strip() for a in cust["area"].dropna().unique().tolist() if str(a).strip()])
    target_area = areas[0] if areas else str(cust.iloc[0]["city"]).strip()

    aud = build_campaign_audience(
        con,
        snap_key,
        cust,
        campaign_type="Offer Scheme",
        area_filter=[target_area] if target_area else None,
        min_growth_pct=-500.0,
        max_growth_pct=500.0,
    )
    assert not aud.empty
    if target_area:
        assert all(aud["area"].str.lower().str.contains(target_area.lower()) | (aud["area"] != ""))

    rid = upsert_campaign_automation_rule(
        con,
        name="Weekly Area Growth Offer",
        campaign_type="Offer Scheme",
        area_filter=target_area,
        min_growth_pct=-500.0,
        max_growth_pct=500.0,
        scheme_details="Flat 10+2 Deal",
        schedule_type="Daily",
        run_day="ALL",
        run_time="08:00",
        create_followup_task=True,
        acting_user_id=admin_id,
        actor="admin1",
    )
    assert rid > 0
    assert len(load_campaign_automation_rules(con, active_only=True)) == 1

    # Morning before run_time -> skips; afternoon >= 08:00 -> executes once
    morning = datetime(2026, 12, 2, 7, 30)
    assert run_due_server_campaign_automations(con, snapshot_key=snap_key, cust_df=cust, now_dt=morning) == []

    noon = datetime(2026, 12, 2, 12, 0)
    res1 = run_due_server_campaign_automations(con, snapshot_key=snap_key, cust_df=cust, now_dt=noon)
    assert len(res1) == 1
    assert res1[0]["matched"] == len(aud)
    assert res1[0]["queued"] == min(len(aud), 150)
    assert res1[0]["tasks_created"] == min(len(aud), 150)
    assert len(load_message_dispatch_log(con)) == min(len(aud), 150)
    assert len(load_actions(con)) >= min(len(aud), 150)

    # Same calendar date re-tick -> deduplicated
    res2 = run_due_server_campaign_automations(con, snapshot_key=snap_key, cust_df=cust, now_dt=noon)
    assert res2 == []
    con.close()


def test_scenario3_saturday_evening_management_status_report(tmp_path: Path):
    from datetime import datetime
    from core.alert_engine import load_alerts
    from core.config import load_config
    from core.messaging_engine import load_message_dispatch_log
    from core.report_engine import (
        REPORT_CATALOG,
        load_report_history,
        run_saturday_management_digest,
        save_saturday_digest_settings,
    )

    assert "Saturday evening management status report" in dict(REPORT_CATALOG)
    con, _, _, archive_dir, _, _, _ = _seed_env(tmp_path)
    cfg = load_config()
    save_saturday_digest_settings(
        con,
        {
            "enabled": True,
            "run_time": "18:00",
            "whatsapp_recipients": "9876543210",
            "email_recipients": "",
        },
        actor="admin1",
    )

    # Wednesday -> skipped
    wed = run_saturday_management_digest(
        con, archive_dir=archive_dir, cfg=cfg, now_dt=datetime(2026, 12, 2, 19, 0)
    )
    assert not wed["ran"] and wed["reason"] == "Not Saturday"

    # Saturday 15:00 -> skipped before 18:00
    sat_early = run_saturday_management_digest(
        con, archive_dir=archive_dir, cfg=cfg, now_dt=datetime(2026, 12, 5, 15, 0)
    )
    assert not sat_early["ran"]

    # Saturday 18:15 -> runs, compiles Business + Credit + Product Expiry digest, logs history/alert/WA
    sat_eve = run_saturday_management_digest(
        con, archive_dir=archive_dir, cfg=cfg, now_dt=datetime(2026, 12, 5, 18, 15)
    )
    assert sat_eve["ran"]
    txt = sat_eve["digest_text"]
    assert "1. BUSINESS HEALTH" in txt
    assert "2. CREDIT HEALTH" in txt
    assert "3. PRODUCT EXPIRY STATUS" in txt

    rhist = load_report_history(con)
    assert any(rhist["report_name"] == "Saturday evening management status report")
    alerts = load_alerts(con, active_only=False)
    assert any(alerts["alert_type"] == "Saturday Evening Management Status Report")
    wa_logs = load_message_dispatch_log(con)
    assert len(wa_logs) == 1 and wa_logs.iloc[0]["recipient_phone"] == "919876543210"

    # Second tick same Saturday evening -> already sent for that ISO week
    sat_again = run_saturday_management_digest(
        con, archive_dir=archive_dir, cfg=cfg, now_dt=datetime(2026, 12, 5, 19, 30)
    )
    assert not sat_again["ran"] and "Already sent" in sat_again["reason"]
    con.close()


def test_pwa_contract_and_version_consistency():
    from core.config import APK_FILENAME, APP_VERSION, RELEASE_ROOT_NAME

    assert APP_VERSION == "3.0.0"
    assert APK_FILENAME == "AaradhyaFieldCompanion-v3.0.0.apk"
    assert RELEASE_ROOT_NAME == "aaradhya_bi_system_v3.0.0"

    pwa_dir = PROJECT_ROOT / "mobile_pwa"
    sw_txt = (pwa_dir / "sw.js").read_text(encoding="utf-8")
    idx_txt = (pwa_dir / "index.html").read_text(encoding="utf-8")
    app_js = (pwa_dir / "app.js").read_text(encoding="utf-8")

    assert f"v{APP_VERSION}" in sw_txt
    assert f"v{APP_VERSION}" in idx_txt
    for hook in (
        "visit-tickets-list",
        "scheduled-visits-list",
        "whatsapp-campaign-modal",
        "order-cart-modal",
        "receipt-claim-modal",
    ):
        assert hook in idx_txt and hook in app_js
    for etype in (
        "ticket_update",
        "visit_update",
        "message_log",
        "order_create",
        "receipt_capture",
        "return_claim",
    ):
        assert etype in app_js


def test_mobile_auth_hardening_otp_lockout_and_role_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from starlette.applications import Starlette

    from asgi_app import build_mobile_routes
    from core.auth import create_super_admin, create_user, request_login_otp, verify_login_otp

    con, db_path, data_dir, archive_dir, backup_dir, admin_id, _snap_key = _seed_env(tmp_path)
    create_user(
        con,
        username="viewer1",
        display_name="Read Only Viewer",
        role="Read-only",
        password="ViewerStrongPassword123!",
        password_confirmation="ViewerStrongPassword123!",
        acting_user_id=admin_id,
    )
    create_super_admin(con, username="superadmin", display_name="Super Admin")

    # OTP challenge locks out after 5 wrong attempts
    otp_res = request_login_otp(con, username="superadmin")
    real_otp = otp_res["otp"]
    wrong_otp = "000000" if real_otp != "000000" else "111111"
    for _ in range(5):
        assert verify_login_otp(con, username="superadmin", otp=wrong_otp) is None
    assert verify_login_otp(con, username="superadmin", otp=real_otp) is None
    con.close()

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))

    api_app = Starlette(routes=build_mobile_routes())

    # Read-only role cannot log into mobile app
    st_ro, _, _ = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/login",
        json_body={"username": "viewer1", "password": "ViewerStrongPassword123!"},
    )
    assert st_ro == 403

    # OTP request without configured webhook gateway must never return plaintext OTP
    st_otp, _, otp_body = _asgi_request(
        api_app,
        "POST",
        "/api/mobile/otp/request",
        json_body={"username": "superadmin"},
    )
    assert st_otp == 503
    assert "otp" not in json.loads(otp_body)
