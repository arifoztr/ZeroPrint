"""Unit and integration tests for ZeroPrint FastAPI server."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import time
from typing import Any
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.accounting import AccountingStore
from core.memory_store import EphemeralMemoryStore
from core.sanitizer import FileSanitizer
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from server.app import create_app
from server.state import AppState, get_state, reset_state, set_state
from server.websocket import KioskConnectionManager
from spooler.win_spooler import PrinterInfo

# ============================================================================
# Test Doubles and Helpers
# ============================================================================


class MockSpooler:
    """Mock WindowsSpooler for testing print job dispatch and error handling."""

    def __init__(
        self,
        should_fail: bool = False,
        printers: list[PrinterInfo] | None = None,
    ) -> None:
        self.should_fail = should_fail
        self.printers = (
            printers
            if printers is not None
            else [
                PrinterInfo(name="DeskJet", is_default=True, status=0, is_ready=True),
                PrinterInfo(name="LaserJet", is_default=False, status=0, is_ready=True),
            ]
        )
        self.printed_jobs: list[tuple[str, str, bytes]] = []
        self.printed_pdf_jobs: list[tuple[str, str, bytes, bool, int, bool]] = []

    def list_printers(self) -> list[PrinterInfo]:
        return list(self.printers)

    def select_idle_printer(self, preferred: str | None = None) -> str | None:
        from spooler.win_spooler import select_idle_printer_from_list

        pref = (preferred or "").strip()
        if pref and pref.lower() not in ("auto", "otomatik"):
            return pref
        return select_idle_printer_from_list(self.list_printers(), pref)

    def raw_print_bytes(
        self, printer_name: str, job_title: str, data: bytes | bytearray
    ) -> int:
        if self.should_fail:
            raise RuntimeError("Spooler pipe write error")
        self.printed_jobs.append((printer_name, job_title, bytes(data)))
        return len(self.printed_jobs)

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        dpi: int = 200,
        duplex: bool = False,
        paper_size: str = "A4",
        orientation: str = "auto",
        **kwargs: Any,
    ) -> None:
        if self.should_fail:
            raise RuntimeError("Spooler GDI print error")
        self.printed_pdf_jobs.append(
            (printer_name, job_title, bytes(pdf_data), color, dpi, duplex)
        )


def solve_pow(challenge: str, difficulty: int = 4) -> str:
    """Compute a valid nonce for the given challenge at the target difficulty."""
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


def create_valid_pdf_bytes(num_pages: int = 1) -> bytes:
    """Generate minimal valid PDF binary payload strictly in memory."""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def make_test_environment(
    difficulty_bits: int = 4,
    spooler_fail: bool = False,
    printers: list[PrinterInfo] | None = None,
) -> tuple[TestClient, AppState, MockSpooler]:
    """Assemble a fresh isolated AppState container and TestClient."""
    qr = QRTokenManager(secret=b"test-secret-key-32-bytes-long!!!", step=45)
    pow_mgr = ProofOfWork(difficulty_bits=difficulty_bits, ttl=120.0)
    quota = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=1)
    store = EphemeralMemoryStore()
    spooler = MockSpooler(should_fail=spooler_fail, printers=printers)
    sanitizer = FileSanitizer()
    ws = KioskConnectionManager()

    state = AppState(
        qr_manager=qr,
        pow_manager=pow_mgr,
        quota_manager=quota,
        store=store,
        spooler=spooler,  # type: ignore[arg-type]
        sanitizer=sanitizer,
        ws_manager=ws,
        accounting=AccountingStore(),
    )
    set_state(state)
    app = create_app(kiosk_manager=ws)
    client = TestClient(app)
    return client, state, spooler


def _fetch_frontend_bundle(client: TestClient, role: str) -> tuple[str, str]:
    """Fetch `<role>/index.html` and `<role>/js/app.js`, returning `(html, html + js)`."""
    res_html = client.get(f"/client/{role}/index.html")
    assert res_html.status_code == 200
    res_js = client.get(f"/client/{role}/js/app.js")
    assert res_js.status_code == 200
    html = res_html.text
    return html, html + "\n" + res_js.text


# ============================================================================
# Existing 5 Server Tests (Preserved)
# ============================================================================


def test_health_endpoint() -> None:
    """Test GET /api/health returns 200 and expected zero-trace metadata."""
    reset_state()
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
    reset_state()
    client = TestClient(create_app())
    response = client.get("/api/status")

    assert response.status_code == 200
    assert response.json() == {
        "active_jobs": 0,
        "ttl_seconds": 180,
    }


def test_websocket_kiosk_connection() -> None:
    """Test WebSocket /ws/kiosk connects and cleans up upon disconnection."""
    reset_state()
    test_app = create_app()
    client = TestClient(test_app)

    manager: KioskConnectionManager = test_app.state.kiosk_manager
    assert len(manager.active_connections) == 0

    with client.websocket_connect("/ws/kiosk") as ws:
        assert len(manager.active_connections) == 1
        ws.send_text("ping")

    assert len(manager.active_connections) == 0


def test_websocket_kiosk_broadcast_handling() -> None:
    """Test WebSocket /ws/kiosk is receive-only and ignores incoming client messages."""
    reset_state()
    test_app = create_app()
    client = TestClient(test_app)

    manager: KioskConnectionManager = test_app.state.kiosk_manager

    with patch.object(
        manager, "broadcast_json", wraps=manager.broadcast_json
    ) as broadcast_spy:
        with (
            client.websocket_connect("/ws/kiosk") as ws1,
            client.websocket_connect("/ws/kiosk") as ws2,
        ):
            assert len(manager.active_connections) == 2

            ws1.send_json({"event": "job_spooled", "job_id": "job-123"})
            ws2.send_text("ping")
            assert len(manager.active_connections) == 2

        broadcast_spy.assert_not_called()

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


# ============================================================================
# Extended Server Suite Tests
# ============================================================================


def test_kiosk_qr_endpoint() -> None:
    """Test GET /api/kiosk/qr returns dynamic token, remaining TTL, and valid base64 QR."""
    client, state, _ = make_test_environment()
    response = client.get("/api/kiosk/qr")
    assert response.status_code == 200
    data = response.json()
    assert "token" in data
    assert "seconds_remaining" in data
    assert "qr_png_base64" in data
    assert state.qr_manager.verify(data["token"]) is True


def test_challenge_endpoint() -> None:
    """Test GET /api/challenge generates a fresh Proof of Work challenge."""
    client, _, _ = make_test_environment()
    response = client.get("/api/challenge")
    assert response.status_code == 200
    data = response.json()
    assert "challenge" in data
    assert "difficulty" in data
    assert "expires" in data


def test_happy_path_upload_list_print_shred() -> None:
    """Happy-path upload -> list -> print -> shred zeroization flow."""
    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(num_pages=2)
    files = {"file": ("contract.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "copies": 2,
        "color": "true",
        "page_range": "1-2",
    }
    upload_res = client.post("/api/upload", files=files, data=data)
    assert upload_res.status_code == 200
    res_data = upload_res.json()
    assert "job_id" in res_data
    assert res_data["tag"] == "#01"
    job_id = res_data["job_id"]

    # In-memory store verification
    job = state.store.get_job(job_id)
    assert job is not None
    assert not job.is_shredded
    assert not hasattr(job, "payload")
    job_ct_ref = job._ciphertext

    # GET /api/jobs verification (NO payload exposure)
    list_res = client.get("/api/jobs")
    assert list_res.status_code == 200
    jobs = list_res.json()
    assert len(jobs) == 1
    assert jobs[0]["job_id"] == job_id
    assert jobs[0]["tag"] == "#01"
    assert jobs[0]["filename"] == "contract.pdf"
    assert jobs[0]["pages"] == 2
    assert jobs[0]["copies"] == 2
    assert jobs[0]["color"] is True
    assert "age" in jobs[0]
    assert "payload" not in jobs[0]

    # POST /api/jobs/{job_id}/print
    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"})
    assert print_res.status_code == 200
    assert {k: print_res.json()[k] for k in ("status", "job_id", "tag", "printer")} == {
        "status": "printed",
        "job_id": job_id,
        "tag": "#01",
        "printer": "DeskJet",
    }

    # Spooler must have received exactly 2 copies via print_pdf
    assert len(spooler.printed_pdf_jobs) == 2
    assert spooler.printed_pdf_jobs[0][0] == "DeskJet"
    assert spooler.printed_pdf_jobs[0][1] == "contract.pdf"
    assert spooler.printed_pdf_jobs[0][3] is True  # color was True

    # Zeroization verification: Job shredded and removed from memory
    assert state.store.get_job(job_id) is None
    assert job.is_shredded
    assert all(b == 0 for b in job_ct_ref)

    # Quota slot released
    assert state.quota_manager.active_count("testclient") == 0


def test_upload_bad_token_403() -> None:
    """Upload must reject an invalid or expired QR token with 403."""
    client, state, _ = make_test_environment()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    files = {"file": ("test.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": "invalid_forged_token_00000000000",
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }
    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 403
    assert len(state.store.list_jobs()) == 0
    assert state.quota_manager.active_count("testclient") == 0


def test_upload_bad_pow_403() -> None:
    """Upload must reject an invalid Proof of Work nonce with 403."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()

    wrong_nonce = "completely_wrong_nonce"
    idx = 0
    while (
        hashlib.sha256((ch["challenge"] + wrong_nonce).encode("utf-8")).digest()[0]
        & 0x80
        == 0
    ):
        idx += 1
        wrong_nonce = f"completely_wrong_nonce_{idx}"

    pdf_bytes = create_valid_pdf_bytes(1)
    files = {"file": ("test.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": wrong_nonce,
    }
    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 403
    assert len(state.store.list_jobs()) == 0
    assert state.quota_manager.active_count("testclient") == 0


def test_upload_pow_replay_403() -> None:
    """Reusing a consumed Proof of Work challenge must be rejected with 403."""
    client, _, _ = make_test_environment()
    token = get_state().qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    files = {"file": ("doc.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }
    res1 = client.post("/api/upload", files=files, data=data)
    assert res1.status_code == 200

    # Delete job to ensure quota is free
    client.delete(f"/api/jobs/{res1.json()['job_id']}")

    # Replay identical PoW solution
    files2 = {"file": ("doc.pdf", pdf_bytes, "application/pdf")}
    res2 = client.post("/api/upload", files=files2, data=data)
    assert res2.status_code == 403


def test_second_concurrent_upload_429() -> None:
    """Simultaneous active job uploads from the same client IP must return 429."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    # Upload first job
    ch1 = client.get("/api/challenge").json()
    nonce1 = solve_pow(ch1["challenge"], ch1["difficulty"])
    pdf_bytes = create_valid_pdf_bytes(1)
    res1 = client.post(
        "/api/upload",
        files={"file": ("job1.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch1["challenge"], "pow_nonce": nonce1},
    )
    assert res1.status_code == 200
    job1_id = res1.json()["job_id"]

    # Second upload from same client while job 1 is still active
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    res2 = client.post(
        "/api/upload",
        files={"file": ("job2.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch2["challenge"], "pow_nonce": nonce2},
    )
    assert res2.status_code == 429

    # Free quota by cancelling job 1
    cancel_res = client.delete(f"/api/jobs/{job1_id}")
    assert cancel_res.status_code == 200

    # Subsequent upload succeeds
    ch3 = client.get("/api/challenge").json()
    nonce3 = solve_pow(ch3["challenge"], ch3["difficulty"])
    res3 = client.post(
        "/api/upload",
        files={"file": ("job3.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch3["challenge"], "pow_nonce": nonce3},
    )
    assert res3.status_code == 200


def test_upload_disguised_exe_4xx() -> None:
    """Disguised PE executable with MZ header must return 4xx and release quota."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    fake_pdf = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00PE_PAYLOAD"
    files = {"file": ("malware.pdf", fake_pdf, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }
    res = client.post("/api/upload", files=files, data=data)
    assert 400 <= res.status_code < 500
    assert state.quota_manager.active_count("testclient") == 0
    assert len(state.store.list_jobs()) == 0


def test_upload_oversize_413() -> None:
    """Payloads exceeding 30MB hard cap must be rejected with 413."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    oversize_payload = b"%PDF-1.4 " + b"0" * (30 * 1024 * 1024 + 100)
    files = {"file": ("oversize.pdf", oversize_payload, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }
    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 413
    assert state.quota_manager.active_count("testclient") == 0


def test_upload_js_pdf_400() -> None:
    """PDF containing active JavaScript triggers PdfPolicyError and returns 400."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    js_pdf_bytes = create_valid_pdf_bytes(1) + b"\n% /JavaScript active script\n"
    files = {"file": ("infected.pdf", js_pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }
    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 400
    assert state.quota_manager.active_count("testclient") == 0
    assert len(state.store.list_jobs()) == 0


def test_cancel_flow() -> None:
    """DELETE /jobs/{job_id} shreds memory and releases quota; returns 404 for unknown."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    upload_res = client.post(
        "/api/upload",
        files={"file": ("to_cancel.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    assert upload_res.status_code == 200
    job_id = upload_res.json()["job_id"]
    tag = upload_res.json()["tag"]

    # Cancel job
    del_res = client.delete(f"/api/jobs/{job_id}")
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "cancelled", "job_id": job_id, "tag": tag}

    # Job is removed from store and quota is released
    assert state.store.get_job(job_id) is None
    assert state.quota_manager.active_count("testclient") == 0

    # Repeating cancel on already shredded/unknown job returns 404
    del_again = client.delete(f"/api/jobs/{job_id}")
    assert del_again.status_code == 404


def test_print_error_still_shreds() -> None:
    """Spooler failure must map to 502, shred in-memory job, and release quota."""
    client, state, _ = make_test_environment(spooler_fail=True)
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    upload_res = client.post(
        "/api/upload",
        files={"file": ("broken_print.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    assert upload_res.status_code == 200
    job_id = upload_res.json()["job_id"]
    job = state.store.get_job(job_id)
    assert job is not None

    # Print attempt fails due to spooler hardware error
    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"})
    assert print_res.status_code == 502

    # Job must still be securely shredded from memory
    assert state.store.get_job(job_id) is None
    assert job.is_shredded
    assert state.quota_manager.active_count("testclient") == 0


def test_print_docx_converts_to_pdf_and_shreds_job() -> None:
    """DOCX upload converts in RAM to flattened PDF with page count and prints via GDI spooler."""
    from tests.test_core import create_in_memory_docx

    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    docx_bytes = create_in_memory_docx()
    upload_res = client.post(
        "/api/upload",
        files={
            "file": (
                "report.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    assert upload_res.status_code == 200
    job_id = upload_res.json()["job_id"]
    job = state.store.get_job(job_id)
    assert job is not None
    assert not hasattr(job, "payload")
    decrypted_docx = job.decrypt_payload()
    try:
        assert decrypted_docx.startswith(b"%PDF-")
    finally:
        decrypted_docx[:] = b"\x00" * len(decrypted_docx)
    assert job.file_type == "pdf"

    jobs_list = client.get("/api/jobs").json()
    assert len(jobs_list) == 1
    assert jobs_list[0]["pages"] == 1

    # Printing DOCX now succeeds (200 OK) via flattened PDF GDI pipeline
    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"})
    assert print_res.status_code == 200
    assert print_res.json()["status"] == "printed"

    # Spooler print_pdf was called once with flattened PDF bytes
    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][0] == "DeskJet"
    assert spooler.printed_pdf_jobs[0][1] == "report.docx"
    assert spooler.printed_pdf_jobs[0][2].startswith(b"%PDF-")

    # Job is securely shredded and client quota is released
    assert state.store.get_job(job_id) is None
    assert job.is_shredded
    assert state.quota_manager.active_count("testclient") == 0


def test_print_pptx_converts_to_pdf_and_shreds_job() -> None:
    """PPTX upload converts in RAM to flattened PDF with file_type='pdf' and prints via GDI spooler."""
    from tests.test_core import create_in_memory_pptx

    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pptx_bytes = create_in_memory_pptx(with_vba=False)
    upload_res = client.post(
        "/api/upload",
        files={
            "file": (
                "slides.pptx",
                pptx_bytes,
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    assert upload_res.status_code == 200
    job_id = upload_res.json()["job_id"]
    job = state.store.get_job(job_id)
    assert job is not None
    assert not hasattr(job, "payload")
    decrypted_pptx = job.decrypt_payload()
    try:
        assert decrypted_pptx.startswith(b"%PDF-")
    finally:
        decrypted_pptx[:] = b"\x00" * len(decrypted_pptx)
    assert job.file_type == "pdf"

    jobs_list = client.get("/api/jobs").json()
    assert len(jobs_list) == 1
    assert jobs_list[0]["pages"] >= 1

    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"})
    assert print_res.status_code == 200
    assert print_res.json()["status"] == "printed"
    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][0] == "DeskJet"
    assert spooler.printed_pdf_jobs[0][1] == "slides.pptx"
    assert spooler.printed_pdf_jobs[0][2].startswith(b"%PDF-")

    assert state.store.get_job(job_id) is None
    assert job.is_shredded
    assert state.quota_manager.active_count("testclient") == 0


def test_printers_with_mocked_spooler() -> None:
    """GET /api/printers returns available devices with status attributes."""
    client, _, _ = make_test_environment()
    response = client.get("/api/printers")
    assert response.status_code == 200
    printers = response.json()
    assert len(printers) == 2
    assert printers[0]["name"] == "DeskJet"
    assert printers[0]["is_default"] is True
    assert printers[0]["is_ready"] is True
    assert printers[1]["name"] == "LaserJet"


def test_websocket_receives_job_added() -> None:
    """Connected kiosk WebSocket receives 'job_added' event immediately on upload."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    with client.websocket_connect("/ws/kiosk") as ws:
        pdf_bytes = create_valid_pdf_bytes(1)
        upload_res = client.post(
            "/api/upload",
            files={"file": ("flyer.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "copies": 3,
                "color": "false",
                "page_range": "1",
            },
        )
        assert upload_res.status_code == 200
        job_id = upload_res.json()["job_id"]

        msg = ws.receive_json()
        assert msg["event"] == "job_added"
        assert msg["tag"] == upload_res.json()["tag"]
        assert msg["filename"] == "flyer.pdf"
        assert msg["pages"] == 1
        assert msg["copies"] == 3
        assert msg["color"] is False
        assert msg["job_id"] == job_id


def test_cleanup_expired_jobs() -> None:
    """State TTL cleanup purges jobs older than TTL and releases reserved quota."""
    _client, state, _ = make_test_environment()
    now = time.time()
    job = state.store.add_job("expired.pdf", b"%PDF-1.4 Data", created_at=now - 200.0)
    state.job_clients[job.job_id] = "10.0.0.99"
    state.quota_manager.check_and_reserve("10.0.0.99", job.size)
    assert state.quota_manager.active_count("10.0.0.99") == 1

    shredded_count = state.cleanup_expired(ttl_seconds=180.0)
    assert shredded_count == 1
    assert state.store.get_job(job.job_id) is None
    assert state.quota_manager.active_count("10.0.0.99") == 0


def test_convenience_redirects() -> None:
    """Root, kiosk, and mobile endpoints redirect to proper client pages."""
    client, _, _ = make_test_environment()

    res_root = client.get("/", follow_redirects=False)
    assert res_root.status_code == 307
    assert res_root.headers["location"] == "/client/kiosk/index.html"

    res_kiosk = client.get("/kiosk", follow_redirects=False)
    assert res_kiosk.status_code == 307
    assert res_kiosk.headers["location"] == "/client/kiosk/index.html"

    res_mobile_with_token = client.get("/mobile/?t=xyz123", follow_redirects=False)
    assert res_mobile_with_token.status_code == 307
    assert (
        res_mobile_with_token.headers["location"]
        == "/client/mobile/index.html?t=xyz123"
    )

    res_mobile_bare = client.get("/mobile", follow_redirects=False)
    assert res_mobile_bare.status_code == 307
    assert res_mobile_bare.headers["location"] == "/client/mobile/index.html"


def test_kiosk_qr_lan_ip_detection_and_mobile_url() -> None:
    """GET /api/kiosk/qr includes mobile_url and lan_ip and rewrites localhost/127.0.0.1 to LAN IP."""
    from unittest.mock import patch

    from server.routes import get_local_lan_ip

    _, state, _ = make_test_environment()
    app = create_app(kiosk_manager=state.ws_manager)

    with patch("server.routes.get_local_lan_ip", return_value="192.168.1.55"):
        local_client = TestClient(app, base_url="http://127.0.0.1:8000")
        res = local_client.get("/api/kiosk/qr")
        assert res.status_code == 200
        body = res.json()
        assert body["lan_ip"] == "192.168.1.55"
        assert (
            body["mobile_url"] == f"http://192.168.1.55:8000/mobile/?t={body['token']}"
        )

        localhost_client = TestClient(app, base_url="http://localhost:8000")
        res2 = localhost_client.get("/api/kiosk/qr")
        assert res2.status_code == 200
        assert res2.json()["mobile_url"].startswith(
            "http://192.168.1.55:8000/mobile/?t="
        )

    with patch("server.routes.socket.socket") as mock_sock:
        mock_sock.side_effect = OSError("Network unreachable")
        assert get_local_lan_ip() == "127.0.0.1"


def test_upload_and_print_png_and_jpg_via_gdi_pdf() -> None:
    """Uploading PNG/JPG sets pages=1 and printing converts to A4 PDF in RAM for print_pdf."""
    from PIL import Image

    from core.pdf_engine import inspect_pdf

    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()

    # 1. PNG Upload & Print with duplex=True and color=True
    img = Image.new("RGB", (100, 100), color=(255, 0, 0))
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    png_bytes = png_buf.getvalue()

    ch1 = client.get("/api/challenge").json()
    nonce1 = solve_pow(ch1["challenge"], ch1["difficulty"])
    res_png = client.post(
        "/api/upload",
        files={"file": ("photo.png", png_bytes, "image/png")},
        data={
            "token": token,
            "pow_challenge": ch1["challenge"],
            "pow_nonce": nonce1,
            "copies": 1,
            "color": "true",
            "duplex": "true",
        },
    )
    assert res_png.status_code == 200
    png_job_id = res_png.json()["job_id"]

    jobs = client.get("/api/jobs").json()
    assert len(jobs) == 1
    assert jobs[0]["pages"] == 1
    assert jobs[0]["duplex"] is True

    print_png = client.post(
        f"/api/jobs/{png_job_id}/print", json={"printer": "DeskJet"}
    )
    assert print_png.status_code == 200
    assert len(spooler.printed_pdf_jobs) == 1
    assert len(spooler.printed_jobs) == 0
    printer, title, pdf_payload, color, _dpi, duplex = spooler.printed_pdf_jobs[0]
    assert printer == "DeskJet"
    assert title == "photo.png"
    assert color is True
    assert duplex is True
    assert inspect_pdf(pdf_payload) == 1

    # 2. JPG Upload & Print
    jpg_buf = io.BytesIO()
    img.save(jpg_buf, format="JPEG")
    jpg_bytes = jpg_buf.getvalue()

    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    res_jpg = client.post(
        "/api/upload",
        files={"file": ("scan.jpg", jpg_bytes, "image/jpeg")},
        data={
            "token": token,
            "pow_challenge": ch2["challenge"],
            "pow_nonce": nonce2,
        },
    )
    assert res_jpg.status_code == 200
    jpg_job_id = res_jpg.json()["job_id"]

    jobs2 = client.get("/api/jobs").json()
    assert len(jobs2) == 1
    assert jobs2[0]["pages"] == 1
    assert jobs2[0]["duplex"] is False

    print_jpg = client.post(
        f"/api/jobs/{jpg_job_id}/print", json={"printer": "LaserJet"}
    )
    assert print_jpg.status_code == 200
    assert len(spooler.printed_pdf_jobs) == 2
    assert spooler.printed_pdf_jobs[1][0] == "LaserJet"
    assert spooler.printed_pdf_jobs[1][1] == "scan.jpg"
    assert spooler.printed_pdf_jobs[1][5] is False


def test_duplex_pdf_upload_ws_and_print() -> None:
    """Uploading PDF with duplex=True propagates duplex to WebSocket, /api/jobs, and print_pdf."""
    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    with client.websocket_connect("/ws/kiosk") as ws:
        pdf_bytes = create_valid_pdf_bytes(2)
        res = client.post(
            "/api/upload",
            files={"file": ("duplex_doc.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "duplex": "true",
            },
        )
        assert res.status_code == 200
        job_id = res.json()["job_id"]

        ws_msg = ws.receive_json()
        assert ws_msg["event"] == "job_added"
        assert ws_msg["duplex"] is True

    jobs = client.get("/api/jobs").json()
    assert len(jobs) == 1
    assert jobs[0]["duplex"] is True

    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"})
    assert print_res.status_code == 200
    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][5] is True


def test_station_redirect() -> None:
    """Customer station endpoints (/station and /station/) redirect to /client/station/index.html."""
    client, _, _ = make_test_environment()

    res_station_bare = client.get("/station", follow_redirects=False)
    assert res_station_bare.status_code == 307
    assert res_station_bare.headers["location"] == "/client/station/index.html"

    res_station_slash = client.get("/station/", follow_redirects=False)
    assert res_station_slash.status_code == 307
    assert res_station_slash.headers["location"] == "/client/station/index.html"

    res_station_query = client.get("/station/?lang=tr&desk=2", follow_redirects=False)
    assert res_station_query.status_code == 307
    assert (
        res_station_query.headers["location"]
        == "/client/station/index.html?lang=tr&desk=2"
    )

    # Verify static files /client/station/index.html + js/app.js are served with 200 OK and have no queue exposure
    station_html, station_bundle = _fetch_frontend_bundle(client, "station")
    assert "ZeroPrint — Müşteri Belge Gönderim İstasyonu" in station_html
    assert "/api/jobs" not in station_bundle
    assert "/ws/kiosk" not in station_bundle


def test_kiosk_qr_station_url_and_public_base_url_config() -> None:
    """GET /api/kiosk/qr returns station_url and respects POST /api/kiosk/config public_base_url."""
    from unittest.mock import patch

    _, state, _ = make_test_environment()
    app = create_app(kiosk_manager=state.ws_manager)

    with patch("server.routes.get_local_lan_ip", return_value="192.168.1.77"):
        client = TestClient(app, base_url="http://127.0.0.1:8000")

        # 1. Default LAN mode: mobile_url uses LAN IP and station_url is populated
        qr1 = client.get("/api/kiosk/qr").json()
        assert qr1["lan_ip"] == "192.168.1.77"
        assert qr1["station_url"] == "http://192.168.1.77:8000/station/"
        assert qr1["public_base_url"] is None
        assert qr1["mobile_url"] == f"http://192.168.1.77:8000/mobile/?t={qr1['token']}"

        # 2. Set public_base_url via POST /api/kiosk/config
        cfg_res = client.post(
            "/api/kiosk/config",
            json={"public_base_url": "https://kirtasiye.trycloudflare.com/"},
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json() == {
            "status": "ok",
            "public_base_url": "https://kirtasiye.trycloudflare.com",
            "station_theme": "system",
        }

        qr2 = client.get("/api/kiosk/qr").json()
        assert qr2["public_base_url"] == "https://kirtasiye.trycloudflare.com"
        assert (
            qr2["mobile_url"]
            == f"https://kirtasiye.trycloudflare.com/mobile/?t={qr2['token']}"
        )
        assert qr2["station_url"] == "http://192.168.1.77:8000/station/"

        # 3. Invalid scheme rejected with 400
        bad_cfg = client.post(
            "/api/kiosk/config",
            json={"public_base_url": "ftp://invalid-scheme.example.com"},
        )
        assert bad_cfg.status_code == 400

        # 4. Clearing public_base_url via empty string reverts to LAN IP
        clear_res = client.post("/api/kiosk/config", json={"public_base_url": "   "})
        assert clear_res.status_code == 200
        assert clear_res.json() == {
            "status": "ok",
            "public_base_url": None,
            "station_theme": "system",
        }

        qr3 = client.get("/api/kiosk/qr").json()
        assert qr3["public_base_url"] is None
        assert qr3["mobile_url"] == f"http://192.168.1.77:8000/mobile/?t={qr3['token']}"


def test_app_state_public_url_from_env(monkeypatch) -> None:
    """AppState initializes public_base_url from ZEROPRINT_PUBLIC_URL environment variable."""
    monkeypatch.setenv("ZEROPRINT_PUBLIC_URL", "https://tunnel.example.com/")
    st = AppState()
    assert st.public_base_url == "https://tunnel.example.com"


def test_multi_file_upload_and_merge_files_field() -> None:
    """Multi-file upload via 'files' form field merges in RAM to a single PDF job."""
    from PIL import Image

    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf1 = create_valid_pdf_bytes(num_pages=2)
    pdf2 = create_valid_pdf_bytes(num_pages=3)
    img = Image.new("RGB", (100, 100), color=(10, 20, 30))
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    png_bytes = png_buf.getvalue()

    files = [
        ("files", ("contract.pdf", pdf1, "application/pdf")),
        ("files", ("addendum.pdf", pdf2, "application/pdf")),
        ("files", ("id_card.png", png_bytes, "image/png")),
    ]
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "copies": 1,
        "color": "true",
        "page_range": "all",
    }

    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 200
    res_data = res.json()
    assert "job_id" in res_data
    assert res_data["tag"] == "#01"
    job_id = res_data["job_id"]

    # Verify active jobs: single job with 6 total pages
    assert res_data["color_pages"] == 1
    assert res_data["bw_pages"] == 5
    jobs = client.get("/api/jobs").json()
    assert len(jobs) == 1
    assert jobs[0]["job_id"] == job_id
    assert jobs[0]["tag"] == "#01"
    assert jobs[0]["filename"] == "contract.pdf (+2 dosya)"
    assert jobs[0]["pages"] == 6
    assert jobs[0]["color_pages"] == 1
    assert jobs[0]["bw_pages"] == 5

    # Print the merged job
    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"})
    assert print_res.status_code == 200
    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][0] == "DeskJet"
    assert spooler.printed_pdf_jobs[0][1] == "contract.pdf (+2 dosya)"


def test_multi_file_upload_with_file_field_list() -> None:
    """Multi-file upload using multiple 'file' field entries merges in RAM."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf1 = create_valid_pdf_bytes(num_pages=1)
    pdf2 = create_valid_pdf_bytes(num_pages=2)

    files = [
        ("file", ("part1.pdf", pdf1, "application/pdf")),
        ("file", ("part2.pdf", pdf2, "application/pdf")),
    ]
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }

    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    jobs = client.get("/api/jobs").json()
    assert len(jobs) == 1
    assert jobs[0]["job_id"] == job_id
    assert jobs[0]["filename"] == "part1.pdf (+1 dosya)"
    assert jobs[0]["pages"] == 3


def test_multi_file_upload_combined_oversize_413() -> None:
    """Multi-file upload exceeding combined 30MB limit must be rejected with 413."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    # 16 MB + 15 MB = 31 MB > 30 MB
    chunk_16mb = b"%PDF-" + b"0" * (16 * 1024 * 1024)
    chunk_15mb = b"%PDF-" + b"0" * (15 * 1024 * 1024)

    files = [
        ("files", ("big1.pdf", chunk_16mb, "application/pdf")),
        ("files", ("big2.pdf", chunk_15mb, "application/pdf")),
    ]
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }

    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 413
    assert len(state.store.list_jobs()) == 0


def test_multi_file_upload_unsupported_format_415() -> None:
    """Multi-file upload containing an unsupported format (e.g. .ods) must return 415."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf = create_valid_pdf_bytes(1)
    text_data = b"This is a text document not supported for merge"

    files = [
        ("files", ("doc.pdf", pdf, "application/pdf")),
        (
            "files",
            ("sheet.ods", text_data, "application/vnd.oasis.opendocument.spreadsheet"),
        ),
    ]
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }

    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 415
    assert len(state.store.list_jobs()) == 0


def test_multi_file_upload_disguised_exe_400() -> None:
    """Multi-file upload containing executable signature must return 400."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf = create_valid_pdf_bytes(1)
    fake_exe = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 100

    files = [
        ("files", ("doc.pdf", pdf, "application/pdf")),
        ("files", ("photo.png", fake_exe, "image/png")),
    ]
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }

    res = client.post("/api/upload", files=files, data=data)
    assert res.status_code == 400
    assert len(state.store.list_jobs()) == 0


def test_multi_file_upload_websocket_broadcast() -> None:
    """Multi-file upload broadcasts job_added with merged pages to connected kiosk."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf1 = create_valid_pdf_bytes(num_pages=2)
    pdf2 = create_valid_pdf_bytes(num_pages=1)

    files = [
        ("files", ("docA.pdf", pdf1, "application/pdf")),
        ("files", ("docB.pdf", pdf2, "application/pdf")),
    ]
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }

    with client.websocket_connect("/ws/kiosk") as ws:
        res = client.post("/api/upload", files=files, data=data)
        assert res.status_code == 200

        msg = ws.receive_json()
        assert msg["event"] == "job_added"
        assert msg["tag"] == res.json()["tag"]
        assert msg["filename"] == "docA.pdf (+1 dosya)"
        assert msg["pages"] == 3


# ============================================================================
# Kiosk Desktop Cloudflare Tunnel Automation Tests
# ============================================================================


def test_extract_trycloudflare_url_valid() -> None:
    """extract_trycloudflare_url extracts clean URL from various cloudflared log lines."""
    from kiosk_desktop import extract_trycloudflare_url

    sample_log = """
    {"level":"info","time":"2026-11-07T10:11:20Z","message":"+--------------------------------------------------------------------------------------------+"}
    {"level":"info","time":"2026-11-07T10:11:20Z","message":"|  Your quick Tunnel has been created! Visit it at (it may take some time to be reachable):  |"}
    {"level":"info","time":"2026-11-07T10:11:20Z","message":"|  https://sweet-mango-123.trycloudflare.com                          |"}
    {"level":"info","time":"2026-11-07T10:11:20Z","message":"+--------------------------------------------------------------------------------------------+"}
    """
    url = extract_trycloudflare_url(sample_log)
    assert url == "https://sweet-mango-123.trycloudflare.com"

    # Single plain text line
    assert (
        extract_trycloudflare_url(
            "Visit https://alpha-beta-99.trycloudflare.com to test"
        )
        == "https://alpha-beta-99.trycloudflare.com"
    )


def test_extract_trycloudflare_url_invalid_or_empty() -> None:
    """extract_trycloudflare_url returns None when no trycloudflare URL is present."""
    from kiosk_desktop import extract_trycloudflare_url

    assert extract_trycloudflare_url("") is None
    assert extract_trycloudflare_url("Starting tunnel on 127.0.0.1:8000") is None
    assert extract_trycloudflare_url("https://example.com/not-trycloudflare") is None


def test_find_cloudflared_in_tools_dir() -> None:
    """find_cloudflared detects tools/cloudflared.exe when it exists."""
    from unittest.mock import patch

    from kiosk_desktop import find_cloudflared

    with patch("os.path.isfile", side_effect=lambda p: "cloudflared.exe" in p):
        found = find_cloudflared()
        assert found is not None
        assert "cloudflared.exe" in found


def test_find_cloudflared_via_which() -> None:
    """find_cloudflared falls back to shutil.which when local binaries do not exist."""
    from unittest.mock import patch

    from kiosk_desktop import find_cloudflared

    with (
        patch("os.path.isfile", return_value=False),
        patch(
            "shutil.which",
            side_effect=lambda name: (
                f"/usr/bin/{name}" if "cloudflared" in name else None
            ),
        ),
    ):
        found = find_cloudflared()
        assert found == "/usr/bin/cloudflared"


def test_find_cloudflared_not_found() -> None:
    """find_cloudflared returns None when binary is not in tools or PATH."""
    from unittest.mock import patch

    from kiosk_desktop import find_cloudflared

    with (
        patch("os.path.isfile", return_value=False),
        patch("shutil.which", return_value=None),
    ):
        assert find_cloudflared() is None


def test_start_cloudflare_tunnel_skipped_when_env_exists(monkeypatch) -> None:
    """start_cloudflare_tunnel does not start tunnel if ZEROPRINT_PUBLIC_URL is set."""
    from unittest.mock import patch

    from kiosk_desktop import start_cloudflare_tunnel

    monkeypatch.setenv("ZEROPRINT_PUBLIC_URL", "https://preconfigured.example.com")
    with patch("subprocess.Popen") as mock_popen:
        proc = start_cloudflare_tunnel(port=8000)
        assert proc is None
        mock_popen.assert_not_called()


def test_start_cloudflare_tunnel_skipped_when_no_tunnel_flag(monkeypatch) -> None:
    """start_cloudflare_tunnel does not start tunnel if --no-tunnel is passed."""
    from unittest.mock import patch

    from kiosk_desktop import start_cloudflare_tunnel

    monkeypatch.delenv("ZEROPRINT_PUBLIC_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["kiosk_desktop.py", "--no-tunnel"])
    with patch("subprocess.Popen") as mock_popen:
        proc = start_cloudflare_tunnel(port=8000)
        assert proc is None
        mock_popen.assert_not_called()


def test_start_cloudflare_tunnel_skipped_when_no_binary(monkeypatch) -> None:
    """start_cloudflare_tunnel prints notice and returns None if cloudflared is missing."""
    from unittest.mock import patch

    from kiosk_desktop import start_cloudflare_tunnel

    monkeypatch.delenv("ZEROPRINT_PUBLIC_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["kiosk_desktop.py"])
    with (
        patch("kiosk_desktop.find_cloudflared", return_value=None),
        patch("subprocess.Popen") as mock_popen,
    ):
        proc = start_cloudflare_tunnel(port=8000)
        assert proc is None
        mock_popen.assert_not_called()


def test_start_cloudflare_tunnel_success(monkeypatch, tmp_path) -> None:
    """start_cloudflare_tunnel launches process with CREATE_NO_WINDOW on Windows and registers cleanup."""
    from unittest.mock import MagicMock, patch

    from kiosk_desktop import start_cloudflare_tunnel

    monkeypatch.delenv("ZEROPRINT_PUBLIC_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["kiosk_desktop.py"])

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None

    with (
        patch(
            "kiosk_desktop.find_cloudflared",
            return_value=str(tmp_path / "cloudflared.exe"),
        ),
        patch("subprocess.Popen", return_value=mock_proc) as mock_popen,
        patch("atexit.register") as mock_atexit,
        patch("threading.Thread") as mock_thread,
    ):
        proc = start_cloudflare_tunnel(port=8000)
        assert proc is mock_proc
        assert mock_popen.called
        cmd = mock_popen.call_args[0][0]
        assert cmd[0] == str(tmp_path / "cloudflared.exe")
        assert cmd[1] == "tunnel"
        assert cmd[2] == "--url"
        assert cmd[3] == "http://127.0.0.1:8000"
        assert mock_atexit.called
        assert mock_thread.called


def test_watch_and_update_tunnel_flow(monkeypatch, tmp_path) -> None:
    """_watch_and_update_tunnel parses log file, updates env, and sends config POST to server."""
    import json
    import os
    from unittest.mock import MagicMock, patch

    from kiosk_desktop import _watch_and_update_tunnel

    monkeypatch.delenv("ZEROPRINT_PUBLIC_URL", raising=False)
    log_file = tmp_path / "tunnel.log"
    log_file.write_text(
        '{"level":"info","message":"| https://tunnel-ok-123.trycloudflare.com |"}\n',
        encoding="utf-8",
    )

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None

    posted_urls: list[str] = []

    def mock_urlopen(req, timeout=5.0):
        body = json.loads(req.data.decode("utf-8"))
        posted_urls.append(body["public_base_url"])
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    with (
        patch("kiosk_desktop.wait_for_server", return_value=True),
        patch("urllib.request.urlopen", side_effect=mock_urlopen),
    ):
        result = _watch_and_update_tunnel(
            proc=mock_proc,
            log_path=str(log_file),
            port=8000,
            timeout=2.0,
        )
        assert result == "https://tunnel-ok-123.trycloudflare.com"
        assert (
            os.environ.get("ZEROPRINT_PUBLIC_URL")
            == "https://tunnel-ok-123.trycloudflare.com"
        )
        assert posted_urls == ["https://tunnel-ok-123.trycloudflare.com"]


def test_ensure_standard_streams_when_none(monkeypatch, tmp_path) -> None:
    """ensure_standard_streams sets file streams when sys.stdout and sys.stderr are None (pythonw mode)."""
    import sys
    from unittest.mock import patch

    from kiosk_desktop import ensure_standard_streams

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    with patch("os.path.abspath", return_value=str(tmp_path / "kiosk_desktop.py")):
        ensure_standard_streams()

        assert sys.stdout is not None
        assert sys.stderr is not None
        # Verify writing to streams works without throwing AttributeError
        sys.stdout.write("Hello from stdout\n")
        sys.stderr.write("Hello from stderr\n")
        sys.stdout.flush()
        sys.stderr.flush()

        # Close opened files to release handles
        if hasattr(sys.stdout, "close"):
            sys.stdout.close()
        if hasattr(sys.stderr, "close"):
            sys.stderr.close()


def test_ensure_standard_streams_preserves_existing(monkeypatch) -> None:
    """ensure_standard_streams does not replace existing active stdout/stderr streams."""
    import io
    import sys

    from kiosk_desktop import ensure_standard_streams

    dummy_out = io.StringIO()
    dummy_err = io.StringIO()
    monkeypatch.setattr(sys, "stdout", dummy_out)
    monkeypatch.setattr(sys, "stderr", dummy_err)

    ensure_standard_streams()

    assert sys.stdout is dummy_out
    assert sys.stderr is dummy_err


def test_kiosk_qr_no_cache_headers() -> None:
    """GET /api/kiosk/qr must return anti-caching HTTP headers to prevent stale QR display."""
    client, _, _ = make_test_environment()
    response = client.get("/api/kiosk/qr")
    assert response.status_code == 200
    cache_ctrl = response.headers.get("cache-control", "").lower()
    assert "no-store" in cache_ctrl
    assert "no-cache" in cache_ctrl
    assert "must-revalidate" in cache_ctrl
    assert response.headers.get("pragma", "").lower() == "no-cache"
    assert response.headers.get("expires") == "0"


def test_print_auto_printer_skips_busy_and_picks_idle() -> None:
    """POST /api/jobs/{job_id}/print with 'AUTO' or '' skips busy/offline default and prints to ready idle printer."""
    busy_offline_printers = [
        PrinterInfo(name="BusyDefault", is_default=True, status=128, is_ready=False),
        PrinterInfo(name="ReadySecondary", is_default=False, status=0, is_ready=True),
    ]
    client, state, spooler = make_test_environment(printers=busy_offline_printers)
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    # Test 1: with {"printer": "AUTO"}
    pdf_bytes1 = create_valid_pdf_bytes(1)
    res1 = client.post(
        "/api/upload",
        files={"file": ("doc1.pdf", pdf_bytes1, "application/pdf")},
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    assert res1.status_code == 200
    job1_id = res1.json()["job_id"]

    print_res1 = client.post(f"/api/jobs/{job1_id}/print", json={"printer": "AUTO"})
    assert print_res1.status_code == 200
    assert {
        k: print_res1.json()[k] for k in ("status", "job_id", "tag", "printer")
    } == {
        "status": "printed",
        "job_id": job1_id,
        "tag": "#01",
        "printer": "ReadySecondary",
    }
    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][0] == "ReadySecondary"

    # Test 2: with {"printer": ""}
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    pdf_bytes2 = create_valid_pdf_bytes(1)
    res2 = client.post(
        "/api/upload",
        files={"file": ("doc2.pdf", pdf_bytes2, "application/pdf")},
        data={"token": token, "pow_challenge": ch2["challenge"], "pow_nonce": nonce2},
    )
    assert res2.status_code == 200
    job2_id = res2.json()["job_id"]

    print_res2 = client.post(f"/api/jobs/{job2_id}/print", json={"printer": ""})
    assert print_res2.status_code == 200
    assert {
        k: print_res2.json()[k] for k in ("status", "job_id", "tag", "printer")
    } == {
        "status": "printed",
        "job_id": job2_id,
        "tag": "#02",
        "printer": "ReadySecondary",
    }
    assert len(spooler.printed_pdf_jobs) == 2
    assert spooler.printed_pdf_jobs[1][0] == "ReadySecondary"


def test_print_explicit_printer_override() -> None:
    """POST /api/jobs/{job_id}/print with explicit printer name sends job to that printer."""
    client, state, spooler = make_test_environment()  # DeskJet is default
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    upload_res = client.post(
        "/api/upload",
        files={"file": ("override.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    assert upload_res.status_code == 200
    job_id = upload_res.json()["job_id"]

    print_res = client.post(
        f"/api/jobs/{job_id}/print", json={"printer": "CustomPrinter"}
    )
    assert print_res.status_code == 200
    assert {k: print_res.json()[k] for k in ("status", "job_id", "tag", "printer")} == {
        "status": "printed",
        "job_id": job_id,
        "tag": "#01",
        "printer": "CustomPrinter",
    }

    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][0] == "CustomPrinter"


def test_print_default_body_auto_selects_printer() -> None:
    """POST /api/jobs/{job_id}/print with empty JSON body defaults to auto idle printer selection."""
    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    upload_res = client.post(
        "/api/upload",
        files={"file": ("default.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    job_id = upload_res.json()["job_id"]

    print_res = client.post(f"/api/jobs/{job_id}/print", json={})
    assert print_res.status_code == 200
    assert len(spooler.printed_pdf_jobs) == 1
    assert spooler.printed_pdf_jobs[0][0] == "LaserJet"


def test_print_auto_printer_502_when_no_printers_available() -> None:
    """POST /api/jobs/{job_id}/print returns 502 when no printers are available."""
    client, state, _ = make_test_environment(printers=[])
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = create_valid_pdf_bytes(1)
    upload_res = client.post(
        "/api/upload",
        files={"file": ("noprinter.pdf", pdf_bytes, "application/pdf")},
        data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
    )
    job_id = upload_res.json()["job_id"]

    print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "auto"})
    assert print_res.status_code == 502
    assert "uygun yazici" in print_res.json()["detail"].lower()
    # Zero-trace: job shredded upon 502 error
    assert state.store.get_job(job_id) is None


def test_frontend_default_duplex_and_bw_settings() -> None:
    """Verify GET /client/mobile/index.html and GET /client/station/index.html (with js/app.js) default to duplex and bw."""
    client, _, _ = make_test_environment()

    for role in ("mobile", "station"):
        html, bundle = _fetch_frontend_bundle(client, role)
        assert 'id="btn-duplex-double"' in html
        assert 'class="toggle-btn active" id="btn-duplex-double"' in html
        assert "let isDuplex = true;" in bundle
        assert 'class="toggle-btn active" id="btn-color-bw"' in html
        assert "let isColor = false;" in bundle


def test_frontend_kiosk_automatic_idle_printer_and_qr_refresh() -> None:
    """Verify GET /client/kiosk/index.html + js/app.js contains findIdlePrinter, job-printer-select, and qrExpiresAt."""
    client, _, _ = make_test_environment()
    _, kiosk_bundle = _fetch_frontend_bundle(client, "kiosk")

    assert "findIdlePrinter" in kiosk_bundle
    assert "job-printer-select" in kiosk_bundle
    assert "qrExpiresAt" in kiosk_bundle
    assert 'cache: "no-store"' in kiosk_bundle


def test_frontend_station_wall_clock_qr_refresh_and_no_store() -> None:
    """Verify GET /client/station/index.html + js/app.js includes qrExpiresAt and cache: 'no-store' dynamic QR refresh logic."""
    client, _, _ = make_test_environment()
    _, station_bundle = _fetch_frontend_bundle(client, "station")

    assert "qrExpiresAt" in station_bundle
    assert 'cache: "no-store"' in station_bundle
    assert "/api/kiosk/qr" in station_bundle


def _create_mixed_pdf_for_server() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    # Page 1: Color
    p1 = doc.new_page(width=200, height=200)
    p1.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(1, 0, 0), fill=(1, 0, 0))
    # Page 2: Grayscale
    p2 = doc.new_page(width=200, height=200)
    p2.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(0, 0, 0), fill=(0.2, 0.2, 0.2))
    # Page 3: Blank white
    doc.new_page(width=200, height=200)
    pdf_bytes = doc.tobytes()
    doc.close()
    return bytes(pdf_bytes)


def test_upload_mixed_pdf_smart_color_true() -> None:
    """Uploading mixed PDF with color=True accurately identifies color and B/W pages."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    pdf_bytes = _create_mixed_pdf_for_server()

    files = {"file": ("presentation.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "color": "true",
        "page_range": "all",
    }
    upload_res = client.post("/api/upload", files=files, data=data)
    assert upload_res.status_code == 200
    res_data = upload_res.json()
    assert res_data["color_pages"] == 1
    assert res_data["bw_pages"] == 2
    assert res_data["page_range"] == "all"

    # Verify /api/jobs list contains smart color breakdown
    jobs_res = client.get("/api/jobs")
    assert jobs_res.status_code == 200
    jobs = jobs_res.json()
    assert len(jobs) == 1
    assert jobs[0]["color_pages"] == 1
    assert jobs[0]["bw_pages"] == 2
    assert jobs[0]["page_range"] == "all"


def test_upload_mixed_pdf_color_false_forces_all_bw() -> None:
    """When customer explicitly chooses S/B (color=False), color_pages is 0 and bw_pages is total selected."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    pdf_bytes = _create_mixed_pdf_for_server()

    files = {"file": ("presentation_bw.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "color": "false",
        "page_range": "all",
    }
    upload_res = client.post("/api/upload", files=files, data=data)
    assert upload_res.status_code == 200
    res_data = upload_res.json()
    assert res_data["color_pages"] == 0
    assert res_data["bw_pages"] == 3
    assert res_data["page_range"] == "all"

    jobs = client.get("/api/jobs").json()
    assert jobs[0]["color_pages"] == 0
    assert jobs[0]["bw_pages"] == 3


def test_upload_mixed_pdf_page_range_smart_color() -> None:
    """Selecting page_range='2-3' on mixed PDF excludes page 1 (color) and yields 0 color, 2 B/W."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    pdf_bytes = _create_mixed_pdf_for_server()

    files = {"file": ("handout.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "color": "true",
        "page_range": "2-3",
    }
    upload_res = client.post("/api/upload", files=files, data=data)
    assert upload_res.status_code == 200
    res_data = upload_res.json()
    assert res_data["color_pages"] == 0
    assert res_data["bw_pages"] == 2
    assert res_data["page_range"] == "2-3"


def test_upload_image_smart_color() -> None:
    """Uploading color and monochrome images correctly sets color_pages and bw_pages."""
    from PIL import Image

    im = Image.new("RGB", (30, 30), (255, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    color_png_bytes = buf.getvalue()

    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    # Upload color image with color=True
    ch1 = client.get("/api/challenge").json()
    nonce1 = solve_pow(ch1["challenge"], ch1["difficulty"])
    res1 = client.post(
        "/api/upload",
        files={"file": ("red.png", color_png_bytes, "image/png")},
        data={
            "token": token,
            "pow_challenge": ch1["challenge"],
            "pow_nonce": nonce1,
            "color": "true",
        },
    )
    assert res1.status_code == 200
    assert res1.json()["color_pages"] == 1
    assert res1.json()["bw_pages"] == 0

    # Cancel to free quota
    client.delete(f"/api/jobs/{res1.json()['job_id']}")

    # Upload same color image with customer choosing color=False (S/B)
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    res2 = client.post(
        "/api/upload",
        files={"file": ("red_as_bw.png", color_png_bytes, "image/png")},
        data={
            "token": token,
            "pow_challenge": ch2["challenge"],
            "pow_nonce": nonce2,
            "color": "false",
        },
    )
    assert res2.status_code == 200
    assert res2.json()["color_pages"] == 0
    assert res2.json()["bw_pages"] == 1


def test_upload_websocket_broadcast_includes_smart_color() -> None:
    """WebSocket job_added broadcast event includes color_pages, bw_pages, and page_range."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    pdf_bytes = _create_mixed_pdf_for_server()

    with client.websocket_connect("/ws/kiosk") as ws:
        res = client.post(
            "/api/upload",
            files={"file": ("flyer.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "color": "true",
                "page_range": "1-2",
            },
        )
        assert res.status_code == 200
        msg = ws.receive_json()
        assert msg["event"] == "job_added"
        assert msg["tag"] == res.json()["tag"]
        assert msg["color_pages"] == 1
        assert msg["bw_pages"] == 1
        assert msg["page_range"] == "1-2"


def test_multi_file_upload_smart_color_breakdown() -> None:
    """Multi-file upload with mixed PDF and color image computes color_pages and bw_pages accurately."""
    from PIL import Image

    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    mixed_pdf = _create_mixed_pdf_for_server()  # 1 color, 2 B/W (3 pages total)
    mono_pdf = create_valid_pdf_bytes(num_pages=1)  # 1 B/W page

    im = Image.new("RGB", (20, 20), (0, 255, 0))  # 1 color image page
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    color_png = buf.getvalue()

    # Case A: color=True -> 2 color, 2 B/W (4 pages total)
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    files = [
        ("files", ("mixed.pdf", mixed_pdf, "application/pdf")),
        ("files", ("green.png", color_png, "image/png")),
    ]
    res_col = client.post(
        "/api/upload",
        files=files,
        data={
            "token": token,
            "pow_challenge": ch["challenge"],
            "pow_nonce": nonce,
            "color": "true",
            "page_range": "all",
        },
    )
    assert res_col.status_code == 200
    col_data = res_col.json()
    assert col_data["color_pages"] == 2
    assert col_data["bw_pages"] == 2
    client.delete(f"/api/jobs/{col_data['job_id']}")

    # Case B: Customer explicitly picks color=False (S/B) -> forces 0 color, 4 B/W
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    files2 = [
        ("files", ("mixed.pdf", mixed_pdf, "application/pdf")),
        ("files", ("green.png", color_png, "image/png")),
    ]
    res_bw = client.post(
        "/api/upload",
        files=files2,
        data={
            "token": token,
            "pow_challenge": ch2["challenge"],
            "pow_nonce": nonce2,
            "color": "false",
            "page_range": "all",
        },
    )
    assert res_bw.status_code == 200
    bw_data = res_bw.json()
    assert bw_data["color_pages"] == 0
    assert bw_data["bw_pages"] == 4
    client.delete(f"/api/jobs/{bw_data['job_id']}")

    # Case C: Page range on merged document (pages 2-4 -> mixed page 2 (B/W), mixed page 3 (B/W), green.png (Color))
    ch3 = client.get("/api/challenge").json()
    nonce3 = solve_pow(ch3["challenge"], ch3["difficulty"])
    files3 = [
        ("files", ("mixed.pdf", mixed_pdf, "application/pdf")),
        ("files", ("green.png", color_png, "image/png")),
        ("files", ("mono.pdf", mono_pdf, "application/pdf")),
    ]
    res_range = client.post(
        "/api/upload",
        files=files3,
        data={
            "token": token,
            "pow_challenge": ch3["challenge"],
            "pow_nonce": nonce3,
            "color": "true",
            "page_range": "2-4",
        },
    )
    assert res_range.status_code == 200
    range_data = res_range.json()
    assert range_data["color_pages"] == 1
    assert range_data["bw_pages"] == 2
    assert range_data["page_range"] == "2-4"


def _create_4page_mixed_pdf() -> bytes:
    """Create a 4-page PDF: Page 1 color, Page 2 bw, Page 3 bw, Page 4 blank."""
    import pymupdf

    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(1, 0, 0), fill=(1, 0, 0))
    p2 = doc.new_page(width=595, height=842)
    p2.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(0, 0, 0), fill=(0.3, 0.3, 0.3))
    p3 = doc.new_page(width=595, height=842)
    p3.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
    doc.new_page(width=595, height=842)
    pdf_bytes = doc.tobytes()
    doc.close()
    return bytes(pdf_bytes)


def test_upload_and_print_with_print_layout_options() -> None:
    """Upload with paper_size='A3', orientation='landscape', nup=2 on 4-page mixed PDF verifies accounting, response, and printed PDF."""
    import pymupdf

    client, state, spooler = make_test_environment()
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    pdf_bytes = _create_4page_mixed_pdf()

    files = {"file": ("report_mixed.pdf", pdf_bytes, "application/pdf")}
    data = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "color": "true",
        "page_range": "all",
        "paper_size": "A3",
        "orientation": "landscape",
        "nup": "2",
    }
    upload_res = client.post("/api/upload", files=files, data=data)
    assert upload_res.status_code == 200
    res_data = upload_res.json()
    assert res_data["paper_size"] == "A3"
    assert res_data["orientation"] == "landscape"
    assert res_data["nup"] == 2
    assert res_data["color_pages"] == 1
    assert res_data["bw_pages"] == 1
    assert res_data["color_pages"] + res_data["bw_pages"] == 2

    # Check /api/jobs
    jobs_res = client.get("/api/jobs")
    assert jobs_res.status_code == 200
    jobs = jobs_res.json()
    assert len(jobs) == 1
    job_item = jobs[0]
    assert job_item["paper_size"] == "A3"
    assert job_item["orientation"] == "landscape"
    assert job_item["nup"] == 2
    assert job_item["color_pages"] == 1
    assert job_item["bw_pages"] == 1

    # Print the job
    job_id = res_data["job_id"]
    print_res = client.post(f"/api/jobs/{job_id}/print")
    assert print_res.status_code == 200
    assert print_res.json()["status"] == "printed"

    # Verify mock spooler received the 2-sheet N-up PDF with A3 landscape dimensions
    assert len(spooler.printed_pdf_jobs) == 1
    (
        _target_p,
        _title,
        printed_bytes,
        _is_col,
        _dpi,
        _duplex,
    ) = spooler.printed_pdf_jobs[0]
    doc = pymupdf.open(stream=printed_bytes, filetype="pdf")
    try:
        assert len(doc) == 2  # 4 pages composited 2-up -> exactly 2 output sheets!
        assert round(doc[0].rect.width) == 1191
        assert round(doc[0].rect.height) == 842
    finally:
        doc.close()


def test_upload_invalid_print_layout_params() -> None:
    """Upload with invalid nup or paper_size returns HTTP 400."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    pdf_bytes = create_valid_pdf_bytes(1)

    # Invalid nup = 3
    ch1 = client.get("/api/challenge").json()
    nonce1 = solve_pow(ch1["challenge"], ch1["difficulty"])
    res_nup3 = client.post(
        "/api/upload",
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch1["challenge"],
            "pow_nonce": nonce1,
            "nup": "3",
        },
    )
    assert res_nup3.status_code == 400
    assert "Unsupported nup value" in res_nup3.json()["detail"]

    # Invalid paper_size = A5
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    res_a5 = client.post(
        "/api/upload",
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch2["challenge"],
            "pow_nonce": nonce2,
            "paper_size": "A5",
        },
    )
    assert res_a5.status_code == 400
    assert "Unsupported paper_size" in res_a5.json()["detail"]

    # Invalid orientation = diagonal
    ch3 = client.get("/api/challenge").json()
    nonce3 = solve_pow(ch3["challenge"], ch3["difficulty"])
    res_orient = client.post(
        "/api/upload",
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch3["challenge"],
            "pow_nonce": nonce3,
            "orientation": "diagonal",
        },
    )
    assert res_orient.status_code == 400
    assert "Unsupported orientation" in res_orient.json()["detail"]


def test_upload_nup_color_false_divides_bw_pages() -> None:
    """When color=False, N-up (2 or 4) properly chunks/divides bw_pages into physical sheets."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()
    pdf_8pages = create_valid_pdf_bytes(8)

    # 8 pages, color=False, nup=2 -> color_pages = 0, bw_pages = 4
    ch1 = client.get("/api/challenge").json()
    nonce1 = solve_pow(ch1["challenge"], ch1["difficulty"])
    res_nup2 = client.post(
        "/api/upload",
        files={"file": ("lecture_8p.pdf", pdf_8pages, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch1["challenge"],
            "pow_nonce": nonce1,
            "color": "false",
            "page_range": "all",
            "nup": "2",
        },
    )
    assert res_nup2.status_code == 200
    data2 = res_nup2.json()
    assert data2["color_pages"] == 0
    assert data2["bw_pages"] == 4
    assert data2["nup"] == 2
    client.delete(f"/api/jobs/{data2['job_id']}")

    # 8 pages, color=False, nup=4 -> color_pages = 0, bw_pages = 2
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    res_nup4 = client.post(
        "/api/upload",
        files={"file": ("lecture_8p.pdf", pdf_8pages, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch2["challenge"],
            "pow_nonce": nonce2,
            "color": "false",
            "page_range": "all",
            "nup": "4",
        },
    )
    assert res_nup4.status_code == 200
    data4 = res_nup4.json()
    assert data4["color_pages"] == 0
    assert data4["bw_pages"] == 2
    assert data4["nup"] == 4
    client.delete(f"/api/jobs/{data4['job_id']}")

    # 7 pages (odd count), color=False, nup=2 -> ceil(7/2) = 4 physical sheets
    pdf_7pages = create_valid_pdf_bytes(7)
    ch3 = client.get("/api/challenge").json()
    nonce3 = solve_pow(ch3["challenge"], ch3["difficulty"])
    res_nup2_odd = client.post(
        "/api/upload",
        files={"file": ("lecture_7p.pdf", pdf_7pages, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch3["challenge"],
            "pow_nonce": nonce3,
            "color": "false",
            "page_range": "all",
            "nup": "2",
        },
    )
    assert res_nup2_odd.status_code == 200
    data7 = res_nup2_odd.json()
    assert data7["color_pages"] == 0
    assert data7["bw_pages"] == 4


def test_preview_endpoint_pdf_and_nup_zero_trace() -> None:
    """POST /api/preview renders live sheet preview with layout and smart color breakdown with zero store persistence."""
    import pymupdf

    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    # Create 4-page mixed PDF: Page 1 color, Page 2 grayscale, Page 3 grayscale, Page 4 blank white
    doc = pymupdf.open()
    p1 = doc.new_page(width=200, height=200)
    p1.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(1, 0, 0), fill=(1, 0, 0))
    p2 = doc.new_page(width=200, height=200)
    p2.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(0, 0, 0), fill=(0.2, 0.2, 0.2))
    p3 = doc.new_page(width=200, height=200)
    p3.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
    doc.new_page(width=200, height=200)
    pdf_4pages = doc.tobytes()
    doc.close()

    res = client.post(
        "/api/preview",
        files={"file": ("lecture_mixed.pdf", bytes(pdf_4pages), "application/pdf")},
        data={
            "token": token,
            "color": "true",
            "page_range": "all",
            "paper_size": "A4",
            "orientation": "auto",
            "nup": "2",
            "max_preview_pages": "6",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["total_document_pages"] == 4
    assert data["total_sheets"] == 2
    assert data["color_pages"] == 1
    assert data["bw_pages"] == 1
    assert data["paper_size"] == "A4"
    assert data["orientation"] == "auto"
    assert data["nup"] == 2
    previews = data["previews"]
    assert len(previews) == 2
    for item in previews:
        assert item["width"] > 0
        assert item["height"] > 0
        png_bytes = base64.b64decode(item["image_base64"])
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    # Zero-trace: Nothing is added to ephemeral memory store
    assert len(state.store.list_jobs()) == 0


def test_preview_endpoint_invalid_token_rejected() -> None:
    """POST /api/preview rejects invalid session token with HTTP 403."""
    client, _, _ = make_test_environment()
    pdf_1page = create_valid_pdf_bytes(1)

    res = client.post(
        "/api/preview",
        files={"file": ("test.pdf", pdf_1page, "application/pdf")},
        data={
            "token": "invalid-expired-or-forged-token",
            "color": "false",
            "page_range": "all",
        },
    )
    assert res.status_code == 403
    assert (
        "Karekodun süresi doldu" in res.json()["detail"]
        or "Invalid or expired QR token" in res.json()["detail"]
    )


def test_preview_endpoint_png_image() -> None:
    """POST /api/preview converts single PNG in RAM to A4 PDF, previews, and preserves zero store persistence."""
    from PIL import Image

    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    im = Image.new("RGB", (60, 60), color=(255, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    # Color PNG preview
    res_col = client.post(
        "/api/preview",
        files={"file": ("photo.png", png_bytes, "image/png")},
        data={
            "token": token,
            "color": "true",
            "paper_size": "A4",
            "orientation": "auto",
            "nup": "1",
        },
    )
    assert res_col.status_code == 200
    data_col = res_col.json()
    assert data_col["total_document_pages"] == 1
    assert data_col["total_sheets"] == 1
    assert data_col["color_pages"] == 1
    assert data_col["bw_pages"] == 0
    assert len(data_col["previews"]) == 1
    assert base64.b64decode(data_col["previews"][0]["image_base64"]).startswith(
        b"\x89PNG\r\n\x1a\n"
    )

    # Grayscale/monochrome mode with color=False
    res_bw = client.post(
        "/api/preview",
        files={"file": ("photo.png", png_bytes, "image/png")},
        data={
            "token": token,
            "color": "false",
            "paper_size": "A4",
            "orientation": "auto",
            "nup": "1",
        },
    )
    assert res_bw.status_code == 200
    data_bw = res_bw.json()
    assert data_bw["total_document_pages"] == 1
    assert data_bw["total_sheets"] == 1
    assert data_bw["color_pages"] == 0
    assert data_bw["bw_pages"] == 1
    assert len(data_bw["previews"]) == 1

    # Zero store persistence
    assert len(state.store.list_jobs()) == 0


def test_preview_endpoint_docx_and_pptx() -> None:
    """POST /api/preview converts DOCX and PPTX in RAM to PDF and returns valid sheet previews."""
    from tests.test_office_converter import build_docx_in_ram, build_pptx_in_ram

    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    docx_bytes = build_docx_in_ram(["DOCX Preview Paragraph 1", "Paragraph 2"])
    pptx_bytes = build_pptx_in_ram([("Slide 1", "Body 1"), ("Slide 2", "Body 2")])

    # DOCX Preview
    res_docx = client.post(
        "/api/preview",
        files={
            "file": (
                "report.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={
            "token": token,
            "color": "false",
            "paper_size": "A4",
            "orientation": "portrait",
            "nup": "1",
        },
    )
    assert res_docx.status_code == 200
    docx_data = res_docx.json()
    assert docx_data["total_document_pages"] >= 1
    assert docx_data["total_sheets"] >= 1
    assert len(docx_data["previews"]) >= 1
    assert base64.b64decode(docx_data["previews"][0]["image_base64"]).startswith(
        b"\x89PNG\r\n\x1a\n"
    )

    # PPTX Preview
    res_pptx = client.post(
        "/api/preview",
        files={
            "file": (
                "slides.pptx",
                pptx_bytes,
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
        data={
            "token": token,
            "color": "false",
            "paper_size": "A4",
            "orientation": "landscape",
            "nup": "2",
        },
    )
    assert res_pptx.status_code == 200
    pptx_data = res_pptx.json()
    assert pptx_data["total_document_pages"] == 2
    assert pptx_data["total_sheets"] == 1  # 2 slides on 1 sheet with nup=2!
    assert len(pptx_data["previews"]) == 1
    assert base64.b64decode(pptx_data["previews"][0]["image_base64"]).startswith(
        b"\x89PNG\r\n\x1a\n"
    )

    # Zero store persistence
    assert len(state.store.list_jobs()) == 0


def test_preview_duplex_physical_sheets_calculation() -> None:
    """POST /api/preview with duplex=True computes physical sheet count and total_faces."""
    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    pdf_22p = create_valid_pdf_bytes(22)

    # 1. 22 pages, simplex (duplex=False), 1-up -> 22 sheets, 22 faces
    res_simplex = client.post(
        "/api/preview",
        files={"file": ("doc22.pdf", pdf_22p, "application/pdf")},
        data={"token": token, "color": "false", "duplex": "false", "nup": "1"},
    )
    assert res_simplex.status_code == 200
    d_simplex = res_simplex.json()
    assert d_simplex["total_document_pages"] == 22
    assert d_simplex["total_faces"] == 22
    assert d_simplex["total_sheets"] == 22
    assert d_simplex["bw_pages"] == 22
    assert d_simplex["color_pages"] == 0

    # 2. 22 pages, duplex=True, 1-up -> 11 physical sheets, 22 faces
    res_duplex = client.post(
        "/api/preview",
        files={"file": ("doc22.pdf", pdf_22p, "application/pdf")},
        data={"token": token, "color": "false", "duplex": "true", "nup": "1"},
    )
    assert res_duplex.status_code == 200
    d_duplex = res_duplex.json()
    assert d_duplex["total_document_pages"] == 22
    assert d_duplex["total_faces"] == 22
    assert d_duplex["total_sheets"] == 11
    assert d_duplex["bw_pages"] == 11
    assert d_duplex["color_pages"] == 0

    # 3. 22 pages, duplex=True, 2-up -> 6 physical sheets, 11 faces
    res_d2up = client.post(
        "/api/preview",
        files={"file": ("doc22.pdf", pdf_22p, "application/pdf")},
        data={"token": token, "color": "false", "duplex": "true", "nup": "2"},
    )
    assert res_d2up.status_code == 200
    d_d2up = res_d2up.json()
    assert d_d2up["total_document_pages"] == 22
    assert d_d2up["total_faces"] == 11
    assert d_d2up["total_sheets"] == 6
    assert d_d2up["bw_pages"] == 6
    assert d_d2up["color_pages"] == 0

    # 4. 22 pages, duplex=False, 2-up (simplex 2-up) -> 11 physical sheets, 11 faces
    res_s2up = client.post(
        "/api/preview",
        files={"file": ("doc22.pdf", pdf_22p, "application/pdf")},
        data={"token": token, "color": "false", "duplex": "false", "nup": "2"},
    )
    assert res_s2up.status_code == 200
    d_s2up = res_s2up.json()
    assert d_s2up["total_document_pages"] == 22
    assert d_s2up["total_faces"] == 11
    assert d_s2up["total_sheets"] == 11
    assert d_s2up["bw_pages"] == 11
    assert d_s2up["color_pages"] == 0

    # 5. 22 pages with page_range="1-4", duplex=True, 1-up -> 2 physical sheets, 4 faces
    res_range = client.post(
        "/api/preview",
        files={"file": ("doc22.pdf", pdf_22p, "application/pdf")},
        data={
            "token": token,
            "color": "false",
            "duplex": "true",
            "nup": "1",
            "page_range": "1-4",
        },
    )
    assert res_range.status_code == 200
    d_range = res_range.json()
    assert d_range["total_document_pages"] == 22
    assert d_range["total_faces"] == 4
    assert d_range["total_sheets"] == 2
    assert d_range["bw_pages"] == 2
    assert d_range["color_pages"] == 0


def test_upload_duplex_physical_sheets_and_smart_color() -> None:
    """POST /api/upload with duplex=True stores physical sheets in color_pages and bw_pages."""
    import pymupdf

    client, state, _ = make_test_environment()
    token = state.qr_manager.current_token()

    # 1. 22-page B/W PDF with duplex=True -> 11 bw_pages
    pdf_22p = create_valid_pdf_bytes(22)
    ch1 = client.get("/api/challenge").json()
    nonce1 = solve_pow(ch1["challenge"], ch1["difficulty"])
    res1 = client.post(
        "/api/upload",
        files={"file": ("handout22.pdf", pdf_22p, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch1["challenge"],
            "pow_nonce": nonce1,
            "duplex": "true",
            "color": "false",
            "nup": "1",
        },
    )
    assert res1.status_code == 200
    r1 = res1.json()
    assert r1["bw_pages"] == 11
    assert r1["color_pages"] == 0
    assert r1["total_faces"] == 22
    assert r1["total_sheets"] == 11
    job1_id = r1["job_id"]

    jobs = client.get("/api/jobs").json()
    j1 = next(j for j in jobs if j["job_id"] == job1_id)
    assert j1["pages"] == 22
    assert j1["total_faces"] == 22
    assert j1["duplex"] is True
    assert j1["bw_pages"] == 11
    assert j1["color_pages"] == 0
    assert j1["total_sheets"] == 11
    client.delete(f"/api/jobs/{job1_id}")

    # 2. 22-page B/W PDF with duplex=True, nup=2 -> 6 bw_pages
    ch2 = client.get("/api/challenge").json()
    nonce2 = solve_pow(ch2["challenge"], ch2["difficulty"])
    res2 = client.post(
        "/api/upload",
        files={"file": ("handout22.pdf", pdf_22p, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch2["challenge"],
            "pow_nonce": nonce2,
            "duplex": "true",
            "color": "false",
            "nup": "2",
        },
    )
    assert res2.status_code == 200
    r2 = res2.json()
    assert r2["bw_pages"] == 6
    assert r2["color_pages"] == 0
    assert r2["total_faces"] == 11
    assert r2["total_sheets"] == 6
    client.delete(f"/api/jobs/{r2['job_id']}")

    # 3. 4-page PDF with Page 1 color, Page 2 BW, Page 3 BW, Page 4 BW
    # Duplex=True: Sheet 1 (pages 1-2) has color -> 1 color sheet; Sheet 2 (pages 3-4) is all BW -> 1 BW sheet
    doc = pymupdf.open()
    p1 = doc.new_page(width=100, height=100)
    p1.draw_rect(pymupdf.Rect(10, 10, 50, 50), color=(1, 0, 0), fill=(1, 0, 0))
    for _ in range(3):
        p_bw = doc.new_page(width=100, height=100)
        p_bw.draw_rect(pymupdf.Rect(10, 10, 50, 50), color=(0, 0, 0), fill=(0, 0, 0))
    pdf_mixed = doc.tobytes()
    doc.close()

    ch3 = client.get("/api/challenge").json()
    nonce3 = solve_pow(ch3["challenge"], ch3["difficulty"])
    res3 = client.post(
        "/api/upload",
        files={"file": ("mixed4.pdf", bytes(pdf_mixed), "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch3["challenge"],
            "pow_nonce": nonce3,
            "duplex": "true",
            "color": "true",
            "nup": "1",
        },
    )
    assert res3.status_code == 200
    r3 = res3.json()
    assert r3["color_pages"] == 1
    assert r3["bw_pages"] == 1
    assert r3["color_pages"] + r3["bw_pages"] == 2
    client.delete(f"/api/jobs/{r3['job_id']}")

    # 4. 22-page B/W PDF with duplex=True, page_range='1-4' -> 2 bw_pages, 4 total_faces
    ch4 = client.get("/api/challenge").json()
    nonce4 = solve_pow(ch4["challenge"], ch4["difficulty"])
    res4 = client.post(
        "/api/upload",
        files={"file": ("range22.pdf", pdf_22p, "application/pdf")},
        data={
            "token": token,
            "pow_challenge": ch4["challenge"],
            "pow_nonce": nonce4,
            "duplex": "true",
            "color": "false",
            "nup": "1",
            "page_range": "1-4",
        },
    )
    assert res4.status_code == 200
    r4 = res4.json()
    assert r4["bw_pages"] == 2
    assert r4["color_pages"] == 0
    assert r4["total_faces"] == 4
    assert r4["total_sheets"] == 2
    job4_id = r4["job_id"]

    jobs = client.get("/api/jobs").json()
    j4 = next(j for j in jobs if j["job_id"] == job4_id)
    assert j4["pages"] == 22
    assert j4["total_faces"] == 4
    assert j4["bw_pages"] == 2
    assert j4["color_pages"] == 0
    assert j4["total_sheets"] == 2
    assert j4["page_range"] == "1-4"
    client.delete(f"/api/jobs/{job4_id}")


def test_frontend_duplex_preview_and_kiosk_pricing_elements() -> None:
    """Verify frontend code transmits duplex to /api/preview and kiosk uses physical sheets for price calculation."""
    client, _, _ = make_test_environment()

    # Mobile & Station
    for role in ("mobile", "station"):
        _, bundle = _fetch_frontend_bundle(client, role)
        assert 'formData.append("duplex", isDuplex);' in bundle

    # Kiosk
    _, kiosk_bundle = _fetch_frontend_bundle(client, "kiosk")
    assert (
        "const fallbackSheetsPerCopy = job.duplex ? Math.ceil(rawFacesPerCopy / 2)"
        " : rawFacesPerCopy;" in kiosk_bundle
    )
    assert "sheetsPerCopy = colorPages + bwPages;" in kiosk_bundle
    assert "printedSheets = sheetsPerCopy * copiesCount;" in kiosk_bundle
    assert "totalFaces = facesPerCopy * copiesCount;" in kiosk_bundle


def test_frontend_camscanner_and_kiosk_z_report_elements() -> None:
    """Verify CamScanner toolbar in mobile/station and Z-Report modal console in kiosk."""
    client, _, _ = make_test_environment()

    # 1 & 2. Mobile and Station interface checks
    for role in ("mobile", "station"):
        html, bundle = _fetch_frontend_bundle(client, role)
        assert 'id="camscanner-panel"' in html
        assert 'data-filter="bw_binarize"' in html
        assert 'data-filter="grayscale"' in html
        assert 'data-filter="color_enhanced"' in html
        assert 'data-filter="original"' in html
        assert 'id="btn-rotate-img"' in html
        assert 'id="btn-crop-open"' in html
        assert 'id="crop-modal"' in html
        assert 'formData.append("image_filter", selectedImageFilter);' in bundle
        assert 'formData.append("rotation", String(selectedRotation));' in bundle
        assert 'formData.append("crop_box", JSON.stringify(selectedCropBox));' in bundle

    # 3. Kiosk Z-Report interface checks
    k_html, k_bundle = _fetch_frontend_bundle(client, "kiosk")
    assert 'id="btnEndOfDayClosure"' in k_html
    assert 'id="page-closure"' in k_html
    assert 'id="unclosedDayBanner"' in k_html
    assert 'id="closureConfirmModal"' in k_html
    assert "/api/kiosk/accounting/closure/status" in k_bundle

    assert 'id="zReportModal"' in k_html
    assert 'id="zStatRevenue"' in k_html
    assert 'id="zStatJobs"' in k_html
    assert 'id="zStatSheets"' in k_html
    assert 'id="hourlyBarsGrid"' in k_html
    assert 'id="zReceiptText"' in k_html
    assert 'id="btnPrintZReport"' in k_html
    assert 'id="btnExportCsv"' in k_html
    assert "/api/kiosk/accounting/report" in k_bundle
    assert "/api/kiosk/accounting/export?format=csv" in k_bundle


def test_tunnel_is_dead_detection(tmp_path) -> None:
    """_tunnel_is_dead detects revoked quick tunnels via cloudflared log tail."""
    from server.tunnel import TunnelManager

    missing_log = tmp_path / "missing.log"
    assert TunnelManager._tunnel_is_dead(missing_log) is False

    log_file = tmp_path / "tunnel.log"
    log_file.write_text(
        '{"level":"info","message":"Registered tunnel connection"}\n',
        encoding="utf-8",
    )
    assert TunnelManager._tunnel_is_dead(log_file) is False

    log_file.write_text(
        '{"level":"info","message":"Registered tunnel connection"}\n'
        '{"level":"error","error":"Unauthorized: Tunnel not found"}\n',
        encoding="utf-8",
    )
    assert TunnelManager._tunnel_is_dead(log_file) is True

    log_file.write_text(
        '{"level":"error","error":"Unauthorized: Tunnel not found"}\n'
        '{"level":"info","message":"Registered tunnel connection"}\n',
        encoding="utf-8",
    )
    assert TunnelManager._tunnel_is_dead(log_file) is False


def test_kiosk_tunnel_status_endpoint() -> None:
    """GET /api/kiosk/tunnel reports the current public base URL."""
    from fastapi.testclient import TestClient

    from server.app import app
    from server.routes import get_state

    client = TestClient(app)
    state = get_state()
    previous = state.public_base_url
    try:
        state.public_base_url = None
        res = client.get("/api/kiosk/tunnel")
        assert res.status_code == 200
        assert res.json() == {"public_base_url": None}

        state.public_base_url = "https://abc.trycloudflare.com"
        res = client.get("/api/kiosk/tunnel")
        assert res.json() == {"public_base_url": "https://abc.trycloudflare.com"}
    finally:
        state.public_base_url = previous


def test_kiosk_update_job_settings_direct() -> None:
    """PATCH /api/kiosk/jobs/{job_id}/settings updates direct fields and recalculates sheets."""
    client, state, _ = make_test_environment()
    try:
        pdf_bytes = create_valid_pdf_bytes(6)
        job = state.store.add_job(
            filename="lecture.pdf",
            data=pdf_bytes,
            copies=1,
            color=False,
            page_range="all",
            file_type="pdf",
            duplex=False,
            bw_pages=6,
            color_pages=0,
            total_faces=6,
        )
        job.pages = 6
        state.job_pages[job.job_id] = 6

        resp = client.patch(
            f"/api/kiosk/jobs/{job.job_id}/settings",
            json={
                "copies": 3,
                "duplex": True,
                "page_range": "1-4",
                "orientation": "landscape",
                "paper_size": "A3",
                "nup": 2,
            },
        )
        assert resp.status_code == 200
        updated = resp.json()
        assert updated["copies"] == 3
        assert updated["duplex"] is True
        assert updated["page_range"] == "1-4"
        assert updated["orientation"] == "landscape"
        assert updated["paper_size"] == "A3"
        assert updated["nup"] == 2
        assert updated["total_faces"] == 2
        assert updated["bw_pages"] == 1
        assert updated["total_sheets"] == 1

        # Invalid page_range -> 400
        resp_bad = client.patch(
            f"/api/kiosk/jobs/{job.job_id}/settings",
            json={"page_range": "1-10"},
        )
        assert resp_bad.status_code == 400

        # Non-existent job -> 404
        resp_404 = client.patch(
            "/api/kiosk/jobs/nonexistent-id/settings",
            json={"copies": 2},
        )
        assert resp_404.status_code == 404
    finally:
        reset_state()


def test_tunnel_isolation_blocks_kiosk_and_allows_mobile() -> None:
    """Requests carrying Cloudflare Tunnel headers cannot access kiosk routes/WS but can access mobile routes."""
    import pytest
    from starlette.websockets import WebSocketDisconnect

    client, state, _ = make_test_environment()
    try:
        tunnel_headers = {"CF-Connecting-IP": "203.0.113.42", "CF-Ray": "89abcdef-IST"}

        # Blocked kiosk pages and APIs -> 403 (including bypass variants)
        for method, path in (
            ("GET", "/"),
            ("GET", "/kiosk"),
            ("GET", "/kiosk/"),
            ("GET", "//kiosk"),
            ("GET", "/client/kiosk/index.html"),
            ("GET", "/client//kiosk/index.html"),
            ("GET", "/client/KIOSK/index.html"),
            ("GET", "/client/Kiosk/js/app.js"),
            ("GET", "/api/jobs"),
            ("GET", "/api/bundles"),
            ("POST", "/api/kiosk/config"),
            ("POST", "/api/kiosk/qr"),
            ("GET", "/api/kiosk/QR"),
            ("GET", "/api/kiosk/supplies"),
            ("GET", "/api/kiosk/accounting/report"),
        ):
            res = client.request(method, path, headers=tunnel_headers)
            assert res.status_code == 403, f"Expected 403 for {method} {path}"
            assert (
                res.json()["detail"] == "Kiosk endpoints are restricted to local LAN."
            )

        # Raw ASGI bypass checks (without httpx client-side URL normalization)
        async def _call_asgi_raw(raw_path: str) -> int:
            status_code = 0
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": raw_path,
                "raw_path": raw_path.encode("ascii"),
                "query_string": b"",
                "headers": [
                    (b"host", b"testserver"),
                    (b"cf-connecting-ip", b"203.0.113.42"),
                    (b"cf-ray", b"89abcdef-IST"),
                ],
                "client": ("127.0.0.1", 12345),
                "server": ("testserver", 80),
            }

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message: dict[str, Any]) -> None:
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = message["status"]

            await client.app(scope, receive, send)
            return status_code

        for raw_bypass in (
            "/client/./kiosk/index.html",
            "/client/mobile/../kiosk/index.html",
            "/client/%6biosk/index.html",
            "/client\\kiosk/index.html",
            "/api/kiosk/../kiosk/qr",
        ):
            assert asyncio.run(_call_asgi_raw(raw_bypass)) == 403, (
                f"Expected 403 for raw ASGI path {raw_bypass}"
            )

        # Blocked WebSocket /ws/kiosk -> 1008
        with (
            pytest.raises(WebSocketDisconnect) as exc_info,
            client.websocket_connect("/ws/kiosk", headers=tunnel_headers),
        ):
            pass
        assert exc_info.value.code == 1008
        assert len(state.ws_manager.active_connections) == 0

        # Allowed mobile endpoints & GET /api/kiosk/qr -> 200 (or 307 redirect)
        res_mobile = client.get(
            "/mobile", headers=tunnel_headers, follow_redirects=False
        )
        assert res_mobile.status_code == 307

        res_qr = client.get("/api/kiosk/qr", headers=tunnel_headers)
        assert res_qr.status_code == 200
        token = res_qr.json()["token"]

        pdf_bytes = create_valid_pdf_bytes(1)
        res_preview = client.post(
            "/api/preview",
            headers=tunnel_headers,
            files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
            data={"token": token},
        )
        assert res_preview.status_code == 200

        ch = client.get("/api/challenge", headers=tunnel_headers).json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])
        res_upload = client.post(
            "/api/upload",
            headers=tunnel_headers,
            files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res_upload.status_code == 200
    finally:
        reset_state()


def test_tunnel_clients_get_distinct_quota_slots() -> None:
    """Distinct CF-Connecting-IP clients receive separate quota slots and cannot hijack each other."""
    client, state, _ = make_test_environment()
    try:
        token = state.qr_manager.current_token()
        pdf_bytes = create_valid_pdf_bytes(1)
        headers_a = {"CF-Connecting-IP": "198.51.100.10"}
        headers_b = {"CF-Connecting-IP": "198.51.100.20"}

        # Client A uploads 1st job -> 200
        ch1 = client.get("/api/challenge", headers=headers_a).json()
        res_a1 = client.post(
            "/api/upload",
            headers=headers_a,
            files={"file": ("a1.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch1["challenge"],
                "pow_nonce": solve_pow(ch1["challenge"], ch1["difficulty"]),
            },
        )
        assert res_a1.status_code == 200
        assert state.quota_manager.active_count("198.51.100.10") == 1

        # Client A second concurrent upload -> 429 (max_active=1)
        ch2 = client.get("/api/challenge", headers=headers_a).json()
        res_a2 = client.post(
            "/api/upload",
            headers=headers_a,
            files={"file": ("a2.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch2["challenge"],
                "pow_nonce": solve_pow(ch2["challenge"], ch2["difficulty"]),
            },
        )
        assert res_a2.status_code == 429

        # Client B (different CF-Connecting-IP) uploads concurrently -> 200
        ch3 = client.get("/api/challenge", headers=headers_b).json()
        res_b1 = client.post(
            "/api/upload",
            headers=headers_b,
            files={"file": ("b1.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch3["challenge"],
                "pow_nonce": solve_pow(ch3["challenge"], ch3["difficulty"]),
            },
        )
        assert res_b1.status_code == 200
        assert state.quota_manager.active_count("198.51.100.20") == 1
        assert state.job_clients[res_a1.json()["job_id"]] == "198.51.100.10"
        assert state.job_clients[res_b1.json()["job_id"]] == "198.51.100.20"
    finally:
        reset_state()


def test_ws_broadcasts_job_failed_not_printed_on_spooler_error() -> None:
    """When spooler fails, WS receives 'job_failed' and never receives 'job_printed' or 'job_done'."""
    client, state, _ = make_test_environment(spooler_fail=True)
    try:
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])
        pdf_bytes = create_valid_pdf_bytes(1)

        with client.websocket_connect("/ws/kiosk") as ws:
            up_res = client.post(
                "/api/upload",
                files={"file": ("fail_ws.pdf", pdf_bytes, "application/pdf")},
                data={
                    "token": token,
                    "pow_challenge": ch["challenge"],
                    "pow_nonce": nonce,
                },
            )
            assert up_res.status_code == 200
            added_msg = ws.receive_json()
            assert added_msg["event"] == "job_added"

            job_id = up_res.json()["job_id"]
            tag = up_res.json()["tag"]

            print_res = client.post(
                f"/api/jobs/{job_id}/print", json={"printer": "DeskJet"}
            )
            assert print_res.status_code == 502

            fail_msg = ws.receive_json()
            assert fail_msg == {"event": "job_failed", "tag": tag, "job_id": job_id}
            assert state.store.get_job(job_id) is None
    finally:
        reset_state()


def test_cleanup_expired_bundle_releases_quota_once_and_cleans_maps() -> None:
    """AppState.cleanup_expired releases quota only once per expired bundle without touching other active jobs."""
    _client, state, _ = make_test_environment()
    try:
        state.quota_manager = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=5)
        now = time.time()
        client_id = "198.51.100.55"

        # 3-file expired bundle sharing one quota reservation
        bundle_jobs = []
        for idx in range(3):
            j = state.store.add_job(
                f"bundle_{idx}.pdf",
                b"%PDF-1.4 data",
                created_at=now - 200.0,
                bundle_id="bnd-exp-1",
            )
            state.job_clients[j.job_id] = client_id
            state.job_pages[j.job_id] = 1
            bundle_jobs.append(j)
        state.quota_manager.check_and_reserve(client_id, 100)

        # 1 active standalone job from the same client
        active_job = state.store.add_job(
            "active.pdf",
            b"%PDF-1.4 active",
            created_at=now,
        )
        state.job_clients[active_job.job_id] = client_id
        state.job_pages[active_job.job_id] = 1
        state.quota_manager.check_and_reserve(client_id, 100)

        assert state.quota_manager.active_count(client_id) == 2

        expired_count = state.cleanup_expired(ttl_seconds=180.0)
        assert expired_count == 3
        for bj in bundle_jobs:
            assert bj.job_id not in state.job_clients
            assert bj.job_id not in state.job_pages
            assert bj.is_shredded

        # Quota released ONCE for the 3-file bundle -> active job's slot remains (1)
        assert state.quota_manager.active_count(client_id) == 1
        assert active_job.job_id in state.job_clients
    finally:
        reset_state()


def test_print_batch_empty_job_ids_and_custom_pricing() -> None:
    """print-batch with job_ids=[] prints 0 jobs; custom unit prices & payment_method propagate."""
    client, state, spooler = make_test_environment()
    try:
        pdf_bytes = create_valid_pdf_bytes(1)
        j1 = state.store.add_job(
            filename="bw_doc.pdf",
            data=pdf_bytes,
            file_type="pdf",
            bw_pages=2,
            color_pages=0,
            total_faces=2,
        )
        j1.pages = 2
        j2 = state.store.add_job(
            filename="col_doc.pdf",
            data=pdf_bytes,
            file_type="pdf",
            color=True,
            bw_pages=0,
            color_pages=1,
            total_faces=1,
        )
        j2.pages = 1

        # Empty job_ids list must NOT print the entire queue
        res_empty = client.post(
            "/api/kiosk/jobs/print-batch",
            json={"job_ids": []},
        )
        assert res_empty.status_code == 200
        assert res_empty.json()["printed_count"] == 0
        assert res_empty.json()["job_ids"] == []
        assert len(state.store.list_jobs()) == 2
        assert len(spooler.printed_pdf_jobs) == 0

        # Batch print with custom unit prices and payment_method='card'
        res_batch = client.post(
            "/api/kiosk/jobs/print-batch",
            json={
                "target": "all",
                "unit_price_bw": 2.25,
                "unit_price_color": 8.0,
                "payment_method": "card",
            },
        )
        assert res_batch.status_code == 200
        assert res_batch.json()["printed_count"] == 2
        assert len(state.store.list_jobs()) == 0

        history = state.accounting.get_history(limit=10)
        by_id = {h["job_id"]: h for h in history}
        assert by_id[j1.job_id]["price"] == 4.5
        assert by_id[j1.job_id]["payment_method"] == "card"
        assert by_id[j2.job_id]["price"] == 8.0
        assert by_id[j2.job_id]["payment_method"] == "card"
    finally:
        reset_state()


def test_server_error_hardening_printers_upload_cap_and_export_sanitization() -> None:
    """Verify 503 on spooler failure in /api/printers, 429 on 99-job store cap, and sanitized CSV filename."""
    from unittest.mock import patch

    client, state, spooler = make_test_environment()
    try:
        # 1. /api/printers returns 503 when spooler fails
        with patch.object(
            spooler, "list_printers", side_effect=RuntimeError("Spooler RPC down")
        ):
            res_printers = client.get("/api/printers")
            assert res_printers.status_code == 503
            assert "Spooler unavailable" in res_printers.json()["detail"]

        # 2. /api/kiosk/accounting/export sanitizes Content-Disposition date parameter
        res_csv = client.get('/api/kiosk/accounting/export?date=2026-11-14";evil=.exe')
        assert res_csv.status_code == 200
        disp = res_csv.headers["content-disposition"]
        assert disp == 'attachment; filename="z_report_2026-11-14evilexe.csv"'

        # 3. /api/preview returns 400 on render error instead of 500
        token = state.qr_manager.current_token()
        corrupt_pdf = b"%PDF-1.4\n%%EOF"
        res_bad_preview = client.post(
            "/api/preview",
            files={"file": ("broken.pdf", corrupt_pdf, "application/pdf")},
            data={"token": token},
        )
        assert res_bad_preview.status_code == 400

        # 4. /api/upload returns 429 and releases quota when memory store is full (99 jobs)
        state.store = EphemeralMemoryStore(max_capacity=1)
        state.store.add_job("existing.pdf", create_valid_pdf_bytes(1), file_type="pdf")
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])
        res_full = client.post(
            "/api/upload",
            files={
                "file": ("overflow.pdf", create_valid_pdf_bytes(1), "application/pdf")
            },
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res_full.status_code == 429
        assert state.quota_manager.active_count("testclient") == 0
    finally:
        reset_state()


def test_frontend_kiosk_closure_normalization_and_fallback_contract() -> None:
    """Verify K5 normalizeClosurePayload unwrap/camelCase support and confirmEndOfDayClosure fallback."""
    client, _, _ = make_test_environment()
    try:
        _, kiosk_bundle = _fetch_frontend_bundle(client, "kiosk")
        assert "{ ...raw, ...raw.closure }" in kiosk_bundle
        for key in (
            "totalRevenue",
            "printedJobs",
            "cancelledJobs",
            "totalSheets",
            "monoSheets",
            "colorSheets",
            "cashTotal",
            "cardTotal",
            "transferTotal",
            "closedAtIso",
            "closureSeq",
        ):
            assert key in kiosk_bundle, f"Missing camelCase support for {key}"

        assert "function applyClosureState(" in kiosk_bundle
        assert "async function confirmEndOfDayClosure()" in kiosk_bundle
        assert "data.daily_report" in kiosk_bundle
        assert "await fetchAccountingSummary();" in kiosk_bundle
    finally:
        reset_state()


def test_frontend_kiosk_print_batch_pricing_and_z_report_contract() -> None:
    """Verify K6 printAllQueue pricing/payment payload, page_range fallback, Z-Report, clipboard, and pills."""
    client, _, _ = make_test_environment()
    try:
        _, kiosk_bundle = _fetch_frontend_bundle(client, "kiosk")
        assert "/api/kiosk/jobs/print-batch" in kiosk_bundle
        assert "payment_method:" in kiosk_bundle
        assert "unit_price_bw:" in kiosk_bundle
        assert "unit_price_color:" in kiosk_bundle

        assert "function countPagesInRange(" in kiosk_bundle
        assert "countPagesInRange(job.page_range, pagesCount)" in kiosk_bundle

        assert "data.payment_methods || data.payment_breakdown || {}" in kiosk_bundle
        assert 'document.execCommand("copy")' in kiosk_bundle
        assert "status-pill status-" in kiosk_bundle
    finally:
        reset_state()


def test_frontend_kiosk_websocket_events_and_reconnect_guard_contract() -> None:
    """Verify kiosk WS handles queue_reordered, bundle_cancelled, job_failed, and guards wsReconnectTimer."""
    client, _, _ = make_test_environment()
    try:
        _, kiosk_bundle = _fetch_frontend_bundle(client, "kiosk")
        assert "function handleWsEvent(" in kiosk_bundle
        assert '"queue_reordered"' in kiosk_bundle
        assert '"bundle_cancelled"' in kiosk_bundle
        assert '"job_failed"' in kiosk_bundle
        assert "wsReconnectTimer" in kiosk_bundle
        assert "clearTimeout(wsReconnectTimer)" in kiosk_bundle
        assert "setTimeout(connectWebSocket, 2500)" in kiosk_bundle
    finally:
        reset_state()


def test_frontend_mobile_station_color_filter_and_page_range_contract() -> None:
    """Verify mobile & station auto-reset bw_binarize on color mode and strictly validate page_range."""
    client, _, _ = make_test_environment()
    try:
        for role in ("mobile", "station"):
            _, bundle = _fetch_frontend_bundle(client, role)
            assert "userSelectedImageFilter" in bundle
            assert (
                '!userSelectedImageFilter && selectedImageFilter === "bw_binarize"'
                in bundle
            )
            assert 'selectedImageFilter = "original"' in bundle
            assert "function validatePageRange(" in bundle
            assert (
                "Number(start) >= 1 && Number(end) >= 1 && Number(start) <= Number(end)"
                in bundle
            )
            assert "Number(part) >= 1" in bundle
    finally:
        reset_state()


def test_frontend_anti_ai_slop_no_emojis_and_no_backdrop_blur() -> None:
    """Verify client HTML files have zero forbidden emojis and client CSS has no backdrop-filter blur."""
    import unicodedata

    client, _, _ = make_test_environment()
    try:
        for role in ("mobile", "kiosk", "station"):
            res_html = client.get(f"/client/{role}/index.html")
            assert res_html.status_code == 200
            for ch in res_html.text:
                cp = ord(ch)
                assert not (
                    (0x1F300 <= cp <= 0x1FAFF)
                    or (0x2600 <= cp <= 0x26FF)
                    or (0x2700 <= cp <= 0x27BF)
                ), (
                    f"Forbidden emoji U+{cp:04X} ({unicodedata.name(ch, '')}) in client/{role}/index.html"
                )

            res_css = client.get(f"/client/{role}/css/style.css")
            assert res_css.status_code == 200
            css_lower = res_css.text.lower()
            assert "backdrop-filter" not in css_lower, (
                f"backdrop-filter found in {role}/css/style.css"
            )
            assert "blur(" not in css_lower, f"blur() found in {role}/css/style.css"
    finally:
        reset_state()


def test_lan_client_restricted_from_kiosk_and_allowed_mobile_and_public_kiosk_get() -> (
    None
):
    """Non-loopback LAN clients cannot access kiosk/admin endpoints/WS, but can use mobile, QR, config, and upload."""
    import pytest
    from starlette.websockets import WebSocketDisconnect

    _, state, _ = make_test_environment()
    try:
        app = create_app(kiosk_manager=state.ws_manager)
        lan_client = TestClient(app, client=("192.168.1.50", 54321))

        # Blocked kiosk/admin endpoints for LAN clients -> 403
        for method, path in (
            ("GET", "/"),
            ("GET", "/kiosk"),
            ("GET", "/kiosk/"),
            ("GET", "/client/kiosk/index.html"),
            ("GET", "/api/jobs"),
            ("GET", "/api/bundles"),
            ("GET", "/api/kiosk/accounting/report"),
            ("GET", "/api/kiosk/supplies"),
            ("POST", "/api/kiosk/config"),
            ("POST", "/api/kiosk/qr"),
        ):
            res = lan_client.request(method, path, follow_redirects=False)
            assert res.status_code == 403, f"Expected 403 for LAN {method} {path}"
            assert (
                res.json()["detail"] == "Kiosk endpoints are restricted to local LAN."
            )

        # Blocked WebSocket /ws/kiosk for LAN clients -> 1008
        with (
            pytest.raises(WebSocketDisconnect) as exc_info,
            lan_client.websocket_connect("/ws/kiosk"),
        ):
            pass
        assert exc_info.value.code == 1008
        assert len(state.ws_manager.active_connections) == 0

        # Allowed endpoints for LAN clients
        res_qr = lan_client.get("/api/kiosk/qr")
        assert res_qr.status_code == 200
        token = res_qr.json()["token"]

        res_cfg = lan_client.get("/api/kiosk/config")
        assert res_cfg.status_code == 200

        res_mobile = lan_client.get("/mobile/", follow_redirects=False)
        assert res_mobile.status_code == 307
        assert res_mobile.headers["location"] == "/client/mobile/index.html"

        res_station = lan_client.get("/station/", follow_redirects=False)
        assert res_station.status_code == 307
        assert res_station.headers["location"] == "/client/station/index.html"

        ch = lan_client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])
        pdf_bytes = create_valid_pdf_bytes(1)
        res_upload = lan_client.post(
            "/api/upload",
            files={"file": ("lan_doc.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res_upload.status_code == 200
        job_id = res_upload.json()["job_id"]
        assert state.job_clients[job_id] == "192.168.1.50"

        # Tunnel requests must also block /station* and /api/printers, while allowing GET /api/kiosk/config
        local_client = TestClient(app)
        tunnel_headers = {"CF-Connecting-IP": "203.0.113.42", "CF-Ray": "89abcdef-IST"}
        for path in (
            "/station",
            "/station/",
            "/client/station/index.html",
            "/api/printers",
        ):
            res_tun = local_client.get(
                path, headers=tunnel_headers, follow_redirects=False
            )
            assert res_tun.status_code == 403, f"Expected 403 for tunnel GET {path}"

        res_tun_cfg = local_client.get("/api/kiosk/config", headers=tunnel_headers)
        assert res_tun_cfg.status_code == 200
    finally:
        reset_state()


def test_concurrent_execute_print_job_returns_409_conflict() -> None:
    """Concurrent print attempts on the same job_id are rejected with HTTP 409."""
    import threading

    from fastapi import HTTPException

    from server.routes import execute_print_job

    client, state, spooler = make_test_environment()
    try:
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])
        res = client.post(
            "/api/upload",
            files={"file": ("race.pdf", create_valid_pdf_bytes(1), "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res.status_code == 200
        job_id = res.json()["job_id"]

        entered_spooler = threading.Event()
        release_spooler = threading.Event()
        orig_print_pdf = spooler.print_pdf

        def slow_print_pdf(*args: Any, **kwargs: Any) -> None:
            entered_spooler.set()
            release_spooler.wait(timeout=3.0)
            orig_print_pdf(*args, **kwargs)

        spooler.print_pdf = slow_print_pdf  # type: ignore[method-assign]

        async def _run_concurrent() -> tuple[Any, Any]:
            first_task = asyncio.create_task(
                execute_print_job(job_id=job_id, printer="DeskJet")
            )
            await asyncio.to_thread(entered_spooler.wait, 2.0)
            second_task = asyncio.create_task(
                execute_print_job(job_id=job_id, printer="DeskJet")
            )
            second_res = await asyncio.gather(second_task, return_exceptions=True)
            release_spooler.set()
            first_res = await first_task
            return first_res, second_res[0]

        first_res, second_exc = asyncio.run(_run_concurrent())
        assert first_res["status"] == "printed"
        assert isinstance(second_exc, HTTPException)
        assert second_exc.status_code == 409
        assert second_exc.detail == "Job is already being printed"
        assert job_id not in state.printing_jobs
    finally:
        reset_state()


def test_bundle_append_toctou_pending_bytes_atomic_limit() -> None:
    """Appending to an existing bundle respects in-flight pending bytes atomically under lock."""
    client, state, _ = make_test_environment()
    try:
        pdf_bytes = create_valid_pdf_bytes(1)
        state.quota_manager = QuotaManager(max_bytes=len(pdf_bytes) + 300, max_active=1)

        token = state.qr_manager.current_token()
        ch1 = client.get("/api/challenge").json()
        res1 = client.post(
            "/api/upload",
            files={"file": ("part1.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch1["challenge"],
                "pow_nonce": solve_pow(ch1["challenge"], ch1["difficulty"]),
                "bundle_mode": "true",
            },
        )
        assert res1.status_code == 200
        bundle_id = res1.json()["bundle_id"]

        # Simulate concurrent in-flight bundle append holding pending bytes
        state.bundle_pending_bytes[bundle_id] = 250

        ch2 = client.get("/api/challenge").json()
        res2 = client.post(
            "/api/upload",
            files={"file": ("part2.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch2["challenge"],
                "pow_nonce": solve_pow(ch2["challenge"], ch2["difficulty"]),
                "bundle_id": bundle_id,
            },
        )
        assert res2.status_code == 429
        assert "Combined bundle size exceeds" in res2.json()["detail"]
        assert state.bundle_pending_bytes[bundle_id] == 250
    finally:
        reset_state()


def test_tunnel_manager_lock_atexit_once_and_watchdog_kill_on_timeout(
    tmp_path: Any,
) -> None:
    """TunnelManager registers atexit once and kills cloudflared if terminate wait times out."""
    import subprocess
    import sys
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch

    from server.tunnel import TunnelManager

    mgr = TunnelManager(port=8000)
    mock_thread = MagicMock()
    mock_thread.is_alive.side_effect = [False, False]
    fake_sys = SimpleNamespace(
        modules={},
        platform=sys.platform,
        frozen=False,
    )

    with (
        patch("server.tunnel.sys", fake_sys),
        patch.dict(
            "os.environ", {"PYTEST_CURRENT_TEST": "", "ZEROPRINT_NO_TUNNEL": ""}
        ),
        patch("server.tunnel.find_cloudflared", return_value="cloudflared"),
        patch("server.tunnel.threading.Thread", return_value=mock_thread),
        patch("server.tunnel.atexit.register") as mock_atexit,
    ):
        mgr.start()
        mgr.start()
        assert mock_atexit.call_count == 1

    mgr2 = TunnelManager(port=8000)
    mock_proc = MagicMock()
    mock_proc.pid = 4242
    mock_proc.poll.side_effect = [None, None]

    def _wait_timeout(timeout: float = 2.0) -> int:
        raise subprocess.TimeoutExpired(cmd="cloudflared", timeout=timeout)

    mock_proc.wait.side_effect = _wait_timeout

    def _sleep_and_stop(_sec: float) -> None:
        mgr2._stop_event.set()

    with (
        patch("server.tunnel.get_base_dir", return_value=tmp_path),
        patch("server.tunnel.subprocess.Popen", return_value=mock_proc),
        patch("server.tunnel.time.monotonic", side_effect=[0.0, 999.0]),
        patch("server.tunnel.time.sleep", side_effect=_sleep_and_stop),
    ):
        mgr2._stop_event.clear()
        mgr2._watchdog_loop("cloudflared", None)

    mock_proc.terminate.assert_called_once()
    mock_proc.kill.assert_called_once()
