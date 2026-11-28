"""Application file logging and settings persistence helpers."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from core.auth import require_permission


def configure_file_logger(log_dir: Path) -> logging.Logger:
    """Configure a rotating-safe file logger inside logs/aaradhya_bi.log."""
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("aaradhya_bi")
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        fh = logging.FileHandler(log_dir / "aaradhya_bi.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(fh)
    return logger


def save_app_setting(
    con: sqlite3.Connection,
    key: str,
    value: str,
    actor: str | None = None,
    *,
    acting_user_id: int | None = None,
) -> None:
    """Persist an application setting in SQLite (requires change_thresholds permission)."""
    acting_user = require_permission(con, acting_user_id, "change_thresholds")
    eff_actor = actor or acting_user["username"]
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO app_settings(setting_key, setting_value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value, updated_at=excluded.updated_at""",
        (key, str(value), now),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'setting_updated', 'setting', ?, ?)""",
        (now, eff_actor, key, json.dumps({"value": str(value)})),
    )
    con.commit()


def load_app_settings_dict(con: sqlite3.Connection) -> dict[str, str]:
    """Return all key/value pairs stored in app_settings."""
    rows = con.execute("SELECT setting_key, setting_value FROM app_settings").fetchall()
    return {str(k): str(v) for k, v in rows}
