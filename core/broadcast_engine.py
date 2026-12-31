"""Ad-hoc and Scheduled WhatsApp Broadcast Engine (Text + Image + Phone List)."""

from __future__ import annotations

import base64
import io
import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from core.database import log_audit_event
from core.messaging_engine import (
    _format_e164,
    _waha_headers,
    load_messaging_webhook_settings,
    normalize_whatsapp_phone,
)


def parse_phone_numbers(
    raw_text: str = "",
    *,
    extra_phones: list[str] | None = None,
    file_bytes: bytes | None = None,
    filename: str = "",
    default_country_code: str = "91",
) -> list[str]:
    """Parse, normalize, and deduplicate phone numbers from text, selections, and CSV/Excel/TXT files."""
    candidates: list[str] = []

    if raw_text:
        for tok in re.split(r"[\n\r,;\t]+", str(raw_text)):
            t = tok.strip()
            if t:
                candidates.append(t)

    if extra_phones:
        for p in extra_phones:
            t = str(p or "").strip()
            if t:
                candidates.append(t)

    if file_bytes and filename:
        ext = Path(filename).suffix.lower()
        if ext in (".xlsx", ".xls"):
            df = pd.read_excel(io.BytesIO(file_bytes), dtype=str)
            for col in df.columns:
                cl = str(col).strip().lower()
                if any(k in cl for k in ("phone", "mobile", "whatsapp", "contact", "number", "no")) or len(df.columns) == 1:
                    candidates.extend(df[col].dropna().astype(str).tolist())
        elif ext == ".csv":
            df = pd.read_csv(io.BytesIO(file_bytes), dtype=str)
            for col in df.columns:
                cl = str(col).strip().lower()
                if any(k in cl for k in ("phone", "mobile", "whatsapp", "contact", "number", "no")) or len(df.columns) == 1:
                    candidates.extend(df[col].dropna().astype(str).tolist())
        else:
            txt = file_bytes.decode("utf-8", errors="replace")
            for tok in re.split(r"[\n\r,;\t]+", txt):
                if tok.strip():
                    candidates.append(tok.strip())

    seen: set[str] = set()
    out: list[str] = []
    for raw in candidates:
        norm_p = normalize_whatsapp_phone(raw, default_country=default_country_code)
        if len(norm_p) >= 10 and norm_p not in seen:
            seen.add(norm_p)
            out.append(norm_p)
    return out


def _send_waha_single(
    *,
    base_url: str,
    api_key: str,
    session: str,
    e164_phone: str,
    message_text: str,
    image_bytes: bytes | None = None,
    image_mime: str = "image/jpeg",
    timeout: int = 15,
) -> tuple[bool, str]:
    """Send a single text or image+caption message via self-hosted WAHA gateway."""
    base = str(base_url or "").strip().rstrip("/")
    sess = str(session or "default").strip() or "default"
    headers = _waha_headers(api_key)
    chat_id = f"{e164_phone}@c.us"

    if image_bytes:
        url = f"{base}/api/sendImage"
        payload = json.dumps(
            {
                "session": sess,
                "chatId": chat_id,
                "caption": message_text,
                "imageBase64": base64.b64encode(image_bytes).decode("ascii"),
                "mimetype": image_mime or "image/jpeg",
            }
        ).encode("utf-8")
    else:
        url = f"{base}/api/sendText"
        payload = json.dumps(
            {
                "session": sess,
                "chatId": chat_id,
                "text": message_text,
            }
        ).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= getattr(resp, "status", 200) < 300:
                return True, ""
            return False, f"HTTP {getattr(resp, 'status', 500)}"
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        return False, f"HTTP {exc.code}: {body or exc.reason}"
    except Exception as exc:
        return False, str(exc)


def _dispatch_broadcast_phones(
    con: sqlite3.Connection,
    *,
    title: str,
    message_text: str,
    phone_numbers: list[str],
    image_bytes: bytes | None = None,
    image_mime: str = "image/jpeg",
    cfg: dict | None = None,
    actor: str = "admin",
    snapshot_key: str = "",
) -> dict[str, Any]:
    """Dispatch a broadcast to normalized phone numbers via configured WhatsApp gateway."""
    gw = load_messaging_webhook_settings(con)
    gw_mode = str(gw.get("gateway_mode") or "waha").strip().lower()
    base_url = str(gw.get("waha_base_url") or "").strip().rstrip("/")
    api_key = str(gw.get("waha_api_key") or "").strip()
    session = str(gw.get("waha_session") or "default").strip() or "default"
    cc = str(gw.get("default_country_code") or "91").strip() or "91"

    if gw_mode == "waha" and not base_url.startswith(("http://", "https://")):
        raise ValueError("WAHA Base URL is not configured. Configure it under Messaging & Campaigns → WhatsApp Numbers & Webhook API.")

    sent = 0
    failed = 0
    skipped = 0
    errors: list[str] = []
    now = datetime.now().isoformat(timespec="seconds")

    for idx, raw_p in enumerate(phone_numbers):
        e164 = _format_e164(raw_p, default_country_code=cc)
        if not e164:
            skipped += 1
            continue

        if gw_mode == "waha":
            ok, err = _send_waha_single(
                base_url=base_url,
                api_key=api_key,
                session=session,
                e164_phone=e164,
                message_text=message_text,
                image_bytes=image_bytes,
                image_mime=image_mime,
            )
        else:
            # Generic webhook / AaraWACRM fallback payload
            webhook_url = str(gw.get("webhook_url") or "").strip()
            if not webhook_url:
                ok, err = False, "Webhook URL is not configured"
            else:
                payload_dict: dict[str, Any] = {
                    "phone": e164,
                    "message": message_text,
                    "title": title,
                    "source": "aaradhya_broadcast",
                }
                if image_bytes:
                    payload_dict["image_base64"] = base64.b64encode(image_bytes).decode("ascii")
                    payload_dict["image_mime"] = image_mime or "image/jpeg"
                hdrs = {"Content-Type": "application/json", "User-Agent": "AaradhyaBI/1.0"}
                tok = str(gw.get("auth_token") or "").strip()
                if tok:
                    hdrs["Authorization"] = f"Bearer {tok}"
                try:
                    req = urllib.request.Request(
                        webhook_url,
                        data=json.dumps(payload_dict).encode("utf-8"),
                        headers=hdrs,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        ok = 200 <= getattr(resp, "status", 200) < 300
                        err = "" if ok else f"HTTP {getattr(resp, 'status', 500)}"
                except Exception as exc:
                    ok, err = False, str(exc)

        if ok:
            sent += 1
            st_lbl = "Sent"
        else:
            failed += 1
            st_lbl = f"Failed: {err[:120]}"
            if len(errors) < 5:
                errors.append(f"{e164}: {err[:100]}")

        try:
            con.execute(
                """INSERT INTO message_dispatch_log
                   (created_at, created_by, snapshot_key, customer_code, customer_name, segment,
                    campaign_type, channel, recipient_phone, message_text, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    now,
                    actor,
                    snapshot_key,
                    "",
                    title or "Broadcast Recipient",
                    "Broadcast",
                    title or "Direct Broadcast",
                    f"Broadcast ({gw_mode.upper()})",
                    e164,
                    message_text,
                    st_lbl,
                ),
            )
        except sqlite3.Error:
            pass

        if idx + 1 < len(phone_numbers):
            time.sleep(0.25)

    con.commit()
    return {
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
        "last_error": "; ".join(errors),
    }


def send_broadcast_now(
    con: sqlite3.Connection,
    *,
    title: str,
    message_text: str,
    phone_numbers: list[str],
    image_bytes: bytes | None = None,
    image_filename: str = "",
    image_mime: str = "",
    cfg: dict | None = None,
    actor: str = "admin",
    snapshot_key: str = "",
) -> dict[str, Any]:
    """Immediately send a broadcast and record it in broadcast_campaigns."""
    if not phone_numbers:
        raise ValueError("At least one valid phone number is required.")
    if not str(message_text or "").strip() and not image_bytes:
        raise ValueError("Provide either message context or an image.")

    now = datetime.now().isoformat(timespec="seconds")
    res = _dispatch_broadcast_phones(
        con,
        title=title,
        message_text=str(message_text or "").strip(),
        phone_numbers=phone_numbers,
        image_bytes=image_bytes,
        image_mime=image_mime,
        cfg=cfg,
        actor=actor,
        snapshot_key=snapshot_key,
    )
    status = "Sent" if res["sent"] > 0 or res["failed"] == 0 else "Failed"
    cur = con.execute(
        """INSERT INTO broadcast_campaigns
           (title, message_text, image_bytes, image_filename, image_mime, phone_numbers_json,
            status, scheduled_at, created_at, created_by, sent_at, sent_count, failed_count, skipped_count, last_error)
           VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(title or "Broadcast").strip(),
            str(message_text or "").strip(),
            sqlite3.Binary(image_bytes) if image_bytes else None,
            str(image_filename or ""),
            str(image_mime or ""),
            json.dumps(phone_numbers),
            status,
            now,
            actor,
            now,
            res["sent"],
            res["failed"],
            res["skipped"],
            res["last_error"],
        ),
    )
    log_audit_event(
        con,
        actor=actor,
        action="broadcast_sent",
        entity_type="broadcast",
        entity_id=str(cur.lastrowid),
        details={"title": title, "recipients": len(phone_numbers), "sent": res["sent"], "failed": res["failed"]},
    )
    con.commit()
    return {"broadcast_id": int(cur.lastrowid), **res, "status": status}


def schedule_broadcast(
    con: sqlite3.Connection,
    *,
    title: str,
    message_text: str,
    phone_numbers: list[str],
    scheduled_at: str,
    image_bytes: bytes | None = None,
    image_filename: str = "",
    image_mime: str = "",
    actor: str = "admin",
) -> int:
    """Queue a scheduled broadcast in broadcast_campaigns."""
    if not phone_numbers:
        raise ValueError("At least one valid phone number is required.")
    if not str(message_text or "").strip() and not image_bytes:
        raise ValueError("Provide either message context or an image.")
    if not str(scheduled_at or "").strip():
        raise ValueError("Scheduled date & time is required.")

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO broadcast_campaigns
           (title, message_text, image_bytes, image_filename, image_mime, phone_numbers_json,
            status, scheduled_at, created_at, created_by)
           VALUES (?, ?, ?, ?, ?, ?, 'Scheduled', ?, ?, ?)""",
        (
            str(title or "Scheduled Broadcast").strip(),
            str(message_text or "").strip(),
            sqlite3.Binary(image_bytes) if image_bytes else None,
            str(image_filename or ""),
            str(image_mime or ""),
            json.dumps(phone_numbers),
            str(scheduled_at).strip(),
            now,
            actor,
        ),
    )
    log_audit_event(
        con,
        actor=actor,
        action="broadcast_scheduled",
        entity_type="broadcast",
        entity_id=str(cur.lastrowid),
        details={"title": title, "recipients": len(phone_numbers), "scheduled_at": scheduled_at},
    )
    con.commit()
    return int(cur.lastrowid)


def dispatch_existing_broadcast(
    con: sqlite3.Connection,
    broadcast_id: int,
    *,
    cfg: dict | None = None,
    actor: str = "scheduler",
) -> dict[str, Any]:
    """Dispatch an existing Scheduled broadcast row by ID and update its status."""
    row = con.execute(
        """SELECT title, message_text, image_bytes, image_mime, phone_numbers_json, created_by
           FROM broadcast_campaigns WHERE broadcast_id = ?""",
        (int(broadcast_id),),
    ).fetchone()
    if not row:
        raise ValueError(f"Broadcast #{broadcast_id} not found.")

    title, msg_text, img_blob, img_mime, phones_json, created_by = row
    phones = json.loads(phones_json or "[]")
    img_bytes = bytes(img_blob) if img_blob is not None else None

    res = _dispatch_broadcast_phones(
        con,
        title=str(title or ""),
        message_text=str(msg_text or ""),
        phone_numbers=phones,
        image_bytes=img_bytes,
        image_mime=str(img_mime or "image/jpeg"),
        cfg=cfg,
        actor=actor or str(created_by or "scheduler"),
    )
    now = datetime.now().isoformat(timespec="seconds")
    new_status = "Sent" if res["sent"] > 0 or res["failed"] == 0 else "Failed"
    con.execute(
        """UPDATE broadcast_campaigns
           SET status = ?, sent_at = ?, sent_count = ?, failed_count = ?, skipped_count = ?, last_error = ?
           WHERE broadcast_id = ?""",
        (new_status, now, res["sent"], res["failed"], res["skipped"], res["last_error"], int(broadcast_id)),
    )
    con.commit()
    return {"broadcast_id": int(broadcast_id), "status": new_status, **res}


def run_due_scheduled_broadcasts(
    con: sqlite3.Connection,
    *,
    cfg: dict | None = None,
    now_dt: datetime | None = None,
) -> list[dict[str, Any]]:
    """Run all scheduled broadcasts whose scheduled_at <= now."""
    now_iso = (now_dt or datetime.now()).isoformat(timespec="seconds")
    due_rows = con.execute(
        """SELECT broadcast_id FROM broadcast_campaigns
           WHERE status = 'Scheduled' AND scheduled_at <= ?
           ORDER BY scheduled_at ASC, broadcast_id ASC""",
        (now_iso,),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for (bid,) in due_rows:
        try:
            results.append(dispatch_existing_broadcast(con, int(bid), cfg=cfg, actor="server_scheduler"))
        except Exception as exc:
            con.execute(
                "UPDATE broadcast_campaigns SET status = 'Failed', last_error = ? WHERE broadcast_id = ?",
                (str(exc)[:300], int(bid)),
            )
            con.commit()
            results.append({"broadcast_id": int(bid), "status": "Failed", "last_error": str(exc)})
    return results


def list_broadcast_campaigns(con: sqlite3.Connection) -> pd.DataFrame:
    """List all scheduled and sent broadcasts cleanly."""
    rows = con.execute(
        """SELECT broadcast_id, title, message_text,
                  CASE WHEN image_bytes IS NOT NULL THEN image_filename ELSE '' END AS image_file,
                  phone_numbers_json, status, scheduled_at, created_at, created_by,
                  sent_at, sent_count, failed_count, skipped_count, last_error
           FROM broadcast_campaigns
           ORDER BY broadcast_id DESC"""
    ).fetchall()
    if not rows:
        return pd.DataFrame(
            columns=[
                "ID", "Title", "Message", "Image", "Recipients", "Status",
                "Scheduled At", "Created At", "Created By", "Sent At", "Sent", "Failed", "Skipped", "Error",
            ]
        )
    out = []
    for r in rows:
        phones = json.loads(r[4] or "[]")
        out.append(
            {
                "ID": int(r[0]),
                "Title": r[1],
                "Message": (str(r[2])[:80] + "…") if len(str(r[2] or "")) > 80 else r[2],
                "Image": r[3] or "—",
                "Recipients": len(phones),
                "Status": r[5],
                "Scheduled At": r[6] or "Immediate",
                "Created At": r[7],
                "Created By": r[8],
                "Sent At": r[9] or "—",
                "Sent": int(r[10] or 0),
                "Failed": int(r[11] or 0),
                "Skipped": int(r[12] or 0),
                "Error": r[13] or "",
            }
        )
    return pd.DataFrame(out)


def cancel_broadcast_campaign(con: sqlite3.Connection, broadcast_id: int) -> None:
    """Cancel a scheduled broadcast."""
    con.execute(
        "UPDATE broadcast_campaigns SET status = 'Cancelled' WHERE broadcast_id = ? AND status = 'Scheduled'",
        (int(broadcast_id),),
    )
    con.commit()
