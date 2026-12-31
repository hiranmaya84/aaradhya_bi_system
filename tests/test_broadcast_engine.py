"""Tests for WhatsApp Broadcast Engine (text/image, phone parsing, broadcast now, and scheduling)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import patch

from core.auth import create_first_admin
from core.broadcast_engine import (
    cancel_broadcast_campaign,
    list_broadcast_campaigns,
    parse_phone_numbers,
    run_due_scheduled_broadcasts,
    schedule_broadcast,
    send_broadcast_now,
)
from core.database import init_db
from core.messaging_engine import save_messaging_webhook_settings


def test_parse_phone_numbers_dedup_and_file() -> None:
    phones = parse_phone_numbers(
        "9876543210, +91 9876543210\n9123456789\n12345",
        extra_phones=["919123456789", "9988776655"],
        file_bytes=b"Phone\n8877665544\n9876543210\n",
        filename="phones.csv",
    )
    assert phones == ["919876543210", "919123456789", "919988776655", "918877665544"]


def test_broadcast_now_and_scheduled_dispatch(tmp_path) -> None:
    con = init_db(tmp_path / "broadcast.sqlite")
    admin_id = int(
        create_first_admin(
            con,
            username="admin",
            display_name="Admin",
            password="Password123!",
            password_confirmation="Password123!",
        )
    )
    save_messaging_webhook_settings(
        con,
        {
            "gateway_mode": "waha",
            "waha_base_url": "http://waha:3000",
            "waha_api_key": "testkey",
            "waha_session": "default",
            "default_country_code": "91",
        },
        acting_user_id=admin_id,
    )

    calls: list[tuple[str, dict]] = []

    class _FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=15):
        calls.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        return _FakeResp()

    with patch("core.broadcast_engine.urllib.request.urlopen", side_effect=_fake_urlopen):
        res = send_broadcast_now(
            con,
            title="New Year Offer",
            message_text="Flat 10% off today!",
            phone_numbers=["919876543210", "919123456789"],
            image_bytes=b"\x89PNG\r\n\x1a\nfakeimg",
            image_filename="offer.png",
            image_mime="image/png",
            actor="admin",
        )
        assert res["sent"] == 2
        assert res["failed"] == 0
        assert calls[0][0].endswith("/api/sendImage")
        assert calls[0][1]["caption"] == "Flat 10% off today!"
        assert calls[0][1]["mimetype"] == "image/png"

        # Schedule one due in the past and one in the future
        past_dt = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
        fut_dt = (datetime.now() + timedelta(hours=2)).isoformat(timespec="seconds")
        bid_due = schedule_broadcast(
            con,
            title="Due Broadcast",
            message_text="Reminder text",
            phone_numbers=["919988776655"],
            scheduled_at=past_dt,
            actor="admin",
        )
        bid_fut = schedule_broadcast(
            con,
            title="Future Broadcast",
            message_text="Later text",
            phone_numbers=["918877665544"],
            scheduled_at=fut_dt,
            actor="admin",
        )

        calls.clear()
        ran = run_due_scheduled_broadcasts(con)
        assert len(ran) == 1
        assert ran[0]["broadcast_id"] == bid_due
        assert ran[0]["sent"] == 1
        assert calls[0][0].endswith("/api/sendText")

        cancel_broadcast_campaign(con, bid_fut)
        df = list_broadcast_campaigns(con)
        assert len(df) == 3
        st_map = dict(zip(df["ID"], df["Status"]))
        assert st_map[res["broadcast_id"]] == "Sent"
        assert st_map[bid_due] == "Sent"
        assert st_map[bid_fut] == "Cancelled"
