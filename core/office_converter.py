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
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Final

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


def convert_office_to_pdf(data: bytes | bytearray, file_type: str) -> bytes:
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

    norm_type = (file_type or "").strip().lower().lstrip(".")
    if norm_type not in ("docx", "pptx"):
        raise OfficeConversionError(
            f"Unsupported Office conversion type: '{file_type}' (expected 'docx' or 'pptx')."
        )

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            _inspect_zip_security(zf)
            if norm_type == "docx":
                return _convert_docx_to_pdf(zf)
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
