"""FastAPI application factory and module-level instance for ZeroPrint."""

import json
from typing import Optional
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from .routes import router
from .websocket import KioskConnectionManager


def create_app(kiosk_manager: Optional[KioskConnectionManager] = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    app = FastAPI(
        title="ZeroPrint",
        description="Zero-trace local ephemeral print server",
        version="0.1.0",
    )

    manager = kiosk_manager if kiosk_manager is not None else KioskConnectionManager()
    app.state.kiosk_manager = manager

    # Mount REST API endpoints
    app.include_router(router)

    # Expose WebSocket route for print-shop kiosk dashboard
    @app.websocket("/ws/kiosk")
    async def websocket_kiosk(websocket: WebSocket) -> None:
        await manager.connect(websocket)
        try:
            while True:
                message = await websocket.receive_text()
                try:
                    payload = json.loads(message)
                except (json.JSONDecodeError, TypeError):
                    payload = {"message": message}
                await manager.broadcast_json(payload)
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception:
            manager.disconnect(websocket)

    return app


app = create_app()
kiosk_manager = app.state.kiosk_manager
