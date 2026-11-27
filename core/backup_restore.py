"""Tested SQLite and snapshot-archive backup and restore utilities."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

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


def create_database_backup(db_path: Path, backup_dir: Path, label: str = "manual") -> Path:
    """Create a consistent online backup of the SQLite database in backup_dir."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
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


def create_full_backup_bundle(
    db_path: Path, archive_dir: Path, backup_dir: Path
) -> tuple[Path, bytes]:
    """
    Create a verified backup ZIP containing the SQLite database, all snapshot ZIPs,
    and a SHA-256 manifest. Returns (saved_zip_path, zip_bytes).
    """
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


def restore_from_backup_bytes(
    backup_bytes: bytes,
    db_path: Path,
    archive_dir: Path,
    backup_dir: Path,
    active_con: sqlite3.Connection | None = None,
) -> dict[str, object]:
    """
    Validate and restore either a raw SQLite backup file or a full backup ZIP bundle.
    Automatically takes a safety backup of the current database before overwriting.
    """
    with tempfile.TemporaryDirectory(prefix="aaradhya_restore_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        staged_db = tmp_root / "restored.sqlite"
        staged_snapshots: list[tuple[str, bytes]] = []

        if zipfile.is_zipfile(io.BytesIO(backup_bytes)):
            with zipfile.ZipFile(io.BytesIO(backup_bytes)) as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise ValueError(f"Corrupt backup ZIP entry: {bad}")
                names = zf.namelist()
                db_candidates = [
                    n for n in names if n.lower().endswith("aaradhya_intelligence.sqlite") or n.lower().endswith(".sqlite")
                ]
                if not db_candidates:
                    raise ValueError("Backup ZIP does not contain a SQLite database file.")
                db_bytes = zf.read(db_candidates[0])
                if "manifest.json" in names:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    expected_db_sha = manifest.get("database", {}).get("sha256")
                    if expected_db_sha and hashlib.sha256(db_bytes).hexdigest() != expected_db_sha:
                        raise ValueError("Database checksum in backup manifest does not match.")
                staged_db.write_bytes(db_bytes)

                for name in names:
                    if name.lower().startswith("snapshots/") and name.lower().endswith(".zip"):
                        staged_snapshots.append((Path(name).name, zf.read(name)))
        else:
            staged_db.write_bytes(backup_bytes)

        ok, msg = verify_sqlite_file(staged_db)
        if not ok:
            raise ValueError(msg)

        # Ensure restored database has current v1.6 schema migrations applied cleanly.
        mig_con = sqlite3.connect(str(staged_db))
        try:
            run_migrations(mig_con)
            snap_count = mig_con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
            visit_count = mig_con.execute("SELECT COUNT(*) FROM field_visits").fetchone()[0]
        finally:
            mig_con.close()

        # Take pre-restore safety backup if live DB exists.
        safety_path = None
        if db_path.exists() and db_path.stat().st_size > 0:
            safety_path = create_database_backup(db_path, backup_dir, label="pre_restore")

        if active_con is not None:
            try:
                active_con.close()
            except Exception:
                pass

        db_path.parent.mkdir(parents=True, exist_ok=True)
        db_path.write_bytes(staged_db.read_bytes())

        restored_zips = 0
        if staged_snapshots:
            archive_dir.mkdir(parents=True, exist_ok=True)
            for fname, raw in staged_snapshots:
                (archive_dir / fname).write_bytes(raw)
                restored_zips += 1

        return {
            "snapshots": int(snap_count),
            "field_visits": int(visit_count),
            "restored_archive_zips": restored_zips,
            "safety_backup": str(safety_path) if safety_path else None,
        }
