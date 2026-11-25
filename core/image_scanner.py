"""
ZeroPrint RAM-Only Image Scanner and Document Enhancer (CamScanner).

Provides ephemeral, in-memory image cropping, rotation, and adaptive document filtering
without ever writing temporary files to persistent storage.
"""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from typing import Any, Final

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

SUPPORTED_FILTERS: Final[set[str]] = {
    "bw_binarize",
    "grayscale",
    "color_enhanced",
    "original",
}

SUPPORTED_ROTATIONS: Final[set[int]] = {0, 90, 180, 270}

A4_WIDTH_PT: Final[float] = 595.2756  # 210 mm
A4_HEIGHT_PT: Final[float] = 841.8898  # 297 mm
ID_CARD_WIDTH_MM: Final[float] = 85.6
ID_CARD_HEIGHT_MM: Final[float] = 54.0
MM_TO_PT: Final[float] = 72.0 / 25.4
ID_CARD_WIDTH_PT: Final[float] = ID_CARD_WIDTH_MM * MM_TO_PT  # ~242.65 pt
ID_CARD_HEIGHT_PT: Final[float] = ID_CARD_HEIGHT_MM * MM_TO_PT  # ~153.07 pt

_ID_CARD_FRONT_Y0: Final[float] = 155.0
_ID_CARD_BACK_Y0: Final[float] = 380.0
_ID_CARD_BORDER_COLOR: Final[tuple[float, float, float]] = (0.72, 0.75, 0.78)
_ID_CARD_BORDER_WIDTH: Final[float] = 0.5


def parse_crop_box(crop_box_raw: Any) -> tuple[float, float, float, float] | None:
    """
    Safely parse crop_box input from tuple, list, JSON string, or comma-separated string.

    Args:
        crop_box_raw: Input crop box in various formats (e.g. [0.1, 0.1, 0.9, 0.9],
            "(0.1, 0.1, 0.9, 0.9)", or "0.1, 0.1, 0.9, 0.9").

    Returns:
        Tuple of 4 floats (left, top, right, bottom) or None if empty.

    Raises:
        ValueError: If the crop_box cannot be parsed into 4 numeric values.
    """
    if crop_box_raw is None:
        return None

    if isinstance(crop_box_raw, str):
        cleaned = crop_box_raw.strip()
        if not cleaned or cleaned.lower() in ("null", "none"):
            return None
        # Try JSON array format first
        if (cleaned.startswith("[") and cleaned.endswith("]")) or (
            cleaned.startswith("(") and cleaned.endswith(")")
        ):
            try:
                parsed = json.loads(cleaned.replace("(", "[").replace(")", "]"))
                if isinstance(parsed, Sequence) and len(parsed) == 4:
                    return (
                        float(parsed[0]),
                        float(parsed[1]),
                        float(parsed[2]),
                        float(parsed[3]),
                    )
            except (json.JSONDecodeError, ValueError, TypeError):
                pass

        # Try comma-separated format
        parts = [p.strip() for p in cleaned.strip("()[]").split(",") if p.strip()]
        if len(parts) == 4:
            try:
                return (
                    float(parts[0]),
                    float(parts[1]),
                    float(parts[2]),
                    float(parts[3]),
                )
            except ValueError as exc:
                raise ValueError(f"Invalid crop_box values: {cleaned!r}") from exc
        raise ValueError(
            f"Invalid crop_box format: expected 4 numbers, got {crop_box_raw!r}"
        )

    if isinstance(crop_box_raw, Sequence):
        if len(crop_box_raw) != 4:
            raise ValueError(
                f"Invalid crop_box length: expected 4 values, got {len(crop_box_raw)}"
            )
        try:
            return (
                float(crop_box_raw[0]),
                float(crop_box_raw[1]),
                float(crop_box_raw[2]),
                float(crop_box_raw[3]),
            )
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid numbers in crop_box: {crop_box_raw!r}") from exc

    raise ValueError(f"Unsupported crop_box type: {type(crop_box_raw).__name__}")


def _normalize_image_alpha(img: Image.Image) -> Image.Image:
    """Flatten transparent or paletted images onto a clean white background."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[3])
        return background
    if img.mode not in ("RGB", "L"):
        return img.convert("RGB")
    return img


def _apply_rotation(img: Image.Image, rotation: float) -> Image.Image:
    """Rotate image clockwise by 0, 90, 180, or 270 degrees (or equivalent multiples)."""
    try:
        rot_val = float(rotation)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid rotation value: {rotation!r}") from exc

    if rot_val % 90 != 0:
        raise ValueError(
            f"Invalid rotation angle: {rotation}. Supported angles: 0, 90, 180, 270"
        )
    rot = int(rot_val) % 360
    if rot not in SUPPORTED_ROTATIONS:
        raise ValueError(
            f"Invalid rotation angle: {rotation}. Supported angles: 0, 90, 180, 270"
        )
    if rot == 0:
        return img
    # In PIL rotate(-deg, expand=True) rotates clockwise
    return img.rotate(-rot, expand=True)


def _apply_crop(
    img: Image.Image,
    crop_box: tuple[float, float, float, float],
) -> Image.Image:
    """Crop image using either normalized proportions (0.0..1.0) or pixel coordinates."""
    left, top, right, bottom = crop_box

    # Boundary and non-negativity validation
    if left < 0 or top < 0 or right <= 0 or bottom <= 0:
        raise ValueError(
            f"Crop box coordinates must be non-negative and positive: got {crop_box}"
        )

    if left >= right or top >= bottom:
        raise ValueError(
            f"Invalid crop box boundaries: right ({right}) must exceed left ({left}) "
            f"and bottom ({bottom}) must exceed top ({top})"
        )

    w, h = img.size

    # Detect normalized proportions vs pixel coordinates
    is_proportional = all(
        0.0 <= val <= 1.0 for val in (left, top, right, bottom)
    ) and not (
        left == 0
        and top == 0
        and right >= 1
        and bottom >= 1
        and isinstance(right, int)
        and isinstance(bottom, int)
    )

    if is_proportional:
        x0 = round(left * w)
        y0 = round(top * h)
        x1 = round(right * w)
        y1 = round(bottom * h)
    else:
        x0 = round(left)
        y0 = round(top)
        x1 = round(right)
        y1 = round(bottom)

    # Clamp bounds within image dimensions
    x0 = max(0, min(w, x0))
    y0 = max(0, min(h, y0))
    x1 = max(0, min(w, x1))
    y1 = max(0, min(h, y1))

    if x1 <= x0 or y1 <= y0:
        raise ValueError(
            f"Invalid crop box boundaries: right ({x1}) must exceed left ({x0}) "
            f"and bottom ({y1}) must exceed top ({y0})"
        )

    return img.crop((x0, y0, x1, y1))


def _apply_bw_binarize(img: Image.Image) -> Image.Image:
    """
    CamScanner-style adaptive binarization.

    Removes background shadows, gradients, and paper yellowing,
    producing crisp, high-contrast black text on a pure white background.
    """
    gray = img.convert("L")
    w, h = gray.size

    try:
        import numpy as np

        # Dynamic blur radius proportional to image dimension
        dim = min(w, h)
        radius = max(9, min(41, (dim // 30) | 1))
        bg = gray.filter(ImageFilter.GaussianBlur(radius=radius))

        g_arr = np.array(gray, dtype=np.float32)
        b_arr = np.array(bg, dtype=np.float32)

        # Local division ratio (dark ink < background)
        ratio = g_arr / np.maximum(b_arr, 1.0)
        # 0.89 gives clean background while preserving fine handwriting/glyphs
        binary = np.where(ratio < 0.89, 0, 255).astype(np.uint8)
        return Image.fromarray(binary, mode="L")
    except Exception:  # noqa: BLE001
        # Graceful pure-Pillow fallback
        auto = ImageOps.autocontrast(gray, cutoff=(2, 2))
        return auto.point(lambda p: 255 if p > 135 else 0, mode="L")


def _apply_grayscale(img: Image.Image) -> Image.Image:
    """High-contrast document grayscale filter."""
    gray = img.convert("L")
    gray = ImageOps.autocontrast(gray, cutoff=(1, 1))
    gray = ImageEnhance.Contrast(gray).enhance(1.4)
    gray = ImageEnhance.Sharpness(gray).enhance(1.5)
    return gray


def _apply_color_enhanced(img: Image.Image) -> Image.Image:
    """Vibrant color-enhanced document filter with contrast and sharpness boost."""
    rgb = img.convert("RGB")
    rgb = ImageOps.autocontrast(rgb, cutoff=(1, 1))
    rgb = ImageEnhance.Color(rgb).enhance(1.3)
    rgb = ImageEnhance.Contrast(rgb).enhance(1.25)
    rgb = ImageEnhance.Sharpness(rgb).enhance(1.5)
    return rgb


def enhance_document_image(
    image_bytes: bytes,
    filter_mode: str = "bw_binarize",
    crop_box: tuple[float, float, float, float] | None = None,
    rotation: int = 0,
) -> bytes:
    """
    Enhance, crop, rotate, and filter a document image strictly in volatile memory.

    Zero-Trace (RAM-only): Never writes temporary files to disk.

    Args:
        image_bytes: Raw binary image payload (JPEG, PNG, WebP, etc.).
        filter_mode: Filter to apply:
            - 'bw_binarize': Adaptive thresholding for clean black-and-white documents.
            - 'grayscale': High-contrast monochrome.
            - 'color_enhanced': Vivid, sharp full-color reproduction.
            - 'original': Retains original colors after crop and rotation.
        crop_box: Optional (left, top, right, bottom) as relative ratios (0.0..1.0)
            or absolute pixel coordinates.
        rotation: Clockwise rotation in degrees (0, 90, 180, 270).

    Returns:
        Bytes of the processed image in RAM.

    Raises:
        ValueError: If image_bytes is invalid or corrupted, or parameters are out of bounds.
    """
    if image_bytes is None or not isinstance(
        image_bytes, (bytes, bytearray, memoryview)
    ):
        raise ValueError("image_bytes must be a non-null bytes-like object")

    raw_bytes = bytes(image_bytes)
    if not raw_bytes:
        raise ValueError("image_bytes cannot be empty (0 bytes)")

    norm_filter = (filter_mode or "original").lower().strip()
    if norm_filter not in SUPPORTED_FILTERS:
        raise ValueError(
            f"Unsupported filter_mode: {filter_mode!r}. Supported filters: {sorted(SUPPORTED_FILTERS)}"
        )

    # 1. Open image strictly in memory
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        # Handle EXIF orientation tags from mobile cameras
        img = ImageOps.exif_transpose(img) or img
        img.load()
    except Exception as exc:
        raise ValueError(f"Corrupted or unsupported image data: {exc}") from exc

    # 2. Normalize transparency / palette
    img = _normalize_image_alpha(img)

    # 3. Apply clockwise rotation
    if rotation:
        img = _apply_rotation(img, rotation)

    # 4. Apply cropping if specified
    if crop_box is not None:
        parsed_box = parse_crop_box(crop_box)
        if parsed_box is not None:
            img = _apply_crop(img, parsed_box)

    # 5. Apply chosen document filter
    if norm_filter == "bw_binarize":
        processed = _apply_bw_binarize(img)
        save_format = "PNG"
    elif norm_filter == "grayscale":
        processed = _apply_grayscale(img)
        save_format = "PNG"
    elif norm_filter == "color_enhanced":
        processed = _apply_color_enhanced(img)
        save_format = "JPEG"
    else:  # "original"
        processed = img
        save_format = "JPEG" if processed.mode == "RGB" else "PNG"

    # 6. Save back to volatile RAM buffer
    out_buf = io.BytesIO()
    if save_format == "JPEG":
        if processed.mode != "RGB":
            processed = processed.convert("RGB")
        processed.save(out_buf, format="JPEG", quality=92, optimize=True)
    else:
        processed.save(out_buf, format="PNG", optimize=True)

    return out_buf.getvalue()


def _zeroize_buf(buf: bytearray | None) -> None:
    """Overwrite a mutable bytearray buffer with 0x00 bytes in-place."""
    if buf:
        buf[:] = b"\x00" * len(buf)


def _prepare_id_card_side(
    raw_bytes: bytes | bytearray | memoryview,
    *,
    image_filter: str,
    rotation: int,
    crop_box: Any,
    auto_landscape: bool,
) -> bytearray:
    """Enhance one ID card side in RAM and auto-rotate portrait captures to landscape."""
    parsed_box = parse_crop_box(crop_box) if crop_box is not None else None
    enhanced = enhance_document_image(
        bytes(raw_bytes),
        filter_mode=image_filter,
        crop_box=parsed_box,
        rotation=rotation,
    )
    if not auto_landscape:
        return bytearray(enhanced)

    norm_filter = (image_filter or "bw_binarize").lower().strip()
    src_buf = io.BytesIO(enhanced)
    rot_buf = io.BytesIO()
    try:
        with Image.open(src_buf) as img:
            w, h = img.size
            if h <= w * 1.12:
                return bytearray(enhanced)
            rotated = img.rotate(-90, expand=True)
            if norm_filter in ("bw_binarize", "grayscale") or rotated.mode != "RGB":
                if rotated.mode not in ("RGB", "L"):
                    rotated = rotated.convert("RGB")
                rotated.save(rot_buf, format="PNG", optimize=True)
            else:
                rotated.save(rot_buf, format="JPEG", quality=92, optimize=True)
            return bytearray(rot_buf.getvalue())
    finally:
        src_buf.seek(0)
        src_buf.truncate(0)
        rot_buf.seek(0)
        rot_buf.truncate(0)


def compose_id_card_pdf_in_ram(
    front_bytes: bytes | bytearray | memoryview,
    back_bytes: bytes | bytearray | memoryview | None = None,
    image_filter: str = "bw_binarize",
    front_rotation: int = 0,
    back_rotation: int = 0,
    front_crop_box: Any = None,
    back_crop_box: Any = None,
    auto_landscape: bool = True,
) -> bytes:
    """
    Compose front (and optional back) ID card images onto a single A4 portrait PDF in RAM.

    Each card is placed at ISO/IEC 7810 ID-1 physical dimensions (85.6 x 54.0 mm)
    centered horizontally with a subtle 0.5 pt border frame and zero disk writes.
    """
    if front_bytes is None or not isinstance(
        front_bytes, (bytes, bytearray, memoryview)
    ):
        raise ValueError("front_bytes must be a non-null bytes-like object")
    if len(front_bytes) == 0:
        raise ValueError("front_bytes cannot be empty (0 bytes)")

    if back_bytes is not None:
        if not isinstance(back_bytes, (bytes, bytearray, memoryview)):
            raise ValueError("back_bytes must be a bytes-like object or None")
        if len(back_bytes) == 0:
            raise ValueError("back_bytes cannot be empty (0 bytes)")

    import contextlib

    import pymupdf

    front_buf: bytearray | None = None
    back_buf: bytearray | None = None
    doc = None
    try:
        front_buf = _prepare_id_card_side(
            front_bytes,
            image_filter=image_filter,
            rotation=front_rotation,
            crop_box=front_crop_box,
            auto_landscape=auto_landscape,
        )
        if back_bytes is not None:
            back_buf = _prepare_id_card_side(
                back_bytes,
                image_filter=image_filter,
                rotation=back_rotation,
                crop_box=back_crop_box,
                auto_landscape=auto_landscape,
            )

        doc = pymupdf.open()
        page = doc.new_page(width=A4_WIDTH_PT, height=A4_HEIGHT_PT)

        x0 = (A4_WIDTH_PT - ID_CARD_WIDTH_PT) / 2.0
        x1 = x0 + ID_CARD_WIDTH_PT

        front_rect = pymupdf.Rect(
            x0, _ID_CARD_FRONT_Y0, x1, _ID_CARD_FRONT_Y0 + ID_CARD_HEIGHT_PT
        )
        page.insert_image(front_rect, stream=bytes(front_buf), keep_proportion=True)
        page.draw_rect(
            front_rect,
            color=_ID_CARD_BORDER_COLOR,
            width=_ID_CARD_BORDER_WIDTH,
        )

        if back_buf is not None:
            back_rect = pymupdf.Rect(
                x0, _ID_CARD_BACK_Y0, x1, _ID_CARD_BACK_Y0 + ID_CARD_HEIGHT_PT
            )
            page.insert_image(back_rect, stream=bytes(back_buf), keep_proportion=True)
            page.draw_rect(
                back_rect,
                color=_ID_CARD_BORDER_COLOR,
                width=_ID_CARD_BORDER_WIDTH,
            )

        return bytes(doc.tobytes(garbage=3, deflate=True))
    finally:
        _zeroize_buf(front_buf)
        _zeroize_buf(back_buf)
        if doc is not None:
            with contextlib.suppress(Exception):
                doc.close()
