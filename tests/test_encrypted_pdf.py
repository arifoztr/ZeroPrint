"""Tests for RAM-only, Zero-Trace Encrypted PDF Unlock & Flattening Support."""

from __future__ import annotations

import hashlib
import io
import json
from typing import Any
from unittest.mock import AsyncMock

import pymupdf
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.actions import JavaScript
from pypdf.generic import DictionaryObject, NameObject, TextStringObject

from core.accounting import AccountingStore
from core.memory_store import EphemeralMemoryStore
from core.pdf_engine import (
    MAX_PAGES,
    PDFInvalidPasswordError,
    PDFPasswordRequiredError,
    PdfPolicyError,
    unlock_and_inspect_pdf,
)
from core.sanitizer import FileSanitizer
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from server.app import create_app
from server.state import AppState, set_state
from server.websocket import KioskConnectionManager
from spooler.win_spooler import PrinterInfo


class _MockSpooler:
    """In-memory mock spooler for verifying printability of unlocked PDFs."""

    def __init__(self) -> None:
        self.printers = [
            PrinterInfo(name="DeskJet", is_default=True, status=0, is_ready=True),
        ]
        self.printed_pdf_jobs: list[tuple[str, str, bytes, bool, int, bool]] = []

    def list_printers(self) -> list[PrinterInfo]:
        return list(self.printers)

    def select_idle_printer(self, preferred: str | None = None) -> str | None:
        return "DeskJet"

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
        self.printed_pdf_jobs.append(
            (printer_name, job_title, bytes(pdf_data), color, dpi, duplex)
        )


def _solve_pow(challenge: str, difficulty: int = 4) -> str:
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


def _make_test_env() -> tuple[TestClient, AppState, _MockSpooler]:
    qr = QRTokenManager(secret=b"test-secret-key-32-bytes-long!!!", step=45)
    pow_mgr = ProofOfWork(difficulty_bits=4, ttl=120.0)
    quota = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=1)
    store = EphemeralMemoryStore()
    spooler = _MockSpooler()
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
    client = TestClient(create_app(kiosk_manager=ws))
    return client, state, spooler


def _make_plain_pdf(num_pages: int = 1, text: str = "Hello ZeroPrint") -> bytes:
    doc = pymupdf.open()
    try:
        for idx in range(num_pages):
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 72), f"{text} p{idx + 1}")
        return bytes(doc.tobytes())
    finally:
        doc.close()


def _make_encrypted_pdf(
    user_pw: str = "",
    owner_pw: str = "owner_secret",
    num_pages: int = 2,
    encryption: int = pymupdf.PDF_ENCRYPT_AES_256,
) -> bytes:
    doc = pymupdf.open()
    try:
        for idx in range(num_pages):
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 72), f"Encrypted Page {idx + 1}")
        return bytes(
            doc.tobytes(
                encryption=encryption,
                user_pw=user_pw,
                owner_pw=owner_pw,
            )
        )
    finally:
        doc.close()


def _make_encrypted_js_pdf(password: str = "secret123") -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_open_action(JavaScript("app.alert('xss');"))
    writer.encrypt(password, "owner_pw", algorithm="RC4-128")
    bio = io.BytesIO()
    writer.write(bio)
    return bio.getvalue()


def _make_encrypted_launch_pdf(password: str = "secret123") -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer._root_object[NameObject("/OpenAction")] = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Action"),
            NameObject("/S"): NameObject("/Launch"),
            NameObject("/F"): TextStringObject("cmd.exe"),
        }
    )
    writer.encrypt(password, "owner_pw", algorithm="RC4-128")
    bio = io.BytesIO()
    writer.write(bio)
    return bio.getvalue()


class TestCoreEncryptedPdfEngine:
    """Unit tests for core.pdf_engine.unlock_and_inspect_pdf."""

    def test_user_locked_pdf_requires_password(self) -> None:
        enc = _make_encrypted_pdf(user_pw="parola123", owner_pw="owner123")
        with pytest.raises(PDFPasswordRequiredError):
            unlock_and_inspect_pdf(enc, password=None)
        with pytest.raises(PDFPasswordRequiredError):
            unlock_and_inspect_pdf(enc, password="")

    def test_wrong_and_overlong_password_rejected(self) -> None:
        enc = _make_encrypted_pdf(user_pw="parola123", owner_pw="owner123")
        with pytest.raises(PDFInvalidPasswordError):
            unlock_and_inspect_pdf(enc, password="wrong")
        with pytest.raises(PDFInvalidPasswordError):
            unlock_and_inspect_pdf(enc, password="x" * 257)

    def test_owner_only_lock_auto_unlocked(self) -> None:
        for enc_alg in (pymupdf.PDF_ENCRYPT_AES_256, pymupdf.PDF_ENCRYPT_RC4_128):
            enc = _make_encrypted_pdf(
                user_pw="", owner_pw="owner_only", num_pages=2, encryption=enc_alg
            )
            clean_bytes, pages = unlock_and_inspect_pdf(enc, password=None)
            assert pages == 2
            assert clean_bytes.startswith(b"%PDF-")
            assert b"/Encrypt" not in clean_bytes
            reader = PdfReader(io.BytesIO(clean_bytes))
            assert reader.is_encrypted is False
            assert len(reader.pages) == 2

    def test_encrypted_page_bomb_rejected_after_unlock(self) -> None:
        enc = _make_encrypted_pdf(user_pw="pw", owner_pw="own", num_pages=MAX_PAGES + 1)
        with pytest.raises(PdfPolicyError, match="exceeds maximum allowed"):
            unlock_and_inspect_pdf(enc, password="pw")


class TestEncryptedPdfApiFlow:
    """Integration tests for /api/preview and /api/upload with encrypted PDFs."""

    def test_user_encrypted_pdf_without_password_returns_422(self) -> None:
        client, state, _ = _make_test_env()
        token = state.qr_manager.current_token()
        locked_pdf = _make_encrypted_pdf(user_pw="Gizli123", owner_pw="Owner123")

        # 1. /api/preview without password
        res_prev = client.post(
            "/api/preview",
            files={"file": ("secret.pdf", locked_pdf, "application/pdf")},
            data={"token": token},
        )
        assert res_prev.status_code == 422
        body_prev = res_prev.json()
        assert body_prev["error_code"] == "PDF_PASSWORD_REQUIRED"
        assert "detail" in body_prev

        # 2. /api/upload without password
        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])
        res_up = client.post(
            "/api/upload",
            files={"file": ("secret.pdf", locked_pdf, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res_up.status_code == 422
        body_up = res_up.json()
        assert body_up["error_code"] == "PDF_PASSWORD_REQUIRED"
        assert body_up["file_index"] == 0
        assert body_up["filename"] == "secret.pdf"
        assert state.quota_manager.active_count("testclient") == 0
        assert len(state.store.list_jobs()) == 0

    def test_wrong_password_returns_422_invalid_password(self) -> None:
        client, state, _ = _make_test_env()
        token = state.qr_manager.current_token()
        locked_pdf = _make_encrypted_pdf(user_pw="DogruSifre", owner_pw="Owner123")

        # /api/preview wrong password
        res_prev = client.post(
            "/api/preview",
            files={"file": ("secret.pdf", locked_pdf, "application/pdf")},
            data={"token": token, "password": "YanlisSifre"},
        )
        assert res_prev.status_code == 422
        assert res_prev.json()["error_code"] == "PDF_INVALID_PASSWORD"

        # /api/upload wrong password
        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])
        res_up = client.post(
            "/api/upload",
            files={"file": ("secret.pdf", locked_pdf, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "password": "YanlisSifre",
            },
        )
        assert res_up.status_code == 422
        body_up = res_up.json()
        assert body_up["error_code"] == "PDF_INVALID_PASSWORD"
        assert body_up["file_index"] == 0
        assert body_up["filename"] == "secret.pdf"
        assert state.quota_manager.active_count("testclient") == 0

    def test_correct_password_unlocks_preview_upload_and_print(self) -> None:
        client, state, spooler = _make_test_env()
        token = state.qr_manager.current_token()
        pw = "AcikSifre2026!"
        locked_pdf = _make_encrypted_pdf(user_pw=pw, owner_pw="Owner123", num_pages=2)

        # /api/preview with correct password
        res_prev = client.post(
            "/api/preview",
            files={"file": ("report.pdf", locked_pdf, "application/pdf")},
            data={"token": token, "password": pw, "duplex": "true"},
        )
        assert res_prev.status_code == 200
        prev_json = res_prev.json()
        assert prev_json["total_document_pages"] == 2
        assert prev_json["total_sheets"] == 1
        assert len(prev_json["previews"]) == 2
        assert prev_json["previews"][0]["image_base64"]

        # /api/upload with correct password
        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])
        res_up = client.post(
            "/api/upload",
            files={"file": ("report.pdf", locked_pdf, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "password": pw,
                "duplex": "true",
            },
        )
        assert res_up.status_code == 200
        up_json = res_up.json()
        job_id = up_json["job_id"]
        assert up_json["pages"] == 2
        assert up_json["total_sheets"] == 1

        # Stored envelope decrypts to clean unencrypted %PDF-
        job = state.store.get_job(job_id)
        assert job is not None
        decrypted_payload = bytes(job.decrypt_payload())
        assert decrypted_payload.startswith(b"%PDF-")
        assert PdfReader(io.BytesIO(decrypted_payload)).is_encrypted is False

        # Printable through /api/jobs/{job_id}/print
        res_print = client.post(
            f"/api/jobs/{job_id}/print",
            json={"printer": "DeskJet"},
        )
        assert res_print.status_code == 200
        assert len(spooler.printed_pdf_jobs) == 1
        assert spooler.printed_pdf_jobs[0][2].startswith(b"%PDF-")

    def test_owner_only_encrypted_pdf_succeeds_without_password(self) -> None:
        client, state, _ = _make_test_env()
        token = state.qr_manager.current_token()
        owner_locked = _make_encrypted_pdf(
            user_pw="", owner_pw="KioskOwnerOnly99", num_pages=2
        )

        res_prev = client.post(
            "/api/preview",
            files={"file": ("owner_locked.pdf", owner_locked, "application/pdf")},
            data={"token": token},
        )
        assert res_prev.status_code == 200
        assert res_prev.json()["total_document_pages"] == 2

        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])
        res_up = client.post(
            "/api/upload",
            files={"file": ("owner_locked.pdf", owner_locked, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res_up.status_code == 200
        job_id = res_up.json()["job_id"]
        job = state.store.get_job(job_id)
        assert job is not None
        dec = bytes(job.decrypt_payload())
        assert PdfReader(io.BytesIO(dec)).is_encrypted is False

    def test_malicious_encrypted_pdf_rejected_after_unlock(self) -> None:
        client, state, _ = _make_test_env()
        token = state.qr_manager.current_token()
        pw = "MaliciousUnlockPw"

        for filename, payload in (
            ("evil_js.pdf", _make_encrypted_js_pdf(pw)),
            ("evil_launch.pdf", _make_encrypted_launch_pdf(pw)),
        ):
            res_prev = client.post(
                "/api/preview",
                files={"file": (filename, payload, "application/pdf")},
                data={"token": token, "password": pw},
            )
            assert res_prev.status_code == 400

            ch = client.get("/api/challenge").json()
            nonce = _solve_pow(ch["challenge"], ch["difficulty"])
            res_up = client.post(
                "/api/upload",
                files={"file": (filename, payload, "application/pdf")},
                data={
                    "token": token,
                    "pow_challenge": ch["challenge"],
                    "pow_nonce": nonce,
                    "password": pw,
                },
            )
            assert res_up.status_code == 400
            assert state.quota_manager.active_count("testclient") == 0
            assert len(state.store.list_jobs()) == 0

    def test_multifile_cart_upload_reports_file_index_and_accepts_per_file_password(
        self,
    ) -> None:
        client, state, _ = _make_test_env()
        token = state.qr_manager.current_token()
        normal_pdf = _make_plain_pdf(num_pages=1)
        pw = "SecondFilePass!"
        locked_pdf = _make_encrypted_pdf(user_pw=pw, owner_pw="Own", num_pages=2)

        # 1. Missing password for index 1 in multi-file cart upload
        ch1 = client.get("/api/challenge").json()
        nonce1 = _solve_pow(ch1["challenge"], ch1["difficulty"])
        res_fail = client.post(
            "/api/upload",
            files=[
                ("files", ("normal.pdf", normal_pdf, "application/pdf")),
                ("files", ("locked.pdf", locked_pdf, "application/pdf")),
            ],
            data={
                "token": token,
                "pow_challenge": ch1["challenge"],
                "pow_nonce": nonce1,
                "bundle_mode": "true",
                "file_settings": json.dumps([{"copies": 1}, {"copies": 2}]),
            },
        )
        assert res_fail.status_code == 422
        fail_body = res_fail.json()
        assert fail_body["error_code"] == "PDF_PASSWORD_REQUIRED"
        assert fail_body["file_index"] == 1
        assert fail_body["filename"] == "locked.pdf"
        # Partial bundle state must be rolled back completely
        assert len(state.store.list_jobs()) == 0
        assert len(state.store.list_bundles()) == 0
        assert state.quota_manager.active_count("testclient") == 0

        # 2. Supply password in file_settings[1]["password"]
        ch2 = client.get("/api/challenge").json()
        nonce2 = _solve_pow(ch2["challenge"], ch2["difficulty"])
        res_ok = client.post(
            "/api/upload",
            files=[
                ("files", ("normal.pdf", normal_pdf, "application/pdf")),
                ("files", ("locked.pdf", locked_pdf, "application/pdf")),
            ],
            data={
                "token": token,
                "pow_challenge": ch2["challenge"],
                "pow_nonce": nonce2,
                "bundle_mode": "true",
                "file_settings": json.dumps(
                    [{"copies": 1}, {"copies": 2, "password": pw}]
                ),
            },
        )
        assert res_ok.status_code == 200
        ok_body = res_ok.json()
        assert len(ok_body["jobs"]) == 2
        assert ok_body["pages"] == 3

    def test_zero_trace_password_never_persisted_or_broadcast(self) -> None:
        client, state, _ = _make_test_env()
        token = state.qr_manager.current_token()
        secret_pw = "UltraSecretCanaryPassword_9988!"
        locked_pdf = _make_encrypted_pdf(
            user_pw=secret_pw, owner_pw="Owner", num_pages=1
        )

        broadcasts: list[dict[str, Any]] = []
        state.ws_manager.broadcast_json = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda payload: broadcasts.append(payload)
        )

        ch = client.get("/api/challenge").json()
        nonce = _solve_pow(ch["challenge"], ch["difficulty"])
        res_up = client.post(
            "/api/upload",
            files={"file": ("canary.pdf", locked_pdf, "application/pdf")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "bundle_mode": "true",
                "file_settings": json.dumps([{"copies": 1, "password": secret_pw}]),
            },
        )
        assert res_up.status_code == 200
        job_id = res_up.json()["job_id"]

        # Check upload response, /api/jobs, /api/bundles, broadcasts
        assert secret_pw not in json.dumps(res_up.json())
        assert secret_pw not in json.dumps(broadcasts)

        jobs_res = client.get("/api/jobs")
        assert jobs_res.status_code == 200
        assert secret_pw not in jobs_res.text

        bundles_res = client.get("/api/bundles")
        assert bundles_res.status_code == 200
        assert secret_pw not in bundles_res.text

        # Print job and check accounting history
        print_res = client.post(
            f"/api/jobs/{job_id}/print",
            json={"printer": "DeskJet"},
        )
        assert print_res.status_code == 200

        history_res = client.get("/api/kiosk/history")
        assert history_res.status_code == 200
        assert len(history_res.json()) == 1
        assert secret_pw not in history_res.text

        report_res = client.get("/api/kiosk/accounting/report")
        assert report_res.status_code == 200
        assert secret_pw not in report_res.text
