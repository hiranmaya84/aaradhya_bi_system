"""Automatic SQLite backup & restore via Supabase Storage for ephemeral hosts (e.g. Render Free)."""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

_LOGGER = logging.getLogger("aaradhya_cloud_sync")

_SYNC_LOCK = threading.Lock()
_DEBOUNCE_LOCK = threading.Lock()
_DEBOUNCE_TIMER: threading.Timer | None = None
_RESTORED_PATHS: set[str] = set()
_LAST_UPLOADED_SHA256: dict[str, str] = {}
_LAST_STATUS: dict[str, str] = {
    "enabled": "0",
    "last_action": "disabled",
    "last_sync_at": "",
    "last_error": "",
}


def is_cloud_sync_configured() -> bool:
    """Return True when Supabase Storage credentials are present in environment."""
    return bool(
        os.environ.get("SUPABASE_URL", "").strip()
        and os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
    )


def _cloud_config() -> tuple[str, str, str, str]:
    base_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
    bucket = os.environ.get("SUPABASE_STORAGE_BUCKET", "aaradhya-backups").strip() or "aaradhya-backups"
    obj_name = os.environ.get("AARADHYA_CLOUD_SYNC_OBJECT", "aaradhya_intelligence.sqlite.gz").strip()
    return base_url, service_key, bucket, obj_name or "aaradhya_intelligence.sqlite.gz"


def get_cloud_sync_status() -> dict[str, str]:
    """Return a copy of the latest cloud sync status."""
    status = dict(_LAST_STATUS)
    status["enabled"] = "1" if is_cloud_sync_configured() else "0"
    return status


def _storage_request(
    method: str,
    url: str,
    service_key: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[int, bytes]:
    req_headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def _ensure_bucket_exists(base_url: str, service_key: str, bucket: str) -> None:
    url = f"{base_url}/storage/v1/bucket"
    payload = json.dumps({"id": bucket, "name": bucket, "public": False}).encode("utf-8")
    code, body = _storage_request(
        "POST",
        url,
        service_key,
        data=payload,
        headers={"Content-Type": "application/json"},
        timeout=15.0,
    )
    if code not in (200, 201, 409):
        _LOGGER.warning("Bucket check returned HTTP %s: %s", code, body[:200])


def restore_db_from_cloud_if_needed(db_path: Path | str) -> bool:
    """Download and restore SQLite DB from Supabase Storage if local file is missing/empty."""
    if not is_cloud_sync_configured():
        return False
    target = Path(db_path)
    key = str(target.resolve())
    with _SYNC_LOCK:
        if key in _RESTORED_PATHS:
            return False
        if target.exists() and target.stat().st_size > 0:
            _RESTORED_PATHS.add(key)
            return False

        base_url, service_key, bucket, obj_name = _cloud_config()
        url = f"{base_url}/storage/v1/object/{bucket}/{obj_name}"
        try:
            code, payload = _storage_request("GET", url, service_key, timeout=60.0)
            if code == 404 or code == 400:
                _ensure_bucket_exists(base_url, service_key, bucket)
                _RESTORED_PATHS.add(key)
                _LAST_STATUS.update(
                    last_action="no_remote_backup",
                    last_sync_at=datetime.now().isoformat(timespec="seconds"),
                    last_error="",
                )
                return False
            if code != 200 or not payload:
                _LAST_STATUS.update(
                    last_action="restore_failed",
                    last_error=f"HTTP {code}",
                )
                _LOGGER.warning("Cloud DB restore failed with HTTP %s", code)
                return False

            raw_db = gzip.decompress(payload) if obj_name.endswith(".gz") else payload
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=str(target.parent), delete=False, suffix=".restore") as tmp:
                tmp.write(raw_db)
                tmp_path = Path(tmp.name)
            tmp_path.replace(target)
            _LAST_UPLOADED_SHA256[key] = hashlib.sha256(raw_db).hexdigest()
            _RESTORED_PATHS.add(key)
            _LAST_STATUS.update(
                last_action="restored",
                last_sync_at=datetime.now().isoformat(timespec="seconds"),
                last_error="",
            )
            _LOGGER.info("Restored SQLite DB from Supabase Storage (%d bytes)", len(raw_db))
            return True
        except Exception as exc:
            _LAST_STATUS.update(last_action="restore_error", last_error=str(exc))
            _LOGGER.warning("Cloud DB restore error: %s", exc)
            return False


def sync_db_to_cloud(db_path: Path | str, *, force: bool = False) -> bool:
    """Safely snapshot WAL SQLite DB via sqlite3.backup() and upload to Supabase Storage."""
    if not is_cloud_sync_configured():
        return False
    target = Path(db_path)
    if not target.exists() or target.stat().st_size == 0:
        return False

    key = str(target.resolve())
    base_url, service_key, bucket, obj_name = _cloud_config()

    with _SYNC_LOCK:
        tmp_snap: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=str(target.parent), delete=False, suffix=".cloudsnap") as tmp:
                tmp_snap = Path(tmp.name)

            src_con = sqlite3.connect(str(target), timeout=30.0)
            dst_con = sqlite3.connect(str(tmp_snap), timeout=30.0)
            try:
                src_con.execute("PRAGMA busy_timeout=15000")
                src_con.backup(dst_con, pages=100, sleep=0.05)
            finally:
                dst_con.close()
                src_con.close()

            raw_bytes = tmp_snap.read_bytes()
            sha = hashlib.sha256(raw_bytes).hexdigest()
            if not force and _LAST_UPLOADED_SHA256.get(key) == sha:
                return False

            upload_bytes = gzip.compress(raw_bytes, compresslevel=6) if obj_name.endswith(".gz") else raw_bytes
            _ensure_bucket_exists(base_url, service_key, bucket)
            url = f"{base_url}/storage/v1/object/{bucket}/{obj_name}"
            code, body = _storage_request(
                "POST",
                url,
                service_key,
                data=upload_bytes,
                headers={
                    "Content-Type": "application/octet-stream",
                    "x-upsert": "true",
                },
                timeout=90.0,
            )
            if code in (200, 201):
                _LAST_UPLOADED_SHA256[key] = sha
                _LAST_STATUS.update(
                    last_action="uploaded",
                    last_sync_at=datetime.now().isoformat(timespec="seconds"),
                    last_error="",
                )
                _LOGGER.info("Uploaded SQLite DB snapshot to Supabase (%d bytes gz)", len(upload_bytes))
                return True

            _LAST_STATUS.update(last_action="upload_failed", last_error=f"HTTP {code}: {body[:120]}")
            _LOGGER.warning("Cloud DB upload failed HTTP %s: %s", code, body[:200])
            return False
        except Exception as exc:
            _LAST_STATUS.update(last_action="upload_error", last_error=str(exc))
            _LOGGER.warning("Cloud DB upload error: %s", exc)
            return False
        finally:
            if tmp_snap is not None and tmp_snap.exists():
                try:
                    tmp_snap.unlink()
                except OSError:
                    pass


def trigger_cloud_sync_async(db_path: Path | str, *, delay_seconds: float = 1.5) -> None:
    """Schedule a debounced background upload so rapid writes batch into one upload."""
    if not is_cloud_sync_configured():
        return
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    global _DEBOUNCE_TIMER
    target = Path(db_path)
    with _DEBOUNCE_LOCK:
        if _DEBOUNCE_TIMER is not None:
            _DEBOUNCE_TIMER.cancel()
        timer = threading.Timer(delay_seconds, sync_db_to_cloud, args=(target,))
        timer.daemon = True
        timer.start()
        _DEBOUNCE_TIMER = timer
