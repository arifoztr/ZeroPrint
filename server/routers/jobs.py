"""Print job preview, upload, queue management, and execution routes."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
import uuid
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse

from core.pdf_engine import PDFInvalidPasswordError, PDFPasswordRequiredError
from server.state import get_state

from .common import (
    MAX_FILE_SIZE,
    BatchPrintRequest,
    JobMoveRequest,
    JobReorderRequest,
    JobSettingsUpdateRequest,
    JobVipRequest,
    PrintRequest,
    _compute_sheet_breakdown,
    _process_uploaded_payload,
    _read_upload_file_to_bytearray,
    _read_upload_files,
    _release_quota_if_bundle_done,
    _routes_attr,
    _safe_upload_filename,
    _zeroize_bytearray,
    execute_print_job,
    get_effective_client_ip,
    validate_id_card_image,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/preview", response_model=None)
async def preview_document(
    request: Request,
    file: Annotated[UploadFile | None, File()] = None,
    token: str = Form(...),
    color: str | bool = Form(False),
    duplex: bool = Form(False),
    page_range: str = Form("all"),
    paper_size: str = Form("A4"),
    orientation: str = Form("auto"),
    nup: int = Form(1),
    max_preview_pages: int = Form(6),
    back_file: Annotated[UploadFile | None, File()] = None,
    back_rotation: int = Form(default=0),
    back_crop_box: str | None = Form(default=None),
    image_filter: str = Form("original"),
    rotation: int = Form(0),
    crop_box: str | None = Form(None),
    password: str | None = Form(default=None),
    layout_mode: str = Form(default="standard"),
) -> dict[str, Any] | JSONResponse:
    """Generate in-RAM base64 visual sheet previews and color/bw breakdown without disk writes."""
    state = _routes_attr("get_state", get_state)()

    # 1. Verify dynamic QR token
    if not state.qr_manager.verify(token):
        raise HTTPException(
            status_code=403,
            detail="Karekodun süresi doldu veya geçersiz. Lütfen ekrandaki QR kodu tekrar okutun.",
        )

    # 2. Normalize and validate layout options
    color = _coerce_bool_setting(color, "color")
    norm_layout_mode = (layout_mode or "standard").lower().strip()
    if norm_layout_mode not in {"standard", "id_card_2in1"}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported layout_mode: {layout_mode}"
        )

    try:
        norm_back_rotation = int(back_rotation or 0) % 360
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400, detail=f"Invalid back_rotation value: {back_rotation}"
        )
    if norm_back_rotation not in {0, 90, 180, 270}:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported back_rotation angle: {back_rotation}",
        )

    if back_crop_box is not None:
        from core.image_scanner import parse_crop_box

        try:
            parsed_back_crop_box = parse_crop_box(back_crop_box)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid back_crop_box: {exc}")
    else:
        parsed_back_crop_box = None
    norm_paper_size = (paper_size or "A4").upper().strip()
    norm_orientation = (orientation or "auto").lower().strip()
    try:
        norm_nup = int(nup or 1)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {nup}")

    if norm_paper_size not in {"A4", "A3"}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported paper_size: {paper_size}"
        )
    if norm_orientation not in {"auto", "portrait", "landscape"}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported orientation: {orientation}"
        )
    if norm_nup not in {1, 2, 4}:
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {nup}")

    norm_image_filter = (image_filter or "original").lower().strip()
    if norm_image_filter not in {
        "original",
        "bw_binarize",
        "grayscale",
        "color_enhanced",
    }:
        raise HTTPException(
            status_code=400, detail=f"Unsupported image_filter: {image_filter}"
        )

    try:
        norm_rotation = int(rotation or 0) % 360
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400, detail=f"Invalid rotation value: {rotation}"
        )
    if norm_rotation not in {0, 90, 180, 270}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported rotation angle: {rotation}"
        )

    if crop_box is not None:
        from core.image_scanner import parse_crop_box

        try:
            parsed_crop_box = parse_crop_box(crop_box)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid crop_box: {exc}")
    else:
        parsed_crop_box = None

    try:
        max_pages_limit = min(max(1, int(max_preview_pages or 6)), 8)
    except (ValueError, TypeError):
        max_pages_limit = 6

    # 3. Read files into RAM
    if norm_layout_mode == "id_card_2in1":
        read_files_fn = _routes_attr("_read_upload_files", _read_upload_files)
        read_items = await read_files_fn(request, file)
        front_buf: bytearray | None = None
        back_buf: bytearray | None = None
        try:
            if back_file is not None and len(read_items) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="Kimlik fotokopisi modunda en fazla ön ve arka yüz görselleri yüklenebilir.",
                )
            if back_file is None and len(read_items) > 2:
                raise HTTPException(
                    status_code=400,
                    detail="Kimlik fotokopisi modunda en fazla 2 görsel (ön ve arka yüz) yüklenebilir.",
                )

            front_name, front_raw = read_items[0]
            front_buf = bytearray(front_raw)

            back_name: str | None = None
            if back_file is not None:
                remaining_budget = max(0, MAX_FILE_SIZE - len(front_buf))
                candidate_back = await _read_upload_file_to_bytearray(
                    back_file, max_bytes=remaining_budget
                )
                back_fname = (back_file.filename or "").strip()
                if len(candidate_back) > 0 or back_fname:
                    back_buf = candidate_back
                    back_name = back_fname or "back.jpg"
                else:
                    _zeroize_bytearray(candidate_back)
            elif len(read_items) == 2:
                back_name, back_raw = read_items[1]
                back_buf = bytearray(back_raw)

            validate_id_card_image(front_buf, front_name, state.sanitizer)
            if back_buf is not None:
                validate_id_card_image(
                    back_buf, back_name or "back.jpg", state.sanitizer
                )

            def _render_id_card_preview_sync() -> tuple[int, int, list[dict[str, Any]]]:
                from core.image_scanner import compose_id_card_pdf_in_ram
                from core.pdf_engine import (
                    analyze_pdf_color_pages,
                    render_pdf_preview_base64,
                )

                composed_pdf = compose_id_card_pdf_in_ram(
                    front_buf,
                    back_buf,
                    image_filter=norm_image_filter,
                    front_rotation=norm_rotation,
                    back_rotation=norm_back_rotation,
                    front_crop_box=parsed_crop_box,
                    back_crop_box=parsed_back_crop_box,
                    auto_landscape=True,
                )
                if not color:
                    local_color_pages, local_bw_pages = 0, 1
                else:
                    analysis = analyze_pdf_color_pages(composed_pdf, page_indices=[0])
                    is_col = bool(analysis.get("page_is_color", [True])[0])
                    local_color_pages = 1 if is_col else 0
                    local_bw_pages = 0 if is_col else 1
                rendered = render_pdf_preview_base64(
                    composed_pdf,
                    color=color,
                    max_pages=1,
                    dpi=96,
                )
                return local_color_pages, local_bw_pages, rendered

            try:
                color_pages, bw_pages, previews = await asyncio.to_thread(
                    _render_id_card_preview_sync
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Kimlik fotokopisi modunda yalnızca görsel (JPG/PNG) dosyaları kullanılabilir.",
                ) from exc

            return {
                "total_document_pages": 1,
                "total_faces": 1,
                "total_sheets": 1,
                "color_pages": color_pages,
                "bw_pages": bw_pages,
                "paper_size": "A4",
                "orientation": "portrait",
                "nup": 1,
                "duplex": False,
                "previews": previews,
            }
        finally:
            password = None
            _zeroize_bytearray(front_buf)
            _zeroize_bytearray(back_buf)
    read_files_fn = _routes_attr("_read_upload_files", _read_upload_files)
    read_items = await read_files_fn(request, file)

    # 4. Validate magic bytes and convert/merge documents in RAM
    process_payload_fn = _routes_attr(
        "_process_uploaded_payload", _process_uploaded_payload
    )
    try:
        _filename, data, file_type, pages = await asyncio.to_thread(
            process_payload_fn,
            read_items,
            page_range,
            state.sanitizer,
            image_filter=norm_image_filter,
            rotation=norm_rotation,
            crop_box=parsed_crop_box,
            password=password,
        )
    except PDFPasswordRequiredError as exc:
        return JSONResponse(
            status_code=422,
            content={
                "detail": str(exc),
                "error_code": "PDF_PASSWORD_REQUIRED",
            },
        )
    except PDFInvalidPasswordError as exc:
        return JSONResponse(
            status_code=422,
            content={
                "detail": str(exc),
                "error_code": "PDF_INVALID_PASSWORD",
            },
        )
    finally:
        password = None

    # 5. Compute color/bw sheet breakdown and render preview
    from core.pdf_engine import PdfPolicyError

    sides_per_sheet = 2 if duplex else 1
    sheet_capacity = norm_nup * sides_per_sheet

    def _render_preview_sync() -> tuple[int, int, int, list[dict[str, Any]]]:
        local_color_pages = 0
        local_bw_pages = 0
        local_total_faces = 1
        if file_type == "pdf":
            from core.pdf_engine import (
                analyze_pdf_color_pages,
                apply_print_layout_in_ram,
                extract_pages,
                parse_page_range,
                render_pdf_preview_base64,
            )

            selected_indices = parse_page_range(page_range, pages or 1)
            local_total_faces = (len(selected_indices) + norm_nup - 1) // norm_nup
            if not color:
                page_is_color = [False] * len(selected_indices)
            else:
                analysis = analyze_pdf_color_pages(data, page_indices=selected_indices)
                page_is_color = analysis.get(
                    "page_is_color", [True] * len(selected_indices)
                )

            color_sheets = 0
            bw_sheets = 0
            for c_idx in range(0, len(page_is_color), sheet_capacity):
                chunk = page_is_color[c_idx : c_idx + sheet_capacity]
                if color and any(chunk):
                    color_sheets += 1
                else:
                    bw_sheets += 1
            local_color_pages = color_sheets
            local_bw_pages = bw_sheets

            extracted_pdf = extract_pages(data, page_range=page_range)

        elif file_type in ("png", "jpg", "jpeg", "webp"):
            from core.pdf_engine import (
                apply_print_layout_in_ram,
                image_to_pdf_bytes,
                is_image_color,
                render_pdf_preview_base64,
            )

            local_total_faces = 1
            if not color:
                local_color_pages = 0
                local_bw_pages = 1
            else:
                is_col = is_image_color(data)
                local_color_pages = 1 if is_col else 0
                local_bw_pages = 0 if is_col else 1

            extracted_pdf = image_to_pdf_bytes(data)

        else:
            from core.pdf_engine import (
                apply_print_layout_in_ram,
                render_pdf_preview_base64,
            )

            local_total_faces = ((pages or 1) + norm_nup - 1) // norm_nup
            total_sheets = ((pages or 1) + sheet_capacity - 1) // sheet_capacity
            if not color:
                local_color_pages = 0
                local_bw_pages = total_sheets
            else:
                local_color_pages = total_sheets
                local_bw_pages = 0
            extracted_pdf = data

        # 6. Apply print layout (paper size, orientation, N-up)
        layout_pdf = apply_print_layout_in_ram(
            extracted_pdf,
            paper_size=norm_paper_size,
            orientation=norm_orientation,
            nup=norm_nup,
        )

        # 7. Render base64 preview thumbnails
        rendered = render_pdf_preview_base64(
            layout_pdf,
            color=color,
            max_pages=max_pages_limit,
            dpi=96,
        )
        return local_color_pages, local_bw_pages, local_total_faces, rendered

    try:
        color_pages, bw_pages, total_faces, previews = await asyncio.to_thread(
            _render_preview_sync
        )
    except PdfPolicyError as exc:
        raise HTTPException(
            status_code=400, detail=f"PDF validation error: {exc}"
        ) from exc
    except (ValueError, RuntimeError, OSError) as exc:
        logger.warning("Preview generation error: %s", exc)
        raise HTTPException(status_code=400, detail="Preview generation error") from exc

    return {
        "total_document_pages": pages,
        "total_faces": total_faces,
        "total_sheets": color_pages + bw_pages,
        "color_pages": color_pages,
        "bw_pages": bw_pages,
        "paper_size": norm_paper_size,
        "orientation": norm_orientation,
        "nup": norm_nup,
        "duplex": duplex,
        "previews": previews,
    }


def _serialize_job(job: Any, state: Any, now: float | None = None) -> dict[str, Any]:
    """Serialize a PrintJob into metadata dict without ever exposing raw payload."""
    ts = now if now is not None else time.time()
    pages = getattr(job, "pages", None)
    if pages is None:
        pages = state.job_pages.get(job.job_id)
    color_pages = getattr(job, "color_pages", 0)
    bw_pages = getattr(job, "bw_pages", 0)
    return {
        "job_id": job.job_id,
        "tag": job.tag,
        "bundle_id": getattr(job, "bundle_id", None),
        "filename": job.filename,
        "pages": pages,
        "copies": job.copies,
        "color": job.color,
        "duplex": getattr(job, "duplex", False),
        "age": max(0, int(ts - job.created_at)),
        "color_pages": color_pages,
        "bw_pages": bw_pages,
        "total_faces": getattr(job, "total_faces", 0),
        "total_sheets": color_pages + bw_pages,
        "page_range": getattr(job, "page_range", "all"),
        "paper_size": getattr(job, "paper_size", "A4"),
        "orientation": getattr(job, "orientation", "auto"),
        "nup": getattr(job, "nup", 1),
        "is_vip": getattr(job, "is_vip", False),
        "order_index": getattr(job, "order_index", 0),
    }


def _coerce_bool_setting(value: Any, field_name: str) -> bool:
    """Coerce boolean settings from form or JSON values."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes", "on"}:
            return True
        if low in {"false", "0", "no", "off"}:
            return False
        if field_name == "color":
            if low in {"bw", "mono", "monochrome", "grayscale"}:
                return False
            if low in {"color", "colour", "rgb"}:
                return True
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    raise HTTPException(
        status_code=400, detail=f"Invalid boolean value for {field_name}: {value}"
    )


def _parse_crop_box_value(
    raw_crop_box: Any,
) -> tuple[float, float, float, float] | None:
    """Validate and normalize crop_box from dict, sequence, or JSON/CSV string."""
    if raw_crop_box is None:
        return None

    from core.image_scanner import parse_crop_box

    candidate: Any = raw_crop_box
    if isinstance(raw_crop_box, dict):
        if all(k in raw_crop_box for k in ("left", "top", "right", "bottom")):
            candidate = [
                raw_crop_box["left"],
                raw_crop_box["top"],
                raw_crop_box["right"],
                raw_crop_box["bottom"],
            ]
        elif all(k in raw_crop_box for k in ("x1", "y1", "x2", "y2")):
            candidate = [
                raw_crop_box["x1"],
                raw_crop_box["y1"],
                raw_crop_box["x2"],
                raw_crop_box["y2"],
            ]
        elif "x" in raw_crop_box and "y" in raw_crop_box:
            w_key = "w" if "w" in raw_crop_box else "width"
            h_key = "h" if "h" in raw_crop_box else "height"
            if w_key in raw_crop_box and h_key in raw_crop_box:
                try:
                    x = float(raw_crop_box["x"])
                    y = float(raw_crop_box["y"])
                    w = float(raw_crop_box[w_key])
                    h = float(raw_crop_box[h_key])
                except (TypeError, ValueError) as exc:
                    raise HTTPException(
                        status_code=400, detail=f"Invalid crop_box: {exc}"
                    ) from exc
                candidate = [x, y, x + w, y + h]
            else:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid crop_box dict: missing width/height keys",
                )
        else:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop_box dict: expected left/top/right/bottom, x1/y1/x2/y2, or x/y/w/h",
            )

    try:
        return parse_crop_box(candidate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid crop_box: {exc}") from exc


def _normalize_upload_settings(
    raw: dict[str, Any],
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and normalize print/scan settings, falling back to `defaults` when omitted."""
    base = defaults or {}

    raw_copies = raw.get("copies")
    if raw_copies is None:
        raw_copies = base.get("copies", 1)
    if isinstance(raw_copies, bool):
        raise HTTPException(status_code=400, detail="Copies must be between 1 and 99")
    try:
        norm_copies = int(raw_copies)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Copies must be between 1 and 99")
    if norm_copies < 1 or norm_copies > 99:
        raise HTTPException(status_code=400, detail="Copies must be between 1 and 99")

    raw_color = raw.get("color")
    if raw_color is None:
        raw_color = base.get("color", False)
    norm_color = _coerce_bool_setting(raw_color, "color")

    raw_duplex = raw.get("duplex")
    if raw_duplex is None:
        raw_duplex = base.get("duplex", False)
    norm_duplex = _coerce_bool_setting(raw_duplex, "duplex")

    raw_page_range = raw.get("page_range")
    if raw_page_range is None:
        raw_page_range = base.get("page_range", "all")
    if not isinstance(raw_page_range, str):
        raise HTTPException(
            status_code=400, detail=f"Invalid page_range: {raw_page_range}"
        )
    norm_page_range = raw_page_range.strip() or "all"

    raw_paper_size = raw.get("paper_size")
    if raw_paper_size is None:
        raw_paper_size = base.get("paper_size", "A4")
    norm_paper_size = str(raw_paper_size or "A4").upper().strip()
    if norm_paper_size not in {"A4", "A3"}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported paper_size: {raw_paper_size}"
        )

    raw_orientation = raw.get("orientation")
    if raw_orientation is None:
        raw_orientation = base.get("orientation", "auto")
    norm_orientation = str(raw_orientation or "auto").lower().strip()
    if norm_orientation not in {"auto", "portrait", "landscape"}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported orientation: {raw_orientation}"
        )

    raw_nup = raw.get("nup")
    if raw_nup is None:
        raw_nup = base.get("nup", 1)
    if isinstance(raw_nup, bool):
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {raw_nup}")
    try:
        norm_nup = int(raw_nup)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {raw_nup}")
    if norm_nup not in {1, 2, 4}:
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {raw_nup}")

    raw_image_filter = raw.get("image_filter")
    if raw_image_filter is None:
        raw_image_filter = base.get("image_filter", "original")
    norm_image_filter = str(raw_image_filter or "original").lower().strip()
    if norm_image_filter not in {
        "original",
        "bw_binarize",
        "grayscale",
        "color_enhanced",
    }:
        raise HTTPException(
            status_code=400, detail=f"Unsupported image_filter: {raw_image_filter}"
        )

    raw_rotation = raw.get("rotation")
    if raw_rotation is None:
        raw_rotation = base.get("rotation", 0)
    if isinstance(raw_rotation, bool):
        raise HTTPException(
            status_code=400, detail=f"Invalid rotation value: {raw_rotation}"
        )
    try:
        norm_rotation = int(raw_rotation) % 360
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400, detail=f"Invalid rotation value: {raw_rotation}"
        )
    if norm_rotation not in {0, 90, 180, 270}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported rotation angle: {raw_rotation}"
        )

    if "crop_box" in raw:
        parsed_crop_box = _parse_crop_box_value(raw["crop_box"])
    else:
        parsed_crop_box = base.get("crop_box")

    raw_layout_mode = raw.get("layout_mode")
    if raw_layout_mode is None:
        raw_layout_mode = base.get("layout_mode", "standard")
    norm_layout_mode = str(raw_layout_mode or "standard").lower().strip()
    if norm_layout_mode not in {"standard", "id_card_2in1"}:
        raise HTTPException(
            status_code=400, detail=f"Unsupported layout_mode: {raw_layout_mode}"
        )

    raw_id_group = raw.get("id_card_group")
    if raw_id_group is None:
        norm_id_group: str | None = None
    elif isinstance(raw_id_group, str):
        stripped_group = raw_id_group.strip()
        if len(stripped_group) > 64:
            raise HTTPException(
                status_code=400,
                detail="id_card_group must be at most 64 characters",
            )
        norm_id_group = stripped_group or None
    else:
        raise HTTPException(status_code=400, detail="id_card_group must be a string")

    raw_id_side = raw.get("id_card_side")
    if raw_id_side is None:
        norm_id_side: str | None = None
    elif isinstance(raw_id_side, str):
        stripped_side = raw_id_side.strip().lower()
        if not stripped_side:
            norm_id_side = None
        elif stripped_side in {"front", "back"}:
            norm_id_side = stripped_side
        else:
            raise HTTPException(
                status_code=400, detail=f"Unsupported id_card_side: {raw_id_side}"
            )
    else:
        raise HTTPException(status_code=400, detail="id_card_side must be a string")

    return {
        "copies": norm_copies,
        "color": norm_color,
        "duplex": norm_duplex,
        "page_range": norm_page_range,
        "paper_size": norm_paper_size,
        "orientation": norm_orientation,
        "nup": norm_nup,
        "image_filter": norm_image_filter,
        "rotation": norm_rotation,
        "crop_box": parsed_crop_box,
        "layout_mode": norm_layout_mode,
        "id_card_group": norm_id_group,
        "id_card_side": norm_id_side,
    }


def _build_upload_work_units(
    read_items: list[tuple[str, bytes]],
    base_settings: dict[str, Any],
    parsed_file_settings: list[dict[str, Any]] | None,
    per_file_passwords: list[str | None] | None,
    top_level_password: str | None,
    has_explicit_bundle: bool,
) -> list[dict[str, Any]]:
    """
    Partition uploaded files into standard print units and paired ID-card units.

    Supports both per-file `file_settings` (`layout_mode`, `id_card_group`, `id_card_side`)
    and the top-level Form `layout_mode="id_card_2in1"` fallback.
    """
    if parsed_file_settings is None and base_settings["layout_mode"] == "id_card_2in1":
        if len(read_items) > 2:
            raise HTTPException(
                status_code=400,
                detail="Kimlik fotokopisi modunda en fazla 2 görsel (ön ve arka yüz) yüklenebilir.",
            )
        return [
            {
                "kind": "id_card",
                "front": read_items[0],
                "back": read_items[1] if len(read_items) == 2 else None,
                "front_cfg": base_settings,
                "back_cfg": base_settings if len(read_items) == 2 else None,
                "first_index": 0,
            }
        ]

    if parsed_file_settings is None:
        if has_explicit_bundle and len(read_items) > 1:
            return [
                {
                    "kind": "standard",
                    "items": [item],
                    "cfg": base_settings,
                    "item_pw": None,
                    "passwords": [None],
                    "first_index": idx,
                    "is_split_bundle": True,
                }
                for idx, item in enumerate(read_items)
            ]
        return [
            {
                "kind": "standard",
                "items": read_items,
                "cfg": base_settings,
                "item_pw": top_level_password if len(read_items) == 1 else None,
                "passwords": None,
                "first_index": 0,
                "is_split_bundle": False,
            }
        ]

    units: list[dict[str, Any]] = []
    group_positions: dict[str, int] = {}
    group_members: dict[str, list[tuple[int, tuple[str, bytes], dict[str, Any]]]] = {}

    for idx, item in enumerate(read_items):
        cfg = (
            parsed_file_settings[idx]
            if idx < len(parsed_file_settings)
            else base_settings
        )
        pw = (
            per_file_passwords[idx]
            if (
                per_file_passwords is not None
                and idx < len(per_file_passwords)
                and per_file_passwords[idx]
            )
            else (top_level_password if len(read_items) == 1 else None)
        )

        if cfg["layout_mode"] == "id_card_2in1":
            group_id = cfg["id_card_group"]
            if group_id:
                if group_id not in group_positions:
                    group_positions[group_id] = len(units)
                    units.append({"kind": "_id_placeholder", "group_id": group_id})
                    group_members[group_id] = []
                group_members[group_id].append((idx, item, cfg))
            else:
                if cfg["id_card_side"] == "back":
                    raise HTTPException(
                        status_code=400,
                        detail="Kimlik fotokopisi için ön yüz görseli zorunludur.",
                    )
                units.append(
                    {
                        "kind": "id_card",
                        "front": item,
                        "back": None,
                        "front_cfg": cfg,
                        "back_cfg": None,
                        "first_index": idx,
                    }
                )
        else:
            units.append(
                {
                    "kind": "standard",
                    "items": [item],
                    "cfg": cfg,
                    "item_pw": pw,
                    "passwords": [pw] if len(read_items) > 1 else per_file_passwords,
                    "first_index": idx,
                    "is_split_bundle": len(read_items) > 1,
                }
            )

    for group_id, pos in group_positions.items():
        members = group_members[group_id]
        if len(members) > 2:
            raise HTTPException(
                status_code=400,
                detail=f"Kimlik fotokopisi grubu '{group_id}' en fazla 2 görsel (ön ve arka yüz) içerebilir.",
            )
        fronts = [m for m in members if m[2]["id_card_side"] == "front"]
        backs = [m for m in members if m[2]["id_card_side"] == "back"]
        unspecified = [m for m in members if m[2]["id_card_side"] is None]

        if len(fronts) > 1 or len(backs) > 1:
            raise HTTPException(
                status_code=400,
                detail="Kimlik fotokopisi grubunda birden fazla ön veya arka yüz bulunamaz.",
            )
        if backs and not fronts and not unspecified:
            raise HTTPException(
                status_code=400,
                detail="Kimlik fotokopisi için ön yüz görseli zorunludur.",
            )

        if fronts:
            front_m = fronts[0]
            back_m = backs[0] if backs else (unspecified[0] if unspecified else None)
        elif backs:
            front_m = unspecified[0]
            back_m = backs[0]
        else:
            front_m = unspecified[0]
            back_m = unspecified[1] if len(unspecified) > 1 else None

        units[pos] = {
            "kind": "id_card",
            "front": front_m[1],
            "back": back_m[1] if back_m is not None else None,
            "front_cfg": front_m[2],
            "back_cfg": back_m[2] if back_m is not None else None,
            "first_index": front_m[0],
        }

    return units


@router.post("/upload", response_model=None)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile | None, File()] = None,
    token: str = Form(...),
    pow_challenge: str = Form(...),
    pow_nonce: str = Form(...),
    copies: int = Form(1),
    color: str | bool = Form(False),
    duplex: bool = Form(False),
    page_range: str = Form("all"),
    paper_size: str = Form("A4"),
    orientation: str = Form("auto"),
    nup: int = Form(1),
    image_filter: str = Form("original"),
    rotation: int = Form(0),
    crop_box: str | None = Form(None),
    bundle_id: str | None = Form(None),
    bundle_mode: bool = Form(False),
    file_settings: str | None = Form(None),
    password: str | None = Form(default=None),
    layout_mode: str = Form(default="standard"),
) -> dict[str, Any] | JSONResponse:
    """Accept and validate uploaded print document(s) entirely in volatile RAM."""
    state = _routes_attr("get_state", get_state)()

    # 1. Verify dynamic QR token
    if not state.qr_manager.verify(token):
        raise HTTPException(
            status_code=403,
            detail="Karekodun süresi doldu veya geçersiz. Lütfen ekrandaki QR kodu tekrar okutun.",
        )

    # 2. Verify Proof of Work challenge and nonce
    try:
        pow_valid = state.pow_manager.verify(pow_challenge, pow_nonce)
    except (TypeError, ValueError):
        try:
            pow_valid = state.pow_manager.verify(pow_challenge, int(pow_nonce))
        except Exception:  # noqa: BLE001
            pow_valid = False

    if not pow_valid:
        raise HTTPException(
            status_code=403,
            detail="Güvenlik doğrulaması zaman aşımına uğradı, lütfen işlemi tekrarlayın.",
        )

    base_settings = _normalize_upload_settings(
        {
            "copies": copies,
            "color": color,
            "duplex": duplex,
            "page_range": page_range,
            "paper_size": paper_size,
            "orientation": orientation,
            "nup": nup,
            "image_filter": image_filter,
            "rotation": rotation,
            "crop_box": crop_box,
            "layout_mode": layout_mode,
        }
    )

    parsed_file_settings: list[dict[str, Any]] | None = None
    per_file_passwords: list[str | None] | None = None
    if file_settings is not None and file_settings.strip():
        try:
            raw_file_settings = json.loads(file_settings)
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail=f"Invalid file_settings JSON: {exc}"
            ) from exc
        if not isinstance(raw_file_settings, list) or not all(
            isinstance(entry, dict) for entry in raw_file_settings
        ):
            raise HTTPException(
                status_code=400,
                detail="file_settings must be a JSON array of objects",
            )
        per_file_passwords = []
        for entry in raw_file_settings:
            raw_pw = entry.pop("password", None)
            if raw_pw is not None and not isinstance(raw_pw, str):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid password value in file_settings",
                )
            per_file_passwords.append(raw_pw if raw_pw else None)
        parsed_file_settings = [
            _normalize_upload_settings(entry, defaults=base_settings)
            for entry in raw_file_settings
        ]

    clean_bundle_id = (bundle_id or "").strip() or None
    if bundle_mode and clean_bundle_id is None:
        clean_bundle_id = uuid.uuid4().hex[:12]
    effective_bundle_id = clean_bundle_id

    # 3. Retrieve and read file(s) with a hard 30MB combined cap
    read_files_fn = _routes_attr("_read_upload_files", _read_upload_files)
    read_items = await read_files_fn(request, file)
    total_size = sum(len(content) for _, content in read_items)

    work_units = _build_upload_work_units(
        read_items=read_items,
        base_settings=base_settings,
        parsed_file_settings=parsed_file_settings,
        per_file_passwords=per_file_passwords,
        top_level_password=password,
        has_explicit_bundle=effective_bundle_id is not None,
    )
    if effective_bundle_id is None and parsed_file_settings and len(work_units) > 1:
        effective_bundle_id = uuid.uuid4().hex[:12]

    # 4. Quota reservation keyed by client IP (reusing slot when appending to owned bundle)
    client_ip = _routes_attr("get_effective_client_ip", get_effective_client_ip)(
        request
    )
    quota_reserved = False
    reserved_bundle_pending = 0

    def _release_bundle_pending() -> None:
        nonlocal reserved_bundle_pending
        if reserved_bundle_pending > 0 and effective_bundle_id is not None:
            rem = (
                state.bundle_pending_bytes.get(effective_bundle_id, 0)
                - reserved_bundle_pending
            )
            if rem > 0:
                state.bundle_pending_bytes[effective_bundle_id] = rem
            else:
                state.bundle_pending_bytes.pop(effective_bundle_id, None)
            reserved_bundle_pending = 0

    with state._bundle_quota_lock:
        existing_bundle_jobs = (
            state.store.get_bundle_jobs(effective_bundle_id)
            if effective_bundle_id is not None
            and hasattr(state.store, "get_bundle_jobs")
            else []
        )
        owns_existing_bundle = bool(existing_bundle_jobs) and any(
            state.job_clients.get(j.job_id) == client_ip for j in existing_bundle_jobs
        )

        if state.quota_manager is not None:
            if owns_existing_bundle and effective_bundle_id is not None:
                if total_size <= 0:
                    raise HTTPException(
                        status_code=429,
                        detail="Quota exceeded: Job size must be positive.",
                    )
                bundle_used_bytes = sum(
                    j.size for j in existing_bundle_jobs
                ) + state.bundle_pending_bytes.get(effective_bundle_id, 0)
                if bundle_used_bytes + total_size > state.quota_manager.max_bytes:
                    raise HTTPException(
                        status_code=429,
                        detail="Quota exceeded: Combined bundle size exceeds maximum allowed limit.",
                    )
                state.bundle_pending_bytes[effective_bundle_id] = (
                    state.bundle_pending_bytes.get(effective_bundle_id, 0) + total_size
                )
                reserved_bundle_pending = total_size
            else:
                try:
                    state.quota_manager.check_and_reserve(client_ip, total_size)
                    quota_reserved = True
                except Exception as exc:  # noqa: BLE001
                    raise HTTPException(
                        status_code=429, detail=f"Quota exceeded: {exc}"
                    )

    committed = False
    scrub_buffers: list[bytearray] = []
    prepared_items: list[
        tuple[str, bytes, str, int, int, int, int, dict[str, Any]]
    ] = []
    try:
        process_payload_fn = _routes_attr(
            "_process_uploaded_payload", _process_uploaded_payload
        )
        for unit in work_units:
            if unit["kind"] == "id_card":
                front_name, front_raw = unit["front"]
                front_buf = bytearray(front_raw)
                scrub_buffers.append(front_buf)

                back_buf: bytearray | None = None
                back_name: str | None = None
                if unit["back"] is not None:
                    back_name, back_raw = unit["back"]
                    back_buf = bytearray(back_raw)
                    scrub_buffers.append(back_buf)

                validate_id_card_image(front_buf, front_name, state.sanitizer)
                if back_buf is not None:
                    validate_id_card_image(
                        back_buf, back_name or "back.jpg", state.sanitizer
                    )

                front_cfg = unit["front_cfg"]
                back_cfg = unit["back_cfg"]

                from core.image_scanner import compose_id_card_pdf_in_ram

                try:
                    data = await asyncio.to_thread(
                        compose_id_card_pdf_in_ram,
                        front_buf,
                        back_buf,
                        image_filter=front_cfg["image_filter"],
                        front_rotation=front_cfg["rotation"],
                        back_rotation=back_cfg["rotation"] if back_cfg else 0,
                        front_crop_box=front_cfg["crop_box"],
                        back_crop_box=back_cfg["crop_box"] if back_cfg else None,
                        auto_landscape=True,
                    )
                except ValueError as exc:
                    raise HTTPException(
                        status_code=400,
                        detail="Kimlik fotokopisi modunda yalnızca görsel (JPG/PNG) dosyaları kullanılabilir.",
                    ) from exc

                id_job_cfg = dict(front_cfg)
                id_job_cfg["duplex"] = False
                id_job_cfg["nup"] = 1
                id_job_cfg["paper_size"] = "A4"
                id_job_cfg["orientation"] = "portrait"
                id_job_cfg["page_range"] = "all"

                filename = "Kimlik_Fotokopisi.pdf"
                file_type = "pdf"
                pages = 1
                color_pages, bw_pages, total_faces = await asyncio.to_thread(
                    _compute_sheet_breakdown,
                    file_type="pdf",
                    data=data,
                    pages=1,
                    color=id_job_cfg["color"],
                    duplex=False,
                    page_range="all",
                    nup=1,
                )
                prepared_items.append(
                    (
                        filename,
                        data,
                        file_type,
                        pages,
                        color_pages,
                        bw_pages,
                        total_faces,
                        id_job_cfg,
                    )
                )
            else:
                group_items = unit["items"]
                item_cfg = unit["cfg"]
                item_pw = unit["item_pw"]
                group_passwords = unit["passwords"]
                try:
                    filename, data, file_type, pages = await asyncio.to_thread(
                        process_payload_fn,
                        group_items,
                        item_cfg["page_range"],
                        state.sanitizer,
                        image_filter=item_cfg["image_filter"],
                        rotation=item_cfg["rotation"],
                        crop_box=item_cfg["crop_box"],
                        password=item_pw,
                        passwords=group_passwords,
                    )
                except (PDFPasswordRequiredError, PDFInvalidPasswordError) as exc:
                    if len(work_units) > 1 or unit.get("is_split_bundle"):
                        exc.file_index = unit["first_index"]  # type: ignore[attr-defined]
                        exc.filename = _safe_upload_filename(group_items[0][0])  # type: ignore[attr-defined]
                    raise
                color_pages, bw_pages, total_faces = await asyncio.to_thread(
                    _compute_sheet_breakdown,
                    file_type=file_type,
                    data=data,
                    pages=pages,
                    color=item_cfg["color"],
                    duplex=item_cfg["duplex"],
                    page_range=item_cfg["page_range"],
                    nup=item_cfg["nup"],
                )
                prepared_items.append(
                    (
                        filename,
                        data,
                        file_type,
                        pages,
                        color_pages,
                        bw_pages,
                        total_faces,
                        item_cfg,
                    )
                )

        created_jobs: list[Any] = []
        created_summaries: list[dict[str, Any]] = []
        with state._bundle_quota_lock:
            for (
                filename,
                data,
                file_type,
                pages,
                color_pages,
                bw_pages,
                total_faces,
                item_cfg,
            ) in prepared_items:
                try:
                    job = state.store.add_job(
                        filename=filename,
                        data=data,
                        copies=item_cfg["copies"],
                        color=item_cfg["color"],
                        page_range=item_cfg["page_range"],
                        file_type=file_type,
                        duplex=item_cfg["duplex"],
                        color_pages=color_pages,
                        bw_pages=bw_pages,
                        paper_size=item_cfg["paper_size"],
                        orientation=item_cfg["orientation"],
                        nup=item_cfg["nup"],
                        total_faces=total_faces,
                        bundle_id=effective_bundle_id,
                    )
                except RuntimeError as exc:
                    for created in created_jobs:
                        state.store.shred_job(created.job_id)
                        state.job_pages.pop(created.job_id, None)
                        state.job_clients.pop(created.job_id, None)
                    raise HTTPException(status_code=429, detail=str(exc)) from exc
                job.pages = pages
                state.job_pages[job.job_id] = pages
                state.job_clients[job.job_id] = client_ip

                summary = {
                    "job_id": job.job_id,
                    "tag": job.tag,
                    "bundle_id": getattr(job, "bundle_id", None),
                    "filename": job.filename,
                    "pages": pages,
                    "copies": job.copies,
                    "color": job.color,
                    "duplex": job.duplex,
                    "color_pages": job.color_pages,
                    "bw_pages": job.bw_pages,
                    "total_faces": getattr(job, "total_faces", total_faces),
                    "total_sheets": job.color_pages + job.bw_pages,
                    "page_range": job.page_range,
                    "paper_size": job.paper_size,
                    "orientation": job.orientation,
                    "nup": job.nup,
                    "is_vip": getattr(job, "is_vip", False),
                    "order_index": getattr(job, "order_index", 0),
                }
                created_jobs.append(job)
                created_summaries.append(summary)
            _release_bundle_pending()
            committed = True

        status_token = state.customer_status_tracker.register_order(
            tag=created_jobs[0].tag,
            job_ids=[j.job_id for j in created_jobs],
            bundle_id=effective_bundle_id,
        )

        # 8. Broadcast to kiosk
        for summary in created_summaries:
            await state.ws_manager.broadcast_json(
                {
                    "event": "job_added",
                    **summary,
                }
            )

        await state.notify_customer_status_subscribers()

        # 8b. Auto-pilot auto-print hook if active
        if state.autopilot.is_active:
            exec_fn = _routes_attr("execute_print_job", execute_print_job)
            if not state.autopilot.has_handler():
                state.autopilot.set_print_handler(
                    lambda jid: exec_fn(jid, printer="auto", is_autopilot=True)
                )
            for job in created_jobs:
                try:
                    auto_res = state.autopilot.process_job(job.job_id)
                    if inspect.isawaitable(auto_res):
                        await auto_res
                except Exception as auto_err:  # noqa: BLE001
                    logger.error(
                        "Auto-pilot failed to print incoming job %s: %s",
                        job.job_id,
                        auto_err,
                    )
            await state.ws_manager.broadcast_json(
                {
                    "event": "autopilot_status",
                    **state.autopilot.get_status(),
                }
            )

        first = created_summaries[0]
        response_payload: dict[str, Any] = {
            "job_id": first["job_id"],
            "tag": first["tag"],
            "bundle_id": first["bundle_id"],
            "pages": sum(int(s["pages"] or 0) for s in created_summaries),
            "color_pages": sum(int(s["color_pages"] or 0) for s in created_summaries),
            "bw_pages": sum(int(s["bw_pages"] or 0) for s in created_summaries),
            "total_faces": sum(int(s["total_faces"] or 0) for s in created_summaries),
            "total_sheets": sum(int(s["total_sheets"] or 0) for s in created_summaries),
            "copies": first["copies"],
            "color": first["color"],
            "duplex": first["duplex"],
            "page_range": first["page_range"],
            "paper_size": first["paper_size"],
            "orientation": first["orientation"],
            "nup": first["nup"],
            "is_vip": first["is_vip"],
            "order_index": first["order_index"],
            "status_token": status_token,
        }
        if len(created_summaries) > 1:
            response_payload["jobs"] = created_summaries
        return response_payload

    except PDFPasswordRequiredError as exc:
        prepared_items.clear()
        return JSONResponse(
            status_code=422,
            content={
                "detail": str(exc),
                "error_code": "PDF_PASSWORD_REQUIRED",
                "file_index": getattr(exc, "file_index", 0),
                "filename": getattr(exc, "filename", "document.pdf"),
            },
        )
    except PDFInvalidPasswordError as exc:
        prepared_items.clear()
        return JSONResponse(
            status_code=422,
            content={
                "detail": str(exc),
                "error_code": "PDF_INVALID_PASSWORD",
                "file_index": getattr(exc, "file_index", 0),
                "filename": getattr(exc, "filename", "document.pdf"),
            },
        )
    except Exception:
        prepared_items.clear()
        raise
    finally:
        for buf in scrub_buffers:
            _zeroize_bytearray(buf)
        scrub_buffers.clear()
        if per_file_passwords is not None:
            per_file_passwords.clear()
        password = None
        if not committed and quota_reserved and state.quota_manager is not None:
            try:
                state.quota_manager.release(client_ip)
            except Exception as rel_exc:  # noqa: BLE001
                logger.debug("Quota release failed on upload error: %s", rel_exc)
        if reserved_bundle_pending > 0:
            with state._bundle_quota_lock:
                _release_bundle_pending()


@router.get("/public/job-status", response_model=None)
async def get_public_job_status(
    response: Response,
    token: str = Query(..., min_length=16, max_length=128),
) -> dict[str, Any] | JSONResponse:
    """Return anonymous live queue status snapshot for a capability status_token."""
    response.headers["Cache-Control"] = "no-store"
    state = _routes_attr("get_state", get_state)()
    snapshot = state.customer_status_tracker.get_snapshot(token, state.store)
    if snapshot is None:
        return JSONResponse(
            status_code=404,
            content={"detail": "Sıra kaydı bulunamadı veya süresi doldu."},
            headers={"Cache-Control": "no-store"},
        )
    return snapshot


@router.get("/jobs")
async def list_jobs() -> list[dict[str, Any]]:
    """List queued print jobs metadata with strictly zero payload exposure."""
    state = _routes_attr("get_state", get_state)()
    now = time.time()
    return [_serialize_job(job, state, now) for job in state.store.list_jobs()]


@router.get("/bundles")
async def list_bundles() -> list[dict[str, Any]]:
    """List queued bundles grouped by bundle_id with enriched job metadata and zero payload exposure."""
    state = _routes_attr("get_state", get_state)()
    now = time.time()
    groups = state.store.list_bundles()
    enriched: list[dict[str, Any]] = []
    for group in groups:
        jobs_meta = [_serialize_job(j, state, now) for j in group.get("jobs", [])]
        total_pages = sum(int(j.get("pages") or 0) for j in jobs_meta)
        total_color_pages = sum(int(j.get("color_pages") or 0) for j in jobs_meta)
        total_bw_pages = sum(int(j.get("bw_pages") or 0) for j in jobs_meta)
        total_sheets = sum(int(j.get("total_sheets") or 0) for j in jobs_meta)
        first_copies = int(jobs_meta[0].get("copies", 1)) if jobs_meta else 1
        filenames = [
            str(j.get("filename") or "") for j in jobs_meta if j.get("filename")
        ]
        display_filename = (
            filenames[0]
            if len(filenames) == 1
            else (f"{filenames[0]} (+{len(filenames) - 1})" if filenames else "")
        )
        enriched.append(
            {
                "bundle_id": group.get("bundle_id"),
                "tag": group.get("tag"),
                "is_vip": bool(group.get("is_vip", False)),
                "count": len(jobs_meta),
                "created_at": group.get("created_at"),
                "age": max(0, int(now - float(group.get("created_at", now)))),
                "filename": display_filename,
                "pages": total_pages,
                "color_pages": total_color_pages,
                "bw_pages": total_bw_pages,
                "total_sheets": total_sheets,
                "copies": first_copies,
                "jobs": jobs_meta,
            }
        )
    return enriched


@router.post("/kiosk/bundles/{bundle_id}/print")
@router.post("/bundles/{bundle_id}/print")
async def print_bundle(
    bundle_id: str, body: PrintRequest | None = None
) -> dict[str, Any]:
    """Print every job in a bundle in queue order and zeroize all payloads."""
    state = _routes_attr("get_state", get_state)()
    bundle_jobs = state.store.get_bundle_jobs(bundle_id)
    if not bundle_jobs:
        raise HTTPException(status_code=404, detail="Bundle not found")

    tag = bundle_jobs[0].tag
    printer = body.printer if body and body.printer is not None else "auto"
    payment_method = body.payment_method if body and body.payment_method else "cash"
    has_explicit_price = body is not None and body.price is not None

    exec_fn = _routes_attr("execute_print_job", execute_print_job)
    results: list[dict[str, Any]] = []
    for idx, job in enumerate(bundle_jobs):
        job_price = (
            (float(body.price) if idx == 0 else 0.0)
            if has_explicit_price and body is not None and body.price is not None
            else None
        )
        res = await exec_fn(
            job_id=job.job_id,
            printer=printer,
            price=job_price,
            payment_method=payment_method,
        )
        results.append(res)

    return {
        "status": "printed",
        "bundle_id": bundle_id,
        "tag": tag,
        "printed_count": len(results),
        "results": results,
    }


@router.delete("/bundles/{bundle_id}")
async def cancel_bundle(bundle_id: str) -> dict[str, Any]:
    """Cancel and immediately shred all jobs in a bundle from volatile RAM."""
    state = _routes_attr("get_state", get_state)()
    bundle_jobs = state.store.get_bundle_jobs(bundle_id)
    if not bundle_jobs:
        raise HTTPException(status_code=404, detail="Bundle not found")

    tag = bundle_jobs[0].tag
    job_ids = [j.job_id for j in bundle_jobs]
    count = state.store.shred_bundle(bundle_id)
    if count == 0:
        raise HTTPException(status_code=404, detail="Bundle not found")

    for bjob in bundle_jobs:
        try:
            c_copies = max(1, getattr(bjob, "copies", 1))
            c_mono = getattr(bjob, "bw_pages", 0) * c_copies
            c_color = getattr(bjob, "color_pages", 0) * c_copies
            c_total = c_mono + c_color
            if c_total == 0:
                c_total = (getattr(bjob, "pages", 1) or 1) * c_copies
                if getattr(bjob, "color", False):
                    c_color = c_total
                else:
                    c_mono = c_total
            state.accounting.record_transaction(
                job_id=bjob.job_id,
                tag=bjob.tag,
                mono_sheets=c_mono,
                color_sheets=c_color,
                total_sheets=c_total,
                price=0.0,
                payment_method="cash",
                pages=getattr(bjob, "pages", 1) or 1,
                duplex=bool(getattr(bjob, "duplex", False)),
                copies=c_copies,
                status="cancelled",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Accounting record failed during bundle cancel for %s: %s",
                bjob.job_id,
                exc,
            )

    for jid in job_ids:
        state.customer_status_tracker.mark_cancelled(jid)
    await state.notify_customer_status_subscribers()

    released_clients: set[str] = set()
    for jid in job_ids:
        client_id = state.job_clients.pop(jid, None)
        if client_id:
            released_clients.add(client_id)
        state.job_pages.pop(jid, None)

    if state.quota_manager is not None:
        for cid in released_clients:
            try:
                state.quota_manager.release(cid)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Quota release failed during bundle cancel: %s", exc)

    for jid in job_ids:
        await state.ws_manager.broadcast_json(
            {
                "event": "job_cancelled",
                "tag": tag,
                "job_id": jid,
                "bundle_id": bundle_id,
            }
        )

    await state.ws_manager.broadcast_json(
        {
            "event": "bundle_cancelled",
            "bundle_id": bundle_id,
            "tag": tag,
            "job_ids": job_ids,
            "shredded_count": count,
        }
    )

    return {
        "status": "cancelled",
        "bundle_id": bundle_id,
        "shredded_count": count,
    }


@router.post("/kiosk/bundles/{bundle_id}/vip")
async def set_bundle_vip_route(
    bundle_id: str, body: JobVipRequest | None = None
) -> dict[str, Any]:
    """Update VIP priority status for all jobs in a bundle and broadcast queue reorder."""
    state = _routes_attr("get_state", get_state)()
    is_vip = body.is_vip if body is not None else True
    updated = state.store.set_bundle_vip(bundle_id, is_vip)
    if not updated:
        raise HTTPException(status_code=404, detail="Bundle not found")

    await state.notify_customer_status_subscribers()
    tag = updated[0].tag
    queue_order = [j.job_id for j in state.store.list_jobs()]
    await state.ws_manager.broadcast_json(
        {
            "event": "queue_reordered",
            "bundle_id": bundle_id,
            "tag": tag,
            "is_vip": is_vip,
            "queue": queue_order,
        }
    )

    now = time.time()
    jobs_meta = [_serialize_job(j, state, now) for j in updated]
    return {
        "status": "ok",
        "bundle_id": bundle_id,
        "tag": tag,
        "is_vip": is_vip,
        "count": len(jobs_meta),
        "jobs": jobs_meta,
        "queue": queue_order,
    }


@router.post("/jobs/{job_id}/print")
@router.post("/kiosk/jobs/{job_id}/print")
async def print_job(job_id: str, body: PrintRequest | None = None) -> dict[str, Any]:
    """Send print job to target printer and guarantee in-memory zeroization upon finish."""
    exec_fn = _routes_attr("execute_print_job", execute_print_job)
    return await exec_fn(
        job_id=job_id,
        printer=body.printer if body and body.printer is not None else "auto",
        price=body.price if body else None,
        payment_method=body.payment_method if body and body.payment_method else "cash",
    )


@router.post("/kiosk/jobs/print-batch")
async def print_jobs_batch_route(
    body: BatchPrintRequest | None = None,
) -> dict[str, Any]:
    """Batch print queued jobs by target ('next', 'all', tag, index) or list of job IDs."""
    state = _routes_attr("get_state", get_state)()
    req = body or BatchPrintRequest()
    queued = state.store.list_jobs()

    target_jobs: list[Any] = []
    target_spec = (req.target or "").strip()

    if target_spec.lower() == "next":
        if queued:
            target_jobs = [queued[0]]
    elif target_spec.lower() == "all" or (req.job_ids is None and not target_spec):
        target_jobs = list(queued)
    elif target_spec:
        # Check tag match (e.g. "#01" or "01" or "ABC")
        tag_jobs: list[Any] = []
        if hasattr(state.store, "get_jobs_by_tag"):
            tag_jobs = state.store.get_jobs_by_tag(target_spec)
            if not tag_jobs and not target_spec.startswith("#"):
                tag_jobs = state.store.get_jobs_by_tag(f"#{target_spec}")
        else:
            found = state.store.get_job_by_tag(target_spec)
            if not found and not target_spec.startswith("#"):
                found = state.store.get_job_by_tag(f"#{target_spec}")
            if found:
                tag_jobs = [found]

        if tag_jobs:
            target_jobs = tag_jobs
        elif target_spec.isdigit():
            # 1-based index in queue
            idx = int(target_spec) - 1
            if 0 <= idx < len(queued):
                target_jobs = [queued[idx]]
        else:
            # Try as job_id
            found = state.store.get_job(target_spec)
            if found:
                target_jobs = [found]
    elif req.job_ids:
        for jid in req.job_ids:
            j = state.store.get_job(jid)
            if j:
                target_jobs.append(j)

    exec_fn = _routes_attr("execute_print_job", execute_print_job)
    extra_kwargs: dict[str, Any] = {}
    try:
        sig = inspect.signature(exec_fn)
        params = sig.parameters
        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        if has_var_kw or "payment_method" in params:
            extra_kwargs["payment_method"] = req.payment_method or "cash"
        if (has_var_kw or "unit_price_bw" in params) and req.unit_price_bw is not None:
            extra_kwargs["unit_price_bw"] = req.unit_price_bw
        if (
            has_var_kw or "unit_price_color" in params
        ) and req.unit_price_color is not None:
            extra_kwargs["unit_price_color"] = req.unit_price_color
    except (ValueError, TypeError):
        pass

    printed_ids: list[str] = []
    for j in target_jobs:
        try:
            await exec_fn(j.job_id, printer=req.printer, **extra_kwargs)
            printed_ids.append(j.job_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Batch print failed for job %s: %s", j.job_id, exc)

    return {
        "status": "printed",
        "printed_count": len(printed_ids),
        "job_ids": printed_ids,
    }


@router.delete("/jobs/{job_id}")
async def cancel_job(job_id: str) -> dict[str, Any]:
    """Cancel and immediately shred a queued print job from memory."""
    state = _routes_attr("get_state", get_state)()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    tag = job.tag
    job_bundle_id = getattr(job, "bundle_id", None)
    try:
        c_copies = max(1, getattr(job, "copies", 1))
        c_mono = getattr(job, "bw_pages", 0) * c_copies
        c_color = getattr(job, "color_pages", 0) * c_copies
        c_total = c_mono + c_color
        if c_total == 0:
            c_total = (getattr(job, "pages", 1) or 1) * c_copies
            if getattr(job, "color", False):
                c_color = c_total
            else:
                c_mono = c_total
        state.accounting.record_transaction(
            job_id=job_id,
            tag=tag,
            mono_sheets=c_mono,
            color_sheets=c_color,
            total_sheets=c_total,
            price=0.0,
            payment_method="cash",
            pages=getattr(job, "pages", 1) or 1,
            duplex=bool(getattr(job, "duplex", False)),
            copies=c_copies,
            status="cancelled",
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Accounting record failed during job cancel for %s: %s", job_id, exc
        )
    state.store.shred_job(job_id)
    state.customer_status_tracker.mark_cancelled(job_id)
    await state.notify_customer_status_subscribers()
    client_id = state.job_clients.pop(job_id, None)
    _release_quota_if_bundle_done(state, client_id, job_bundle_id)
    state.job_pages.pop(job_id, None)

    await state.ws_manager.broadcast_json(
        {
            "event": "job_cancelled",
            "tag": tag,
            "job_id": job_id,
        }
    )

    return {
        "status": "cancelled",
        "job_id": job_id,
        "tag": tag,
    }


@router.post("/kiosk/jobs/{job_id}/vip")
async def set_job_vip_route(
    job_id: str, body: JobVipRequest | None = None
) -> dict[str, Any]:
    """Mark or unmark a job as VIP and broadcast reordered queue to kiosks."""
    state = _routes_attr("get_state", get_state)()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    is_vip = body.is_vip if body is not None else True
    state.store.set_job_vip(job_id, is_vip)
    await state.notify_customer_status_subscribers()

    # Broadcast WebSocket notification
    await state.ws_manager.broadcast_json(
        {
            "event": "job_reordered",
            "job_id": job_id,
            "is_vip": is_vip,
            "queue": [j.job_id for j in state.store.list_jobs()],
        }
    )

    return {
        "status": "ok",
        "job_id": job_id,
        "is_vip": is_vip,
        "queue": [j.job_id for j in state.store.list_jobs()],
    }


@router.post("/kiosk/jobs/{job_id}/move")
async def move_job_route(job_id: str, body: JobMoveRequest) -> dict[str, Any]:
    """Move a job up or down in the print queue."""
    state = _routes_attr("get_state", get_state)()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    direction = (body.direction or "").strip().lower()
    if direction not in ("up", "down"):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid direction '{body.direction}'. Must be 'up' or 'down'.",
        )

    success = state.store.move_job(job_id, direction)
    if success:
        await state.notify_customer_status_subscribers()

    # Broadcast WebSocket notification
    await state.ws_manager.broadcast_json(
        {
            "event": "job_reordered",
            "job_id": job_id,
            "direction": direction,
            "queue": [j.job_id for j in state.store.list_jobs()],
        }
    )

    return {
        "status": "ok",
        "job_id": job_id,
        "moved": success,
        "queue": [j.job_id for j in state.store.list_jobs()],
    }


@router.post("/kiosk/jobs/reorder")
async def reorder_jobs_route(body: JobReorderRequest) -> dict[str, Any]:
    """Reorder print queue according to the given list of job IDs."""
    state = _routes_attr("get_state", get_state)()
    if not body.job_ids:
        raise HTTPException(status_code=400, detail="job_ids list cannot be empty")

    success = state.store.reorder_jobs(body.job_ids)
    if success:
        await state.notify_customer_status_subscribers()
    if not success:
        raise HTTPException(
            status_code=404,
            detail="None of the specified job IDs were found in queue",
        )

    # Broadcast WebSocket notification
    await state.ws_manager.broadcast_json(
        {
            "event": "job_reordered",
            "queue": [j.job_id for j in state.store.list_jobs()],
        }
    )

    return {
        "status": "ok",
        "queue": [j.job_id for j in state.store.list_jobs()],
    }


@router.patch("/kiosk/jobs/{job_id}/settings")
@router.post("/kiosk/jobs/{job_id}/settings")
async def update_kiosk_job_settings_route(
    job_id: str,
    body: JobSettingsUpdateRequest,
) -> dict[str, Any]:
    """Update print settings for a queued job in RAM and broadcast to kiosks."""
    state = _routes_attr("get_state", get_state)()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    new_copies = body.copies if body.copies is not None else job.copies
    if new_copies < 1 or new_copies > 99:
        raise HTTPException(status_code=400, detail="Copies must be between 1 and 99")

    new_color = body.color if body.color is not None else job.color
    new_duplex = (
        body.duplex if body.duplex is not None else getattr(job, "duplex", True)
    )
    new_page_range = (
        body.page_range
        if body.page_range is not None
        else getattr(job, "page_range", "all")
    )
    new_page_range = (new_page_range or "all").strip()

    raw_orientation = (
        body.orientation
        if body.orientation is not None
        else getattr(job, "orientation", "auto")
    )
    new_orientation = (raw_orientation or "auto").strip().lower()
    if new_orientation not in {"auto", "portrait", "landscape"}:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported orientation: {raw_orientation}",
        )

    raw_paper_size = (
        body.paper_size
        if body.paper_size is not None
        else getattr(job, "paper_size", "A4")
    )
    new_paper_size = (raw_paper_size or "A4").strip().upper()
    if new_paper_size not in {"A4", "A3"}:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported paper_size: {raw_paper_size}",
        )

    raw_nup = body.nup if body.nup is not None else getattr(job, "nup", 1)
    try:
        new_nup = int(raw_nup)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {raw_nup}")
    if new_nup not in {1, 2, 4}:
        raise HTTPException(status_code=400, detail=f"Unsupported nup value: {new_nup}")

    pages = getattr(job, "pages", None) or state.job_pages.get(job.job_id) or 1
    file_type = getattr(job, "file_type", "")
    payload_buf: bytearray | None = None

    try:
        payload_buf = job.decrypt_payload()
        # Validate page_range and recalculate color/bw sheets
        from core.pdf_engine import (
            PdfPolicyError,
            analyze_pdf_color_pages,
            is_image_color,
            parse_page_range,
        )

        try:
            selected_indices = parse_page_range(new_page_range, pages)
        except PdfPolicyError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"PDF validation error: {exc}",
            ) from exc

        sides_per_sheet = 2 if new_duplex else 1
        sheet_capacity = new_nup * sides_per_sheet
        total_faces = (len(selected_indices) + new_nup - 1) // new_nup

        def _recompute_settings_breakdown() -> tuple[int, int, int]:
            local_color = 0
            local_bw = 0
            local_faces = total_faces
            if file_type == "pdf" or payload_buf.startswith(b"%PDF-"):
                if not new_color:
                    page_is_color = [False] * len(selected_indices)
                else:
                    analysis = analyze_pdf_color_pages(
                        payload_buf, page_indices=selected_indices
                    )
                    page_is_color = analysis.get(
                        "page_is_color", [True] * len(selected_indices)
                    )
                for c_idx in range(0, len(page_is_color), sheet_capacity):
                    chunk = page_is_color[c_idx : c_idx + sheet_capacity]
                    if new_color and any(chunk):
                        local_color += 1
                    else:
                        local_bw += 1
            elif file_type in ("png", "jpg", "jpeg", "webp"):
                local_faces = 1
                if not new_color:
                    local_color = 0
                    local_bw = 1
                else:
                    is_col = is_image_color(payload_buf)
                    local_color = 1 if is_col else 0
                    local_bw = 0 if is_col else 1
            else:
                total_sheets = (
                    len(selected_indices) + sheet_capacity - 1
                ) // sheet_capacity
                if not new_color:
                    local_color = 0
                    local_bw = total_sheets
                else:
                    local_color = total_sheets
                    local_bw = 0
            return local_color, local_bw, local_faces

        color_pages, bw_pages, total_faces = await asyncio.to_thread(
            _recompute_settings_breakdown
        )
    finally:
        _zeroize_bytearray(payload_buf)

    updated_job = state.store.update_job_settings(
        job_id,
        copies=new_copies,
        color=new_color,
        duplex=new_duplex,
        page_range=new_page_range,
        orientation=new_orientation,
        paper_size=new_paper_size,
        nup=new_nup,
        color_pages=color_pages,
        bw_pages=bw_pages,
        total_faces=total_faces,
    )
    if updated_job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    result_payload = {
        "status": "ok",
        "job_id": updated_job.job_id,
        "tag": updated_job.tag,
        "filename": updated_job.filename,
        "pages": pages,
        "copies": updated_job.copies,
        "color": updated_job.color,
        "duplex": updated_job.duplex,
        "page_range": updated_job.page_range,
        "paper_size": updated_job.paper_size,
        "orientation": updated_job.orientation,
        "nup": updated_job.nup,
        "color_pages": updated_job.color_pages,
        "bw_pages": updated_job.bw_pages,
        "total_faces": updated_job.total_faces,
        "total_sheets": updated_job.color_pages + updated_job.bw_pages,
        "is_vip": getattr(updated_job, "is_vip", False),
        "order_index": getattr(updated_job, "order_index", 0),
    }

    await state.ws_manager.broadcast_json(
        {
            "event": "job_updated",
            **result_payload,
        }
    )

    return result_payload
