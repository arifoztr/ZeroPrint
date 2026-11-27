"""FastAPI application factory and module-level instance for ZeroPrint."""

from __future__ import annotations

import asyncio
import logging
import posixpath
import re
import sys
import urllib.parse
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from .routers.common import is_tunnel_request
from .routes import router
from .state import get_state
from .tunnel import TunnelManager
from .websocket import KioskConnectionManager

logger = logging.getLogger(__name__)


def get_resource_base_dir() -> Path:
    """Resolve base directory for static resources (supports PyInstaller sys._MEIPASS)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


CLIENT_DIR: Path = get_resource_base_dir() / "client"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Background lifecycle manager running periodic TTL cleanup every 10 seconds."""
    stop_event = asyncio.Event()

    async def periodic_cleanup() -> None:
        while not stop_event.is_set():
            try:
                # Wait 10 seconds or until stop signal is received
                await asyncio.wait_for(stop_event.wait(), timeout=10.0)
                break
            except TimeoutError:
                pass
            except asyncio.CancelledError:
                break

            try:
                state = get_state()
                expired_count = state.cleanup_expired(ttl_seconds=180.0)
                if expired_count > 0:
                    await state.notify_customer_status_subscribers()
            except Exception as exc:  # noqa: BLE001
                logger.error("Periodic TTL cleanup failed: %s", exc)

    cleanup_task = asyncio.create_task(periodic_cleanup())
    tunnel_mgr = TunnelManager(port=8000)
    tunnel_mgr.start(state=get_state())
    app.state.tunnel_manager = tunnel_mgr

    try:
        yield
    finally:
        tunnel_mgr.stop(state=get_state())
        stop_event.set()
        cleanup_task.cancel()
        try:
            await cleanup_task
        except (TimeoutError, asyncio.CancelledError):
            pass


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _is_loopback_client(request_or_ws: Request | WebSocket) -> bool:
    """Return True if the direct TCP peer is a local loopback host."""
    client = getattr(request_or_ws, "client", None)
    raw_host = getattr(client, "host", None) if client is not None else None
    host = (raw_host or "").strip().lower()
    if not host:
        return True
    return host in _LOOPBACK_HOSTS


def _normalize_tunnel_path(raw_path: str) -> str:
    """Decode, collapse slashes, and normalize a URL path for tunnel ACL checks."""
    decoded = urllib.parse.unquote(raw_path or "/").replace("\\", "/")
    collapsed = re.sub(r"/+", "/", decoded)
    if not collapsed.startswith("/"):
        collapsed = f"/{collapsed}"
    return posixpath.normpath(collapsed).lower()


def _is_restricted_tunnel_path(
    candidate: str, method: str, allow_public_kiosk_get: bool
) -> bool:
    """Return True if a lowercase URL path is a restricted kiosk/admin endpoint."""
    is_kiosk_page = candidate in ("/", "/kiosk") or candidate.startswith(
        ("/kiosk/", "/client/kiosk")
    )
    is_kiosk_api = (
        candidate in ("/api/jobs", "/api/bundles", "/api/kiosk")
        or candidate.startswith(("/api/jobs/", "/api/bundles/"))
        or (
            candidate.startswith("/api/kiosk/")
            and not (
                allow_public_kiosk_get
                and method == "GET"
                and candidate in ("/api/kiosk/qr", "/api/kiosk/config")
            )
        )
    )
    return is_kiosk_page or is_kiosk_api


def _is_restricted_tunnel_only_path(candidate: str) -> bool:
    """Return True if a lowercase URL path is restricted over Cloudflare Tunnel."""
    return candidate in ("/station", "/api/printers") or candidate.startswith(
        ("/station/", "/client/station", "/api/printers/")
    )


def create_app(kiosk_manager: KioskConnectionManager | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    app = FastAPI(
        title="ZeroPrint",
        description="Zero-trace local ephemeral print server",
        version="0.1.0",
        lifespan=lifespan,
    )

    state = get_state()
    if kiosk_manager is not None:
        state.ws_manager = kiosk_manager
    else:
        kiosk_manager = state.ws_manager

    app.state.kiosk_manager = kiosk_manager
    app.state.app_state = state

    # Mount REST API endpoints
    app.include_router(router)

    @app.middleware("http")
    async def _restrict_kiosk_over_tunnel(request: Request, call_next):
        is_tunnel = is_tunnel_request(request)
        is_non_loopback = not _is_loopback_client(request)
        if is_tunnel or is_non_loopback:
            raw_path = request.url.path or "/"
            raw_lower = raw_path.lower()
            norm_path = _normalize_tunnel_path(raw_path)
            method = request.method.upper()
            allow_public_kiosk_get = (
                raw_path == "/api/kiosk/qr" and norm_path == "/api/kiosk/qr"
            ) or (raw_path == "/api/kiosk/config" and norm_path == "/api/kiosk/config")
            restricted_kiosk = _is_restricted_tunnel_path(
                norm_path, method, allow_public_kiosk_get
            ) or _is_restricted_tunnel_path(raw_lower, method, allow_public_kiosk_get)
            restricted_tunnel_only = is_tunnel and (
                _is_restricted_tunnel_only_path(norm_path)
                or _is_restricted_tunnel_only_path(raw_lower)
            )
            if restricted_kiosk or restricted_tunnel_only:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Kiosk endpoints are restricted to local LAN."},
                )
        return await call_next(request)

    # Mount static client files if directory exists
    from fastapi.responses import FileResponse, RedirectResponse, Response
    from fastapi.staticfiles import StaticFiles

    if "server.main" in sys.modules:
        base_dir = sys.modules["server.main"].get_resource_base_dir()
    else:
        base_dir = get_resource_base_dir()
    client_dir = base_dir / "client"

    if client_dir.exists():

        @app.middleware("http")
        async def _no_cache_client_assets(request: Request, call_next):
            response = await call_next(request)
            if request.url.path.startswith("/client/"):
                response.headers["Cache-Control"] = (
                    "no-cache, no-store, must-revalidate"
                )
                response.headers["Pragma"] = "no-cache"
            return response

        app.mount(
            "/client", StaticFiles(directory=str(client_dir), html=True), name="client"
        )

        @app.get("/favicon.ico", include_in_schema=False)
        async def favicon():
            ico_path = client_dir / "assets" / "zeroprint.ico"
            if ico_path.is_file():
                return FileResponse(str(ico_path), media_type="image/x-icon")
            return Response(status_code=204)

        @app.get("/", include_in_schema=False)
        async def root_redirect():
            return RedirectResponse(url="/client/kiosk/index.html")

        @app.get("/kiosk", include_in_schema=False)
        @app.get("/kiosk/", include_in_schema=False)
        async def kiosk_redirect():
            return RedirectResponse(url="/client/kiosk/index.html")

        @app.get("/mobile", include_in_schema=False)
        @app.get("/mobile/", include_in_schema=False)
        async def mobile_redirect(request: Request):
            query = request.url.query
            url = (
                f"/client/mobile/index.html?{query}"
                if query
                else "/client/mobile/index.html"
            )
            return RedirectResponse(url=url)

        @app.get("/station", include_in_schema=False)
        @app.get("/station/", include_in_schema=False)
        async def station_redirect(request: Request):
            query = request.url.query
            url = (
                f"/client/station/index.html?{query}"
                if query
                else "/client/station/index.html"
            )
            return RedirectResponse(url=url)

    # Expose WebSocket route for print-shop kiosk dashboard
    @app.websocket("/ws/kiosk")
    async def websocket_kiosk(websocket: WebSocket) -> None:
        if is_tunnel_request(websocket) or not _is_loopback_client(websocket):
            await websocket.close(code=1008)
            return
        manager = get_state().ws_manager
        await manager.connect(websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Kiosk WebSocket error: %s", exc)
            manager.disconnect(websocket)

    @app.websocket("/ws/station")
    async def websocket_station(websocket: WebSocket) -> None:
        if is_tunnel_request(websocket):
            await websocket.close(code=1008)
            return
        manager = get_state().station_ws_manager
        await manager.connect(websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Station WebSocket error: %s", exc)
            manager.disconnect(websocket)

    @app.websocket("/ws/job-status")
    async def websocket_job_status(
        websocket: WebSocket, token: str = Query(default="")
    ) -> None:
        clean_token = (token or "").strip()
        if len(clean_token) < 16 or len(clean_token) > 128:
            await websocket.close(code=1008)
            return
        state = get_state()
        snapshot = state.customer_status_tracker.get_snapshot(clean_token, state.store)
        if snapshot is None:
            await websocket.close(code=1008)
            return
        manager = state.customer_ws_manager
        accepted = await manager.connect(clean_token, websocket, max_per_token=3)
        if not accepted:
            await websocket.close(code=1008)
            return
        try:
            await websocket.send_json(snapshot)
            manager.record_pushed_snapshot(clean_token, snapshot)
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.debug("Customer status WebSocket error: %s", exc)
        finally:
            manager.disconnect(clean_token, websocket)

    return app


app = create_app()
kiosk_manager = app.state.kiosk_manager
