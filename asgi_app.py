"""Unified ASGI entrypoint combining Aaradhya BI Streamlit app with offline-first Mobile Companion routes."""

from __future__ import annotations

import atexit
import gzip
import hashlib
import json
import logging
import os
import socket
import threading
from pathlib import Path
from typing import Any

import streamlit as st
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from core.cloud_sync import (
    is_cloud_sync_configured,
    sync_db_to_cloud,
    trigger_cloud_sync_async,
)
from core.config import APK_FILENAME, load_config
from core.database import get_app_paths, init_db
from core.server_scheduler import start_background_scheduler
from core.mobile_sync import (
    build_mobile_bootstrap_payload,
    get_single_party_ledger,
    issue_mobile_impersonation_token,
    issue_mobile_session_token,
    process_mobile_sync_batch,
    revoke_mobile_token,
    search_mobile_catalog,
    stop_mobile_impersonation_token,
    validate_mobile_token,
)
from core.customer_portal_api import (
    authenticate_customer,
    get_customer_catalog_payload,
    get_customer_dashboard_payload,
    get_customer_ledger_payload,
    get_customer_orders_payload,
    place_customer_order,
    validate_customer_token,
)

ROOT_DIR = Path(__file__).resolve().parent
PWA_DIR = ROOT_DIR / "mobile_pwa"
_LOGGER = logging.getLogger("aaradhya_asgi")


_MIGRATED_DB_KEYS: set[str] = set()
_MIGRATE_LOCK = threading.Lock()


def _open_db():
    paths = get_app_paths(ROOT_DIR)
    db_key = str(paths["db_path"].resolve())
    with _MIGRATE_LOCK:
        already_migrated = db_key in _MIGRATED_DB_KEYS and paths["db_path"].exists()
    con = init_db(
        paths["db_path"],
        data_dir=paths["data_dir"],
        archive_dir=paths["archive_dir"],
        backup_dir=paths["backup_dir"],
        skip_migrations=already_migrated,
    )
    if not already_migrated:
        with _MIGRATE_LOCK:
            _MIGRATED_DB_KEYS.add(db_key)
    return con


def _extract_bearer(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def _check_rate_limit(bucket_key: str, *, max_hits: int = 12, window_seconds: int = 300) -> bool:
    """Return True if request is allowed, False if rate-limited."""
    import time

    now = time.monotonic()
    cutoff = now - window_seconds
    with _RATE_LOCK:
        hits = [t for t in _RATE_BUCKETS.get(bucket_key, []) if t > cutoff]
        if len(hits) >= max_hits:
            _RATE_BUCKETS[bucket_key] = hits
            return False
        hits.append(now)
        _RATE_BUCKETS[bucket_key] = hits
        return True


async def mobile_redirect(request: Request):
    return RedirectResponse(url="/mobile/", status_code=307)


async def mobile_index(request: Request):
    return Response(
        content=(PWA_DIR / "index.html").read_bytes(),
        media_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


async def mobile_app_js(request: Request):
    return Response(
        content=(PWA_DIR / "app.js").read_bytes(),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


async def mobile_sw_js(request: Request):
    return Response(
        content=(PWA_DIR / "sw.js").read_bytes(),
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/mobile/",
        },
    )


async def mobile_manifest(request: Request):
    return Response(
        content=(PWA_DIR / "manifest.webmanifest").read_bytes(),
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


async def mobile_icon(request: Request):
    fname = "icon-512.png" if "512" in request.url.path else "icon-192.png"
    return Response(
        content=(PWA_DIR / fname).read_bytes(),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def mobile_download_apk(request: Request):
    apk_path = ROOT_DIR / "dist" / APK_FILENAME
    if not apk_path.exists():
        return JSONResponse(
            {"error": "Android APK has not been built yet. Run python scripts/build_apk.py."},
            status_code=404,
        )
    return Response(
        content=apk_path.read_bytes(),
        media_type="application/vnd.android.package-archive",
        headers={
            "Content-Disposition": f'attachment; filename="{APK_FILENAME}"',
            "Cache-Control": "no-cache",
        },
    )


async def api_mobile_login(request: Request):
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    device_label = str(body.get("device_label", "Mobile Browser")).strip() or "Mobile Browser"
    if not username or not password:
        return JSONResponse({"error": "Username and password are required."}, status_code=400)

    ip = _client_ip(request)
    if not _check_rate_limit(f"login:{ip}:{username.lower()}", max_hits=12, window_seconds=300):
        return JSONResponse({"error": "Too many sign-in attempts. Please wait a few minutes and try again."}, status_code=429)

    con = _open_db()
    try:
        session_info = issue_mobile_session_token(
            con,
            username=username,
            password=password,
            device_label=device_label,
        )
        if not session_info:
            return JSONResponse({"error": "Invalid credentials or inactive account."}, status_code=401)
        return JSONResponse(session_info, status_code=200)
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    finally:
        con.close()


async def api_mobile_logout(request: Request):
    token = _extract_bearer(request)
    if not token:
        return JSONResponse({"error": "Missing bearer token."}, status_code=401)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        revoked = revoke_mobile_token(con, token, actor=(user["username"] if user else "mobile"))
        return JSONResponse({"revoked": revoked}, status_code=200)
    finally:
        con.close()


async def api_mobile_forgot_request(request: Request):
    from core.auth import request_password_reset

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    uname = str(body.get("username", "")).strip()
    note = str(body.get("note", "")).strip()
    if not uname:
        return JSONResponse({"error": "Username is required."}, status_code=400)
    con = _open_db()
    try:
        rid = request_password_reset(con, username=uname, note=note)
        return JSONResponse(
            {"request_id": rid, "message": f"Reset request #{rid} submitted. Contact your Administrator for a reset code."},
            status_code=200,
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_otp_request(request: Request):
    from core.auth import request_login_otp

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    uname = str(body.get("username", "")).strip()
    if not uname:
        return JSONResponse({"error": "Username is required."}, status_code=400)
    ip = _client_ip(request)
    if not _check_rate_limit(f"otp_req:{ip}:{uname.lower()}", max_hits=6, window_seconds=300):
        return JSONResponse({"error": "Too many OTP requests. Please wait a few minutes."}, status_code=429)
    con = _open_db()
    try:
        res = request_login_otp(con, username=uname)
        if res.get("dispatched_via") != "Webhook Gateway":
            return JSONResponse(
                {"error": "OTP delivery gateway is not configured. Sign in with your password or contact Administrator."},
                status_code=503,
            )
        safe_res = {
            "username": res["username"],
            "masked_phone": res.get("masked_phone", ""),
            "dispatched_via": res.get("dispatched_via", "Webhook Gateway"),
            "expires_at": res["expires_at"],
        }
        return JSONResponse(safe_res, status_code=200)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_otp_verify(request: Request):
    from core.auth import ROLE_PERMISSIONS, verify_login_otp
    from core.mobile_sync import _create_mobile_token_row

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    uname = str(body.get("username", "")).strip()
    otp = str(body.get("otp", "")).strip()
    device_label = str(body.get("device_label", "Mobile OTP")).strip() or "Mobile OTP"
    if not uname or not otp:
        return JSONResponse({"error": "Username and OTP are required."}, status_code=400)
    ip = _client_ip(request)
    if not _check_rate_limit(f"otp_ver:{ip}:{uname.lower()}", max_hits=10, window_seconds=300):
        return JSONResponse({"error": "Too many OTP verification attempts. Please wait a few minutes."}, status_code=429)
    con = _open_db()
    try:
        user = verify_login_otp(con, username=uname, otp=otp)
        if not user:
            return JSONResponse({"error": "Invalid or expired OTP."}, status_code=401)
        if "Mobile Field App" not in ROLE_PERMISSIONS.get(str(user.get("role", "")), ()):
            return JSONResponse({"error": "Your account role does not have Mobile Field App access."}, status_code=403)
        session_info = _create_mobile_token_row(
            con,
            user=user,
            device_label=device_label,
            audit_action="mobile_otp_login",
        )
        return JSONResponse(session_info, status_code=200)
    finally:
        con.close()


async def api_mobile_forgot_redeem(request: Request):
    from core.auth import redeem_password_reset_code

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    uname = str(body.get("username", "")).strip()
    ip = _client_ip(request)
    if not _check_rate_limit(f"fp_redeem:{ip}:{uname.lower()}", max_hits=8, window_seconds=300):
        return JSONResponse({"error": "Too many reset attempts. Please wait a few minutes."}, status_code=429)
    con = _open_db()
    try:
        redeem_password_reset_code(
            con,
            username=str(body.get("username", "")),
            reset_code=str(body.get("reset_code", "")),
            new_password=str(body.get("new_password", "")),
            password_confirmation=str(body.get("password_confirmation", "")),
        )
        return JSONResponse({"ok": True, "message": "Password updated. Sign in with your new password."}, status_code=200)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_bootstrap(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        snapshot_key = request.query_params.get("snapshot_key") or None
        cfg = load_config(ROOT_DIR / "config.yaml")
        paths = get_app_paths(ROOT_DIR)
        payload = build_mobile_bootstrap_payload(
            con,
            user=user,
            snapshot_key=snapshot_key,
            cfg=cfg,
            archive_dir=paths["archive_dir"],
        )
        stable_json = json.dumps(
            {k: v for k, v in payload.items() if k != "synced_at"},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        etag = f'W/"{hashlib.sha256(stable_json).hexdigest()[:16]}"'
        inm = request.headers.get("If-None-Match", "").strip()
        if inm and inm == etag:
            return Response(
                status_code=304,
                headers={"ETag": etag, "Cache-Control": "no-cache"},
            )
        raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        hdrs = {"ETag": etag, "Vary": "Accept-Encoding", "Cache-Control": "no-cache"}
        if "gzip" in request.headers.get("Accept-Encoding", "").lower() and len(raw_bytes) >= 512:
            hdrs["Content-Encoding"] = "gzip"
            return Response(
                content=gzip.compress(raw_bytes, compresslevel=6),
                status_code=200,
                media_type="application/json",
                headers=hdrs,
            )
        return Response(content=raw_bytes, status_code=200, media_type="application/json", headers=hdrs)
    finally:
        con.close()


async def api_mobile_ledger_detail(request: Request):
    token = _extract_bearer(request)
    account_code = str(request.path_params.get("account_code", "")).strip()
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        snapshot_key = request.query_params.get("snapshot_key") or None
        cfg = load_config(ROOT_DIR / "config.yaml")
        ledger = get_single_party_ledger(
            con, user=user, account_code=account_code, snapshot_key=snapshot_key, cfg=cfg
        )
        if ledger is None:
            return JSONResponse({"error": f"Ledger for '{account_code}' not found."}, status_code=404)
        return JSONResponse(ledger, status_code=200)
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    finally:
        con.close()


async def api_mobile_sync(request: Request):
    token = _extract_bearer(request)
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    items = body.get("items")
    if not isinstance(items, list):
        return JSONResponse({"error": "Payload must include an 'items' list."}, status_code=400)

    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        snapshot_key = body.get("snapshot_key") or None
        res = process_mobile_sync_batch(con, user=user, items=items, snapshot_key=snapshot_key)
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse(res, status_code=200)
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    finally:
        con.close()


async def api_mobile_impersonate(request: Request):
    token = _extract_bearer(request)
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    target_username = str(body.get("target_username", "")).strip()
    if not target_username:
        return JSONResponse({"error": "target_username is required."}, status_code=400)
    con = _open_db()
    try:
        res = issue_mobile_impersonation_token(
            con,
            bearer_token=token,
            target_username=target_username,
            device_label=str(body.get("device_label", "Mobile Impersonation")),
        )
        return JSONResponse(res, status_code=200)
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_stop_impersonate(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        res = stop_mobile_impersonation_token(con, bearer_token=token)
        return JSONResponse(res, status_code=200)
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


def _local_ipv4s() -> list[str]:
    ips: list[str] = []
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, family=socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def _mdns_hostname() -> str:
    try:
        raw = socket.gethostname().strip().lower()
        if raw:
            return raw if raw.endswith(".local") else f"{raw}.local"
    except Exception:
        pass
    return "aaradhya-pharma.local"


def _start_udp_discovery_responder(port: int = 8502, http_port: int = 8501) -> None:
    """Start a singleton daemon UDP listener so Android apps auto-discover live LAN IP across Wi-Fi changes."""
    if getattr(_start_udp_discovery_responder, "_started", False):
        return
    _start_udp_discovery_responder._started = True

    def _serve() -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", port))
        except OSError:
            sock.close()
            return
        while True:
            try:
                data, addr = sock.recvfrom(1024)
                if b"AARADHYA_BI_DISCOVER" not in data:
                    continue
                payload = json.dumps(
                    {
                        "service": "aaradhya_bi",
                        "port": http_port,
                        "hostname": _mdns_hostname(),
                        "ips": _local_ipv4s(),
                    }
                ).encode("utf-8")
                sock.sendto(payload, addr)
            except Exception as exc:
                _LOGGER.warning("UDP discovery responder error: %s", exc)
                continue

    t = threading.Thread(target=_serve, name="aaradhya-udp-discovery", daemon=True)
    t.start()


async def api_mobile_ping(request: Request):
    return JSONResponse(
        {
            "ok": True,
            "service": "aaradhya_bi",
            "cloud_sync": is_cloud_sync_configured(),
            "hostname": _mdns_hostname(),
            "ips": _local_ipv4s(),
        },
        status_code=200,
    )


async def api_mobile_catalog(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        q = str(request.query_params.get("q", "") or "").strip()
        snapshot_key = request.query_params.get("snapshot_key") or None
        limit = int(request.query_params.get("limit", "100") or 100)
        paths = get_app_paths(ROOT_DIR)
        items = search_mobile_catalog(
            con,
            query=q,
            limit=max(1, min(limit, 500)),
            snapshot_key=snapshot_key,
            archive_dir=paths["archive_dir"],
        )
        return JSONResponse({"items": items, "count": len(items)}, status_code=200)
    finally:
        con.close()


async def api_mobile_attachment(request: Request):
    token = _extract_bearer(request)
    kind = str(request.path_params.get("kind", "")).strip().lower()
    try:
        rec_id = int(request.path_params.get("rec_id", "0"))
    except ValueError:
        return JSONResponse({"error": "Invalid attachment ID."}, status_code=400)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        if kind == "receipt":
            row = con.execute(
                "SELECT customer_code, attachment_rel_path FROM field_receipts WHERE receipt_id=?",
                (rec_id,),
            ).fetchone()
        elif kind == "claim":
            row = con.execute(
                "SELECT customer_code, attachment_rel_path FROM return_claims WHERE claim_id=?",
                (rec_id,),
            ).fetchone()
        else:
            return JSONResponse({"error": "Invalid attachment kind."}, status_code=400)
        if not row or not str(row[1] or "").strip():
            return JSONResponse({"error": "Attachment not found."}, status_code=404)
        if str(user.get("role", "")) == "Sales Representative":
            from core.mobile_sync import get_rep_assigned_customer_codes

            if str(row[0] or "").strip().upper() not in get_rep_assigned_customer_codes(con, user):
                return JSONResponse({"error": "Forbidden for this territory."}, status_code=403)
        fpath = get_app_paths(ROOT_DIR)["data_dir"] / str(row[1])
        if not fpath.exists() or not fpath.is_file():
            return JSONResponse({"error": "Attachment file missing on disk."}, status_code=404)
        mt = "image/png" if fpath.suffix.lower() == ".png" else "image/jpeg"
        return Response(content=fpath.read_bytes(), media_type=mt)
    finally:
        con.close()


async def api_mobile_mr_report_xlsx(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        if str(user.get("role", "")) != "MR":
            return JSONResponse({"error": "MR role required."}, status_code=403)
        month = (request.query_params.get("month") or "").strip() or None
        from core.auth import get_mr_assignments
        from core.database import load_snapshots
        from core.mr_intelligence import export_mr_stock_excel_bytes

        snaps = load_snapshots(con)
        if snaps.empty:
            return JSONResponse({"error": "No snapshot available."}, status_code=404)
        key = str(snaps.iloc[0]["snapshot_key"])
        paths = get_app_paths(ROOT_DIR)
        traits = get_mr_assignments(con, int(user["user_id"]))
        xlsx_bytes = export_mr_stock_excel_bytes(
            con,
            key,
            traits,
            month=month,
            archive_dir=paths["archive_dir"],
        )
        fname = f"mr_stock_report_{month or 'all'}.xlsx"
        return Response(
            content=xlsx_bytes,
            status_code=200,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    finally:
        con.close()


async def api_mobile_product_photo(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        pcode = str(request.path_params.get("product_code") or "").strip().upper()
        if not pcode:
            return JSONResponse({"error": "product_code is required."}, status_code=400)

        from core.inventory_intelligence import (
            delete_product_photo,
            get_product_photo,
            save_product_photo,
        )

        if request.method == "POST":
            role = str(user.get("role", "")).strip()
            if not role or role in {"MR", "Sales Representative", "Read-only"}:
                return JSONResponse({"error": "Your role is not permitted to upload product photos."}, status_code=403)
            ctype = str(request.headers.get("Content-Type", "")).split(";")[0].strip().lower()
            pname = str(request.headers.get("X-Product-Name", "")).strip()
            fname = str(request.headers.get("X-Filename", f"{pcode}.jpg")).strip() or f"{pcode}.jpg"
            raw_body = await request.body()
            if ctype == "application/json":
                import base64
                import urllib.request

                payload = json.loads(raw_body.decode("utf-8"))
                img_url = str(payload.get("image_url") or "").strip()
                if img_url:
                    if not img_url.lower().startswith(("http://", "https://")):
                        return JSONResponse({"error": "Invalid image_url."}, status_code=400)
                    req_u = urllib.request.Request(
                        img_url,
                        headers={"User-Agent": "Mozilla/5.0 (compatible; AaradhyaBI/1.0)"},
                    )
                    with urllib.request.urlopen(req_u, timeout=20) as r_u:
                        img_bytes = r_u.read(8 * 1024 * 1024)
                        u_ct = str(r_u.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                        ctype = u_ct if u_ct.startswith("image/") else "image/jpeg"
                else:
                    img_bytes = base64.b64decode(str(payload.get("image_base64") or ""))
                    ctype = str(payload.get("mime_type") or "image/jpeg").strip()
                pname = str(payload.get("product_name") or pname).strip()
                fname = str(payload.get("filename") or fname).strip()
            else:
                img_bytes = raw_body
                if not ctype.startswith("image/"):
                    ctype = "image/jpeg"

            if not img_bytes:
                return JSONResponse({"error": "Image body is empty."}, status_code=400)
            if not pname:
                row = con.execute(
                    "SELECT product_name FROM inventory_products WHERE UPPER(product_code)=? ORDER BY id DESC LIMIT 1",
                    (pcode,),
                ).fetchone()
                pname = str(row[0]) if row and row[0] else pcode
            res = save_product_photo(
                con,
                product_code=pcode,
                product_name=pname,
                filename=fname,
                mime_type=ctype,
                image_bytes=img_bytes,
                updated_by=str(user.get("username") or ""),
            )
            return JSONResponse({"ok": True, **res}, status_code=200)

        if request.method == "DELETE":
            role = str(user.get("role", "")).strip()
            if not role or role in {"MR", "Sales Representative", "Read-only"}:
                return JSONResponse({"error": "Your role is not permitted to remove product photos."}, status_code=403)
            deleted = delete_product_photo(con, pcode)
            return JSONResponse({"ok": True, "deleted": deleted}, status_code=200)

        photo = get_product_photo(con, pcode)
        if not photo:
            return JSONResponse({"error": "Photo not found."}, status_code=404)
        etag = f'W/"{photo["updated_at"]}"'
        inm = request.headers.get("If-None-Match", "").strip()
        if inm and inm == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "public, max-age=86400"})
        return Response(
            content=photo["image_blob"],
            status_code=200,
            media_type=photo["mime_type"],
            headers={"ETag": etag, "Cache-Control": "public, max-age=86400"},
        )
    finally:
        con.close()


async def api_mobile_search_product_images(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        q = str(request.query_params.get("q") or "").strip()
        if not q:
            return JSONResponse({"urls": []})
        import html as _html
        import re
        import urllib.parse
        import urllib.request

        q_expanded = re.sub(r"\bTAB\b", "tablet", q, flags=re.I)
        q_expanded = re.sub(r"\bCAP\b", "capsule", q_expanded, flags=re.I)
        q_expanded = re.sub(r"\bSYP\b", "syrup", q_expanded, flags=re.I)
        q_expanded = re.sub(r"\bSUSP\b", "suspension", q_expanded, flags=re.I)
        q_expanded = re.sub(r"\bINJ\b", "injection", q_expanded, flags=re.I)
        q_expanded = re.sub(r"\bOINT\b", "ointment", q_expanded, flags=re.I)
        search_q = f"{q_expanded} medicine"

        enc_q = urllib.parse.quote(search_q)
        req = urllib.request.Request(
            f"https://www.bing.com/images/search?q={enc_q}&form=HDRSC2",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
            },
        )
        raw_html = urllib.request.urlopen(req, timeout=12).read().decode("utf-8", "ignore")

        stop_tokens = {
            "TAB", "TABLET", "TABLETS", "CAP", "CAPSULE", "CAPSULES", "SYP", "SYRUP",
            "SUSP", "SUSPENSION", "INJ", "INJECTION", "OINT", "OINTMENT", "GEL",
            "DROP", "DROPS", "CREAM", "LOTION", "POWDER", "MEDICINE", "PHARMA",
        }
        brand_tokens = [
            w.upper()
            for w in re.findall(r"[A-Za-z]{3,}", q)
            if w.upper() not in stop_tokens
        ]
        bad_domains = (
            "unsplash.com", "pexels.com", "pixabay.com", "shutterstock.com",
            "dreamstime.com", "123rf.com", "istockphoto.com", "freepik.com",
            "pinimg.com", "wikimedia.org", "fandango.com",
        )

        seen: set[str] = set()
        out: list[str] = []
        for m_str in re.findall(r'class="iusc"[^>]*m="([^"]+)"', raw_html):
            try:
                obj = json.loads(_html.unescape(m_str))
            except Exception:
                continue
            u = str(obj.get("murl") or "").strip()
            if not u.startswith("http") or u in seen:
                continue
            u_low = u.lower()
            if any(bd in u_low for bd in bad_domains):
                continue
            haystack = f"{obj.get('t', '')} {obj.get('purl', '')} {u}".upper()
            if brand_tokens and not any(tok in haystack for tok in brand_tokens):
                continue
            seen.add(u)
            out.append(u)
            if len(out) >= 12:
                break
        return JSONResponse({"urls": out})
    except Exception as exc:
        return JSONResponse({"urls": [], "error": str(exc)})
    finally:
        con.close()


def _messaging_auth(request: Request, *, allow_rep: bool = False):
    token = _extract_bearer(request)
    if not token:
        return None, None, JSONResponse({"error": "Missing bearer token."}, status_code=401)
    con = _open_db()
    user = validate_mobile_token(con, token)
    if not user:
        con.close()
        return None, None, JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
    from core.auth import has_permission

    role = str(user.get("role") or "")
    if role == "Sales Representative":
        if not allow_rep:
            con.close()
            return None, None, JSONResponse({"error": "Messaging Hub management requires Admin/Manager role."}, status_code=403)
    elif not has_permission(role, "manage_field_visits"):
        con.close()
        return None, None, JSONResponse({"error": "Permission denied for Messaging Hub."}, status_code=403)
    return con, user, None


def _latest_snapshot_customers(con):
    from core.database import load_customers, load_snapshots

    snaps = load_snapshots(con)
    if snaps.empty:
        return "", None
    snap_key = str(snaps.iloc[0]["snapshot_key"])
    return snap_key, load_customers(con, snap_key)


def _df_records_clean(df) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    import math

    out: list[dict[str, Any]] = []
    for rec in df.to_dict(orient="records"):
        cleaned: dict[str, Any] = {}
        for k, v in rec.items():
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                cleaned[k] = 0
            elif hasattr(v, "item"):
                cleaned[k] = v.item()
            else:
                cleaned[k] = v
        out.append(cleaned)
    return out


async def api_mobile_messaging_overview(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=True)
    if err is not None:
        return err
    try:
        from core.messaging_engine import (
            CAMPAIGN_TYPES,
            SEGMENT_OPTIONS,
            build_rep_morning_digest,
            load_campaign_automation_rules,
            load_message_dispatch_log,
            load_message_templates,
            load_messaging_webhook_settings,
            waha_session_status,
        )

        role = str(user.get("role") or "")
        is_rep = role == "Sales Representative"
        wcfg = load_messaging_webhook_settings(con)
        gw_mode = str(wcfg.get("gateway_mode") or "waha")
        waha_status: dict[str, Any] = {"ok": False, "status": "UNKNOWN"}
        if gw_mode == "waha" and str(wcfg.get("waha_base_url") or "").strip():
            waha_status = waha_session_status(
                str(wcfg["waha_base_url"]),
                str(wcfg.get("waha_api_key") or ""),
                session=str(wcfg.get("waha_session") or "default"),
                timeout=4,
            )

        snap_key, cust_df = _latest_snapshot_customers(con)
        areas: list[str] = []
        segments: list[str] = []
        if cust_df is not None and not cust_df.empty:
            if "area" in cust_df.columns:
                areas = sorted([str(a) for a in cust_df["area"].dropna().unique().tolist() if str(a).strip()])
            if "segment" in cust_df.columns:
                segments = sorted([str(s) for s in cust_df["segment"].dropna().unique().tolist() if str(s).strip()])

        digest = build_rep_morning_digest(con, rep_name=str(user.get("display_name") or user.get("username") or "")) if is_rep else None
        templates = [] if is_rep else _df_records_clean(load_message_templates(con, active_only=False))
        rules = [] if is_rep else _df_records_clean(load_campaign_automation_rules(con, active_only=False))
        logs = _df_records_clean(load_message_dispatch_log(con, limit=80))

        return JSONResponse(
            {
                "is_rep": is_rep,
                "snapshot_key": snap_key,
                "campaign_types": list(CAMPAIGN_TYPES),
                "segment_options": list(SEGMENT_OPTIONS),
                "areas": areas,
                "segments": segments,
                "gateway": {
                    "gateway_mode": gw_mode,
                    "webhook_enabled": bool(wcfg.get("webhook_enabled")),
                    "waha_base_url": str(wcfg.get("waha_base_url") or ""),
                    "waha_session": str(wcfg.get("waha_session") or "default"),
                    "has_waha_key": bool(str(wcfg.get("waha_api_key") or "").strip()),
                    "has_aara_key": bool(str(wcfg.get("aarawacrm_api_key") or "").strip()),
                },
                "waha_status": waha_status,
                "templates": templates,
                "rules": rules,
                "logs": logs,
                "rep_digest": digest,
            }
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        con.close()


async def api_mobile_messaging_audience(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=True)
    if err is not None:
        return err
    try:
        from core.messaging_engine import build_campaign_audience

        body = await request.json()
        snap_key, cust_df = _latest_snapshot_customers(con)
        if not snap_key or cust_df is None or cust_df.empty:
            return JSONResponse({"snapshot_key": "", "total": 0, "with_phone": 0, "overdue_sum": 0.0, "items": []})

        if str(user.get("role") or "") == "Sales Representative" and "assigned_rep" in cust_df.columns:
            rep_names = {
                str(user.get("username") or "").strip().lower(),
                str(user.get("display_name") or "").strip().lower(),
            }
            cust_df = cust_df[cust_df["assigned_rep"].astype(str).str.strip().str.lower().isin(rep_names)]

        aud = build_campaign_audience(
            con,
            snap_key,
            cust_df,
            campaign_type=str(body.get("campaign_type") or "Payment Recovery"),
            segment_filter=body.get("segments") or None,
            area_filter=body.get("areas") or None,
            min_days_since=int(body.get("min_days_since") or 0),
            min_overdue=float(body.get("min_overdue") or 0.0),
            scheme_details=str(body.get("scheme_details") or ""),
            offer_skus=str(body.get("offer_skus") or ""),
            template_override=body.get("template_override") or None,
        )
        with_phone = int((aud["whatsapp_number"].astype(str).str.strip() != "").sum()) if not aud.empty else 0
        overdue_sum = float(aud["overdue_amount"].sum()) if not aud.empty else 0.0
        return JSONResponse(
            {
                "snapshot_key": snap_key,
                "total": int(len(aud)),
                "with_phone": with_phone,
                "overdue_sum": round(overdue_sum, 2),
                "items": _df_records_clean(aud.head(200)),
            }
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        con.close()


async def api_mobile_messaging_dispatch(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import (
            build_campaign_audience,
            dispatch_aarawacrm_batch,
            dispatch_waha_batch,
            dispatch_webhook_batch,
            load_messaging_webhook_settings,
        )

        body = await request.json()
        snap_key, cust_df = _latest_snapshot_customers(con)
        if not snap_key or cust_df is None or cust_df.empty:
            return JSONResponse({"error": "No snapshot data available."}, status_code=400)

        wcfg = load_messaging_webhook_settings(con)
        if not wcfg.get("webhook_enabled"):
            return JSONResponse({"error": "Automated WhatsApp dispatch is disabled in Gateway Settings."}, status_code=400)

        aud = build_campaign_audience(
            con,
            snap_key,
            cust_df,
            campaign_type=str(body.get("campaign_type") or "Payment Recovery"),
            segment_filter=body.get("segments") or None,
            area_filter=body.get("areas") or None,
            min_days_since=int(body.get("min_days_since") or 0),
            min_overdue=float(body.get("min_overdue") or 0.0),
            scheme_details=str(body.get("scheme_details") or ""),
            offer_skus=str(body.get("offer_skus") or ""),
            template_override=body.get("template_override") or None,
        )
        codes = [str(c).strip() for c in (body.get("customer_codes") or []) if str(c).strip()]
        if codes and not aud.empty:
            aud = aud[aud["customer_code"].astype(str).isin(codes)]
        if aud.empty:
            return JSONResponse({"sent": 0, "failed": 0, "skipped_no_phone": 0})

        capped = aud.head(100)
        actor = str(user.get("username") or "mobile_admin")
        gw_mode = str(wcfg.get("gateway_mode") or "waha")
        if gw_mode == "waha" and str(wcfg.get("waha_base_url") or "").strip():
            res = dispatch_waha_batch(
                con,
                capped,
                base_url=str(wcfg["waha_base_url"]),
                api_key=str(wcfg.get("waha_api_key") or ""),
                session=str(wcfg.get("waha_session") or "default"),
                default_country_code=str(wcfg.get("default_country_code") or "91"),
                channel="Mobile App WAHA",
                actor=actor,
                snapshot_key=snap_key,
            )
        elif gw_mode == "aarawacrm" and str(wcfg.get("aarawacrm_base_url") or "").strip():
            res = dispatch_aarawacrm_batch(
                con,
                capped,
                base_url=str(wcfg["aarawacrm_base_url"]),
                api_key=str(wcfg.get("aarawacrm_api_key") or ""),
                default_country_code=str(wcfg.get("default_country_code") or "91"),
                channel="Mobile App AaraWACRM",
                actor=actor,
                snapshot_key=snap_key,
            )
        elif str(wcfg.get("webhook_url") or "").strip():
            res = dispatch_webhook_batch(
                con,
                capped,
                webhook_url=str(wcfg["webhook_url"]),
                auth_token=str(wcfg.get("auth_token") or ""),
                channel="Mobile App Webhook",
                actor=actor,
                snapshot_key=snap_key,
            )
        else:
            return JSONResponse({"error": "No WhatsApp gateway URL is configured."}, status_code=400)
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse(res)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        con.close()


async def api_mobile_messaging_customer_phone(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=True)
    if err is not None:
        return err
    try:
        from core.messaging_engine import import_customer_whatsapp_numbers

        body = await request.json()
        ccode = str(body.get("customer_code") or "").strip()
        phone = str(body.get("whatsapp_number") or "").strip()
        if not ccode or not phone:
            return JSONResponse({"error": "customer_code and whatsapp_number are required."}, status_code=400)
        res = import_customer_whatsapp_numbers(
            con,
            [{"customer_code": ccode, "whatsapp_number": phone}],
            acting_user_id=int(user["user_id"]),
        )
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse({"ok": True, **res})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        con.close()


async def api_mobile_messaging_rule_upsert(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import upsert_campaign_automation_rule

        body = await request.json()
        rid = upsert_campaign_automation_rule(
            con,
            name=str(body.get("name") or "").strip(),
            campaign_type=str(body.get("campaign_type") or "Payment Recovery"),
            area_filter=body.get("area_filter") or "",
            segment_filter=body.get("segment_filter") or "",
            min_overdue=float(body.get("min_overdue") or 0.0),
            min_days_since=int(body.get("min_days_since") or 0),
            template_name=str(body.get("template_name") or ""),
            scheme_details=str(body.get("scheme_details") or ""),
            offer_skus=str(body.get("offer_skus") or ""),
            schedule_type=str(body.get("schedule_type") or "Daily"),
            run_day=str(body.get("run_day") or "ALL"),
            run_time=str(body.get("run_time") or "09:30"),
            delivery_mode=str(body.get("delivery_mode") or "Queue & Webhook If Enabled"),
            create_followup_task=bool(body.get("create_followup_task", True)),
            is_active=bool(body.get("is_active", True)),
            acting_user_id=int(user["user_id"]),
        )
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse({"ok": True, "rule_id": rid})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_messaging_rule_run(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import execute_campaign_automation_rule, load_campaign_automation_rules

        rule_id = int(request.path_params["rule_id"])
        snap_key, cust_df = _latest_snapshot_customers(con)
        if not snap_key or cust_df is None or cust_df.empty:
            return JSONResponse({"error": "No snapshot data available."}, status_code=400)
        rules_df = load_campaign_automation_rules(con, active_only=False)
        match = rules_df[rules_df["rule_id"] == rule_id]
        if match.empty:
            return JSONResponse({"error": "Rule not found."}, status_code=404)
        res = execute_campaign_automation_rule(
            con,
            snapshot_key=snap_key,
            cust_df=cust_df,
            rule=match.iloc[0].to_dict(),
            actor=str(user.get("username") or "mobile_admin"),
        )
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse({"ok": True, **res})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        con.close()


async def api_mobile_messaging_template_upsert(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import upsert_message_template

        body = await request.json()
        tid = upsert_message_template(
            con,
            name=str(body.get("name") or "").strip(),
            campaign_type=str(body.get("campaign_type") or "Offer Scheme"),
            target_segment=str(body.get("target_segment") or "ALL"),
            message_body=str(body.get("message_body") or ""),
            is_active=bool(body.get("is_active", True)),
            acting_user_id=int(user["user_id"]),
        )
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse({"ok": True, "template_id": tid})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_messaging_gateway_toggle(request: Request):
    con, user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import load_messaging_webhook_settings, save_messaging_webhook_settings

        body = await request.json()
        wcfg = load_messaging_webhook_settings(con)
        if "webhook_enabled" in body:
            wcfg["webhook_enabled"] = bool(body["webhook_enabled"])
        if "gateway_mode" in body and str(body["gateway_mode"]) in ("waha", "aarawacrm", "generic_webhook"):
            wcfg["gateway_mode"] = str(body["gateway_mode"])
        save_messaging_webhook_settings(con, wcfg, acting_user_id=int(user["user_id"]))
        trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
        return JSONResponse({"ok": True, "webhook_enabled": bool(wcfg["webhook_enabled"]), "gateway_mode": wcfg["gateway_mode"]})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        con.close()


async def api_mobile_messaging_waha_status(request: Request):
    con, _user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import load_messaging_webhook_settings, waha_session_status

        wcfg = load_messaging_webhook_settings(con)
        res = waha_session_status(
            str(wcfg.get("waha_base_url") or ""),
            str(wcfg.get("waha_api_key") or ""),
            session=str(wcfg.get("waha_session") or "default"),
        )
        return JSONResponse(res)
    finally:
        con.close()


async def api_mobile_messaging_waha_qr(request: Request):
    con, _user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        import base64 as _b64
        from core.messaging_engine import load_messaging_webhook_settings, waha_start_and_get_qr

        wcfg = load_messaging_webhook_settings(con)
        res = waha_start_and_get_qr(
            str(wcfg.get("waha_base_url") or ""),
            str(wcfg.get("waha_api_key") or ""),
            session=str(wcfg.get("waha_session") or "default"),
        )
        qr_bytes = res.pop("qr_png", None)
        res["qr_base64"] = _b64.b64encode(qr_bytes).decode("ascii") if qr_bytes else None
        return JSONResponse(res)
    finally:
        con.close()


async def api_mobile_messaging_waha_logout(request: Request):
    con, _user, err = _messaging_auth(request, allow_rep=False)
    if err is not None:
        return err
    try:
        from core.messaging_engine import load_messaging_webhook_settings, waha_logout_session

        wcfg = load_messaging_webhook_settings(con)
        res = waha_logout_session(
            str(wcfg.get("waha_base_url") or ""),
            str(wcfg.get("waha_api_key") or ""),
            session=str(wcfg.get("waha_session") or "default"),
        )
        return JSONResponse(res)
    finally:
        con.close()


async def api_customer_login(request: Request):
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    identifier = str(body.get("identifier") or body.get("customer_code") or body.get("phone") or "").strip()
    passcode = str(body.get("passcode") or body.get("password") or "").strip()
    if not identifier:
        return JSONResponse({"error": "Customer code or phone number is required."}, status_code=400)
    con = _open_db()
    try:
        res = authenticate_customer(con, identifier=identifier, passcode=passcode)
        if not res:
            return JSONResponse({"error": "Invalid customer code/phone or PIN."}, status_code=401)
        return JSONResponse(res, status_code=200)
    finally:
        con.close()


async def api_customer_dashboard(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        cust = validate_customer_token(con, token)
        if not cust:
            return JSONResponse({"error": "Unauthorized customer session."}, status_code=401)
        paths = get_app_paths(ROOT_DIR)
        cfg = load_config(ROOT_DIR / "config.yaml")
        payload = get_customer_dashboard_payload(
            con, customer=cust, archive_dir=paths["archive_dir"], cfg=cfg
        )
        return JSONResponse(payload, status_code=200)
    finally:
        con.close()


async def api_customer_catalog(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        cust = validate_customer_token(con, token)
        if not cust:
            return JSONResponse({"error": "Unauthorized customer session."}, status_code=401)
        q = str(request.query_params.get("q") or "").strip()
        category = str(request.query_params.get("category") or "All").strip()
        limit = int(request.query_params.get("limit", "120") or 120)
        paths = get_app_paths(ROOT_DIR)
        items = get_customer_catalog_payload(
            con, query=q, category=category, limit=max(1, min(limit, 300)), archive_dir=paths["archive_dir"]
        )
        return JSONResponse({"items": items, "count": len(items)}, status_code=200)
    finally:
        con.close()


async def api_customer_orders(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        cust = validate_customer_token(con, token)
        if not cust:
            return JSONResponse({"error": "Unauthorized customer session."}, status_code=401)
        if request.method == "POST":
            try:
                body: dict[str, Any] = await request.json()
            except Exception:
                return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
            items = body.get("items") or []
            delivery_mode = str(body.get("delivery_mode") or "Standard")
            payment_mode = str(body.get("payment_mode") or "Credit")
            try:
                order = place_customer_order(
                    con,
                    customer_code=cust["customer_code"],
                    customer_name=cust["customer_name"],
                    delivery_mode=delivery_mode,
                    payment_mode=payment_mode,
                    items=items,
                )
                trigger_cloud_sync_async(get_app_paths(ROOT_DIR)["db_path"])
                return JSONResponse({"order": order}, status_code=201)
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        orders = get_customer_orders_payload(con, customer_code=cust["customer_code"])
        return JSONResponse({"orders": orders}, status_code=200)
    finally:
        con.close()


async def api_customer_ledger(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        cust = validate_customer_token(con, token)
        if not cust:
            return JSONResponse({"error": "Unauthorized customer session."}, status_code=401)
        cfg = load_config(ROOT_DIR / "config.yaml")
        payload = get_customer_ledger_payload(con, customer_code=cust["customer_code"], cfg=cfg)
        return JSONResponse(payload, status_code=200)
    finally:
        con.close()


def build_mobile_routes() -> list[Route]:
    return [
        Route("/mobile", mobile_redirect, methods=["GET"]),
        Route("/mobile/", mobile_index, methods=["GET"]),
        Route("/mobile/index.html", mobile_index, methods=["GET"]),
        Route("/mobile/app.js", mobile_app_js, methods=["GET"]),
        Route("/mobile/sw.js", mobile_sw_js, methods=["GET"]),
        Route("/mobile/manifest.webmanifest", mobile_manifest, methods=["GET"]),
        Route("/mobile/icon-192.png", mobile_icon, methods=["GET"]),
        Route("/mobile/icon-512.png", mobile_icon, methods=["GET"]),
        Route("/mobile/download/apk", mobile_download_apk, methods=["GET"]),
        Route("/api/mobile/ping", api_mobile_ping, methods=["GET"]),
        Route("/api/mobile/login", api_mobile_login, methods=["POST"]),
        Route("/api/mobile/logout", api_mobile_logout, methods=["POST"]),
        Route("/api/mobile/forgot_password/request", api_mobile_forgot_request, methods=["POST"]),
        Route("/api/mobile/forgot_password/redeem", api_mobile_forgot_redeem, methods=["POST"]),
        Route("/api/mobile/otp/request", api_mobile_otp_request, methods=["POST"]),
        Route("/api/mobile/otp/verify", api_mobile_otp_verify, methods=["POST"]),
        Route("/api/mobile/bootstrap", api_mobile_bootstrap, methods=["GET"]),
        Route("/api/mobile/mr-report.xlsx", api_mobile_mr_report_xlsx, methods=["GET"]),
        Route("/api/mobile/product-photo/{product_code}", api_mobile_product_photo, methods=["GET", "POST", "DELETE"]),
        Route("/api/mobile/search-product-images", api_mobile_search_product_images, methods=["GET"]),
        Route("/api/mobile/catalog", api_mobile_catalog, methods=["GET"]),
        Route("/api/mobile/attachment/{kind}/{rec_id}", api_mobile_attachment, methods=["GET"]),
        Route("/api/mobile/ledger/{account_code}", api_mobile_ledger_detail, methods=["GET"]),
        Route("/api/mobile/sync", api_mobile_sync, methods=["POST"]),
        Route("/api/mobile/impersonate", api_mobile_impersonate, methods=["POST"]),
        Route("/api/mobile/stop_impersonate", api_mobile_stop_impersonate, methods=["POST"]),
        Route("/api/mobile/messaging/overview", api_mobile_messaging_overview, methods=["GET"]),
        Route("/api/mobile/messaging/audience", api_mobile_messaging_audience, methods=["POST"]),
        Route("/api/mobile/messaging/dispatch", api_mobile_messaging_dispatch, methods=["POST"]),
        Route("/api/mobile/messaging/customer-phone", api_mobile_messaging_customer_phone, methods=["POST"]),
        Route("/api/mobile/messaging/rules/upsert", api_mobile_messaging_rule_upsert, methods=["POST"]),
        Route("/api/mobile/messaging/rules/{rule_id:int}/run", api_mobile_messaging_rule_run, methods=["POST"]),
        Route("/api/mobile/messaging/templates/upsert", api_mobile_messaging_template_upsert, methods=["POST"]),
        Route("/api/mobile/messaging/gateway/toggle", api_mobile_messaging_gateway_toggle, methods=["POST"]),
        Route("/api/mobile/messaging/waha/status", api_mobile_messaging_waha_status, methods=["GET"]),
        Route("/api/mobile/messaging/waha/qr", api_mobile_messaging_waha_qr, methods=["POST"]),
        Route("/api/mobile/messaging/waha/logout", api_mobile_messaging_waha_logout, methods=["POST"]),
        Route("/api/customer/login", api_customer_login, methods=["POST"]),
        Route("/api/customer/dashboard", api_customer_dashboard, methods=["GET"]),
        Route("/api/customer/catalog", api_customer_catalog, methods=["GET"]),
        Route("/api/customer/orders", api_customer_orders, methods=["GET", "POST"]),
        Route("/api/customer/ledger", api_customer_ledger, methods=["GET"]),
    ]


_start_udp_discovery_responder()
if not os.environ.get("PYTEST_CURRENT_TEST"):
    atexit.register(sync_db_to_cloud, get_app_paths(ROOT_DIR)["db_path"])
    start_background_scheduler(ROOT_DIR, interval_seconds=60)
app = st.App(str(ROOT_DIR / "app.py"), routes=build_mobile_routes())
