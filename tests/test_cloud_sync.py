"""Unit tests for core.cloud_sync (Supabase Storage SQLite backup & restore)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from core import cloud_sync


def test_cloud_sync_roundtrip_and_dedup(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
    assert not cloud_sync.is_cloud_sync_configured()

    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "service-role-secret")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "aaradhya-backups")
    assert cloud_sync.is_cloud_sync_configured()

    cloud_sync._RESTORED_PATHS.clear()
    cloud_sync._LAST_UPLOADED_SHA256.clear()

    stored_objects: dict[str, bytes] = {}

    def fake_request(method: str, url: str, service_key: str, *, data=None, headers=None, timeout=30.0):
        assert service_key == "service-role-secret"
        if url.endswith("/storage/v1/bucket") and method == "POST":
            return 201, b"{}"
        if "/storage/v1/object/" in url:
            key = url.split("/storage/v1/object/", 1)[1]
            if method == "POST":
                stored_objects[key] = data or b""
                return 200, b'{"Key":"ok"}'
            if method == "GET":
                if key not in stored_objects:
                    return 404, b'{"error":"not_found"}'
                return 200, stored_objects[key]
        return 400, b"{}"

    monkeypatch.setattr(cloud_sync, "_storage_request", fake_request)

    db_path = tmp_path / "aaradhya_intelligence.sqlite"
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT NOT NULL)")
    con.execute("INSERT INTO users(username) VALUES ('admin_user')")
    con.commit()
    con.close()

    # First upload succeeds
    assert cloud_sync.sync_db_to_cloud(db_path) is True
    assert "aaradhya-backups/aaradhya_intelligence.sqlite.gz" in stored_objects

    # Second upload with unchanged DB is skipped (dedup)
    assert cloud_sync.sync_db_to_cloud(db_path) is False

    # Simulate ephemeral container wipe -> restore into fresh path
    restored_path = tmp_path / "fresh" / "aaradhya_intelligence.sqlite"
    assert cloud_sync.restore_db_from_cloud_if_needed(restored_path) is True
    assert restored_path.exists()

    rcon = sqlite3.connect(str(restored_path))
    rows = rcon.execute("SELECT username FROM users").fetchall()
    rcon.close()
    assert rows == [("admin_user",)]
