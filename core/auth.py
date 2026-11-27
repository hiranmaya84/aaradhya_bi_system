"""Optional role-based access control (RBAC) with salted PBKDF2 password hashing."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from datetime import datetime

import pandas as pd

ROLES = (
    "Administrator",
    "Management",
    "Sales Manager",
    "Sales Representative",
    "Read-only",
)

NAV_SECTIONS = (
    "Management Dashboard",
    "Sales Intelligence",
    "Customer Intelligence",
    "Product Intelligence",
    "Sales Team & Territory",
    "Action Centre",
    "Reports & Alerts",
    "Data & Audit Centre",
    "Settings & Administration",
)

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "Administrator": NAV_SECTIONS,
    "Management": tuple(s for s in NAV_SECTIONS if s != "Settings & Administration"),
    "Sales Manager": (
        "Management Dashboard",
        "Customer Intelligence",
        "Product Intelligence",
        "Sales Team & Territory",
        "Action Centre",
        "Reports & Alerts",
    ),
    "Sales Representative": (
        "Management Dashboard",
        "Customer Intelligence",
        "Sales Team & Territory",
        "Action Centre",
    ),
    "Read-only": (
        "Management Dashboard",
        "Sales Intelligence",
        "Reports & Alerts",
    ),
}

_PBKDF2_ITERS = 200_000


def hash_password(password: str) -> str:
    """Return a salted PBKDF2-HMAC-SHA256 password hash string."""
    if not password or len(password) < 6:
        raise ValueError("Password must be at least 6 characters long.")
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ITERS)
    return f"pbkdf2_sha256${_PBKDF2_ITERS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        alg, iters_s, salt_hex, expected_hex = stored_hash.split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters_s)
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def is_rbac_enabled(con: sqlite3.Connection) -> bool:
    """Return True if optional RBAC sign-in is enabled in app_settings."""
    row = con.execute(
        "SELECT setting_value FROM app_settings WHERE setting_key='rbac_enabled'"
    ).fetchone()
    return bool(row and str(row[0]).lower() in ("1", "true", "yes"))


def set_rbac_enabled(con: sqlite3.Connection, enabled: bool, actor: str = "admin") -> None:
    """Enable or disable optional RBAC login (requires at least one active Administrator to enable)."""
    if enabled:
        admins = con.execute(
            "SELECT COUNT(*) FROM users WHERE role='Administrator' AND is_active=1"
        ).fetchone()[0]
        if admins == 0:
            raise ValueError("Create at least one active Administrator account before enabling login.")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO app_settings(setting_key, setting_value, updated_at)
           VALUES ('rbac_enabled', ?, ?)
           ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value, updated_at=excluded.updated_at""",
        ("true" if enabled else "false", now),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'rbac_toggled', 'setting', 'rbac_enabled', ?)""",
        (now, actor, json.dumps({"enabled": enabled})),
    )
    con.commit()


def create_user(
    con: sqlite3.Connection,
    *,
    username: str,
    display_name: str,
    role: str,
    password: str,
    actor: str = "admin",
) -> int:
    """Create a user account with a salted PBKDF2 password hash."""
    uname = username.strip().lower()
    if not uname:
        raise ValueError("Username is required.")
    if role not in ROLES:
        raise ValueError(f"Unsupported role: {role}")
    pw_hash = hash_password(password)
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO users(username, display_name, role, password_hash, is_active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (uname, display_name.strip() or uname, role, pw_hash, now, now),
    )
    uid = int(cur.lastrowid)
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'user_created', 'user', ?, ?)""",
        (now, actor, uname, json.dumps({"role": role})),
    )
    con.commit()
    return uid


def authenticate_user(con: sqlite3.Connection, username: str, password: str) -> dict | None:
    """Authenticate an active user and return user metadata without password_hash."""
    uname = username.strip().lower()
    row = con.execute(
        "SELECT user_id, username, display_name, role, password_hash, is_active FROM users WHERE username=?",
        (uname,),
    ).fetchone()
    if not row or int(row[5]) != 1:
        return None
    if not verify_password(password, str(row[4])):
        return None
    return {
        "user_id": int(row[0]),
        "username": str(row[1]),
        "display_name": str(row[2]),
        "role": str(row[3]),
    }


def list_users(con: sqlite3.Connection) -> pd.DataFrame:
    """List users without exposing password hashes."""
    return pd.read_sql_query(
        "SELECT user_id, username, display_name, role, is_active, created_at, updated_at FROM users ORDER BY user_id",
        con,
    )


def update_user_role(
    con: sqlite3.Connection, *, username: str, role: str, is_active: bool, actor: str = "admin"
) -> None:
    """Update a user's role or active flag and log the administrative change."""
    if role not in ROLES:
        raise ValueError(f"Unsupported role: {role}")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        "UPDATE users SET role=?, is_active=?, updated_at=? WHERE username=?",
        (role, 1 if is_active else 0, now, username.strip().lower()),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'user_updated', 'user', ?, ?)""",
        (now, actor, username.strip().lower(), json.dumps({"role": role, "is_active": is_active})),
    )
    con.commit()


def get_allowed_sections(role: str | None) -> tuple[str, ...]:
    """Return allowed navigation sections for a role (all sections when RBAC is off)."""
    if not role:
        return NAV_SECTIONS
    return ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS["Read-only"])
