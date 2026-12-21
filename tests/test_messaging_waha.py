"""Tests for self-hosted WAHA WhatsApp gateway integration in core.messaging_engine."""

from __future__ import annotations

import json
from unittest.mock import patch

import pandas as pd

from core.auth import create_first_admin
from core.database import init_db
from core.messaging_engine import (
    build_campaign_audience,
    dispatch_waha_batch,
    load_campaign_automation_rules,
    load_message_templates,
    load_messaging_webhook_settings,
    normalize_whatsapp_phone,
    record_message_dispatch,
    render_template_message,
    run_due_server_campaign_automations,
    save_messaging_webhook_settings,
    seed_automation_calendar_rules,
    seed_spreadsheet_templates,
    waha_session_status,
    waha_start_and_get_qr,
)


class _FakeResp:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/json") -> None:
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args) -> None:
        return None


def test_load_settings_uses_waha_env_defaults(tmp_path, monkeypatch) -> None:
    con = init_db(tmp_path / "test.sqlite")
    monkeypatch.setenv("WAHA_BASE_URL", "http://waha:3000/")
    monkeypatch.setenv("WAHA_API_KEY", "secret-123")

    cfg = load_messaging_webhook_settings(con)
    assert cfg["gateway_mode"] == "waha"
    assert cfg["waha_base_url"] == "http://waha:3000"
    assert cfg["waha_api_key"] == "secret-123"
    assert cfg["waha_session"] == "default"


def test_waha_start_and_get_qr_fetches_png() -> None:
    calls: list[tuple[str, str]] = []

    def fake_urlopen(req, timeout=10):
        calls.append((req.get_method(), req.full_url))
        if req.full_url.endswith("/api/sessions/default") and len(calls) == 1:
            return _FakeResp(json.dumps({"name": "default", "status": "STOPPED"}).encode())
        if req.full_url.endswith("/api/sessions/default/start"):
            return _FakeResp(b"{}")
        if req.full_url.endswith("/api/sessions/default"):
            return _FakeResp(json.dumps({"name": "default", "status": "SCAN_QR_CODE"}).encode())
        if req.full_url.endswith("/api/default/auth/qr"):
            return _FakeResp(b"\x89PNG\r\n\x1a\nFAKEQR", content_type="image/png")
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = waha_start_and_get_qr("http://waha:3000", "secret-123")

    assert res["ok"] is True
    assert res["status"] == "SCAN_QR_CODE"
    assert res["qr_png"] == b"\x89PNG\r\n\x1a\nFAKEQR"


def test_waha_session_status_working() -> None:
    with patch(
        "urllib.request.urlopen",
        return_value=_FakeResp(json.dumps({"name": "default", "status": "WORKING", "me": {"id": "919876543210@c.us"}}).encode()),
    ):
        res = waha_session_status("http://waha:3000", "secret-123")
    assert res["ok"] is True
    assert res["status"] == "WORKING"
    assert res["me"]["id"] == "919876543210@c.us"


def test_dispatch_waha_batch_sends_and_logs(tmp_path) -> None:
    con = init_db(tmp_path / "test2.sqlite")
    admin_id = create_first_admin(
        con,
        username="admin1",
        display_name="Admin One",
        password="AdminPass#2026",
        password_confirmation="AdminPass#2026",
    )
    save_messaging_webhook_settings(
        con,
        {
            "gateway_mode": "waha",
            "webhook_enabled": True,
            "waha_base_url": "http://waha:3000",
            "waha_api_key": "secret-123",
            "waha_session": "default",
        },
        acting_user_id=admin_id,
    )

    captured: list[dict] = []

    def fake_urlopen(req, timeout=12):
        captured.append(
            {
                "url": req.full_url,
                "api_key": req.headers.get("X-api-key") or req.headers.get("X-Api-Key"),
                "body": json.loads(req.data.decode("utf-8")),
            }
        )
        return _FakeResp(json.dumps({"id": "msg_1"}).encode())

    audience = pd.DataFrame(
        [
            {
                "customer_code": "C001",
                "customer_name": "Maa Laxmi Medical",
                "whatsapp_number": "9876543210",
                "segment": "Growth",
                "campaign_type": "Offer Scheme",
                "template_name": "Test",
                "rendered_message": "Hello Maa Laxmi!",
            },
            {
                "customer_code": "C002",
                "customer_name": "No Phone Store",
                "whatsapp_number": "",
                "segment": "Growth",
                "campaign_type": "Offer Scheme",
                "template_name": "Test",
                "rendered_message": "Skip me",
            },
        ]
    )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = dispatch_waha_batch(
            con,
            audience,
            base_url="http://waha:3000",
            api_key="secret-123",
            actor="admin",
            snapshot_key="snap1",
        )

    assert res == {"sent": 1, "failed": 0, "skipped_no_phone": 1}
    assert len(captured) == 1
    assert captured[0]["url"] == "http://waha:3000/api/sendText"
    assert captured[0]["api_key"] == "secret-123"
    assert captured[0]["body"] == {
        "chatId": "919876543210@c.us",
        "text": "Hello Maa Laxmi!",
        "session": "default",
    }
    row = con.execute(
        "SELECT customer_code, recipient_phone, status, channel FROM message_dispatch_log"
    ).fetchone()
    assert row == ("C001", "919876543210", "Sent", "WhatsApp (Self-Hosted WAHA)")


def test_normalize_whatsapp_phone_handles_float_dot_zero() -> None:
    assert normalize_whatsapp_phone("9437309460.0") == "919437309460"
    assert normalize_whatsapp_phone("94373094600") == "919437309460"
    assert normalize_whatsapp_phone("91789179600") == "919178917960"
    assert normalize_whatsapp_phone("09876543210") == "919876543210"
    assert normalize_whatsapp_phone("919876543210") == "919876543210"


def test_bilingual_templates_double_brace_and_calendar_seed(tmp_path) -> None:
    from datetime import datetime

    con = init_db(tmp_path / "test_cal.sqlite")
    n_en = seed_spreadsheet_templates(con, language="en", replace_existing=True)
    assert n_en >= 7
    tpls = load_message_templates(con)
    assert "Daily Scheduled Store Visit" in tpls["name"].tolist()

    msg = render_template_message(
        "Namaskar {{party_name}} Ji, rep {{rep_name}} on {{visit_date}} (due ₹{{overdue_amount}})",
        {"party_name": "Maa Laxmi", "rep_name": "Tushar", "visit_date": "21-Dec", "overdue_amount": "12,500"},
    )
    assert msg == "Namaskar Maa Laxmi Ji, rep Tushar on 21-Dec (due ₹12,500)"

    n_hi = seed_spreadsheet_templates(con, language="hinglish", replace_existing=True)
    assert n_hi >= 7
    hi_body = con.execute(
        "SELECT message_body FROM message_templates WHERE name='Daily Scheduled Store Visit'"
    ).fetchone()[0]
    assert "aapke store par visit karenge" in hi_body

    added_rules = seed_automation_calendar_rules(con)
    assert added_rules >= 7
    rules = load_campaign_automation_rules(con)
    assert "Beat Visit Reminder (RULE-02)" in rules["name"].tolist()

    # Sunday Quiet Day must return [] even if rules exist
    cust_df = pd.DataFrame([{"code": "C1", "customer_name": "Test Store", "segment": "Growth customer"}])
    sunday = datetime(2026, 12, 20, 10, 30)  # Sunday
    assert run_due_server_campaign_automations(con, snapshot_key="s1", cust_df=cust_df, now_dt=sunday) == []

    # Outside 09:00-18:30 paced window must return []
    late_mon = datetime(2026, 12, 21, 21, 0)  # Monday 9 PM
    assert run_due_server_campaign_automations(con, snapshot_key="s1", cust_df=cust_df, now_dt=late_mon) == []


def test_waha_guardrails_weekly_cap_and_critical_block(tmp_path) -> None:
    con = init_db(tmp_path / "test_guard.sqlite")
    for i in range(2):
        record_message_dispatch(
            con,
            customer_code="C1",
            customer_name="Store One",
            recipient_phone="919876543210",
            campaign_type="Offer Scheme",
            message_text="Promo",
            status="Sent",
            dispatched_by="admin",
        )
    cust_df = pd.DataFrame(
        [
            {"code": "C1", "customer_name": "Store One", "segment": "Growth customer", "risk_tier": "Low"},
            {"code": "C2", "customer_name": "Critical Store", "segment": "At-risk / nurture", "risk_tier": "Critical"},
            {"code": "C3", "customer_name": "Eligible Store", "segment": "Growth customer", "risk_tier": "Low"},
        ]
    )
    # Offer Scheme with guardrails blocks C1 (weekly cap=2) and C2 (Critical risk tier), keeps C3
    aud = build_campaign_audience(con, "snap1", cust_df, campaign_type="Offer Scheme", enforce_guardrails=True)
    assert aud["customer_code"].tolist() == ["C3"]

    # Visit Reminder is excluded from weekly cap
    vis = build_campaign_audience(con, "snap1", cust_df, campaign_type="Visit Reminder", enforce_guardrails=True)
    assert set(vis["customer_code"].tolist()) == {"C1", "C2", "C3"}
