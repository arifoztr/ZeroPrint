"""Kiosk QR pairing, tunnel config, and Auto-Pilot control routes."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from server.state import get_state

from .common import (
    AutopilotStartRequest,
    KioskConfigRequest,
    _routes_attr,
    execute_print_job,
    get_local_lan_ip,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/kiosk/tunnel")
async def get_kiosk_tunnel(response: Response) -> dict[str, Any]:
    """Lightweight tunnel status so the kiosk can refresh a stale QR quickly."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    state = _routes_attr("get_state", get_state)()
    return {"public_base_url": state.public_base_url}


@router.get("/kiosk/qr")
async def get_kiosk_qr(request: Request, response: Response) -> dict[str, Any]:
    """Generate dynamic QR token and base64 QR image for mobile pairing."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"

    state = _routes_attr("get_state", get_state)()
    token = state.qr_manager.current_token()
    remaining = state.qr_manager.seconds_remaining()

    lan_ip = _routes_attr("get_local_lan_ip", get_local_lan_ip)()
    parsed_base = request.base_url
    port = parsed_base.port or 8000
    station_url = f"http://{lan_ip}:{port}/station/"

    if state.public_base_url:
        mobile_url = f"{state.public_base_url.rstrip('/')}/mobile/?t={token}"
    else:
        if parsed_base.hostname in ("127.0.0.1", "localhost") and lan_ip != "127.0.0.1":
            parsed_base = parsed_base.replace(hostname=lan_ip)
        base_url = str(parsed_base).rstrip("/")
        mobile_url = f"{base_url}/mobile/?t={token}"

    qr_b64 = state.qr_manager.qr_png_base64(mobile_url)

    return {
        "token": token,
        "seconds_remaining": remaining,
        "qr_png_base64": qr_b64,
        "mobile_url": mobile_url,
        "lan_ip": lan_ip,
        "station_url": station_url,
        "public_base_url": state.public_base_url,
        "station_theme": state.station_theme,
    }


@router.get("/kiosk/config")
async def get_kiosk_config(response: Response) -> dict[str, Any]:
    """Return current kiosk configuration including public URL and station theme."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    state = _routes_attr("get_state", get_state)()
    return {
        "public_base_url": state.public_base_url,
        "station_theme": state.station_theme,
    }


@router.post("/kiosk/config")
async def update_kiosk_config(body: KioskConfigRequest) -> dict[str, Any]:
    """Configure or clear the public/tunnel base URL and station theme."""
    state = _routes_attr("get_state", get_state)()
    if body.public_base_url is not None:
        raw_url = body.public_base_url.strip()
        if raw_url:
            if not raw_url.startswith(("http://", "https://")):
                raise HTTPException(
                    status_code=400,
                    detail="public_base_url must start with http:// or https://",
                )
            state.public_base_url = raw_url.rstrip("/")
        else:
            state.public_base_url = None

    if body.station_theme is not None:
        state.station_theme = body.station_theme
        try:
            await state.station_ws_manager.broadcast_json(
                {
                    "event": "station_theme_changed",
                    "theme": state.station_theme,
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to broadcast station_theme_changed: %s", exc)

    return {
        "status": "ok",
        "public_base_url": state.public_base_url,
        "station_theme": state.station_theme,
    }


@router.get("/kiosk/autopilot/status")
async def get_autopilot_status_route() -> dict[str, Any]:
    """Return the current active status and remaining duration of Auto-Pilot mode."""
    state = _routes_attr("get_state", get_state)()
    return state.autopilot.get_status()


@router.post("/kiosk/autopilot/start")
async def start_autopilot_route(
    body: AutopilotStartRequest | None = None,
) -> dict[str, Any]:
    """Start Auto-Pilot mode for the specified duration and auto-print any waiting jobs."""
    state = _routes_attr("get_state", get_state)()
    req = body or AutopilotStartRequest()
    state.autopilot.start(duration_minutes=req.duration_minutes)

    exec_fn = _routes_attr("execute_print_job", execute_print_job)
    # Register default print handler if not yet set
    state.autopilot.set_print_handler(
        lambda jid: exec_fn(jid, printer="auto", is_autopilot=True)
    )

    # Process all existing jobs currently queued
    queued_jobs = list(state.store.list_jobs())
    for j in queued_jobs:
        try:
            res = state.autopilot.process_job(j.job_id)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Autopilot failed to process existing job %s: %s", j.job_id, exc
            )

    updated_status = state.autopilot.get_status()
    await state.ws_manager.broadcast_json(
        {
            "event": "autopilot_status",
            **updated_status,
        }
    )
    return {"status": "started", **updated_status}


@router.post("/kiosk/autopilot/stop")
async def stop_autopilot_route() -> dict[str, Any]:
    """Stop Auto-Pilot mode immediately."""
    state = _routes_attr("get_state", get_state)()
    status = state.autopilot.stop()
    await state.ws_manager.broadcast_json(
        {
            "event": "autopilot_status",
            **status,
        }
    )
    return {"status": "stopped", **status}
