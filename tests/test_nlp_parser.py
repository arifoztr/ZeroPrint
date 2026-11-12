"""
Unit and API integration tests for ZeroPrint NLP Print Settings Terminal (NLP-Baski-Terminali).

Covers:
- Turkish rule-based NLP fallback parser (`parse_turkish_print_command_fallback`)
- Schema normalization and bounds clamping (`normalize_print_settings`)
- Local Ollama sync & async client integration with automatic offline fallback
- PDF Engine `odd` and `even` page range parsing and extraction (`parse_page_range`, `extract_pages`)
- FastAPI `POST /api/smart/nlp-parse` and `PATCH /api/kiosk/jobs/{job_id}/settings`
"""

from __future__ import annotations

import io
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.nlp_parser import (
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_V2_CONTEXT,
    normalize_print_settings,
    parse_print_command,
    parse_print_command_async,
    parse_turkish_print_command_fallback,
    resolve_target_files,
    split_nlp_clauses,
)
from core.pdf_engine import (
    PdfPolicyError,
    PDFValidationError,
    extract_pages,
    inspect_pdf,
    parse_page_range,
)
from server.app import create_app
from server.state import reset_state


def _make_pdf(num_pages: int = 6) -> bytes:
    """Create an in-memory multi-page PDF for testing."""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestTurkishNlpFallback:
    """Tests for deterministic Turkish rule-based NLP fallback parser."""

    def test_default_duplex_is_double_sided_when_unspecified(self) -> None:
        """Verify that duplex defaults to True (Arkalı Önlü) when not specified in NLP commands."""
        # Unspecified duplex commands must default to True (Arkalı Önlü)
        assert parse_turkish_print_command_fallback("")["duplex"] is True
        assert parse_turkish_print_command_fallback("2 kopya")["duplex"] is True
        assert parse_turkish_print_command_fallback("renkli bas")["duplex"] is True
        assert parse_turkish_print_command_fallback("yatay 3 kopya")["duplex"] is True
        assert (
            parse_turkish_print_command_fallback("tek sayfalar 1 kopya")["duplex"]
            is True
        )
        assert parse_turkish_print_command_fallback("çift sayfalar")["duplex"] is True

        # Explicit single-sided commands must yield False (Tek Yüz)
        assert parse_turkish_print_command_fallback("tek yüz")["duplex"] is False
        assert parse_turkish_print_command_fallback("tek taraflı")["duplex"] is False
        assert parse_turkish_print_command_fallback("tek taraf")["duplex"] is False
        assert parse_turkish_print_command_fallback("tek yön")["duplex"] is False
        assert parse_turkish_print_command_fallback("tek yönlü")["duplex"] is False
        assert parse_turkish_print_command_fallback("simplex")["duplex"] is False
        assert (
            parse_turkish_print_command_fallback("arkalı önlü olmasın")["duplex"]
            is False
        )
        assert (
            parse_turkish_print_command_fallback("çift taraflı olmasın")["duplex"]
            is False
        )

        # Explicit double-sided commands must yield True
        assert parse_turkish_print_command_fallback("arkalı önlü")["duplex"] is True
        assert parse_turkish_print_command_fallback("çift taraflı")["duplex"] is True
        assert parse_turkish_print_command_fallback("duplex")["duplex"] is True
        assert parse_turkish_print_command_fallback("dubleks")["duplex"] is True
        assert parse_turkish_print_command_fallback("tek yüz olmasın")["duplex"] is True

        # normalize_print_settings defaults to True when duplex is omitted
        assert normalize_print_settings({})["duplex"] is True
        assert normalize_print_settings({"copies": 3})["duplex"] is True

        # LLM guard: if prompt did not request single-sided, LLM outputting false is corrected to True
        corrected = normalize_print_settings(
            {"copies": 2, "color": True, "duplex": False},
            fallback_prompt="2 kopya renkli bas",
        )
        assert corrected["duplex"] is True

        # But if user explicitly said single-sided, False is honored
        honored_false = normalize_print_settings(
            {"copies": 2, "color": True, "duplex": False},
            fallback_prompt="2 kopya renkli tek yüz bas",
        )
        assert honored_false["duplex"] is False

    def test_system_prompt_contains_schema_keys(self) -> None:
        """SYSTEM_PROMPT must specify all 5 schema fields and JSON-only constraint."""
        for key in ("copies", "color", "duplex", "page_range", "orientation"):
            assert key in SYSTEM_PROMPT
        assert "JSON" in SYSTEM_PROMPT

    def test_prototype_canonical_sentence(self) -> None:
        """'İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al' matches exact spec."""
        res = parse_turkish_print_command_fallback(
            "İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al"
        )
        assert res == {
            "action": "set_settings",
            "target": None,
            "duration_minutes": None,
            "copies": 2,
            "color": False,
            "duplex": True,
            "page_range": "1-5",
            "orientation": "portrait",
            "source": "fallback",
        }

    @pytest.mark.parametrize(
        "prompt,expected",
        [
            (
                "3 adet renkli yatay çift taraflı bas",
                {
                    "copies": 3,
                    "color": True,
                    "duplex": True,
                    "page_range": "all",
                    "orientation": "landscape",
                },
            ),
            (
                "Sadece tek sayfaları renkli üç kopya çıkar",
                {
                    "copies": 3,
                    "color": True,
                    "duplex": True,
                    "page_range": "odd",
                    "orientation": "portrait",
                },
            ),
            (
                "Çift sayfaları önlü arkalı beş tane siyah beyaz",
                {
                    "copies": 5,
                    "color": False,
                    "duplex": True,
                    "page_range": "even",
                    "orientation": "portrait",
                },
            ),
            (
                "2'den 7'ye kadar yatay 4 nüsha",
                {
                    "copies": 4,
                    "color": False,
                    "duplex": True,
                    "page_range": "2-7",
                    "orientation": "landscape",
                },
            ),
            (
                "Sadece 3. sayfayı renkli 2'şer adet al",
                {
                    "copies": 2,
                    "color": True,
                    "duplex": True,
                    "page_range": "3",
                    "orientation": "portrait",
                },
            ),
            (
                "1, 3, 5 sayfaları dikey tek yüz siyah-beyaz",
                {
                    "copies": 1,
                    "color": False,
                    "duplex": False,
                    "page_range": "1,3,5",
                    "orientation": "portrait",
                },
            ),
            (
                "Baştan dört sayfa ikişer kopya renkli olmasın arkalı önlü olmasın",
                {
                    "copies": 2,
                    "color": False,
                    "duplex": False,
                    "page_range": "1-4",
                    "orientation": "portrait",
                },
            ),
            (
                "sadece çiftler yan 10 tane",
                {
                    "copies": 10,
                    "color": False,
                    "duplex": True,
                    "page_range": "even",
                    "orientation": "landscape",
                },
            ),
            (
                "2 kopya renkli bas",
                {
                    "copies": 2,
                    "color": True,
                    "duplex": True,
                    "page_range": "all",
                    "orientation": "portrait",
                },
            ),
            (
                "tek taraflı 3 kopya",
                {
                    "copies": 3,
                    "color": False,
                    "duplex": False,
                    "page_range": "all",
                    "orientation": "portrait",
                },
            ),
            (
                "tek yüz olmasın 2 kopya",
                {
                    "copies": 2,
                    "color": False,
                    "duplex": True,
                    "page_range": "all",
                    "orientation": "portrait",
                },
            ),
        ],
    )
    def test_various_turkish_commands(
        self, prompt: str, expected: dict[str, Any]
    ) -> None:
        """Verify accurate extraction across diverse Turkish phrasing."""
        res = parse_turkish_print_command_fallback(prompt)
        for k, v in expected.items():
            assert res[k] == v, f"Mismatch for key {k!r} on prompt {prompt!r}"
        assert res["source"] == "fallback"

    def test_normalize_print_settings_clamping_and_types(self) -> None:
        """normalize_print_settings clamps copies 1..99 and normalizes string types."""
        raw = {
            "copies": 250,
            "color": "evet",
            "duplex": "true",
            "page_range": " 2 - 6 , 9 ",
            "orientation": "yatay",
        }
        norm = normalize_print_settings(raw)
        assert norm == {
            "action": "set_settings",
            "target": None,
            "duration_minutes": None,
            "copies": 99,
            "color": True,
            "duplex": True,
            "page_range": "2-6,9",
            "orientation": "landscape",
        }

        norm_low = normalize_print_settings(
            {"copies": -5, "color": 0, "duplex": "hayır", "page_range": "invalid-range"}
        )
        assert norm_low["action"] == "set_settings"
        assert norm_low["target"] is None
        assert norm_low["duration_minutes"] is None
        assert norm_low["copies"] == 1
        assert norm_low["color"] is False
        assert norm_low["duplex"] is False
        assert norm_low["page_range"] == "all"
        assert norm_low["orientation"] == "portrait"

    @pytest.mark.parametrize(
        "prompt,expected_target",
        [
            ("Kuyruktaki ilk işi yazdır", "next"),
            ("Sıradaki işi çıkar", "next"),
            ("İlk işi bas", "next"),
            ("Sıradakini yazdır", "next"),
            ("Tüm kuyruğu yazdır", "all"),
            ("Bekleyen tüm işleri bas", "all"),
            ("Hepsini bas", "all"),
            ("Kuyruktaki her şeyi yazdır", "all"),
            ("#ABC nolu işi yazdır", "#ABC"),
            ("#02 nolu işi bas", "#02"),
            ("3. işi yazdır", "3"),
            ("5. işi bas", "5"),
        ],
    )
    def test_queue_print_action_extraction(
        self, prompt: str, expected_target: str
    ) -> None:
        """Verify queue print command actions and target extraction."""
        res = parse_turkish_print_command_fallback(prompt)
        assert res["action"] == "print_job"
        assert res["target"] == expected_target
        assert res["duration_minutes"] is None
        assert res["source"] == "fallback"

    @pytest.mark.parametrize(
        "prompt,expected_action,expected_duration",
        [
            (
                "Önümüzdeki 1 saat boyunca kuyruğa gelen işleri yazdır",
                "start_autopilot",
                60,
            ),
            ("30 dakika boyunca gelen tüm işleri otomatik bas", "start_autopilot", 30),
            ("1 saat otomatik yazdır", "start_autopilot", 60),
            ("Yarım saat otomatik bas", "start_autopilot", 30),
            ("45 dk otomatik yazdır", "start_autopilot", 45),
            ("Otopilotu başlat", "start_autopilot", 60),
            ("Otomatik yazdırmayı aç", "start_autopilot", 60),
            ("Otopilotu durdur", "stop_autopilot", None),
            ("Otomatik yazdırmayı kapat", "stop_autopilot", None),
            ("otopilot kapat", "stop_autopilot", None),
        ],
    )
    def test_autopilot_mode_action_extraction(
        self, prompt: str, expected_action: str, expected_duration: int | None
    ) -> None:
        """Verify start and stop autopilot mode command classification and duration extraction."""
        res = parse_turkish_print_command_fallback(prompt)
        assert res["action"] == expected_action
        assert res["target"] is None
        assert res["duration_minutes"] == expected_duration
        assert res["source"] == "fallback"


class TestOllamaIntegrationAndFallback:
    """Tests for local Ollama sync/async calls and fallback resilience."""

    def test_sync_ollama_http_success(self) -> None:
        """When local Ollama responds with valid JSON, source is 'ollama'."""
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "message": {
                "content": '{"copies": 4, "color": true, "duplex": true, "page_range": "odd", "orientation": "landscape"}'
            }
        }

        with patch("httpx.Client.post", return_value=mock_response):
            result = parse_print_command(
                "tek sayfaları 4 kopya renkli yatay arkalı önlü"
            )

        assert result == {
            "action": "set_settings",
            "target": None,
            "duration_minutes": None,
            "copies": 4,
            "color": True,
            "duplex": True,
            "page_range": "odd",
            "orientation": "landscape",
            "source": "ollama",
        }

    def test_sync_ollama_offline_fallback(self) -> None:
        """When local Ollama raises ConnectError, parser falls back deterministically."""
        with patch(
            "httpx.Client.post",
            side_effect=httpx.ConnectError("Connection refused"),
        ):
            result = parse_print_command(
                "İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al"
            )

        assert result["copies"] == 2
        assert result["color"] is False
        assert result["duplex"] is True
        assert result["page_range"] == "1-5"
        assert result["orientation"] == "portrait"
        assert result["source"] == "fallback"

    @pytest.mark.anyio
    async def test_async_ollama_success_and_fallback(self) -> None:
        """Verify parse_print_command_async handles both Ollama JSON and ConnectError fallback."""
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "message": {
                "content": '```json\n{"copies": 2, "color": false, "duplex": true, "page_range": "even", "orientation": "portrait"}\n```'
            }
        }

        with patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            return_value=mock_response,
        ):
            res_ok = await parse_print_command_async(
                "çift sayfalar 2 kopya arkalı önlü"
            )
        assert res_ok["page_range"] == "even"
        assert res_ok["copies"] == 2
        assert res_ok["duplex"] is True
        assert res_ok["source"] == "ollama"

        with patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            side_effect=httpx.ConnectError("Ollama offline"),
        ):
            res_fb = await parse_print_command_async(
                "çift sayfalar 2 kopya arkalı önlü"
            )
        assert res_fb["page_range"] == "even"
        assert res_fb["copies"] == 2
        assert res_fb["duplex"] is True
        assert res_fb["source"] == "fallback"


class TestPdfEngineOddEven:
    """Tests for 'odd' and 'even' page range support in core.pdf_engine."""

    def test_parse_page_range_odd_and_even(self) -> None:
        """Verify 1-based odd and even page selection produces expected 0-based indices."""
        assert parse_page_range("odd", 6) == [0, 2, 4]
        assert parse_page_range("ODD", 5) == [0, 2, 4]
        assert parse_page_range("odd", 1) == [0]

        assert parse_page_range("even", 6) == [1, 3, 5]
        assert parse_page_range("EVEN", 5) == [1, 3]

    def test_parse_page_range_even_on_single_page_raises(self) -> None:
        """Requesting 'even' on a 1-page PDF must raise PdfPolicyError / PDFValidationError."""
        with pytest.raises(PDFValidationError, match="(?i)çift|even"):
            parse_page_range("even", 1)

    def test_extract_pages_odd_and_even(self) -> None:
        """extract_pages with 'odd' and 'even' extracts the exact page count."""
        pdf_6 = _make_pdf(6)
        odd_bytes = extract_pages(pdf_6, "odd")
        even_bytes = extract_pages(pdf_6, "even")

        assert inspect_pdf(odd_bytes) == 3
        assert inspect_pdf(even_bytes) == 3

        pdf_1 = _make_pdf(1)
        assert inspect_pdf(extract_pages(pdf_1, "odd")) == 1
        with pytest.raises(PdfPolicyError):
            extract_pages(pdf_1, "even")


class TestNlpApiRoutes:
    """API tests for POST /api/smart/nlp-parse and PATCH /api/kiosk/jobs/{job_id}/settings."""

    def setup_method(self) -> None:
        self.state = reset_state()
        self.app = create_app()
        self.client = TestClient(self.app)

    def test_nlp_parse_endpoint_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """POST /api/smart/nlp-parse returns structured print parameters with action classification."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")
        resp = self.client.post(
            "/api/smart/nlp-parse",
            json={"prompt": "İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["action"] == "set_settings"
        assert data["target"] is None
        assert data["duration_minutes"] is None
        assert data["copies"] == 2
        assert data["color"] is False
        assert data["duplex"] is True
        assert data["page_range"] == "1-5"
        assert data["orientation"] == "portrait"
        assert data["source"] in ("ollama", "fallback")

        # Test queue print command via API
        resp_q = self.client.post(
            "/api/smart/nlp-parse",
            json={"prompt": "Kuyruktaki ilk işi yazdır"},
        )
        assert resp_q.status_code == 200
        data_q = resp_q.json()
        assert data_q["action"] == "print_job"
        assert data_q["target"] == "next"

        # Test autopilot start command via API
        resp_ap = self.client.post(
            "/api/smart/nlp-parse",
            json={"prompt": "30 dakika boyunca gelen tüm işleri otomatik bas"},
        )
        assert resp_ap.status_code == 200
        data_ap = resp_ap.json()
        assert data_ap["action"] == "start_autopilot"
        assert data_ap["duration_minutes"] == 30

        # Test autopilot stop command via API
        resp_stop = self.client.post(
            "/api/smart/nlp-parse",
            json={"prompt": "Otopilotu durdur"},
        )
        assert resp_stop.status_code == 200
        data_stop = resp_stop.json()
        assert data_stop["action"] == "stop_autopilot"

    def test_nlp_parse_endpoint_validation_errors(self) -> None:
        """Empty or overly long prompts return HTTP 400."""
        resp_empty = self.client.post("/api/smart/nlp-parse", json={"prompt": "   "})
        assert resp_empty.status_code == 400

        resp_long = self.client.post("/api/smart/nlp-parse", json={"prompt": "a" * 505})
        assert resp_long.status_code == 400

    def test_kiosk_update_job_settings_direct_and_nlp(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PATCH /api/kiosk/jobs/{job_id}/settings updates job settings and recalculates sheets."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")
        pdf_bytes = _make_pdf(6)
        job = self.state.store.add_job(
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
        self.state.job_pages[job.job_id] = 6

        # 1. Update via natural language prompt on the job
        resp = self.client.patch(
            f"/api/kiosk/jobs/{job.job_id}/settings",
            json={"prompt": "İlk 4 sayfayı arkalı önlü 3 kopya yatay"},
        )
        assert resp.status_code == 200
        updated = resp.json()
        assert updated["copies"] == 3
        assert updated["duplex"] is True
        assert updated["page_range"] == "1-4"
        assert updated["orientation"] == "landscape"
        assert updated["total_faces"] == 4
        # 4 faces duplex -> 2 sheets
        assert updated["bw_pages"] == 2
        assert updated["total_sheets"] == 2

        # 2. Update with invalid page_range (e.g. page 10 on 6-page PDF) -> 400
        resp_bad = self.client.patch(
            f"/api/kiosk/jobs/{job.job_id}/settings",
            json={"page_range": "1-10"},
        )
        assert resp_bad.status_code == 400

        # 3. Non-existent job -> 404
        resp_404 = self.client.patch(
            "/api/kiosk/jobs/nonexistent-id/settings",
            json={"copies": 2},
        )
        assert resp_404.status_code == 404

    def test_frontend_ui_contracts_and_zero_emoji_compliance(self) -> None:
        """Verify Station, Mobile, and Kiosk NLP UI elements, bindings, and zero-emoji rule."""
        import pathlib
        import re

        root = pathlib.Path(__file__).resolve().parent.parent
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

        for rel_path in (
            "core/nlp_parser.py",
            "client/station/index.html",
            "client/station/css/style.css",
            "client/station/js/app.js",
            "client/mobile/index.html",
            "client/mobile/css/style.css",
            "client/mobile/js/app.js",
            "client/kiosk/index.html",
            "client/kiosk/css/style.css",
            "client/kiosk/js/app.js",
        ):
            path_obj = root / rel_path
            assert path_obj.exists(), f"Missing expected file: {rel_path}"
            content = path_obj.read_text(encoding="utf-8")
            # Allow approved UI icon characters (💬, ⚡, ✨, 🔍, 📸)
            sanitized_content = "".join(
                ch for ch in content if ch not in {"💬", "⚡", "✨", "🔍", "📸"}
            )
            assert not emoji_re.search(sanitized_content), (
                f"Emoji violation detected in {rel_path}"
            )

        for ui_path in (
            "client/station/index.html",
            "client/mobile/index.html",
            "client/kiosk/index.html",
        ):
            html = (root / ui_path).read_text(encoding="utf-8")
            js_file = (root / ui_path).parent / "js" / "app.js"
            bundle = html + (
                "\n" + js_file.read_text(encoding="utf-8") if js_file.exists() else ""
            )
            assert 'id="nlp-terminal-panel"' in html
            assert 'id="nlp-command-input"' in html
            assert 'id="btn-nlp-apply"' in html
            assert 'id="nlp-status-badge"' in html
            assert "/api/smart/nlp-parse" in bundle
            assert 'data-prompt="' in html
            assert 'getAttribute("data-prompt")' in bundle

        kiosk_html = (root / "client/kiosk/index.html").read_text(encoding="utf-8")
        kiosk_js_path = root / "client/kiosk/js/app.js"
        kiosk_bundle = kiosk_html + (
            "\n" + kiosk_js_path.read_text(encoding="utf-8")
            if kiosk_js_path.exists()
            else ""
        )
        assert 'id="nlp-target-job-select"' in kiosk_html
        assert "/api/kiosk/jobs/" in kiosk_bundle
        assert "/settings" in kiosk_bundle
        assert 'nlpStatusBadge.style.display = "block"' in kiosk_bundle

        # NLP v2 UI contract: clarification box, v2 context payload, XSS escapeHtml
        for ui_path in (
            "client/station/index.html",
            "client/mobile/index.html",
            "client/kiosk/index.html",
        ):
            role_dir = (root / ui_path).parent
            html = (root / ui_path).read_text(encoding="utf-8")
            css = (role_dir / "css" / "style.css").read_text(encoding="utf-8")
            js = (role_dir / "js" / "app.js").read_text(encoding="utf-8")
            assert 'id="nlp-clarification-box"' in html
            assert ".nlp-clarification-box" in css
            assert ".clarify-highlight" in css
            assert "active_index" in js
            assert "target_indices" in js
            assert "clarification" in js
            assert "escapeHtml(" in js
            assert "Eşleşen hedef" in js
            assert "Uygulanacak ayar değişikliği bulunamadı" in js


class TestNlpV2MultiFileAndParams:
    """Comprehensive QA tests for NLP v2 clause splitting, target resolution, v2 params, and ambiguity."""

    SAMPLE_FILES: ClassVar[list[dict[str, Any]]] = [
        {
            "index": 0,
            "id": "job-0",
            "filename": "DİLEKÇE_2026.pdf",
            "is_image": False,
            "current_settings": {"copies": 1, "color": False, "duplex": True},
        },
        {
            "index": 1,
            "id": "job-1",
            "filename": "fatura_ocak.pdf",
            "is_image": False,
            "current_settings": {"copies": 1, "color": False, "duplex": True},
        },
        {
            "index": 2,
            "id": "job-2",
            "filename": "fatura_şubat.pdf",
            "is_image": False,
            "current_settings": {"copies": 1, "color": False, "duplex": True},
        },
        {
            "index": 3,
            "id": "job-3",
            "filename": "kimlik_ön.jpg",
            "is_image": True,
            "current_settings": {"copies": 1, "color": True, "duplex": False},
        },
        {
            "index": 4,
            "id": "job-4",
            "filename": "kimlik_arka.png",
            "is_image": True,
            "current_settings": {"copies": 1, "color": True, "duplex": False},
        },
        {
            "index": 5,
            "id": "job-5",
            "filename": "ders_sunumu.pptx",
            "is_image": False,
            "current_settings": {"copies": 1, "color": False, "duplex": True},
        },
        {
            "index": 6,
            "id": "job-6",
            "filename": "özgeçmiş.docx",
            "is_image": False,
            "current_settings": {"copies": 1, "color": False, "duplex": True},
        },
    ]

    def test_multi_clause_splitting_and_non_splitting(self) -> None:
        """Verify splitting on ';', '.', ',', conjunctions while preserving page lists & single-target modifiers."""
        assert split_nlp_clauses(
            "1. dosyayı A3 yap; 2. dosyayı renkli bas. Sonuncuyu 180 derece döndür",
            files=self.SAMPLE_FILES,
        ) == [
            "1. dosyayı A3 yap",
            "2. dosyayı renkli bas",
            "Sonuncuyu 180 derece döndür",
        ]

        assert split_nlp_clauses(
            "ilk dosyayı renkli yap, ayrıca diğerlerini S/B tek yüz bas",
            files=self.SAMPLE_FILES,
        ) == [
            "ilk dosyayı renkli yap",
            "diğerlerini S/B tek yüz bas",
        ]

        assert split_nlp_clauses(
            "fotoğrafları 90 derece döndür sonra pdf'leri 2'li yap",
            files=self.SAMPLE_FILES,
        ) == [
            "fotoğrafları 90 derece döndür",
            "pdf'leri 2'li yap",
        ]

        # Numeric page list & conjunction without new target must NOT split
        assert split_nlp_clauses(
            "1, 3, 5 sayfaları renkli ve arkalı önlü bas",
            files=self.SAMPLE_FILES,
        ) == ["1, 3, 5 sayfaları renkli ve arkalı önlü bas"]

        assert split_nlp_clauses(
            "2 kopya renkli ve arkalı önlü A3 yap",
            files=self.SAMPLE_FILES,
        ) == ["2 kopya renkli ve arkalı önlü A3 yap"]

        # Station/Mobile built-in quick chip must NOT split on 've S/B yap'
        assert split_nlp_clauses(
            "Görselleri 90 derece döndür ve S/B yap",
            files=self.SAMPLE_FILES,
        ) == ["Görselleri 90 derece döndür ve S/B yap"]

    def test_positional_all_remaining_active_targets(self) -> None:
        """Verify ilk, ikinci, 3., sonuncu, hepsi, diğerleri, and bu dosya resolution."""
        assert resolve_target_files("ilk dosyayı renkli yap", self.SAMPLE_FILES)[
            "target_indices"
        ] == [0]
        assert resolve_target_files("ikinci dosyayı A3 yap", self.SAMPLE_FILES)[
            "target_indices"
        ] == [1]
        assert resolve_target_files("3. dosyayı tek yüz yap", self.SAMPLE_FILES)[
            "target_indices"
        ] == [2]
        assert resolve_target_files(
            "sonuncu dosyayı 180 derece döndür", self.SAMPLE_FILES
        )["target_indices"] == [6]
        assert resolve_target_files("hepsini S/B bas", self.SAMPLE_FILES)[
            "target_indices"
        ] == [0, 1, 2, 3, 4, 5, 6]
        rem = resolve_target_files(
            "diğerlerini tek yüz bas",
            self.SAMPLE_FILES,
            active_index=0,
            previously_targeted={0, 1},
        )
        assert rem["target_type"] == "remaining"
        assert rem["target_indices"] == [2, 3, 4, 5, 6]

        act = resolve_target_files(
            "bu dosyayı 2 kopya al", self.SAMPLE_FILES, active_index=4
        )
        assert act["target_type"] == "active"
        assert act["target_indices"] == [4]

        # Multi-positional with bare dot: "2. ve 3. dosyayı renkli yap"
        multi_pos = resolve_target_files(
            "2. ve 3. dosyayı renkli yap", self.SAMPLE_FILES
        )
        assert multi_pos["target_type"] == "index"
        assert multi_pos["target_indices"] == [1, 2]

        # Out-of-range positional returns empty list safely
        oos = resolve_target_files("99. dosyayı renkli yap", self.SAMPLE_FILES)
        assert oos["target_type"] == "index"
        assert oos["target_indices"] == []

    def test_file_type_targets_never_ambiguous(self) -> None:
        """Verify type selectors (fotoğraflar, pdf'ler, sunum, word) resolve all matching files without ambiguity."""
        img_res = resolve_target_files(
            "fotoğrafları 90 derece döndür", self.SAMPLE_FILES
        )
        assert img_res["target_type"] == "type"
        assert img_res["target_indices"] == [3, 4]
        assert img_res["ambiguous"] is False

        pdf_res = resolve_target_files("pdf'leri 4'lü yap", self.SAMPLE_FILES)
        assert pdf_res["target_type"] == "type"
        assert pdf_res["target_indices"] == [0, 1, 2]
        assert pdf_res["ambiguous"] is False

        ppt_res = resolve_target_files("sunumu A3 yap", self.SAMPLE_FILES)
        assert ppt_res["target_type"] == "type"
        assert ppt_res["target_indices"] == [5]
        assert ppt_res["ambiguous"] is False

        doc_res = resolve_target_files("word dosyasını tek yüz bas", self.SAMPLE_FILES)
        assert doc_res["target_type"] == "type"
        assert doc_res["target_indices"] == [6]
        assert doc_res["ambiguous"] is False

    def test_turkish_fuzzy_matching_and_ambiguity_vs_plural(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify Turkish ASCII/suffix fuzzy matching, singular ambiguity clarification, and plural disambiguation."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")

        # Turkish uppercase İ / Ç / Ş / Ö / Ü + case suffix
        res_dil = parse_print_command(
            "dilekçeyi renkli bas", files=self.SAMPLE_FILES, active_index=0
        )
        assert res_dil["ambiguous"] is False
        assert len(res_dil["operations"]) == 1
        assert res_dil["operations"][0]["target_indices"] == [0]
        assert res_dil["operations"][0]["settings"] == {"color": True}

        res_oz = parse_print_command(
            "ozgecmisi 2 kopya bas", files=self.SAMPLE_FILES, active_index=0
        )
        assert res_oz["ambiguous"] is False
        assert res_oz["operations"][0]["target_indices"] == [6]
        assert res_oz["operations"][0]["settings"] == {"copies": 2}

        # Singular query matching multiple files -> ambiguous=True with candidates + pending_settings
        res_amb = parse_print_command(
            "faturayı 3 kopya A3 bas", files=self.SAMPLE_FILES, active_index=0
        )
        assert res_amb["ambiguous"] is True
        clarif = res_amb["clarification"]
        assert clarif is not None
        assert [c["index"] for c in clarif["candidates"]] == [1, 2]
        assert [c["id"] for c in clarif["candidates"]] == ["job-1", "job-2"]
        assert clarif["pending_action"] == "set_settings"
        assert clarif["pending_settings"] == {"copies": 3, "paper_size": "A3"}

        # Plural filename query matching multiple files -> ambiguous=False, targets both
        res_pl = parse_print_command(
            "faturaları 2 kopya bas", files=self.SAMPLE_FILES, active_index=0
        )
        assert res_pl["ambiguous"] is False
        assert res_pl["operations"][0]["target_indices"] == [1, 2]
        assert res_pl["operations"][0]["settings"] == {"copies": 2}

    def test_v2_new_parameters_and_normalization(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify paper_size, nup, rotation, and image_filter extraction & normalization."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")

        cases = [
            ("büyük kağıt 2'li bas", {"paper_size": "A3", "nup": 2}),
            ("A4 kağıt sayfaya 4 bas", {"paper_size": "A4", "nup": 4}),
            ("normal düzen 1'li", {"nup": 1}),
            ("sağa döndür", {"rotation": 90}),
            ("ters çevir", {"rotation": 180}),
            ("sola 90 derece döndür", {"rotation": 270}),
            ("döndürmeyi sıfırla", {"rotation": 0}),
            ("tarama modu yap", {"image_filter": "bw_binarize"}),
            ("gri tonlama yap", {"color": False, "image_filter": "grayscale"}),
            ("canlı renk parlat", {"image_filter": "color_enhanced"}),
            ("filtresiz orijinal", {"image_filter": "original"}),
        ]
        for prompt, expected_delta in cases:
            res = parse_print_command(
                prompt, files=[self.SAMPLE_FILES[3]], active_index=0
            )
            assert res["ambiguous"] is False
            assert res["operations"][0]["settings"] == expected_delta, (
                f"Failed on {prompt!r}"
            )

        norm = normalize_print_settings(
            {
                "paper_size": "buyuk kagit",
                "nup": "4'lü",
                "rotation": -90,
                "image_filter": "camscanner",
            },
            include_v2=True,
        )
        assert norm["paper_size"] == "A3"
        assert norm["nup"] == 4
        assert norm["rotation"] == 270
        assert norm["image_filter"] == "bw_binarize"
        assert norm["duplex"] is True

    def test_sparse_delta_and_duplex_preservation_in_v2(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Sparse operations[].settings only contain mentioned keys; duplex stays True unless simplex asked."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")

        res = parse_print_command(
            "1. dosyayı A3 yap, 2. dosyayı renkli bas",
            files=self.SAMPLE_FILES,
            active_index=0,
        )
        assert res["ambiguous"] is False
        assert res["duplex"] is True
        assert len(res["operations"]) == 2
        assert res["operations"][0]["target_indices"] == [0]
        assert res["operations"][0]["settings"] == {"paper_size": "A3"}
        assert res["operations"][1]["target_indices"] == [1]
        assert res["operations"][1]["settings"] == {"color": True}

        # Built-in quick chip + comma page list in v2 mode must NOT produce false ambiguity
        res_chip = parse_print_command(
            "Görselleri 90 derece döndür ve S/B yap",
            files=self.SAMPLE_FILES,
            active_index=0,
        )
        assert res_chip["ambiguous"] is False
        assert len(res_chip["operations"]) == 1
        assert res_chip["operations"][0]["target_indices"] == [3, 4]
        assert res_chip["operations"][0]["settings"] == {
            "rotation": 90,
            "color": False,
        }

        res_pages = parse_print_command(
            "1, 3, 5 sayfaları renkli ve arkalı önlü bas",
            files=self.SAMPLE_FILES,
            active_index=0,
        )
        assert res_pages["ambiguous"] is False
        assert res_pages["operations"][0]["target_indices"] == [0]
        assert res_pages["operations"][0]["settings"] == {
            "color": True,
            "duplex": True,
            "page_range": "1,3,5",
        }


class TestNlpV2OllamaAndApi:
    """Tests for v2 Ollama context injection, clamping, offline fallback, and v2 FastAPI routes."""

    def setup_method(self) -> None:
        self.state = reset_state()
        self.app = create_app()
        self.client = TestClient(self.app)

    @pytest.mark.anyio
    async def test_mock_ollama_v2_context_injection_and_clamping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Async parser injects SYSTEM_PROMPT_V2_CONTEXT + file context and clamps invalid Ollama indices/duplex."""
        monkeypatch.delenv("ZEROPRINT_NLP_OFFLINE", raising=False)
        files = [
            {
                "index": 0,
                "id": "f0",
                "filename": "rapor.pdf",
                "is_image": False,
                "current_settings": {"copies": 1, "paper_size": "A4"},
            },
            {
                "index": 1,
                "id": "f1",
                "filename": "foto.jpg",
                "is_image": True,
                "current_settings": {"copies": 1, "rotation": 0},
            },
        ]

        captured_payloads: list[dict[str, Any]] = []
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "message": {
                "content": (
                    '{"action": "set_settings", "duplex": false, "paper_size": "A3", '
                    '"operations": [{"target_type": "index", "target_indices": [99], '
                    '"settings": {"paper_size": "A3", "duplex": false}}]}'
                )
            }
        }

        async def _fake_post(
            _self: Any, url: str, json: dict[str, Any] | None = None, **kwargs: Any
        ) -> Any:
            if json is not None:
                captured_payloads.append(json)
            return mock_response

        with patch("httpx.AsyncClient.post", new=_fake_post):
            res = await parse_print_command_async(
                "bu dosyayı A3 yap", files=files, active_index=1
            )

        assert len(captured_payloads) == 1
        msgs = captured_payloads[0]["messages"]
        assert msgs[0]["content"] == SYSTEM_PROMPT_V2_CONTEXT
        assert "active_index): 1" in msgs[1]["content"]
        assert "[0] rapor.pdf" in msgs[1]["content"]
        assert "[1] foto.jpg" in msgs[1]["content"]

        # Invalid index 99 clamped to active_index=1; duplex false overridden to True
        assert res["source"] == "ollama"
        assert res["duplex"] is True
        assert res["paper_size"] == "A3"
        assert res["operations"][0]["target_indices"] == [1]
        assert res["operations"][0]["target_ids"] == ["f1"]
        assert res["operations"][0]["settings"]["duplex"] is True
        assert res["operations"][0]["settings"]["paper_size"] == "A3"

    @pytest.mark.anyio
    async def test_async_v2_offline_fallback(self) -> None:
        """When Ollama raises ConnectError in v2 context, parser falls back deterministically."""
        files = [
            {"index": 0, "id": "a", "filename": "tez.pdf", "is_image": False},
            {"index": 1, "id": "b", "filename": "ek.png", "is_image": True},
        ]
        with patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            side_effect=httpx.ConnectError("Connection refused"),
        ):
            res = await parse_print_command_async(
                "fotoğrafları 90 derece döndür", files=files, active_index=0
            )
        assert res["source"] == "fallback"
        assert res["duplex"] is True
        assert res["operations"][0]["target_indices"] == [1]
        assert res["operations"][0]["settings"] == {"rotation": 90}

    def test_api_nlp_parse_with_and_without_context(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """POST /api/smart/nlp-parse supports v1 (no files) and v2 (files + active_index + clarification)."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")

        # 1. Without files -> returns v1+v2 fields with defaults
        res_v1 = self.client.post(
            "/api/smart/nlp-parse",
            json={"prompt": "2 kopya A3 2'li bas"},
        )
        assert res_v1.status_code == 200
        d1 = res_v1.json()
        assert d1["copies"] == 2
        assert d1["paper_size"] == "A3"
        assert d1["nup"] == 2
        assert d1["duplex"] is True
        assert d1["operations"] == []
        assert d1["ambiguous"] is False

        # 2. With files context -> sparse operations
        ctx_files = [
            {"index": 0, "id": "j1", "filename": "fatura_ocak.pdf", "is_image": False},
            {"index": 1, "id": "j2", "filename": "fatura_subat.pdf", "is_image": False},
            {"index": 2, "id": "j3", "filename": "kart.jpg", "is_image": True},
        ]
        res_v2 = self.client.post(
            "/api/smart/nlp-parse",
            json={
                "prompt": "1. dosyayı A3 yap, fotoğrafları 270 derece döndür",
                "active_index": 0,
                "files": ctx_files,
            },
        )
        assert res_v2.status_code == 200
        d2 = res_v2.json()
        assert d2["ambiguous"] is False
        assert len(d2["operations"]) == 2
        assert d2["operations"][0]["target_indices"] == [0]
        assert d2["operations"][0]["settings"] == {"paper_size": "A3"}
        assert d2["operations"][1]["target_indices"] == [2]
        assert d2["operations"][1]["settings"] == {"rotation": 270}

        # 3. Ambiguous singular match via API
        res_amb = self.client.post(
            "/api/smart/nlp-parse",
            json={
                "prompt": "faturayı renkli yap",
                "active_index": 0,
                "files": ctx_files,
            },
        )
        assert res_amb.status_code == 200
        d_amb = res_amb.json()
        assert d_amb["ambiguous"] is True
        assert len(d_amb["clarification"]["candidates"]) == 2
        assert d_amb["clarification"]["pending_settings"] == {"color": True}

    def test_kiosk_job_settings_patch_with_v2_prompt_a3_and_nup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PATCH /api/kiosk/jobs/{job_id}/settings handles prompt with A3 and 2'li nup."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")
        job = self.state.store.add_job(
            filename="slaytlar.pdf",
            data=_make_pdf(8),
            copies=1,
            color=False,
            page_range="all",
            file_type="pdf",
            duplex=True,
            bw_pages=4,
            color_pages=0,
            total_faces=8,
        )
        job.pages = 8
        self.state.job_pages[job.job_id] = 8

        resp = self.client.patch(
            f"/api/kiosk/jobs/{job.job_id}/settings",
            json={"prompt": "A3 2'li arkalı önlü bas"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["paper_size"] == "A3"
        assert body["nup"] == 2
        assert body["duplex"] is True
        # 8 pages at 2-up = 4 faces; duplex -> 2 sheets
        assert body["total_faces"] == 4
        assert body["total_sheets"] == 2

        # Unsupported paper_size / nup rejected with HTTP 400
        assert (
            self.client.patch(
                f"/api/kiosk/jobs/{job.job_id}/settings",
                json={"paper_size": "A5"},
            ).status_code
            == 400
        )
        assert (
            self.client.patch(
                f"/api/kiosk/jobs/{job.job_id}/settings",
                json={"nup": 8},
            ).status_code
            == 400
        )

    def test_kiosk_job_settings_patch_prompt_preserves_unmentioned_fields(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PATCH /api/kiosk/jobs/{job_id}/settings with sparse prompt preserves existing job fields."""
        monkeypatch.setenv("ZEROPRINT_NLP_OFFLINE", "1")
        job = self.state.store.add_job(
            filename="rapor.pdf",
            data=_make_pdf(4),
            copies=3,
            color=True,
            page_range="all",
            file_type="pdf",
            duplex=False,
            bw_pages=0,
            color_pages=4,
            total_faces=4,
        )
        job.pages = 4
        self.state.job_pages[job.job_id] = 4

        resp = self.client.patch(
            f"/api/kiosk/jobs/{job.job_id}/settings",
            json={"prompt": "A3 yap"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["paper_size"] == "A3"
        assert body["copies"] == 3
        assert body["color"] is True
        assert body["duplex"] is False

    def test_nlp_parse_rejects_more_than_100_files(self) -> None:
        """POST /api/smart/nlp-parse returns HTTP 422 when files exceeds max_length=100."""
        too_many_files = [
            {"index": i, "id": f"j{i}", "filename": f"doc_{i}.pdf"} for i in range(101)
        ]
        resp = self.client.post(
            "/api/smart/nlp-parse",
            json={"prompt": "1. dosyayı renkli yap", "files": too_many_files},
        )
        assert resp.status_code == 422
