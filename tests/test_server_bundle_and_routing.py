"""Integration tests for Multi-File Bundle API and Multi-Printer Smart Routing."""

from __future__ import annotations

import hashlib
import io
import json
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.accounting import AccountingStore
from core.memory_store import EphemeralMemoryStore
from core.sanitizer import FileSanitizer
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from server.app import create_app
from server.state import AppState, reset_state, set_state
from server.websocket import KioskConnectionManager
from spooler.win_spooler import (
    PRINTER_STATUS_DOOR_OPEN,
    PRINTER_STATUS_OFFLINE,
    PRINTER_STATUS_PAPER_JAM,
    PRINTER_STATUS_PAPER_OUT,
    PrinterInfo,
)


def _make_pdf(num_pages: int = 1) -> bytes:
    """Create minimal valid PDF bytes in memory."""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _solve_pow(challenge: str, difficulty: int = 4) -> str:
    """Solve Proof-of-Work nonce."""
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


class SmartMockSpooler:
    """Mock spooler supporting multiple physical/virtual printers with status bitmasks."""

    def __init__(self, printers: list[PrinterInfo] | None = None) -> None:
        self.printers = printers or [
            PrinterInfo(
                name="HP LaserJet Mono",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
            PrinterInfo(
                name="Epson EcoTank Color",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=True,
            ),
        ]
        self.printed_pdf_jobs: list[tuple[str, str, bytes, bool, bool]] = []
        self.printed_raw_jobs: list[tuple[str, str, bytes]] = []

    def list_printers(self) -> list[PrinterInfo]:
        return list(self.printers)

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        duplex: bool = False,
        **kwargs: Any,
    ) -> None:
        self.printed_pdf_jobs.append(
            (printer_name, job_title, bytes(pdf_data), color, duplex)
        )

    def raw_print_bytes(
        self, printer_name: str, job_title: str, data: bytes | bytearray
    ) -> int:
        self.printed_raw_jobs.append((printer_name, job_title, bytes(data)))
        return len(self.printed_raw_jobs)


def _setup_env(
    printers: list[PrinterInfo] | None = None,
    max_active: int = 1,
) -> tuple[TestClient, AppState, SmartMockSpooler]:
    reset_state()
    spooler = SmartMockSpooler(printers=printers)
    state = AppState(
        qr_manager=QRTokenManager(secret=b"bundle-routing-test-secret-32b!!", step=45),
        pow_manager=ProofOfWork(difficulty_bits=4, ttl=120.0),
        quota_manager=QuotaManager(max_bytes=30 * 1024 * 1024, max_active=max_active),
        store=EphemeralMemoryStore(),
        spooler=spooler,  # type: ignore[arg-type]
        sanitizer=FileSanitizer(),
        ws_manager=KioskConnectionManager(),
        accounting=AccountingStore(),
    )
    set_state(state)
    app = create_app(kiosk_manager=state.ws_manager)
    return TestClient(app), state, spooler


def _upload_one(
    client: TestClient,
    state: AppState,
    filename: str,
    pdf_bytes: bytes,
    *,
    color: bool = False,
    bundle_id: str | None = None,
    bundle_mode: bool = False,
    copies: int = 1,
) -> Any:
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = _solve_pow(ch["challenge"], ch["difficulty"])
    data: dict[str, Any] = {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "copies": str(copies),
        "color": "true" if color else "false",
        "bundle_mode": "true" if bundle_mode else "false",
    }
    if bundle_id is not None:
        data["bundle_id"] = bundle_id
    return client.post(
        "/api/upload",
        files={"file": (filename, pdf_bytes, "application/pdf")},
        data=data,
    )


class TestBundleApi:
    """Tests for Multi-File Bundle upload, listing, VIP, print, and zeroized deletion."""

    def teardown_method(self) -> None:
        reset_state()

    def test_upload_bundle_mode_and_subsequent_bundle_id_reuse_same_tag(self) -> None:
        """Uploading with bundle_mode=true creates a bundle_id, and subsequent uploads reuse its #tag."""
        client, state, _ = _setup_env(max_active=1)

        with client.websocket_connect("/ws/kiosk") as ws:
            res1 = _upload_one(
                client, state, "part1.pdf", _make_pdf(2), bundle_mode=True
            )
            assert res1.status_code == 200, res1.text
            body1 = res1.json()
            assert body1["tag"] == "#01"
            assert body1["bundle_id"]
            assert body1["pages"] == 2
            bundle_id = body1["bundle_id"]

            ws_msg1 = ws.receive_json()
            assert ws_msg1["event"] == "job_added"
            assert ws_msg1["bundle_id"] == bundle_id
            assert ws_msg1["tag"] == "#01"

            # Subsequent upload with same bundle_id (even with max_active=1!)
            res2 = _upload_one(
                client, state, "part2.pdf", _make_pdf(3), bundle_id=bundle_id
            )
            assert res2.status_code == 200, res2.text
            body2 = res2.json()
            assert body2["tag"] == "#01"
            assert body2["bundle_id"] == bundle_id
            assert body2["pages"] == 3
            assert body2["job_id"] != body1["job_id"]

            ws_msg2 = ws.receive_json()
            assert ws_msg2["event"] == "job_added"
            assert ws_msg2["bundle_id"] == bundle_id
            assert ws_msg2["tag"] == "#01"

        # GET /api/jobs exposes bundle_id and zero payload
        jobs = client.get("/api/jobs").json()
        assert len(jobs) == 2
        assert all(j["tag"] == "#01" for j in jobs)
        assert all(j["bundle_id"] == bundle_id for j in jobs)
        assert [j["filename"] for j in jobs] == ["part1.pdf", "part2.pdf"]
        assert [j["pages"] for j in jobs] == [2, 3]
        assert all("payload" not in j for j in jobs)

        # GET /api/bundles returns grouped bundle enriched with metadata
        bundles = client.get("/api/bundles").json()
        assert len(bundles) == 1
        b = bundles[0]
        assert b["bundle_id"] == bundle_id
        assert b["tag"] == "#01"
        assert b["count"] == 2
        assert b["pages"] == 5
        assert b["total_sheets"] == 5
        assert b["bw_pages"] == 5
        assert b["color_pages"] == 0
        assert b["copies"] == 1
        assert b["is_vip"] is False
        assert "part1.pdf" in b["filename"]
        assert len(b["jobs"]) == 2
        assert all("payload" not in j for j in b["jobs"])

    def test_multifile_single_request_bundle_vs_legacy_merge(self) -> None:
        """Multi-file upload in bundle_mode keeps separate PrintJobs under one tag; non-bundle merges."""
        client, state, _ = _setup_env(max_active=2)

        # 1. Multi-file WITH bundle_mode=true -> 2 separate PrintJobs sharing #01
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])
        res_bundle = client.post(
            "/api/upload",
            files=[
                ("files", ("doc_a.pdf", _make_pdf(1), "application/pdf")),
                ("files", ("doc_b.pdf", _make_pdf(4), "application/pdf")),
            ],
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "bundle_mode": "true",
            },
        )
        assert res_bundle.status_code == 200, res_bundle.text
        b_data = res_bundle.json()
        assert b_data["tag"] == "#01"
        assert b_data["bundle_id"]
        assert b_data["pages"] == 5
        assert len(b_data["jobs"]) == 2
        assert [j["filename"] for j in b_data["jobs"]] == ["doc_a.pdf", "doc_b.pdf"]
        assert [j["pages"] for j in b_data["jobs"]] == [1, 4]
        assert all(j["tag"] == "#01" for j in b_data["jobs"])

        # 2. Multi-file WITHOUT bundle_mode/bundle_id -> legacy merged single PDF job (#02)
        ch2 = client.get("/api/challenge").json()
        nonce2 = _solve_pow(ch2["challenge"], ch2["difficulty"])
        res_legacy = client.post(
            "/api/upload",
            files=[
                ("files", ("m1.pdf", _make_pdf(2), "application/pdf")),
                ("files", ("m2.pdf", _make_pdf(2), "application/pdf")),
            ],
            data={
                "token": token,
                "pow_challenge": ch2["challenge"],
                "pow_nonce": nonce2,
            },
        )
        assert res_legacy.status_code == 200, res_legacy.text
        l_data = res_legacy.json()
        assert l_data["tag"] == "#02"
        assert l_data["bundle_id"] is None
        assert l_data["pages"] == 4
        assert "jobs" not in l_data

    def test_print_bundle_and_accounting_and_zeroization(self) -> None:
        """POST /api/kiosk/bundles/{bundle_id}/print prints all files, records accounting, and shreds."""
        client, state, spooler = _setup_env(max_active=1)

        r1 = _upload_one(client, state, "a.pdf", _make_pdf(2), bundle_mode=True)
        bundle_id = r1.json()["bundle_id"]
        _upload_one(client, state, "b.pdf", _make_pdf(3), bundle_id=bundle_id)

        raw_jobs = state.store.get_bundle_jobs(bundle_id)
        assert len(raw_jobs) == 2

        res = client.post(
            f"/api/kiosk/bundles/{bundle_id}/print",
            json={"printer": "auto", "price": 12.50, "payment_method": "card"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "printed"
        assert body["bundle_id"] == bundle_id
        assert body["tag"] == "#01"
        assert body["printed_count"] == 2
        assert len(body["results"]) == 2
        assert all(r["printer"] == "HP LaserJet Mono" for r in body["results"])
        assert len(spooler.printed_pdf_jobs) == 2

        # All jobs shredded and zeroized, quota released
        assert len(state.store) == 0
        assert all(j.is_shredded for j in raw_jobs)
        assert state.quota_manager.active_count("testclient") == 0

        # Explicit bundle price recorded exactly once across transactions
        report = client.get("/api/kiosk/accounting/report").json()
        assert report["total_revenue"] == pytest.approx(12.50)

        # Printing unknown bundle returns 404
        res_404 = client.post("/api/kiosk/bundles/missing-bundle/print", json={})
        assert res_404.status_code == 404

    def test_delete_bundle_zeroizes_and_frees_tag_for_reuse(self) -> None:
        """DELETE /api/bundles/{bundle_id} shreds all payloads, broadcasts WS, and recycles #tag."""
        client, state, _ = _setup_env(max_active=1)

        r1 = _upload_one(client, state, "s1.pdf", _make_pdf(1), bundle_mode=True)
        bundle_id = r1.json()["bundle_id"]
        _upload_one(client, state, "s2.pdf", _make_pdf(1), bundle_id=bundle_id)
        stored_jobs = state.store.get_bundle_jobs(bundle_id)
        assert len(stored_jobs) == 2

        with client.websocket_connect("/ws/kiosk") as ws:
            del_res = client.delete(f"/api/bundles/{bundle_id}")
            assert del_res.status_code == 200, del_res.text
            assert del_res.json() == {
                "status": "cancelled",
                "bundle_id": bundle_id,
                "shredded_count": 2,
            }

            events = [ws.receive_json() for _ in range(3)]
            event_names = [e["event"] for e in events]
            assert event_names.count("job_cancelled") == 2
            assert "bundle_cancelled" in event_names

        assert len(state.store) == 0
        assert all(j.is_shredded for j in stored_jobs)
        assert state.quota_manager.active_count("testclient") == 0

        # Next upload gets tag #01 recycled (since store wrapped / #01 is free)
        # Note: tag counter advances sequentially up to 99, verify via fresh max_capacity=1 store
        state.store._max_capacity = 1
        state.store._tag_counter = 1
        r_next = _upload_one(client, state, "reused.pdf", _make_pdf(1))
        assert r_next.status_code == 200
        assert r_next.json()["tag"] == "#01"

        assert client.delete("/api/bundles/nonexistent").status_code == 404

    def test_bundle_vip_endpoint_reorders_and_broadcasts(self) -> None:
        """POST /api/kiosk/bundles/{bundle_id}/vip toggles VIP for whole bundle and broadcasts."""
        client, state, _ = _setup_env(max_active=5)

        r_standalone = _upload_one(client, state, "first.pdf", _make_pdf(1))
        assert r_standalone.status_code == 200

        r_b1 = _upload_one(client, state, "b1.pdf", _make_pdf(1), bundle_mode=True)
        bundle_id = r_b1.json()["bundle_id"]
        _upload_one(client, state, "b2.pdf", _make_pdf(1), bundle_id=bundle_id)

        with client.websocket_connect("/ws/kiosk") as ws:
            vip_res = client.post(
                f"/api/kiosk/bundles/{bundle_id}/vip", json={"is_vip": True}
            )
            assert vip_res.status_code == 200
            v_data = vip_res.json()
            assert v_data["is_vip"] is True
            assert v_data["count"] == 2
            assert all(j["is_vip"] is True for j in v_data["jobs"])

            ws_msg = ws.receive_json()
            assert ws_msg["event"] == "queue_reordered"
            assert ws_msg["bundle_id"] == bundle_id
            assert ws_msg["is_vip"] is True

        bundles = client.get("/api/bundles").json()
        assert bundles[0]["bundle_id"] == bundle_id
        assert bundles[0]["is_vip"] is True
        assert bundles[1]["bundle_id"] is None

        assert (
            client.post(
                "/api/kiosk/bundles/missing/vip", json={"is_vip": True}
            ).status_code
            == 404
        )

    def test_multifile_atomic_upload_with_per_file_settings_under_max_active_1(
        self,
    ) -> None:
        """Single atomic POST /api/upload with file_settings creates independent PrintJobs using 1 quota slot."""
        client, state, spooler = _setup_env(max_active=1)

        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])

        per_file = [
            {"color": True, "duplex": False, "copies": 2},
            {"color": False, "duplex": True, "copies": 3, "page_range": "1-2"},
        ]
        res = client.post(
            "/api/upload",
            files=[
                ("files", ("brochure.pdf", _make_pdf(2), "application/pdf")),
                ("files", ("notes.pdf", _make_pdf(4), "application/pdf")),
            ],
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "bundle_mode": "true",
                "file_settings": json.dumps(per_file),
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        bundle_id = body["bundle_id"]
        assert bundle_id
        assert body["tag"] == "#01"
        assert body["pages"] == 6
        assert len(body["jobs"]) == 2

        # Uses only 1 quota slot under max_active=1
        assert state.quota_manager.active_count("testclient") == 1

        stored_jobs = state.store.get_bundle_jobs(bundle_id)
        assert len(stored_jobs) == 2
        assert all(j.tag == "#01" for j in stored_jobs)

        job1, job2 = stored_jobs
        assert job1.filename == "brochure.pdf"
        assert job1.color is True
        assert job1.duplex is False
        assert job1.copies == 2
        assert job1.page_range == "all"

        assert job2.filename == "notes.pdf"
        assert job2.color is False
        assert job2.duplex is True
        assert job2.copies == 3
        assert job2.page_range == "1-2"

        # Printing the bundle prints both jobs and releases the single quota slot to 0
        print_res = client.post(
            f"/api/kiosk/bundles/{bundle_id}/print",
            json={"printer": "auto"},
        )
        assert print_res.status_code == 200, print_res.text
        assert print_res.json()["printed_count"] == 2
        assert len(spooler.printed_pdf_jobs) == 5
        assert [(p[0], p[1], p[3], p[4]) for p in spooler.printed_pdf_jobs] == [
            ("Epson EcoTank Color", "brochure.pdf", True, False),
            ("Epson EcoTank Color", "brochure.pdf", True, False),
            ("HP LaserJet Mono", "notes.pdf", False, True),
            ("HP LaserJet Mono", "notes.pdf", False, True),
            ("HP LaserJet Mono", "notes.pdf", False, True),
        ]
        assert state.quota_manager.active_count("testclient") == 0

        # Also verify cancel path releases quota slot to 0
        ch2 = client.get("/api/challenge").json()
        nonce2 = _solve_pow(ch2["challenge"], ch2["difficulty"])
        res2 = client.post(
            "/api/upload",
            files=[
                ("files", ("f1.pdf", _make_pdf(1), "application/pdf")),
                ("files", ("f2.pdf", _make_pdf(2), "application/pdf")),
            ],
            data={
                "token": state.qr_manager.current_token(),
                "pow_challenge": ch2["challenge"],
                "pow_nonce": nonce2,
                "bundle_mode": "true",
                "file_settings": json.dumps(per_file),
            },
        )
        assert res2.status_code == 200, res2.text
        bundle_id2 = res2.json()["bundle_id"]
        assert state.quota_manager.active_count("testclient") == 1

        del_res = client.delete(f"/api/bundles/{bundle_id2}")
        assert del_res.status_code == 200, del_res.text
        assert state.quota_manager.active_count("testclient") == 0

    def test_file_settings_validation_and_default_quota_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Invalid file_settings yields 400 without consuming quota; default quota reads env var."""
        from server.state import _create_default_quota_manager

        monkeypatch.delenv("ZEROPRINT_MAX_ACTIVE_JOBS", raising=False)
        qm_default = _create_default_quota_manager()
        assert qm_default.max_active == 5

        monkeypatch.setenv("ZEROPRINT_MAX_ACTIVE_JOBS", "8")
        qm_custom = _create_default_quota_manager()
        assert qm_custom.max_active == 8

        monkeypatch.setenv("ZEROPRINT_MAX_ACTIVE_JOBS", "0")
        qm_min = _create_default_quota_manager()
        assert qm_min.max_active == 1

        client, state, _ = _setup_env(max_active=1)

        def _post_invalid(file_settings_raw: str) -> Any:
            ch = client.get("/api/challenge").json()
            nonce = _solve_pow(ch["challenge"], ch["difficulty"])
            return client.post(
                "/api/upload",
                files=[("files", ("a.pdf", _make_pdf(1), "application/pdf"))],
                data={
                    "token": state.qr_manager.current_token(),
                    "pow_challenge": ch["challenge"],
                    "pow_nonce": nonce,
                    "file_settings": file_settings_raw,
                },
            )

        assert _post_invalid("{not-json").status_code == 400
        assert _post_invalid('{"copies": 2}').status_code == 400
        assert _post_invalid('[{"copies": 100}]').status_code == 400
        assert _post_invalid('[{"paper_size": "LETTER"}]').status_code == 400
        assert _post_invalid('[{"crop_box": {"x": 0.1}}]').status_code == 400
        assert state.quota_manager.active_count("testclient") == 0


class TestSmartRoutingAndSuppliesApi:
    """Tests for /api/printers, smart routing in execute_print_job, and /api/kiosk/supplies."""

    def teardown_method(self) -> None:
        reset_state()

    def test_get_printers_returns_color_online_and_alerts(self) -> None:
        """GET /api/printers includes supports_color, is_online, and structured alerts."""
        printers = [
            PrinterInfo(
                name="HP LaserJet Pro",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
            PrinterInfo(
                name="Canon Color Office",
                is_default=False,
                status=PRINTER_STATUS_OFFLINE | PRINTER_STATUS_DOOR_OPEN,
                is_ready=False,
                supports_color=True,
            ),
        ]
        client, _, _ = _setup_env(printers=printers)

        resp = client.get("/api/printers")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

        assert data[0]["name"] == "HP LaserJet Pro"
        assert data[0]["supports_color"] is False
        assert data[0]["is_online"] is True
        assert data[0]["alerts"] == []

        assert data[1]["name"] == "Canon Color Office"
        assert data[1]["supports_color"] is True
        assert data[1]["is_online"] is False
        codes = {a["code"] for a in data[1]["alerts"]}
        assert {"offline", "door_open"}.issubset(codes)

    def test_kiosk_print_smart_routing_color_vs_mono_and_alerts_ws(self) -> None:
        """/api/kiosk/jobs/{job_id}/print routes color vs mono, returns routing_reason, and broadcasts alerts."""
        printers = [
            PrinterInfo(
                name="HP LaserJet Mono",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
            PrinterInfo(
                name="Epson EcoTank Color",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=True,
            ),
            PrinterInfo(
                name="Brother Offline",
                is_default=False,
                status=PRINTER_STATUS_OFFLINE,
                is_ready=False,
                supports_color=False,
            ),
        ]
        client, state, spooler = _setup_env(printers=printers, max_active=5)

        # Upload 1 color job and 1 mono job
        j_color = state.store.add_job(
            filename="brochure.pdf",
            data=_make_pdf(1),
            color=True,
            color_pages=1,
            bw_pages=0,
            file_type="pdf",
        )
        j_color.pages = 1
        j_mono = state.store.add_job(
            filename="notes.pdf",
            data=_make_pdf(1),
            color=False,
            color_pages=0,
            bw_pages=1,
            file_type="pdf",
        )
        j_mono.pages = 1

        with client.websocket_connect("/ws/kiosk") as ws:
            res_color = client.post(
                f"/api/kiosk/jobs/{j_color.job_id}/print",
                json={"printer": "auto"},
            )
            assert res_color.status_code == 200, res_color.text
            c_body = res_color.json()
            assert c_body["printer"] == "Epson EcoTank Color"
            assert "renkli" in c_body["routing_reason"].lower()
            assert any(a["code"] == "offline" for a in c_body["alerts"])

            msg_printed = ws.receive_json()
            assert msg_printed["event"] == "job_printed"
            assert msg_printed["printer"] == "Epson EcoTank Color"
            assert msg_printed["routing_reason"] == c_body["routing_reason"]
            assert len(msg_printed["alerts"]) >= 1

            msg_alert = ws.receive_json()
            assert msg_alert["event"] == "printer_alert"
            assert any(a["code"] == "offline" for a in msg_alert["alerts"])

            msg_done = ws.receive_json()
            assert msg_done["event"] == "job_done"

        res_mono = client.post(
            f"/api/kiosk/jobs/{j_mono.job_id}/print",
            json={"printer": "otomatik"},
        )
        assert res_mono.status_code == 200
        m_body = res_mono.json()
        assert m_body["printer"] == "HP LaserJet Mono"
        assert "mono" in m_body["routing_reason"].lower()
        assert [p[0] for p in spooler.printed_pdf_jobs] == [
            "Epson EcoTank Color",
            "HP LaserJet Mono",
        ]

    def test_post_print_triggers_printer_alert_when_supplies_drop_low(self) -> None:
        """Printing that depletes supplies below threshold broadcasts printer_alert with updated alerts."""
        printers = [
            PrinterInfo(
                name="HP LaserJet Mono",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
        ]
        client, state, _ = _setup_env(printers=printers)
        # Set paper so after printing 5 pages, remaining < 10% (e.g. 52 -> 47 out of 500 = 9.4%)
        state.supplies.paper_remaining = 52
        job = state.store.add_job(
            filename="big.pdf",
            data=_make_pdf(5),
            color=False,
            color_pages=0,
            bw_pages=5,
            file_type="pdf",
        )
        job.pages = 5

        with client.websocket_connect("/ws/kiosk") as ws:
            res = client.post(
                f"/api/kiosk/jobs/{job.job_id}/print", json={"printer": "auto"}
            )
            assert res.status_code == 200
            body = res.json()
            assert any(a["code"] == "paper_low" for a in body["alerts"])

            ws_printed = ws.receive_json()
            assert ws_printed["event"] == "job_printed"
            assert any(a["code"] == "paper_low" for a in ws_printed["alerts"])

            ws_alert = ws.receive_json()
            assert ws_alert["event"] == "printer_alert"
            assert any(a["code"] == "paper_low" for a in ws_alert["alerts"])

            assert ws.receive_json()["event"] == "job_done"

    def test_explicit_printer_respects_monkeypatched_resolve_target_printer(
        self,
    ) -> None:
        """Monkeypatching server.routes.resolve_target_printer takes effect for explicit printer."""
        client, state, spooler = _setup_env()
        job = state.store.add_job(
            filename="manual.pdf", data=_make_pdf(1), file_type="pdf"
        )
        job.pages = 1

        with patch(
            "server.routes.resolve_target_printer", return_value="PatchedPrinter"
        ) as mock_res:
            res = client.post(
                f"/api/kiosk/jobs/{job.job_id}/print",
                json={"printer": "RequestedPrinter"},
            )
            assert res.status_code == 200
            mock_res.assert_called_once()
            assert res.json()["printer"] == "PatchedPrinter"
            assert spooler.printed_pdf_jobs[0][0] == "PatchedPrinter"

    def test_get_kiosk_supplies_merges_hardware_and_supply_alerts_without_duplicates(
        self,
    ) -> None:
        """GET /api/kiosk/supplies returns printers_health and deduplicated hardware + supply alerts."""
        printers = [
            PrinterInfo(
                name="HP LaserJet Mono",
                is_default=True,
                status=PRINTER_STATUS_PAPER_OUT,
                is_ready=False,
                supports_color=False,
            ),
            PrinterInfo(
                name="Epson Color",
                is_default=False,
                status=PRINTER_STATUS_DOOR_OPEN | PRINTER_STATUS_PAPER_JAM,
                is_ready=False,
                supports_color=True,
            ),
        ]
        client, state, _ = _setup_env(printers=printers)
        state.supplies.toner_mono_remaining = 10  # < 10% -> toner_mono_low

        res = client.get("/api/kiosk/supplies")
        assert res.status_code == 200
        data = res.json()

        assert data["paper"]["status"] == "critical"
        assert data["toner_mono"]["status"] == "warning"

        # Verify printers_health contains expected keys for all printers
        assert "printers_health" in data
        assert len(data["printers_health"]) == 2
        h0, h1 = data["printers_health"]
        assert h0["name"] == "HP LaserJet Mono"
        assert h0["is_default"] is True
        assert h0["supports_color"] is False
        assert h0["is_ready"] is False
        assert h0["is_online"] is True
        assert any(a["code"] == "paper_out" for a in h0["alerts"])

        assert h1["name"] == "Epson Color"
        assert h1["supports_color"] is True
        assert {a["code"] for a in h1["alerts"]} == {"door_open", "paper_jam"}

        # Merged alerts must include supply alerts + per-printer hardware alerts without duplicate door_open/paper_jam
        alerts = data["alerts"]
        door_open_alerts = [a for a in alerts if a["code"] == "door_open"]
        assert len(door_open_alerts) == 1
        assert door_open_alerts[0]["printer"] == "Epson Color"

        paper_jam_alerts = [a for a in alerts if a["code"] == "paper_jam"]
        assert len(paper_jam_alerts) == 1
        assert paper_jam_alerts[0]["printer"] == "Epson Color"

        alert_codes = {a["code"] for a in alerts}
        assert {"paper_empty", "toner_mono_low", "door_open", "paper_jam"}.issubset(
            alert_codes
        )


class TestKioskBundleNlpV2Flow:
    """Integration tests for Kiosk NLP v2 multi-file bundle parsing and per-job patching."""

    def teardown_method(self) -> None:
        reset_state()

    def test_kiosk_multifile_bundle_nlp_parse_and_sparse_patch_flow(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Upload multi-file bundle, parse Kiosk NLP v2 context command, and PATCH each target job."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")
        client, state, _ = _setup_env(max_active=3)

        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])

        per_file_init = [
            {"duplex": True},
            {"duplex": False},
            {"duplex": False},
        ]
        upload_res = client.post(
            "/api/upload",
            files=[
                ("files", ("fatura_ocak.pdf", _make_pdf(4), "application/pdf")),
                ("files", ("fatura_subat.pdf", _make_pdf(2), "application/pdf")),
                ("files", ("ders_notu.pdf", _make_pdf(6), "application/pdf")),
            ],
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "bundle_mode": "true",
                "file_settings": json.dumps(per_file_init),
            },
        )
        assert upload_res.status_code == 200, upload_res.text
        jobs = client.get("/api/jobs").json()
        assert len(jobs) == 3

        files_ctx = [
            {
                "index": idx,
                "id": j["job_id"],
                "filename": j["filename"],
                "is_image": False,
                "current_settings": {
                    "copies": j["copies"],
                    "color": j["color"],
                    "duplex": j["duplex"],
                    "page_range": j["page_range"],
                    "orientation": j["orientation"],
                    "paper_size": j.get("paper_size", "A4"),
                    "nup": j.get("nup", 1),
                },
            }
            for idx, j in enumerate(jobs)
        ]

        # 1. Multi-clause bundle command targeting 1st and 3rd files differently
        nlp_res = client.post(
            "/api/smart/nlp-parse",
            json={
                "prompt": "1. dosyayı A3 ve 2'li yap, sonuncuyu renkli 3 kopya bas",
                "active_index": 0,
                "files": files_ctx,
            },
        )
        assert nlp_res.status_code == 200
        parsed = nlp_res.json()
        assert parsed["ambiguous"] is False
        assert len(parsed["operations"]) == 2

        op0, op2 = parsed["operations"]
        assert op0["target_ids"] == [jobs[0]["job_id"]]
        assert op0["settings"] == {"paper_size": "A3", "nup": 2}
        assert op2["target_ids"] == [jobs[2]["job_id"]]
        assert op2["settings"] == {"copies": 3, "color": True}

        # Apply sparse deltas as Kiosk JS does
        p0 = client.patch(
            f"/api/kiosk/jobs/{op0['target_ids'][0]}/settings",
            json=op0["settings"],
        )
        assert p0.status_code == 200
        j0_after = p0.json()
        assert j0_after["paper_size"] == "A3"
        assert j0_after["nup"] == 2
        assert j0_after["color"] is False
        assert j0_after["duplex"] is True

        p2 = client.patch(
            f"/api/kiosk/jobs/{op2['target_ids'][0]}/settings",
            json=op2["settings"],
        )
        assert p2.status_code == 200
        j2_after = p2.json()
        assert j2_after["copies"] == 3
        assert j2_after["color"] is True
        assert j2_after["paper_size"] == "A4"
        assert j2_after["nup"] == 1
        assert j2_after["duplex"] is False

        # 2. Ambiguous singular query returns matching bundle job IDs for clarification
        amb_res = client.post(
            "/api/smart/nlp-parse",
            json={
                "prompt": "faturayı A3 yap",
                "active_index": 0,
                "files": files_ctx,
            },
        )
        assert amb_res.status_code == 200
        amb_body = amb_res.json()
        assert amb_body["ambiguous"] is True
        clarif = amb_body["clarification"]
        assert [c["id"] for c in clarif["candidates"]] == [
            jobs[0]["job_id"],
            jobs[1]["job_id"],
        ]
        assert clarif["pending_settings"] == {"paper_size": "A3"}

        # Operator selects 2nd candidate -> apply pending_settings to jobs[1]
        chosen_id = clarif["candidates"][1]["id"]
        p1 = client.patch(
            f"/api/kiosk/jobs/{chosen_id}/settings",
            json=clarif["pending_settings"],
        )
        assert p1.status_code == 200
        assert p1.json()["paper_size"] == "A3"
