"""Shared models, helpers, and general REST endpoints for ZeroPrint."""

from __future__ import annotations

import asyncio
import io
import logging
import posixpath
import socket
import sys
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, field_validator

from core.sanitizer import FileSanitizer, SecurityViolationError
from core.snmp_supplies import validate_printer_name, validate_snmp_community
from server.state import get_state
from spooler.win_spooler import (
    get_printer_alerts,
    infer_printer_color_support,
    resolve_target_printer,
    select_smart_printer,
)

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_FILE_SIZE = 30 * 1024 * 1024  # 30 MB hard limit


def _routes_attr(name: str, default: Any) -> Any:
    """Resolve symbol via `server.routes` when loaded so monkeypatches on `server.routes.*` take effect."""
    routes_mod = sys.modules.get("server.routes")
    if routes_mod is not None and hasattr(routes_mod, name):
        return getattr(routes_mod, name)
    return default


class PrintRequest(BaseModel):
    printer: str = "auto"
    price: float | None = None
    payment_method: str = "cash"


class KioskConfigRequest(BaseModel):
    public_base_url: str | None = None
    station_theme: Literal["light", "dark", "system"] | None = None


class SuppliesResetRequest(BaseModel):
    item: str = "all"
    capacity: int | None = Field(default=None, gt=0)


class SnmpPrinterConfigRequest(BaseModel):
    printer_name: str = Field(..., min_length=1, max_length=256)
    ip: str | None = None
    community: str = Field(default="public", min_length=1, max_length=64)
    enabled: bool = True

    @field_validator("printer_name")
    @classmethod
    def _validate_printer_name(cls, value: str) -> str:
        return validate_printer_name(value)

    @field_validator("community")
    @classmethod
    def _validate_community(cls, value: str) -> str:
        return validate_snmp_community(value)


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
    unit_price_bw: float | None = None
    unit_price_color: float | None = None
    payment_method: str = "cash"


class JobSettingsUpdateRequest(BaseModel):
    copies: int | None = None
    color: bool | None = None
    duplex: bool | None = None
    page_range: str | None = None
    orientation: str | None = None
    paper_size: str | None = None
    nup: int | None = None


_LOCAL_PROXY_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def is_tunnel_request(request_or_ws: Any) -> bool:
    """Return True if the HTTP request or WebSocket arrived via Cloudflare Tunnel."""
    headers = getattr(request_or_ws, "headers", None)
    if not headers:
        return False
    return any(str(k).lower() in ("cf-connecting-ip", "cf-ray") for k in headers)


def get_effective_client_ip(request: Request) -> str:
    """Resolve real client IP, honoring CF-Connecting-IP only when proxied locally."""
    client = getattr(request, "client", None)
    raw_host = getattr(client, "host", None) if client is not None else None
    host = raw_host if raw_host else "127.0.0.1"
    if host in _LOCAL_PROXY_HOSTS:
        headers = getattr(request, "headers", None)
        if headers is not None:
            for k, v in headers.items():
                if str(k).lower() == "cf-connecting-ip":
                    cf_ip = str(v or "").strip()
                    if cf_ip:
                        return cf_ip
    return host


def get_local_lan_ip() -> str:
    """Detect the local LAN IPv4 address using an outbound UDP socket probe."""
    sock_mod = _routes_attr("socket", socket)
    try:
        with sock_mod.socket(sock_mod.AF_INET, sock_mod.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            return str(ip) if ip else "127.0.0.1"
    except Exception as exc:  # noqa: BLE001
        logger.debug("Local LAN IP probe failed, defaulting to loopback: %s", exc)
        return "127.0.0.1"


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


async def _read_upload_file_to_bytearray(
    upload_item: UploadFile, max_bytes: int = MAX_FILE_SIZE
) -> bytearray:
    """Read a single UploadFile into a mutable bytearray enforcing `max_bytes`."""
    chunk_size = 64 * 1024
    content = bytearray()
    while True:
        chunk = await upload_item.read(chunk_size)
        if not chunk:
            break
        content.extend(chunk)
        if len(content) > max_bytes:
            _zeroize_bytearray(content)
            raise HTTPException(
                status_code=413,
                detail="Dosya boyutu 30 MB sınırını aşıyor.",
            )
    return content


def validate_id_card_image(
    data: bytes | bytearray,
    filename: str,
    sanitizer: Any = None,
) -> str:
    """
    Strictly validate that an ID card upload is a real JPG/PNG image in RAM.

    Rejects PDFs, executables, archives, and corrupted images with HTTP 400.
    """
    err_detail = (
        "Kimlik fotokopisi modunda yalnızca görsel (JPG/PNG) dosyaları kullanılabilir."
    )
    sanitizer_cls = _routes_attr("FileSanitizer", FileSanitizer)
    validator = (
        getattr(sanitizer, "validate_image_magic_bytes", None)
        or getattr(sanitizer_cls, "validate_image_magic_bytes", None)
        or FileSanitizer.validate_image_magic_bytes
    )
    try:
        fmt = validator(data, filename)
    except SecurityViolationError as exc:
        raise HTTPException(status_code=400, detail=err_detail) from exc

    try:
        from PIL import Image

        with Image.open(io.BytesIO(bytes(data))) as img:
            img.verify()
            if (img.format or "").upper() not in ("PNG", "JPEG"):
                raise HTTPException(status_code=400, detail=err_detail)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=err_detail) from exc

    return fmt


def _safe_upload_filename(filename: str | None) -> str:
    """Return a path-safe basename for client-facing error payloads."""
    raw = (filename or "").replace("\\", "/").strip()
    base = posixpath.basename(raw).strip()
    return base or "document.pdf"


def _process_uploaded_payload(
    read_items: list[tuple[str, bytes]],
    page_range: str,
    sanitizer: FileSanitizer,
    image_filter: str = "original",
    rotation: int = 0,
    crop_box: Any = None,
    password: str | None = None,
    passwords: list[str | None] | None = None,
) -> tuple[str, bytes, str, int]:
    """Validate magic bytes, convert Office documents to PDF, or merge multiple files in RAM."""
    sanitizer_cls = _routes_attr("FileSanitizer", FileSanitizer)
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
            from core.pdf_engine import (
                PDFInvalidPasswordError,
                PDFPasswordRequiredError,
                parse_page_range,
                unlock_and_inspect_pdf,
            )

            item_pw = (
                passwords[0]
                if (passwords is not None and len(passwords) > 0 and passwords[0])
                else password
            )
            try:
                data, pages = unlock_and_inspect_pdf(data, password=item_pw)
                parse_page_range(page_range, pages)
            except (PDFPasswordRequiredError, PDFInvalidPasswordError) as exc:
                exc.file_index = 0  # type: ignore[attr-defined]
                exc.filename = _safe_upload_filename(filename)  # type: ignore[attr-defined]
                raise
            except Exception as exc:  # noqa: BLE001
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
        elif file_type in ("docx", "pptx", "xlsx", "txt"):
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
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(
                    status_code=400, detail=f"PDF validation error: {exc}"
                )
        else:
            pages = 1

    else:
        # Multi-file upload: validate magic bytes for all items (PDF, PNG, JPG, JPEG, DOCX, PPTX, XLSX, TXT)
        normalized_items: list[tuple[str, bytes]] = []
        for idx, (item_name, item_data) in enumerate(read_items):
            if not item_data:
                raise HTTPException(
                    status_code=400,
                    detail=f"File '{item_name}' is empty (0 bytes).",
                )

            for sig, desc in sanitizer_cls.DANGEROUS_SIGNATURES:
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
                from core.pdf_engine import (
                    PDFInvalidPasswordError,
                    PDFPasswordRequiredError,
                    unlock_and_inspect_pdf,
                )

                item_pw = (
                    passwords[idx]
                    if (
                        passwords is not None
                        and idx < len(passwords)
                        and passwords[idx]
                    )
                    else None
                )
                try:
                    unlocked_data, _item_pages = unlock_and_inspect_pdf(
                        item_data, password=item_pw
                    )
                except (PDFPasswordRequiredError, PDFInvalidPasswordError) as exc:
                    exc.file_index = idx  # type: ignore[attr-defined]
                    exc.filename = _safe_upload_filename(item_name)  # type: ignore[attr-defined]
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise HTTPException(
                        status_code=400, detail=f"PDF validation error: {exc}"
                    )
                normalized_items.append((item_name, unlocked_data))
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
            elif (
                item_data.startswith(b"PK\x03\x04")
                and lower_fn.endswith((".docx", ".pptx", ".xlsx"))
            ) or lower_fn.endswith(
                (".xlsm", ".xlsb", ".xltm", ".xlam", ".xls", ".xlsx", ".txt")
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
                    detail=f"Unsupported file format for document merge: '{item_name}' (only PDF, DOCX, PPTX, XLSX, TXT, PNG, JPG/JPEG permitted)",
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
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"PDF merge error: {exc}")

        file_type = "pdf"

    return filename, data, file_type, pages or 1


def _release_quota_if_bundle_done(
    state: Any, client_id: str | None, bundle_id: str | None
) -> None:
    """Release client quota slot once no jobs from that client's bundle remain active."""
    if not client_id or state.quota_manager is None:
        return
    if bundle_id and hasattr(state.store, "get_bundle_jobs"):
        remaining = state.store.get_bundle_jobs(bundle_id)
        if any(state.job_clients.get(bj.job_id) == client_id for bj in remaining):
            return
    try:
        state.quota_manager.release(client_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Quota release failed for client %s: %s", client_id, exc)


def _compute_sheet_breakdown(
    file_type: str,
    data: bytes,
    pages: int,
    color: bool,
    duplex: bool,
    page_range: str,
    nup: int,
) -> tuple[int, int, int]:
    """Compute (color_pages, bw_pages, total_faces) for a document in RAM."""
    sides_per_sheet = 2 if duplex else 1
    sheet_capacity = nup * sides_per_sheet
    color_pages = 0
    bw_pages = 0
    total_faces = 1

    if file_type == "pdf" or data.startswith(b"%PDF-"):
        from core.pdf_engine import analyze_pdf_color_pages, parse_page_range

        selected_indices = parse_page_range(page_range, pages or 1)
        total_faces = (len(selected_indices) + nup - 1) // nup
        if not color:
            page_is_color = [False] * len(selected_indices)
        else:
            analysis = analyze_pdf_color_pages(data, page_indices=selected_indices)
            page_is_color = analysis.get(
                "page_is_color", [True] * len(selected_indices)
            )

        for c_idx in range(0, len(page_is_color), sheet_capacity):
            chunk = page_is_color[c_idx : c_idx + sheet_capacity]
            if color and any(chunk):
                color_pages += 1
            else:
                bw_pages += 1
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
        total_faces = ((pages or 1) + nup - 1) // nup
        total_sheets = ((pages or 1) + sheet_capacity - 1) // sheet_capacity
        if not color:
            color_pages = 0
            bw_pages = total_sheets
        else:
            color_pages = total_sheets
            bw_pages = 0

    return color_pages, bw_pages, total_faces


def _get_printer_status_mask(spooler: Any, printer_name: str) -> int:
    """Look up Windows Spooler status bitmask for `printer_name` if available."""
    if not spooler or not hasattr(spooler, "list_printers"):
        return 0
    try:
        for p in spooler.list_printers() or []:
            p_name = (
                p.get("name") or p.get("pPrinterName")
                if isinstance(p, dict)
                else getattr(p, "name", "")
            )
            if str(p_name or "").strip() == printer_name:
                raw_status = (
                    p.get("status", 0)
                    if isinstance(p, dict)
                    else getattr(p, "status", 0)
                )
                return int(raw_status or 0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Printer status mask lookup failed for %s: %s", printer_name, exc)
    return 0


def _dedupe_alerts(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate structured alert dicts by (code, printer) preserving order."""
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any]] = set()
    for alert in alerts:
        key = (alert.get("code"), alert.get("printer"))
        if key not in seen:
            seen.add(key)
            deduped.append(alert)
    return deduped


def _collect_printer_and_supply_alerts(
    spooler: Any,
    target_printer: str,
    supplies_tracker: Any,
) -> list[dict[str, Any]]:
    """Gather hardware alerts across printers plus supply alerts for target printer."""
    alerts: list[dict[str, Any]] = []
    if spooler and hasattr(spooler, "list_printers"):
        try:
            for p in spooler.list_printers() or []:
                alerts.extend(get_printer_alerts(p))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to collect printer hardware alerts: %s", exc)

    if supplies_tracker is not None and hasattr(supplies_tracker, "get_alerts"):
        mask = _get_printer_status_mask(spooler, target_printer)
        try:
            for sa in supplies_tracker.get_alerts(
                printer_status_mask=mask, printer_name=target_printer
            ):
                if sa.get("item") in ("paper", "toner_mono", "toner_color"):
                    alerts.append(sa)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to collect supply alerts: %s", exc)

    return _dedupe_alerts(alerts)


def _refresh_supply_alerts(
    existing_alerts: list[dict[str, Any]],
    spooler: Any,
    target_printer: str,
    supplies_tracker: Any,
) -> list[dict[str, Any]]:
    """Replace pre-print supply alerts with fresh post-print supply alerts."""
    supply_items = {"paper", "toner_mono", "toner_color"}
    non_supply = [a for a in existing_alerts if a.get("item") not in supply_items]
    fresh_supply: list[dict[str, Any]] = []
    if supplies_tracker is not None and hasattr(supplies_tracker, "get_alerts"):
        mask = _get_printer_status_mask(spooler, target_printer)
        try:
            for sa in supplies_tracker.get_alerts(
                printer_status_mask=mask, printer_name=target_printer
            ):
                if sa.get("item") in supply_items:
                    fresh_supply.append(sa)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to refresh supply alerts: %s", exc)
    return _dedupe_alerts(non_supply + fresh_supply)


def _zeroize_bytearray(buf: bytearray | None) -> None:
    """Overwrite a mutable bytearray buffer with 0x00 bytes in-place."""
    if buf:
        buf[:] = b"\x00" * len(buf)


async def execute_print_job(
    job_id: str,
    printer: str = "auto",
    price: float | None = None,
    payment_method: str = "cash",
    is_autopilot: bool = False,
    unit_price_bw: float = 1.50,
    unit_price_color: float = 5.00,
) -> dict[str, Any]:
    """Execute printing of a queued job, record accounting/supplies, and zeroize memory."""
    state = _routes_attr("get_state", get_state)()
    if not state.claim_job_for_print(job_id):
        raise HTTPException(status_code=409, detail="Job is already being printed")

    try:
        job = state.store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")

        tag = job.tag
        filename = job.filename
        copies = max(1, job.copies)
        page_range = job.page_range
        file_type = job.file_type
        job_bundle_id = getattr(job, "bundle_id", None)

        pref_printer = printer if printer is not None else "auto"
        target_printer = pref_printer
        routing_reason = ""
        alerts: list[dict[str, Any]] = []
        print_succeeded = False

        state.customer_status_tracker.mark_printing(job_id)
        await state.notify_customer_status_subscribers()

        try:
            pref_low = str(pref_printer).strip().lower()
            needs_color = bool(job.color or getattr(job, "color_pages", 0) > 0)
            supplies_tracker = getattr(state, "supplies", None)
            resolver = _routes_attr("resolve_target_printer", resolve_target_printer)

            def _resolve_routing_sync() -> tuple[str, str, list[dict[str, Any]]]:
                if (
                    not is_autopilot
                    and pref_low not in ("", "auto", "otomatik")
                    and resolver is not resolve_target_printer
                ):
                    resolved = resolver(state.spooler, pref_printer)
                    reason = f"Manuel yazıcı seçimi: {resolved}"
                    collected_alerts = _collect_printer_and_supply_alerts(
                        state.spooler, resolved, supplies_tracker
                    )
                    return resolved, reason, collected_alerts
                routing_info = select_smart_printer(
                    state.spooler,
                    preferred=pref_printer,
                    color=needs_color,
                    supplies_tracker=supplies_tracker,
                )
                return (
                    routing_info["printer"],
                    routing_info.get("routing_reason", ""),
                    list(routing_info.get("alerts") or []),
                )

            target_printer, routing_reason, alerts = await asyncio.to_thread(
                _resolve_routing_sync
            )

            paper_size_val = getattr(job, "paper_size", "A4")
            orientation_val = getattr(job, "orientation", "auto")
            nup_val = getattr(job, "nup", 1)
            job_color = bool(job.color)
            job_duplex = bool(getattr(job, "duplex", False))

            def _prepare_and_dispatch_sync() -> None:
                payload_buf: bytearray | None = None
                intermediate_buf: bytearray | None = None
                print_buf: bytearray | None = None
                try:
                    payload_buf = job.decrypt_payload()
                    if (
                        file_type in ("docx", "pptx", "xlsx", "txt")
                        or (
                            filename
                            and filename.lower().endswith(
                                (".docx", ".pptx", ".xlsx", ".txt")
                            )
                        )
                    ) and not payload_buf.startswith(b"%PDF-"):
                        from core.office_converter import convert_office_to_pdf

                        ext_type = (
                            file_type
                            if file_type in ("docx", "pptx", "xlsx", "txt")
                            else (
                                "docx"
                                if filename.lower().endswith(".docx")
                                else "pptx"
                                if filename.lower().endswith(".pptx")
                                else "xlsx"
                                if filename.lower().endswith(".xlsx")
                                else "txt"
                            )
                        )
                        converted_buf = bytearray(
                            convert_office_to_pdf(payload_buf, ext_type)
                        )
                        _zeroize_bytearray(payload_buf)
                        payload_buf = converted_buf

                    is_pdf = (
                        file_type in ("pdf", "docx", "pptx", "xlsx", "txt")
                        or payload_buf.startswith(b"%PDF-")
                        or (
                            filename
                            and filename.lower().endswith(
                                (".pdf", ".docx", ".pptx", ".xlsx", ".txt")
                            )
                        )
                    )
                    if is_pdf:
                        try:
                            from core.pdf_engine import (
                                apply_print_layout_in_ram,
                                extract_pages,
                            )

                            intermediate_buf = bytearray(
                                extract_pages(payload_buf, page_range=page_range)
                            )
                            _zeroize_bytearray(payload_buf)
                            print_buf = bytearray(
                                apply_print_layout_in_ram(
                                    intermediate_buf,
                                    paper_size=paper_size_val,
                                    orientation=orientation_val,
                                    nup=nup_val,
                                )
                            )
                            _zeroize_bytearray(intermediate_buf)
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
                                    print_buf,
                                    color=job_color,
                                    duplex=job_duplex,
                                    paper_size=paper_size_val,
                                    orientation=orientation_val,
                                )
                            except TypeError:
                                state.spooler.print_pdf(
                                    target_printer,
                                    filename,
                                    print_buf,
                                    color=job_color,
                                    duplex=job_duplex,
                                )
                    elif file_type in ("png", "jpg", "jpeg", "webp"):
                        from core.pdf_engine import (
                            apply_print_layout_in_ram,
                            image_to_pdf_bytes,
                        )

                        intermediate_buf = bytearray(image_to_pdf_bytes(payload_buf))
                        _zeroize_bytearray(payload_buf)
                        print_buf = bytearray(
                            apply_print_layout_in_ram(
                                intermediate_buf,
                                paper_size=paper_size_val,
                                orientation=orientation_val,
                                nup=nup_val,
                            )
                        )
                        _zeroize_bytearray(intermediate_buf)
                        for _ in range(copies):
                            try:
                                state.spooler.print_pdf(
                                    target_printer,
                                    filename,
                                    print_buf,
                                    color=job_color,
                                    duplex=job_duplex,
                                    paper_size=paper_size_val,
                                    orientation=orientation_val,
                                )
                            except TypeError:
                                state.spooler.print_pdf(
                                    target_printer,
                                    filename,
                                    print_buf,
                                    color=job_color,
                                    duplex=job_duplex,
                                )
                    else:
                        print_buf = payload_buf
                        payload_buf = None
                        for _ in range(copies):
                            state.spooler.raw_print_bytes(
                                target_printer, filename, print_buf
                            )
                finally:
                    _zeroize_bytearray(payload_buf)
                    _zeroize_bytearray(intermediate_buf)
                    _zeroize_bytearray(print_buf)

            await asyncio.to_thread(_prepare_and_dispatch_sync)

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
            bw_rate = 1.50 if unit_price_bw is None else float(unit_price_bw)
            color_rate = 5.00 if unit_price_color is None else float(unit_price_color)
            if price is not None and price >= 0:
                final_price = float(price)
            else:
                final_price = round(
                    (mono_sheets * bw_rate + color_sheets * color_rate) * paper_mult, 2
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
                duplex=bool(getattr(job, "duplex", False)),
                copies=copies_count,
                status="completed",
                printer_name=target_printer,
            )

            # Deduct supplies in thread-safe tracker and refresh post-print supply alerts
            if supplies_tracker is not None and hasattr(
                supplies_tracker, "record_print"
            ):
                supplies_tracker.record_print(
                    mono_sheets=mono_sheets,
                    color_sheets=color_sheets,
                )
                alerts = await asyncio.to_thread(
                    _refresh_supply_alerts,
                    alerts,
                    state.spooler,
                    target_printer,
                    supplies_tracker,
                )

            print_succeeded = True

        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Spooler error for job %s: %s", job_id, type(exc).__name__)
            try:
                err_copies = max(1, getattr(job, "copies", 1))
                err_mono = getattr(job, "bw_pages", 0) * err_copies
                err_color = getattr(job, "color_pages", 0) * err_copies
                err_total = err_mono + err_color
                if err_total == 0:
                    err_total = (getattr(job, "pages", 1) or 1) * err_copies
                    if getattr(job, "color", False):
                        err_color = err_total
                    else:
                        err_mono = err_total
                state.accounting.record_transaction(
                    job_id=job_id,
                    tag=tag,
                    mono_sheets=err_mono,
                    color_sheets=err_color,
                    total_sheets=err_total,
                    price=0.0,
                    payment_method=payment_method or "cash",
                    pages=getattr(job, "pages", 1) or 1,
                    duplex=bool(getattr(job, "duplex", False)),
                    copies=err_copies,
                    status="error",
                    printer_name=(
                        target_printer
                        if target_printer
                        and str(target_printer).strip().lower()
                        not in ("", "auto", "otomatik")
                        else None
                    ),
                )
            except Exception as acc_exc:  # noqa: BLE001
                logger.debug(
                    "Failed to record error transaction for job %s: %s", job_id, acc_exc
                )
            raise HTTPException(
                status_code=502,
                detail="Yazıcı belgeyi işleyemedi. Lütfen yazıcı bağlantısını ve kâğıt durumunu kontrol edin.",
            ) from exc
        finally:
            state.store.shred_job(job_id)
            client_id = state.job_clients.pop(job_id, None)
            _release_quota_if_bundle_done(state, client_id, job_bundle_id)
            state.job_pages.pop(job_id, None)
            if print_succeeded:
                state.customer_status_tracker.mark_completed(job_id)
            else:
                state.customer_status_tracker.mark_failed(job_id)
            await state.notify_customer_status_subscribers()
            if print_succeeded:
                await state.ws_manager.broadcast_json(
                    {
                        "event": "job_printed",
                        "tag": tag,
                        "job_id": job_id,
                        "printer": target_printer,
                        "routing_reason": routing_reason,
                        "alerts": alerts,
                    }
                )
                if alerts:
                    await state.ws_manager.broadcast_json(
                        {
                            "event": "printer_alert",
                            "alerts": alerts,
                        }
                    )
                await state.ws_manager.broadcast_json(
                    {
                        "event": "job_done",
                        "tag": tag,
                        "job_id": job_id,
                    }
                )
            else:
                await state.ws_manager.broadcast_json(
                    {
                        "event": "job_failed",
                        "tag": tag,
                        "job_id": job_id,
                    }
                )

        return {
            "status": "printed",
            "job_id": job_id,
            "tag": tag,
            "printer": target_printer,
            "routing_reason": routing_reason,
            "alerts": alerts,
        }
    finally:
        state.release_job_for_print(job_id)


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
    state = _routes_attr("get_state", get_state)()
    return {
        "active_jobs": len(state.store.list_jobs()),
        "ttl_seconds": 180,
    }


@router.get("/challenge")
async def get_challenge() -> dict[str, Any]:
    """Issue a new single-use Proof of Work challenge."""
    state = _routes_attr("get_state", get_state)()
    return state.pow_manager.generate_challenge()


@router.get("/printers")
async def list_printers() -> list[dict[str, Any]]:
    """List available printers and their operational readiness, color capability, and alerts."""
    state = _routes_attr("get_state", get_state)()
    try:
        printers = state.spooler.list_printers()
        result: list[dict[str, Any]] = []
        for p in printers:
            if isinstance(p, dict):
                entry = dict(p)
                entry.setdefault(
                    "name", str(p.get("name") or p.get("pPrinterName") or "")
                )
                entry.setdefault("is_default", bool(p.get("is_default", False)))
                status_val = int(p.get("status", 0) or 0)
                entry.setdefault("status", status_val)
                entry.setdefault("is_ready", bool(p.get("is_ready", status_val == 0)))
                is_online = p.get("is_online")
                entry["is_online"] = True if is_online is None else bool(is_online)
                entry["supports_color"] = infer_printer_color_support(p)
                entry["alerts"] = get_printer_alerts(p)
                result.append(entry)
            else:
                is_online = getattr(p, "is_online", True)
                result.append(
                    {
                        "name": getattr(p, "name", ""),
                        "is_default": getattr(p, "is_default", False),
                        "status": getattr(p, "status", 0),
                        "is_ready": getattr(p, "is_ready", True),
                        "supports_color": infer_printer_color_support(p),
                        "is_online": True if is_online is None else bool(is_online),
                        "alerts": get_printer_alerts(p),
                    }
                )
        return result
    except Exception as exc:
        logger.warning("Spooler unavailable in list_printers: %s", exc)
        raise HTTPException(status_code=503, detail="Spooler unavailable") from exc
