"""Phase 4 integration and unit tests for Customer Live Queue Status Tracking."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from starlette.websockets import WebSocketDisconnect

from core.memory_store import EphemeralMemoryStore
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from core.status_tracker import CustomerStatusTracker
from server.app import create_app
from server.state import AppState, set_state
from spooler.win_spooler import PrinterInfo


def _make_pdf_bytes(num_pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _solve_pow(challenge: str, difficulty: int = 4) -> str:
    nonce = 0
    while True:
        candidate = str(nonce)
        digest = hashlib.sha256((challenge + candidate).encode("utf-8")).digest()
        if ProofOfWork._count_leading_zero_bits(digest) >= difficulty:
            return candidate
        nonce += 1


class ControllableSpooler:
    """Thread-safe stub spooler with optional gate and failure injection."""

    def __init__(self) -> None:
        self.printers = [
            PrinterInfo(
                name="ZeroPrint-Virtual",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=True,
            )
        ]
        self.print_started = threading.Event()
        self.allow_finish = threading.Event()
        self.allow_finish.set()
        self.should_fail = False
        self.printed_titles: list[str] = []

    def list_printers(self) -> list[PrinterInfo]:
        return list(self.printers)

    def select_idle_printer(self, preferred: str | None = None) -> str:
        return "ZeroPrint-Virtual"

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        duplex: bool = False,
        paper_size: str = "A4",
        orientation: str = "auto",
    ) -> None:
        self.print_started.set()
        self.allow_finish.wait(timeout=5.0)
        if self.should_fail:
            raise RuntimeError("Simulated printer hardware jam")
        self.printed_titles.append(job_title)

    def raw_print_bytes(
        self, printer_name: str, job_title: str, data: bytes | bytearray
    ) -> int:
        self.print_started.set()
        self.allow_finish.wait(timeout=5.0)
        if self.should_fail:
            raise RuntimeError("Simulated raw print failure")
        self.printed_titles.append(job_title)
        return 1


def _build_test_state() -> tuple[AppState, ControllableSpooler]:
    spooler = ControllableSpooler()
    state = AppState(
        qr_manager=QRTokenManager(step=300),
        pow_manager=ProofOfWork(difficulty_bits=4, ttl=120.0),
        quota_manager=QuotaManager(max_active=20, max_bytes=100 * 1024 * 1024),
        store=EphemeralMemoryStore(max_capacity=99),
        spooler=spooler,  # type: ignore[arg-type]
    )
    set_state(state)
    return state, spooler


def _upload_pdf(
    client: TestClient,
    *,
    filename: str = "document.pdf",
    headers: dict[str, str] | None = None,
    bundle_id: str | None = None,
    bundle_mode: bool = False,
    files_count: int = 1,
) -> dict[str, Any]:
    qr_res = client.get("/api/kiosk/qr")
    assert qr_res.status_code == 200
    qr_token = qr_res.json()["token"]

    ch_res = client.get("/api/challenge", headers=headers or {})
    assert ch_res.status_code == 200
    ch = ch_res.json()
    nonce = _solve_pow(ch["challenge"], ch["difficulty"])

    pdf_bytes = _make_pdf_bytes(1)
    files_payload = [
        ("files", (f"{i}_{filename}", pdf_bytes, "application/pdf"))
        for i in range(files_count)
    ]
    data: dict[str, Any] = {
        "token": qr_token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
        "copies": "1",
        "color": "false",
        "duplex": "false",
    }
    if bundle_id is not None:
        data["bundle_id"] = bundle_id
    if bundle_mode:
        data["bundle_mode"] = "true"

    res = client.post(
        "/api/upload", files=files_payload, data=data, headers=headers or {}
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_sequential_uploads_queue_positions_and_labels() -> None:
    """Three sequential uploads receive capability tokens with accurate ahead_count and labels."""
    _build_test_state()
    app = create_app()
    with TestClient(app) as client:
        up1 = _upload_pdf(
            client, filename="first.pdf", headers={"CF-Connecting-IP": "203.0.113.10"}
        )
        up2 = _upload_pdf(
            client, filename="second.pdf", headers={"CF-Connecting-IP": "203.0.113.11"}
        )
        up3 = _upload_pdf(
            client, filename="third.pdf", headers={"CF-Connecting-IP": "203.0.113.12"}
        )

        assert up1["tag"] == "#01"
        assert up2["tag"] == "#02"
        assert up3["tag"] == "#03"
        assert len(up1["status_token"]) >= 24

        s1 = client.get(
            "/api/public/job-status", params={"token": up1["status_token"]}
        ).json()
        s2 = client.get(
            "/api/public/job-status", params={"token": up2["status_token"]}
        ).json()
        s3 = client.get(
            "/api/public/job-status", params={"token": up3["status_token"]}
        ).json()

        assert s1["type"] == "job_status"
        assert s1["tag"] == "#01"
        assert s1["status"] == "queued"
        assert s1["ahead_count"] == 0
        assert s1["queue_position"] == 1
        assert s1["total_files"] == 1
        assert s1["printed_files"] == 0
        assert s1["remaining_ttl_seconds"] > 0
        assert s1["label_tr"] == "Sırada Bekliyor — Sıradaki iş sizinki"

        assert s2["status"] == "queued"
        assert s2["ahead_count"] == 1
        assert s2["queue_position"] == 2
        assert s2["label_tr"] == "Sırada Bekliyor — Önünüzde 1 iş var"

        assert s3["status"] == "queued"
        assert s3["ahead_count"] == 2
        assert s3["queue_position"] == 3
        assert s3["label_tr"] == "Sırada Bekliyor — Önünüzde 2 iş var"


def test_vip_promotion_and_reorder_push_live_ws_updates() -> None:
    """Promoting #03 to VIP or reordering pushes live ahead_count updates to WS subscribers."""
    _build_test_state()
    app = create_app()
    with TestClient(app) as client:
        up1 = _upload_pdf(
            client, filename="a.pdf", headers={"CF-Connecting-IP": "198.51.100.1"}
        )
        up2 = _upload_pdf(
            client, filename="b.pdf", headers={"CF-Connecting-IP": "198.51.100.2"}
        )
        up3 = _upload_pdf(
            client, filename="c.pdf", headers={"CF-Connecting-IP": "198.51.100.3"}
        )

        with (
            client.websocket_connect(
                f"/ws/job-status?token={up1['status_token']}"
            ) as ws1,
            client.websocket_connect(
                f"/ws/job-status?token={up2['status_token']}"
            ) as ws2,
            client.websocket_connect(
                f"/ws/job-status?token={up3['status_token']}"
            ) as ws3,
        ):
            init1 = ws1.receive_json()
            init2 = ws2.receive_json()
            init3 = ws3.receive_json()
            assert init1["ahead_count"] == 0
            assert init2["ahead_count"] == 1
            assert init3["ahead_count"] == 2

            # Promote #03 to VIP -> #03 jumps to front (0), #01 -> 1, #02 -> 2
            vip_res = client.post(
                f"/api/kiosk/jobs/{up3['job_id']}/vip",
                json={"is_vip": True},
            )
            assert vip_res.status_code == 200

            upd1 = ws1.receive_json()
            upd2 = ws2.receive_json()
            upd3 = ws3.receive_json()

            assert upd3["ahead_count"] == 0
            assert upd3["queue_position"] == 1
            assert upd3["label_tr"] == "Sırada Bekliyor — Sıradaki iş sizinki"

            assert upd1["ahead_count"] == 1
            assert upd1["queue_position"] == 2
            assert upd1["label_tr"] == "Sırada Bekliyor — Önünüzde 1 iş var"

            assert upd2["ahead_count"] == 2
            assert upd2["queue_position"] == 3
            assert upd2["label_tr"] == "Sırada Bekliyor — Önünüzde 2 iş var"

            # Move #02 up ahead of #01 -> #02 becomes ahead_count=1, #01 becomes 2
            move_res = client.post(
                f"/api/kiosk/jobs/{up2['job_id']}/move",
                json={"direction": "up"},
            )
            assert move_res.status_code == 200

            m_upd1 = ws1.receive_json()
            m_upd2 = ws2.receive_json()
            assert m_upd2["ahead_count"] == 1
            assert m_upd1["ahead_count"] == 2


def test_printing_lifecycle_live_ws_and_post_shred_completed() -> None:
    """Lifecycle queued -> printing -> completed pushes live WS frames and survives shred."""
    state, spooler = _build_test_state()
    app = create_app()
    with TestClient(app) as client:
        up1 = _upload_pdf(
            client, filename="first.pdf", headers={"CF-Connecting-IP": "198.51.100.10"}
        )
        up2 = _upload_pdf(
            client, filename="second.pdf", headers={"CF-Connecting-IP": "198.51.100.11"}
        )

        with (
            client.websocket_connect(
                f"/ws/job-status?token={up1['status_token']}"
            ) as ws1,
            client.websocket_connect(
                f"/ws/job-status?token={up2['status_token']}"
            ) as ws2,
        ):
            assert ws1.receive_json()["status"] == "queued"
            assert ws2.receive_json()["ahead_count"] == 1

            # Gate spooler so we can observe the live "printing" state while printing
            spooler.allow_finish.clear()
            print_result: dict[str, Any] = {}

            def _do_print() -> None:
                res = client.post(f"/api/jobs/{up1['job_id']}/print")
                print_result["status_code"] = res.status_code
                print_result["body"] = res.json()

            t = threading.Thread(target=_do_print)
            t.start()
            assert spooler.print_started.wait(timeout=3.0)

            # While spooler is blocked, customer 1 sees "printing" and customer 2 decrements to 0
            printing_msg = ws1.receive_json()
            assert printing_msg["status"] == "printing"
            assert printing_msg["ahead_count"] == 0
            assert printing_msg["queue_position"] == 0
            assert printing_msg["label_tr"] == "Yazdırılıyor — Belgeniz şu an basılıyor"

            adv_msg = ws2.receive_json()
            assert adv_msg["status"] == "queued"
            assert adv_msg["ahead_count"] == 0
            assert adv_msg["queue_position"] == 1
            assert adv_msg["label_tr"] == "Sırada Bekliyor — Sıradaki iş sizinki"

            # Allow spooler to finish -> PDF is shredded from memory_store
            spooler.allow_finish.set()
            t.join(timeout=5.0)
            assert print_result["status_code"] == 200

            completed_msg = ws1.receive_json()
            assert completed_msg["status"] == "completed"
            assert completed_msg["printed_files"] == 1
            assert completed_msg["total_files"] == 1
            assert completed_msg["remaining_ttl_seconds"] == 0
            assert completed_msg["label_tr"] == "Hazır — Kasadan teslim alabilirsiniz"

            # memory_store has shredded the PDF, yet GET /api/public/job-status still returns completed
            assert state.store.get_job(up1["job_id"]) is None
            pub_res = client.get(
                "/api/public/job-status", params={"token": up1["status_token"]}
            )
            assert pub_res.status_code == 200
            assert pub_res.headers.get("cache-control") == "no-store"
            assert pub_res.json()["status"] == "completed"
            assert pub_res.json()["label_tr"] == "Hazır — Kasadan teslim alabilirsiniz"


def test_spooler_failure_pushes_failed_status() -> None:
    """When spooler raises an error, customer WS receives 'failed' status."""
    _state, spooler = _build_test_state()
    spooler.should_fail = True
    app = create_app()
    with TestClient(app) as client:
        up1 = _upload_pdf(client, filename="fail.pdf")
        with client.websocket_connect(
            f"/ws/job-status?token={up1['status_token']}"
        ) as ws:
            assert ws.receive_json()["status"] == "queued"
            res = client.post(f"/api/jobs/{up1['job_id']}/print")
            assert res.status_code == 502

            msg1 = ws.receive_json()
            assert msg1["status"] == "printing"
            msg2 = ws.receive_json()
            assert msg2["status"] == "failed"
            assert (
                msg2["label_tr"]
                == "Yazıcı Hatası — Lütfen görevliye sıra kodunuzu iletin"
            )


def test_cancellation_and_ttl_expiry_advance_queue() -> None:
    """Cancelling or TTL-expiring front jobs updates status and advances behind orders."""
    state, _ = _build_test_state()
    app = create_app()
    with TestClient(app) as client:
        up1 = _upload_pdf(
            client,
            filename="cancel_me.pdf",
            headers={"CF-Connecting-IP": "198.51.100.20"},
        )
        up2 = _upload_pdf(
            client,
            filename="expire_me.pdf",
            headers={"CF-Connecting-IP": "198.51.100.21"},
        )
        up3 = _upload_pdf(
            client,
            filename="survivor.pdf",
            headers={"CF-Connecting-IP": "198.51.100.22"},
        )

        with (
            client.websocket_connect(
                f"/ws/job-status?token={up1['status_token']}"
            ) as ws1,
            client.websocket_connect(
                f"/ws/job-status?token={up3['status_token']}"
            ) as ws3,
        ):
            assert ws1.receive_json()["status"] == "queued"
            assert ws3.receive_json()["ahead_count"] == 2

            del_res = client.delete(f"/api/jobs/{up1['job_id']}")
            assert del_res.status_code == 200

            c1 = ws1.receive_json()
            assert c1["status"] == "cancelled"
            assert c1["label_tr"] == "İptal Edildi"

            s3_after_cancel = ws3.receive_json()
            assert s3_after_cancel["ahead_count"] == 1

            # Simulate TTL expiry for up2 only (keep up3 fresh)
            job2 = state.store.get_job(up2["job_id"])
            assert job2 is not None
            job2.created_at = time.time() - 500.0
            expired_count = state.cleanup_expired(ttl_seconds=180.0)
            assert expired_count == 1

            exp_res = client.get(
                "/api/public/job-status", params={"token": up2["status_token"]}
            )
            assert exp_res.status_code == 200
            assert exp_res.json()["status"] == "expired"
            assert (
                exp_res.json()["label_tr"]
                == "Süre Doldu — Güvenlik gereği bellekten silindi"
            )

            surv_res = client.get(
                "/api/public/job-status", params={"token": up3["status_token"]}
            )
            assert surv_res.status_code == 200
            assert surv_res.json()["ahead_count"] == 0
            assert surv_res.json()["queue_position"] == 1


def test_multifile_bundle_and_add_to_bundle_continuation() -> None:
    """Multi-file bundle with continuation reuses status_token, counts as 1 order, tracks progress."""
    _build_test_state()
    app = create_app()
    with TestClient(app) as client:
        # Initial 2-file bundle upload
        b_up1 = _upload_pdf(
            client,
            filename="bundle_part1.pdf",
            bundle_mode=True,
            files_count=2,
            headers={"CF-Connecting-IP": "198.51.100.30"},
        )
        bundle_id = b_up1["bundle_id"]
        token1 = b_up1["status_token"]
        assert bundle_id

        # Continue adding 1 more file to the same bundle (#btn-add-to-bundle)
        b_up2 = _upload_pdf(
            client,
            filename="bundle_part2.pdf",
            bundle_id=bundle_id,
            files_count=1,
            headers={"CF-Connecting-IP": "198.51.100.30"},
        )
        assert b_up2["status_token"] == token1
        assert b_up2["tag"] == b_up1["tag"]

        # Standalone order behind the 3-file bundle
        behind = _upload_pdf(
            client,
            filename="behind.pdf",
            headers={"CF-Connecting-IP": "198.51.100.31"},
        )
        behind_snap = client.get(
            "/api/public/job-status", params={"token": behind["status_token"]}
        ).json()
        # The 3-file bundle counts as 1 order ahead
        assert behind_snap["ahead_count"] == 1
        assert behind_snap["queue_position"] == 2

        with client.websocket_connect(f"/ws/job-status?token={token1}") as ws:
            init = ws.receive_json()
            assert init["status"] == "queued"
            assert init["total_files"] == 3
            assert init["printed_files"] == 0

            # Print entire bundle
            p_res = client.post(f"/api/bundles/{bundle_id}/print")
            assert p_res.status_code == 200
            assert p_res.json()["printed_count"] == 3

            frames = [ws.receive_json() for _ in range(4)]
            # Frame 0: printing 0/3; Frame 1: printing 1/3; Frame 2: printing 2/3; Frame 3: completed 3/3
            assert frames[0]["status"] == "printing"
            assert frames[0]["printed_files"] == 0
            assert frames[1]["status"] == "printing"
            assert frames[1]["printed_files"] == 1
            assert frames[2]["status"] == "printing"
            assert frames[2]["printed_files"] == 2
            assert frames[3]["status"] == "completed"
            assert frames[3]["printed_files"] == 3
            assert frames[3]["total_files"] == 3
            assert frames[3]["label_tr"] == "Hazır — Kasadan teslim alabilirsiniz"


def test_cloudflare_tunnel_acl_and_capability_security() -> None:
    """Public status endpoints work over Cloudflare Tunnel; invalid/excess connections are rejected."""
    _build_test_state()
    app = create_app()
    tunnel_headers = {"CF-Connecting-IP": "198.51.100.99", "CF-Ray": "abc123def"}

    with TestClient(app) as client:
        up = _upload_pdf(
            client,
            filename="secret_cv_2026.pdf",
            headers=tunnel_headers,
        )
        status_token = up["status_token"]

        # Valid token succeeds via tunnel
        pub_res = client.get(
            "/api/public/job-status",
            params={"token": status_token},
            headers=tunnel_headers,
        )
        assert pub_res.status_code == 200
        assert pub_res.headers.get("cache-control") == "no-store"
        assert pub_res.json()["tag"] == up["tag"]

        # Invalid/guessed tokens rejected with 404
        bad_res = client.get(
            "/api/public/job-status",
            params={"token": "guessed_token_1234567890"},
            headers=tunnel_headers,
        )
        assert bad_res.status_code == 404
        assert bad_res.json() == {"detail": "Sıra kaydı bulunamadı veya süresi doldu."}

        # Short token (< 16 chars) rejected with 422
        short_res = client.get(
            "/api/public/job-status",
            params={"token": "#01"},
            headers=tunnel_headers,
        )
        assert short_res.status_code == 422

        # WS /ws/job-status succeeds via tunnel and enforces max 3 concurrent connections
        with (
            client.websocket_connect(
                f"/ws/job-status?token={status_token}", headers=tunnel_headers
            ) as ws1,
            client.websocket_connect(
                f"/ws/job-status?token={status_token}", headers=tunnel_headers
            ) as ws2,
            client.websocket_connect(
                f"/ws/job-status?token={status_token}", headers=tunnel_headers
            ) as ws3,
        ):
            assert ws1.receive_json()["tag"] == up["tag"]
            assert ws2.receive_json()["tag"] == up["tag"]
            assert ws3.receive_json()["tag"] == up["tag"]

            # 4th concurrent connection for same token rejected with 1008
            with (
                pytest.raises(WebSocketDisconnect) as exc_4th,
                client.websocket_connect(
                    f"/ws/job-status?token={status_token}", headers=tunnel_headers
                ),
            ):
                pass
            assert exc_4th.value.code == 1008

        # Invalid WS token rejected with 1008
        with (
            pytest.raises(WebSocketDisconnect) as exc_bad_ws,
            client.websocket_connect(
                "/ws/job-status?token=guessed_token_1234567890",
                headers=tunnel_headers,
            ),
        ):
            pass
        assert exc_bad_ws.value.code == 1008

        # Kiosk endpoints remain strictly blocked over tunnel
        assert client.get("/api/jobs", headers=tunnel_headers).status_code == 403
        with (
            pytest.raises(WebSocketDisconnect) as exc_kiosk,
            client.websocket_connect("/ws/kiosk", headers=tunnel_headers),
        ):
            pass
        assert exc_kiosk.value.code == 1008


def test_zero_trace_payload_and_tracker_retention_bounds() -> None:
    """Snapshots leak zero filenames/IPs/PDFs; tracker evicts terminal records after 300s and caps at 500."""
    state, _ = _build_test_state()
    app = create_app()
    secret_ip = "198.51.100.77"
    secret_filename = "gizli_sozlesme_2026_personal.pdf"

    with TestClient(app) as client:
        up = _upload_pdf(
            client,
            filename=secret_filename,
            headers={"CF-Connecting-IP": secret_ip},
        )
        token = up["status_token"]
        snap = client.get("/api/public/job-status", params={"token": token}).json()

        serialized = json.dumps(snap, ensure_ascii=False)
        assert secret_filename not in serialized
        assert secret_ip not in serialized
        assert "%PDF-" not in serialized
        assert up["job_id"] not in serialized
        assert set(snap.keys()) == {
            "type",
            "tag",
            "status",
            "ahead_count",
            "queue_position",
            "total_files",
            "printed_files",
            "remaining_ttl_seconds",
            "label_tr",
        }

        # Verify tracker internal record contains zero sensitive data
        record = state.customer_status_tracker._records[token]
        rec_repr = repr(record)
        assert secret_filename not in rec_repr
        assert secret_ip not in rec_repr

    # Unit check: terminal retention (300s) and max capacity (500)
    tracker = CustomerStatusTracker(terminal_retention_seconds=300.0, max_records=500)
    store = EphemeralMemoryStore(max_capacity=99)

    tok_term = tracker.register_order("#01", ["j-term"], now=1000.0)
    tracker.mark_completed("j-term", now=1005.0)
    assert tracker.get_snapshot(tok_term, store, now=1304.0) is not None
    assert tracker.get_snapshot(tok_term, store, now=1305.0) is None

    # Cap at 500 records, evicting oldest terminal first
    active_tok = tracker.register_order("#02", ["j-active"], now=2000.0)
    term_tokens: list[str] = []
    for idx in range(510):
        t = tracker.register_order(
            f"#{idx % 99:02d}", [f"j-{idx}"], now=2001.0 + idx * 0.1
        )
        if idx < 20:
            tracker.mark_completed(f"j-{idx}", now=2001.0 + idx * 0.1 + 0.05)
            term_tokens.append(t)

    assert len(tracker._records) == 500
    # Oldest terminal records were evicted first, active record preserved
    assert term_tokens[0] not in tracker._records
    assert active_tok in tracker._records


def test_bundle_cancel_reorder_and_expired_bundle_renewal() -> None:
    """Bundle cancel, drag-and-drop reorder, and expired bundle renewal behave accurately."""
    state, _ = _build_test_state()
    app = create_app()
    with TestClient(app) as client:
        b_up = _upload_pdf(
            client,
            filename="bundle.pdf",
            bundle_mode=True,
            files_count=2,
            headers={"CF-Connecting-IP": "198.51.100.40"},
        )
        s_up = _upload_pdf(
            client,
            filename="solo.pdf",
            headers={"CF-Connecting-IP": "198.51.100.41"},
        )

        with (
            client.websocket_connect(
                f"/ws/job-status?token={b_up['status_token']}"
            ) as ws_b,
            client.websocket_connect(
                f"/ws/job-status?token={s_up['status_token']}"
            ) as ws_s,
        ):
            assert ws_b.receive_json()["ahead_count"] == 0
            assert ws_s.receive_json()["ahead_count"] == 1

            # Drag-and-drop reorder placing solo ahead of bundle
            reorder_res = client.post(
                "/api/kiosk/jobs/reorder",
                json={
                    "job_ids": [s_up["job_id"], *[j["job_id"] for j in b_up["jobs"]]]
                },
            )
            assert reorder_res.status_code == 200
            assert ws_s.receive_json()["ahead_count"] == 0
            assert ws_b.receive_json()["ahead_count"] == 1

            # Cancel bundle -> bundle WS receives cancelled, solo moves to 0 (already 0)
            del_res = client.delete(f"/api/bundles/{b_up['bundle_id']}")
            assert del_res.status_code == 200
            assert ws_b.receive_json()["status"] == "cancelled"

        # If a bundle previously expired, reusing the same bundle_id creates a fresh token
        tracker = state.customer_status_tracker
        tok_old = tracker.register_order(
            "#05", ["j-exp-1"], bundle_id="b-exp", now=100.0
        )
        tracker.mark_expired("j-exp-1", now=200.0)
        tok_new = tracker.register_order(
            "#06", ["j-exp-2"], bundle_id="b-exp", now=210.0
        )
        assert tok_new != tok_old
