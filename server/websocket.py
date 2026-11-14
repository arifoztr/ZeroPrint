"""WebSocket connection manager for the ZeroPrint kiosk dashboard."""

import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class KioskConnectionManager:
    """Manages active WebSocket connections for the print-shop kiosk dashboard."""

    def __init__(self) -> None:
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        """Accept an incoming WebSocket connection and register it in active connections."""
        await websocket.accept()
        if websocket not in self.active_connections:
            self.active_connections.append(websocket)
        logger.info(
            "Kiosk WebSocket connected. Total active connections: %d",
            len(self.active_connections),
        )

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove a WebSocket connection from active connections."""
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info(
                "Kiosk WebSocket disconnected. Total active connections: %d",
                len(self.active_connections),
            )

    async def broadcast_json(self, data: Any) -> None:
        """Broadcast JSON data to all active kiosk WebSocket connections.

        Any connections that fail during transmission are automatically cleaned up.
        """
        dead_connections: list[WebSocket] = []
        for connection in list(self.active_connections):
            try:
                await connection.send_json(data)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to send JSON to kiosk connection: %s", exc)
                dead_connections.append(connection)

        for connection in dead_connections:
            self.disconnect(connection)
