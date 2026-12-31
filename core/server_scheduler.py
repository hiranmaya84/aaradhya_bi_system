"""Background server scheduler executing automated campaigns, watch-folder ingestion, and Saturday digests."""

from __future__ import annotations

import hashlib
import logging
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from core.config import load_config
from core.data_import import analyze_zip
from core.database import (
    get_app_paths,
    init_db,
    load_customers,
    load_snapshots,
    log_audit_event,
    save_snapshot,
)
from core.financial_reconciliation import (
    analyze_marg_accounting_zip,
    save_financial_reconciliation_run,
)
from core.inventory_intelligence import (
    analyze_marg_inventory_zip,
    save_inventory_for_snapshot,
)
from core.broadcast_engine import run_due_scheduled_broadcasts
from core.messaging_engine import run_due_server_campaign_automations
from core.report_engine import run_saturday_management_digest

_SCHED_STARTED = False
_SCHED_LOCK = threading.Lock()
_LOGGER = logging.getLogger("aaradhya_scheduler")


def _get_setting(con, key: str, default: str = "") -> str:
    row = con.execute("SELECT setting_value FROM app_settings WHERE setting_key=?", (key,)).fetchone()
    return str(row[0]) if row and row[0] is not None else default


def _set_setting(con, key: str, value: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO app_settings(setting_key, setting_value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value, updated_at=excluded.updated_at""",
        (key, str(value), now),
    )


def load_watch_folder_settings(con, default_root: Path | None = None) -> dict:
    """Load automated Marg ZIP watch-folder configuration cleanly."""
    base_dir = Path(default_root) if default_root else get_app_paths()["data_dir"]
    default_watch = str(base_dir / "watch_inbox")
    return {
        "enabled": (_get_setting(con, "watch_folder_enabled", "0") or "0") == "1",
        "watch_dir": (_get_setting(con, "watch_folder_dir", default_watch) or default_watch).strip(),
        "run_financial": (_get_setting(con, "watch_folder_run_financial", "1") or "1") == "1",
        "run_inventory": (_get_setting(con, "watch_folder_run_inventory", "1") or "1") == "1",
        "last_scan_at": _get_setting(con, "watch_folder_last_scan_at", "") or "",
        "last_status": _get_setting(con, "watch_folder_last_status", "") or "",
    }


def save_watch_folder_settings(
    con,
    *,
    enabled: bool,
    watch_dir: str,
    run_financial: bool = True,
    run_inventory: bool = True,
) -> dict:
    """Persist automated Marg ZIP watch-folder configuration cleanly."""
    _set_setting(con, "watch_folder_enabled", "1" if enabled else "0")
    _set_setting(con, "watch_folder_dir", str(watch_dir or "").strip())
    _set_setting(con, "watch_folder_run_financial", "1" if run_financial else "0")
    _set_setting(con, "watch_folder_run_inventory", "1" if run_inventory else "0")
    con.commit()
    return load_watch_folder_settings(con)


def run_marg_watch_folder_scan(
    con,
    *,
    archive_dir: Path,
    cfg: dict | None = None,
    force: bool = False,
    actor: str = "server_scheduler",
    acting_user_id: int | None = None,
) -> dict:
    """Scan configured watch directory for new Marg export ZIPs and auto-import safely."""
    settings = load_watch_folder_settings(con)
    if not settings["enabled"] and not force:
        return {"ran": False, "reason": "Watch-folder auto-import is disabled", "imported": 0, "skipped": 0, "failed": 0}
    wdir = Path(settings["watch_dir"])
    if not wdir.exists():
        if force:
            wdir.mkdir(parents=True, exist_ok=True)
        else:
            return {"ran": False, "reason": f"Watch folder not found: {wdir}", "imported": 0, "skipped": 0, "failed": 0}

    processed_dir = wdir / "processed"
    failed_dir = wdir / "failed"
    now_str = datetime.now().isoformat(timespec="seconds")
    imported = 0
    skipped = 0
    failed = 0
    details: list[str] = []

    for zpath in sorted(wdir.glob("*.zip")):
        if not zpath.is_file():
            continue
        try:
            raw = zpath.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            dup = con.execute("SELECT snapshot_key FROM snapshots WHERE sha256=?", (sha,)).fetchone()
            if dup:
                skipped += 1
                processed_dir.mkdir(parents=True, exist_ok=True)
                dest = processed_dir / zpath.name
                shutil.move(str(zpath), str(dest if not dest.exists() else processed_dir / f"{zpath.stem}_{sha[:6]}.zip"))
                details.append(f"{zpath.name}: duplicate ({dup[0]})")
                continue

            res = analyze_zip(raw, zpath.name, cfg=cfg)
            ok, key_or_err = save_snapshot(
                con,
                archive_dir,
                res,
                zpath.name,
                raw,
                acting_user_id=acting_user_id,
            )
            if ok:
                snap_key = str(key_or_err)
                ref_dt = str(res["cutoff"])
                if settings["run_financial"]:
                    try:
                        fin = analyze_marg_accounting_zip(
                            raw, zpath.name, reporting_date=ref_dt, snapshot_key=snap_key
                        )
                        save_financial_reconciliation_run(
                            con, fin, actor=actor, acting_user_id=acting_user_id
                        )
                    except Exception as exc:
                        _LOGGER.warning("Watch-folder financial sync skipped for %s: %s", zpath.name, exc)
                if settings["run_inventory"]:
                    try:
                        inv = analyze_marg_inventory_zip(raw, reference_date=ref_dt, cfg=cfg)
                        save_inventory_for_snapshot(
                            con, snapshot_key=snap_key, inv_result=inv, run_by=actor
                        )
                    except Exception as exc:
                        _LOGGER.warning("Watch-folder inventory sync skipped for %s: %s", zpath.name, exc)
                imported += 1
                details.append(f"{zpath.name}: imported ({snap_key})")
                log_audit_event(
                    con,
                    actor=actor,
                    action="watch_folder_imported",
                    entity_type="snapshot",
                    entity_id=snap_key,
                    details={"source_file": zpath.name},
                )
            else:
                skipped += 1
                details.append(f"{zpath.name}: {key_or_err}")
            processed_dir.mkdir(parents=True, exist_ok=True)
            dest = processed_dir / zpath.name
            shutil.move(str(zpath), str(dest if not dest.exists() else processed_dir / f"{zpath.stem}_{sha[:6]}.zip"))
        except Exception as exc:
            failed += 1
            details.append(f"{zpath.name}: FAILED ({exc})")
            failed_dir.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(zpath), str(failed_dir / zpath.name))
            except Exception:
                pass

    summary = f"Imported {imported}, skipped {skipped}, failed {failed}"
    _set_setting(con, "watch_folder_last_scan_at", now_str)
    _set_setting(con, "watch_folder_last_status", summary)
    con.commit()
    return {
        "ran": True,
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
        "summary": summary,
        "details": details,
    }


def run_scheduler_tick(root_dir: Path | None = None, *, now_dt: datetime | None = None) -> dict:
    """Run one safe automation tick checking watch-folder, Scenario 2 rules & Scenario 3 Saturday digest."""
    paths = get_app_paths(root_dir)
    con = init_db(
        paths["db_path"],
        data_dir=paths["data_dir"],
        archive_dir=paths["archive_dir"],
        backup_dir=paths["backup_dir"],
    )
    try:
        cfg = load_config()
        watch_res = run_marg_watch_folder_scan(
            con,
            archive_dir=paths["archive_dir"],
            cfg=cfg,
            force=False,
            actor="server_scheduler",
        )
        snaps = load_snapshots(con)
        if snaps.empty:
            return {
                "watch_folder": watch_res,
                "campaigns": [],
                "saturday_digest": {"ran": False, "reason": "No snapshots"},
            }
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
        run_due_scheduled_broadcasts(con, cfg=cfg, now_dt=now_dt)
        sat_res = run_saturday_management_digest(
            con,
            archive_dir=paths["archive_dir"],
            cfg=cfg,
            now_dt=now_dt,
            force=False,
            actor="server_scheduler",
        )
        from core.live_ops_engine import run_friday_live_ops_loop

        live_ops_res = run_friday_live_ops_loop(
            con,
            snapshot_key=snap_key,
            archive_dir=paths["archive_dir"],
            now_dt=now_dt,
            force=False,
        )
        return {
            "watch_folder": watch_res,
            "campaigns": camp_res,
            "saturday_digest": sat_res,
            "live_ops": live_ops_res,
        }
    finally:
        con.close()
        try:
            from core.cloud_sync import sync_db_to_cloud

            sync_db_to_cloud(paths["db_path"])
        except Exception as exc:
            _LOGGER.warning("Cloud DB sync tick failed: %s", exc)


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
