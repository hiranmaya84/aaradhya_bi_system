"""Tested SQLite and snapshot-archive backup and restore utilities with checksum verification."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from core.auth import require_permission
from core.migrations import run_migrations


def verify_sqlite_file(db_file: Path) -> tuple[bool, str]:
    """Check SQLite integrity and verify required core tables exist."""
    if not db_file.exists():
        return False, "Database file does not exist."
    try:
        con = sqlite3.connect(str(db_file))
        try:
            check = con.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                return False, f"SQLite integrity check failed: {check}"
            tables = {
                row[0]
                for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            required = {"snapshots", "customer_metrics", "monthly_sales", "field_visits"}
            missing = required - tables
            if missing:
                return False, f"Backup database missing required tables: {sorted(missing)}"
            return True, "ok"
        finally:
            con.close()
    except sqlite3.Error as exc:
        return False, f"Invalid SQLite database: {exc}"


def _backup_sqlite_file(db_path: Path, backup_dir: Path, label: str = "manual") -> Path:
    """Internal helper to create an online verified SQLite backup."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = backup_dir / f"db_backup_{label}_{stamp}.sqlite"

    src_con = sqlite3.connect(str(db_path), timeout=30.0)
    dst_con = sqlite3.connect(str(dest))
    try:
        src_con.backup(dst_con)
    finally:
        dst_con.close()
        src_con.close()

    ok, msg = verify_sqlite_file(dest)
    if not ok:
        if dest.exists():
            dest.unlink()
        raise ValueError(f"Backup verification failed: {msg}")
    return dest


def create_database_backup(
    db_path: Path,
    backup_dir: Path,
    label: str = "manual",
    *,
    con: sqlite3.Connection | None = None,
    acting_user_id: int | None = None,
) -> Path:
    """Create a consistent online backup of the SQLite database (requires backup_restore permission)."""
    if con is None:
        raise PermissionError("Authentication required.")
    require_permission(con, acting_user_id, "backup_restore")
    return _backup_sqlite_file(db_path, backup_dir, label=label)


def create_full_backup_bundle(
    db_path: Path,
    archive_dir: Path,
    backup_dir: Path,
    *,
    con: sqlite3.Connection | None = None,
    acting_user_id: int | None = None,
) -> tuple[Path, bytes]:
    """
    Create a verified backup ZIP containing the SQLite database, all snapshot ZIPs,
    and a SHA-256 manifest. Requires backup_restore permission.
    """
    if con is None:
        raise PermissionError("Authentication required.")
    require_permission(con, acting_user_id, "backup_restore")

    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bundle_path = backup_dir / f"aaradhya_full_backup_{stamp}.zip"

    with tempfile.TemporaryDirectory(prefix="aaradhya_bkp_") as tmp_dir:
        tmp_db = Path(tmp_dir) / "aaradhya_intelligence.sqlite"
        src_con = sqlite3.connect(str(db_path), timeout=30.0)
        dst_con = sqlite3.connect(str(tmp_db))
        try:
            src_con.backup(dst_con)
        finally:
            dst_con.close()
            src_con.close()

        ok, msg = verify_sqlite_file(tmp_db)
        if not ok:
            raise ValueError(f"Database backup verification failed: {msg}")

        db_bytes = tmp_db.read_bytes()
        manifest: dict[str, object] = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "database": {
                "path": "data/aaradhya_intelligence.sqlite",
                "sha256": hashlib.sha256(db_bytes).hexdigest(),
                "bytes": len(db_bytes),
            },
            "snapshots": [],
        }

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("data/aaradhya_intelligence.sqlite", db_bytes)
            if archive_dir.exists():
                for zip_file in sorted(archive_dir.glob("*.zip")):
                    raw = zip_file.read_bytes()
                    zf.writestr(f"snapshots/{zip_file.name}", raw)
                    manifest["snapshots"].append(
                        {
                            "name": zip_file.name,
                            "sha256": hashlib.sha256(raw).hexdigest(),
                            "bytes": len(raw),
                        }
                    )
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))

        bundle_bytes = buf.getvalue()
        bundle_path.write_bytes(bundle_bytes)
        return bundle_path, bundle_bytes


def _apply_staged_restore(
    staged_db: Path,
    staged_snapshots: list[tuple[str, bytes]],
    db_path: Path,
    archive_dir: Path,
) -> int:
    """Replace live database and snapshot archive files from staged artifacts."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.write_bytes(staged_db.read_bytes())

    archive_dir.mkdir(parents=True, exist_ok=True)
    for existing in list(archive_dir.glob("*.zip")):
        existing.unlink()

    restored_zips = 0
    for fname, raw in staged_snapshots:
        (archive_dir / fname).write_bytes(raw)
        restored_zips += 1
    return restored_zips


def restore_from_backup_bytes(
    backup_bytes: bytes,
    db_path: Path,
    archive_dir: Path,
    backup_dir: Path,
    *,
    con: sqlite3.Connection | None = None,
    acting_user_id: int | None = None,
    active_con: sqlite3.Connection | None = None,
) -> dict[str, object]:
    """
    Validate and restore a full backup ZIP bundle (or raw SQLite backup).
    Verifies manifest SHA-256 checksums for database and every snapshot ZIP,
    reconciles snapshot inventory, takes a pre-restore safety backup, and rolls
    back live files if replacement fails. Requires backup_restore permission.
    """
    if con is None:
        raise PermissionError("Authentication required.")
    acting_user = require_permission(con, acting_user_id, "backup_restore")

    with tempfile.TemporaryDirectory(prefix="aaradhya_restore_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        staged_db = tmp_root / "restored.sqlite"
        staged_snapshots: list[tuple[str, bytes]] = []
        manifest_snapshot_hashes: set[str] | None = None

        if zipfile.is_zipfile(io.BytesIO(backup_bytes)):
            with zipfile.ZipFile(io.BytesIO(backup_bytes)) as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise ValueError(f"Corrupt backup ZIP entry: {bad}")
                names = set(zf.namelist())
                if "manifest.json" not in names:
                    raise ValueError("Backup ZIP missing required manifest.json.")
                try:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                except Exception as exc:
                    raise ValueError(f"Invalid manifest.json in backup ZIP: {exc}") from exc

                db_candidates = [
                    n
                    for n in names
                    if n.lower().endswith("aaradhya_intelligence.sqlite") or n.lower().endswith(".sqlite")
                ]
                if not db_candidates:
                    raise ValueError("Backup ZIP does not contain a SQLite database file.")
                db_bytes = zf.read(db_candidates[0])

                expected_db_sha = manifest.get("database", {}).get("sha256")
                if not expected_db_sha or hashlib.sha256(db_bytes).hexdigest() != expected_db_sha:
                    raise ValueError("Database checksum in backup manifest does not match.")
                staged_db.write_bytes(db_bytes)

                manifest_snaps = manifest.get("snapshots", [])
                expected_by_name = {
                    str(entry["name"]): str(entry["sha256"])
                    for entry in manifest_snaps
                    if isinstance(entry, dict) and "name" in entry and "sha256" in entry
                }
                if len(expected_by_name) != len(manifest_snaps):
                    raise ValueError("Malformed snapshot entry in backup manifest.json.")

                zip_snap_entries = {
                    Path(n).name: n
                    for n in names
                    if n.lower().startswith("snapshots/") and n.lower().endswith(".zip")
                }
                missing_in_zip = set(expected_by_name) - set(zip_snap_entries)
                if missing_in_zip:
                    raise ValueError(
                        f"Backup ZIP missing snapshot archive(s) listed in manifest: {sorted(missing_in_zip)}"
                    )
                extra_in_zip = set(zip_snap_entries) - set(expected_by_name)
                if extra_in_zip:
                    raise ValueError(
                        f"Backup ZIP contains unmanifested snapshot archive(s): {sorted(extra_in_zip)}"
                    )

                manifest_snapshot_hashes = set()
                for snap_name, expected_sha in sorted(expected_by_name.items()):
                    raw_snap = zf.read(zip_snap_entries[snap_name])
                    actual_sha = hashlib.sha256(raw_snap).hexdigest()
                    if actual_sha != expected_sha:
                        raise ValueError(
                            f"Snapshot checksum mismatch for {snap_name}: expected {expected_sha}, got {actual_sha}."
                        )
                    manifest_snapshot_hashes.add(actual_sha)
                    staged_snapshots.append((snap_name, raw_snap))
        else:
            staged_db.write_bytes(backup_bytes)

        ok, msg = verify_sqlite_file(staged_db)
        if not ok:
            raise ValueError(msg)

        mig_con = sqlite3.connect(str(staged_db))
        try:
            run_migrations(mig_con)
            snap_rows = mig_con.execute("SELECT snapshot_key, sha256 FROM snapshots").fetchall()
            if manifest_snapshot_hashes is not None:
                db_hashes = {str(r[1]) for r in snap_rows if r[1]}
                missing_archives = db_hashes - manifest_snapshot_hashes
                if missing_archives:
                    raise ValueError(
                        "Backup snapshot inventory mismatch: database snapshots lack matching archive ZIPs."
                    )
            snap_count = len(snap_rows)
            visit_count = mig_con.execute("SELECT COUNT(*) FROM field_visits").fetchone()[0]
        finally:
            mig_con.close()

        # Take pre-restore safety backup of live DB & stage live archive files for rollback.
        safety_path = None
        if db_path.exists() and db_path.stat().st_size > 0:
            safety_path = _backup_sqlite_file(db_path, backup_dir, label="pre_restore")

        rollback_archive_dir = tmp_root / "live_archive_copy"
        rollback_archive_dir.mkdir(parents=True, exist_ok=True)
        if archive_dir.exists():
            for existing in archive_dir.glob("*.zip"):
                shutil.copy2(existing, rollback_archive_dir / existing.name)

        if active_con is not None:
            try:
                active_con.close()
            except Exception:
                pass
        if con is not active_con:
            try:
                con.close()
            except Exception:
                pass

        try:
            restored_zips = _apply_staged_restore(
                staged_db, staged_snapshots, db_path, archive_dir
            )
            audit_con = sqlite3.connect(str(db_path), timeout=30.0)
            try:
                audit_con.execute(
                    """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
                       VALUES (?, ?, 'backup_restored', 'backup', ?, ?)""",
                    (
                        datetime.now().isoformat(timespec="seconds"),
                        acting_user["username"],
                        db_path.name,
                        json.dumps({"snapshots": int(snap_count), "restored_zips": restored_zips}),
                    ),
                )
                audit_con.commit()
            finally:
                audit_con.close()
        except Exception:
            if safety_path is not None and safety_path.exists():
                db_path.parent.mkdir(parents=True, exist_ok=True)
                db_path.write_bytes(safety_path.read_bytes())
            if archive_dir.exists():
                for item in list(archive_dir.glob("*.zip")):
                    item.unlink()
                for orig in rollback_archive_dir.glob("*.zip"):
                    shutil.copy2(orig, archive_dir / orig.name)
            raise

        return {
            "snapshots": int(snap_count),
            "field_visits": int(visit_count),
            "restored_archive_zips": restored_zips,
            "safety_backup": str(safety_path) if safety_path else None,
        }
