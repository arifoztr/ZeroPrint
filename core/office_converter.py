"""
ZeroPrint In-Memory Headless Office (.docx / .pptx) to Flattened PDF Converter.

Guarantees Zero-Trace (G-S5) and Anti-Malware compliance by parsing Office Open XML
archives strictly in volatile RAM (io.BytesIO), rejecting XXE / XML entity bombs,
and rendering paragraphs, headings, tables, and slides onto flattened bitmap pages
exported as clean, macro-free multi-page PDF bytes.
"""

from __future__ import annotations

import contextlib
import io
import math
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Final

from PIL import Image, ImageDraw, ImageFont

# A4 dimensions at 150 DPI
A4_PORTRAIT_WIDTH: Final[int] = 1240
A4_PORTRAIT_HEIGHT: Final[int] = 1754
A4_LANDSCAPE_WIDTH: Final[int] = 1754
A4_LANDSCAPE_HEIGHT: Final[int] = 1240
DEFAULT_DPI: Final[float] = 150.0

# Maximum uncompressed archive size in RAM to prevent ZIP bombs (64 MB)
MAX_UNCOMPRESSED_BYTES: Final[int] = 64 * 1024 * 1024
MAX_OFFICE_PAGES: Final[int] = 50
MAX_TXT_BYTES: Final[int] = 5 * 1024 * 1024

# A4 dimensions in PDF points (72 pt/inch) for vector PDF rendering
PDF_A4_PORTRAIT_WIDTH: Final[float] = 595.0
PDF_A4_PORTRAIT_HEIGHT: Final[float] = 842.0
PDF_A4_LANDSCAPE_WIDTH: Final[float] = 842.0
PDF_A4_LANDSCAPE_HEIGHT: Final[float] = 595.0

_CELL_REF_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]+)(\d+)$")
_SHEET_XML_RE: Final[re.Pattern[str]] = re.compile(
    r"^xl/worksheets/sheet(\d+)\.xml$",
    re.IGNORECASE,
)

# Dangerous XML declarations (XXE / Billion Laughs entity expansion)
_XXE_PATTERN: Final[re.Pattern[bytes]] = re.compile(
    rb"<!\s*(?:DOCTYPE|ENTITY|ELEMENT|ATTLIST)\b",
    re.IGNORECASE,
)

_EXTERNAL_RELS_PATTERN: Final[re.Pattern[bytes]] = re.compile(
    rb'TargetMode\s*=\s*["\']External["\']',
    re.IGNORECASE,
)

_ALLOWED_EXTERNAL_REL_TYPES: Final[frozenset[str]] = frozenset(
    {
        "http://schemas.openxmlformats.org/officedocument/2006/relationships/hyperlink",
        "http://purl.oclc.org/ooxml/officeDocument/relationships/hyperlink",
    }
)

_SLIDE_NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^ppt/slides/slide(\d+)\.xml$",
    re.IGNORECASE,
)


class OfficeConversionError(ValueError):
    """Raised when an Office (.docx / .pptx) document is malformed, unsafe, or cannot be converted."""


def _local_name(tag: str) -> str:
    """Strip XML namespace URI from an ElementTree tag name."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _safe_parse_xml(xml_bytes: bytes, source_name: str = "xml") -> ET.Element:
    """
    Validate raw XML bytes against XXE/DOCTYPE/ENTITY declarations and parse in memory.

    Raises:
        OfficeConversionError: If XML contains prohibited declarations or is malformed.
    """
    if not xml_bytes or not xml_bytes.strip():
        raise OfficeConversionError(f"Empty XML stream in '{source_name}'.")

    if _XXE_PATTERN.search(xml_bytes):
        raise OfficeConversionError(
            f"Security violation: XML DOCTYPE/ENTITY declaration (XXE) prohibited in '{source_name}'."
        )

    try:
        return ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        if "unbound prefix" in str(exc).lower():
            # Fallback for minimal/synthetic OpenXML snippets without xmlns declarations
            cleaned = re.sub(rb"<(/?)[a-zA-Z0-9_-]+:", rb"<\1", xml_bytes)
            cleaned = re.sub(
                rb"(\s)[a-zA-Z0-9_-]+:([a-zA-Z0-9_-]+\s*=)", rb"\1\2", cleaned
            )
            try:
                return ET.fromstring(cleaned)
            except ET.ParseError as inner_exc:
                raise OfficeConversionError(
                    f"Malformed XML structure in '{source_name}': {inner_exc}"
                ) from inner_exc
        raise OfficeConversionError(
            f"Malformed XML structure in '{source_name}': {exc}"
        ) from exc


def _load_font(
    size: int, bold: bool = False
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a Unicode-capable TrueType font with fallback to Pillow's default font."""
    candidates = (
        ("arialbd.ttf", "segoeuib.ttf", "calibrib.ttf", "DejaVuSans-Bold.ttf")
        if bold
        else ("arial.ttf", "segoeui.ttf", "calibri.ttf", "DejaVuSans.ttf")
    )
    for font_name in candidates:
        try:
            return ImageFont.truetype(font_name, size=size)
        except (OSError, ValueError):
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover
        return ImageFont.load_default()


def _measure_text_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> float:
    """Measure pixel width of a single line of text."""
    if not text:
        return 0.0
    try:
        return float(draw.textlength(text, font=font))
    except (AttributeError, TypeError, ValueError):  # pragma: no cover
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    """Wrap text into lines that fit within `max_width` pixels."""
    if not text:
        return [""]

    wrapped_lines: list[str] = []
    for raw_line in text.splitlines() or [""]:
        stripped_line = raw_line.rstrip()
        if not stripped_line:
            wrapped_lines.append("")
            continue

        words = stripped_line.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if _measure_text_width(draw, candidate, font) <= max_width:
                current = candidate
            else:
                if current:
                    wrapped_lines.append(current)
                    current = ""

                # If a single word is wider than max_width, break it character by character
                if _measure_text_width(draw, word, font) <= max_width:
                    current = word
                else:
                    chunk = ""
                    for ch in word:
                        if _measure_text_width(draw, chunk + ch, font) <= max_width:
                            chunk += ch
                        else:
                            if chunk:
                                wrapped_lines.append(chunk)
                            chunk = ch
                    current = chunk

        if current:
            wrapped_lines.append(current)

    return wrapped_lines if wrapped_lines else [""]


def _normalize_xml_bytes(raw_xml: bytes) -> bytes:
    """Normalize UTF-16 encoded XML/rels bytes to UTF-8 for pattern scanning."""
    if raw_xml.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw_xml.decode("utf-16").encode("utf-8", errors="ignore")
        except UnicodeDecodeError:
            pass
    if b"\x00" in raw_xml:
        for enc in ("utf-16-le", "utf-16-be", "utf-16"):
            try:
                decoded = raw_xml.decode(enc)
                if "<" in decoded:
                    return decoded.encode("utf-8", errors="ignore")
            except UnicodeDecodeError:
                continue
        return raw_xml.replace(b"\x00", b"")
    return raw_xml


def _validate_rels_external_targets(norm_xml: bytes, source_name: str) -> None:
    """
    Allow harmless external hyperlink relationships while rejecting all other
    external relationship targets (templates, OLE objects, external media, file/SMB paths).
    """
    if not _EXTERNAL_RELS_PATTERN.search(norm_xml):
        return

    root = _safe_parse_xml(norm_xml, source_name=source_name)
    for elem in root.iter():
        if _local_name(elem.tag).lower() != "relationship":
            continue
        attrs_ci = {k.lower(): v for k, v in elem.attrib.items()}
        if attrs_ci.get("targetmode", "").strip().lower() != "external":
            continue
        rel_type = attrs_ci.get("type", "").strip().lower()
        target = attrs_ci.get("target", "").strip()
        if rel_type not in _ALLOWED_EXTERNAL_REL_TYPES or target.lower().startswith(
            ("file:", "smb:", "\\\\")
        ):
            raise OfficeConversionError(
                "Security violation: External relationship target detected."
            )


def _inspect_zip_security(zf: zipfile.ZipFile) -> None:
    """
    Scan all ZIP archive entries by actual decompressed stream size, XXE declarations
    (including UTF-16), and external relationship targets.
    """
    actual_total_uncompressed = 0
    chunk_size = 65536
    for info in zf.infolist():
        lower_name = info.filename.lower()
        is_xml_or_rels = lower_name.endswith((".xml", ".rels"))
        chunks: list[bytes] = []

        with zf.open(info) as member:
            while True:
                chunk = member.read(chunk_size)
                if not chunk:
                    break
                actual_total_uncompressed += len(chunk)
                if actual_total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                    raise OfficeConversionError(
                        f"Archive uncompressed size exceeds safety limit ({MAX_UNCOMPRESSED_BYTES} bytes)."
                    )
                if is_xml_or_rels:
                    chunks.append(chunk)

        if is_xml_or_rels:
            norm_xml = _normalize_xml_bytes(b"".join(chunks))
            if _XXE_PATTERN.search(norm_xml):
                raise OfficeConversionError(
                    f"Security violation: XML DOCTYPE/ENTITY declaration (XXE) detected in '{info.filename}'."
                )
            if lower_name.endswith(".rels"):
                _validate_rels_external_targets(norm_xml, source_name=info.filename)


def _extract_docx_paragraph(
    p_elem: ET.Element,
) -> tuple[str, bool, int, bool, bool, list[str]]:
    """
    Extract text, styling (is_bold, font_size), page_break_before, page_break_after,
    and embedded relationship IDs from a WordprocessingML <w:p> element.
    """
    is_heading = False
    is_bold = False
    font_size = 24
    page_break_before = False
    page_break_after = False
    embed_rids: list[str] = []

    # Check paragraph properties <w:pPr>
    for child in p_elem:
        cname = _local_name(child.tag)
        if cname == "pPr":
            for prop in child:
                pname = _local_name(prop.tag)
                if pname == "pStyle":
                    for attr_k, attr_v in prop.attrib.items():
                        if _local_name(attr_k) == "val":
                            val_low = attr_v.lower()
                            if "heading1" in val_low or val_low in ("title", "baslik1"):
                                is_heading = True
                                is_bold = True
                                font_size = 34
                            elif "heading2" in val_low or val_low == "subtitle":
                                is_heading = True
                                is_bold = True
                                font_size = 29
                            elif "heading" in val_low or "baslik" in val_low:
                                is_heading = True
                                is_bold = True
                                font_size = 26
                elif pname == "pageBreakBefore":
                    page_break_before = True

    parts: list[str] = []
    for elem in p_elem.iter():
        ename = _local_name(elem.tag)
        if ename == "t" and elem.text:
            parts.append(elem.text)
        elif ename == "tab":
            parts.append("    ")
        elif ename == "br":
            br_type = ""
            for attr_k, attr_v in elem.attrib.items():
                if _local_name(attr_k) == "type":
                    br_type = attr_v.lower()
            if br_type == "page":
                page_break_after = True
            else:
                parts.append("\n")
        elif ename == "b":
            b_val = None
            for attr_k, attr_v in elem.attrib.items():
                if _local_name(attr_k) == "val":
                    b_val = attr_v.strip().lower()
                    break
            if b_val not in ("0", "false"):
                is_bold = True
        elif ename == "blip":
            for attr_k, attr_v in elem.attrib.items():
                if _local_name(attr_k) == "embed" and attr_v:
                    embed_rids.append(attr_v)

    text = "".join(parts)
    if is_heading and not is_bold:
        is_bold = True
    return (
        text,
        is_bold,
        font_size,
        page_break_before,
        page_break_after,
        embed_rids,
    )


def _extract_docx_table(tbl_elem: ET.Element) -> list[list[str]]:
    """Extract a 2D list of cell text strings from a WordprocessingML <w:tbl> element."""
    rows: list[list[str]] = []
    for child in tbl_elem:
        if _local_name(child.tag) == "tr":
            row_cells: list[str] = []
            for tc in child:
                if _local_name(tc.tag) == "tc":
                    cell_paragraphs: list[str] = []
                    for sub in tc:
                        if _local_name(sub.tag) == "p":
                            p_text, _, _, _, _, _ = _extract_docx_paragraph(sub)
                            if p_text.strip():
                                cell_paragraphs.append(p_text.strip())
                    if not cell_paragraphs:
                        # Fallback: collect any <w:t> directly inside <w:tc>
                        direct_texts = [
                            e.text
                            for e in tc.iter()
                            if _local_name(e.tag) == "t" and e.text
                        ]
                        if direct_texts:
                            cell_paragraphs.append("".join(direct_texts).strip())
                    row_cells.append("\n".join(cell_paragraphs))
            if row_cells:
                rows.append(row_cells)
    return rows


def _normalize_member_path(path: str) -> str:
    """Normalize a ZIP archive member path (lowercase, forward slashes, no leading slash)."""
    cleaned = path.replace("\\", "/").lstrip("/")
    return posixpath.normpath(cleaned).lower() if cleaned else ""


def _build_archive_member_map(zf: zipfile.ZipFile) -> dict[str, str]:
    """Map normalized lowercase ZIP paths to their actual member names in the archive."""
    member_map: dict[str, str] = {}
    for name in zf.namelist():
        norm = _normalize_member_path(name)
        if norm and norm not in member_map:
            member_map[norm] = name
    return member_map


def _parse_rels_map(
    zf: zipfile.ZipFile,
    rels_path: str,
    base_dir: str,
    member_map: dict[str, str] | None = None,
) -> dict[str, str]:
    """Parse an OpenXML .rels file and map Relationship Id -> normalized archive member path."""
    if member_map is None:
        member_map = _build_archive_member_map(zf)
    norm_rels = _normalize_member_path(rels_path)
    actual_rels = member_map.get(norm_rels)
    if not actual_rels:
        return {}
    try:
        root = _safe_parse_xml(zf.read(actual_rels), source_name=actual_rels)
    except OfficeConversionError:
        raise
    except (KeyError, zipfile.BadZipFile, OSError):
        return {}

    rel_map: dict[str, str] = {}
    for elem in root.iter():
        if _local_name(elem.tag) == "Relationship":
            rid = elem.attrib.get("Id", "")
            target = elem.attrib.get("Target", "")
            if (
                rid
                and target
                and not target.startswith(("http://", "https://", "mailto:"))
            ):
                clean_target = target.replace("\\", "/")
                if clean_target.startswith("/"):
                    normalized = _normalize_member_path(clean_target)
                else:
                    normalized = _normalize_member_path(
                        posixpath.join(base_dir, clean_target)
                    )
                rel_map[rid] = normalized
    return rel_map


def _images_to_pdf_bytes(pages: list[Image.Image]) -> bytes:
    """Save a non-empty list of PIL Images as a multi-page flattened PDF in RAM."""
    if not pages:
        pages = [
            Image.new(
                "RGB", (A4_PORTRAIT_WIDTH, A4_PORTRAIT_HEIGHT), color=(255, 255, 255)
            )
        ]

    rgb_pages = [p.convert("RGB") if p.mode != "RGB" else p for p in pages]
    out_buf = io.BytesIO()
    rgb_pages[0].save(
        out_buf,
        format="PDF",
        resolution=DEFAULT_DPI,
        save_all=True,
        append_images=rgb_pages[1:],
    )
    return out_buf.getvalue()


def _convert_docx_to_pdf(zf: zipfile.ZipFile) -> bytes:
    """Render Word (.docx) paragraphs, headings, tables, and embedded images into flattened A4 PDF bytes."""
    member_map = _build_archive_member_map(zf)
    doc_member = member_map.get("word/document.xml")
    if not doc_member:
        raise OfficeConversionError(
            "Invalid DOCX container: missing 'word/document.xml'."
        )

    root = _safe_parse_xml(zf.read(doc_member), source_name=doc_member)
    rels_map = _parse_rels_map(
        zf, "word/_rels/document.xml.rels", "word", member_map=member_map
    )

    body = None
    for child in root:
        if _local_name(child.tag) == "body":
            body = child
            break
    if body is None:
        body = root

    margin_x = 90
    margin_top = 90
    margin_bottom = 90
    usable_width = A4_PORTRAIT_WIDTH - (2 * margin_x)
    max_y = A4_PORTRAIT_HEIGHT - margin_bottom

    pages: list[Image.Image] = []
    current_page = Image.new(
        "RGB", (A4_PORTRAIT_WIDTH, A4_PORTRAIT_HEIGHT), color=(255, 255, 255)
    )
    draw = ImageDraw.Draw(current_page)
    pages.append(current_page)
    cursor_y = margin_top

    def start_new_page() -> None:
        nonlocal current_page, draw, cursor_y
        if len(pages) >= MAX_OFFICE_PAGES:
            raise OfficeConversionError(
                f"Document exceeds maximum allowed page limit ({MAX_OFFICE_PAGES})."
            )
        current_page = Image.new(
            "RGB", (A4_PORTRAIT_WIDTH, A4_PORTRAIT_HEIGHT), color=(255, 255, 255)
        )
        draw = ImageDraw.Draw(current_page)
        pages.append(current_page)
        cursor_y = margin_top

    pending_page_break = False

    for elem in body:
        ename = _local_name(elem.tag)

        if ename == "p":
            (
                text,
                is_bold,
                font_size,
                page_break_before,
                page_break_after,
                embed_rids,
            ) = _extract_docx_paragraph(elem)
            if (pending_page_break or page_break_before) and cursor_y > margin_top:
                start_new_page()
            pending_page_break = False

            font = _load_font(size=font_size, bold=is_bold)
            line_height = int(font_size * 1.45)

            if text.strip():
                wrapped = _wrap_text(draw, text, font, usable_width)
                for line in wrapped:
                    if cursor_y + line_height > max_y:
                        start_new_page()
                    draw.text((margin_x, cursor_y), line, fill=(20, 20, 20), font=font)
                    cursor_y += line_height
                cursor_y += int(font_size * 0.45)
            else:
                # Empty paragraph spacing
                cursor_y += int(font_size * 0.6)
                if cursor_y > max_y:
                    start_new_page()

            # Render any embedded images referenced in this paragraph
            for rid in embed_rids:
                media_norm = rels_map.get(rid)
                actual_media = member_map.get(media_norm) if media_norm else None
                if actual_media:
                    with (
                        contextlib.suppress(
                            OSError,
                            ValueError,
                            SyntaxError,
                            EOFError,
                            RuntimeError,
                            zipfile.BadZipFile,
                        ),
                        Image.open(io.BytesIO(zf.read(actual_media))) as emb_img,
                    ):
                        emb_rgb = emb_img.convert("RGB")
                        emb_rgb.thumbnail((usable_width, 500))
                        _img_w, img_h = emb_rgb.size
                        if cursor_y + img_h > max_y and cursor_y > margin_top:
                            start_new_page()
                        current_page.paste(emb_rgb, (margin_x, cursor_y))
                        cursor_y += img_h + 16

            if page_break_after:
                pending_page_break = True

        elif ename == "tbl":
            if pending_page_break and cursor_y > margin_top:
                start_new_page()
            pending_page_break = False
            rows = _extract_docx_table(elem)
            if not rows:
                continue

            num_cols = max(len(r) for r in rows)
            if num_cols <= 0:
                continue

            col_width = max(80, usable_width // num_cols)
            cell_font = _load_font(size=20, bold=False)
            header_font = _load_font(size=20, bold=True)
            cell_line_h = 28
            cell_pad = 10

            for r_idx, row in enumerate(rows):
                font_to_use = header_font if r_idx == 0 else cell_font
                wrapped_cells: list[list[str]] = []
                max_lines = 1
                for c_idx in range(num_cols):
                    cell_val = row[c_idx] if c_idx < len(row) else ""
                    lines = _wrap_text(
                        draw, cell_val, font_to_use, max(40, col_width - 2 * cell_pad)
                    )
                    wrapped_cells.append(lines)
                    max_lines = max(max_lines, len(lines))

                row_height = max_lines * cell_line_h + (2 * cell_pad)
                if cursor_y + row_height > max_y and cursor_y > margin_top:
                    start_new_page()

                for c_idx in range(num_cols):
                    x0 = margin_x + c_idx * col_width
                    y0 = cursor_y
                    x1 = x0 + col_width
                    y1 = y0 + row_height
                    bg_color = (242, 245, 250) if r_idx == 0 else (255, 255, 255)
                    draw.rectangle(
                        [x0, y0, x1, y1],
                        fill=bg_color,
                        outline=(100, 110, 125),
                        width=2,
                    )
                    for l_idx, line_str in enumerate(wrapped_cells[c_idx]):
                        draw.text(
                            (x0 + cell_pad, y0 + cell_pad + l_idx * cell_line_h),
                            line_str,
                            fill=(15, 15, 15),
                            font=font_to_use,
                        )
                cursor_y += row_height

            cursor_y += 20

    return _images_to_pdf_bytes(pages)


def _extract_slide_paragraphs(
    slide_root: ET.Element,
) -> tuple[list[str], list[list[list[str]]], list[str]]:
    """
    Extract paragraphs, tables, and embedded image relationship IDs from a PresentationML slide XML.
    """
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []
    embed_rids: list[str] = []

    for elem in slide_root.iter():
        ename = _local_name(elem.tag)
        if ename == "p":
            texts = [
                sub.text
                for sub in elem.iter()
                if _local_name(sub.tag) == "t" and sub.text
            ]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
        elif ename == "tbl":
            tbl_rows: list[list[str]] = []
            for tr in elem:
                if _local_name(tr.tag) == "tr":
                    row_cells: list[str] = []
                    for tc in tr:
                        if _local_name(tc.tag) == "tc":
                            tc_texts = [
                                t.text
                                for t in tc.iter()
                                if _local_name(t.tag) == "t" and t.text
                            ]
                            row_cells.append(" ".join(tc_texts).strip())
                    if row_cells:
                        tbl_rows.append(row_cells)
            if tbl_rows:
                tables.append(tbl_rows)
        elif ename == "blip":
            for attr_k, attr_v in elem.attrib.items():
                if _local_name(attr_k) == "embed" and attr_v:
                    embed_rids.append(attr_v)

    return paragraphs, tables, embed_rids


def _convert_pptx_to_pdf(zf: zipfile.ZipFile) -> bytes:
    """Render PowerPoint (.pptx) slides (1 slide = 1 flattened PDF page) in RAM."""
    namelist = zf.namelist()
    member_map = _build_archive_member_map(zf)
    pres_member = member_map.get("ppt/presentation.xml")
    if not pres_member:
        raise OfficeConversionError(
            "Invalid PPTX container: missing 'ppt/presentation.xml'."
        )

    # Validate presentation.xml structure & XXE safety
    _safe_parse_xml(zf.read(pres_member), source_name=pres_member)

    # Find all slide XMLs in natural numeric order
    slide_items: list[tuple[int, str]] = []
    for member in namelist:
        normalized = member.replace("\\", "/").lstrip("/")
        m = _SLIDE_NAME_RE.match(normalized)
        if m:
            slide_items.append((int(m.group(1)), member))

    slide_items.sort(key=lambda item: item[0])

    # Collect all media files in ppt/media/* for fallback image rendering
    media_files = sorted(
        m
        for m in namelist
        if m.replace("\\", "/").lstrip("/").lower().startswith("ppt/media/")
        and not m.replace("\\", "/").endswith("/")
    )

    if not slide_items:
        # Even if a PPTX has 0 slide XML files, produce 1 valid blank slide page
        blank_slide = Image.new(
            "RGB", (A4_LANDSCAPE_WIDTH, A4_LANDSCAPE_HEIGHT), color=(255, 255, 255)
        )
        return _images_to_pdf_bytes([blank_slide])

    if len(slide_items) > MAX_OFFICE_PAGES:
        raise OfficeConversionError(
            f"Document exceeds maximum allowed page limit ({MAX_OFFICE_PAGES})."
        )

    title_font = _load_font(size=38, bold=True)
    body_font = _load_font(size=26, bold=False)
    table_font = _load_font(size=20, bold=False)

    slide_pages: list[Image.Image] = []
    margin_x = 100
    margin_y = 90
    usable_w = A4_LANDSCAPE_WIDTH - (2 * margin_x)

    for slide_idx, (_, slide_path) in enumerate(slide_items):
        slide_img = Image.new(
            "RGB", (A4_LANDSCAPE_WIDTH, A4_LANDSCAPE_HEIGHT), color=(255, 255, 255)
        )
        draw = ImageDraw.Draw(slide_img)

        # Draw subtle slide border and slide number footer
        draw.rectangle(
            [30, 30, A4_LANDSCAPE_WIDTH - 30, A4_LANDSCAPE_HEIGHT - 30],
            outline=(210, 215, 225),
            width=2,
        )

        try:
            slide_root = _safe_parse_xml(zf.read(slide_path), source_name=slide_path)
            paragraphs, tables, embed_rids = _extract_slide_paragraphs(slide_root)
        except OfficeConversionError as exc:
            if "security violation" in str(exc).lower() or "xxe" in str(exc).lower():
                raise
            paragraphs, tables, embed_rids = [], [], []
        except (KeyError, zipfile.BadZipFile, OSError, ValueError):
            paragraphs, tables, embed_rids = [], [], []

        cursor_y = margin_y

        with contextlib.suppress(AttributeError, TypeError, ValueError, OSError):
            if paragraphs:
                # Render first paragraph as slide title
                title_lines = _wrap_text(draw, paragraphs[0], title_font, usable_w)
                for tline in title_lines:
                    draw.text(
                        (margin_x, cursor_y), tline, fill=(15, 23, 42), font=title_font
                    )
                    cursor_y += 52
                draw.line(
                    [
                        (margin_x, cursor_y + 6),
                        (A4_LANDSCAPE_WIDTH - margin_x, cursor_y + 6),
                    ],
                    fill=(180, 190, 210),
                    width=2,
                )
                cursor_y += 30

                # Render remaining paragraphs as slide body lines
                for body_p in paragraphs[1:]:
                    wrapped_body = _wrap_text(draw, f"• {body_p}", body_font, usable_w)
                    for bline in wrapped_body:
                        if cursor_y + 38 > A4_LANDSCAPE_HEIGHT - 80:
                            break
                        draw.text(
                            (margin_x, cursor_y),
                            bline,
                            fill=(30, 41, 59),
                            font=body_font,
                        )
                        cursor_y += 38
                    cursor_y += 12

            # Render any slide tables
            for tbl in tables:
                if not tbl:
                    continue
                num_cols = max(len(r) for r in tbl)
                if num_cols <= 0:
                    continue
                col_w = max(80, usable_w // num_cols)
                row_h = 40
                for row in tbl:
                    if cursor_y + row_h > A4_LANDSCAPE_HEIGHT - 80:
                        break
                    for c_idx in range(num_cols):
                        val = row[c_idx] if c_idx < len(row) else ""
                        x0 = margin_x + c_idx * col_w
                        draw.rectangle(
                            [x0, cursor_y, x0 + col_w, cursor_y + row_h],
                            outline=(120, 130, 145),
                            width=1,
                        )
                        draw.text(
                            (x0 + 8, cursor_y + 8),
                            val[:40],
                            fill=(20, 20, 20),
                            font=table_font,
                        )
                    cursor_y += row_h
                cursor_y += 16

        # Resolve embedded images for this slide
        slide_filename = posixpath.basename(slide_path.replace("\\", "/"))
        rels_path = f"ppt/slides/_rels/{slide_filename}.rels"
        rels_map = _parse_rels_map(zf, rels_path, "ppt/slides", member_map=member_map)

        candidate_media: list[str] = []
        for rid in embed_rids:
            target_norm = rels_map.get(rid)
            actual_media = member_map.get(target_norm) if target_norm else None
            if actual_media:
                candidate_media.append(actual_media)

        # If slide had blip or if no rels existed but media_files has a matching index
        if not candidate_media and embed_rids and slide_idx < len(media_files):
            candidate_media.append(media_files[slide_idx])

        for mpath in candidate_media:
            with (
                contextlib.suppress(
                    OSError,
                    ValueError,
                    SyntaxError,
                    EOFError,
                    RuntimeError,
                    zipfile.BadZipFile,
                ),
                Image.open(io.BytesIO(zf.read(mpath))) as m_img,
            ):
                m_rgb = m_img.convert("RGB")
                avail_h = max(120, (A4_LANDSCAPE_HEIGHT - 90) - cursor_y)
                m_rgb.thumbnail((usable_w, avail_h))
                _mw, mh = m_rgb.size
                if cursor_y + mh <= A4_LANDSCAPE_HEIGHT - 50:
                    slide_img.paste(m_rgb, (margin_x, cursor_y))
                    cursor_y += mh + 15

        slide_pages.append(slide_img)

    return _images_to_pdf_bytes(slide_pages)


def render_pdf_pages_to_images(
    pdf_data: bytes | bytearray, dpi: int = 150
) -> list[Image.Image]:
    """
    Rasterize in-memory PDF bytes into a list of PIL RGB Images without touching disk.
    """
    if not pdf_data:
        raise OfficeConversionError("PDF data is empty.")

    raw_bytes = (
        bytes(pdf_data) if isinstance(pdf_data, (bytearray, memoryview)) else pdf_data
    )
    try:
        import pymupdf

        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        try:
            images: list[Image.Image] = []
            for page in doc:
                pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                images.append(img)
            return images
        finally:
            doc.close()
    except Exception as exc:
        raise OfficeConversionError(f"Failed to rasterize PDF in RAM: {exc}") from exc


_PDF_FONT_PATH_CACHE: dict[tuple[bool, bool], str | None] = {}


def _resolve_pdf_font_path(bold: bool = False, monospace: bool = False) -> str | None:
    """Resolve a Turkish-capable TrueType font file path on disk (cached)."""
    cache_key = (bold, monospace)
    if cache_key in _PDF_FONT_PATH_CACHE:
        return _PDF_FONT_PATH_CACHE[cache_key]

    if monospace:
        candidates = (
            ("consolab.ttf", "courbd.ttf", "DejaVuSansMono-Bold.ttf", "arialbd.ttf")
            if bold
            else ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf", "arial.ttf")
        )
    else:
        candidates = (
            ("arialbd.ttf", "segoeuib.ttf", "calibrib.ttf", "DejaVuSans-Bold.ttf")
            if bold
            else ("arial.ttf", "segoeui.ttf", "calibri.ttf", "DejaVuSans.ttf")
        )

    windir = os.environ.get("WINDIR", r"C:\Windows")
    search_dirs = (
        os.path.join(windir, "Fonts"),
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/truetype/liberation",
        "/usr/share/fonts/TTF",
    )

    resolved: str | None = None
    for font_name in candidates:
        try:
            pil_font = ImageFont.truetype(font_name, size=12)
            pil_path = getattr(pil_font, "path", None)
            if isinstance(pil_path, str) and os.path.isfile(pil_path):
                resolved = pil_path
                break
        except (OSError, ValueError):
            pass
        for font_dir in search_dirs:
            candidate_path = os.path.join(font_dir, font_name)
            if os.path.isfile(candidate_path):
                resolved = candidate_path
                break
        if resolved is not None:
            break

    _PDF_FONT_PATH_CACHE[cache_key] = resolved
    return resolved


def _load_pdf_font(bold: bool = False, monospace: bool = False) -> object:
    """Load a PyMuPDF Font instance supporting Turkish Unicode glyphs."""
    import pymupdf

    font_path = _resolve_pdf_font_path(bold=bold, monospace=monospace)
    if font_path:
        with contextlib.suppress(RuntimeError, ValueError, OSError):
            return pymupdf.Font(fontfile=font_path)
    return pymupdf.Font("cour" if monospace else ("hebo" if bold else "helv"))


def _pdf_text_width(text: str, font: object, fontsize: float) -> float:
    """Measure string width in PDF points using a PyMuPDF Font."""
    if not text:
        return 0.0
    return float(font.text_length(text, fontsize=fontsize))  # type: ignore[attr-defined]


def _wrap_pdf_text(
    text: str,
    font: object,
    fontsize: float,
    max_width: float,
) -> list[str]:
    """Wrap text into lines fitting within `max_width` PDF points without clipping."""
    if text == "":
        return [""]
    safe_width = max(12.0, float(max_width))
    wrapped: list[str] = []

    for raw_line in text.split("\n"):
        if raw_line == "":
            wrapped.append("")
            continue
        if _pdf_text_width(raw_line, font, fontsize) <= safe_width:
            wrapped.append(raw_line)
            continue

        words = raw_line.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if _pdf_text_width(candidate, font, fontsize) <= safe_width:
                current = candidate
                continue

            if current:
                wrapped.append(current)
                current = ""

            if _pdf_text_width(word, font, fontsize) <= safe_width:
                current = word
            else:
                chunk = ""
                for ch in word:
                    if _pdf_text_width(chunk + ch, font, fontsize) <= safe_width:
                        chunk += ch
                    else:
                        if chunk:
                            wrapped.append(chunk)
                        chunk = ch
                current = chunk

        wrapped.append(current)

    return wrapped or [""]


def _decode_txt_bytes(raw_bytes: bytes) -> str:
    """Decode plain-text bytes safely in RAM (UTF-8-SIG, UTF-16 BOM, or Turkish CP1254)."""
    if not raw_bytes:
        raise OfficeConversionError("Metin dosyası boş.")
    if len(raw_bytes) > MAX_TXT_BYTES:
        raise OfficeConversionError(
            "Metin dosyası izin verilen 5 MB boyut sınırını aşıyor."
        )

    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw_bytes.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise OfficeConversionError("Geçersiz UTF-16 metin kodlaması.") from exc
    else:
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            if b"\x00" in raw_bytes:
                raise OfficeConversionError(
                    "Metin dosyasında geçersiz NULL bayt tespit edildi."
                )
            try:
                text = raw_bytes.decode("cp1254")
            except UnicodeDecodeError as exc:
                raise OfficeConversionError(
                    "Metin dosyası desteklenen bir karakter kodlamasıyla çözülemedi."
                ) from exc

    if not text:
        raise OfficeConversionError("Metin dosyası boş.")

    for ch in text:
        code = ord(ch)
        if (code < 32 and ch not in ("\t", "\n", "\r", "\x0c")) or code == 0x7F:
            raise OfficeConversionError(
                "Metin dosyasında geçersiz ikili kontrol karakteri tespit edildi."
            )

    return text


def convert_txt_to_pdf(data: bytes | bytearray) -> bytes:
    """
    Convert an in-memory plain text (.txt) payload into clean A4 Portrait PDF bytes.

    Supports UTF-8 (with/without BOM), UTF-16 BOM, and Turkish Windows CP1254.
    Enforces MAX_TXT_BYTES (5 MB) and MAX_OFFICE_PAGES (50).
    """
    if isinstance(data, (bytearray, memoryview)):
        raw_bytes = bytes(data)
    elif isinstance(data, bytes):
        raw_bytes = data
    else:
        raise OfficeConversionError(
            f"Text payload must be bytes or bytearray, got {type(data).__name__}."
        )

    import pymupdf

    decoded = _decode_txt_bytes(raw_bytes)
    normalized = decoded.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")

    margin = 42.0
    usable_width = PDF_A4_PORTRAIT_WIDTH - (2.0 * margin)
    fontsize = 10.0
    line_height = 14.0
    footer_fontsize = 8.5
    max_baseline_y = PDF_A4_PORTRAIT_HEIGHT - margin

    body_font = _load_pdf_font(bold=False, monospace=True)
    footer_font = _load_pdf_font(bold=False, monospace=False)

    sections = normalized.split("\x0c")
    if len(sections) > 1 and sections[-1] == "":
        sections = sections[:-1]

    pages_lines: list[list[str]] = []
    for section in sections:
        section_lines = _wrap_pdf_text(section, body_font, fontsize, usable_width)
        current_page: list[str] = []
        baseline_y = margin + fontsize
        for line in section_lines:
            if baseline_y > max_baseline_y and current_page:
                pages_lines.append(current_page)
                if len(pages_lines) >= MAX_OFFICE_PAGES:
                    raise OfficeConversionError(
                        f"Metin dosyası izin verilen maksimum sayfa sınırını ({MAX_OFFICE_PAGES}) aşıyor."
                    )
                current_page = []
                baseline_y = margin + fontsize
            current_page.append(line)
            baseline_y += line_height
        pages_lines.append(current_page)
        if len(pages_lines) > MAX_OFFICE_PAGES:
            raise OfficeConversionError(
                f"Metin dosyası izin verilen maksimum sayfa sınırını ({MAX_OFFICE_PAGES}) aşıyor."
            )

    if not pages_lines:
        pages_lines = [[""]]

    total_pages = len(pages_lines)
    doc = pymupdf.open()
    try:
        for page_idx, page_lines in enumerate(pages_lines):
            page = doc.new_page(
                width=PDF_A4_PORTRAIT_WIDTH,
                height=PDF_A4_PORTRAIT_HEIGHT,
            )
            tw = pymupdf.TextWriter(page.rect)
            baseline_y = margin + fontsize
            for line in page_lines:
                if line:
                    tw.append(
                        (margin, baseline_y), line, font=body_font, fontsize=fontsize
                    )
                baseline_y += line_height
            tw.write_text(page, color=(0.08, 0.09, 0.11))

            footer_text = f"Sayfa {page_idx + 1} / {total_pages}"
            footer_w = _pdf_text_width(footer_text, footer_font, footer_fontsize)
            ftw = pymupdf.TextWriter(page.rect)
            ftw.append(
                (
                    PDF_A4_PORTRAIT_WIDTH - margin - footer_w,
                    PDF_A4_PORTRAIT_HEIGHT - 20.0,
                ),
                footer_text,
                font=footer_font,
                fontsize=footer_fontsize,
            )
            ftw.write_text(page, color=(0.45, 0.48, 0.52))

        with contextlib.suppress(Exception):
            doc.subset_fonts()
        return bytes(doc.tobytes(deflate=True, ascii=True))
    finally:
        doc.close()


def _excel_col_to_index(col_letters: str) -> int:
    """Convert Excel column letters ('A' -> 0, 'Z' -> 25, 'AA' -> 26) to 0-based index."""
    idx = 0
    for ch in col_letters.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_cell_ref(ref: str) -> tuple[int, int] | None:
    """Parse an A1-style Excel cell reference into 0-based (row, col) indices."""
    if not ref:
        return None
    m = _CELL_REF_RE.match(ref.strip())
    if not m:
        return None
    col_idx = _excel_col_to_index(m.group(1))
    row_idx = max(0, int(m.group(2)) - 1)
    return row_idx, col_idx


def _format_excel_number(raw_val: str) -> str:
    """Format an Excel numeric string cleanly without IEEE-754 float tail artifacts."""
    text = raw_val.strip()
    if not text:
        return ""
    try:
        val = float(text)
    except ValueError:
        return text

    if not math.isfinite(val):
        return text
    if abs(val) < 1e-12:
        return "0"
    if abs(val - round(val)) < 1e-9 and abs(val) < 1e15:
        return str(round(val))
    if 0 < abs(val) < 1e-6 or abs(val) >= 1e15:
        return f"{val:.10g}"
    cleaned = float(f"{val:.12g}")
    if cleaned.is_integer() and abs(cleaned) < 1e15:
        return str(int(cleaned))
    return f"{cleaned:.12g}"


def _parse_shared_strings(zf: zipfile.ZipFile, member_map: dict[str, str]) -> list[str]:
    """Parse xl/sharedStrings.xml (<si><t> and rich <si><r><t>) in memory."""
    ss_member = member_map.get("xl/sharedstrings.xml")
    if not ss_member:
        return []
    root = _safe_parse_xml(zf.read(ss_member), source_name=ss_member)
    strings: list[str] = []
    for si in root:
        if _local_name(si.tag) != "si":
            continue
        parts: list[str] = []
        for child in si:
            cname = _local_name(child.tag)
            if cname == "t" and child.text:
                parts.append(child.text)
            elif cname == "r":
                for sub in child:
                    if _local_name(sub.tag) == "t" and sub.text:
                        parts.append(sub.text)
        strings.append("".join(parts))
    return strings


def _resolve_workbook_sheets(
    zf: zipfile.ZipFile, member_map: dict[str, str]
) -> list[tuple[str, str]]:
    """Return ordered list of (sheet_name, archive_member_name) for visible sheets."""
    wb_member = member_map.get("xl/workbook.xml")
    if not wb_member:
        raise OfficeConversionError("Geçersiz XLSX yapısı: 'xl/workbook.xml' eksik.")

    wb_root = _safe_parse_xml(zf.read(wb_member), source_name=wb_member)
    rels_map = _parse_rels_map(
        zf, "xl/_rels/workbook.xml.rels", "xl", member_map=member_map
    )

    all_sheets: list[tuple[str, str, str]] = []
    for idx, elem in enumerate(wb_root.iter(), start=1):
        if _local_name(elem.tag) != "sheet":
            continue
        name = (
            elem.attrib.get("name", f"Sayfa {len(all_sheets) + 1}").strip()
            or f"Sayfa {len(all_sheets) + 1}"
        )
        state = elem.attrib.get("state", "visible").strip().lower()
        rid = ""
        for attr_k, attr_v in elem.attrib.items():
            if _local_name(attr_k) == "id":
                rid = attr_v
                break

        target_norm = rels_map.get(rid, "")
        actual_member = member_map.get(target_norm) if target_norm else None
        if not actual_member and target_norm:
            stripped_rel = target_norm.removeprefix("xl/")
            actual_member = member_map.get(stripped_rel)
        if not actual_member:
            actual_member = member_map.get(
                f"xl/worksheets/sheet{len(all_sheets) + 1}.xml"
            )
        if not actual_member:
            actual_member = member_map.get(f"xl/worksheets/sheet{idx}.xml")

        if actual_member:
            all_sheets.append((name, state, actual_member))

    if not all_sheets:
        fallback_sheets: list[tuple[int, str, str]] = []
        for norm, actual in member_map.items():
            m = _SHEET_XML_RE.match(norm)
            if m:
                fallback_sheets.append((int(m.group(1)), f"Sayfa {m.group(1)}", actual))
        fallback_sheets.sort(key=lambda item: item[0])
        if not fallback_sheets:
            raise OfficeConversionError(
                "Geçersiz XLSX yapısı: çalışma sayfası bulunamadı."
            )
        return [(name, actual) for _, name, actual in fallback_sheets]

    visible = [
        (name, member)
        for name, state, member in all_sheets
        if state not in ("hidden", "veryhidden")
    ]
    if visible:
        return visible
    return [(name, member) for name, _state, member in all_sheets]


def _parse_worksheet(
    xml_bytes: bytes,
    source_name: str,
    shared_strings: list[str],
) -> tuple[dict[tuple[int, int], str], list[tuple[int, int, int, int]], int, int]:
    """
    Parse a worksheet XML into sparse cell text dict, merge regions, and trimmed dimensions.

    Returns:
        (cells_dict, merges_list, row_count, col_count)
    """
    root = _safe_parse_xml(xml_bytes, source_name=source_name)
    cells: dict[tuple[int, int], str] = {}
    merges: list[tuple[int, int, int, int]] = []

    next_row = 0
    for elem in root.iter():
        ename = _local_name(elem.tag)
        if ename == "row":
            raw_r = elem.attrib.get("r")
            if raw_r and raw_r.isdigit():
                row_idx = max(0, int(raw_r) - 1)
            else:
                row_idx = next_row
            next_row = row_idx + 1
            next_col = 0

            for cell in elem:
                if _local_name(cell.tag) != "c":
                    continue
                ref = cell.attrib.get("r", "")
                parsed_ref = _parse_cell_ref(ref)
                if parsed_ref is not None:
                    c_row, c_col = parsed_ref
                else:
                    c_row, c_col = row_idx, next_col
                next_col = c_col + 1

                cell_type = cell.attrib.get("t", "n").strip()
                v_text: str | None = None
                inline_parts: list[str] = []
                for sub in cell:
                    sname = _local_name(sub.tag)
                    if sname == "v" and sub.text is not None:
                        v_text = sub.text
                    elif sname == "is":
                        for t_node in sub.iter():
                            if _local_name(t_node.tag) == "t" and t_node.text:
                                inline_parts.append(t_node.text)

                value_str = ""
                if cell_type == "s":
                    if v_text is not None and v_text.strip().isdigit():
                        ss_idx = int(v_text.strip())
                        if 0 <= ss_idx < len(shared_strings):
                            value_str = shared_strings[ss_idx]
                elif cell_type == "inlineStr":
                    value_str = "".join(inline_parts)
                elif cell_type == "b":
                    if v_text is not None:
                        value_str = (
                            "DOĞRU"
                            if v_text.strip().lower() in ("1", "true")
                            else "YANLIŞ"
                        )
                elif cell_type in ("str", "e"):
                    value_str = v_text or ""
                else:
                    if v_text is not None:
                        value_str = _format_excel_number(v_text)

                if value_str != "":
                    cells[(c_row, c_col)] = value_str

        elif ename == "mergeCell":
            ref_range = elem.attrib.get("ref", "")
            if ":" in ref_range:
                start_ref, end_ref = ref_range.split(":", 1)
                start_rc = _parse_cell_ref(start_ref)
                end_rc = _parse_cell_ref(end_ref)
                if start_rc is not None and end_rc is not None:
                    r0, c0 = min(start_rc[0], end_rc[0]), min(start_rc[1], end_rc[1])
                    r1, c1 = max(start_rc[0], end_rc[0]), max(start_rc[1], end_rc[1])
                    merges.append((r0, c0, r1, c1))

    if not cells:
        return {}, [], 0, 0

    max_row = max(r for r, _c in cells)
    max_col = max(c for _r, c in cells)
    for r0, c0, r1, c1 in merges:
        if (r0, c0) in cells:
            max_row = max(max_row, r1)
            max_col = max(max_col, c1)

    return cells, merges, max_row + 1, max_col + 1


def _compute_band_column_widths(
    cells: dict[tuple[int, int], str],
    row_count: int,
    col_start: int,
    col_end: int,
    usable_width: float,
    header_font: object,
    cell_font: object,
    fontsize: float,
    cell_pad_x: float,
) -> list[float]:
    """Compute proportional column widths in points for a horizontal column band."""
    band_cols = col_end - col_start
    if band_cols <= 0:
        return []

    min_w = max(36.0, usable_width / max(band_cols * 2.2, 1.0))
    max_w = max(min_w, usable_width * 0.45)
    sample_rows = min(row_count, 200)

    desired: list[float] = []
    for c in range(col_start, col_end):
        best_w = min_w
        for r in range(sample_rows):
            val = cells.get((r, c), "")
            if not val:
                continue
            font = header_font if r == 0 else cell_font
            longest_line = max(val.split("\n"), key=len)
            w = _pdf_text_width(longest_line, font, fontsize) + (2.0 * cell_pad_x) + 4.0
            best_w = max(best_w, w)
        desired.append(min(max_w, max(min_w, best_w)))

    total = sum(desired)
    if total <= 0:
        return [usable_width / band_cols] * band_cols

    scale = usable_width / total
    widths = [w * scale for w in desired]
    floor_w = 30.0
    if any(w < floor_w for w in widths) and floor_w * band_cols <= usable_width:
        widths = [max(floor_w, w) for w in widths]
        renorm = usable_width / sum(widths)
        widths = [w * renorm for w in widths]
    return widths


def _convert_xlsx_to_pdf(zf: zipfile.ZipFile) -> bytes:
    """Render Excel (.xlsx) sheets into clean, paginated A4 Portrait/Landscape PDF bytes in RAM."""
    import pymupdf

    member_map = _build_archive_member_map(zf)
    shared_strings = _parse_shared_strings(zf, member_map)
    sheet_defs = _resolve_workbook_sheets(zf, member_map)

    parsed_sheets: list[
        tuple[
            str, dict[tuple[int, int], str], list[tuple[int, int, int, int]], int, int
        ]
    ] = []
    for sheet_name, sheet_member in sheet_defs:
        cells, merges, row_count, col_count = _parse_worksheet(
            zf.read(sheet_member),
            source_name=sheet_member,
            shared_strings=shared_strings,
        )
        if row_count > 0 and col_count > 0:
            parsed_sheets.append((sheet_name, cells, merges, row_count, col_count))

    title_font = _load_pdf_font(bold=True, monospace=False)
    header_font = _load_pdf_font(bold=True, monospace=False)
    cell_font = _load_pdf_font(bold=False, monospace=False)
    footer_font = _load_pdf_font(bold=False, monospace=False)

    doc = pymupdf.open()
    try:
        if not parsed_sheets:
            first_name = sheet_defs[0][0] if sheet_defs else "Sayfa1"
            page = doc.new_page(
                width=PDF_A4_PORTRAIT_WIDTH,
                height=PDF_A4_PORTRAIT_HEIGHT,
            )
            tw = pymupdf.TextWriter(page.rect)
            tw.append((42.0, 56.0), first_name, font=title_font, fontsize=12.0)
            tw.append(
                (42.0, 82.0),
                "(Boş çalışma sayfası)",
                font=cell_font,
                fontsize=10.0,
            )
            tw.write_text(page, color=(0.15, 0.17, 0.20))
            with contextlib.suppress(Exception):
                doc.subset_fonts()
            return bytes(doc.tobytes(deflate=True, ascii=True))

        margin_x = 36.0
        margin_top = 36.0
        margin_bottom = 38.0
        title_fontsize = 11.5
        footer_fontsize = 8.5
        cell_pad_x = 4.0
        cell_pad_y = 3.0
        header_bg = (241.0 / 255.0, 243.0 / 255.0, 246.0 / 255.0)
        grid_border_color = (0.72, 0.75, 0.80)
        text_color = (0.08, 0.09, 0.11)

        total_pages = 0
        page_dimensions: list[tuple[float, float]] = []

        def open_sheet_page(pw: float, ph: float, heading: str) -> tuple[Any, float]:
            nonlocal total_pages
            if total_pages >= MAX_OFFICE_PAGES:
                raise OfficeConversionError(
                    f"Excel dosyası izin verilen maksimum sayfa sınırını ({MAX_OFFICE_PAGES}) aşıyor."
                )
            total_pages += 1
            pg = doc.new_page(width=pw, height=ph)
            page_dimensions.append((pw, ph))
            htw = pymupdf.TextWriter(pg.rect)
            htw.append(
                (margin_x, margin_top + title_fontsize),
                heading,
                font=title_font,
                fontsize=title_fontsize,
            )
            htw.write_text(pg, color=(0.06, 0.08, 0.12))
            return pg, margin_top + title_fontsize + 10.0

        for sheet_name, cells, merges, row_count, col_count in parsed_sheets:
            if col_count <= 5:
                page_w, page_h = PDF_A4_PORTRAIT_WIDTH, PDF_A4_PORTRAIT_HEIGHT
            else:
                page_w, page_h = PDF_A4_LANDSCAPE_WIDTH, PDF_A4_LANDSCAPE_HEIGHT

            usable_w = page_w - (2.0 * margin_x)
            max_y = page_h - margin_bottom

            if col_count <= 12:
                bands = [(0, col_count)]
            else:
                band_size = 10
                bands = [
                    (start, min(start + band_size, col_count))
                    for start in range(0, col_count, band_size)
                ]

            if total_pages + len(bands) > MAX_OFFICE_PAGES:
                raise OfficeConversionError(
                    f"Excel dosyası izin verilen maksimum sayfa sınırını ({MAX_OFFICE_PAGES}) aşıyor."
                )

            horiz_merges: dict[tuple[int, int], int] = {}
            for r0, c0, r1, c1 in merges:
                if c1 > c0:
                    for mr in range(r0, r1 + 1):
                        horiz_merges[(mr, c0)] = max(horiz_merges.get((mr, c0), c0), c1)

            for col_start, col_end in bands:
                band_col_count = col_end - col_start
                fontsize = 9.0 if band_col_count <= 8 else 8.0
                line_height = fontsize * 1.32

                col_widths = _compute_band_column_widths(
                    cells=cells,
                    row_count=row_count,
                    col_start=col_start,
                    col_end=col_end,
                    usable_width=usable_w,
                    header_font=header_font,
                    cell_font=cell_font,
                    fontsize=fontsize,
                    cell_pad_x=cell_pad_x,
                )

                def measure_row(
                    r_idx: int,
                    *,
                    _cells: dict[tuple[int, int], str] = cells,
                    _col_start: int = col_start,
                    _col_end: int = col_end,
                    _col_widths: list[float] = col_widths,
                    _fontsize: float = fontsize,
                    _line_height: float = line_height,
                    _horiz_merges: dict[tuple[int, int], int] = horiz_merges,
                ) -> tuple[list[tuple[int, int, list[str]]], float]:
                    font = header_font if r_idx == 0 else cell_font
                    cell_specs: list[tuple[int, int, list[str]]] = []
                    max_lines = 1
                    c = _col_start
                    while c < _col_end:
                        merge_end = min(_horiz_merges.get((r_idx, c), c), _col_end - 1)
                        span_cols = max(1, merge_end - c + 1)
                        span_w = sum(
                            _col_widths[c - _col_start : c - _col_start + span_cols]
                        )
                        val = _cells.get((r_idx, c), "")
                        lines = _wrap_pdf_text(
                            val,
                            font=font,
                            fontsize=_fontsize,
                            max_width=max(12.0, span_w - (2.0 * cell_pad_x)),
                        )
                        max_lines = max(max_lines, len(lines))
                        cell_specs.append((c, span_cols, lines))
                        c += span_cols
                    row_h = (max_lines * _line_height) + (2.0 * cell_pad_y)
                    return cell_specs, row_h

                def draw_row(
                    pg: Any,
                    y_top: float,
                    r_idx: int,
                    cell_specs: list[tuple[int, int, list[str]]],
                    row_h: float,
                    *,
                    _col_start: int = col_start,
                    _col_widths: list[float] = col_widths,
                    _fontsize: float = fontsize,
                    _line_height: float = line_height,
                ) -> None:
                    is_header = r_idx == 0
                    font = header_font if is_header else cell_font
                    tw = pymupdf.TextWriter(pg.rect)
                    x_cursor = margin_x
                    for c_idx, span_cols, lines in cell_specs:
                        local_idx = c_idx - _col_start
                        cell_w = sum(_col_widths[local_idx : local_idx + span_cols])
                        rect = pymupdf.Rect(
                            x_cursor, y_top, x_cursor + cell_w, y_top + row_h
                        )
                        pg.draw_rect(
                            rect,
                            color=grid_border_color,
                            fill=header_bg if is_header else None,
                            width=0.5,
                        )
                        line_y = y_top + cell_pad_y + _fontsize
                        for line in lines:
                            if line:
                                tw.append(
                                    (x_cursor + cell_pad_x, line_y),
                                    line,
                                    font=font,
                                    fontsize=_fontsize,
                                )
                            line_y += _line_height
                        x_cursor += cell_w
                    tw.write_text(pg, color=text_color)

                band_suffix = (
                    f" (Sütun {col_start + 1}-{col_end})" if len(bands) > 1 else ""
                )
                header_specs, header_h = measure_row(0)

                page, cursor_y = open_sheet_page(
                    page_w, page_h, f"{sheet_name}{band_suffix}"
                )
                draw_row(page, cursor_y, 0, header_specs, header_h)
                cursor_y += header_h
                table_content_top = cursor_y

                for r_idx in range(1, row_count):
                    row_specs, row_h = measure_row(r_idx)
                    if cursor_y + row_h > max_y and cursor_y > table_content_top:
                        page, cursor_y = open_sheet_page(
                            page_w,
                            page_h,
                            f"{sheet_name}{band_suffix} (devam)",
                        )
                        draw_row(page, cursor_y, 0, header_specs, header_h)
                        cursor_y += header_h
                        table_content_top = cursor_y

                    draw_row(page, cursor_y, r_idx, row_specs, row_h)
                    cursor_y += row_h

        for idx, (pw, ph) in enumerate(page_dimensions):
            pg = doc[idx]
            footer_text = f"Sayfa {idx + 1} / {total_pages}"
            footer_w = _pdf_text_width(footer_text, footer_font, footer_fontsize)
            ftw = pymupdf.TextWriter(pg.rect)
            ftw.append(
                (pw - margin_x - footer_w, ph - 18.0),
                footer_text,
                font=footer_font,
                fontsize=footer_fontsize,
            )
            ftw.write_text(pg, color=(0.45, 0.48, 0.52))

        with contextlib.suppress(Exception):
            doc.subset_fonts()
        return bytes(doc.tobytes(deflate=True, ascii=True))
    finally:
        doc.close()


def convert_office_to_pdf(
    data: bytes | bytearray,
    file_type: str = "",
    *,
    ext: str | None = None,
) -> bytes:
    """
    Convert an in-memory .docx or .pptx payload into flattened, macro-free PDF bytes.

    Operates strictly in volatile RAM (io.BytesIO) with zero disk writes.

    Args:
        data: Raw binary bytes of the .docx or .pptx archive.
        file_type: Normalized file type ('docx' or 'pptx').

    Returns:
        Flattened standard PDF bytes.

    Raises:
        OfficeConversionError: If input is empty, unsupported, corrupted, or contains XXE.
    """
    if isinstance(data, (bytearray, memoryview)):
        raw_bytes = bytes(data)
    elif isinstance(data, bytes):
        raw_bytes = data
    else:
        raise OfficeConversionError(
            f"Office payload must be bytes or bytearray, got {type(data).__name__}."
        )

    if not raw_bytes:
        raise OfficeConversionError("Office document payload is empty (0 bytes).")

    norm_type = (
        (ext if ext is not None else file_type or "").strip().lower().lstrip(".")
    )
    if norm_type not in ("docx", "pptx", "xlsx", "txt"):
        raise OfficeConversionError(
            f"Unsupported Office conversion type: '{norm_type or file_type}' (expected 'docx', 'pptx', 'xlsx', or 'txt')."
        )

    if norm_type == "txt":
        return convert_txt_to_pdf(raw_bytes)

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            _inspect_zip_security(zf)
            if norm_type == "docx":
                return _convert_docx_to_pdf(zf)
            if norm_type == "xlsx":
                return _convert_xlsx_to_pdf(zf)
            return _convert_pptx_to_pdf(zf)
    except OfficeConversionError:
        raise
    except zipfile.BadZipFile as exc:
        raise OfficeConversionError(
            f"Corrupted or invalid ZIP container for {norm_type.upper()}: {exc}"
        ) from exc
    except Exception as exc:
        raise OfficeConversionError(
            f"Failed to convert {norm_type.upper()} to PDF in memory: {exc}"
        ) from exc
