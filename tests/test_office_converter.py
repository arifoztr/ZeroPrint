"""
Unit and integration tests for ZeroPrint In-Memory Headless Office Converter
(core/office_converter.py) and FastAPI upload/print integration.

Covers:
- Multi-page / long-text .docx -> flattened PDF conversion and page count verification
- Multi-slide .pptx -> flattened PDF conversion (3 slides = 3 PDF pages) with embedded media
- .docx containing tables (<w:tbl> / <w:tr> / <w:tc>) and headings
- Empty .docx and .pptx documents producing at least 1 valid PDF page
- XXE (<!DOCTYPE ...> / <!ENTITY ...>) and corrupted archive rejection with OfficeConversionError
- Compatibility of converted PDFs with core.pdf_engine.inspect_pdf, extract_pages,
  and render_pdf_pages_to_images
- End-to-end /api/upload and /api/jobs/{id}/print for .docx and .pptx (200 OK + RAM shredding)
- Over-limit (>50 pages/slides) Office document rejection on /api/upload
"""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from core.memory_store import EphemeralMemoryStore
from core.office_converter import (
    OfficeConversionError,
    convert_office_to_pdf,
    render_pdf_pages_to_images,
)
from core.pdf_engine import MAX_PAGES, extract_pages, inspect_pdf
from core.sanitizer import FileSanitizer
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from server.app import create_app
from server.state import AppState, set_state
from server.websocket import KioskConnectionManager
from spooler.win_spooler import PrinterInfo
from tests.test_server import MockSpooler, solve_pow

# ============================================================================
# In-Memory Office Document Builders (Zero Disk I/O)
# ============================================================================


def build_docx_in_ram(
    paragraphs: list[str] | None = None,
    tables: list[list[list[str]]] | None = None,
    heading: str | None = None,
    page_breaks_after: set[int] | None = None,
    raw_document_xml: bytes | None = None,
    with_embedded_image: bool = False,
) -> bytes:
    """Create an in-memory .docx ZIP container with paragraphs, tables, headings, or custom XML."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            b"<?xml version='1.0' encoding='UTF-8'?><Types></Types>",
        )

        if raw_document_xml is not None:
            zf.writestr("word/document.xml", raw_document_xml)
        else:
            body_parts: list[str] = []

            if heading:
                body_parts.append(
                    f"<w:p><w:pPr><w:pStyle w:val='Heading1'/></w:pPr>"
                    f"<w:r><w:t>{heading}</w:t></w:r></w:p>"
                )

            for idx, text in enumerate(paragraphs or []):
                br_xml = (
                    "<w:r><w:br w:type='page'/></w:r>"
                    if page_breaks_after and idx in page_breaks_after
                    else ""
                )
                body_parts.append(f"<w:p><w:r><w:t>{text}</w:t></w:r>{br_xml}</w:p>")

            for tbl in tables or []:
                tr_parts: list[str] = []
                for row in tbl:
                    tc_parts = [
                        f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>"
                        for cell in row
                    ]
                    tr_parts.append(f"<w:tr>{''.join(tc_parts)}</w:tr>")
                body_parts.append(f"<w:tbl>{''.join(tr_parts)}</w:tbl>")

            if with_embedded_image:
                img = Image.new("RGB", (160, 100), color=(30, 140, 220))
                img_buf = io.BytesIO()
                img.save(img_buf, format="PNG")
                zf.writestr("word/media/image1.png", img_buf.getvalue())
                zf.writestr(
                    "word/_rels/document.xml.rels",
                    b"<?xml version='1.0' encoding='UTF-8'?>"
                    b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                    b"<Relationship Id='rIdImg1' Type='image' Target='media/image1.png'/>"
                    b"</Relationships>",
                )
                body_parts.append(
                    "<w:p><w:r><w:drawing><a:blip xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' "
                    "xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships' "
                    "r:embed='rIdImg1'/></w:drawing></w:r></w:p>"
                )

            xml_str = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
                f"<w:body>{''.join(body_parts)}</w:body>"
                "</w:document>"
            )
            zf.writestr("word/document.xml", xml_str.encode("utf-8"))

    return buf.getvalue()


def build_pptx_in_ram(
    slides: list[list[str]] | None = None,
    with_slide_image: bool = False,
    raw_slide_xml: bytes | None = None,
) -> bytes:
    """Create an in-memory .pptx ZIP container with N slides and optional embedded media."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            b"<?xml version='1.0' encoding='UTF-8'?><Types></Types>",
        )
        zf.writestr(
            "ppt/presentation.xml",
            b"<?xml version='1.0' encoding='UTF-8'?>"
            b"<p:presentation xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'>"
            b"</p:presentation>",
        )

        if raw_slide_xml is not None:
            zf.writestr("ppt/slides/slide1.xml", raw_slide_xml)
        else:
            if with_slide_image:
                img = Image.new("RGB", (200, 120), color=(220, 80, 40))
                img_buf = io.BytesIO()
                img.save(img_buf, format="PNG")
                zf.writestr("ppt/media/slide_pic1.png", img_buf.getvalue())

            for idx, slide_Lines in enumerate(slides or [], start=1):
                p_nodes = "".join(
                    f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in slide_Lines
                )
                blip_node = ""
                if with_slide_image and idx == 1:
                    zf.writestr(
                        "ppt/slides/_rels/slide1.xml.rels",
                        b"<?xml version='1.0' encoding='UTF-8'?>"
                        b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                        b"<Relationship Id='rSlideImg1' Type='image' Target='../media/slide_pic1.png'/>"
                        b"</Relationships>",
                    )
                    blip_node = "<p:pic><p:blipFill><a:blip r:embed='rSlideImg1'/></p:blipFill></p:pic>"

                slide_xml = (
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    "<p:sld xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main' "
                    "xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' "
                    "xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'>"
                    f"<p:cSld><p:spTree><p:sp><p:txBody>{p_nodes}</p:txBody></p:sp>{blip_node}</p:spTree></p:cSld>"
                    "</p:sld>"
                )
                zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml.encode("utf-8"))

    return buf.getvalue()


# ============================================================================
# Core Unit Tests for convert_office_to_pdf
# ============================================================================


class TestOfficeConverterCore:
    """Direct in-memory conversion tests for DOCX and PPTX."""

    def test_docx_long_text_multipage_conversion(self) -> None:
        """Long multi-paragraph DOCX wraps and paginates into multiple flattened PDF pages."""
        long_paragraph = (
            "ZeroPrint Sıfır-İz Kiosk Mimarisinde DOCX belgeleri diske yazılmadan "
            "doğrudan RAM üzerinde düzleştirilmiş PDF sayfalarına dönüştürülür. "
        ) * 8
        paragraphs = [f"Bölüm {i}: {long_paragraph}" for i in range(1, 22)]

        docx_bytes = build_docx_in_ram(
            paragraphs=paragraphs,
            heading="ZeroPrint Teknik Mimari Raporu",
        )

        pdf_bytes = convert_office_to_pdf(docx_bytes, "docx")
        assert pdf_bytes.startswith(b"%PDF-")

        page_count = inspect_pdf(pdf_bytes)
        assert page_count >= 2

        # Verify compatibility with extract_pages and render_pdf_pages_to_images
        first_page_pdf = extract_pages(pdf_bytes, "1")
        assert inspect_pdf(first_page_pdf) == 1

        rendered_images = render_pdf_pages_to_images(pdf_bytes, dpi=100)
        assert len(rendered_images) == page_count
        assert all(img.width > 0 and img.height > 0 for img in rendered_images)

    def test_docx_with_tables_and_embedded_image(self) -> None:
        """DOCX containing structured tables (<w:tbl>) and embedded media converts cleanly."""
        table_data = [
            ["Modül Adı", "Görev Tanımı", "Durum"],
            ["FileSanitizer", "Sihirli Bayt ve ZIP Doğrulama", "Aktif"],
            ["OfficeConverter", "RAM İçi DOCX/PPTX -> PDF", "Aktif"],
            ["EphemeralMemoryStore", "0x00 Bellek İmhası", "Aktif"],
        ]
        docx_bytes = build_docx_in_ram(
            heading="Proje Modül Tablosu",
            paragraphs=["Aşağıdaki tablo sistem bileşenlerini özetlemektedir:"],
            tables=[table_data],
            with_embedded_image=True,
        )

        pdf_bytes = convert_office_to_pdf(docx_bytes, "docx")
        assert inspect_pdf(pdf_bytes) >= 1

        images = render_pdf_pages_to_images(pdf_bytes, dpi=120)
        assert len(images) >= 1
        # Verify the page is not completely blank white (table and text were drawn)
        extrema = images[0].convert("L").getextrema()
        assert extrema[0] < 255

    def test_pptx_three_slides_produces_three_pdf_pages(self) -> None:
        """3-slide PPTX converts to a 3-page flattened PDF (1 slide = 1 page)."""
        slides = [
            ["ZeroPrint Sunumu - Slayt 1", "Sıfır-İz (Zero-Trace) Mimari Özeti"],
            [
                "Güvenlik Katmanları - Slayt 2",
                "PoW, Dinamik QR ve Sihirli Bayt Denetimi",
            ],
            ["Bellek İmhası - Slayt 3", "Yazdırma Sonrası 0x00 Zeroization Garantisi"],
        ]
        pptx_bytes = build_pptx_in_ram(slides=slides, with_slide_image=True)

        pdf_bytes = convert_office_to_pdf(pptx_bytes, "pptx")
        assert pdf_bytes.startswith(b"%PDF-")
        assert inspect_pdf(pdf_bytes) == 3

        # Extract slides 2-3 via core.pdf_engine.extract_pages
        subset_pdf = extract_pages(pdf_bytes, "2-3")
        assert inspect_pdf(subset_pdf) == 2

        rendered = render_pdf_pages_to_images(pdf_bytes, dpi=100)
        assert len(rendered) == 3

    def test_empty_docx_and_pptx_produce_single_valid_page(self) -> None:
        """Even if a DOCX or PPTX has no text or slides, converter outputs 1 valid PDF page."""
        empty_docx = build_docx_in_ram(paragraphs=[])
        docx_pdf = convert_office_to_pdf(empty_docx, "docx")
        assert inspect_pdf(docx_pdf) == 1

        empty_pptx = build_pptx_in_ram(slides=[])
        pptx_pdf = convert_office_to_pdf(empty_pptx, "pptx")
        assert inspect_pdf(pptx_pdf) == 1

    @pytest.mark.parametrize(
        "malicious_xml",
        [
            (
                b"<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]>"
                b"<w:document><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
            ),
            (
                b"<?xml version='1.0'?><!DOCTYPE lolz [<!ENTITY lol 'lol'><!ENTITY lol2 '&lol;&lol;'>]>"
                b"<w:document><w:body><w:p><w:r><w:t>&lol2;</w:t></w:r></w:p></w:body></w:document>"
            ),
        ],
    )
    def test_xxe_and_xml_entity_bombs_rejected(self, malicious_xml: bytes) -> None:
        """XML payloads containing <!DOCTYPE or <!ENTITY must raise OfficeConversionError."""
        bad_docx = build_docx_in_ram(raw_document_xml=malicious_xml)
        with pytest.raises(OfficeConversionError, match="(?i)DOCTYPE|ENTITY|XXE"):
            convert_office_to_pdf(bad_docx, "docx")

        bad_pptx = build_pptx_in_ram(raw_slide_xml=malicious_xml)
        with pytest.raises(OfficeConversionError, match="(?i)DOCTYPE|ENTITY|XXE"):
            convert_office_to_pdf(bad_pptx, "pptx")

    def test_invalid_inputs_and_corrupted_archives_rejected(self) -> None:
        """Empty bytes, invalid file_type, or corrupted ZIP bytes raise OfficeConversionError."""
        with pytest.raises(OfficeConversionError, match="empty"):
            convert_office_to_pdf(b"", "docx")

        with pytest.raises(OfficeConversionError, match="Unsupported"):
            convert_office_to_pdf(b"PK\x03\x04...", "ods")

        with pytest.raises(OfficeConversionError, match="Corrupted|invalid"):
            convert_office_to_pdf(b"PK\x03\x04CORRUPTED_GARBAGE", "docx")

    def test_pptx_and_docx_nonstandard_zip_paths_and_corrupted_media_graceful_fallback(
        self,
    ) -> None:
        """Archive entries with backslashes, mixed casing, or corrupted embedded images do not crash conversion."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "[Content_Types].xml",
                b"<?xml version='1.0' encoding='UTF-8'?><Types></Types>",
            )
            zf.writestr(
                "PPT\\Presentation.XML",
                b"<?xml version='1.0' encoding='UTF-8'?><p:presentation xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'/>",
            )
            zf.writestr(
                "PPT\\Slides\\Slide1.XML",
                b"<?xml version='1.0' encoding='UTF-8'?>"
                b"<p:sld xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main' "
                b"xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' "
                b"xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'>"
                b"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Dayanikli Slayt 1</a:t></a:r></a:p></p:txBody></p:sp>"
                b"<p:pic><p:blipFill><a:blip r:embed='rBadImg'/></p:blipFill></p:pic>"
                b"</p:spTree></p:cSld></p:sld>",
            )
            zf.writestr(
                "PPT\\Slides\\_rels\\Slide1.XML.rels",
                b"<?xml version='1.0' encoding='UTF-8'?>"
                b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                b"<Relationship Id='rBadImg' Type='image' Target='../media/corrupt.png'/>"
                b"</Relationships>",
            )
            zf.writestr("PPT\\media\\corrupt.png", b"NOT_A_VALID_PNG_STREAM")

        pptx_payload = buf.getvalue()
        assert FileSanitizer.validate_magic_bytes(pptx_payload, "Sunum.PPTX") == "pptx"

        pdf_bytes = convert_office_to_pdf(pptx_payload, "pptx")
        assert pdf_bytes.startswith(b"%PDF-")
        assert inspect_pdf(pdf_bytes) == 1

    def test_office_max_pages_limit_enforced(self) -> None:
        """DOCX > 50 pages and PPTX > 50 slides must raise OfficeConversionError."""
        over_docx = build_docx_in_ram(
            paragraphs=[f"Sayfa {i}" for i in range(52)],
            page_breaks_after=set(range(51)),
        )
        with pytest.raises(OfficeConversionError, match="maximum allowed page limit"):
            convert_office_to_pdf(over_docx, "docx")

        over_pptx = build_pptx_in_ram(slides=[[f"Slayt {i}"] for i in range(51)])
        with pytest.raises(OfficeConversionError, match="maximum allowed page limit"):
            convert_office_to_pdf(over_pptx, "pptx")

    def test_utf16_xxe_and_external_rels_rejected(self) -> None:
        """UTF-16 encoded XXE payloads and TargetMode='External' in .rels must raise OfficeConversionError."""
        utf16_xxe = (
            "<?xml version='1.0' encoding='UTF-16'?>"
            "<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]>"
            "<w:document><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
        ).encode("utf-16")
        bad_docx = build_docx_in_ram(raw_document_xml=utf16_xxe)
        with pytest.raises(OfficeConversionError, match="(?i)XXE|DOCTYPE|ENTITY"):
            convert_office_to_pdf(bad_docx, "docx")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", b"<?xml version='1.0'?><Types></Types>")
            zf.writestr(
                "ppt/presentation.xml", b"<?xml version='1.0'?><p:presentation/>"
            )
            zf.writestr(
                "word/document.xml",
                b"<?xml version='1.0'?><w:document><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>",
            )
            zf.writestr(
                "word/_rels/document.xml.rels",
                b"<?xml version='1.0'?><Relationships>"
                b"<Relationship Id='r1' Type='http://x' Target='http://evil.example/ssrf' TargetMode='External'/>"
                b"</Relationships>",
            )
        with pytest.raises(OfficeConversionError, match="External relationship"):
            convert_office_to_pdf(buf.getvalue(), "docx")

    def test_external_hyperlink_allowed_but_file_scheme_rejected(self) -> None:
        """Harmless external web hyperlinks in .rels are allowed; file/UNC targets are rejected."""
        pptx_buf = io.BytesIO()
        with zipfile.ZipFile(pptx_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", b"<?xml version='1.0'?><Types></Types>")
            zf.writestr(
                "ppt/presentation.xml", b"<?xml version='1.0'?><p:presentation/>"
            )
            zf.writestr(
                "ppt/slides/slide1.xml",
                b"<?xml version='1.0'?><p:sld xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main' "
                b"xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main'>"
                b"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>ISG Giris</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
            )
            zf.writestr(
                "ppt/slides/_rels/slide1.xml.rels",
                b"<?xml version='1.0'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                b"<Relationship Id='r1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink' "
                b"Target='https://example.com/isg' TargetMode='External'/>"
                b"</Relationships>",
            )
        pdf_bytes = convert_office_to_pdf(pptx_buf.getvalue(), "pptx")
        assert pdf_bytes.startswith(b"%PDF")

        bad_pptx = io.BytesIO()
        with zipfile.ZipFile(bad_pptx, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", b"<?xml version='1.0'?><Types></Types>")
            zf.writestr(
                "ppt/presentation.xml", b"<?xml version='1.0'?><p:presentation/>"
            )
            zf.writestr(
                "ppt/slides/slide1.xml",
                b"<?xml version='1.0'?><p:sld><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Test</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
            )
            zf.writestr(
                "ppt/slides/_rels/slide1.xml.rels",
                b"<?xml version='1.0'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                b"<Relationship Id='r1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink' "
                b"Target='file:///C:/Windows/win.ini' TargetMode='External'/>"
                b"</Relationships>",
            )
        with pytest.raises(OfficeConversionError, match="External relationship"):
            convert_office_to_pdf(bad_pptx.getvalue(), "pptx")

    def test_zip_actual_stream_size_checked_against_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """_inspect_zip_security measures actual decompressed stream bytes even if limit is small."""
        import core.office_converter as oc

        monkeypatch.setattr(oc, "MAX_UNCOMPRESSED_BYTES", 500)
        large_docx = build_docx_in_ram(paragraphs=["A" * 2000])
        with pytest.raises(OfficeConversionError, match="uncompressed size exceeds"):
            convert_office_to_pdf(large_docx, "docx")

    def test_docx_bold_val_zero_and_false_respected(self) -> None:
        """<w:b w:val='0'/> and <w:b w:val='false'/> must not set is_bold=True."""
        import xml.etree.ElementTree as ET

        from core.office_converter import _extract_docx_paragraph

        p_zero = ET.fromstring(
            "<w:p xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
            "<w:r><w:rPr><w:b w:val='0'/></w:rPr><w:t>Normal</w:t></w:r></w:p>"
        )
        p_false = ET.fromstring(
            "<w:p xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
            "<w:r><w:rPr><w:b w:val='false'/></w:rPr><w:t>Normal</w:t></w:r></w:p>"
        )
        p_bold = ET.fromstring(
            "<w:p xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
            "<w:r><w:rPr><w:b/></w:rPr><w:t>Bold</w:t></w:r></w:p>"
        )
        assert _extract_docx_paragraph(p_zero)[1] is False
        assert _extract_docx_paragraph(p_false)[1] is False
        assert _extract_docx_paragraph(p_bold)[1] is True


# ============================================================================
# End-to-End FastAPI Upload & Print Tests for DOCX / PPTX
# ============================================================================


def _make_api_test_env() -> tuple[TestClient, AppState, MockSpooler]:
    qr = QRTokenManager(secret=b"office-test-secret-key-32bytes!!", step=45)
    pow_mgr = ProofOfWork(difficulty_bits=4, ttl=120.0)
    quota = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=1)
    store = EphemeralMemoryStore()
    spooler = MockSpooler(
        printers=[
            PrinterInfo(name="KioskLaser", is_default=True, status=0, is_ready=True)
        ]
    )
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
    )
    set_state(state)
    app = create_app(kiosk_manager=ws)
    return TestClient(app), state, spooler


class TestOfficeServerIntegration:
    """End-to-end API upload, page count, page_range extraction, and print tests."""

    def test_upload_and_print_multipage_docx_e2e(self) -> None:
        """Uploading a 3-page DOCX returns pages=3 in queue and prints selected page range (200 OK)."""
        client, state, spooler = _make_api_test_env()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        docx_bytes = build_docx_in_ram(
            paragraphs=["Sayfa 1 İçeriği", "Sayfa 2 İçeriği", "Sayfa 3 İçeriği"],
            page_breaks_after={0, 1},
        )

        res = client.post(
            "/api/upload",
            files={
                "file": (
                    "tez_raporu.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "copies": 2,
                "color": "true",
                "duplex": "true",
                "page_range": "1-2",
            },
        )
        assert res.status_code == 200
        job_id = res.json()["job_id"]

        # Verify /api/jobs reports pages=3
        jobs = client.get("/api/jobs").json()
        assert len(jobs) == 1
        assert jobs[0]["job_id"] == job_id
        assert jobs[0]["filename"] == "tez_raporu.docx"
        assert jobs[0]["pages"] == 3
        assert jobs[0]["copies"] == 2

        job_obj = state.store.get_job(job_id)
        assert job_obj is not None
        assert not hasattr(job_obj, "payload")
        ct_ref = job_obj._ciphertext
        key_ref = job_obj._aes_key
        nonce_ref = job_obj._aes_nonce

        # Print job
        print_res = client.post(
            f"/api/jobs/{job_id}/print", json={"printer": "KioskLaser"}
        )
        assert print_res.status_code == 200
        assert print_res.json()["status"] == "printed"

        # 2 copies sent to print_pdf, each with 2 extracted pages ("1-2")
        assert len(spooler.printed_pdf_jobs) == 2
        printed_pdf_bytes = spooler.printed_pdf_jobs[0][2]
        assert inspect_pdf(printed_pdf_bytes) == 2

        # Zero-Trace check: envelope buffers zeroized in-place
        assert state.store.get_job(job_id) is None
        assert job_obj.is_shredded
        assert all(b == 0 for b in ct_ref)
        assert all(b == 0 for b in key_ref)
        assert all(b == 0 for b in nonce_ref)

    def test_upload_and_print_multislide_pptx_e2e(self) -> None:
        """Uploading a 3-slide PPTX sets pages=3 and prints cleanly via print_pdf (200 OK)."""
        client, state, spooler = _make_api_test_env()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        pptx_bytes = build_pptx_in_ram(
            slides=[
                ["Slayt 1 Başlık", "Alt metin 1"],
                ["Slayt 2 Başlık", "Alt metin 2"],
                ["Slayt 3 Başlık", "Alt metin 3"],
            ]
        )

        res = client.post(
            "/api/upload",
            files={
                "file": (
                    "sunum.pptx",
                    pptx_bytes,
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            },
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "copies": 1,
                "color": "false",
                "page_range": "all",
            },
        )
        assert res.status_code == 200
        job_id = res.json()["job_id"]

        jobs = client.get("/api/jobs").json()
        assert len(jobs) == 1
        assert jobs[0]["pages"] == 3

        print_res = client.post(
            f"/api/jobs/{job_id}/print", json={"printer": "KioskLaser"}
        )
        assert print_res.status_code == 200
        assert len(spooler.printed_pdf_jobs) == 1
        assert inspect_pdf(spooler.printed_pdf_jobs[0][2]) == 3

    def test_upload_xxe_docx_rejected_400(self) -> None:
        """Uploading a DOCX with an XXE payload returns 400 and releases client quota."""
        client, state, _ = _make_api_test_env()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        xxe_docx = build_docx_in_ram(
            raw_document_xml=(
                b"<?xml version='1.0'?><!DOCTYPE root [<!ENTITY ext SYSTEM 'file:///c:/windows/win.ini'>]>"
                b"<w:document><w:body><w:p><w:r><w:t>&ext;</w:t></w:r></w:p></w:body></w:document>"
            )
        )

        res = client.post(
            "/api/upload",
            files={"file": ("evil.docx", xxe_docx, "application/octet-stream")},
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res.status_code == 400
        assert len(state.store) == 0
        assert state.quota_manager.active_count("testclient") == 0

    def test_upload_pptx_exceeding_max_pages_rejected_400(self) -> None:
        """Uploading a PPTX with >50 slides is rejected by MAX_PAGES policy check with 400."""
        client, state, _ = _make_api_test_env()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        pptx_51_slides = build_pptx_in_ram(
            slides=[[f"Slide {i}"] for i in range(1, MAX_PAGES + 2)]
        )

        res = client.post(
            "/api/upload",
            files={
                "file": (
                    "too_many_slides.pptx",
                    pptx_51_slides,
                    "application/octet-stream",
                )
            },
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
            },
        )
        assert res.status_code == 400
        assert "exceeds maximum allowed" in res.json()["detail"].lower()
        assert len(state.store) == 0
        assert state.quota_manager.active_count("testclient") == 0

    def test_multi_file_upload_with_docx_and_pptx_merges_and_prints(self) -> None:
        """Multi-file upload containing .docx, .pptx, and .pdf converts Office docs in RAM and merges into one job."""
        from tests.test_server import create_valid_pdf_bytes

        client, state, spooler = _make_api_test_env()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        docx_bytes = build_docx_in_ram(
            paragraphs=["Kapak Sayfası", "İkinci Sayfa"],
            page_breaks_after={0},
        )
        pptx_bytes = build_pptx_in_ram(slides=[["Slayt 1"], ["Slayt 2"], ["Slayt 3"]])
        pdf_bytes = create_valid_pdf_bytes(num_pages=2)

        files = [
            (
                "files",
                (
                    "rapor.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
            (
                "files",
                (
                    "sunum.pptx",
                    pptx_bytes,
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                ),
            ),
            ("files", ("ek_belge.pdf", pdf_bytes, "application/pdf")),
        ]
        res = client.post(
            "/api/upload",
            files=files,
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "copies": 1,
                "color": "true",
                "page_range": "all",
            },
        )
        assert res.status_code == 200
        job_id = res.json()["job_id"]

        # 2 pages (docx) + 3 pages (pptx) + 2 pages (pdf) = 7 pages
        jobs = client.get("/api/jobs").json()
        assert len(jobs) == 1
        assert jobs[0]["job_id"] == job_id
        assert jobs[0]["filename"] == "rapor.docx (+2 dosya)"
        assert jobs[0]["pages"] == 7

        print_res = client.post(
            f"/api/jobs/{job_id}/print", json={"printer": "KioskLaser"}
        )
        assert print_res.status_code == 200
        assert len(spooler.printed_pdf_jobs) == 1
        assert inspect_pdf(spooler.printed_pdf_jobs[0][2]) == 7
        assert len(state.store) == 0

    def test_mobile_and_station_file_inputs_accept_docx_and_pptx(self) -> None:
        """Both mobile (/mobile) and station (/station) HTML views include .docx and .pptx in <input type='file'> accept attribute."""
        import re

        client, _, _ = _make_api_test_env()

        for route in ("/mobile", "/station"):
            res = client.get(route)
            assert res.status_code == 200
            html = res.text

            match = re.search(
                r'<input[^>]*id=["\']file-input["\'][^>]*accept=["\']([^"\']+)["\']',
                html,
                re.IGNORECASE,
            )
            assert match is not None, f"file-input accept attribute missing in {route}"
            accept_val = match.group(1).lower()
            assert ".docx" in accept_val, f".docx missing from accept in {route}"
            assert ".pptx" in accept_val, f".pptx missing from accept in {route}"
            assert (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                in accept_val
            )
            assert (
                "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                in accept_val
            )
            assert "PDF / DOCX / PPTX / XLSX / TXT / JPG / PNG" in html
