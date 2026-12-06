"""Shared pytest fixtures for fast isolated SQLite test databases."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core.auth import create_first_admin
from core.data_import import analyze_zip
from core.database import init_db, save_snapshot

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"


@pytest.fixture(scope="session")
def seed_db_template(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """Create a pre-seeded SQLite template once per pytest session for fast test cloning."""
    root = tmp_path_factory.mktemp("seed_template")
    data_dir = root / "data"
    arch_dir = root / "snapshots"
    bkp_dir = root / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"
    con = init_db(db_path, data_dir=data_dir, archive_dir=arch_dir, backup_dir=bkp_dir)
    try:
        admin_id = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        raw = SEED_ZIP.read_bytes()
        res = analyze_zip(raw, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, arch_dir, res, SEED_ZIP.name, raw, acting_user_id=admin_id)
        assert ok
    finally:
        con.close()
    return {
        "db_path": db_path,
        "archive_dir": arch_dir,
        "admin_id": admin_id,
        "snapshot_key": snap_key,
    }


def clone_seed_db(seed_db_template: dict, target_dir: Path) -> Path:
    """Copy the session-scoped pre-seeded SQLite DB into target_dir/data/."""
    data_dir = target_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    dst = data_dir / "aaradhya_intelligence.sqlite"
    shutil.copy2(seed_db_template["db_path"], dst)
    return dst
