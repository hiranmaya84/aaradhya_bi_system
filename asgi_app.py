"""Unified ASGI entrypoint combining Aaradhya BI Streamlit app with offline-first Mobile Companion routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from core.config import load_config
from core.database import get_app_paths, init_db
from core.mobile_sync import (
    build_mobile_bootstrap_payload,
    issue_mobile_impersonation_token,
    issue_mobile_session_token,
    process_mobile_sync_batch,
    revoke_mobile_token,
    stop_mobile_impersonation_token,
    validate_mobile_token,
)

ROOT_DIR = Path(__file__).resolve().parent
PWA_DIR = ROOT_DIR / "mobile_pwa"


def _open_db():
    paths = get_app_paths(ROOT_DIR)
    return init_db(
        paths["db_path"],
        data_dir=paths["data_dir"],
        archive_dir=paths["archive_dir"],
        backup_dir=paths["backup_dir"],
    )


def _extract_bearer(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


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


async def mobile_download_apk(request: Request):
    apk_path = ROOT_DIR / "dist" / "AaradhyaFieldCompanion-v2.1.0.apk"
    if not apk_path.exists():
        return JSONResponse(
            {"error": "Android APK has not been built yet. Run python scripts/build_apk.py."},
            status_code=404,
        )
    return Response(
        content=apk_path.read_bytes(),
        media_type="application/vnd.android.package-archive",
        headers={
            "Content-Disposition": 'attachment; filename="AaradhyaFieldCompanion-v2.1.0.apk"',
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


async def api_mobile_bootstrap(request: Request):
    token = _extract_bearer(request)
    con = _open_db()
    try:
        user = validate_mobile_token(con, token)
        if not user:
            return JSONResponse({"error": "Unauthorized or expired session token."}, status_code=401)
        snapshot_key = request.query_params.get("snapshot_key") or None
        cfg = load_config(ROOT_DIR / "config.yaml")
        payload = build_mobile_bootstrap_payload(con, user=user, snapshot_key=snapshot_key, cfg=cfg)
        return JSONResponse(payload, status_code=200)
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


def build_mobile_routes() -> list[Route]:
    return [
        Route("/mobile", mobile_redirect, methods=["GET"]),
        Route("/mobile/", mobile_index, methods=["GET"]),
        Route("/mobile/index.html", mobile_index, methods=["GET"]),
        Route("/mobile/app.js", mobile_app_js, methods=["GET"]),
        Route("/mobile/sw.js", mobile_sw_js, methods=["GET"]),
        Route("/mobile/manifest.webmanifest", mobile_manifest, methods=["GET"]),
        Route("/mobile/download/apk", mobile_download_apk, methods=["GET"]),
        Route("/api/mobile/login", api_mobile_login, methods=["POST"]),
        Route("/api/mobile/logout", api_mobile_logout, methods=["POST"]),
        Route("/api/mobile/bootstrap", api_mobile_bootstrap, methods=["GET"]),
        Route("/api/mobile/sync", api_mobile_sync, methods=["POST"]),
        Route("/api/mobile/impersonate", api_mobile_impersonate, methods=["POST"]),
        Route("/api/mobile/stop_impersonate", api_mobile_stop_impersonate, methods=["POST"]),
    ]


app = st.App(str(ROOT_DIR / "app.py"), routes=build_mobile_routes())
