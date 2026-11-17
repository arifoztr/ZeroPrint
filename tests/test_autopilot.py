"""
Unit and API integration tests for ZeroPrint Auto-Pilot Mode and Batch Printing.

Covers:
- AutoPilotManager state transitions, duration clamping, expiration timer
- Synchronous and asynchronous process_job handling
- select_best_printer_for_job logic (color vs monochrome printer preference)
- REST API endpoints:
  - GET /api/kiosk/autopilot/status
  - POST /api/kiosk/autopilot/start
  - POST /api/kiosk/autopilot/stop
  - POST /api/kiosk/jobs/print-batch
  - Automatic printing on incoming uploads via POST /api/upload
"""

from __future__ import annotations

import hashlib
import io
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.autopilot import (
    DEFAULT_AUTOPILOT_MINUTES,
    MAX_AUTOPILOT_MINUTES,
    AutoPilotManager,
    select_best_printer_for_job,
)
from core.memory_store import EphemeralMemoryStore
from core.sanitizer import FileSanitizer
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from server.app import create_app
from server.state import AppState, reset_state, set_state
from server.websocket import KioskConnectionManager
from spooler.win_spooler import PrinterInfo


def _make_pdf(num_pages: int = 1) -> bytes:
    """Generate in-memory valid PDF bytes for testing."""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _solve_pow(challenge: str, difficulty: int = 4) -> str:
    """Solve proof of work nonce."""
    nonce = 0
    while True:
        candidate = str(nonce)
        digest = hashlib.sha256((challenge + candidate).encode("utf-8")).digest()
        count = 0
        for byte in digest:
            if byte == 0:
                count += 8
            else:
                count += 8 - byte.bit_length()
                break
        if count >= difficulty:
            return candidate
        nonce += 1


class MockSpooler:
    """Mock Windows Spooler recording print calls in-memory."""

    def __init__(self, printers: list[PrinterInfo] | None = None) -> None:
        self.printers = printers or [
            PrinterInfo(
                name="HP LaserJet Mono",
                is_default=True,
                status=0,
                is_ready=True,
            ),
            PrinterInfo(
                name="Canon Color Office",
                is_default=False,
                status=0,
                is_ready=True,
            ),
        ]
        self.printed_pdf_jobs: list[tuple[Any, ...]] = []
        self.printed_raw_jobs: list[tuple[Any, ...]] = []

    def list_printers(self) -> list[PrinterInfo]:
        return list(self.printers)

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        dpi: int = 200,
        duplex: bool = False,
        **kwargs: Any,
    ) -> None:
        self.printed_pdf_jobs.append(
            (printer_name, job_title, bytes(pdf_data), color, dpi, duplex)
        )

    def raw_print_bytes(
        self, printer_name: str, job_title: str, data: bytes | bytearray
    ) -> int:
        self.printed_raw_jobs.append((printer_name, job_title, bytes(data)))
        return len(self.printed_raw_jobs)


class TestAutoPilotUnit:
    """Unit tests for AutoPilotManager and printer selection logic."""

    def test_autopilot_defaults(self) -> None:
        mgr = AutoPilotManager()
        status = mgr.get_status()
        assert mgr.is_active is False
        assert status["is_active"] is False
        assert status["duration_minutes"] == 0
        assert status["remaining_seconds"] == 0
        assert status["auto_printed_count"] == 0
        assert status["expires_at"] is None

    def test_autopilot_start_and_stop(self) -> None:
        mock_now = 1000.0
        mgr = AutoPilotManager(clock=lambda: mock_now)

        started = mgr.start(duration_minutes=45)
        assert mgr.is_active is True
        assert started["is_active"] is True
        assert started["duration_minutes"] == 45
        assert started["remaining_seconds"] == 45 * 60
        assert started["expires_at"] == mock_now + (45 * 60)
        assert started["auto_printed_count"] == 0

        stopped = mgr.stop()
        assert mgr.is_active is False
        assert stopped["is_active"] is False
        assert stopped["remaining_seconds"] == 0
        assert stopped["expires_at"] is None

    def test_autopilot_duration_clamping(self) -> None:
        mgr = AutoPilotManager()
        # Clamp below 1 to 1
        s_low = mgr.start(duration_minutes=-10)
        assert s_low["duration_minutes"] == 1

        # Clamp above 720 to 720
        s_high = mgr.start(duration_minutes=9999)
        assert s_high["duration_minutes"] == MAX_AUTOPILOT_MINUTES

        # Default fallback on None/0
        s_default = mgr.start(duration_minutes=0)
        assert s_default["duration_minutes"] == DEFAULT_AUTOPILOT_MINUTES

    def test_autopilot_expiration_timer(self) -> None:
        current_time = 5000.0

        def get_time() -> float:
            return current_time

        mgr = AutoPilotManager(clock=get_time)
        mgr.start(duration_minutes=10)
        assert mgr.is_active is True
        assert mgr.get_status()["remaining_seconds"] == 600

        # Advance 5 minutes
        current_time += 300.0
        assert mgr.is_active is True
        assert mgr.get_status()["remaining_seconds"] == 300

        # Advance past expiration (10 min + 1 sec)
        current_time += 301.0
        assert mgr.is_active is False
        assert mgr.get_status()["remaining_seconds"] == 0
        assert mgr.get_status()["expires_at"] is None

    def test_has_handler(self) -> None:
        mgr = AutoPilotManager()
        assert mgr.has_handler() is False
        mgr.set_print_handler(lambda job_id: True)
        assert mgr.has_handler() is True

    def test_process_job_when_inactive(self) -> None:
        mgr = AutoPilotManager()
        handler = MagicMock()
        mgr.set_print_handler(handler)

        result = mgr.process_job("job-abc")
        assert result is False
        handler.assert_not_called()
        assert mgr.get_status()["auto_printed_count"] == 0

    def test_process_job_sync_handler(self) -> None:
        mgr = AutoPilotManager()
        mgr.start(duration_minutes=30)

        handler = MagicMock(return_value={"status": "printed"})
        mgr.set_print_handler(handler)

        result = mgr.process_job("job-xyz")
        assert result == {"status": "printed"}
        handler.assert_called_once_with("job-xyz")
        assert mgr.get_status()["auto_printed_count"] == 1

    @pytest.mark.anyio
    async def test_process_job_async_handler(self) -> None:
        mgr = AutoPilotManager()
        mgr.start(duration_minutes=30)

        async def mock_async_print(job_id: str) -> dict[str, str]:
            return {"status": "printed", "id": job_id}

        mgr.set_print_handler(mock_async_print)

        coro = mgr.process_job("job-async")
        result = await coro
        assert result == {"status": "printed", "id": "job-async"}
        assert mgr.get_status()["auto_printed_count"] == 1

    def test_process_job_sync_false_does_not_increment_count(self) -> None:
        mgr = AutoPilotManager()
        mgr.start(duration_minutes=30)
        mgr.set_print_handler(lambda job_id, **kw: False)

        result = mgr.process_job("job-fail-sync")
        assert result is False
        assert mgr.get_status()["auto_printed_count"] == 0

    @pytest.mark.anyio
    async def test_process_job_async_false_and_session_change_do_not_increment(
        self,
    ) -> None:
        now = [1000.0]
        mgr = AutoPilotManager(clock=lambda: now[0])
        mgr.start(duration_minutes=30)

        async def fail_async(job_id: str) -> bool:
            return False

        mgr.set_print_handler(fail_async)
        assert await mgr.process_job("job-fail-async") is False
        assert mgr.get_status()["auto_printed_count"] == 0

        # Session restarts while async print is in flight
        async def slow_ok(job_id: str) -> dict[str, str]:
            now[0] += 10.0
            mgr.start(duration_minutes=15)
            return {"status": "printed"}

        mgr.set_print_handler(slow_ok)
        res = await mgr.process_job("job-stale-session")
        assert res == {"status": "printed"}
        assert mgr.get_status()["auto_printed_count"] == 0

    def test_select_best_printer_for_job(self) -> None:
        spooler = MockSpooler()

        # 1. Explicit preferred printer
        pref = select_best_printer_for_job(spooler, preferred="HP LaserJet Mono")
        assert pref == "HP LaserJet Mono"

        # 2. Color job selects color printer
        color_target = select_best_printer_for_job(
            spooler, color=True, preferred="auto"
        )
        assert "Color" in color_target or "renkli" in color_target.lower()

        # 3. Monochrome job selects default ready printer
        mono_target = select_best_printer_for_job(
            spooler, color=False, preferred="auto"
        )
        assert mono_target == "HP LaserJet Mono"


class TestAutoPilotApiRoutes:
    """Integration tests for Auto-Pilot and batch print API endpoints."""

    def setup_method(self) -> None:
        reset_state()
        self.mock_spooler = MockSpooler()
        self.qr = QRTokenManager(secret=b"test-secret-key-32-bytes-long!!!", step=45)
        self.pow_mgr = ProofOfWork(difficulty_bits=4, ttl=120.0)
        self.quota = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=5)
        self.store = EphemeralMemoryStore()
        self.sanitizer = FileSanitizer()
        self.ws = KioskConnectionManager()

        self.state = AppState(
            qr_manager=self.qr,
            pow_manager=self.pow_mgr,
            quota_manager=self.quota,
            store=self.store,
            spooler=self.mock_spooler,  # type: ignore[arg-type]
            sanitizer=self.sanitizer,
            ws_manager=self.ws,
        )
        set_state(self.state)
        self.app = create_app(kiosk_manager=self.ws)
        self.client = TestClient(self.app)

    def test_get_autopilot_status_api(self) -> None:
        resp = self.client.get("/api/kiosk/autopilot/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_active"] is False
        assert data["duration_minutes"] == 0
        assert data["auto_printed_count"] == 0

    def test_start_and_stop_autopilot_api(self) -> None:
        resp_start = self.client.post(
            "/api/kiosk/autopilot/start",
            json={"duration_minutes": 30},
        )
        assert resp_start.status_code == 200
        start_data = resp_start.json()
        assert start_data["status"] == "started"
        assert start_data["is_active"] is True
        assert start_data["duration_minutes"] == 30
        assert start_data["remaining_seconds"] > 0

        # Check status reflects active
        resp_status = self.client.get("/api/kiosk/autopilot/status")
        assert resp_status.status_code == 200
        assert resp_status.json()["is_active"] is True

        # Stop autopilot
        resp_stop = self.client.post("/api/kiosk/autopilot/stop")
        assert resp_stop.status_code == 200
        stop_data = resp_stop.json()
        assert stop_data["status"] == "stopped"
        assert stop_data["is_active"] is False

    def test_autopilot_start_processes_existing_queue_jobs(self) -> None:
        pdf_bytes = _make_pdf(1)
        self.store.add_job(
            filename="doc1.pdf",
            data=pdf_bytes,
            copies=1,
            color=False,
            file_type="pdf",
        )
        self.store.add_job(
            filename="doc2.pdf",
            data=pdf_bytes,
            copies=1,
            color=True,
            file_type="pdf",
        )
        assert len(self.store.list_jobs()) == 2

        # Starting autopilot must immediately process both waiting jobs
        resp = self.client.post(
            "/api/kiosk/autopilot/start",
            json={"duration_minutes": 60},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_active"] is True
        assert data["auto_printed_count"] == 2

        # Queue must now be shredded and clean
        assert len(self.store.list_jobs()) == 0
        assert len(self.mock_spooler.printed_pdf_jobs) == 2

        # Color job should have used color printer
        printed_targets = [p[0] for p in self.mock_spooler.printed_pdf_jobs]
        assert "Canon Color Office" in printed_targets
        assert "HP LaserJet Mono" in printed_targets

    def test_autopilot_active_auto_prints_incoming_upload(self) -> None:
        # 1. Activate Auto-Pilot
        self.client.post("/api/kiosk/autopilot/start", json={"duration_minutes": 60})

        # 2. Upload document via mobile /api/upload
        token = self.qr.current_token()
        challenge_data = self.pow_mgr.generate_challenge()
        nonce = _solve_pow(challenge_data["challenge"], difficulty=4)
        pdf_bytes = _make_pdf(2)

        files = {"file": ("report.pdf", pdf_bytes, "application/pdf")}
        data = {
            "token": token,
            "pow_challenge": challenge_data["challenge"],
            "pow_nonce": nonce,
            "copies": "1",
            "color": "false",
        }

        resp = self.client.post("/api/upload", data=data, files=files)
        assert resp.status_code == 200

        # Since autopilot is active, job was immediately auto-printed and shredded from queue
        assert len(self.store.list_jobs()) == 0
        assert len(self.mock_spooler.printed_pdf_jobs) == 1
        assert self.state.autopilot.get_status()["auto_printed_count"] == 1

    def test_print_batch_next_and_all(self) -> None:
        pdf_bytes = _make_pdf(1)
        j1 = self.store.add_job(filename="a.pdf", data=pdf_bytes, file_type="pdf")
        self.store.add_job(filename="b.pdf", data=pdf_bytes, file_type="pdf")
        self.store.add_job(filename="c.pdf", data=pdf_bytes, file_type="pdf")

        assert len(self.store.list_jobs()) == 3

        # 1. Print next
        resp_next = self.client.post(
            "/api/kiosk/jobs/print-batch",
            json={"target": "next"},
        )
        assert resp_next.status_code == 200
        data_next = resp_next.json()
        assert data_next["printed_count"] == 1
        assert data_next["job_ids"] == [j1.job_id]
        assert len(self.store.list_jobs()) == 2

        # 2. Print all remaining
        resp_all = self.client.post(
            "/api/kiosk/jobs/print-batch",
            json={"target": "all"},
        )
        assert resp_all.status_code == 200
        data_all = resp_all.json()
        assert data_all["printed_count"] == 2
        assert len(self.store.list_jobs()) == 0

    def test_print_batch_by_tag_and_specific_ids(self) -> None:
        pdf_bytes = _make_pdf(1)
        j1 = self.store.add_job(filename="first.pdf", data=pdf_bytes, file_type="pdf")
        j2 = self.store.add_job(filename="second.pdf", data=pdf_bytes, file_type="pdf")

        # Print by tag (e.g. tag of j2)
        resp_tag = self.client.post(
            "/api/kiosk/jobs/print-batch",
            json={"target": j2.tag},
        )
        assert resp_tag.status_code == 200
        assert resp_tag.json()["printed_count"] == 1
        assert resp_tag.json()["job_ids"] == [j2.job_id]

        # j1 remains in queue
        assert len(self.store.list_jobs()) == 1

        # Print by explicit job_ids list
        resp_id = self.client.post(
            "/api/kiosk/jobs/print-batch",
            json={"job_ids": [j1.job_id]},
        )
        assert resp_id.status_code == 200
        assert resp_id.json()["printed_count"] == 1
        assert len(self.store.list_jobs()) == 0


class TestAuditEdgeCases:
    """Security, contract, and edge-case tests identified during QA audit."""

    def setup_method(self) -> None:
        reset_state()
        self.mock_spooler = MockSpooler()
        self.qr = QRTokenManager(secret=b"test-secret-key-32-bytes-long!!!", step=45)
        self.pow_mgr = ProofOfWork(difficulty_bits=4, ttl=120.0)
        self.quota = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=5)
        self.store = EphemeralMemoryStore()
        self.sanitizer = FileSanitizer()
        self.ws = KioskConnectionManager()

        self.state = AppState(
            qr_manager=self.qr,
            pow_manager=self.pow_mgr,
            quota_manager=self.quota,
            store=self.store,
            spooler=self.mock_spooler,  # type: ignore[arg-type]
            sanitizer=self.sanitizer,
            ws_manager=self.ws,
        )
        set_state(self.state)
        self.app = create_app(kiosk_manager=self.ws)
        self.client = TestClient(self.app)

    def teardown_method(self) -> None:
        reset_state()

    def test_print_batch_empty_queue_targets(self) -> None:
        """Calling print-batch on an empty queue gracefully returns printed_count=0."""
        for target in ("all", "next", "#99", "5"):
            resp = self.client.post(
                "/api/kiosk/jobs/print-batch", json={"target": target}
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "printed"
            assert data["printed_count"] == 0
            assert data["job_ids"] == []

    def test_print_batch_out_of_bounds_index(self) -> None:
        """Numeric index beyond queue size prints 0 jobs without error."""
        pdf_bytes = _make_pdf(1)
        j1 = self.store.add_job(filename="first.pdf", data=pdf_bytes, file_type="pdf")
        assert len(self.store.list_jobs()) == 1

        resp = self.client.post("/api/kiosk/jobs/print-batch", json={"target": "999"})
        assert resp.status_code == 200
        assert resp.json()["printed_count"] == 0
        assert len(self.store.list_jobs()) == 1

        self.store.shred_job(j1.job_id)

    def test_autopilot_idempotent_stop(self) -> None:
        """Stopping autopilot when inactive is a safe idempotent operation."""
        resp1 = self.client.post("/api/kiosk/autopilot/stop")
        assert resp1.status_code == 200
        assert resp1.json()["is_active"] is False

        resp2 = self.client.post("/api/kiosk/autopilot/stop")
        assert resp2.status_code == 200
        assert resp2.json()["is_active"] is False

    def test_autopilot_start_default_body(self) -> None:
        """Starting autopilot with empty JSON body defaults to 60 minutes."""
        resp = self.client.post("/api/kiosk/autopilot/start", json={})
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_active"] is True
        assert data["duration_minutes"] == 60
        assert data["remaining_seconds"] <= 3600

    def test_autopilot_clamped_extremes(self) -> None:
        """Negative and massive duration requests clamp between 1 and 720 minutes."""
        resp_low = self.client.post(
            "/api/kiosk/autopilot/start", json={"duration_minutes": -50}
        )
        assert resp_low.status_code == 200
        assert resp_low.json()["duration_minutes"] == 1

        resp_high = self.client.post(
            "/api/kiosk/autopilot/start", json={"duration_minutes": 99999}
        )
        assert resp_high.status_code == 200
        assert resp_high.json()["duration_minutes"] == 720

    def test_kiosk_html_contract_and_zero_emojis(self) -> None:
        """client/kiosk/index.html must invoke /api/kiosk/jobs/print-batch and have 0 emojis."""
        import unicodedata
        from pathlib import Path

        kiosk_path = (
            Path(__file__).resolve().parent.parent / "client" / "kiosk" / "index.html"
        )
        assert kiosk_path.exists(), "kiosk index.html must exist"
        html = kiosk_path.read_text(encoding="utf-8")
        js_path = kiosk_path.parent / "js" / "app.js"
        bundle = html + (
            "\n" + js_path.read_text(encoding="utf-8") if js_path.exists() else ""
        )

        assert "/api/kiosk/jobs/print-batch" in bundle
        assert "/api/kiosk/autopilot/start" in bundle
        assert "/api/kiosk/autopilot/stop" in bundle
        assert "/api/kiosk/autopilot/status" in bundle
        assert 'id="kiosk-autopilot-bar"' in html
        assert 'id="btn-autopilot-stop"' in html

        allowed_chars = {ord("💬"), ord("⚡"), ord("✨"), ord("🔍"), ord("📸")}
        for ch in bundle:
            cp = ord(ch)
            if cp in allowed_chars:
                continue
            assert not (
                (0x1F300 <= cp <= 0x1FAFF)
                or (0x1F600 <= cp <= 0x1F64F)
                or (0x1F680 <= cp <= 0x1F6FF)
                or (0x2600 <= cp <= 0x26FF)
                or (0x2700 <= cp <= 0x27BF)
            ), (
                f"Forbidden emoji character U+{cp:04X} ({unicodedata.name(ch, '')}) found in kiosk HTML"
            )
