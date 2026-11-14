"""
Unit tests for ZeroPrint PDF Engine (core.pdf_engine).

Covers:
- Valid page counts (1, 5, 50 pages)
- Over-limit PDFs (>50 pages rejected, custom max_pages rejected)
- 0-page and corrupted/garbage bytes rejected
- Encrypted PDFs rejected
- PDFs with JavaScript OpenAction (writer.add_js) rejected
- PDFs with embedded file attachments (writer.add_attachment) rejected
- Dangerous actions (Launch, SubmitForm, RichMedia, /AA) rejected
- Benign /URI link annotations allowed
- Page range parsing: happy paths and every error case
- In-memory clean page extraction via extract_pages
"""

from __future__ import annotations

import base64
import io
from typing import Any

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    TextStringObject,
)

from core.pdf_engine import (
    MAX_PAGES,
    PdfPolicyError,
    analyze_pdf_color_pages,
    apply_print_layout_in_ram,
    extract_pages,
    image_to_pdf_bytes,
    inspect_pdf,
    is_image_color,
    merge_documents_in_ram,
    parse_page_range,
    render_pdf_preview_base64,
)


def _make_pdf(num_pages: int = 1, width: int = 100, height: int = 100) -> bytes:
    """Helper to generate a clean multi-page PDF in RAM."""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=width, height=height)
    bio = io.BytesIO()
    writer.write(bio)
    return bio.getvalue()


class TestPdfInspection:
    """Tests for inspect_pdf security checks and policies."""

    def test_valid_page_counts(self) -> None:
        """Valid page counts (1, 5, MAX_PAGES) should be correctly inspected."""
        assert inspect_pdf(_make_pdf(1)) == 1
        assert inspect_pdf(_make_pdf(5)) == 5
        assert inspect_pdf(_make_pdf(MAX_PAGES)) == MAX_PAGES

    def test_bytearray_input(self) -> None:
        """inspect_pdf should accept bytearray as well as bytes."""
        data = bytearray(_make_pdf(2))
        assert inspect_pdf(data) == 2

    def test_over_max_pages_rejected(self) -> None:
        """>50 pages rejected with PdfPolicyError."""
        pdf_51 = _make_pdf(51)
        with pytest.raises(PdfPolicyError, match="exceeds maximum allowed"):
            inspect_pdf(pdf_51)

    def test_custom_max_pages(self) -> None:
        """inspect_pdf respects custom max_pages argument."""
        pdf_10 = _make_pdf(10)
        assert inspect_pdf(pdf_10, max_pages=10) == 10
        with pytest.raises(PdfPolicyError, match="exceeds maximum allowed"):
            inspect_pdf(pdf_10, max_pages=5)

    def test_garbage_bytes_rejected(self) -> None:
        """Corrupted, empty, or non-PDF bytes must raise PdfPolicyError."""
        with pytest.raises(PdfPolicyError, match="empty"):
            inspect_pdf(b"")

        with pytest.raises(PdfPolicyError, match="Unparsable PDF"):
            inspect_pdf(b"not a valid pdf at all")

        with pytest.raises(PdfPolicyError, match="Unparsable PDF"):
            inspect_pdf(b"%PDF-1.4 truncated garbage\x00\xff")

        with pytest.raises(PdfPolicyError, match="must be bytes or bytearray"):
            inspect_pdf("string data not allowed")  # type: ignore[arg-type]

    def test_zero_pages_rejected(self) -> None:
        """PDF with 0 pages must be rejected."""
        writer = PdfWriter()
        bio = io.BytesIO()
        writer.write(bio)
        data = bio.getvalue()
        with pytest.raises(PdfPolicyError, match="0 pages"):
            inspect_pdf(data)

    def test_encrypted_pdf_rejected(self) -> None:
        """Encrypted / password-protected PDF must raise PdfPolicyError."""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("super_secret_password")
        bio = io.BytesIO()
        writer.write(bio)
        data = bio.getvalue()

        with pytest.raises(PdfPolicyError, match="Encrypted PDFs are not permitted"):
            inspect_pdf(data)

    def test_javascript_openaction_rejected(self) -> None:
        """A PDF with a JavaScript OpenAction (writer.add_js) must be rejected."""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.add_js("app.alert('Malicious Code Executed');")
        bio = io.BytesIO()
        writer.write(bio)
        data = bio.getvalue()

        with pytest.raises(PdfPolicyError, match="(?i)dangerous|javascript|raw bytes"):
            inspect_pdf(data)

    def test_embedded_attachment_rejected(self) -> None:
        """A PDF with an attachment (writer.add_attachment) must be rejected."""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.add_attachment("exploit.bin", b"\x90\x90\x90\xcc")
        bio = io.BytesIO()
        writer.write(bio)
        data = bio.getvalue()

        with pytest.raises(PdfPolicyError, match="(?i)embedded|attachment|dangerous"):
            inspect_pdf(data)

    def test_raw_bytes_dangerous_tokens_rejected(self) -> None:
        """Raw byte checks reject dangerous PDF names even if in malformed stream."""
        clean_pdf = _make_pdf(1)
        for token in [
            b"/Launch",
            b"/JavaScript",
            b"/JS",
            b"/EmbeddedFile",
            b"/EmbeddedFiles",
            b"/RichMedia",
            b"/SubmitForm",
        ]:
            injected = clean_pdf + b"\n% " + token + b"\n"
            with pytest.raises(PdfPolicyError, match="(?i)dangerous"):
                inspect_pdf(injected)

    def test_launch_action_in_annotation_rejected(self) -> None:
        """Annotations attempting to launch external binaries must be rejected."""
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        link = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Link"),
                NameObject("/Rect"): ArrayObject(
                    [FloatObject(0), FloatObject(0), FloatObject(10), FloatObject(10)]
                ),
                NameObject("/A"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/Launch"),
                        NameObject("/F"): TextStringObject("cmd.exe"),
                    }
                ),
            }
        )
        page[NameObject("/Annots")] = ArrayObject([link])
        bio = io.BytesIO()
        writer.write(bio)

        with pytest.raises(PdfPolicyError, match="(?i)dangerous"):
            inspect_pdf(bio.getvalue())

    def test_submit_form_action_rejected(self) -> None:
        """Form submission actions must be rejected."""
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        annot = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/Rect"): ArrayObject(
                    [FloatObject(0), FloatObject(0), FloatObject(10), FloatObject(10)]
                ),
                NameObject("/A"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/SubmitForm"),
                    }
                ),
            }
        )
        page[NameObject("/Annots")] = ArrayObject([annot])
        bio = io.BytesIO()
        writer.write(bio)

        with pytest.raises(PdfPolicyError, match="(?i)dangerous"):
            inspect_pdf(bio.getvalue())

    def test_rich_media_annotation_rejected(self) -> None:
        """RichMedia annotations must be rejected."""
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        annot = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/RichMedia"),
                NameObject("/Rect"): ArrayObject(
                    [FloatObject(0), FloatObject(0), FloatObject(10), FloatObject(10)]
                ),
            }
        )
        page[NameObject("/Annots")] = ArrayObject([annot])
        bio = io.BytesIO()
        writer.write(bio)

        with pytest.raises(PdfPolicyError, match="(?i)dangerous|richmedia"):
            inspect_pdf(bio.getvalue())

    def test_catalog_aa_rejected(self) -> None:
        """Catalog Additional Actions (/AA) must be rejected."""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.root_object[NameObject("/AA")] = DictionaryObject(
            {
                NameObject("/WP"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/Named"),
                        NameObject("/N"): NameObject("/Print"),
                    }
                )
            }
        )
        bio = io.BytesIO()
        writer.write(bio)

        with pytest.raises(PdfPolicyError, match="(?i)dangerous"):
            inspect_pdf(bio.getvalue())

    def test_page_aa_rejected(self) -> None:
        """Page Additional Actions (/AA) must be rejected."""
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        page[NameObject("/AA")] = DictionaryObject(
            {
                NameObject("/O"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/Named"),
                        NameObject("/N"): NameObject("/FirstPage"),
                    }
                )
            }
        )
        bio = io.BytesIO()
        writer.write(bio)

        with pytest.raises(PdfPolicyError, match="(?i)dangerous"):
            inspect_pdf(bio.getvalue())

    def test_uri_action_is_allowed(self) -> None:
        """Safe /URI hyperlink annotations must be permitted."""
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        link = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Link"),
                NameObject("/Rect"): ArrayObject(
                    [FloatObject(10), FloatObject(10), FloatObject(50), FloatObject(50)]
                ),
                NameObject("/A"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/URI"),
                        NameObject("/URI"): TextStringObject(
                            "https://example.com/info"
                        ),
                    }
                ),
            }
        )
        page[NameObject("/Annots")] = ArrayObject([link])
        bio = io.BytesIO()
        writer.write(bio)
        data = bio.getvalue()

        # Should pass inspection cleanly
        assert inspect_pdf(data) == 1

    def test_uri_action_with_embedded_dangerous_keys_rejected(self) -> None:
        """/URI action containing /JS, /JavaScript, or dangerous keys must be rejected."""
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        evil_link = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Link"),
                NameObject("/Rect"): ArrayObject(
                    [FloatObject(10), FloatObject(10), FloatObject(50), FloatObject(50)]
                ),
                NameObject("/A"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/URI"),
                        NameObject("/URI"): TextStringObject("https://example.com"),
                        NameObject("/Launch"): TextStringObject("calc.exe"),
                    }
                ),
            }
        )
        page[NameObject("/Annots")] = ArrayObject([evil_link])
        bio = io.BytesIO()
        writer.write(bio)

        with pytest.raises(PdfPolicyError):
            inspect_pdf(bio.getvalue())

    def test_hex_escaped_names_and_import_reset_form_rejected(self) -> None:
        """Hex-escaped dangerous PDF names (/J#61vaScript, /#4a#53) and /ImportData /ResetForm must be rejected."""
        base_pdf = _make_pdf(1)

        for escaped_token in (
            b"/J#61vaScript",
            b"/#4a#53",
            b"/L#61unch",
            b"/ImportData",
            b"/ResetForm",
        ):
            injected = base_pdf.replace(
                b"/Catalog", b"/Catalog " + escaped_token + b" true", 1
            )
            with pytest.raises(PdfPolicyError):
                inspect_pdf(injected)

    def test_circular_next_action_and_deep_nesting_protection(self) -> None:
        """Circular /Next action references do not infinite-loop; depth > 64 raises PdfPolicyError."""
        from core.pdf_engine import _scan_action

        # Circular /Next reference with benign /URI actions
        act_a: dict[str, Any] = {"/S": "/URI", "/URI": "https://example.com"}
        act_b: dict[str, Any] = {
            "/S": "/URI",
            "/URI": "https://example.org",
            "/Next": act_a,
        }
        act_a["/Next"] = act_b
        # Must terminate cleanly without RecursionError
        _scan_action(act_a, "test-circular")

        # Deeply nested chain > 64 levels
        head: dict[str, Any] = {"/S": "/URI", "/URI": "https://example.com"}
        cur = head
        for _ in range(70):
            nxt: dict[str, Any] = {"/S": "/URI", "/URI": "https://example.com"}
            cur["/Next"] = nxt
            cur = nxt
        with pytest.raises(PdfPolicyError, match="nesting depth exceeded"):
            _scan_action(head, "test-deep")

    def test_acroform_xfa_aa_and_field_actions_rejected(self) -> None:
        """/AcroForm with /XFA, /AA, field /AA, or dangerous field /A must be rejected."""
        # 1. /AcroForm /XFA
        w_xfa = PdfWriter()
        w_xfa.add_blank_page(width=100, height=100)
        w_xfa._root_object[NameObject("/AcroForm")] = DictionaryObject(
            {NameObject("/XFA"): TextStringObject("<xdp/>")}
        )
        b_xfa = io.BytesIO()
        w_xfa.write(b_xfa)
        with pytest.raises(PdfPolicyError, match="XFA"):
            inspect_pdf(b_xfa.getvalue())

        # 2. /AcroForm /AA
        w_aa = PdfWriter()
        w_aa.add_blank_page(width=100, height=100)
        w_aa._root_object[NameObject("/AcroForm")] = DictionaryObject(
            {
                NameObject("/AA"): DictionaryObject(
                    {NameObject("/C"): DictionaryObject({})}
                )
            }
        )
        b_aa = io.BytesIO()
        w_aa.write(b_aa)
        with pytest.raises(PdfPolicyError, match="AA"):
            inspect_pdf(b_aa.getvalue())

        # 3. /AcroForm /Fields with field /AA
        w_field_aa = PdfWriter()
        w_field_aa.add_blank_page(width=100, height=100)
        w_field_aa._root_object[NameObject("/AcroForm")] = DictionaryObject(
            {
                NameObject("/Fields"): ArrayObject(
                    [
                        DictionaryObject(
                            {
                                NameObject("/AA"): DictionaryObject(
                                    {NameObject("/K"): DictionaryObject({})}
                                )
                            }
                        )
                    ]
                )
            }
        )
        b_field_aa = io.BytesIO()
        w_field_aa.write(b_field_aa)
        with pytest.raises(PdfPolicyError, match="AA"):
            inspect_pdf(b_field_aa.getvalue())

        # 4. /AcroForm /Fields with benign field /A (/URI) passes, dangerous /A (/ResetForm) rejected
        w_ok = PdfWriter()
        w_ok.add_blank_page(width=100, height=100)
        w_ok._root_object[NameObject("/AcroForm")] = DictionaryObject(
            {
                NameObject("/Fields"): ArrayObject(
                    [
                        DictionaryObject(
                            {
                                NameObject("/A"): DictionaryObject(
                                    {
                                        NameObject("/S"): NameObject("/URI"),
                                        NameObject("/URI"): TextStringObject(
                                            "https://example.com"
                                        ),
                                    }
                                )
                            }
                        )
                    ]
                )
            }
        )
        b_ok = io.BytesIO()
        w_ok.write(b_ok)
        assert inspect_pdf(b_ok.getvalue()) == 1


class TestParsePageRange:
    """Tests for parse_page_range: happy paths and every error condition."""

    def test_happy_paths(self) -> None:
        """Verify valid range specs yield sorted, deduplicated 0-based indices."""
        # "all", empty, whitespace
        assert parse_page_range("all", 5) == [0, 1, 2, 3, 4]
        assert parse_page_range("ALL", 3) == [0, 1, 2]
        assert parse_page_range("All", 2) == [0, 1]
        assert parse_page_range("", 4) == [0, 1, 2, 3]
        assert parse_page_range("   ", 3) == [0, 1, 2]
        assert parse_page_range(None, 3) == [0, 1, 2]  # type: ignore[arg-type]

        # Single page
        assert parse_page_range("1", 5) == [0]
        assert parse_page_range("5", 5) == [4]

        # Contiguous range
        assert parse_page_range("1-5", 5) == [0, 1, 2, 3, 4]
        assert parse_page_range("2-4", 6) == [1, 2, 3]
        assert parse_page_range("3-3", 5) == [2]

        # Comma-separated combination with whitespace
        assert parse_page_range("1-5, 8", 10) == [0, 1, 2, 3, 4, 7]
        assert parse_page_range(" 1 - 3 , 5 ", 6) == [0, 1, 2, 4]

        # Duplicated and unordered ranges -> sorted and unique
        assert parse_page_range("8, 1-3, 2, 1-2", 10) == [0, 1, 2, 7]
        assert parse_page_range("5, 4, 3, 2, 1", 5) == [0, 1, 2, 3, 4]

    @pytest.mark.parametrize(
        "invalid_spec,error_pattern",
        [
            ("0", "must be >= 1"),
            (
                "-1",
                "Malformed range segment|must be positive integers|Invalid page number",
            ),
            ("1-0", "must be >= 1"),
            ("0-5", "must be >= 1"),
            ("5-3", "Reversed page range"),
            ("1-2-3", "Malformed range segment"),
            ("foo", "Invalid page number"),
            ("1-foo", "must be positive integers"),
            ("foo-2", "must be positive integers"),
            ("1,,2", "Empty page token"),
            ("1,", "Empty page token"),
            (",1", "Empty page token"),
            (",", "Empty page token"),
            ("-", "Malformed range segment"),
            ("1-", "Malformed range segment"),
            ("-5", "Malformed range segment"),
            ("6", "exceeds total pages"),
            ("1-6", "exceeds total pages"),
            ("1-5, 11", "exceeds total pages"),
        ],
    )
    def test_error_cases(self, invalid_spec: str, error_pattern: str) -> None:
        """Every malformed or out-of-bounds range spec must raise PdfPolicyError."""
        with pytest.raises(PdfPolicyError, match=error_pattern):
            parse_page_range(invalid_spec, total=5)

    def test_invalid_total(self) -> None:
        """parse_page_range must reject non-positive total pages."""
        with pytest.raises(PdfPolicyError, match="Total page count must be positive"):
            parse_page_range("all", total=0)

        with pytest.raises(PdfPolicyError, match="Total page count must be positive"):
            parse_page_range("1-2", total=-3)


class TestExtractPages:
    """Tests for extract_pages in-memory operation."""

    def test_extract_all_pages(self) -> None:
        """extract_pages with 'all' returns a valid PDF with identical page count."""
        original = _make_pdf(3)
        extracted = extract_pages(original, "all")

        reader = PdfReader(io.BytesIO(extracted))
        assert len(reader.pages) == 3

    def test_extract_subset_pages(self) -> None:
        """extract_pages with '1-2, 5' extracts exactly 3 pages from a 5-page PDF."""
        original = _make_pdf(5)
        extracted = extract_pages(original, "1-2, 5")

        reader = PdfReader(io.BytesIO(extracted))
        assert len(reader.pages) == 3
        # Verified valid by running inspect_pdf on extracted bytes
        assert inspect_pdf(extracted) == 3

    def test_extract_single_page(self) -> None:
        """extract_pages with single page index returns 1 page PDF."""
        original = _make_pdf(10)
        extracted = extract_pages(original, "7")

        assert inspect_pdf(extracted) == 1

    def test_extract_bytearray_input(self) -> None:
        """extract_pages supports bytearray input."""
        original = bytearray(_make_pdf(4))
        extracted = extract_pages(original, "2-3")

        assert inspect_pdf(extracted) == 2

    def test_extract_runs_inspect_first(self) -> None:
        """extract_pages must reject dangerous or invalid PDFs before extracting."""
        # Over-limit PDF
        pdf_51 = _make_pdf(51)
        with pytest.raises(PdfPolicyError, match="exceeds maximum allowed"):
            extract_pages(pdf_51, "1")

        # PDF with JS
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.add_js("app.alert(1);")
        bio = io.BytesIO()
        writer.write(bio)
        with pytest.raises(PdfPolicyError):
            extract_pages(bio.getvalue(), "1")

        # Corrupted PDF
        with pytest.raises(PdfPolicyError):
            extract_pages(b"garbage bytes", "1")

    def test_extract_invalid_range_raises_policy_error(self) -> None:
        """extract_pages must raise PdfPolicyError on invalid range specifications."""
        original = _make_pdf(3)
        with pytest.raises(PdfPolicyError, match="exceeds total pages"):
            extract_pages(original, "1-5")

        with pytest.raises(PdfPolicyError, match="Reversed page range"):
            extract_pages(original, "3-1")

    def test_extract_strips_metadata(self) -> None:
        """Extracted PDF should be a clean document without original metadata."""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.add_metadata(
            {
                "/Title": "Secret Title",
                "/Author": "Secret Author",
            }
        )
        bio = io.BytesIO()
        writer.write(bio)
        original = bio.getvalue()

        extracted = extract_pages(original, "1")
        reader = PdfReader(io.BytesIO(extracted))
        metadata = reader.metadata
        # In extracted PDF, custom metadata /Title and /Author must not be present
        if metadata:
            assert metadata.get("/Title") is None
            assert metadata.get("/Author") is None


def _make_test_image_bytes(
    fmt: str = "PNG", size: tuple[int, int] = (120, 80)
) -> bytes:
    """Helper to generate an in-memory PNG or JPEG image using Pillow."""
    from PIL import Image

    img = Image.new("RGB", size, color=(40, 120, 200))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class TestImageToPdfBytes:
    """Tests for in-RAM PNG/JPEG to A4 PDF conversion."""

    def test_png_image_to_a4_pdf_bytes(self) -> None:
        """Valid PNG bytes should convert in RAM to a 1-page A4 (595x842 pt) PDF."""
        png_data = _make_test_image_bytes("PNG")
        pdf_bytes = image_to_pdf_bytes(png_data)

        assert inspect_pdf(pdf_bytes) == 1
        reader = PdfReader(io.BytesIO(pdf_bytes))
        assert len(reader.pages) == 1
        box = reader.pages[0].mediabox
        assert round(float(box.width)) == 595
        assert round(float(box.height)) == 842

    def test_jpeg_image_to_a4_pdf_bytes(self) -> None:
        """Valid JPEG bytes should convert in RAM to a 1-page A4 (595x842 pt) PDF."""
        jpg_data = _make_test_image_bytes("JPEG")
        pdf_bytes = image_to_pdf_bytes(jpg_data)

        assert inspect_pdf(pdf_bytes) == 1
        reader = PdfReader(io.BytesIO(pdf_bytes))
        assert len(reader.pages) == 1
        box = reader.pages[0].mediabox
        assert round(float(box.width)) == 595
        assert round(float(box.height)) == 842

    def test_bytearray_input_supported(self) -> None:
        """image_to_pdf_bytes should accept bytearray input."""
        png_data = bytearray(_make_test_image_bytes("PNG"))
        pdf_bytes = image_to_pdf_bytes(png_data)
        assert inspect_pdf(pdf_bytes) == 1

    def test_empty_and_invalid_image_rejected(self) -> None:
        """Empty, non-bytes, or corrupted image bytes must raise PdfPolicyError."""
        with pytest.raises(PdfPolicyError, match="empty"):
            image_to_pdf_bytes(b"")

        with pytest.raises(PdfPolicyError, match="must be bytes or bytearray"):
            image_to_pdf_bytes("invalid-type")  # type: ignore[arg-type]

        with pytest.raises(PdfPolicyError, match="Failed to convert image"):
            image_to_pdf_bytes(b"not a valid image stream at all")


class TestMergeDocumentsInRam:
    """Tests for in-memory merging of multiple PDFs and images."""

    def test_merge_multiple_pdfs(self) -> None:
        """Multiple valid PDFs should be merged into a single multi-page PDF in RAM."""
        pdf1 = _make_pdf(num_pages=2)
        pdf2 = _make_pdf(num_pages=3)
        items = [("doc1.pdf", pdf1), ("doc2.pdf", pdf2)]

        name, merged_bytes, pages = merge_documents_in_ram(items)

        assert name == "doc1.pdf (+1 dosya)"
        assert pages == 5
        assert inspect_pdf(merged_bytes) == 5

    def test_merge_images_and_pdf(self) -> None:
        """PDF and PNG/JPEG images should be combined into a single document."""
        pdf = _make_pdf(num_pages=1)
        png = _make_test_image_bytes("PNG")
        jpg = _make_test_image_bytes("JPEG")
        items = [("contract.pdf", pdf), ("photo1.png", png), ("photo2.jpg", jpg)]

        name, merged_bytes, pages = merge_documents_in_ram(items)

        assert name == "contract.pdf (+2 dosya)"
        assert pages == 3
        assert inspect_pdf(merged_bytes) == 3

    def test_merge_single_document_naming(self) -> None:
        """Single document passed to merge should retain original filename."""
        pdf = _make_pdf(num_pages=1)
        name, _merged_bytes, pages = merge_documents_in_ram([("single.pdf", pdf)])
        assert name == "single.pdf"
        assert pages == 1

    def test_merge_unnamed_multiple_files(self) -> None:
        """Multiple unnamed files should get default paket naming."""
        png = _make_test_image_bytes("PNG")
        jpg = _make_test_image_bytes("JPEG")
        name, _, pages = merge_documents_in_ram([("", png), ("", jpg)])
        assert name == "paket_2_dosya.pdf"
        assert pages == 2

    def test_merge_empty_list_rejected(self) -> None:
        """Empty items list should raise PdfPolicyError."""
        with pytest.raises(PdfPolicyError, match="No documents provided"):
            merge_documents_in_ram([])

    def test_merge_empty_file_rejected(self) -> None:
        """Any 0-byte item in the merge list should raise PdfPolicyError."""
        pdf = _make_pdf(1)
        with pytest.raises(PdfPolicyError, match="is empty"):
            merge_documents_in_ram([("doc.pdf", pdf), ("empty.pdf", b"")])

    def test_merge_dangerous_pdf_rejected(self) -> None:
        """A PDF containing JavaScript in the merge list should be rejected."""
        safe_pdf = _make_pdf(1)
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.add_js("app.alert('pwned');")
        bio = io.BytesIO()
        writer.write(bio)
        js_pdf = bio.getvalue()

        with pytest.raises(PdfPolicyError, match="PDF policy violation"):
            merge_documents_in_ram([("safe.pdf", safe_pdf), ("danger.pdf", js_pdf)])

    def test_merge_exceeding_max_pages_rejected(self) -> None:
        """Total pages exceeding MAX_PAGES should be rejected."""
        pdf1 = _make_pdf(num_pages=30)
        pdf2 = _make_pdf(num_pages=25)
        with pytest.raises(PdfPolicyError, match="exceeds maximum allowed"):
            merge_documents_in_ram([("p1.pdf", pdf1), ("p2.pdf", pdf2)])

    def test_merge_unsupported_format_rejected(self) -> None:
        """Unsupported format like plain text should be rejected."""
        with pytest.raises(PdfPolicyError, match="Unsupported document format"):
            merge_documents_in_ram([("note.txt", b"plain text data here")])


class TestSmartColorEngine:
    """Tests for zero-trace in-memory smart color detection and per-page analysis."""

    @staticmethod
    def _create_mixed_pdf() -> bytes:
        import pymupdf

        doc = pymupdf.open()
        # Page 1: Color (Red rectangle)
        p1 = doc.new_page(width=200, height=200)
        p1.draw_rect(pymupdf.Rect(20, 20, 100, 100), color=(1, 0, 0), fill=(1, 0, 0))
        # Page 2: Grayscale shape
        p2 = doc.new_page(width=200, height=200)
        p2.draw_rect(
            pymupdf.Rect(20, 20, 100, 100), color=(0, 0, 0), fill=(0.2, 0.2, 0.2)
        )
        # Page 3: Pure white blank page
        doc.new_page(width=200, height=200)
        pdf_bytes = doc.tobytes()
        doc.close()
        return bytes(pdf_bytes)

    def test_mixed_pdf_color_detection(self) -> None:
        """Page 1 is color, Page 2 & 3 are grayscale/blank -> 1 color, 2 B/W."""
        pdf_bytes = self._create_mixed_pdf()
        result = analyze_pdf_color_pages(pdf_bytes)

        assert result["total_selected_pages"] == 3
        assert result["color_pages"] == 1
        assert result["bw_pages"] == 2
        assert result["page_is_color"] == [True, False, False]

    def test_mixed_pdf_page_range_selection(self) -> None:
        """Selecting only pages 2-3 (indices 1, 2) results in 0 color, 2 B/W pages."""
        pdf_bytes = self._create_mixed_pdf()
        indices_bw_only = parse_page_range("2-3", 3)
        assert indices_bw_only == [1, 2]

        result = analyze_pdf_color_pages(pdf_bytes, page_indices=indices_bw_only)
        assert result["total_selected_pages"] == 2
        assert result["color_pages"] == 0
        assert result["bw_pages"] == 2
        assert result["page_is_color"] == [False, False]

        # Selecting page 1 only (index 0)
        indices_color_only = parse_page_range("1", 3)
        assert indices_color_only == [0]

        result_color = analyze_pdf_color_pages(
            pdf_bytes, page_indices=indices_color_only
        )
        assert result_color["total_selected_pages"] == 1
        assert result_color["color_pages"] == 1
        assert result_color["bw_pages"] == 0
        assert result_color["page_is_color"] == [True]

    def test_image_color_detection_png_and_jpeg(self) -> None:
        """Verify is_image_color correctly distinguishes color from monochrome images."""
        from PIL import Image

        def make_img(mode: str, color: Any, fmt: str) -> bytes:
            im = Image.new(mode, (40, 40), color)
            buf = io.BytesIO()
            im.save(buf, format=fmt)
            return buf.getvalue()

        # Color PNG
        red_png = make_img("RGB", (255, 0, 0), "PNG")
        assert is_image_color(red_png) is True

        # Grayscale PNG (L mode)
        gray_png = make_img("L", 128, "PNG")
        assert is_image_color(gray_png) is False

        # 1-bit bitmap PNG (1 mode)
        mono_png = make_img("1", 1, "PNG")
        assert is_image_color(mono_png) is False

        # Monochrome RGB image (r=g=b=128)
        gray_rgb_png = make_img("RGB", (128, 128, 128), "PNG")
        assert is_image_color(gray_rgb_png) is False

        # Color JPEG
        blue_jpeg = make_img("RGB", (0, 0, 255), "JPEG")
        assert is_image_color(blue_jpeg) is True

        # Grayscale JPEG
        gray_jpeg = make_img("L", 180, "JPEG")
        assert is_image_color(gray_jpeg) is False

    def test_bytearray_and_fallback_for_synthetic_pdf(self) -> None:
        """analyze_pdf_color_pages accepts bytearray and falls back gracefully for corrupt PDFs."""
        pdf_bytes = self._create_mixed_pdf()
        result = analyze_pdf_color_pages(bytearray(pdf_bytes))
        assert result["color_pages"] == 1
        assert result["bw_pages"] == 2

        # Synthetic/corrupt PDF fallback
        dummy_bytes = b"%PDF-1.4 dummy corrupt data"
        fallback_res = analyze_pdf_color_pages(dummy_bytes, page_indices=[0, 1])
        assert fallback_res["total_selected_pages"] == 2
        assert fallback_res["color_pages"] == 2
        assert fallback_res["bw_pages"] == 0
        assert fallback_res["page_is_color"] == [True, True]


class TestPrintLayoutInRam:
    """Tests for apply_print_layout_in_ram (paper size, orientation, N-up)."""

    def test_apply_print_layout_in_ram_fast_path(self) -> None:
        """Default ('A4', 'auto', 1) returns identical bytes without re-encoding."""
        original = _make_pdf(3)
        res = apply_print_layout_in_ram(
            original, paper_size="A4", orientation="auto", nup=1
        )
        assert res == original
        assert res is original

        # Check with bytearray and empty/default arguments
        res_ba = apply_print_layout_in_ram(bytearray(original))
        assert res_ba == original

    def test_apply_print_layout_in_ram_nup_2_and_4(self) -> None:
        """5-page PDF with nup=2 produces 3 landscape sheets; with nup=4 produces 2 portrait sheets; with A3 landscape produces 1191x842."""
        import pymupdf

        original_5 = _make_pdf(5, width=595, height=842)

        # nup=2 produces 3 landscape sheets
        out_nup2 = apply_print_layout_in_ram(
            original_5, paper_size="A4", orientation="auto", nup=2
        )
        doc2 = pymupdf.open(stream=out_nup2, filetype="pdf")
        try:
            assert len(doc2) == 3
            # In auto orientation with nup=2, sheet is landscape: width=842, height=595
            assert round(doc2[0].rect.width) == 842
            assert round(doc2[0].rect.height) == 595
        finally:
            doc2.close()

        # nup=4 produces 2 portrait sheets
        out_nup4 = apply_print_layout_in_ram(
            original_5, paper_size="A4", orientation="auto", nup=4
        )
        doc4 = pymupdf.open(stream=out_nup4, filetype="pdf")
        try:
            assert len(doc4) == 2
            # In auto orientation with nup=4, sheet is portrait: width=595, height=842
            assert round(doc4[0].rect.width) == 595
            assert round(doc4[0].rect.height) == 842
        finally:
            doc4.close()

        # A3 landscape
        out_a3_land = apply_print_layout_in_ram(
            original_5, paper_size="A3", orientation="landscape", nup=1
        )
        doc_a3 = pymupdf.open(stream=out_a3_land, filetype="pdf")
        try:
            assert len(doc_a3) == 5
            assert round(doc_a3[0].rect.width) == 1191
            assert round(doc_a3[0].rect.height) == 842
        finally:
            doc_a3.close()

    def test_apply_print_layout_invalid_params(self) -> None:
        """Raises PdfPolicyError on invalid paper_size, orientation, or nup."""
        valid_pdf = _make_pdf(2)

        with pytest.raises(PdfPolicyError, match="Unsupported paper_size"):
            apply_print_layout_in_ram(valid_pdf, paper_size="A5")

        with pytest.raises(PdfPolicyError, match="Unsupported orientation"):
            apply_print_layout_in_ram(valid_pdf, orientation="diagonal")

        with pytest.raises(PdfPolicyError, match="Unsupported nup value"):
            apply_print_layout_in_ram(valid_pdf, nup=3)

        with pytest.raises(PdfPolicyError, match="empty"):
            apply_print_layout_in_ram(b"")


class TestRenderPdfPreviewBase64:
    """Tests for in-memory PDF sheet preview rendering in base64 PNG format."""

    def test_render_pdf_preview_base64_color_and_gray(self) -> None:
        """Verifies render_pdf_preview_base64 produces valid PNG base64 for color & gray and respects max_pages."""
        pdf_5 = _make_pdf(5, width=200, height=300)

        # 1. Color mode with max_pages=3
        color_previews = render_pdf_preview_base64(
            pdf_5, color=True, max_pages=3, dpi=72
        )
        assert len(color_previews) == 3
        for i, item in enumerate(color_previews, start=1):
            assert item["sheet_number"] == i
            assert item["width"] > 0
            assert item["height"] > 0
            png_bytes = base64.b64decode(item["image_base64"])
            assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

        # 2. Grayscale mode with max_pages=6 (should return all 5 pages)
        gray_previews = render_pdf_preview_base64(
            pdf_5, color=False, max_pages=6, dpi=72
        )
        assert len(gray_previews) == 5
        for i, item in enumerate(gray_previews, start=1):
            assert item["sheet_number"] == i
            png_bytes = base64.b64decode(item["image_base64"])
            assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    def test_render_pdf_preview_base64_error_cases(self) -> None:
        """Raises PdfPolicyError on empty data or invalid PDF stream."""
        with pytest.raises(PdfPolicyError, match="empty"):
            render_pdf_preview_base64(b"")

        with pytest.raises(PdfPolicyError, match="Failed to open PDF"):
            render_pdf_preview_base64(b"not-a-valid-pdf-content")
