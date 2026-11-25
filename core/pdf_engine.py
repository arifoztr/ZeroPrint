"""
ZeroPrint In-Memory PDF Policy and Extraction Engine.

Provides zero-trace RAM-only PDF inspection, policy validation,
and clean page extraction using pypdf.
"""

from __future__ import annotations

import contextlib
import io
import re
from typing import Any, Final

from pypdf import PdfReader, PdfWriter

try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None  # type: ignore[assignment]

MAX_PAGES: Final[int] = 50
MAX_PDF_PASSWORD_LENGTH: Final[int] = 256


class PdfPolicyError(Exception):
    """Raised when a PDF violates security policy, formatting, or limits."""


PDFValidationError = PdfPolicyError


class PDFPasswordRequiredError(ValueError):
    """Raised when an encrypted PDF requires a user password to unlock."""


class PDFInvalidPasswordError(ValueError):
    """Raised when the supplied password fails to unlock an encrypted PDF."""


# Compatibility shim for callers/tests using writer.add_js (deprecated/removed in pypdf 7.0.0)
with contextlib.suppress(ImportError, AttributeError):
    from pypdf.actions import JavaScript as _PypdfJavaScript

    def _compat_add_js(self: PdfWriter, javascript: str) -> None:
        self.add_open_action(_PypdfJavaScript(javascript))

    PdfWriter.add_js = _compat_add_js  # type: ignore[assignment]


# Raw byte pattern for dangerous PDF name tokens terminated by standard PDF delimiters or EOF
_DANGEROUS_RAW_PATTERN: Final[re.Pattern[bytes]] = re.compile(
    rb"/(?:JavaScript|JS|Launch|EmbeddedFiles?|RichMedia|SubmitForm|ImportData|ResetForm)(?=[\s/<>\[\](){\%#]|$)",
    re.IGNORECASE,
)

_HEX_ESCAPED_NAME_PATTERN: Final[re.Pattern[bytes]] = re.compile(
    rb"/[A-Za-z0-9_.\-+#]*#[0-9A-Fa-f]{2}[A-Za-z0-9_.\-+#]*"
)

_DANGEROUS_ACTION_NAMES: Final[set[str]] = {
    "/JavaScript",
    "/JS",
    "/Launch",
    "/EmbeddedFile",
    "/EmbeddedFiles",
    "/RichMedia",
    "/SubmitForm",
    "/ImportData",
    "/ResetForm",
}


def _scan_hex_escaped_names(raw_bytes: bytes) -> None:
    """Decode #XX hex escapes in PDF name tokens and reject dangerous tokens."""
    for match in _HEX_ESCAPED_NAME_PATTERN.finditer(raw_bytes):
        token = match.group(0)
        decoded = re.sub(
            rb"#([0-9A-Fa-f]{2})",
            lambda hx: bytes([int(hx.group(1), 16)]),
            token,
        )
        if _DANGEROUS_RAW_PATTERN.search(decoded):
            matched = decoded.decode("latin1", errors="replace")
            raise PdfPolicyError(
                f"Dangerous hex-escaped PDF token detected in raw bytes: {matched}"
            )


def _resolve(obj: object) -> object:
    """Safely dereference indirect PDF objects."""
    if hasattr(obj, "get_object"):
        try:
            return obj.get_object()  # type: ignore[no-any-return]
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
            return obj
    return obj


def _check_action_dict(action: dict, location: str) -> None:
    """Verify an action dictionary does not execute prohibited operations."""
    action_type = str(action.get("/S", ""))
    if (
        any(k in _DANGEROUS_ACTION_NAMES for k in action)
        or "/JS" in action
        or "/JavaScript" in action
    ):
        raise PdfPolicyError(
            f"Dangerous action detected in {location}: {action_type or 'unknown'}"
        )
    if action_type == "/URI":
        # /URI actions are explicitly allowed
        return
    if action_type in _DANGEROUS_ACTION_NAMES:
        raise PdfPolicyError(
            f"Dangerous action detected in {location}: {action_type or 'unknown'}"
        )


def _scan_action(
    act: object,
    location: str,
    _visited: set[int] | None = None,
    _depth: int = 0,
) -> None:
    """Recursively scan an action or list of actions with cycle and depth protection."""
    if _depth > 64:
        raise PdfPolicyError(f"Action nesting depth exceeded in {location}")
    if _visited is None:
        _visited = set()

    act_obj = _resolve(act)
    obj_id = id(act_obj)
    if obj_id in _visited:
        return
    _visited.add(obj_id)

    if isinstance(act_obj, dict):
        _check_action_dict(act_obj, location)
        if "/Next" in act_obj:
            next_acts = _resolve(act_obj["/Next"])
            if isinstance(next_acts, list):
                for sub in next_acts:
                    _scan_action(
                        sub,
                        f"{location} -> /Next",
                        _visited=_visited,
                        _depth=_depth + 1,
                    )
            elif isinstance(next_acts, dict):
                _scan_action(
                    next_acts,
                    f"{location} -> /Next",
                    _visited=_visited,
                    _depth=_depth + 1,
                )
    elif isinstance(act_obj, list):
        for sub in act_obj:
            _scan_action(sub, location, _visited=_visited, _depth=_depth + 1)


def _scan_acroform_fields(
    fields: object,
    _visited: set[int] | None = None,
    _depth: int = 0,
) -> None:
    """Recursively scan /AcroForm /Fields entries for /AA and /A actions."""
    if _depth > 64:
        raise PdfPolicyError("AcroForm field nesting depth exceeded")
    if _visited is None:
        _visited = set()

    resolved_fields = _resolve(fields)
    if not isinstance(resolved_fields, list):
        return

    for item in resolved_fields:
        field_obj = _resolve(item)
        if not isinstance(field_obj, dict):
            continue
        obj_id = id(field_obj)
        if obj_id in _visited:
            continue
        _visited.add(obj_id)

        if "/AA" in field_obj:
            raise PdfPolicyError(
                "Dangerous AcroForm field /AA (Additional Actions) detected"
            )
        if "/A" in field_obj:
            _scan_action(field_obj["/A"], "AcroForm field action")
        if "/Kids" in field_obj:
            _scan_acroform_fields(
                field_obj["/Kids"], _visited=_visited, _depth=_depth + 1
            )


def _scan_pdf_hazards(raw_bytes: bytes, max_pages: int = MAX_PAGES) -> int:
    """Scan unencrypted PDF bytes for hazards, active content, and page limits."""
    if not raw_bytes or len(raw_bytes) == 0:
        raise PdfPolicyError("PDF data is empty (0 bytes)")

    # 1. Scan raw bytes for dangerous token signatures (plain and #XX hex-escaped)
    raw_match = _DANGEROUS_RAW_PATTERN.search(raw_bytes)
    if raw_match:
        matched = raw_match.group(0).decode("latin1", errors="replace")
        raise PdfPolicyError(f"Dangerous PDF token detected in raw bytes: {matched}")
    _scan_hex_escaped_names(raw_bytes)

    # 2. Parse PDF structure strictly in memory
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except Exception as e:
        raise PdfPolicyError(f"Unparsable PDF document: {e}") from e

    # 3. Disallow encrypted or password-protected PDFs
    if getattr(reader, "is_encrypted", False):
        raise PdfPolicyError("Encrypted PDFs are not permitted")

    # 4. Check page count bounds
    try:
        page_count = len(reader.pages)
    except Exception as e:
        raise PdfPolicyError(f"Failed to read PDF pages: {e}") from e

    if page_count == 0:
        raise PdfPolicyError("PDF contains 0 pages")
    if page_count > max_pages:
        raise PdfPolicyError(
            f"PDF page count ({page_count}) exceeds maximum allowed ({max_pages})"
        )

    # 5. Check embedded file attachments
    with contextlib.suppress(
        AttributeError, KeyError, TypeError, ValueError, RuntimeError
    ):
        if bool(reader.attachments):
            raise PdfPolicyError("PDF contains embedded file attachments")

    # 6. Scan document catalog (Names, OpenAction, AA)
    root = _resolve(reader.root_object)
    if isinstance(root, dict):
        # Names tree
        if "/Names" in root:
            names = _resolve(root["/Names"])
            if isinstance(names, dict):
                if "/JavaScript" in names:
                    raise PdfPolicyError("Dangerous Name tree detected: /JavaScript")
                if "/EmbeddedFiles" in names:
                    raise PdfPolicyError("Dangerous Name tree detected: /EmbeddedFiles")

        # OpenAction
        if "/OpenAction" in root:
            oa = _resolve(root["/OpenAction"])
            if isinstance(oa, dict):
                _scan_action(oa, "document /OpenAction")

        # Catalog Additional Actions (/AA)
        if "/AA" in root:
            aa = _resolve(root["/AA"])
            if isinstance(aa, dict) and len(aa) > 0:
                raise PdfPolicyError(
                    "Dangerous document catalog /AA (Additional Actions) detected"
                )

        # AcroForm (/XFA, /AA, /Fields)
        if "/AcroForm" in root:
            acro = _resolve(root["/AcroForm"])
            if isinstance(acro, dict):
                if "/XFA" in acro:
                    raise PdfPolicyError("Dangerous /AcroForm /XFA detected")
                if "/AA" in acro:
                    raise PdfPolicyError(
                        "Dangerous /AcroForm /AA (Additional Actions) detected"
                    )
                if "/Fields" in acro:
                    _scan_acroform_fields(acro["/Fields"])

    # 7. Scan individual pages (annotations and additional actions)
    for idx, page in enumerate(reader.pages):
        page_obj = _resolve(page)
        if not isinstance(page_obj, dict):
            continue

        # Page /AA
        if "/AA" in page_obj:
            page_aa = _resolve(page_obj["/AA"])
            if isinstance(page_aa, dict) and len(page_aa) > 0:
                raise PdfPolicyError(
                    f"Dangerous page /AA (Additional Actions) detected on page {idx + 1}"
                )

        # Page /Annots
        if "/Annots" in page_obj:
            annots = _resolve(page_obj["/Annots"])
            if isinstance(annots, list):
                for annot in annots:
                    annot_obj = _resolve(annot)
                    if not isinstance(annot_obj, dict):
                        continue

                    subtype = str(annot_obj.get("/Subtype", ""))
                    if subtype in {"/RichMedia", "/3D", "/Movie", "/Screen", "/Sound"}:
                        raise PdfPolicyError(
                            f"Dangerous annotation subtype {subtype} on page {idx + 1}"
                        )

                    if "/A" in annot_obj:
                        _scan_action(
                            annot_obj["/A"], f"page {idx + 1} annotation action"
                        )

                    if "/AA" in annot_obj:
                        annot_aa = _resolve(annot_obj["/AA"])
                        if isinstance(annot_aa, dict) and len(annot_aa) > 0:
                            raise PdfPolicyError(
                                f"Dangerous annotation /AA (Additional Actions) detected on page {idx + 1}"
                            )

    return page_count


def inspect_pdf(data: bytes | bytearray, max_pages: int = MAX_PAGES) -> int:
    """
    Parse a PDF in memory, validate against security policies, and return page count.

    Args:
        data: Raw PDF bytes or bytearray.
        max_pages: Maximum permitted page count (defaults to MAX_PAGES).

    Returns:
        The total page count of the PDF.

    Raises:
        PdfPolicyError: For unparsable, encrypted, empty, over-limit PDFs,
            or PDFs containing active/dangerous objects (JavaScript,
            embedded attachments, launch actions, rich media, form submissions).
    """
    if isinstance(data, (bytearray, memoryview)):
        raw_bytes = bytes(data)
    elif isinstance(data, bytes):
        raw_bytes = data
    else:
        raise PdfPolicyError(
            f"PDF data must be bytes or bytearray, got {type(data).__name__}"
        )

    return _scan_pdf_hazards(raw_bytes, max_pages=max_pages)


def unlock_and_inspect_pdf(
    data: bytes | bytearray,
    password: str | None = None,
    max_pages: int = MAX_PAGES,
) -> tuple[bytes, int]:
    """
    Unlock an encrypted PDF in volatile RAM (owner-only or user password), flatten
    encryption into clean unencrypted PDF bytes, and run the full PDF hazard scan.

    Args:
        data: Raw PDF bytes or bytearray.
        password: Optional user/owner password for encrypted PDFs (max 256 chars).
        max_pages: Maximum permitted page count (defaults to MAX_PAGES).

    Returns:
        Tuple of (clean_unencrypted_pdf_bytes, page_count).

    Raises:
        PDFPasswordRequiredError: If the PDF requires a user password and none was supplied.
        PDFInvalidPasswordError: If the supplied password fails authentication or is invalid.
        PdfPolicyError: If the PDF is empty, unparsable, over page limits, or contains hazards.
    """
    if isinstance(data, (bytearray, memoryview)):
        raw_bytes = bytes(data)
    elif isinstance(data, bytes):
        raw_bytes = data
    else:
        raise PdfPolicyError(
            f"PDF data must be bytes or bytearray, got {type(data).__name__}"
        )

    if not raw_bytes or len(raw_bytes) == 0:
        raise PdfPolicyError("PDF data is empty (0 bytes)")

    if password is not None and (
        not isinstance(password, str) or len(password) > MAX_PDF_PASSWORD_LENGTH
    ):
        raise PDFInvalidPasswordError(
            "Girilen PDF parolası hatalı. Lütfen kontrol edip tekrar deneyin."
        )

    import pymupdf

    doc = None
    try:
        try:
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        except Exception as e:
            raise PdfPolicyError(f"Unparsable PDF document: {e}") from e

        needs_pass = bool(getattr(doc, "needs_pass", False))
        is_encrypted = bool(getattr(doc, "is_encrypted", False))
        has_encrypt_dict = False
        try:
            trailer = doc.pdf_trailer() or ""
            has_encrypt_dict = bool(re.search(r"/Encrypt\b", trailer))
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            has_encrypt_dict = False

        if needs_pass:
            if not password:
                raise PDFPasswordRequiredError(
                    "Bu PDF şifreli. Açmak için parolasını girin."
                )
            if doc.authenticate(password) <= 0:
                raise PDFInvalidPasswordError(
                    "Girilen PDF parolası hatalı. Lütfen kontrol edip tekrar deneyin."
                )

        if needs_pass or is_encrypted or has_encrypt_dict:
            doc_pages = len(doc)
            if doc_pages == 0:
                raise PdfPolicyError("PDF contains 0 pages")
            if doc_pages > max_pages:
                raise PdfPolicyError(
                    f"PDF page count ({doc_pages}) exceeds maximum allowed ({max_pages})"
                )
            try:
                clean_bytes = bytes(
                    doc.tobytes(
                        garbage=3,
                        deflate=True,
                        encryption=pymupdf.PDF_ENCRYPT_NONE,
                    )
                )
            except Exception as e:
                raise PdfPolicyError(f"Failed to decrypt PDF document: {e}") from e

            page_count = _scan_pdf_hazards(clean_bytes, max_pages=max_pages)
            return clean_bytes, page_count

        page_count = _scan_pdf_hazards(raw_bytes, max_pages=max_pages)
        return raw_bytes, page_count
    finally:
        if doc is not None:
            with contextlib.suppress(Exception):
                doc.close()


def parse_page_range(spec: str, total: int) -> list[int]:
    """
    Parse a page range specification into a sorted, unique list of 0-based page indices.

    Args:
        spec: Page spec string, e.g. "all", "odd", "even", "", "1-5, 8", " 1 - 3 , 5 ".
        total: Total number of pages in the PDF (must be >= 1).

    Returns:
        Sorted list of unique 0-based page index integers.

    Raises:
        PdfPolicyError: For malformed specs, zero/negative page numbers,
            reversed ranges, empty even selection on 1-page PDFs, or pages exceeding total.
    """
    if total < 1:
        raise PdfPolicyError(f"Total page count must be positive (got {total})")

    if spec is None or not spec.strip():
        return list(range(total))

    norm_spec = spec.strip().lower()
    if norm_spec == "all":
        return list(range(total))
    if norm_spec == "odd":
        return list(range(0, total, 2))
    if norm_spec == "even":
        even_indices = list(range(1, total, 2))
        if not even_indices:
            raise PdfPolicyError(
                f"Belgede çift numaralı sayfa bulunmuyor (toplam {total} sayfa) — No even pages in document"
            )
        return even_indices

    tokens = spec.split(",")
    selected: set[int] = set()

    for token in tokens:
        t = token.strip()
        if not t:
            raise PdfPolicyError(f"Empty page token in range specifier: {spec!r}")

        if "-" in t:
            parts = [p.strip() for p in t.split("-")]
            if len(parts) != 2 or not parts[0] or not parts[1]:
                raise PdfPolicyError(f"Malformed range segment: {t!r}")
            if not parts[0].isdigit() or not parts[1].isdigit():
                raise PdfPolicyError(
                    f"Range endpoints must be positive integers: {t!r}"
                )

            start, end = int(parts[0]), int(parts[1])
            if start < 1 or end < 1:
                raise PdfPolicyError(f"Page numbers must be >= 1: {t!r}")
            if start > end:
                raise PdfPolicyError(f"Reversed page range: {start}-{end}")
            if end > total:
                raise PdfPolicyError(
                    f"Requested page {end} exceeds total pages ({total})"
                )

            selected.update(range(start - 1, end))
        else:
            if not t.isdigit():
                raise PdfPolicyError(f"Invalid page number: {t!r}")

            num = int(t)
            if num < 1:
                raise PdfPolicyError(f"Page number must be >= 1: {num}")
            if num > total:
                raise PdfPolicyError(
                    f"Requested page {num} exceeds total pages ({total})"
                )

            selected.add(num - 1)

    return sorted(selected)


def extract_pages(data: bytes | bytearray, page_range: str = "all") -> bytes:
    """
    Sanitize and extract specified pages into a clean new in-memory PDF.

    Runs inspect_pdf first. Builds a new PDF with PdfWriter into BytesIO,
    copying only the selected pages with no metadata or attachments.

    Args:
        data: Raw PDF payload bytes.
        page_range: Range specifier string (default "all").

    Returns:
        Bytes of the extracted PDF.

    Raises:
        PdfPolicyError: If inspect_pdf fails or page_range is invalid.
    """
    total = inspect_pdf(data)
    indices = parse_page_range(page_range, total)

    raw_bytes = bytes(data) if isinstance(data, (bytearray, memoryview)) else data

    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        writer = PdfWriter()
        for idx in indices:
            writer.add_page(reader.pages[idx])

        out_buffer = io.BytesIO()
        writer.write(out_buffer)
        return out_buffer.getvalue()
    except PdfPolicyError:
        raise
    except Exception as e:
        raise PdfPolicyError(f"Failed to extract PDF pages: {e}") from e


def image_to_pdf_bytes(
    image_data: bytes | bytearray,
    filter_mode: str = "original",
    crop_box: tuple | None = None,
    rotation: int = 0,
) -> bytes:
    """
    Convert raw PNG, JPEG, or WebP image bytes into a single-page A4 (595 x 842 pt) PDF in RAM,
    with optional CamScanner document enhancement, cropping, and rotation.

    Operates strictly in volatile memory (io.BytesIO / PyMuPDF stream) without writing
    any temporary files to disk.

    Args:
        image_data: Raw image binary payload (PNG/JPEG/WebP).
        filter_mode: Document filter mode ('original', 'bw_binarize', 'grayscale', 'color_enhanced').
        crop_box: Optional crop coordinates/proportions (left, top, right, bottom).
        rotation: Clockwise rotation in degrees (0, 90, 180, 270).

    Returns:
        Bytes of the generated 1-page A4 PDF document.

    Raises:
        PdfPolicyError: If image_data is empty, not bytes/bytearray, or invalid image data.
    """
    if isinstance(image_data, (bytearray, memoryview)):
        raw_bytes = bytes(image_data)
    elif isinstance(image_data, bytes):
        raw_bytes = image_data
    else:
        raise PdfPolicyError(
            f"Image data must be bytes or bytearray, got {type(image_data).__name__}"
        )

    if not raw_bytes:
        raise PdfPolicyError("Image data is empty (0 bytes)")

    if (
        filter_mode != "original"
        or crop_box is not None
        or rotation != 0
        or (raw_bytes.startswith(b"RIFF") and b"WEBP" in raw_bytes[:16])
    ):
        try:
            from core.image_scanner import enhance_document_image

            raw_bytes = enhance_document_image(
                raw_bytes,
                filter_mode=filter_mode,
                crop_box=crop_box,
                rotation=rotation,
            )
        except ValueError as exc:
            raise PdfPolicyError(f"Image enhancement failed: {exc}") from exc
        except Exception as exc:
            raise PdfPolicyError(f"Failed to process image: {exc}") from exc

    try:
        import pymupdf

        doc = pymupdf.open()
        try:
            page = doc.new_page(width=595, height=842)
            page.insert_image(page.rect, stream=raw_bytes, keep_proportion=True)
            return bytes(doc.tobytes())
        finally:
            doc.close()
    except PdfPolicyError:
        raise
    except Exception as e:
        raise PdfPolicyError(f"Failed to convert image to PDF in RAM: {e}") from e


def merge_documents_in_ram(
    items: list[tuple[str, bytes | bytearray]],
) -> tuple[str, bytes, int]:
    """
    Merge multiple PDF documents or PNG/JPG/JPEG images into a single in-memory PDF.

    Operates strictly in volatile RAM using PyMuPDF streams without writing
    any temporary files to disk.

    Args:
        items: List of (filename, raw_bytes) tuples to merge.

    Returns:
        A tuple of (combined_filename, merged_pdf_bytes, total_page_count).

    Raises:
        PdfPolicyError: If items is empty, any item is empty or invalid,
            an input PDF is encrypted or violates policy, or total pages exceeds MAX_PAGES.
    """
    if not items:
        raise PdfPolicyError("No documents provided to merge")

    first_name = (items[0][0] or "").strip()
    if len(items) == 1:
        combined_filename = first_name or "document.pdf"
    else:
        if first_name:
            combined_filename = f"{first_name} (+{len(items) - 1} dosya)"
        else:
            combined_filename = f"paket_{len(items)}_dosya.pdf"

    import pymupdf

    doc = pymupdf.open()
    try:
        for name, data in items:
            if isinstance(data, (bytearray, memoryview)):
                raw_bytes = bytes(data)
            elif isinstance(data, bytes):
                raw_bytes = data
            else:
                raise PdfPolicyError(
                    f"Document data must be bytes or bytearray, got {type(data).__name__}"
                )

            if not raw_bytes:
                raise PdfPolicyError(f"Document '{name}' is empty (0 bytes)")

            lower_name = (name or "").lower().strip()
            is_pdf = raw_bytes.startswith(b"%PDF-")
            is_png = raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            is_jpg = raw_bytes.startswith(b"\xff\xd8\xff")

            if is_pdf or lower_name.endswith(".pdf"):
                try:
                    inspect_pdf(raw_bytes)
                except PdfPolicyError as pe:
                    raise PdfPolicyError(
                        f"PDF policy violation in '{name}': {pe}"
                    ) from pe

                try:
                    sub_doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
                except Exception as e:
                    raise PdfPolicyError(f"Failed to open PDF '{name}': {e}") from e

                try:
                    if getattr(sub_doc, "is_encrypted", False):
                        raise PdfPolicyError(f"Encrypted PDF '{name}' is not permitted")
                    doc.insert_pdf(sub_doc)
                except PdfPolicyError:
                    raise
                except Exception as e:
                    raise PdfPolicyError(f"Failed to insert PDF '{name}': {e}") from e
                finally:
                    sub_doc.close()

            elif is_png or is_jpg or lower_name.endswith((".png", ".jpg", ".jpeg")):
                try:
                    page = doc.new_page(width=595, height=842)
                    page.insert_image(page.rect, stream=raw_bytes, keep_proportion=True)
                except Exception as e:
                    raise PdfPolicyError(f"Failed to insert image '{name}': {e}") from e

            else:
                raise PdfPolicyError(
                    f"Unsupported document format for merging: '{name}'"
                )

        total_pages = doc.page_count
        if total_pages == 0:
            raise PdfPolicyError("Merged PDF contains 0 pages")
        if total_pages > MAX_PAGES:
            raise PdfPolicyError(
                f"Merged PDF page count ({total_pages}) exceeds maximum allowed ({MAX_PAGES})"
            )

        merged_pdf_bytes = bytes(doc.tobytes())
        return combined_filename, merged_pdf_bytes, total_pages
    finally:
        doc.close()


def apply_print_layout_in_ram(
    pdf_data: bytes | bytearray,
    paper_size: str = "A4",
    orientation: str = "auto",
    nup: int = 1,
) -> bytes:
    """
    Apply zero-trace in-RAM page layout transformations: Paper Size (A4/A3),
    Orientation (Auto/Portrait/Landscape), and Handout N-up (1/2/4 pages per sheet).

    Args:
        pdf_data: Raw input PDF bytes or bytearray.
        paper_size: Output paper format ('A4' or 'A3').
        orientation: Target orientation ('auto', 'portrait', 'landscape').
        nup: Number of pages to composite per output sheet (1, 2, or 4).

    Returns:
        Bytes of the transformed PDF document.

    Raises:
        PdfPolicyError: On invalid parameters or corrupt/unparsable input PDF.
    """
    if isinstance(pdf_data, (bytearray, memoryview)):
        raw_bytes = bytes(pdf_data)
    elif isinstance(pdf_data, bytes):
        raw_bytes = pdf_data
    else:
        raise PdfPolicyError(
            f"PDF data must be bytes or bytearray, got {type(pdf_data).__name__}"
        )

    if not raw_bytes:
        raise PdfPolicyError("PDF data is empty (0 bytes)")

    norm_paper_size = (paper_size or "A4").upper().strip()
    norm_orientation = (orientation or "auto").lower().strip()
    try:
        norm_nup = int(nup or 1)
    except (ValueError, TypeError) as exc:
        raise PdfPolicyError(f"Unsupported nup value: {nup}") from exc

    if norm_paper_size not in {"A4", "A3"}:
        raise PdfPolicyError(f"Unsupported paper_size: {paper_size}")
    if norm_orientation not in {"auto", "portrait", "landscape"}:
        raise PdfPolicyError(f"Unsupported orientation: {orientation}")
    if norm_nup not in {1, 2, 4}:
        raise PdfPolicyError(f"Unsupported nup value: {norm_nup}")

    # Fast-path: default A4 auto 1-up retains byte-for-byte identity
    if norm_paper_size == "A4" and norm_orientation == "auto" and norm_nup == 1:
        return raw_bytes

    import pymupdf

    src_doc = None
    out_doc = None
    try:
        try:
            src_doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        except Exception as e:
            raise PdfPolicyError(f"Failed to open source PDF: {e}") from e

        total_src_pages = len(src_doc)
        if total_src_pages == 0:
            raise PdfPolicyError("PDF contains 0 pages")

        out_doc = pymupdf.open()

        base_w, base_h = (842.0, 1191.0) if norm_paper_size == "A3" else (595.0, 842.0)

        if norm_orientation == "landscape":
            sheet_w, sheet_h = max(base_w, base_h), min(base_w, base_h)
        elif norm_orientation == "portrait":
            sheet_w, sheet_h = min(base_w, base_h), max(base_w, base_h)
        else:  # "auto"
            if norm_nup == 2:
                sheet_w, sheet_h = max(base_w, base_h), min(base_w, base_h)
            else:
                sheet_w, sheet_h = min(base_w, base_h), max(base_w, base_h)

        pad = 12.0
        if norm_nup == 1:
            cell_rects = [pymupdf.Rect(0, 0, sheet_w, sheet_h)]
        elif norm_nup == 2:
            if sheet_w >= sheet_h:
                col_w = (sheet_w - 3 * pad) / 2.0
                cell_h = sheet_h - 2 * pad
                cell_rects = [
                    pymupdf.Rect(pad, pad, pad + col_w, pad + cell_h),
                    pymupdf.Rect(2 * pad + col_w, pad, sheet_w - pad, pad + cell_h),
                ]
            else:
                cell_w = sheet_w - 2 * pad
                row_h = (sheet_h - 3 * pad) / 2.0
                cell_rects = [
                    pymupdf.Rect(pad, pad, pad + cell_w, pad + row_h),
                    pymupdf.Rect(pad, 2 * pad + row_h, pad + cell_w, sheet_h - pad),
                ]
        else:  # norm_nup == 4
            col_w = (sheet_w - 3 * pad) / 2.0
            row_h = (sheet_h - 3 * pad) / 2.0
            cell_rects = [
                pymupdf.Rect(pad, pad, pad + col_w, pad + row_h),
                pymupdf.Rect(2 * pad + col_w, pad, sheet_w - pad, pad + row_h),
                pymupdf.Rect(pad, 2 * pad + row_h, pad + col_w, sheet_h - pad),
                pymupdf.Rect(
                    2 * pad + col_w, 2 * pad + row_h, sheet_w - pad, sheet_h - pad
                ),
            ]

        for start_idx in range(0, total_src_pages, norm_nup):
            out_page = out_doc.new_page(width=sheet_w, height=sheet_h)
            for i in range(norm_nup):
                page_idx = start_idx + i
                if page_idx >= total_src_pages:
                    break
                out_page.show_pdf_page(
                    cell_rects[i],
                    src_doc,
                    page_idx,
                    keep_proportion=True,
                )

        return bytes(out_doc.tobytes())
    finally:
        if src_doc is not None:
            with contextlib.suppress(Exception):
                src_doc.close()
        if out_doc is not None:
            with contextlib.suppress(Exception):
                out_doc.close()


def render_pdf_preview_base64(
    pdf_data: bytes | bytearray,
    color: bool = False,
    max_pages: int = 6,
    dpi: int = 96,
) -> list[dict[str, Any]]:
    """
    Render PDF output sheets into base64-encoded PNG images for visual preview.

    Args:
        pdf_data: Raw PDF payload bytes or bytearray.
        color: True for RGB color preview, False for grayscale.
        max_pages: Maximum number of sheets to rasterize (default 6).
        dpi: Pixmap rasterization DPI (default 96).

    Returns:
        List of dicts: {"sheet_number": int, "image_base64": str, "width": int, "height": int}.

    Raises:
        PdfPolicyError: If PDF data is empty or invalid.
    """
    if isinstance(pdf_data, (bytearray, memoryview)):
        raw_bytes = bytes(pdf_data)
    elif isinstance(pdf_data, bytes):
        raw_bytes = pdf_data
    else:
        raise PdfPolicyError(
            f"PDF data must be bytes or bytearray, got {type(pdf_data).__name__}"
        )

    if not raw_bytes:
        raise PdfPolicyError("PDF data is empty (0 bytes)")

    import base64

    import pymupdf

    doc = None
    try:
        try:
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        except Exception as e:
            raise PdfPolicyError(f"Failed to open PDF for preview: {e}") from e

        total_pages = len(doc)
        if total_pages == 0:
            return []

        count = min(total_pages, max(1, int(max_pages or 6)))
        target_cs = pymupdf.csRGB if color else pymupdf.csGRAY

        previews: list[dict[str, Any]] = []
        for idx in range(count):
            pix = doc[idx].get_pixmap(dpi=dpi, colorspace=target_cs, alpha=False)
            png_bytes = pix.tobytes("png")
            b64_str = base64.b64encode(png_bytes).decode("ascii")
            previews.append(
                {
                    "sheet_number": idx + 1,
                    "image_base64": b64_str,
                    "width": pix.width,
                    "height": pix.height,
                }
            )

        return previews
    finally:
        if doc is not None:
            with contextlib.suppress(Exception):
                doc.close()


def _has_color_pixels(
    rgb_bytes: bytes,
    saturation_threshold: int,
    min_color_pixels: int,
    *,
    allow_zero_match: bool = False,
) -> bool:
    """Check whether packed RGB pixel bytes exceed `saturation_threshold`."""
    if min_color_pixels <= 0:
        if allow_zero_match:
            return True
        target_min = 1
    else:
        target_min = min_color_pixels

    usable_len = (len(rgb_bytes) // 3) * 3
    if usable_len == 0:
        return False

    if _np is not None:
        arr = _np.frombuffer(rgb_bytes, dtype=_np.uint8, count=usable_len).reshape(
            -1, 3
        )
        delta = arr.max(axis=1) - arr.min(axis=1)
        return int(_np.count_nonzero(delta > saturation_threshold)) >= target_min

    color_pixels = 0
    for i in range(0, usable_len, 3):
        r = rgb_bytes[i]
        g = rgb_bytes[i + 1]
        b = rgb_bytes[i + 2]
        if max(r, g, b) - min(r, g, b) > saturation_threshold:
            color_pixels += 1
            if color_pixels >= target_min:
                return True
    return False


def is_image_color(
    image_data: bytes | bytearray,
    saturation_threshold: int = 15,
    min_color_pixels: int = 10,
) -> bool:
    """
    Inspect an image completely in RAM to detect whether it contains color.

    Operates strictly in-memory without persistent disk writes.

    Args:
        image_data: Raw binary image payload (PNG, JPEG, etc.).
        saturation_threshold: Minimum difference between max(r,g,b) and min(r,g,b) to count as color.
        min_color_pixels: Minimum number of color pixels required to flag as color.

    Returns:
        True if the image contains color, False if monochrome / grayscale.
    """
    from PIL import Image

    if isinstance(image_data, (bytearray, memoryview)):
        raw_bytes = bytes(image_data)
    elif isinstance(image_data, bytes):
        raw_bytes = image_data
    else:
        raise TypeError(
            f"image_data must be bytes or bytearray, got {type(image_data).__name__}"
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if img.mode in ("1", "L"):
                return False
            rgb_img = img.convert("RGB")
            rgb_img.thumbnail((200, 200))
            raw = rgb_img.tobytes()
            return _has_color_pixels(
                raw,
                saturation_threshold=saturation_threshold,
                min_color_pixels=min_color_pixels,
                allow_zero_match=False,
            )
    except (OSError, ValueError, SyntaxError, EOFError, RuntimeError):
        return False


def analyze_pdf_color_pages(
    pdf_data: bytes | bytearray,
    page_indices: list[int] | None = None,
    dpi: int = 36,
    saturation_threshold: int = 15,
    min_color_pixels: int = 8,
) -> dict[str, Any]:
    """
    Perform zero-trace in-memory color analysis on selected pages of a PDF document.

    Rasterizes pages in RAM via PyMuPDF at low DPI and analyzes pixel saturation
    to classify each page as color or monochrome.

    Args:
        pdf_data: Raw PDF bytes or bytearray.
        page_indices: Optional list of 0-based page indices to inspect (defaults to all pages).
        dpi: Rasterization DPI for fast RAM inspection (default 36).
        saturation_threshold: Delta threshold between max(r,g,b) and min(r,g,b) (default 15).
        min_color_pixels: Pixel threshold to classify page as color (default 8).

    Returns:
        Dictionary containing:
            total_selected_pages: Total count of inspected pages.
            color_pages: Count of color pages.
            bw_pages: Count of black & white (monochrome) pages.
            page_is_color: List of booleans indicating color status per target page.
    """
    if isinstance(pdf_data, (bytearray, memoryview)):
        raw_bytes = bytes(pdf_data)
    elif isinstance(pdf_data, bytes):
        raw_bytes = pdf_data
    else:
        raise TypeError(
            f"pdf_data must be bytes or bytearray, got {type(pdf_data).__name__}"
        )

    import pymupdf
    from PIL import Image

    doc = None
    try:
        try:
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
            total_doc_pages = len(doc)
            target_indices = (
                page_indices
                if page_indices is not None
                else list(range(total_doc_pages))
            )
        except (ValueError, TypeError, RuntimeError, OSError):
            target_count = len(page_indices) if page_indices is not None else 1
            return {
                "total_selected_pages": target_count,
                "color_pages": target_count,
                "bw_pages": 0,
                "page_is_color": [True] * target_count,
            }

        page_flags: list[bool] = []
        for idx in target_indices:
            if idx < 0 or idx >= total_doc_pages:
                continue
            try:
                page = doc[idx]
                pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                samples = img.tobytes()
                page_flags.append(
                    _has_color_pixels(
                        samples,
                        saturation_threshold=saturation_threshold,
                        min_color_pixels=min_color_pixels,
                        allow_zero_match=True,
                    )
                )
            except (ValueError, TypeError, RuntimeError, OSError):
                page_flags.append(True)

        color_count = sum(1 for f in page_flags if f)
        bw_count = len(page_flags) - color_count
        return {
            "total_selected_pages": len(page_flags),
            "color_pages": color_count,
            "bw_pages": bw_count,
            "page_is_color": page_flags,
        }
    except (ValueError, TypeError, RuntimeError, OSError):
        fallback_len = (
            len(page_indices)
            if page_indices is not None
            else (len(doc) if doc is not None else 1)
        )
        return {
            "total_selected_pages": fallback_len,
            "color_pages": fallback_len,
            "bw_pages": 0,
            "page_is_color": [True] * fallback_len,
        }
    finally:
        if doc is not None:
            with contextlib.suppress(Exception):
                doc.close()
