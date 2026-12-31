"""Mandatory role-based authentication, session validation, and operation permissions."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
from datetime import datetime

import pandas as pd

ROLES = (
    "Super Admin",
    "Administrator",
    "Management",
    "Sales Manager",
    "Sales Representative",
    "MR",
    "Read-only",
)

NAV_SECTIONS = (
    "Management Dashboard",
    "Sales Intelligence",
    "Customer Intelligence",
    "Product Intelligence",
    "Inventory Intelligence",
    "Expiry & Batch Control",
    "MR Portal",
    "Sales Team & Territory",
    "Action Centre",
    "Messaging & Campaigns",
    "Broadcast",
    "Mobile Field App",
    "Reports & Alerts",
    "Yearbook 2026",
    "Data & Audit Centre",
    "Settings & Administration",
    "Help & Report Guide",
)

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "Super Admin": NAV_SECTIONS,
    "Administrator": NAV_SECTIONS,
    "Management": tuple(s for s in NAV_SECTIONS if s != "Settings & Administration"),
    "Sales Manager": (
        "Management Dashboard",
        "Customer Intelligence",
        "Product Intelligence",
        "Inventory Intelligence",
        "Expiry & Batch Control",
        "MR Portal",
        "Sales Team & Territory",
        "Action Centre",
        "Messaging & Campaigns",
        "Broadcast",
        "Mobile Field App",
        "Reports & Alerts",
        "Yearbook 2026",
        "Help & Report Guide",
    ),
    "Sales Representative": (
        "Management Dashboard",
        "Customer Intelligence",
        "Inventory Intelligence",
        "Expiry & Batch Control",
        "Sales Team & Territory",
        "Action Centre",
        "Messaging & Campaigns",
        "Broadcast",
        "Mobile Field App",
        "Yearbook 2026",
        "Help & Report Guide",
    ),
    "MR": (
        "MR Portal",
        "Mobile Field App",
        "Yearbook 2026",
        "Help & Report Guide",
    ),
    "Read-only": (
        "Management Dashboard",
        "Sales Intelligence",
        "Inventory Intelligence",
        "Expiry & Batch Control",
        "Reports & Alerts",
        "Yearbook 2026",
        "Help & Report Guide",
    ),
}

_ADMIN_OPS = frozenset(
    {
        "view_dashboards",
        "upload_snapshot",
        "delete_snapshot",
        "backup_restore",
        "manage_users",
        "change_thresholds",
        "manage_field_visits",
        "manage_targets",
        "view_audit_history",
    }
)

ROLE_OPERATION_PERMISSIONS: dict[str, frozenset[str]] = {
    "Super Admin": _ADMIN_OPS,
    "Administrator": _ADMIN_OPS,
    "Management": frozenset(
        {
            "view_dashboards",
            "upload_snapshot",
            "change_thresholds",
            "manage_field_visits",
            "manage_targets",
            "view_audit_history",
        }
    ),
    "Sales Manager": frozenset(
        {
            "view_dashboards",
            "manage_field_visits",
            "manage_targets",
        }
    ),
    "Sales Representative": frozenset(
        {
            "view_dashboards",
            "manage_field_visits",
        }
    ),
    "MR": frozenset(
        {
            "view_dashboards",
        }
    ),
    "Read-only": frozenset(
        {
            "view_dashboards",
        }
    ),
}

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
_PBKDF2_ITERS = 200_000


def validate_password_policy(password: str) -> None:
    """Enforce v1.6.1 password length policy (12â€“128 characters)."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long.")


def hash_password(password: str) -> str:
    """Return a salted PBKDF2-HMAC-SHA256 password hash string."""
    validate_password_policy(password)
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
    """Deprecated compatibility stub: authentication is always mandatory in v1.6.1."""
    return True


def set_rbac_enabled(con: sqlite3.Connection, enabled: bool, actor: str = "admin") -> None:
    """Deprecated compatibility stub: mandatory authentication cannot be disabled."""
    if not enabled:
        raise ValueError("Mandatory authentication cannot be disabled in v1.6.1.")


def get_user_by_id(con: sqlite3.Connection, user_id: int) -> dict | None:
    """Return current active user metadata from the database."""
    if user_id is None:
        return None
    row = con.execute(
        """
        SELECT user_id, username, display_name, role, is_active
        FROM users
        WHERE user_id = ?
        """,
        (int(user_id),),
    ).fetchone()
    if not row or int(row[4]) != 1:
        return None
    return {
        "user_id": int(row[0]),
        "username": str(row[1]),
        "display_name": str(row[2]),
        "role": str(row[3]),
    }


def count_users(con: sqlite3.Connection) -> int:
    """Return total number of user accounts in SQLite."""
    return int(con.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def count_active_admins(con: sqlite3.Connection) -> int:
    """Return number of active Administrator accounts."""
    return int(
        con.execute("SELECT COUNT(*) FROM users WHERE role='Administrator' AND is_active=1").fetchone()[0]
    )


def validate_session_user(con: sqlite3.Connection, session_user: dict | None) -> dict | None:
    """Refresh and validate session user (and any active Admin impersonator) from SQLite."""
    if not session_user or "user_id" not in session_user:
        return None
    target = get_user_by_id(con, int(session_user["user_id"]))
    if target is None:
        return None
    imp_id = session_user.get("impersonated_by_user_id")
    if imp_id is not None:
        impersonator = get_user_by_id(con, int(imp_id))
        if impersonator is None or impersonator["role"] != "Administrator":
            return None
        return {
            **target,
            "impersonated_by_user_id": impersonator["user_id"],
            "impersonated_by_username": impersonator["username"],
            "impersonated_by_display_name": impersonator["display_name"],
        }
    return target


def impersonate_user(
    con: sqlite3.Connection,
    *,
    acting_user_id: int | None,
    target_username: str,
) -> dict:
    """Allow an active Administrator to impersonate another active user account with audit logging."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    if acting_user["role"] != "Administrator":
        raise PermissionError("Only active Administrators can impersonate another user.")
    uname = target_username.strip().lower()
    if not uname:
        raise ValueError("Target username is required.")
    row = con.execute(
        "SELECT user_id, username, display_name, role, is_active FROM users WHERE username=?",
        (uname,),
    ).fetchone()
    if not row:
        raise ValueError(f"User '{uname}' not found.")
    if int(row[4]) != 1:
        raise ValueError(f"User '{uname}' is inactive and cannot be impersonated.")
    target = {
        "user_id": int(row[0]),
        "username": str(row[1]),
        "display_name": str(row[2]),
        "role": str(row[3]),
    }
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'admin_impersonation_started', 'user', ?, ?)""",
        (
            now,
            acting_user["username"],
            target["username"],
            json.dumps(
                {
                    "impersonated_by_user_id": acting_user["user_id"],
                    "impersonated_by": acting_user["username"],
                    "target_role": target["role"],
                }
            ),
        ),
    )
    con.commit()
    return {
        **target,
        "impersonated_by_user_id": acting_user["user_id"],
        "impersonated_by_username": acting_user["username"],
        "impersonated_by_display_name": acting_user["display_name"],
    }


def stop_impersonation(con: sqlite3.Connection, *, session_user: dict | None) -> dict:
    """Exit an active impersonation session and restore the active Administrator user."""
    if not session_user or session_user.get("impersonated_by_user_id") is None:
        raise ValueError("Session is not currently impersonating another user.")
    imp_uid = int(session_user["impersonated_by_user_id"])
    impersonator = get_user_by_id(con, imp_uid)
    if impersonator is None or impersonator["role"] != "Administrator":
        raise PermissionError("Original Administrator account is inactive or no longer an Administrator.")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'admin_impersonation_stopped', 'user', ?, ?)""",
        (
            now,
            impersonator["username"],
            str(session_user.get("username", "")),
            json.dumps({"restored_admin": impersonator["username"]}),
        ),
    )
    con.commit()
    return impersonator


def has_permission(role: str | None, permission: str) -> bool:
    """Return True if the given role holds the requested operation permission."""
    if not role:
        return False
    return permission in ROLE_OPERATION_PERMISSIONS.get(role, frozenset())


def require_permission(con: sqlite3.Connection, user_id: int | None, permission: str) -> dict:
    """Verify user is authenticated, active in DB, and authorized for permission."""
    if user_id is None:
        raise PermissionError("Authentication required.")
    user = get_user_by_id(con, int(user_id))
    if user is None:
        raise PermissionError("Authentication required.")
    allowed = ROLE_OPERATION_PERMISSIONS.get(user["role"], frozenset())
    if permission not in allowed:
        raise PermissionError("You are not authorised to perform this operation.")
    return user


def _insert_user_record(
    con: sqlite3.Connection,
    *,
    username: str,
    display_name: str,
    role: str,
    password: str,
    actor: str,
    audit_action: str = "user_created",
) -> int:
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
           VALUES (?, ?, ?, 'user', ?, ?)""",
        (now, actor, audit_action, uname, json.dumps({"role": role})),
    )
    return uid


def create_first_admin(
    con: sqlite3.Connection,
    *,
    username: str,
    display_name: str,
    password: str,
    password_confirmation: str,
) -> int:
    """Atomically create the first Administrator only when the users table is empty."""
    if password != password_confirmation:
        raise ValueError("Passwords do not match.")
    validate_password_policy(password)
    uname = username.strip().lower()
    if not uname:
        raise ValueError("Username is required.")

    if con.in_transaction:
        con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        existing = int(con.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        if existing != 0:
            raise ValueError("Initial Administrator setup is already complete.")
        uid = _insert_user_record(
            con,
            username=uname,
            display_name=display_name,
            role="Administrator",
            password=password,
            actor="initial_setup",
            audit_action="initial_admin_created",
        )
        con.commit()
        _trigger_cloud_sync_for_con(con)
        return uid
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise


def create_user(
    con: sqlite3.Connection,
    *,
    username: str,
    display_name: str,
    role: str,
    password: str,
    password_confirmation: str | None = None,
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> int:
    """Create a user account (requires manage_users permission from an active Administrator)."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    if password_confirmation is not None and password != password_confirmation:
        raise ValueError("Passwords do not match.")
    uid = _insert_user_record(
        con,
        username=username,
        display_name=display_name,
        role=role,
        password=password,
        actor=actor or acting_user["username"],
    )
    con.commit()
    _trigger_cloud_sync_for_con(con)
    return uid


def _trigger_cloud_sync_for_con(con: sqlite3.Connection) -> None:
    try:
        from core.cloud_sync import trigger_cloud_sync_async

        row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(row[2] or "").strip() if row and len(row) >= 3 else ""
        if db_file and db_file != ":memory:":
            trigger_cloud_sync_async(db_file)
    except Exception:
        pass


def _ensure_mr_assignments_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS mr_company_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            company_name TEXT NOT NULL,
            supplier_name TEXT NOT NULL DEFAULT '',
            assigned_at TEXT NOT NULL,
            assigned_by TEXT,
            UNIQUE(user_id, company_name, supplier_name),
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(mr_company_assignments)").fetchall()}
    if "supplier_name" not in cols:
        con.execute(
            """CREATE TABLE mr_company_assignments_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                company_name TEXT NOT NULL,
                supplier_name TEXT NOT NULL DEFAULT '',
                assigned_at TEXT NOT NULL,
                assigned_by TEXT,
                UNIQUE(user_id, company_name, supplier_name),
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
            )"""
        )
        con.execute(
            """INSERT INTO mr_company_assignments_new(id, user_id, company_name, supplier_name, assigned_at, assigned_by)
               SELECT id, user_id, company_name, '', assigned_at, assigned_by
               FROM mr_company_assignments"""
        )
        con.execute("DROP TABLE mr_company_assignments")
        con.execute("ALTER TABLE mr_company_assignments_new RENAME TO mr_company_assignments")
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_mr_company_user ON mr_company_assignments(user_id)"
        )


def get_mr_assignments(con: sqlite3.Connection, user_id: int) -> list[dict[str, str]]:
    """Return sorted list of {'company_name', 'supplier_name'} traits assigned to an MR user.
    Empty supplier_name ('') means all suppliers for that company."""
    _ensure_mr_assignments_table(con)
    rows = con.execute(
        """SELECT company_name, COALESCE(supplier_name, '')
           FROM mr_company_assignments
           WHERE user_id=?
           ORDER BY company_name, supplier_name""",
        (int(user_id),),
    ).fetchall()
    out: list[dict[str, str]] = []
    for comp, sup in rows:
        c = str(comp or "").strip()
        s = str(sup or "").strip()
        if c:
            out.append({"company_name": c, "supplier_name": s})
    return out


def get_mr_assigned_companies(con: sqlite3.Connection, user_id: int) -> list[str]:
    """Return sorted unique list of company names assigned to an MR user."""
    return sorted({t["company_name"] for t in get_mr_assignments(con, user_id)})


def set_mr_assignments(
    con: sqlite3.Connection,
    *,
    user_id: int,
    assignments: list[dict[str, str]] | list[tuple[str, str]],
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> list[dict[str, str]]:
    """Replace company (+ optional supplier) trait assignments for an MR user (requires manage_users)."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    _ensure_mr_assignments_table(con)
    pairs: set[tuple[str, str]] = set()
    for item in assignments:
        if isinstance(item, dict):
            c = str(item.get("company_name") or item.get("company") or "").strip()
            s = str(item.get("supplier_name") or item.get("supplier") or "").strip()
        else:
            c = str(item[0] or "").strip()
            s = str(item[1] or "").strip() if len(item) > 1 else ""
        if s.upper() in {"ALL", "ALL SUPPLIERS", "ALL SUPPLIERS (MULTIPLE)", "*"}:
            s = ""
        if c:
            pairs.add((c, s))

    clean = sorted(pairs, key=lambda x: (x[0].lower(), x[1].lower()))
    now = datetime.now().isoformat(timespec="seconds")
    con.execute("DELETE FROM mr_company_assignments WHERE user_id=?", (int(user_id),))
    for comp, sup in clean:
        con.execute(
            """INSERT INTO mr_company_assignments(user_id, company_name, supplier_name, assigned_at, assigned_by)
               VALUES (?, ?, ?, ?, ?)""",
            (int(user_id), comp, sup, now, actor or acting_user["username"]),
        )
    saved = [{"company_name": c, "supplier_name": s} for c, s in clean]
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'mr_companies_assigned', 'user', ?, ?)""",
        (now, actor or acting_user["username"], str(user_id), json.dumps({"assignments": saved})),
    )
    con.commit()
    _trigger_cloud_sync_for_con(con)
    return saved


def set_mr_assigned_companies(
    con: sqlite3.Connection,
    *,
    user_id: int,
    companies: list[str],
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> list[str]:
    """Replace company assignments (all suppliers) for an MR user (requires manage_users)."""
    saved = set_mr_assignments(
        con,
        user_id=user_id,
        assignments=[(str(c), "") for c in companies if str(c or "").strip()],
        acting_user_id=acting_user_id,
        actor=actor,
    )
    return sorted({x["company_name"] for x in saved})


def _ensure_otp_schema(con: sqlite3.Connection) -> None:
    """Guarantee otp_only, otp_phone, and otp_challenges exist even on skipped-migration connections."""
    u_cols = {r[1] for r in con.execute("PRAGMA table_info(users)").fetchall()}
    if "otp_only" not in u_cols:
        con.execute("ALTER TABLE users ADD COLUMN otp_only INTEGER NOT NULL DEFAULT 0")
    if "otp_phone" not in u_cols:
        con.execute("ALTER TABLE users ADD COLUMN otp_phone TEXT NOT NULL DEFAULT ''")
    con.execute(
        """CREATE TABLE IF NOT EXISTS otp_challenges (
            challenge_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            otp_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )"""
    )
    c_cols = {r[1] for r in con.execute("PRAGMA table_info(otp_challenges)").fetchall()}
    if "failed_attempts" not in c_cols:
        con.execute("ALTER TABLE otp_challenges ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0")


_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_LOCK = threading.Lock()
LOGIN_MAX_FAILURES = 6
LOGIN_FAILURE_WINDOW_SECONDS = 300


def login_lockout_remaining(username: str) -> int:
    """Return seconds a username is throttled after repeated failures (in-process)."""
    key = str(username or "").strip().lower()
    if not key:
        return 0
    now = time.monotonic()
    with _LOGIN_LOCK:
        attempts = [stamp for stamp in _LOGIN_FAILURES.get(key, []) if now - stamp < LOGIN_FAILURE_WINDOW_SECONDS]
        if attempts:
            _LOGIN_FAILURES[key] = attempts
        else:
            _LOGIN_FAILURES.pop(key, None)
        if len(attempts) < LOGIN_MAX_FAILURES:
            return 0
        return max(1, int(LOGIN_FAILURE_WINDOW_SECONDS - (now - attempts[0])))


def _record_login_failure(username: str) -> None:
    key = str(username or "").strip().lower()
    if not key:
        return
    now = time.monotonic()
    with _LOGIN_LOCK:
        if len(_LOGIN_FAILURES) > 2048:
            stale = [k for k, stamps in _LOGIN_FAILURES.items() if not stamps or now - stamps[-1] > LOGIN_FAILURE_WINDOW_SECONDS]
            for stale_key in stale:
                _LOGIN_FAILURES.pop(stale_key, None)
        attempts = [stamp for stamp in _LOGIN_FAILURES.get(key, []) if now - stamp < LOGIN_FAILURE_WINDOW_SECONDS]
        attempts.append(now)
        _LOGIN_FAILURES[key] = attempts


def authenticate_user(con: sqlite3.Connection, username: str, password: str) -> dict | None:
    """Authenticate an active user and return user metadata without password_hash.

    Failed attempts are throttled in-process (resets on server restart).
    """
    _ensure_otp_schema(con)
    uname = username.strip().lower()
    if login_lockout_remaining(uname):
        return None
    row = con.execute(
        "SELECT user_id, username, display_name, role, password_hash, is_active, COALESCE(otp_only, 0) FROM users WHERE username=?",
        (uname,),
    ).fetchone()
    if not row or int(row[5]) != 1:
        _record_login_failure(uname)
        return None
    if int(row[6] or 0) == 1:
        _record_login_failure(uname)
        return None
    if not verify_password(password, str(row[4])):
        _record_login_failure(uname)
        return None
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.pop(uname, None)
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
    con: sqlite3.Connection,
    *,
    username: str,
    role: str,
    is_active: bool,
    acting_user_id: int | None = None,
    confirm_admin_change: bool = True,
    actor: str | None = None,
) -> None:
    """Update a user's role/status with Administrator permission and last-admin protection."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    if role not in ROLES:
        raise ValueError(f"Unsupported role: {role}")
    uname = username.strip().lower()
    target = con.execute(
        "SELECT role, is_active FROM users WHERE username=?", (uname,)
    ).fetchone()
    if not target:
        raise ValueError(f"User '{uname}' not found.")

    cur_role, cur_active = str(target[0]), int(target[1]) == 1
    reducing_admin = cur_role == "Administrator" and cur_active and (role != "Administrator" or not is_active)
    if reducing_admin:
        if count_active_admins(con) <= 1:
            raise ValueError("Cannot disable or demote the last active Administrator.")
        if not confirm_admin_change:
            raise ValueError("Confirmation is required before modifying an Administrator account.")

    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        "UPDATE users SET role=?, is_active=?, updated_at=? WHERE username=?",
        (role, 1 if is_active else 0, now, uname),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'user_updated', 'user', ?, ?)""",
        (
            now,
            actor or acting_user["username"],
            uname,
            json.dumps({"role": role, "is_active": is_active}),
        ),
    )
    con.commit()


def change_user_password(
    con: sqlite3.Connection,
    *,
    username: str,
    new_password: str,
    password_confirmation: str,
    acting_user_id: int | None = None,
) -> None:
    """Update a user's password (requires manage_users or self-service for own account)."""
    if acting_user_id is None:
        raise PermissionError("Authentication required.")
    acting_user = get_user_by_id(con, int(acting_user_id))
    if acting_user is None:
        raise PermissionError("Authentication required.")
    uname = username.strip().lower()
    if acting_user["username"] != uname and not has_permission(acting_user["role"], "manage_users"):
        raise PermissionError("You are not authorised to perform this operation.")
    if new_password != password_confirmation:
        raise ValueError("Passwords do not match.")
    pw_hash = hash_password(new_password)
    now = datetime.now().isoformat(timespec="seconds")
    res = con.execute(
        "UPDATE users SET password_hash=?, updated_at=? WHERE username=?",
        (pw_hash, now, uname),
    )
    if res.rowcount == 0:
        raise ValueError(f"User '{uname}' not found.")
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'password_changed', 'user', ?, ?)""",
        (now, acting_user["username"], uname, json.dumps({})),
    )
    con.commit()


def recover_administrator_local(
    con: sqlite3.Connection,
    *,
    username: str,
    display_name: str,
    password: str,
    password_confirmation: str,
    local_machine_confirmed: bool = False,
) -> int:
    """
    Authorised local-machine Administrator recovery procedure.
    Never exposed to unauthenticated web requests; requires local_machine_confirmed=True.
    """
    if not local_machine_confirmed:
        raise PermissionError("Local machine recovery confirmation is required.")
    if password != password_confirmation:
        raise ValueError("Passwords do not match.")
    pw_hash = hash_password(password)
    uname = username.strip().lower()
    if not uname:
        raise ValueError("Username is required.")
    now = datetime.now().isoformat(timespec="seconds")

    row = con.execute("SELECT user_id FROM users WHERE username=?", (uname,)).fetchone()
    if row:
        uid = int(row[0])
        con.execute(
            "UPDATE users SET display_name=?, role='Administrator', is_active=1, password_hash=?, updated_at=? WHERE user_id=?",
            (display_name.strip() or uname, pw_hash, now, uid),
        )
    else:
        cur = con.execute(
            """INSERT INTO users(username, display_name, role, password_hash, is_active, created_at, updated_at)
               VALUES (?, ?, 'Administrator', ?, 1, ?, ?)""",
            (uname, display_name.strip() or uname, pw_hash, now, now),
        )
        uid = int(cur.lastrowid)

    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, 'local_recovery_cli', 'admin_local_recovery', 'user', ?, ?)""",
        (now, uname, json.dumps({"user_id": uid})),
    )
    con.commit()
    _trigger_cloud_sync_for_con(con)
    return uid


def _trigger_cloud_sync_for_con(con: sqlite3.Connection) -> None:
    try:
        from core.cloud_sync import trigger_cloud_sync_async

        row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(row[2] or "").strip() if row and len(row) >= 3 else ""
        if db_file and db_file != ":memory:":
            trigger_cloud_sync_async(db_file)
    except Exception:
        pass


def _ensure_mr_assignments_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS mr_company_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            company_name TEXT NOT NULL,
            supplier_name TEXT NOT NULL DEFAULT '',
            assigned_at TEXT NOT NULL,
            assigned_by TEXT,
            UNIQUE(user_id, company_name, supplier_name),
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(mr_company_assignments)").fetchall()}
    if "supplier_name" not in cols:
        con.execute(
            """CREATE TABLE mr_company_assignments_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                company_name TEXT NOT NULL,
                supplier_name TEXT NOT NULL DEFAULT '',
                assigned_at TEXT NOT NULL,
                assigned_by TEXT,
                UNIQUE(user_id, company_name, supplier_name),
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
            )"""
        )
        con.execute(
            """INSERT INTO mr_company_assignments_new(id, user_id, company_name, supplier_name, assigned_at, assigned_by)
               SELECT id, user_id, company_name, '', assigned_at, assigned_by
               FROM mr_company_assignments"""
        )
        con.execute("DROP TABLE mr_company_assignments")
        con.execute("ALTER TABLE mr_company_assignments_new RENAME TO mr_company_assignments")
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_mr_company_user ON mr_company_assignments(user_id)"
        )


def get_mr_assignments(con: sqlite3.Connection, user_id: int) -> list[dict[str, str]]:
    """Return sorted list of {'company_name', 'supplier_name'} traits assigned to an MR user.
    Empty supplier_name ('') means all suppliers for that company."""
    _ensure_mr_assignments_table(con)
    rows = con.execute(
        """SELECT company_name, COALESCE(supplier_name, '')
           FROM mr_company_assignments
           WHERE user_id=?
           ORDER BY company_name, supplier_name""",
        (int(user_id),),
    ).fetchall()
    out: list[dict[str, str]] = []
    for comp, sup in rows:
        c = str(comp or "").strip()
        s = str(sup or "").strip()
        if c:
            out.append({"company_name": c, "supplier_name": s})
    return out


def get_mr_assigned_companies(con: sqlite3.Connection, user_id: int) -> list[str]:
    """Return sorted unique list of company names assigned to an MR user."""
    return sorted({t["company_name"] for t in get_mr_assignments(con, user_id)})


def set_mr_assignments(
    con: sqlite3.Connection,
    *,
    user_id: int,
    assignments: list[dict[str, str]] | list[tuple[str, str]],
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> list[dict[str, str]]:
    """Replace company (+ optional supplier) trait assignments for an MR user (requires manage_users)."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    _ensure_mr_assignments_table(con)
    pairs: set[tuple[str, str]] = set()
    for item in assignments:
        if isinstance(item, dict):
            c = str(item.get("company_name") or item.get("company") or "").strip()
            s = str(item.get("supplier_name") or item.get("supplier") or "").strip()
        else:
            c = str(item[0] or "").strip()
            s = str(item[1] or "").strip() if len(item) > 1 else ""
        if s.upper() in {"ALL", "ALL SUPPLIERS", "ALL SUPPLIERS (MULTIPLE)", "*"}:
            s = ""
        if c:
            pairs.add((c, s))

    clean = sorted(pairs, key=lambda x: (x[0].lower(), x[1].lower()))
    now = datetime.now().isoformat(timespec="seconds")
    con.execute("DELETE FROM mr_company_assignments WHERE user_id=?", (int(user_id),))
    for comp, sup in clean:
        con.execute(
            """INSERT INTO mr_company_assignments(user_id, company_name, supplier_name, assigned_at, assigned_by)
               VALUES (?, ?, ?, ?, ?)""",
            (int(user_id), comp, sup, now, actor or acting_user["username"]),
        )
    saved = [{"company_name": c, "supplier_name": s} for c, s in clean]
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'mr_companies_assigned', 'user', ?, ?)""",
        (now, actor or acting_user["username"], str(user_id), json.dumps({"assignments": saved})),
    )
    con.commit()
    _trigger_cloud_sync_for_con(con)
    return saved


def set_mr_assigned_companies(
    con: sqlite3.Connection,
    *,
    user_id: int,
    companies: list[str],
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> list[str]:
    """Replace company assignments (all suppliers) for an MR user (requires manage_users)."""
    saved = set_mr_assignments(
        con,
        user_id=user_id,
        assignments=[(str(c), "") for c in companies if str(c or "").strip()],
        acting_user_id=acting_user_id,
        actor=actor,
    )
    return sorted({x["company_name"] for x in saved})


def get_allowed_sections(role: str | None) -> tuple[str, ...]:
    """Return allowed navigation sections for a role (empty tuple if unauthenticated)."""
    if not role:
        return ()
    return ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS["Read-only"])


def request_password_reset(
    con: sqlite3.Connection,
    *,
    username: str,
    note: str = "",
) -> int:
    """Submit a Forgot Password request for a username (audited, no password leaked)."""
    uname = username.strip().lower()
    if not uname:
        raise ValueError("Username is required.")
    row = con.execute(
        "SELECT user_id FROM users WHERE LOWER(username)=? AND is_active=1",
        (uname,),
    ).fetchone()
    uid = int(row[0]) if row else None
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO password_reset_requests
           (username, user_id, note, reset_code_hash, status, requested_at)
           VALUES (?, ?, ?, '', 'Pending', ?)""",
        (uname, uid, note.strip(), now),
    )
    rid = int(cur.lastrowid)
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'password_reset_requested', 'user', ?, ?)""",
        (now, uname, uname, json.dumps({"request_id": rid})),
    )
    con.commit()
    return rid


def generate_password_reset_code(
    con: sqlite3.Connection,
    *,
    username: str,
    acting_user_id: int | None = None,
    ttl_hours: int = 24,
) -> dict:
    """Administrator: issue a one-time 8-char reset code valid for ttl_hours."""
    import secrets
    from datetime import timedelta

    admin = require_permission(con, acting_user_id, "manage_users")
    uname = username.strip().lower()
    row = con.execute(
        "SELECT user_id FROM users WHERE LOWER(username)=? AND is_active=1",
        (uname,),
    ).fetchone()
    if not row:
        raise ValueError(f"Active user '{uname}' not found.")
    uid = int(row[0])

    raw_code = secrets.token_hex(4).upper()
    code_hash = hashlib.sha256(f"{uname}:{raw_code}".encode("utf-8")).hexdigest()
    now_dt = datetime.now()
    now = now_dt.isoformat(timespec="seconds")
    exp = (now_dt + timedelta(hours=max(1, int(ttl_hours)))).isoformat(timespec="seconds")

    con.execute(
        "UPDATE password_reset_requests SET status='Superseded' WHERE LOWER(username)=? AND status IN ('Pending', 'Code Issued')",
        (uname,),
    )
    cur = con.execute(
        """INSERT INTO password_reset_requests
           (username, user_id, note, reset_code_hash, status, requested_at, expires_at, resolved_by)
           VALUES (?, ?, 'Admin issued one-time code', ?, 'Code Issued', ?, ?, ?)""",
        (uname, uid, code_hash, now, exp, admin["username"]),
    )
    rid = int(cur.lastrowid)
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'password_reset_code_issued', 'user', ?, ?)""",
        (now, admin["username"], uname, json.dumps({"request_id": rid, "expires_at": exp})),
    )
    con.commit()
    return {"request_id": rid, "username": uname, "reset_code": raw_code, "expires_at": exp}


def redeem_password_reset_code(
    con: sqlite3.Connection,
    *,
    username: str,
    reset_code: str,
    new_password: str,
    password_confirmation: str,
) -> None:
    """Redeem an Admin-issued one-time reset code and update the user's password."""
    uname = username.strip().lower()
    code_clean = reset_code.strip().upper()
    if not uname or not code_clean:
        raise ValueError("Username and one-time reset code are required.")
    if new_password != password_confirmation:
        raise ValueError("New password and confirmation do not match.")
    if len(new_password) < 8:
        raise ValueError("Password must be at least 8 characters.")

    row = con.execute(
        """SELECT request_id, user_id, reset_code_hash, expires_at
           FROM password_reset_requests
           WHERE LOWER(username)=? AND status='Code Issued'
           ORDER BY request_id DESC LIMIT 1""",
        (uname,),
    ).fetchone()
    if not row:
        raise ValueError("No active reset code found for this username.")
    rid, uid, expected_hash, expires_at = int(row[0]), row[1], str(row[2] or ""), str(row[3] or "")
    now = datetime.now().isoformat(timespec="seconds")
    if expires_at and now > expires_at:
        con.execute("UPDATE password_reset_requests SET status='Expired' WHERE request_id=?", (rid,))
        con.commit()
        raise ValueError("Reset code has expired. Request a new code from your Administrator.")

    actual_hash = hashlib.sha256(f"{uname}:{code_clean}".encode("utf-8")).hexdigest()
    if not hmac.compare_digest(actual_hash, expected_hash):
        raise ValueError("Invalid one-time reset code.")

    pw_hash = hash_password(new_password)
    con.execute(
        "UPDATE users SET password_hash=?, updated_at=? WHERE user_id=?",
        (pw_hash, now, int(uid)),
    )
    con.execute(
        "UPDATE password_reset_requests SET status='Completed', resolved_at=? WHERE request_id=?",
        (now, rid),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'password_reset_redeemed', 'user', ?, ?)""",
        (now, uname, uname, json.dumps({"request_id": rid})),
    )
    con.commit()


def load_password_reset_requests(con: sqlite3.Connection) -> pd.DataFrame:
    """Load recent password reset requests for Administrator review."""
    try:
        return pd.read_sql_query(
            """SELECT request_id, username, note, status, requested_at, expires_at, resolved_by, resolved_at
               FROM password_reset_requests
               ORDER BY request_id DESC LIMIT 100""",
            con,
        )
    except Exception:
        return pd.DataFrame()


SUPERADMIN_OTP_PHONE = os.environ.get("AARADHYA_SUPERADMIN_OTP_PHONE", "+919533762508")


def _mask_phone(phone: str) -> str:
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if len(digits) <= 4:
        return "****"
    return f"+{digits[:2]}{'*' * (len(digits) - 6)}{digits[-4:]}" if len(digits) > 6 else f"******{digits[-4:]}"


def create_super_admin(
    con: sqlite3.Connection,
    *,
    username: str = "superadmin",
    display_name: str = "Super Administrator",
    otp_phone: str = SUPERADMIN_OTP_PHONE,
) -> int:
    """Create or update the OTP-only Super Admin account with full access."""
    import secrets

    _ensure_otp_schema(con)
    uname = username.strip().lower()
    if not uname:
        raise ValueError("Username is required.")
    phone_clean = otp_phone.strip() or SUPERADMIN_OTP_PHONE
    now = datetime.now().isoformat(timespec="seconds")
    unusable_hash = hash_password(secrets.token_urlsafe(32))
    existing = con.execute("SELECT user_id FROM users WHERE username=?", (uname,)).fetchone()
    if existing:
        uid = int(existing[0])
        con.execute(
            "UPDATE users SET display_name=?, role='Super Admin', is_active=1, otp_only=1, otp_phone=?, password_hash=?, updated_at=? WHERE user_id=?",
            (display_name.strip() or "Super Administrator", phone_clean, unusable_hash, now, uid),
        )
    else:
        cur = con.execute(
            """INSERT INTO users(username, display_name, role, password_hash, is_active, otp_only, otp_phone, created_at, updated_at)
               VALUES (?, ?, 'Super Admin', ?, 1, 1, ?, ?, ?)""",
            (uname, display_name.strip() or "Super Administrator", unusable_hash, phone_clean, now, now),
        )
        uid = int(cur.lastrowid)
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, 'system', 'super_admin_provisioned', 'user', ?, ?)""",
        (now, uname, json.dumps({"user_id": uid, "otp_only": True, "otp_phone": _mask_phone(phone_clean)})),
    )
    con.commit()
    _trigger_cloud_sync_for_con(con)
    return uid


def _trigger_cloud_sync_for_con(con: sqlite3.Connection) -> None:
    try:
        from core.cloud_sync import trigger_cloud_sync_async

        row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(row[2] or "").strip() if row and len(row) >= 3 else ""
        if db_file and db_file != ":memory:":
            trigger_cloud_sync_async(db_file)
    except Exception:
        pass


def _ensure_mr_assignments_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS mr_company_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            company_name TEXT NOT NULL,
            supplier_name TEXT NOT NULL DEFAULT '',
            assigned_at TEXT NOT NULL,
            assigned_by TEXT,
            UNIQUE(user_id, company_name, supplier_name),
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
        )"""
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(mr_company_assignments)").fetchall()}
    if "supplier_name" not in cols:
        con.execute(
            """CREATE TABLE mr_company_assignments_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                company_name TEXT NOT NULL,
                supplier_name TEXT NOT NULL DEFAULT '',
                assigned_at TEXT NOT NULL,
                assigned_by TEXT,
                UNIQUE(user_id, company_name, supplier_name),
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
            )"""
        )
        con.execute(
            """INSERT INTO mr_company_assignments_new(id, user_id, company_name, supplier_name, assigned_at, assigned_by)
               SELECT id, user_id, company_name, '', assigned_at, assigned_by
               FROM mr_company_assignments"""
        )
        con.execute("DROP TABLE mr_company_assignments")
        con.execute("ALTER TABLE mr_company_assignments_new RENAME TO mr_company_assignments")
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_mr_company_user ON mr_company_assignments(user_id)"
        )


def get_mr_assignments(con: sqlite3.Connection, user_id: int) -> list[dict[str, str]]:
    """Return sorted list of {'company_name', 'supplier_name'} traits assigned to an MR user.
    Empty supplier_name ('') means all suppliers for that company."""
    _ensure_mr_assignments_table(con)
    rows = con.execute(
        """SELECT company_name, COALESCE(supplier_name, '')
           FROM mr_company_assignments
           WHERE user_id=?
           ORDER BY company_name, supplier_name""",
        (int(user_id),),
    ).fetchall()
    out: list[dict[str, str]] = []
    for comp, sup in rows:
        c = str(comp or "").strip()
        s = str(sup or "").strip()
        if c:
            out.append({"company_name": c, "supplier_name": s})
    return out


def get_mr_assigned_companies(con: sqlite3.Connection, user_id: int) -> list[str]:
    """Return sorted unique list of company names assigned to an MR user."""
    return sorted({t["company_name"] for t in get_mr_assignments(con, user_id)})


def set_mr_assignments(
    con: sqlite3.Connection,
    *,
    user_id: int,
    assignments: list[dict[str, str]] | list[tuple[str, str]],
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> list[dict[str, str]]:
    """Replace company (+ optional supplier) trait assignments for an MR user (requires manage_users)."""
    acting_user = require_permission(con, acting_user_id, "manage_users")
    _ensure_mr_assignments_table(con)
    pairs: set[tuple[str, str]] = set()
    for item in assignments:
        if isinstance(item, dict):
            c = str(item.get("company_name") or item.get("company") or "").strip()
            s = str(item.get("supplier_name") or item.get("supplier") or "").strip()
        else:
            c = str(item[0] or "").strip()
            s = str(item[1] or "").strip() if len(item) > 1 else ""
        if s.upper() in {"ALL", "ALL SUPPLIERS", "ALL SUPPLIERS (MULTIPLE)", "*"}:
            s = ""
        if c:
            pairs.add((c, s))

    clean = sorted(pairs, key=lambda x: (x[0].lower(), x[1].lower()))
    now = datetime.now().isoformat(timespec="seconds")
    con.execute("DELETE FROM mr_company_assignments WHERE user_id=?", (int(user_id),))
    for comp, sup in clean:
        con.execute(
            """INSERT INTO mr_company_assignments(user_id, company_name, supplier_name, assigned_at, assigned_by)
               VALUES (?, ?, ?, ?, ?)""",
            (int(user_id), comp, sup, now, actor or acting_user["username"]),
        )
    saved = [{"company_name": c, "supplier_name": s} for c, s in clean]
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'mr_companies_assigned', 'user', ?, ?)""",
        (now, actor or acting_user["username"], str(user_id), json.dumps({"assignments": saved})),
    )
    con.commit()
    _trigger_cloud_sync_for_con(con)
    return saved


def set_mr_assigned_companies(
    con: sqlite3.Connection,
    *,
    user_id: int,
    companies: list[str],
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> list[str]:
    """Replace company assignments (all suppliers) for an MR user (requires manage_users)."""
    saved = set_mr_assignments(
        con,
        user_id=user_id,
        assignments=[(str(c), "") for c in companies if str(c or "").strip()],
        acting_user_id=acting_user_id,
        actor=actor,
    )
    return sorted({x["company_name"] for x in saved})


def request_login_otp(
    con: sqlite3.Connection,
    *,
    username: str,
    ttl_minutes: int = 10,
) -> dict:
    """Generate a 6-digit login OTP for an active OTP-only / Super Admin user and dispatch to otp_phone."""
    import secrets
    from datetime import timedelta

    _ensure_otp_schema(con)
    uname = username.strip().lower()
    row = con.execute(
        "SELECT user_id, role, is_active, COALESCE(otp_only, 0), COALESCE(otp_phone, '') FROM users WHERE username=?",
        (uname,),
    ).fetchone()
    if not row or int(row[2]) != 1:
        raise ValueError("Active user not found.")
    if int(row[3]) != 1 and str(row[1]) != "Super Admin":
        raise ValueError("OTP login is enabled only for OTP-only / Super Admin accounts.")

    target_phone = str(row[4] or "").strip() or SUPERADMIN_OTP_PHONE
    otp = f"{secrets.randbelow(1_000_000):06d}"
    otp_hash = hashlib.sha256(f"{uname}:{otp}".encode("utf-8")).hexdigest()
    now_dt = datetime.now()
    now = now_dt.isoformat(timespec="seconds")
    exp = (now_dt + timedelta(minutes=max(1, int(ttl_minutes)))).isoformat(timespec="seconds")

    con.execute("UPDATE otp_challenges SET used=1 WHERE LOWER(username)=? AND used=0", (uname,))
    con.execute(
        """INSERT INTO otp_challenges(username, otp_hash, expires_at, used, created_at)
           VALUES (?, ?, ?, 0, ?)""",
        (uname, otp_hash, exp, now),
    )

    dispatched_via = "Local Fallback"
    try:
        from core.messaging_engine import dispatch_webhook_batch, load_messaging_webhook_settings

        gw = load_messaging_webhook_settings(con)
        gw_url = str(gw.get("webhook_url") or "").strip()
        if gw.get("enabled") and gw_url:
            otp_df = pd.DataFrame(
                [
                    {
                        "customer_code": "SUPERADMIN",
                        "customer_name": uname,
                        "whatsapp_number": target_phone,
                        "segment": "Super Admin",
                        "campaign_type": "Login OTP",
                        "template_name": "Super Admin OTP",
                        "rendered_message": f"Your Aaradhya BI Super Admin login OTP is {otp}. Valid for {int(ttl_minutes)} minutes.",
                    }
                ]
            )
            res_gw = dispatch_webhook_batch(
                con,
                otp_df,
                webhook_url=gw_url,
                auth_token=str(gw.get("auth_token") or ""),
                channel="Super Admin OTP Gateway",
                actor=uname,
            )
            if int(res_gw.get("sent", 0)) > 0:
                dispatched_via = "Webhook Gateway"
    except Exception:
        dispatched_via = "Local Fallback"

    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'login_otp_requested', 'user', ?, ?)""",
        (now, uname, uname, json.dumps({"expires_at": exp, "phone": _mask_phone(target_phone), "via": dispatched_via})),
    )
    con.commit()
    return {
        "username": uname,
        "otp": otp,
        "otp_phone": target_phone,
        "masked_phone": _mask_phone(target_phone),
        "dispatched_via": dispatched_via,
        "expires_at": exp,
    }


def verify_login_otp(con: sqlite3.Connection, *, username: str, otp: str) -> dict | None:
    """Verify a 6-digit login OTP and return the authenticated user dict."""
    _ensure_otp_schema(con)
    uname = username.strip().lower()
    otp_clean = otp.strip()
    if not uname or not otp_clean:
        return None
    row = con.execute(
        """SELECT challenge_id, otp_hash, expires_at, COALESCE(failed_attempts, 0)
           FROM otp_challenges
           WHERE LOWER(username)=? AND used=0
           ORDER BY challenge_id DESC LIMIT 1""",
        (uname,),
    ).fetchone()
    if not row:
        return None
    cid, expected_hash, expires_at, failed_attempts = int(row[0]), str(row[1]), str(row[2]), int(row[3])
    now = datetime.now().isoformat(timespec="seconds")
    if now > expires_at or failed_attempts >= 5:
        con.execute("UPDATE otp_challenges SET used=1 WHERE challenge_id=?", (cid,))
        con.commit()
        return None

    actual_hash = hashlib.sha256(f"{uname}:{otp_clean}".encode("utf-8")).hexdigest()
    if not hmac.compare_digest(actual_hash, expected_hash):
        next_attempts = failed_attempts + 1
        con.execute(
            "UPDATE otp_challenges SET failed_attempts=?, used=CASE WHEN ? >= 5 THEN 1 ELSE used END WHERE challenge_id=?",
            (next_attempts, next_attempts, cid),
        )
        con.commit()
        return None

    u_row = con.execute(
        "SELECT user_id, username, display_name, role, is_active FROM users WHERE username=?",
        (uname,),
    ).fetchone()
    if not u_row or int(u_row[4]) != 1:
        return None

    con.execute("UPDATE otp_challenges SET used=1 WHERE challenge_id=?", (cid,))
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'login_otp_verified', 'user', ?, '{}')""",
        (now, uname, uname),
    )
    con.commit()
    return {
        "user_id": int(u_row[0]),
        "username": str(u_row[1]),
        "display_name": str(u_row[2]),
        "role": str(u_row[3]),
    }
