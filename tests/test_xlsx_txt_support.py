"""
Phase 3 Backend Tests: Zero-Trace In-RAM Excel (.xlsx) & Plain Text (.txt) Support.

Covers:
- Multi-sheet .xlsx -> flattened PDF with Turkish chars (ğüşiöçĞÜŞİÖÇ), sharedStrings,
  rich runs (<si><r><t>), inlineStr, float cleanup, booleans, sparse columns (A1, D2, AA1),
  merged cells, hidden sheet filtering, A4 Portrait (<=5 cols) vs A4 Landscape (>5 cols),
  horizontal column band pagination (>12 cols), and header row repetition on page breaks.
- .txt -> flattened A4 Portrait PDF with UTF-8, UTF-16 BOM, Windows cp1254 Turkish text,
  tab expansion, line wrapping without horizontal clipping, and subtle page footers.
- Security rejections (400): .xlsm/.xlsb/.xls extensions, vbaProject.bin, activeX/,
  embedded executables, XXE (<!DOCTYPE ...>), >50 page .xlsx/.txt bombs,
  MZ / #!/bin/sh / ELF / %PDF- / PK / OLE2 / RAR / 7z / GZIP / null bytes disguised as .txt,
  double-extension spoofing (malware.exe.txt), and >5 MB .txt limit.
- End-to-end FastAPI /api/preview, /api/upload, mixed bundle [notlar.txt, tablo.xlsx, rapor.pdf],
  and /api/jobs/{id}/print with RAM shredding.
"""

from __future__ import annotations

import base64
import io
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient

from core.memory_store import EphemeralMemoryStore
from core.office_converter import (
    MAX_OFFICE_PAGES,
    OfficeConversionError,
    convert_office_to_pdf,
    convert_txt_to_pdf,
)
from core.pdf_engine import inspect_pdf
from core.sanitizer import FileSanitizer, SecurityViolationError
from core.security import ProofOfWork, QRTokenManager, QuotaManager
from server.app import create_app
from server.state import AppState, set_state
from server.websocket import KioskConnectionManager
from tests.test_server import MockSpooler, create_valid_pdf_bytes, solve_pow


def _build_xlsx_in_ram(
    sheets: list[tuple[str, list[tuple[str, str, str]], dict[str, object] | None]],
    *,
    shared_strings: list[str] | None = None,
    rich_shared_strings: list[list[str]] | None = None,
    extra_entries: dict[str, bytes] | None = None,
    omit_content_types: bool = False,
    omit_workbook: bool = False,
) -> bytes:
    """
    Build an in-memory .xlsx ZIP archive.

    Each sheet tuple is `(name, cells, options)` where:
    - `cells` is list of `(cell_ref, cell_type, raw_value)` (e.g. `("A1", "s", "0")`, `("D2", "inlineStr", "Test")`)
    - `options` may contain `state` ("visible"/"hidden"/"veryHidden"), `merges` (list of "A1:B1"), or `raw_xml` (bytes).
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if not omit_content_types:
            zf.writestr(
                "[Content_Types].xml",
                b"<?xml version='1.0' encoding='UTF-8'?>"
                b"<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'></Types>",
            )

        if shared_strings is not None or rich_shared_strings is not None:
            si_parts: list[str] = []
            for text in shared_strings or []:
                escaped = (
                    text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                )
                si_parts.append(f"<si><t>{escaped}</t></si>")
            for runs in rich_shared_strings or []:
                run_xml = "".join(
                    f"<r><t>{r.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</t></r>"
                    for r in runs
                )
                si_parts.append(f"<si>{run_xml}</si>")
            sst_xml = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<sst xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'>"
                f"{''.join(si_parts)}</sst>"
            )
            zf.writestr("xl/sharedStrings.xml", sst_xml.encode("utf-8"))

        sheet_nodes: list[str] = []
        rel_nodes: list[str] = []
        for idx, (name, cells, options) in enumerate(sheets, start=1):
            opts = options or {}
            state_attr = f" state='{opts['state']}'" if opts.get("state") else ""
            esc_name = (
                name.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("'", "&apos;")
            )
            rid = f"rId{idx}"
            sheet_nodes.append(
                f"<sheet name='{esc_name}' sheetId='{idx}'{state_attr} r:id='{rid}'/>"
            )
            rel_nodes.append(
                f"<Relationship Id='{rid}' "
                "Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet' "
                f"Target='worksheets/sheet{idx}.xml'/>"
            )

            raw_xml = opts.get("raw_xml")
            if isinstance(raw_xml, bytes):
                zf.writestr(f"xl/worksheets/sheet{idx}.xml", raw_xml)
                continue

            rows_map: dict[int, list[tuple[str, str, str]]] = {}
            for ref, ctype, val in cells:
                row_digits = "".join(ch for ch in ref if ch.isdigit())
                row_num = int(row_digits) if row_digits else 1
                rows_map.setdefault(row_num, []).append((ref, ctype, val))

            row_xmls: list[str] = []
            for row_num in sorted(rows_map):
                c_xmls: list[str] = []
                for ref, ctype, val in rows_map[row_num]:
                    esc_val = (
                        val.replace("&", "&amp;")
                        .replace("<", "&lt;")
                        .replace(">", "&gt;")
                    )
                    if ctype == "inlineStr":
                        c_xmls.append(
                            f"<c r='{ref}' t='inlineStr'><is><t>{esc_val}</t></is></c>"
                        )
                    elif ctype in ("s", "b", "str", "e"):
                        c_xmls.append(f"<c r='{ref}' t='{ctype}'><v>{esc_val}</v></c>")
                    else:
                        c_xmls.append(f"<c r='{ref}'><v>{esc_val}</v></c>")
                row_xmls.append(f"<row r='{row_num}'>{''.join(c_xmls)}</row>")

            merges = opts.get("merges") or []
            merge_xml = ""
            if merges:
                merge_items = "".join(f"<mergeCell ref='{m}'/>" for m in merges)
                merge_xml = (
                    f"<mergeCells count='{len(merges)}'>{merge_items}</mergeCells>"
                )

            ws_xml = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'>"
                f"<sheetData>{''.join(row_xmls)}</sheetData>"
                f"{merge_xml}"
                "</worksheet>"
            )
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", ws_xml.encode("utf-8"))

        if not omit_workbook:
            wb_xml = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<workbook xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main' "
                "xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'>"
                f"<sheets>{''.join(sheet_nodes)}</sheets>"
                "</workbook>"
            )
            zf.writestr("xl/workbook.xml", wb_xml.encode("utf-8"))
            rels_xml = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                f"{''.join(rel_nodes)}</Relationships>"
            )
            zf.writestr("xl/_rels/workbook.xml.rels", rels_xml.encode("utf-8"))

        for member_path, payload in (extra_entries or {}).items():
            zf.writestr(member_path, payload)

    return buf.getvalue()


def _make_api_client() -> tuple[TestClient, AppState]:
    """Create an isolated FastAPI TestClient for Phase 3 integration tests."""
    qr = QRTokenManager(secret=b"phase3-xlsx-txt-secret-key-32b!!")
    pow_mgr = ProofOfWork(difficulty_bits=4, ttl=120.0)
    quota = QuotaManager(max_bytes=30 * 1024 * 1024, max_active=2)
    store = EphemeralMemoryStore()
    spooler = MockSpooler()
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
    return TestClient(app), state


# ============================================================================
# Sanitizer Unit Tests (.xlsx & .txt)
# ============================================================================


class TestXlsxTxtSanitizer:
    """Validate FileSanitizer boundaries for Excel and Plain Text payloads."""

    def test_valid_xlsx_accepted(self) -> None:
        xlsx = _build_xlsx_in_ram([("Sayfa1", [("A1", "inlineStr", "Merhaba")], None)])
        assert FileSanitizer.validate_magic_bytes(xlsx, "butce.xlsx") == "xlsx"

    @pytest.mark.parametrize(
        "filename",
        ["makrolu.xlsm", "binary.xlsb", "sablon.xltm", "eklenti.xlam", "eski.xls"],
    )
    def test_macro_and_legacy_excel_extensions_rejected(self, filename: str) -> None:
        xlsx = _build_xlsx_in_ram([("Sayfa1", [("A1", "inlineStr", "Test")], None)])
        with pytest.raises(SecurityViolationError):
            FileSanitizer.validate_magic_bytes(xlsx, filename)

    def test_legacy_ole2_xls_rejected_with_turkish_message(self) -> None:
        ole_bytes = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
        with pytest.raises(SecurityViolationError) as exc:
            FileSanitizer.validate_magic_bytes(ole_bytes, "eski_tablo.xls")
        assert ".xlsx" in str(exc.value)

    @pytest.mark.parametrize(
        ("member_path", "member_bytes"),
        [
            ("xl/vbaProject.bin", b"\xd0\xcf\x11\xe0VBA"),
            ("xl/activeX/activeX1.xml", b"<ocx/>"),
            ("xl/embeddings/payload.exe", b"MZ\x90\x00"),
            ("xl/media/dropper.ps1", b"Invoke-Expression"),
            ("xl/scripts/evil.js", b"WScript.Echo(1)"),
            ("xl/macros/auto.hta", b"<script></script>"),
        ],
    )
    def test_xlsx_macros_activex_and_executables_rejected(
        self, member_path: str, member_bytes: bytes
    ) -> None:
        xlsx = _build_xlsx_in_ram(
            [("Sayfa1", [("A1", "inlineStr", "Test")], None)],
            extra_entries={member_path: member_bytes},
        )
        with pytest.raises(SecurityViolationError):
            FileSanitizer.validate_magic_bytes(xlsx, "infected.xlsx")

    def test_xlsx_missing_required_xml_rejected(self) -> None:
        no_ct = _build_xlsx_in_ram(
            [("Sayfa1", [("A1", "inlineStr", "Test")], None)],
            omit_content_types=True,
        )
        no_wb = _build_xlsx_in_ram(
            [("Sayfa1", [("A1", "inlineStr", "Test")], None)],
            omit_workbook=True,
        )
        with pytest.raises(SecurityViolationError):
            FileSanitizer.validate_magic_bytes(no_ct, "missing_ct.xlsx")
        with pytest.raises(SecurityViolationError):
            FileSanitizer.validate_magic_bytes(no_wb, "missing_wb.xlsx")

    def test_txt_valid_utf8_utf16_and_cp1254_accepted(self) -> None:
        turkish = "Öğrenci Notları: ğüşiöçĞÜŞİÖÇ\t100\r\nİkinci satır\n"
        assert (
            FileSanitizer.validate_magic_bytes(turkish.encode("utf-8-sig"), "not.txt")
            == "txt"
        )
        assert (
            FileSanitizer.validate_magic_bytes(turkish.encode("cp1254"), "not.txt")
            == "txt"
        )
        assert (
            FileSanitizer.validate_magic_bytes(turkish.encode("utf-16"), "not.txt")
            == "txt"
        )

    @pytest.mark.parametrize(
        ("filename", "payload"),
        [
            ("fake_pe.txt", b"MZ\x90\x00\x03\x00\x00\x00"),
            ("fake_elf.txt", b"\x7fELF\x02\x01\x01\x00"),
            ("fake_shebang.txt", b"#!/bin/sh\nid\n"),
            ("fake_pdf.txt", b"%PDF-1.7\n%%EOF"),
            ("fake_zip.txt", b"PK\x03\x04\x14\x00\x00\x00"),
            ("fake_ole.txt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
            ("fake_rar.txt", b"Rar!\x1a\x07\x00"),
            ("fake_7z.txt", b"7z\xbc\xaf\x27\x1c\x00"),
            ("fake_gz.txt", b"\x1f\x8b\x08\x00\x00\x00\x00\x00"),
            ("null_bytes.txt", b"Hello\x00World"),
            ("ctrl_byte.txt", b"Hello\x07Bell"),
            ("malware.exe.txt", b"Plain text with double extension"),
            ("script.ps1.txt", b"Plain text with double extension"),
        ],
    )
    def test_txt_disguised_binaries_and_double_extensions_rejected(
        self, filename: str, payload: bytes
    ) -> None:
        with pytest.raises(SecurityViolationError):
            FileSanitizer.validate_magic_bytes(payload, filename)

    def test_txt_over_5mb_rejected(self) -> None:
        oversized = b"A" * (FileSanitizer.MAX_TXT_BYTES + 1)
        with pytest.raises(SecurityViolationError):
            FileSanitizer.validate_magic_bytes(oversized, "dev.txt")


# ============================================================================
# In-RAM Converter Tests (.xlsx & .txt)
# ============================================================================


class TestXlsxTxtConverter:
    """Validate Excel and Plain Text PDF rendering in volatile RAM."""

    def test_multisheet_xlsx_turkish_sparse_floats_hidden_and_portrait(self) -> None:
        xlsx = _build_xlsx_in_ram(
            sheets=[
                (
                    "Öğrenci Listesi",
                    [
                        ("A1", "s", "0"),
                        ("B1", "s", "1"),
                        ("D1", "inlineStr", "Durum"),
                        ("A2", "s", "2"),
                        ("B2", "n", "0.30000000000000004"),
                        ("D2", "b", "1"),
                    ],
                    {"merges": ["B1:C1"]},
                ),
                (
                    "Gizli Sayfa",
                    [("A1", "inlineStr", "GIZLI_ICERIK_GORUNMEMELI")],
                    {"state": "hidden"},
                ),
                (
                    "İkinci Sekme",
                    [("A1", "s", "3"), ("B1", "n", "42.0")],
                    None,
                ),
            ],
            shared_strings=["Ad Soyad ğüşiöç", "Ortalama", "Çağrı Şahin ĞÜŞİÖÇ"],
            rich_shared_strings=[["Zengin ", "Metin"]],
        )

        pdf_bytes = convert_office_to_pdf(xlsx, "xlsx")
        assert pdf_bytes.startswith(b"%PDF-")
        assert inspect_pdf(pdf_bytes) == 2

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            # 4 cols <= 5 -> A4 Portrait
            assert doc[0].rect.width < doc[0].rect.height
            text_p1 = doc[0].get_text().replace("\xa0", " ")
            text_p2 = doc[1].get_text().replace("\xa0", " ")
            combined = text_p1 + "\n" + text_p2

            assert "Öğrenci Listesi" in text_p1
            assert "Çağrı Şahin ĞÜŞİÖÇ" in text_p1
            assert "0.3" in text_p1
            assert "0.30000000000000004" not in text_p1
            assert "DOĞRU" in text_p1
            assert "Durum" in text_p1
            assert "Zengin Metin" in text_p2
            assert "42" in text_p2
            assert "GIZLI_ICERIK_GORUNMEMELI" not in combined
        finally:
            doc.close()

    def test_wide_xlsx_8_cols_renders_a4_landscape(self) -> None:
        cells = [(f"{chr(65 + c)}1", "inlineStr", f"Sütun {c + 1}") for c in range(8)]
        cells += [(f"{chr(65 + c)}2", "n", str((c + 1) * 10)) for c in range(8)]
        xlsx = _build_xlsx_in_ram([("Geniş Tablo", cells, None)])

        pdf_bytes = convert_office_to_pdf(xlsx, "xlsx")
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            assert doc.page_count == 1
            assert doc[0].rect.width > doc[0].rect.height
            text = doc[0].get_text().replace("\xa0", " ")
            assert "Sütun 1" in text
            assert "Sütun 8" in text
        finally:
            doc.close()

    def test_very_wide_xlsx_14_cols_paginates_horizontally_and_maps_aa(self) -> None:
        # 27 columns (A..AA) -> col_count=27 > 12 -> 3 horizontal bands (10, 10, 7)
        cells = [
            ("A1", "inlineStr", "Başlangıç"),
            ("Z1", "inlineStr", "Sütun Z"),
            ("AA1", "inlineStr", "Sütun AA"),
            ("AA2", "inlineStr", "Değer AA2"),
        ]
        xlsx = _build_xlsx_in_ram([("Çok Geniş", cells, None)])
        pdf_bytes = convert_office_to_pdf(xlsx, "xlsx")

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            assert doc.page_count == 3
            assert all(page.rect.width > page.rect.height for page in doc)
            last_page_text = doc[-1].get_text().replace("\xa0", " ")
            assert "Sütun AA" in last_page_text
            assert "Değer AA2" in last_page_text
        finally:
            doc.close()

    def test_xlsx_xxe_payload_rejected(self) -> None:
        xxe_sheet = (
            b"<?xml version='1.0' encoding='UTF-8'?>"
            b"<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]>"
            b"<worksheet><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>&xxe;</t></is></c></row></sheetData></worksheet>"
        )
        xlsx = _build_xlsx_in_ram([("XXE", [], {"raw_xml": xxe_sheet})])
        with pytest.raises(OfficeConversionError, match="XXE"):
            convert_office_to_pdf(xlsx, "xlsx")

    def test_xlsx_page_bomb_over_50_pages_rejected(self) -> None:
        # 3000 rows comfortably exceeds MAX_OFFICE_PAGES (50)
        cells = [(f"A{r}", "inlineStr", f"Satır {r}") for r in range(1, 3001)]
        xlsx = _build_xlsx_in_ram([("Bomba", cells, None)])
        with pytest.raises(OfficeConversionError, match=str(MAX_OFFICE_PAGES)):
            convert_office_to_pdf(xlsx, "xlsx")

    def test_txt_utf8_and_cp1254_turkish_and_wrapping(self) -> None:
        long_line = "ZeroPrint-Sıfırİz-" + ("ğüşiöçĞÜŞİÖÇ-" * 18)
        content = f"Başlık\tDeğer\r\n{long_line}\nSon satır."

        for encoding in ("utf-8", "cp1254"):
            pdf_bytes = convert_office_to_pdf(content.encode(encoding), ext="txt")
            assert pdf_bytes.startswith(b"%PDF-")
            assert inspect_pdf(pdf_bytes) == 1

            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            try:
                page = doc[0]
                assert page.rect.width < page.rect.height  # A4 Portrait
                extracted = page.get_text().replace("\xa0", " ")
                assert "Başlık    Değer" in extracted
                assert "Son satır." in extracted
                assert "Sayfa 1 / 1" in extracted
                # Long line should wrap onto multiple lines inside 595pt page
                assert len(extracted.splitlines()) >= 4
            finally:
                doc.close()

    def test_txt_page_bomb_over_50_pages_rejected(self) -> None:
        # ~60 lines per A4 page -> 3500 lines > 50 pages
        huge_txt = "\n".join(f"Satır {i}" for i in range(3500)).encode("utf-8")
        with pytest.raises(OfficeConversionError, match=str(MAX_OFFICE_PAGES)):
            convert_txt_to_pdf(huge_txt)


# ============================================================================
# End-to-End FastAPI Integration Tests
# ============================================================================


class TestXlsxTxtApiEndpoints:
    """Verify /api/preview, /api/upload, mixed cart bundles, and /api/jobs/{id}/print."""

    def test_preview_xlsx_landscape_and_txt_portrait(self) -> None:
        client, state = _make_api_client()
        token = state.qr_manager.current_token()

        wide_cells = [
            (f"{chr(65 + c)}1", "inlineStr", f"Kolon {c + 1}") for c in range(8)
        ] + [(f"{chr(65 + c)}2", "n", str(c * 5)) for c in range(8)]
        xlsx_bytes = _build_xlsx_in_ram([("Rapor", wide_cells, None)])

        res_xlsx = client.post(
            "/api/preview",
            data={"token": token, "color": "false", "duplex": "false", "nup": "1"},
            files={
                "file": (
                    "tablo.xlsx",
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert res_xlsx.status_code == 200
        body_xlsx = res_xlsx.json()
        assert body_xlsx["total_document_pages"] == 1
        assert body_xlsx["total_sheets"] == 1
        assert body_xlsx["previews"][0]["width"] > body_xlsx["previews"][0]["height"]
        assert base64.b64decode(body_xlsx["previews"][0]["image_base64"]).startswith(
            b"\x89PNG"
        )

        txt_bytes = "Türkçe metin önizleme: ğüşiöçĞÜŞİÖÇ\nİkinci satır.".encode(
            "cp1254"
        )
        res_txt = client.post(
            "/api/preview",
            data={"token": token, "color": "false", "duplex": "false", "nup": "1"},
            files={"file": ("notlar.txt", txt_bytes, "text/plain")},
        )
        assert res_txt.status_code == 200
        body_txt = res_txt.json()
        assert body_txt["total_document_pages"] == 1
        assert body_txt["previews"][0]["height"] > body_txt["previews"][0]["width"]

    @pytest.mark.parametrize(
        ("filename", "payload"),
        [
            (
                "makrolu.xlsm",
                _build_xlsx_in_ram([("Sayfa1", [("A1", "inlineStr", "x")], None)]),
            ),
            (
                "vba.xlsx",
                _build_xlsx_in_ram(
                    [("Sayfa1", [("A1", "inlineStr", "x")], None)],
                    extra_entries={"xl/vbaProject.bin": b"VBA"},
                ),
            ),
            (
                "xxe.xlsx",
                _build_xlsx_in_ram(
                    [
                        (
                            "Sayfa1",
                            [],
                            {
                                "raw_xml": b"<?xml version='1.0'?><!DOCTYPE a [<!ENTITY b 'c'>]><worksheet/>"
                            },
                        )
                    ]
                ),
            ),
            (
                "bomba.xlsx",
                _build_xlsx_in_ram(
                    [
                        (
                            "Sayfa1",
                            [
                                (f"A{i}", "inlineStr", f"Satır {i}")
                                for i in range(1, 3001)
                            ],
                            None,
                        )
                    ]
                ),
            ),
            (
                "bomba.txt",
                "\n".join(f"Satır {i}" for i in range(3500)).encode("utf-8"),
            ),
            ("fake_mz.txt", b"MZ\x90\x00\x03\x00\x00\x00"),
            ("fake_sh.txt", b"#!/bin/sh\necho pwn\n"),
            ("fake_null.txt", b"abc\x00def"),
        ],
    )
    def test_upload_security_rejections_return_400(
        self, filename: str, payload: bytes
    ) -> None:
        client, state = _make_api_client()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        res = client.post(
            "/api/upload",
            data={"token": token, "pow_challenge": ch["challenge"], "pow_nonce": nonce},
            files={"file": (filename, payload, "application/octet-stream")},
        )
        assert res.status_code == 400
        assert len(state.store.list_jobs()) == 0

    def test_mixed_bundle_upload_and_print_txt_xlsx_pdf(self) -> None:
        client, state = _make_api_client()
        token = state.qr_manager.current_token()
        ch = client.get("/api/challenge").json()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        txt_bytes = "Ders Notları: ğüşiöçĞÜŞİÖÇ".encode()
        xlsx_bytes = _build_xlsx_in_ram(
            [
                (
                    "Notlar",
                    [
                        ("A1", "inlineStr", "Ders"),
                        ("B1", "inlineStr", "Puan"),
                        ("A2", "inlineStr", "Matematik"),
                        ("B2", "n", "95"),
                    ],
                    None,
                )
            ]
        )
        pdf_bytes = create_valid_pdf_bytes(1)

        res = client.post(
            "/api/upload",
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": nonce,
                "duplex": "true",
                "nup": "1",
            },
            files=[
                ("files", ("notlar.txt", txt_bytes, "text/plain")),
                (
                    "files",
                    (
                        "tablo.xlsx",
                        xlsx_bytes,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                ),
                ("files", ("rapor.pdf", pdf_bytes, "application/pdf")),
            ],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["pages"] == 3
        assert data["total_sheets"] == 2  # 3 pages duplex -> 2 physical sheets

        job_id = data["job_id"]
        print_res = client.post(f"/api/jobs/{job_id}/print", json={"printer": "auto"})
        assert print_res.status_code == 200
        assert len(state.store.list_jobs()) == 0
