"""REST API routes for ZeroPrint server."""

from __future__ import annotations

import inspect
import logging
import socket
import time
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from core.sanitizer import FileSanitizer, SecurityViolationError
from server.state import get_state
from spooler.win_spooler import resolve_target_printer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

MAX_FILE_SIZE = 30 * 1024 * 1024  # 30 MB hard limit


class PrintRequest(BaseModel):
    printer: str = "auto"
    price: float | None = None
    payment_method: str = "cash"


class KioskConfigRequest(BaseModel):
    public_base_url: str | None = None


class SuppliesResetRequest(BaseModel):
    item: str = "all"
    capacity: int | None = Field(default=None, gt=0)


class JobVipRequest(BaseModel):
    is_vip: bool = True


class JobMoveRequest(BaseModel):
    direction: str  # "up" | "down"


class JobReorderRequest(BaseModel):
    job_ids: list[str]


class AutopilotStartRequest(BaseModel):
    duration_minutes: int = 60


class BatchPrintRequest(BaseModel):
    job_ids: list[str] | None = None
    target: str | None = None
    printer: str = "auto"


class NlpParseRequest(BaseModel):
    prompt: str
    job_id: str | None = None


class JobSettingsUpdateRequest(BaseModel):
    copies: int | None = None
    color: bool | None = None
    duplex: bool | None = None
    page_range: str | None = None
    orientation: str | None = None
    paper_size: str | None = None
    nup: int | None = None
    prompt: str | None = None


@router.get("/health")
async def health_check() -> dict[str, Any]:
    """Health check endpoint indicating server and zero-trace operational status."""
    return {
        "status": "ok",
        "service": "ZeroPrint",
        "mode": "zero-trace",
    }


@router.get("/status")
async def queue_status() -> dict[str, Any]:
    """Return active queue metadata and TTL parameters."""
    state = get_state()
    return {
        "active_jobs": len(state.store.list_jobs()),
        "ttl_seconds": 180,
    }


def get_local_lan_ip() -> str:
    """Detect the local LAN IPv4 address using an outbound UDP socket probe."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            return str(ip) if ip else "127.0.0.1"
    except Exception:
        return "127.0.0.1"


@router.get("/kiosk/tunnel")
async def get_kiosk_tunnel(response: Response) -> dict[str, Any]:
    """Lightweight tunnel status so the kiosk can refresh a stale QR quickly."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    state = get_state()
    return {"public_base_url": state.public_base_url}


@router.get("/kiosk/qr")
async def get_kiosk_qr(request: Request, response: Response) -> dict[str, Any]:
    """Generate dynamic QR token and base64 QR image for mobile pairing."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"

    state = get_state()
    token = state.qr_manager.current_token()
    remaining = state.qr_manager.seconds_remaining()

    lan_ip = get_local_lan_ip()
    parsed_base = request.base_url
    port = parsed_base.port or 8000
    station_url = f"http://{lan_ip}:{port}/station/"

    if state.public_base_url:
        mobile_url = f"{state.public_base_url.rstrip('/')}/mobile/?t={token}"
    else:
        if parsed_base.hostname in ("127.0.0.1", "localhost") and lan_ip != "127.0.0.1":
            parsed_base = parsed_base.replace(hostname=lan_ip)
        base_url = str(parsed_base).rstrip("/")
        mobile_url = f"{base_url}/mobile/?t={token}"

    qr_b64 = state.qr_manager.qr_png_base64(mobile_url)

    return {
        "token": token,
        "seconds_remaining": remaining,
        "qr_png_base64": qr_b64,
        "mobile_url": mobile_url,
        "lan_ip": lan_ip,
        "station_url": station_url,
        "public_base_url": state.public_base_url,
    }


@router.post("/kiosk/config")
async def update_kiosk_config(body: KioskConfigRequest) -> dict[str, Any]:
    """Configure or clear the public/tunnel base URL for dynamic QR generation."""
    state = get_state()
    raw_url = (body.public_base_url or "").strip()
    if raw_url:
        if not raw_url.startswith(("http://", "https://")):
            raise HTTPException(
                status_code=400,
                detail="public_base_url must start with http:// or https://",
            )
        state.public_base_url = raw_url.rstrip("/")
    else:
        state.public_base_url = None

    return {
        "status": "ok",
        "public_base_url": state.public_base_url,
    }


@router.get("/challenge")
async def get_challenge() -> dict[str, Any]:
    """Issue a new single-use Proof of Work challenge."""
    state = get_state()
    return state.pow_manager.generate_challenge()


async def _read_upload_files(
    request: Request, file: UploadFile | None
) -> list[tuple[str, bytes]]:
    """Read uploaded files into RAM enforcing MAX_FILE_SIZE limit."""
    form = await request.form()
    uploaded_raw = form.getlist("files") or form.getlist("file")
    uploaded_files = [
        f for f in uploaded_raw if hasattr(f, "read") and hasattr(f, "filename")
    ]
    if not uploaded_files and file is not None:
        uploaded_files = [file]

    if not uploaded_files:
        raise HTTPException(status_code=422, detail="No file uploaded")

    chunk_size = 64 * 1024
    read_items: list[tuple[str, bytes]] = []
    total_size = 0

    for upload_item in uploaded_files:
        content = bytearray()
        while True:
            chunk = await upload_item.read(chunk_size)
            if not chunk:
                break
            content.extend(chunk)
            if total_size + len(content) > MAX_FILE_SIZE:
                content.clear()
                raise HTTPException(
                    status_code=413,
                    detail="Dosya boyutu 30 MB sınırını aşıyor.",
                )
        total_size += len(content)
        read_items.append((upload_item.filename or "document", bytes(content)))

    return read_items


def _process_uploaded_payload(
    read_items: list[tuple[str, bytes]],
    page_range: str,
    sanitizer: FileSanitizer,
    image_filter: str = "original",
    rotation: int = 0,
    crop_box: Any = None,
) -> tuple[str, bytes, str, int]:
    """Validate magic bytes, convert Office documents to PDF, or merge multiple files in RAM."""
    if len(read_items) == 1:
        filename, data = read_items[0]

        # Magic bytes sanitizer (400/415)
        lower_fn = filename.lower().strip()
        if data.startswith(b"\x89PNG\r\n\x1a\n") and lower_fn.endswith(".png"):
            file_type = "png"
        elif data.startswith(b"\xff\xd8\xff") and lower_fn.endswith((".jpg", ".jpeg")):
            file_type = "jpg" if lower_fn.endswith(".jpg") else "jpeg"
        elif (
            data.startswith(b"RIFF")
            and len(data) >= 12
            and data[8:12] == b"WEBP"
            and lower_fn.endswith(".webp")
        ):
            file_type = "webp"
        else:
            try:
                file_type = sanitizer.validate_magic_bytes(data, filename)
            except SecurityViolationError as exc:
                msg = str(exc).lower()
                if "unsupported" in msg or "permitted" in msg:
                    raise HTTPException(status_code=415, detail=str(exc))
                raise HTTPException(status_code=400, detail=str(exc))

        pages: int | None = None
        if file_type == "pdf":
            try:
                from core.pdf_engine import inspect_pdf, parse_page_range

                pages = inspect_pdf(data)
                parse_page_range(page_range, pages)
            except Exception as exc:
                raise HTTPException(
                    status_code=400, detail=f"PDF validation error: {exc}"
                )
        elif file_type in ("png", "jpg", "jpeg", "webp"):
            pages = 1
            if (
                image_filter != "original"
                or rotation != 0
                or crop_box is not None
                or file_type == "webp"
            ):
                try:
                    from core.image_scanner import (
                        enhance_document_image,
                        parse_crop_box,
                    )

                    parsed_box = (
                        parse_crop_box(crop_box) if crop_box is not None else None
                    )
                    data = enhance_document_image(
                        data,
                        filter_mode=image_filter,
                        crop_box=parsed_box,
                        rotation=rotation,
                    )
                    if file_type == "webp":
                        file_type = (
                            "png"
                            if image_filter in ("bw_binarize", "grayscale")
                            else "jpeg"
                        )
                except ValueError as exc:
                    raise HTTPException(
                        status_code=400, detail=f"Image enhancement error: {exc}"
                    )
        elif file_type in ("docx", "pptx"):
            try:
                from core.office_converter import (
                    OfficeConversionError,
                    convert_office_to_pdf,
                )
                from core.pdf_engine import inspect_pdf, parse_page_range

                data = convert_office_to_pdf(data, file_type)
                file_type = "pdf"
                pages = inspect_pdf(data)
                parse_page_range(page_range, pages)
            except OfficeConversionError as exc:
                raise HTTPException(
                    status_code=400, detail=f"Office conversion error: {exc}"
                )
            except Exception as exc:
                raise HTTPException(
                    status_code=400, detail=f"PDF validation error: {exc}"
                )
        else:
            pages = 1

    else:
        # Multi-file upload: validate magic bytes for all items (PDF, PNG, JPG, JPEG, DOCX, PPTX)
        normalized_items: list[tuple[str, bytes]] = []
        for item_name, item_data in read_items:
            if not item_data:
                raise HTTPException(
                    status_code=400,
                    detail=f"File '{item_name}' is empty (0 bytes).",
                )

            for sig, desc in FileSanitizer.DANGEROUS_SIGNATURES:
                if item_data.startswith(sig):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Security violation: {desc} detected in '{item_name}'",
                    )

            lower_fn = (item_name or "").lower().strip()
            is_pdf = item_data.startswith(b"%PDF-")
            is_png = item_data.startswith(b"\x89PNG\r\n\x1a\n") and (
                not lower_fn or lower_fn.endswith(".png")
            )
            is_jpg = item_data.startswith(b"\xff\xd8\xff") and (
                not lower_fn or lower_fn.endswith((".jpg", ".jpeg"))
            )
            is_webp = (
                item_data.startswith(b"RIFF")
                and len(item_data) >= 12
                and item_data[8:12] == b"WEBP"
                and (not lower_fn or lower_fn.endswith(".webp"))
            )

            if is_pdf:
                if lower_fn.endswith(
                    (
                        ".exe",
                        ".dll",
                        ".so",
                        ".bin",
                        ".bat",
                        ".cmd",
                        ".vbs",
                        ".ps1",
                        ".sh",
                    )
                ):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Executable file extension disguised as PDF: '{item_name}'",
                    )
                normalized_items.append((item_name, item_data))
            elif is_png or is_jpg or is_webp:
                if (
                    image_filter != "original"
                    or rotation != 0
                    or crop_box is not None
                    or is_webp
                ):
                    try:
                        from core.image_scanner import (
                            enhance_document_image,
                            parse_crop_box,
                        )

                        parsed_box = (
                            parse_crop_box(crop_box) if crop_box is not None else None
                        )
                        item_data = enhance_document_image(
                            item_data,
                            filter_mode=image_filter,
                            crop_box=parsed_box,
                            rotation=rotation,
                        )
                    except ValueError as exc:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Image enhancement error in '{item_name}': {exc}",
                        )
                normalized_items.append((item_name, item_data))
            elif item_data.startswith(b"PK\x03\x04") and lower_fn.endswith(
                (".docx", ".pptx")
            ):
                try:
                    item_type = sanitizer.validate_magic_bytes(item_data, item_name)
                except SecurityViolationError as exc:
                    msg = str(exc).lower()
                    if "unsupported" in msg or "permitted" in msg:
                        raise HTTPException(status_code=415, detail=str(exc))
                    raise HTTPException(status_code=400, detail=str(exc))

                try:
                    from core.office_converter import (
                        OfficeConversionError,
                        convert_office_to_pdf,
                    )

                    converted_pdf = convert_office_to_pdf(item_data, item_type)
                    normalized_items.append((item_name, converted_pdf))
                except OfficeConversionError as exc:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Office conversion error in '{item_name}': {exc}",
                    )
            else:
                raise HTTPException(
                    status_code=415,
                    detail=f"Unsupported file format for document merge: '{item_name}' (only PDF, DOCX, PPTX, PNG, JPG/JPEG permitted)",
                )

        from core.pdf_engine import (
            PdfPolicyError,
            merge_documents_in_ram,
            parse_page_range,
        )

        try:
            filename, data, pages = merge_documents_in_ram(normalized_items)
            parse_page_range(page_range, pages)
        except PdfPolicyError as exc:
            raise HTTPException(status_code=400, detail=f"PDF validation error: {exc}")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"PDF merge error: {exc}")

        file_type = "pdf"

    return filename, data, file_type, pages or 1


@router.post("/preview")
async def preview_document(
    request: Request,
    file: UploadFile | None = File(None),
    token: str = Form(...),
    color: bool = Form(False),
    duplex: bool = Form(False),
    page_range: str = Form("all"),
    paper_size: str = Form("A4"),
    orientation: str = Form("auto"),
    nup: int = Form(1),
    max_preview_pages: int = Form(6),
    image_filter: str = Form("original"),
    rotation: int = Form(0),
    crop_box: str | None = Form(None),
) -> dict[str, Any]:
    """Generate in-RAM base64 visual sheet previews and color/bw breakdown without disk writes."""
    state = get_state()

    # 1. Verify dynamic QR token
    if not state.qr_manager.verify(token):
        raise HTTPException(
            status_code=403,
            detail="Karekodun süresi doldu veya geçersiz. Lütfen ekrandaki QR kodu tekrar okutun.",
        )

    # 2. Normalize and validate layout options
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
    read_items = await _read_upload_files(request, file)

    # 4. Validate magic bytes and convert/merge documents in RAM
    _filename, data, file_type, pages = _process_uploaded_payload(
        read_items,
        page_range,
        state.sanitizer,
        image_filter=norm_image_filter,
        rotation=norm_rotation,
        crop_box=parsed_crop_box,
    )

    # 5. Compute color/bw sheet breakdown
    sides_per_sheet = 2 if duplex else 1
    sheet_capacity = norm_nup * sides_per_sheet
    color_pages = 0
    bw_pages = 0
    total_faces = 1
    if file_type == "pdf":
        from core.pdf_engine import (
            analyze_pdf_color_pages,
            apply_print_layout_in_ram,
            extract_pages,
            parse_page_range,
            render_pdf_preview_base64,
        )

        selected_indices = parse_page_range(page_range, pages or 1)
        total_faces = (len(selected_indices) + norm_nup - 1) // norm_nup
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
        color_pages = color_sheets
        bw_pages = bw_sheets

        extracted_pdf = extract_pages(data, page_range=page_range)

    elif file_type in ("png", "jpg", "jpeg", "webp"):
        from core.pdf_engine import (
            apply_print_layout_in_ram,
            image_to_pdf_bytes,
            is_image_color,
            render_pdf_preview_base64,
        )

        total_faces = 1
        if not color:
            color_pages = 0
            bw_pages = 1
        else:
            is_col = is_image_color(data)
            color_pages = 1 if is_col else 0
            bw_pages = 0 if is_col else 1

        extracted_pdf = image_to_pdf_bytes(data)

    else:
        from core.pdf_engine import (
            apply_print_layout_in_ram,
            render_pdf_preview_base64,
        )

        total_faces = ((pages or 1) + norm_nup - 1) // norm_nup
        total_sheets = ((pages or 1) + sheet_capacity - 1) // sheet_capacity
        if not color:
            color_pages = 0
            bw_pages = total_sheets
        else:
            color_pages = total_sheets
            bw_pages = 0
        extracted_pdf = data

    # 6. Apply print layout (paper size, orientation, N-up)
    layout_pdf = apply_print_layout_in_ram(
        extracted_pdf,
        paper_size=norm_paper_size,
        orientation=norm_orientation,
        nup=norm_nup,
    )

    # 7. Render base64 preview thumbnails
    previews = render_pdf_preview_base64(
        layout_pdf,
        color=color,
        max_pages=max_pages_limit,
        dpi=96,
    )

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


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile | None = File(None),
    token: str = Form(...),
    pow_challenge: str = Form(...),
    pow_nonce: str = Form(...),
    copies: int = Form(1),
    color: bool = Form(False),
    duplex: bool = Form(False),
    page_range: str = Form("all"),
    paper_size: str = Form("A4"),
    orientation: str = Form("auto"),
    nup: int = Form(1),
    image_filter: str = Form("original"),
    rotation: int = Form(0),
    crop_box: str | None = Form(None),
) -> dict[str, Any]:
    """Accept and validate uploaded print document(s) entirely in volatile RAM."""
    state = get_state()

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
        except Exception:
            pow_valid = False

    if not pow_valid:
        raise HTTPException(
            status_code=403,
            detail="Güvenlik doğrulaması zaman aşımına uğradı, lütfen işlemi tekrarlayın.",
        )

    if copies < 1 or copies > 99:
        raise HTTPException(status_code=400, detail="Copies must be between 1 and 99")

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

    # 3. Retrieve and read file(s) with a hard 30MB combined cap
    read_items = await _read_upload_files(request, file)
    total_size = sum(len(content) for _, content in read_items)

    # 4. Quota reservation keyed by client IP
    client_ip = request.client.host if request.client else "127.0.0.1"
    try:
        state.quota_manager.check_and_reserve(client_ip, total_size)
    except Exception as exc:
        raise HTTPException(status_code=429, detail=f"Quota exceeded: {exc}")

    quota_reserved = True
    try:
        filename, data, file_type, pages = _process_uploaded_payload(
            read_items,
            page_range,
            state.sanitizer,
            image_filter=norm_image_filter,
            rotation=norm_rotation,
            crop_box=parsed_crop_box,
        )

        # Compute selected_indices and smart color / bw pages breakdown
        sides_per_sheet = 2 if duplex else 1
        sheet_capacity = norm_nup * sides_per_sheet
        color_pages = 0
        bw_pages = 0
        total_faces = 1
        if file_type == "pdf":
            from core.pdf_engine import analyze_pdf_color_pages, parse_page_range

            selected_indices = parse_page_range(page_range, pages or 1)
            total_faces = (len(selected_indices) + norm_nup - 1) // norm_nup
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
            color_pages = color_sheets
            bw_pages = bw_sheets
        elif file_type in ("png", "jpg", "jpeg", "webp"):
            from core.pdf_engine import is_image_color

            total_faces = 1
            if not color:
                color_pages = 0
                bw_pages = 1
            else:
                is_col = is_image_color(data)
                color_pages = 1 if is_col else 0
                bw_pages = 0 if is_col else 1
        else:
            total_faces = ((pages or 1) + norm_nup - 1) // norm_nup
            total_sheets = ((pages or 1) + sheet_capacity - 1) // sheet_capacity
            if not color:
                color_pages = 0
                bw_pages = total_sheets
            else:
                color_pages = total_sheets
                bw_pages = 0

        # 7. Store in ephemeral volatile memory
        job = state.store.add_job(
            filename=filename,
            data=data,
            copies=copies,
            color=color,
            page_range=page_range,
            file_type=file_type,
            duplex=duplex,
            color_pages=color_pages,
            bw_pages=bw_pages,
            paper_size=norm_paper_size,
            orientation=norm_orientation,
            nup=norm_nup,
            total_faces=total_faces,
        )
        job.pages = pages
        state.job_pages[job.job_id] = pages
        state.job_clients[job.job_id] = client_ip

        # 8. Broadcast to kiosk
        await state.ws_manager.broadcast_json(
            {
                "event": "job_added",
                "tag": job.tag,
                "filename": job.filename,
                "pages": pages,
                "copies": job.copies,
                "color": job.color,
                "duplex": job.duplex,
                "job_id": job.job_id,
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
        )

        # 8b. Auto-pilot auto-print hook if active
        if state.autopilot.is_active:
            if state.autopilot._print_handler is None:
                state.autopilot.set_print_handler(
                    lambda jid: execute_print_job(
                        jid, printer="auto", is_autopilot=True
                    )
                )
            try:
                auto_res = state.autopilot.process_job(job.job_id)
                if inspect.isawaitable(auto_res):
                    await auto_res
                await state.ws_manager.broadcast_json(
                    {
                        "event": "autopilot_status",
                        **state.autopilot.get_status(),
                    }
                )
            except Exception as auto_err:  # noqa: BLE001
                logger.error(
                    "Auto-pilot failed to print incoming job %s: %s",
                    job.job_id,
                    auto_err,
                )

        # 9. Return job_id and tag
        return {
            "job_id": job.job_id,
            "tag": job.tag,
            "pages": pages,
            "color_pages": job.color_pages,
            "bw_pages": job.bw_pages,
            "total_faces": total_faces,
            "total_sheets": job.color_pages + job.bw_pages,
            "copies": copies,
            "color": color,
            "duplex": duplex,
            "page_range": job.page_range,
            "paper_size": job.paper_size,
            "orientation": job.orientation,
            "nup": job.nup,
            "is_vip": getattr(job, "is_vip", False),
            "order_index": getattr(job, "order_index", 0),
        }

    except Exception:
        if quota_reserved and state.quota_manager is not None:
            try:
                state.quota_manager.release(client_ip)
            except Exception:
                pass
        raise


@router.get("/printers")
async def list_printers() -> list[dict[str, Any]]:
    """List available printers and their operational readiness."""
    state = get_state()
    printers = state.spooler.list_printers()
    result: list[dict[str, Any]] = []
    for p in printers:
        if isinstance(p, dict):
            result.append(p)
        else:
            result.append(
                {
                    "name": getattr(p, "name", ""),
                    "is_default": getattr(p, "is_default", False),
                    "status": getattr(p, "status", 0),
                    "is_ready": getattr(p, "is_ready", True),
                }
            )
    return result


@router.get("/jobs")
async def list_jobs() -> list[dict[str, Any]]:
    """List queued print jobs metadata with strictly zero payload exposure."""
    state = get_state()
    now = time.time()
    jobs = state.store.list_jobs()
    result: list[dict[str, Any]] = []
    for job in jobs:
        pages = getattr(job, "pages", None)
        if pages is None:
            pages = state.job_pages.get(job.job_id)
        result.append(
            {
                "job_id": job.job_id,
                "tag": job.tag,
                "filename": job.filename,
                "pages": pages,
                "copies": job.copies,
                "color": job.color,
                "duplex": getattr(job, "duplex", False),
                "age": max(0, int(now - job.created_at)),
                "color_pages": getattr(job, "color_pages", 0),
                "bw_pages": getattr(job, "bw_pages", 0),
                "total_faces": getattr(job, "total_faces", 0),
                "total_sheets": getattr(job, "color_pages", 0)
                + getattr(job, "bw_pages", 0),
                "page_range": getattr(job, "page_range", "all"),
                "paper_size": getattr(job, "paper_size", "A4"),
                "orientation": getattr(job, "orientation", "auto"),
                "nup": getattr(job, "nup", 1),
                "is_vip": getattr(job, "is_vip", False),
                "order_index": getattr(job, "order_index", 0),
            }
        )
    return result


async def execute_print_job(
    job_id: str,
    printer: str = "auto",
    price: float | None = None,
    payment_method: str = "cash",
    is_autopilot: bool = False,
) -> dict[str, Any]:
    """Execute printing of a queued job, record accounting/supplies, and zeroize memory."""
    state = get_state()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    tag = job.tag
    filename = job.filename
    copies = max(1, job.copies)
    page_range = job.page_range
    file_type = job.file_type

    try:
        from core.autopilot import select_best_printer_for_job

        pref_printer = printer if printer is not None else "auto"
        if is_autopilot or pref_printer in ("auto", "otomatik"):
            target_printer = select_best_printer_for_job(
                state.spooler, color=bool(job.color), preferred=pref_printer
            )
        else:
            target_printer = resolve_target_printer(state.spooler, pref_printer)

        payload_bytes = bytes(job.payload)
        if (
            file_type in ("docx", "pptx")
            or (filename and filename.lower().endswith((".docx", ".pptx")))
        ) and not payload_bytes.startswith(b"%PDF-"):
            from core.office_converter import convert_office_to_pdf

            ext_type = (
                file_type
                if file_type in ("docx", "pptx")
                else ("docx" if filename.lower().endswith(".docx") else "pptx")
            )
            payload_bytes = convert_office_to_pdf(payload_bytes, ext_type)

        is_pdf = (
            file_type in ("pdf", "docx", "pptx")
            or payload_bytes.startswith(b"%PDF-")
            or (filename and filename.lower().endswith((".pdf", ".docx", ".pptx")))
        )
        if is_pdf:
            try:
                from core.pdf_engine import apply_print_layout_in_ram, extract_pages

                print_bytes = extract_pages(payload_bytes, page_range=page_range)
                print_bytes = apply_print_layout_in_ram(
                    print_bytes,
                    paper_size=getattr(job, "paper_size", "A4"),
                    orientation=getattr(job, "orientation", "auto"),
                    nup=getattr(job, "nup", 1),
                )
            except Exception as exc:
                logger.error(
                    "PDF page extraction failed for job %s: %s",
                    job_id,
                    type(exc).__name__,
                )
                raise RuntimeError("PDF page extraction failed") from exc

            for _ in range(copies):
                try:
                    state.spooler.print_pdf(
                        target_printer,
                        filename,
                        print_bytes,
                        color=bool(job.color),
                        duplex=bool(getattr(job, "duplex", False)),
                        paper_size=getattr(job, "paper_size", "A4"),
                        orientation=getattr(job, "orientation", "auto"),
                    )
                except TypeError:
                    state.spooler.print_pdf(
                        target_printer,
                        filename,
                        print_bytes,
                        color=bool(job.color),
                        duplex=bool(getattr(job, "duplex", False)),
                    )
        elif file_type in ("png", "jpg", "jpeg", "webp"):
            from core.pdf_engine import apply_print_layout_in_ram, image_to_pdf_bytes

            pdf_bytes = image_to_pdf_bytes(payload_bytes)
            pdf_bytes = apply_print_layout_in_ram(
                pdf_bytes,
                paper_size=getattr(job, "paper_size", "A4"),
                orientation=getattr(job, "orientation", "auto"),
                nup=getattr(job, "nup", 1),
            )
            for _ in range(copies):
                try:
                    state.spooler.print_pdf(
                        target_printer,
                        filename,
                        pdf_bytes,
                        color=bool(job.color),
                        duplex=bool(getattr(job, "duplex", False)),
                        paper_size=getattr(job, "paper_size", "A4"),
                        orientation=getattr(job, "orientation", "auto"),
                    )
                except TypeError:
                    state.spooler.print_pdf(
                        target_printer,
                        filename,
                        pdf_bytes,
                        color=bool(job.color),
                        duplex=bool(getattr(job, "duplex", False)),
                    )
        else:
            print_bytes = payload_bytes
            for _ in range(copies):
                state.spooler.raw_print_bytes(target_printer, filename, print_bytes)

        # Record finalized transaction in accounting ledger
        copies_count = max(1, job.copies)
        mono_sheets = getattr(job, "bw_pages", 0) * copies_count
        color_sheets = getattr(job, "color_pages", 0) * copies_count
        total_sheets = mono_sheets + color_sheets
        if total_sheets == 0:
            total_sheets = (job.pages or 1) * copies_count
            if job.color:
                color_sheets = total_sheets
            else:
                mono_sheets = total_sheets

        paper_mult = 2 if getattr(job, "paper_size", "A4").upper() == "A3" else 1
        if price is not None and price >= 0:
            final_price = float(price)
        else:
            final_price = round(
                (mono_sheets * 1.50 + color_sheets * 5.00) * paper_mult, 2
            )

        payment_meth = payment_method or "cash"
        state.accounting.record_transaction(
            job_id=job_id,
            tag=tag,
            mono_sheets=mono_sheets,
            color_sheets=color_sheets,
            total_sheets=total_sheets,
            price=final_price,
            payment_method=payment_meth,
            pages=job.pages or 1,
        )

        # Deduct supplies in thread-safe tracker
        if hasattr(state, "supplies") and state.supplies is not None:
            state.supplies.record_print(
                mono_sheets=mono_sheets,
                color_sheets=color_sheets,
            )

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Spooler error for job %s: %s", job_id, type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail="Yazıcı belgeyi işleyemedi. Lütfen yazıcı bağlantısını ve kâğıt durumunu kontrol edin.",
        ) from exc
    finally:
        state.store.shred_job(job_id)
        client_id = state.job_clients.pop(job_id, None)
        if client_id and state.quota_manager is not None:
            try:
                state.quota_manager.release(client_id)
            except Exception:
                pass
        state.job_pages.pop(job_id, None)
        await state.ws_manager.broadcast_json(
            {
                "event": "job_printed",
                "tag": tag,
                "job_id": job_id,
            }
        )
        await state.ws_manager.broadcast_json(
            {
                "event": "job_done",
                "tag": tag,
                "job_id": job_id,
            }
        )

    return {
        "status": "printed",
        "job_id": job_id,
        "tag": tag,
    }


@router.post("/jobs/{job_id}/print")
@router.post("/kiosk/jobs/{job_id}/print")
async def print_job(job_id: str, body: PrintRequest | None = None) -> dict[str, Any]:
    """Send print job to target printer and guarantee in-memory zeroization upon finish."""
    return await execute_print_job(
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
    state = get_state()
    req = body or BatchPrintRequest()
    queued = state.store.list_jobs()

    target_jobs: list[Any] = []
    target_spec = (req.target or "").strip()

    if target_spec.lower() == "next":
        if queued:
            target_jobs = [queued[0]]
    elif target_spec.lower() == "all" or (not req.job_ids and not target_spec):
        target_jobs = list(queued)
    elif target_spec:
        # Check tag match (e.g. "#01" or "01" or "ABC")
        found = state.store.get_job_by_tag(target_spec)
        if not found and not target_spec.startswith("#"):
            found = state.store.get_job_by_tag(f"#{target_spec}")
        if found:
            target_jobs = [found]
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

    printed_ids: list[str] = []
    for j in target_jobs:
        try:
            await execute_print_job(j.job_id, printer=req.printer)
            printed_ids.append(j.job_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Batch print failed for job %s: %s", j.job_id, exc)

    return {
        "status": "printed",
        "printed_count": len(printed_ids),
        "job_ids": printed_ids,
    }


@router.get("/kiosk/autopilot/status")
async def get_autopilot_status_route() -> dict[str, Any]:
    """Return the current active status and remaining duration of Auto-Pilot mode."""
    state = get_state()
    return state.autopilot.get_status()


@router.post("/kiosk/autopilot/start")
async def start_autopilot_route(
    body: AutopilotStartRequest | None = None,
) -> dict[str, Any]:
    """Start Auto-Pilot mode for the specified duration and auto-print any waiting jobs."""
    state = get_state()
    req = body or AutopilotStartRequest()
    state.autopilot.start(duration_minutes=req.duration_minutes)

    # Register default print handler if not yet set
    state.autopilot.set_print_handler(
        lambda jid: execute_print_job(jid, printer="auto", is_autopilot=True)
    )

    # Process all existing jobs currently queued
    queued_jobs = list(state.store.list_jobs())
    for j in queued_jobs:
        try:
            res = state.autopilot.process_job(j.job_id)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Autopilot failed to process existing job %s: %s", j.job_id, exc
            )

    updated_status = state.autopilot.get_status()
    await state.ws_manager.broadcast_json(
        {
            "event": "autopilot_status",
            **updated_status,
        }
    )
    return {"status": "started", **updated_status}


@router.post("/kiosk/autopilot/stop")
async def stop_autopilot_route() -> dict[str, Any]:
    """Stop Auto-Pilot mode immediately."""
    state = get_state()
    status = state.autopilot.stop()
    await state.ws_manager.broadcast_json(
        {
            "event": "autopilot_status",
            **status,
        }
    )
    return {"status": "stopped", **status}


@router.delete("/jobs/{job_id}")
async def cancel_job(job_id: str) -> dict[str, Any]:
    """Cancel and immediately shred a queued print job from memory."""
    state = get_state()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    tag = job.tag
    state.store.shred_job(job_id)
    client_id = state.job_clients.pop(job_id, None)
    if client_id and state.quota_manager is not None:
        try:
            state.quota_manager.release(client_id)
        except Exception:
            pass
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


@router.get("/kiosk/accounting/report")
async def get_accounting_daily_report(date: str | None = None) -> dict[str, Any]:
    """Return daily financial summary, sheet counts, and 24h hourly distribution for Z-Report."""
    state = get_state()
    return state.accounting.get_daily_report(date)


@router.get("/kiosk/history")
@router.get("/jobs/history")
async def get_print_history(limit: int = 100) -> list[dict[str, Any]]:
    """Return past completed print jobs metadata strictly within volatile RAM."""
    state = get_state()
    return state.accounting.get_history(limit=limit)


@router.get("/kiosk/accounting/export")
async def export_accounting_report(
    format: str = "csv",
    date: str | None = None,
) -> Response:
    """Export accounting transactions ledger as CSV file."""
    state = get_state()
    norm_format = (format or "csv").lower().strip()
    if norm_format != "csv":
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported export format: {format}. Supported: 'csv'",
        )
    csv_content = state.accounting.export_csv(date)
    filename = f"z_report_{date or 'daily'}.csv"
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/kiosk/supplies")
async def get_kiosk_supplies() -> dict[str, Any]:
    """Return paper, toner supply levels and hardware alerts."""
    state = get_state()
    status_mask = 0
    try:
        if hasattr(state, "spooler") and state.spooler:
            printers = state.spooler.list_printers()
            for p in printers:
                p_status = (
                    getattr(p, "status", 0)
                    if not isinstance(p, dict)
                    else p.get("status", 0)
                )
                is_def = (
                    getattr(p, "is_default", False)
                    if not isinstance(p, dict)
                    else p.get("is_default", False)
                )
                if is_def and p_status:
                    status_mask = p_status
                    break
                if status_mask == 0 and p_status:
                    status_mask = p_status
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to query printer status mask: %s", exc)

    return state.supplies.get_status(status_mask)


@router.post("/kiosk/supplies/reset")
async def reset_kiosk_supplies(
    body: SuppliesResetRequest | None = None,
) -> dict[str, Any]:
    """Reload paper or toner levels to full capacity."""
    state = get_state()
    item = (body.item if body and body.item else "all").strip().lower()
    capacity = body.capacity if body else None

    if capacity is not None and capacity <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"Capacity must be greater than 0, got {capacity}.",
        )

    try:
        if item == "paper":
            state.supplies.reload_paper(capacity=capacity or 500)
        elif item in ("toner_mono", "mono", "black"):
            state.supplies.reload_toner("mono", capacity=capacity)
        elif item in ("toner_color", "color", "cmy"):
            state.supplies.reload_toner("color", capacity=capacity)
        elif item == "all":
            state.supplies.reload_paper(capacity=capacity or 500)
            state.supplies.reload_toner("all", capacity=capacity)
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid supply item '{item}'. Must be 'paper', 'toner_mono', 'toner_color', or 'all'.",
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "status": "ok",
        "supplies": state.supplies.get_status(),
    }


@router.post("/kiosk/jobs/{job_id}/vip")
async def set_job_vip_route(
    job_id: str, body: JobVipRequest | None = None
) -> dict[str, Any]:
    """Mark or unmark a job as VIP and broadcast reordered queue to kiosks."""
    state = get_state()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    is_vip = body.is_vip if body is not None else True
    state.store.set_job_vip(job_id, is_vip)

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
    state = get_state()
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
    state = get_state()
    if not body.job_ids:
        raise HTTPException(status_code=400, detail="job_ids list cannot be empty")

    success = state.store.reorder_jobs(body.job_ids)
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


@router.post("/smart/nlp-parse")
async def parse_nlp_print_command_route(body: NlpParseRequest) -> dict[str, Any]:
    """Parse a natural language Turkish print instruction into structured print settings."""
    from core.nlp_parser import parse_print_command_async

    clean_prompt = (body.prompt or "").strip()
    if not clean_prompt:
        raise HTTPException(
            status_code=400,
            detail="Lütfen bir yazdırma tercihi yazın.",
        )
    if len(clean_prompt) > 500:
        raise HTTPException(
            status_code=400,
            detail="Komut metni çok uzun (maksimum 500 karakter) / Prompt exceeds 500 characters.",
        )

    parsed = await parse_print_command_async(clean_prompt)
    return {
        "action": parsed.get("action", "set_settings"),
        "target": parsed.get("target"),
        "duration_minutes": parsed.get("duration_minutes"),
        "copies": parsed["copies"],
        "color": parsed["color"],
        "duplex": parsed["duplex"],
        "page_range": parsed["page_range"],
        "orientation": parsed["orientation"],
        "source": parsed.get("source", "fallback"),
    }


@router.patch("/kiosk/jobs/{job_id}/settings")
@router.post("/kiosk/jobs/{job_id}/settings")
async def update_kiosk_job_settings_route(
    job_id: str,
    body: JobSettingsUpdateRequest,
) -> dict[str, Any]:
    """Update print settings for a queued job in RAM (optionally via NLP prompt) and broadcast to kiosks."""
    state = get_state()
    job = state.store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    # If a natural language prompt is included, parse it as base settings
    nlp_parsed: dict[str, Any] = {}
    if body.prompt is not None and body.prompt.strip():
        from core.nlp_parser import parse_print_command_async

        clean_prompt = body.prompt.strip()
        if len(clean_prompt) > 500:
            raise HTTPException(
                status_code=400,
                detail="Komut metni çok uzun (maksimum 500 karakter).",
            )
        nlp_parsed = await parse_print_command_async(clean_prompt)

    new_copies = (
        body.copies if body.copies is not None else nlp_parsed.get("copies", job.copies)
    )
    if new_copies < 1 or new_copies > 99:
        raise HTTPException(status_code=400, detail="Copies must be between 1 and 99")

    new_color = (
        body.color if body.color is not None else nlp_parsed.get("color", job.color)
    )
    new_duplex = (
        body.duplex
        if body.duplex is not None
        else nlp_parsed.get("duplex", getattr(job, "duplex", False))
    )
    new_page_range = (
        body.page_range
        if body.page_range is not None
        else nlp_parsed.get("page_range", getattr(job, "page_range", "all"))
    )
    new_page_range = (new_page_range or "all").strip()

    raw_orientation = (
        body.orientation
        if body.orientation is not None
        else nlp_parsed.get("orientation", getattr(job, "orientation", "auto"))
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
    payload_bytes = bytes(job.payload)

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
    color_pages = 0
    bw_pages = 0

    if file_type == "pdf" or payload_bytes.startswith(b"%PDF-"):
        if not new_color:
            page_is_color = [False] * len(selected_indices)
        else:
            analysis = analyze_pdf_color_pages(
                payload_bytes, page_indices=selected_indices
            )
            page_is_color = analysis.get(
                "page_is_color", [True] * len(selected_indices)
            )
        for c_idx in range(0, len(page_is_color), sheet_capacity):
            chunk = page_is_color[c_idx : c_idx + sheet_capacity]
            if new_color and any(chunk):
                color_pages += 1
            else:
                bw_pages += 1
    elif file_type in ("png", "jpg", "jpeg", "webp"):
        total_faces = 1
        if not new_color:
            color_pages = 0
            bw_pages = 1
        else:
            is_col = is_image_color(payload_bytes)
            color_pages = 1 if is_col else 0
            bw_pages = 0 if is_col else 1
    else:
        total_sheets = (len(selected_indices) + sheet_capacity - 1) // sheet_capacity
        if not new_color:
            color_pages = 0
            bw_pages = total_sheets
        else:
            color_pages = total_sheets
            bw_pages = 0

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
