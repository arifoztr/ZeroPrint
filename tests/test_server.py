"""Unit and integration tests for ZeroPrint FastAPI server."""

import asyncio
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient

from server.app import app, create_app
from server.websocket import KioskConnectionManager


def test_health_endpoint() -> None:
    """Test GET /api/health returns 200 and expected zero-trace metadata."""
    client = TestClient(create_app())
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "ZeroPrint",
        "mode": "zero-trace",
    }


def test_status_endpoint() -> None:
    """Test GET /api/status returns 200 and initial queue metadata."""
    client = TestClient(create_app())
    response = client.get("/api/status")

    assert response.status_code == 200
    assert response.json() == {
        "active_jobs": 0,
        "ttl_seconds": 180,
    }


def test_websocket_kiosk_connection() -> None:
    """Test WebSocket /ws/kiosk connects and cleans up upon disconnection."""
    test_app = create_app()
    client = TestClient(test_app)

    manager: KioskConnectionManager = test_app.state.kiosk_manager
    assert len(manager.active_connections) == 0

    with client.websocket_connect("/ws/kiosk") as ws:
        assert len(manager.active_connections) == 1
        ws.send_text("ping")

    assert len(manager.active_connections) == 0


def test_websocket_kiosk_broadcast_handling() -> None:
    """Test WebSocket /ws/kiosk message broadcasting to multiple connected clients."""
    test_app = create_app()
    client = TestClient(test_app)

    manager: KioskConnectionManager = test_app.state.kiosk_manager

    with client.websocket_connect("/ws/kiosk") as ws1, client.websocket_connect("/ws/kiosk") as ws2:
        assert len(manager.active_connections) == 2

        payload = {"event": "job_spooled", "job_id": "job-123"}
        ws1.send_json(payload)

        msg1 = ws1.receive_json()
        msg2 = ws2.receive_json()

        assert msg1 == payload
        assert msg2 == payload

    assert len(manager.active_connections) == 0


def test_kiosk_connection_manager_prunes_dead_connections() -> None:
    """Test KioskConnectionManager prunes connections that fail during broadcast."""
    manager = KioskConnectionManager()

    live_ws = AsyncMock()
    dead_ws = AsyncMock()
    dead_ws.send_json.side_effect = RuntimeError("Broken pipe")

    async def run_test() -> None:
        await manager.connect(live_ws)
        await manager.connect(dead_ws)
        assert len(manager.active_connections) == 2

        await manager.broadcast_json({"test": "data"})
        assert len(manager.active_connections) == 1
        assert manager.active_connections[0] is live_ws

    asyncio.run(run_test())
