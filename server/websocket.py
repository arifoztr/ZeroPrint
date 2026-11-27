"""WebSocket connection managers for the ZeroPrint kiosk dashboard and customers."""

from __future__ import annotations

import asyncio
import logging
import weakref
from typing import Any

from fastapi import WebSocket

from core.status_tracker import CustomerStatusTracker

logger = logging.getLogger(__name__)


def _snapshot_signature(snapshot: dict[str, Any]) -> tuple[str, int, int, int]:
    """Extract the state signature used to suppress redundant customer WS pushes."""
    return (
        str(snapshot.get("status", "")),
        int(snapshot.get("ahead_count", 0)),
        int(snapshot.get("printed_files", 0)),
        int(snapshot.get("total_files", 0)),
    )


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


class CustomerStatusWSManager:
    """Manages per-token customer WebSocket subscriptions with connection caps and diffing."""

    MAX_CONNECTIONS_PER_TOKEN = 3

    def __init__(self) -> None:
        self._connections: dict[str, list[WebSocket]] = {}
        self._last_signatures: dict[str, tuple[str, int, int, int]] = {}
        self._notify_locks: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Lock
        ] = weakref.WeakKeyDictionary()

    def _get_notify_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._notify_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._notify_locks[loop] = lock
        return lock

    def active_count(self, token: str) -> int:
        """Return number of currently active sockets for `token`."""
        return len(self._connections.get(token, ()))

    async def connect(
        self,
        token: str,
        websocket: WebSocket,
        *,
        max_per_token: int = MAX_CONNECTIONS_PER_TOKEN,
    ) -> bool:
        """Accept and register a customer WebSocket unless `max_per_token` is reached."""
        conns = self._connections.get(token)
        if conns is not None and len(conns) >= max_per_token:
            return False

        await websocket.accept()
        bucket = self._connections.setdefault(token, [])
        if websocket not in bucket:
            bucket.append(websocket)
        return True

    def disconnect(self, token: str, websocket: WebSocket) -> None:
        """Remove a customer WebSocket connection and prune empty token state."""
        bucket = self._connections.get(token)
        if bucket is not None and websocket in bucket:
            bucket.remove(websocket)
        if not bucket:
            self._connections.pop(token, None)
            self._last_signatures.pop(token, None)

    def record_pushed_snapshot(self, token: str, snapshot: dict[str, Any]) -> None:
        """Record the last snapshot signature pushed to `token`."""
        if token in self._connections:
            self._last_signatures[token] = _snapshot_signature(snapshot)

    async def notify_subscribers(
        self,
        tracker: CustomerStatusTracker,
        memory_store: Any,
    ) -> None:
        """Recompute snapshots for connected tokens and push only changed ones."""
        if not self._connections:
            return

        async with self._get_notify_lock():
            for token in list(self._connections.keys()):
                sockets = list(self._connections.get(token, ()))
                if not sockets:
                    self._connections.pop(token, None)
                    self._last_signatures.pop(token, None)
                    continue

                snapshot = tracker.get_snapshot(token, memory_store)
                if snapshot is None:
                    for ws in sockets:
                        try:
                            await ws.close(code=1008)
                        except Exception as exc:  # noqa: BLE001
                            logger.debug(
                                "Failed to close expired customer WebSocket: %s", exc
                            )
                        self.disconnect(token, ws)
                    continue

                sig = _snapshot_signature(snapshot)
                if sig == self._last_signatures.get(token):
                    continue

                self._last_signatures[token] = sig
                dead: list[WebSocket] = []
                for ws in sockets:
                    try:
                        await ws.send_json(snapshot)
                    except Exception:  # noqa: BLE001
                        dead.append(ws)
                for ws in dead:
                    self.disconnect(token, ws)
