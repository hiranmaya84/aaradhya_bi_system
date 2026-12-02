"""Background server scheduler executing automated campaigns and Saturday management digests."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from core.config import load_config
from core.database import get_app_paths, init_db, load_customers, load_snapshots
from core.messaging_engine import run_due_server_campaign_automations
from core.report_engine import run_saturday_management_digest

_SCHED_STARTED = False
_SCHED_LOCK = threading.Lock()
_LOGGER = logging.getLogger("aaradhya_scheduler")


def run_scheduler_tick(root_dir: Path | None = None, *, now_dt: datetime | None = None) -> dict:
    """Run one safe automation tick checking due Scenario 2 campaign rules & Scenario 3 Saturday digest."""
    paths = get_app_paths(root_dir)
    con = init_db(
        paths["db_path"],
        data_dir=paths["data_dir"],
        archive_dir=paths["archive_dir"],
        backup_dir=paths["backup_dir"],
    )
    try:
        cfg = load_config()
        snaps = load_snapshots(con)
        if snaps.empty:
            return {"campaigns": [], "saturday_digest": {"ran": False, "reason": "No snapshots"}}
        snap_key = str(snaps.iloc[0]["snapshot_key"])
        cust_df = load_customers(con, snap_key)
        camp_res = run_due_server_campaign_automations(
            con,
            snapshot_key=snap_key,
            cust_df=cust_df,
            now_dt=now_dt,
            force=False,
            actor="server_scheduler",
        )
        sat_res = run_saturday_management_digest(
            con,
            archive_dir=paths["archive_dir"],
            cfg=cfg,
            now_dt=now_dt,
            force=False,
            actor="server_scheduler",
        )
        return {"campaigns": camp_res, "saturday_digest": sat_res}
    finally:
        con.close()


def start_background_scheduler(root_dir: Path | None = None, *, interval_seconds: int = 60) -> None:
    """Start daemon thread once inside asgi_app.py to execute server automations continuously."""
    global _SCHED_STARTED
    with _SCHED_LOCK:
        if _SCHED_STARTED:
            return
        _SCHED_STARTED = True

    def _loop() -> None:
        while True:
            try:
                run_scheduler_tick(root_dir)
            except Exception as exc:
                _LOGGER.warning("Scheduler tick failed: %s", exc, exc_info=True)
            time.sleep(max(15, int(interval_seconds)))

    threading.Thread(target=_loop, name="aaradhya-server-scheduler", daemon=True).start()
