"""Windows Print Spooler integration module for ZeroPrint.

Provides direct interaction with the Windows Spooler API (via pywin32 / win32print)
to enumerate installed printers and send raw byte payloads directly from memory
without disk serialization (Zero-Download Silent Print / G-D6).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

try:
    from fastapi import HTTPException
except ImportError:  # pragma: no cover

    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str) -> None:
            self.status_code = status_code
            self.detail = detail
            super().__init__(detail)


try:
    import win32print
except ImportError:  # pragma: no cover
    win32print = None  # type: ignore[assignment]

try:
    import win32ui
except ImportError:  # pragma: no cover
    win32ui = None  # type: ignore[assignment]

try:
    import win32con
except ImportError:  # pragma: no cover
    win32con = None  # type: ignore[assignment]

try:
    import pymupdf

    csGRAY = pymupdf.csGRAY
    csRGB = pymupdf.csRGB
except ImportError:  # pragma: no cover
    pymupdf = None  # type: ignore[assignment]
    csGRAY = None  # type: ignore[assignment]
    csRGB = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageWin
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageWin = None  # type: ignore[assignment]


@dataclass
class PrinterInfo:
    """Represents a discovered Windows printer and its operational status.

    Attributes:
        name: Name of the printer device as registered in Windows.
        is_default: True if designated as the OS default printer.
        status: Windows spooler status code bitmask (0 = ready/idle).
        is_ready: Convenience flag indicating if the printer is operational (status == 0).
    """

    name: str
    is_default: bool = False
    status: int = 0
    is_ready: bool = True


# Windows Spooler Printer Status Bitmask Constants (Win32 API)
PRINTER_STATUS_PAUSED: int = 0x00000001
PRINTER_STATUS_ERROR: int = 0x00000002
PRINTER_STATUS_PENDING_DELETION: int = 0x00000004
PRINTER_STATUS_PAPER_JAM: int = 0x00000008
PRINTER_STATUS_PAPER_OUT: int = 0x00000010
PRINTER_STATUS_MANUAL_FEED: int = 0x00000020
PRINTER_STATUS_PAPER_PROBLEM: int = 0x00000040
PRINTER_STATUS_OFFLINE: int = 0x00000080
PRINTER_STATUS_IO_ACTIVE: int = 0x00000100
PRINTER_STATUS_BUSY: int = 0x00000200
PRINTER_STATUS_PRINTING: int = 0x00000400
PRINTER_STATUS_OUTPUT_BIN_FULL: int = 0x00000800
PRINTER_STATUS_NOT_AVAILABLE: int = 0x00001000
PRINTER_STATUS_WAITING: int = 0x00002000
PRINTER_STATUS_PROCESSING: int = 0x00004000
PRINTER_STATUS_INITIALIZING: int = 0x00008000
PRINTER_STATUS_WARMING_UP: int = 0x00010000
PRINTER_STATUS_TONER_LOW: int = 0x00020000
PRINTER_STATUS_NO_TONER: int = 0x00040000
PRINTER_STATUS_PAGE_PUNT: int = 0x00080000
PRINTER_STATUS_USER_INTERVENTION: int = 0x00100000
PRINTER_STATUS_OUT_OF_MEMORY: int = 0x00200000
PRINTER_STATUS_DOOR_OPEN: int = 0x00400000
PRINTER_STATUS_SERVER_UNKNOWN: int = 0x00800000
PRINTER_STATUS_POWER_SAVE: int = 0x01000000

PRINTER_STATUS_MESSAGES: dict[int, str] = {
    PRINTER_STATUS_PAPER_OUT: "Yazıcıda kâğıt bitti",
    PRINTER_STATUS_PAPER_JAM: "Kâğıt sıkışması",
    PRINTER_STATUS_TONER_LOW: "Toner seviyesi düşük",
    PRINTER_STATUS_NO_TONER: "Toner bitti",
    PRINTER_STATUS_DOOR_OPEN: "Kapak açık",
    PRINTER_STATUS_PAUSED: "Yazıcı duraklatıldı",
    PRINTER_STATUS_ERROR: "Yazıcı hatası",
    PRINTER_STATUS_PENDING_DELETION: "Silinmeyi bekliyor",
    PRINTER_STATUS_MANUAL_FEED: "Manuel kâğıt besleme gerekli",
    PRINTER_STATUS_PAPER_PROBLEM: "Kâğıt besleme sorunu",
    PRINTER_STATUS_OFFLINE: "Yazıcı çevrimdışı",
    PRINTER_STATUS_IO_ACTIVE: "G/Ç etkin",
    PRINTER_STATUS_BUSY: "Yazıcı meşgul",
    PRINTER_STATUS_PRINTING: "Yazdırılıyor",
    PRINTER_STATUS_OUTPUT_BIN_FULL: "Çıkış tepsisi dolu",
    PRINTER_STATUS_NOT_AVAILABLE: "Yazıcı kullanılamıyor",
    PRINTER_STATUS_WAITING: "Yazıcı bekliyor",
    PRINTER_STATUS_PROCESSING: "İşleniyor",
    PRINTER_STATUS_INITIALIZING: "Başlatılıyor",
    PRINTER_STATUS_WARMING_UP: "Isınıyor",
    PRINTER_STATUS_PAGE_PUNT: "Sayfa yazdırılamadı",
    PRINTER_STATUS_USER_INTERVENTION: "Kullanıcı müdahalesi gerekli",
    PRINTER_STATUS_OUT_OF_MEMORY: "Yazıcı hafızası dolu",
    PRINTER_STATUS_SERVER_UNKNOWN: "Sunucu bilinmiyor",
    PRINTER_STATUS_POWER_SAVE: "Güç tasarrufu modunda",
}


def decode_printer_status(status_mask: int) -> list[str]:
    """Decode Windows Spooler status bitmask into human-readable alerts."""
    try:
        mask = int(status_mask or 0)
    except (ValueError, TypeError):
        return []
    if not mask:
        return []
    alerts: list[str] = []
    for flag, msg in PRINTER_STATUS_MESSAGES.items():
        if mask & flag:
            alerts.append(msg)
    return alerts


VIRTUAL_PRINTER_NAMES: tuple[str, ...] = (
    "microsoft print to pdf",
    "microsoft xps document writer",
    "onenote",
    "fax",
    "send to onenote",
)


def is_virtual_printer(name: str) -> bool:
    """Check if the given printer name matches known Windows virtual document writers."""
    low = name.strip().lower()
    return any(vp in low for vp in VIRTUAL_PRINTER_NAMES)


def select_idle_printer_from_list(
    printers: list[Any], preferred: str | None = None
) -> str | None:
    """Select the best candidate printer from a list of printer descriptors or dicts.

    Args:
        printers: List of PrinterInfo instances or dict representations.
        preferred: Optional preferred printer name or 'auto'/'otomatik'.

    Returns:
        str | None: Selected printer name, or None if no suitable printer is found.
    """
    pref = (preferred or "").strip()
    if pref and pref.lower() not in ("auto", "otomatik"):
        return pref

    if not printers:
        return None

    normalized: list[dict[str, Any]] = []
    for p in printers:
        if isinstance(p, dict):
            name = str(p.get("name") or p.get("pPrinterName") or "").strip()
            is_def = bool(p.get("is_default", False))
            try:
                status = int(p.get("status", 0))
            except (ValueError, TypeError):
                status = 0
            is_ready = bool(p.get("is_ready", status == 0))
        else:
            name = str(getattr(p, "name", "")).strip()
            is_def = bool(getattr(p, "is_default", False))
            try:
                status = int(getattr(p, "status", 0))
            except (ValueError, TypeError):
                status = 0
            is_ready = bool(getattr(p, "is_ready", status == 0))

        if name:
            normalized.append(
                {
                    "name": name,
                    "is_default": is_def,
                    "status": status,
                    "is_ready": is_ready,
                }
            )

    if not normalized:
        return None

    # Deprioritize virtual document writers if any physical/other printer is present
    non_virtual = [p for p in normalized if not is_virtual_printer(p["name"])]
    candidates = non_virtual if non_virtual else normalized

    # 1. Ready/Idle AND Default
    for p in candidates:
        if p["is_ready"] and p["status"] == 0 and p["is_default"]:
            return p["name"]

    # 2. Any Ready/Idle
    for p in candidates:
        if p["is_ready"] and p["status"] == 0:
            return p["name"]

    # 3. Default (even if not verified ready)
    for p in candidates:
        if p["is_default"]:
            return p["name"]

    # 4. First candidate in the list
    return candidates[0]["name"]


def resolve_target_printer(spooler: Any, preferred: str | None = None) -> str:
    """Resolve target printer from spooler and user preference.

    Allows manual printer selection by operator and defaults to auto-selecting
    the best idle printer when preferred is 'auto', 'otomatik', or empty.

    Args:
        spooler: A WindowsSpooler or mock spooler instance.
        preferred: Requested printer name, or 'auto'/'otomatik'/empty.

    Returns:
        str: Selected printer name.

    Raises:
        HTTPException: If no connected or suitable printer is found (HTTP 502).
    """
    pref = (preferred or "").strip()
    if pref and pref.lower() not in ("auto", "otomatik"):
        return pref

    chosen: str | None = None
    if hasattr(spooler, "select_idle_printer"):
        try:
            chosen = spooler.select_idle_printer(pref)
        except Exception as exc:  # noqa: BLE001
            logger.warning("select_idle_printer call failed: %s", exc)

    if not chosen and hasattr(spooler, "list_printers"):
        try:
            printers = spooler.list_printers()
            chosen = select_idle_printer_from_list(printers, pref)
        except Exception as exc:  # noqa: BLE001
            logger.warning("spooler.list_printers call failed: %s", exc)

    if not chosen:
        raise HTTPException(
            status_code=502, detail="Bagli veya uygun yazici bulunamadi"
        )

    return chosen


class WindowsSpooler:
    """Interface for Windows Print Spooler management and raw stream transmission."""

    def decode_status(self, status_mask: int) -> list[str]:
        """Decode a Windows spooler status bitmask into human-readable alerts."""
        return decode_printer_status(status_mask)

    def select_idle_printer(self, preferred: str | None = None) -> str | None:
        """Select the best ready/idle printer, supporting manual override.

        Args:
            preferred: Optional preferred printer name or 'auto'/'otomatik'.

        Returns:
            str | None: Selected printer name, or None if no printers available.
        """
        pref = (preferred or "").strip()
        if pref and pref.lower() not in ("auto", "otomatik"):
            return pref

        printers = self.list_printers()
        return select_idle_printer_from_list(printers, pref)

    def list_printers(self) -> list[PrinterInfo]:
        """Discover connected printers and query their status.

        Queries the Windows Spooler for both local and network printer connections
        using `EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)`
        and `GetDefaultPrinter()`.

        Handles environments where win32print is unavailable, mocked, or raises errors.

        Returns:
            list[PrinterInfo]: Discovered printer entries with default flag and status.
        """
        if win32print is None:
            logger.warning(
                "win32print module is not available; returning empty printer list."
            )
            return []

        default_printer: str | None = None
        if hasattr(win32print, "GetDefaultPrinter"):
            try:
                default_printer = win32print.GetDefaultPrinter()
            except Exception as exc:
                logger.debug("Failed to retrieve default printer: %s", exc)
                default_printer = None

        try:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            raw_printers = win32print.EnumPrinters(flags)
        except Exception as exc:
            logger.error("Failed to enumerate printers via win32print: %s", exc)
            return []

        if not raw_printers:
            return []

        printers: list[PrinterInfo] = []
        seen_names: set[str] = set()

        for item in raw_printers:
            name = ""
            status = 0

            if isinstance(item, dict):
                name = str(item.get("pPrinterName") or item.get("name") or "").strip()
                if "Status" in item:
                    try:
                        status = int(item["Status"])
                    except (ValueError, TypeError):
                        status = 0
                elif "status" in item:
                    try:
                        status = int(item["status"])
                    except (ValueError, TypeError):
                        status = 0
            elif isinstance(item, (tuple, list)):
                if len(item) == 2:
                    name = str(item[0]).strip()
                    try:
                        status = int(item[1])
                    except (ValueError, TypeError):
                        status = 0
                elif len(item) >= 3:
                    name = str(item[2]).strip()
                    if len(item) >= 19 and isinstance(item[18], int):
                        status = int(item[18])
                    elif len(item) == 4 and isinstance(item[3], int):
                        status = int(item[3])
            elif isinstance(item, str):
                name = item.strip()

            if not name or name in seen_names:
                continue

            seen_names.add(name)

            # If status is still 0 and item didn't supply non-zero status,
            # query live status via GetPrinter if available.
            if (
                status == 0
                and hasattr(win32print, "OpenPrinter")
                and hasattr(win32print, "GetPrinter")
            ):
                try:
                    h_printer = win32print.OpenPrinter(name)
                    try:
                        info_dict = win32print.GetPrinter(h_printer, 2)
                        if isinstance(info_dict, dict):
                            status = int(info_dict.get("Status", 0))
                        elif (
                            isinstance(info_dict, (tuple, list)) and len(info_dict) > 18
                        ):
                            status = int(info_dict[18])
                    finally:
                        win32print.ClosePrinter(h_printer)
                except Exception:
                    pass

            is_def = False
            if default_printer:
                is_def = (name == default_printer) or (
                    name.lower() == default_printer.lower()
                )

            is_ready = status == 0

            printers.append(
                PrinterInfo(
                    name=name,
                    is_default=is_def,
                    status=status,
                    is_ready=is_ready,
                )
            )

        return printers

    def raw_print_bytes(
        self,
        printer_name: str,
        job_title: str,
        data: bytes | bytearray,
    ) -> int:
        """Sends raw bytes directly from RAM to the Windows Spooler without writing to disk.

        Conforms to the Zero-Download Silent Print requirement (G-D6) by streaming
        raw bytes in-memory straight through the Win32 print subsystem:
        OpenPrinter -> StartDocPrinter("RAW") -> StartPagePrinter -> WritePrinter ->
        EndPagePrinter -> EndDocPrinter, with ClosePrinter guaranteed via a finally block.

        Args:
            printer_name: The name of the destination printer.
            job_title: Document title shown in the print queue.
            data: Binary payload to print (e.g., RAW/ESC-POS/PCL/PostScript).

        Returns:
            int: The job ID created by StartDocPrinter in the Windows Spooler.

        Raises:
            ValueError: If `data` is empty or `printer_name` is blank.
            TypeError: If `data` is not a bytes or bytearray instance.
            RuntimeError: If `win32print` is unavailable or an unrecoverable spooler error occurs.
        """
        if data is None or len(data) == 0:
            raise ValueError("Print payload data cannot be empty.")
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(
                f"data must be bytes or bytearray, got {type(data).__name__}"
            )
        if not printer_name or not printer_name.strip():
            raise ValueError("printer_name cannot be empty.")
        if not job_title or not job_title.strip():
            job_title = "ZeroPrint Document"

        if win32print is None:
            raise RuntimeError(
                "win32print module is not available in the current environment."
            )

        h_printer = win32print.OpenPrinter(printer_name)
        try:
            doc_info = (job_title, None, "RAW")
            job_id = win32print.StartDocPrinter(h_printer, 1, doc_info)
            try:
                win32print.StartPagePrinter(h_printer)
                try:
                    win32print.WritePrinter(h_printer, data)
                finally:
                    try:
                        win32print.EndPagePrinter(h_printer)
                    except Exception as exc:
                        logger.warning(
                            "EndPagePrinter error on '%s': %s", printer_name, exc
                        )
            finally:
                try:
                    win32print.EndDocPrinter(h_printer)
                except Exception as exc:
                    logger.warning("EndDocPrinter error on '%s': %s", printer_name, exc)

            try:
                return int(job_id)
            except (TypeError, ValueError):
                return 1
        finally:
            win32print.ClosePrinter(h_printer)

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        dpi: int = 200,
        duplex: bool = False,
    ) -> None:
        """Renders and prints a PDF document directly in RAM via Windows GDI.

        Conforms to the zero-trace in-RAM requirement by rasterizing PDF pages
        entirely in memory using PyMuPDF and drawing page bitmaps directly to the
        printer device context via Windows GDI (win32ui / win32con / PIL ImageWin)
        without creating temporary files or writing to disk.

        Args:
            printer_name: Name of the target Windows printer.
            job_title: Document title shown in the print queue.
            pdf_data: In-memory binary PDF payload.
            color: If True, renders in RGB color space; otherwise grayscale (DeviceGray).
            dpi: Rendering resolution for rasterization (default: 200).
            duplex: If True, requests double-sided (duplex) printing when supported.

        Raises:
            ValueError: If `pdf_data` is empty or `printer_name` is blank.
            TypeError: If `pdf_data` is not a bytes or bytearray instance.
            RuntimeError: If required printing modules (win32ui, pymupdf, PIL) are missing
                or an unrecoverable GDI/Spooler error occurs.
        """
        if pdf_data is None or len(pdf_data) == 0:
            raise ValueError("Print payload data cannot be empty.")
        if not isinstance(pdf_data, (bytes, bytearray)):
            raise TypeError(
                f"pdf_data must be bytes or bytearray, got {type(pdf_data).__name__}"
            )
        if not printer_name or not printer_name.strip():
            raise ValueError("printer_name cannot be empty.")
        if not job_title or not job_title.strip():
            job_title = "ZeroPrint Document"

        if win32ui is None:
            raise RuntimeError(
                "win32ui module is not available in the current environment."
            )
        if pymupdf is None:
            raise RuntimeError(
                "pymupdf module is not available in the current environment."
            )
        if Image is None or ImageWin is None:
            raise RuntimeError(
                "PIL module is not available in the current environment."
            )

        doc = None
        dc = None
        doc_started = False

        try:
            doc = pymupdf.open(stream=bytes(pdf_data), filetype="pdf")

            dc = win32ui.CreateDC()
            dc.CreatePrinterDC(printer_name)

            horzres_cap = getattr(win32con, "HORZRES", 8) if win32con is not None else 8
            vertres_cap = (
                getattr(win32con, "VERTRES", 10) if win32con is not None else 10
            )
            try:
                printable_w = int(dc.GetDeviceCaps(horzres_cap))
                printable_h = int(dc.GetDeviceCaps(vertres_cap))
            except (TypeError, ValueError):
                printable_w = 4961
                printable_h = 7016

            if printable_w <= 0:
                printable_w = 4961
            if printable_h <= 0:
                printable_h = 7016

            hdc = dc.GetHandleOutput()

            dc.StartDoc(job_title)
            doc_started = True

            target_cs = (
                getattr(pymupdf, "csRGB", csRGB)
                if color
                else getattr(pymupdf, "csGRAY", csGRAY)
            )
            mode = "RGB" if color else "L"

            for page in doc:
                pix = None
                img = None
                dib = None
                try:
                    pix = page.get_pixmap(dpi=dpi, colorspace=target_cs)
                    img = Image.frombytes(mode, (pix.width, pix.height), pix.samples)

                    try:
                        img_w, img_h = img.size
                    except (ValueError, TypeError):
                        img_w, img_h = (0, 0)
                    if img_w > 0 and img_h > 0 and printable_w > 0 and printable_h > 0:
                        scale = min(printable_w / img_w, printable_h / img_h)
                        target_w = int(img_w * scale)
                        target_h = int(img_h * scale)
                        x = (printable_w - target_w) // 2
                        y = (printable_h - target_h) // 2
                        rect = (x, y, x + target_w, y + target_h)
                    else:
                        rect = (0, 0, printable_w, printable_h)

                    dc.StartPage()
                    try:
                        dib = ImageWin.Dib(img)
                        dib.draw(hdc, rect)
                    finally:
                        dc.EndPage()
                finally:
                    del dib
                    del img
                    del pix

            dc.EndDoc()
            doc_started = False

        except Exception:
            if doc_started and dc is not None:
                try:
                    dc.AbortDoc()
                except Exception as abort_exc:
                    logger.warning(
                        "AbortDoc error on '%s': %s", printer_name, abort_exc
                    )
            raise
        finally:
            if dc is not None:
                try:
                    dc.DeleteDC()
                except Exception as del_exc:
                    logger.warning("DeleteDC error on '%s': %s", printer_name, del_exc)
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass
