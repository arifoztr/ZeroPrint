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
    import win32gui
except ImportError:  # pragma: no cover
    win32gui = None  # type: ignore[assignment]

try:
    import pythoncom
except ImportError:  # pragma: no cover
    pythoncom = None  # type: ignore[assignment]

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
        supports_color: Optional explicit color capability flag (None = infer).
        is_online: Whether the printer is online (inferred from status if None).
        port_name: Optional Windows spooler port name (e.g. 'USB001', 'IP_192.168.1.50').
    """

    name: str
    is_default: bool = False
    status: int = 0
    is_ready: bool = True
    supports_color: bool | None = None
    is_online: bool | None = None
    port_name: str | None = None

    def __post_init__(self) -> None:
        if self.is_online is None:
            try:
                mask = int(self.status or 0)
            except (ValueError, TypeError):
                mask = 0
            self.is_online = not bool(
                mask
                & (
                    PRINTER_STATUS_OFFLINE
                    | PRINTER_STATUS_NOT_AVAILABLE
                    | PRINTER_STATUS_SERVER_UNKNOWN
                )
            )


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
PRINTER_ATTRIBUTE_WORK_OFFLINE: int = 0x00000400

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

# Windows GDI DEVMODE Fields and Settings Constants
DM_ORIENTATION: int = (
    getattr(win32con, "DM_ORIENTATION", 0x00000001) if win32con else 0x00000001
)
DM_PAPERSIZE: int = (
    getattr(win32con, "DM_PAPERSIZE", 0x00000002) if win32con else 0x00000002
)
DM_COPIES: int = getattr(win32con, "DM_COPIES", 0x00000100) if win32con else 0x00000100
DM_COLOR: int = getattr(win32con, "DM_COLOR", 0x00000800) if win32con else 0x00000800
DM_DUPLEX: int = getattr(win32con, "DM_DUPLEX", 0x00001000) if win32con else 0x00001000

DMORIENT_PORTRAIT: int = getattr(win32con, "DMORIENT_PORTRAIT", 1) if win32con else 1
DMORIENT_LANDSCAPE: int = getattr(win32con, "DMORIENT_LANDSCAPE", 2) if win32con else 2

DMPAPER_LETTER: int = getattr(win32con, "DMPAPER_LETTER", 1) if win32con else 1
DMPAPER_LEGAL: int = getattr(win32con, "DMPAPER_LEGAL", 5) if win32con else 5
DMPAPER_A4: int = getattr(win32con, "DMPAPER_A4", 9) if win32con else 9
DMPAPER_A3: int = getattr(win32con, "DMPAPER_A3", 8) if win32con else 8
DMPAPER_A5: int = getattr(win32con, "DMPAPER_A5", 11) if win32con else 11

DMCOLOR_MONOCHROME: int = getattr(win32con, "DMCOLOR_MONOCHROME", 1) if win32con else 1
DMCOLOR_COLOR: int = getattr(win32con, "DMCOLOR_COLOR", 2) if win32con else 2

DMDUP_SIMPLEX: int = getattr(win32con, "DMDUP_SIMPLEX", 1) if win32con else 1
DMDUP_VERTICAL: int = getattr(win32con, "DMDUP_VERTICAL", 2) if win32con else 2
DMDUP_HORIZONTAL: int = getattr(win32con, "DMDUP_HORIZONTAL", 3) if win32con else 3


def configure_devmode(
    devmode: Any,
    duplex: bool | str | int | None = None,
    paper_size: str | int | None = None,
    orientation: str | int | None = None,
    color: bool | int | None = None,
    copies: int | None = None,
) -> Any:
    """Configures a Windows PyDEVMODE structure with requested printing parameters.

    Args:
        devmode: PyDEVMODE or mock DevMode instance.
        duplex: bool (True=vertical/long-edge, False=simplex) or str ("vertical",
            "horizontal", "simplex") or int (DMDUP_*).
        paper_size: str ("A4", "A3", "Letter") or int (DMPAPER_*).
        orientation: str ("portrait", "landscape") or int (DMORIENT_*).
        color: bool (True=color, False=monochrome) or int (DMCOLOR_*).
        copies: int (number of copies, >= 1).

    Returns:
        The modified devmode instance.
    """
    if devmode is None:
        return None

    fields = getattr(devmode, "Fields", 0)

    # 1. Duplex
    if duplex is not None:
        dup_val: int = DMDUP_SIMPLEX
        if isinstance(duplex, bool):
            dup_val = DMDUP_VERTICAL if duplex else DMDUP_SIMPLEX
        elif isinstance(duplex, str):
            low = duplex.lower().strip()
            if low in ("vertical", "long", "long-edge", "two-sided-long-edge"):
                dup_val = DMDUP_VERTICAL
            elif low in ("horizontal", "short", "short-edge", "two-sided-short-edge"):
                dup_val = DMDUP_HORIZONTAL
            else:
                dup_val = DMDUP_SIMPLEX
        elif isinstance(duplex, int):
            dup_val = (
                duplex
                if duplex in (DMDUP_SIMPLEX, DMDUP_VERTICAL, DMDUP_HORIZONTAL)
                else DMDUP_SIMPLEX
            )

        devmode.Duplex = dup_val
        fields |= DM_DUPLEX

    # 2. Paper Size
    if paper_size is not None:
        size_val: int = DMPAPER_A4
        if isinstance(paper_size, str):
            ps = paper_size.upper().strip()
            if ps == "A3":
                size_val = DMPAPER_A3
            elif ps == "A4":
                size_val = DMPAPER_A4
            elif ps == "LETTER":
                size_val = DMPAPER_LETTER
            elif ps == "LEGAL":
                size_val = DMPAPER_LEGAL
            elif ps == "A5":
                size_val = DMPAPER_A5
            else:
                size_val = DMPAPER_A4
        elif isinstance(paper_size, int):
            size_val = paper_size

        devmode.PaperSize = size_val
        fields |= DM_PAPERSIZE

    # 3. Orientation
    if orientation is not None and orientation != "auto":
        orient_val: int = DMORIENT_PORTRAIT
        if isinstance(orientation, str):
            o = orientation.lower().strip()
            if o == "landscape":
                orient_val = DMORIENT_LANDSCAPE
            else:
                orient_val = DMORIENT_PORTRAIT
        elif isinstance(orientation, int):
            orient_val = (
                orientation
                if orientation in (DMORIENT_PORTRAIT, DMORIENT_LANDSCAPE)
                else DMORIENT_PORTRAIT
            )

        devmode.Orientation = orient_val
        fields |= DM_ORIENTATION

    # 4. Color
    if color is not None:
        col_val = (
            DMCOLOR_COLOR
            if (color is True or color == DMCOLOR_COLOR)
            else DMCOLOR_MONOCHROME
        )
        devmode.Color = col_val
        fields |= DM_COLOR

    # 5. Copies
    if copies is not None and copies >= 1:
        devmode.Copies = int(copies)
        fields |= DM_COPIES

    devmode.Fields = fields
    return devmode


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


BLOCKING_PRINTER_STATUS_MASK: int = (
    PRINTER_STATUS_OFFLINE
    | PRINTER_STATUS_ERROR
    | PRINTER_STATUS_PAPER_OUT
    | PRINTER_STATUS_NO_TONER
    | PRINTER_STATUS_PAPER_JAM
    | PRINTER_STATUS_DOOR_OPEN
    | PRINTER_STATUS_NOT_AVAILABLE
    | PRINTER_STATUS_PAUSED
    | PRINTER_STATUS_USER_INTERVENTION
    | PRINTER_STATUS_OUT_OF_MEMORY
    | PRINTER_STATUS_SERVER_UNKNOWN
)

PRINTER_ALERT_DEFINITIONS: tuple[tuple[int, str, str, str], ...] = (
    (PRINTER_STATUS_OFFLINE, "offline", "critical", "Yazıcı çevrimdışı"),
    (PRINTER_STATUS_ERROR, "error", "critical", "Yazıcı hatası"),
    (PRINTER_STATUS_PAPER_OUT, "paper_out", "critical", "Yazıcıda kâğıt bitti"),
    (PRINTER_STATUS_NO_TONER, "no_toner", "critical", "Toner bitti"),
    (PRINTER_STATUS_PAPER_JAM, "paper_jam", "critical", "Kâğıt sıkışması"),
    (PRINTER_STATUS_DOOR_OPEN, "door_open", "critical", "Kapak açık"),
    (
        PRINTER_STATUS_NOT_AVAILABLE,
        "not_available",
        "critical",
        "Yazıcı kullanılamıyor",
    ),
    (
        PRINTER_STATUS_USER_INTERVENTION,
        "user_intervention",
        "critical",
        "Kullanıcı müdahalesi gerekli",
    ),
    (
        PRINTER_STATUS_OUT_OF_MEMORY,
        "out_of_memory",
        "critical",
        "Yazıcı hafızası dolu",
    ),
    (PRINTER_STATUS_SERVER_UNKNOWN, "server_unknown", "critical", "Sunucu bilinmiyor"),
    (PRINTER_STATUS_PAUSED, "paused", "warning", "Yazıcı duraklatıldı"),
    (PRINTER_STATUS_TONER_LOW, "toner_low", "warning", "Toner seviyesi düşük"),
    (
        PRINTER_STATUS_PAPER_PROBLEM,
        "paper_problem",
        "warning",
        "Kâğıt besleme sorunu",
    ),
    (
        PRINTER_STATUS_MANUAL_FEED,
        "manual_feed",
        "warning",
        "Manuel kâğıt besleme gerekli",
    ),
    (
        PRINTER_STATUS_OUTPUT_BIN_FULL,
        "output_bin_full",
        "warning",
        "Çıkış tepsisi dolu",
    ),
    (PRINTER_STATUS_PAGE_PUNT, "page_punt", "warning", "Sayfa yazdırılamadı"),
    (PRINTER_STATUS_BUSY, "busy", "info", "Yazıcı meşgul"),
    (PRINTER_STATUS_PRINTING, "printing", "info", "Yazdırılıyor"),
    (PRINTER_STATUS_WARMING_UP, "warming_up", "info", "Isınıyor"),
    (PRINTER_STATUS_INITIALIZING, "initializing", "info", "Başlatılıyor"),
    (PRINTER_STATUS_POWER_SAVE, "power_save", "info", "Güç tasarrufu modunda"),
)

_DC_COLORDEVICE: int = getattr(win32con, "DC_COLORDEVICE", 32) if win32con else 32

_MONO_EXPLICIT_KEYWORDS: tuple[str, ...] = (
    "mono",
    "monochrome",
    "b/w",
    "s/b",
    "black & white",
    "black and white",
    "siyah beyaz",
)

_COLOR_KEYWORDS: tuple[str, ...] = (
    "color",
    "renkli",
    "cmyk",
    "inkjet",
    "ecotank",
    "pixma",
    "deskjet",
    "officejet",
)


def infer_printer_color_support(printer: PrinterInfo | dict[str, Any] | str) -> bool:
    """Infer whether a printer supports color printing.

    Checks explicit `supports_color` / `is_color` first, then Win32
    `DC_COLORDEVICE` capability if available, and finally safe model-name
    heuristics. Unknown models default to False.
    """
    explicit: Any = None
    name = ""
    if isinstance(printer, str):
        name = printer.strip()
    elif isinstance(printer, dict):
        name = str(printer.get("name") or printer.get("pPrinterName") or "").strip()
        explicit = printer.get("supports_color")
        if explicit is None:
            explicit = printer.get("is_color")
    else:
        name = str(getattr(printer, "name", "") or "").strip()
        explicit = getattr(printer, "supports_color", None)
        if explicit is None:
            explicit = getattr(printer, "is_color", None)

    if explicit is not None:
        return bool(explicit)

    if name and win32print is not None and hasattr(win32print, "DeviceCapabilities"):
        try:
            cap = win32print.DeviceCapabilities(name, "", _DC_COLORDEVICE)
            if isinstance(cap, int) and not isinstance(cap, bool) and cap in (0, 1):
                return bool(cap)
        except Exception as exc:  # noqa: BLE001
            logger.debug("DeviceCapabilities failed for '%s': %s", name, exc)

    low = name.lower()
    if not low:
        return False

    if any(kw in low for kw in _MONO_EXPLICIT_KEYWORDS):
        return False

    if any(kw in low for kw in _COLOR_KEYWORDS):
        return True

    if "laserjet" in low:
        return False

    return False


def get_printer_alerts(printer: PrinterInfo | dict[str, Any]) -> list[dict[str, str]]:
    """Inspect a printer's status bitmask and online state to return structured alerts."""
    if isinstance(printer, dict):
        name = str(printer.get("name") or printer.get("pPrinterName") or "").strip()
        try:
            mask = int(printer.get("status", 0) or 0)
        except (ValueError, TypeError):
            mask = 0
        is_online = printer.get("is_online")
    else:
        name = str(getattr(printer, "name", "") or "").strip()
        try:
            mask = int(getattr(printer, "status", 0) or 0)
        except (ValueError, TypeError):
            mask = 0
        is_online = getattr(printer, "is_online", None)

    alerts: list[dict[str, str]] = []
    seen_codes: set[str] = set()

    if mask:
        for flag, code, severity, message in PRINTER_ALERT_DEFINITIONS:
            if mask & flag:
                seen_codes.add(code)
                alerts.append(
                    {
                        "code": code,
                        "severity": severity,
                        "message": message,
                        "printer": name,
                    }
                )

    if is_online is False and "offline" not in seen_codes:
        alerts.insert(
            0,
            {
                "code": "offline",
                "severity": "critical",
                "message": "Yazıcı çevrimdışı",
                "printer": name,
            },
        )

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


def _normalize_printer_entry(p: Any) -> dict[str, Any] | None:
    """Normalize a PrinterInfo or dict descriptor into a routing dict."""
    if isinstance(p, dict):
        name = str(p.get("name") or p.get("pPrinterName") or "").strip()
        is_def = bool(p.get("is_default", False))
        try:
            status = int(p.get("status", 0) or 0)
        except (ValueError, TypeError):
            status = 0
        is_ready = bool(p.get("is_ready", status == 0))
        is_online = p.get("is_online")
    else:
        name = str(getattr(p, "name", "") or "").strip()
        is_def = bool(getattr(p, "is_default", False))
        try:
            status = int(getattr(p, "status", 0) or 0)
        except (ValueError, TypeError):
            status = 0
        is_ready = bool(getattr(p, "is_ready", status == 0))
        is_online = getattr(p, "is_online", None)

    if not name:
        return None

    if is_online is None:
        is_online = not bool(
            status
            & (
                PRINTER_STATUS_OFFLINE
                | PRINTER_STATUS_NOT_AVAILABLE
                | PRINTER_STATUS_SERVER_UNKNOWN
            )
        )
    else:
        is_online = bool(is_online)

    has_blocking_flag = bool(status & BLOCKING_PRINTER_STATUS_MASK)
    is_operational = is_online and is_ready and not has_blocking_flag
    is_non_blocked = is_online and not has_blocking_flag

    return {
        "name": name,
        "is_default": is_def,
        "status": status,
        "is_ready": is_ready,
        "is_online": is_online,
        "is_operational": is_operational,
        "is_non_blocked": is_non_blocked,
        "supports_color": infer_printer_color_support(p),
        "raw": p,
    }


def _pick_default_or_first(pool: list[dict[str, Any]]) -> dict[str, Any]:
    for item in pool:
        if item["is_default"]:
            return item
    return pool[0]


def select_idle_printer_from_list(
    printers: list[Any],
    preferred: str | None = None,
    color: bool | None = None,
) -> str | None:
    """Select the best candidate printer from a list of printer descriptors or dicts.

    Args:
        printers: List of PrinterInfo instances or dict representations.
        preferred: Optional preferred printer name or 'auto'/'otomatik'.
        color: Optional color preference (True = prefer color printer,
            False = prefer monochrome/laser printer, None = default behavior).

    Returns:
        str | None: Selected printer name, or None if no suitable printer is found.
    """
    pref = (preferred or "").strip()
    if pref and pref.lower() not in ("auto", "otomatik"):
        return pref

    if not printers:
        return None

    normalized = [
        entry for p in printers if (entry := _normalize_printer_entry(p)) is not None
    ]
    if not normalized:
        return None

    # Deprioritize virtual document writers if any physical/other printer is present
    non_virtual = [p for p in normalized if not is_virtual_printer(p["name"])]
    candidates = non_virtual if non_virtual else normalized

    # Tier 1: Ready/Idle AND online AND no blocking flags
    ready_pool = [p for p in candidates if p["is_operational"] and p["status"] == 0]
    # Tier 2: Online and not blocked (e.g. TONER_LOW, POWER_SAVE, BUSY)
    non_blocked_pool = [p for p in candidates if p["is_non_blocked"]]
    pool = ready_pool or non_blocked_pool or candidates

    if color is True:
        color_pool = [p for p in pool if p["supports_color"]]
        if color_pool:
            return _pick_default_or_first(color_pool)["name"]
        return _pick_default_or_first(pool)["name"]

    if color is False:
        mono_pool = [p for p in pool if not p["supports_color"]]
        if mono_pool:
            return _pick_default_or_first(mono_pool)["name"]
        return _pick_default_or_first(pool)["name"]

    return _pick_default_or_first(pool)["name"]


def resolve_target_printer(
    spooler: Any,
    preferred: str | None = None,
    color: bool | None = None,
) -> str:
    """Resolve target printer from spooler and user preference.

    Allows manual printer selection by operator and defaults to auto-selecting
    the best idle printer when preferred is 'auto', 'otomatik', or empty.

    Args:
        spooler: A WindowsSpooler or mock spooler instance.
        preferred: Requested printer name, or 'auto'/'otomatik'/empty.
        color: Optional color requirement (True=color, False=mono, None=any).

    Returns:
        str: Selected printer name.

    Raises:
        HTTPException: If no connected or suitable printer is found (HTTP 502).
    """
    pref = (preferred or "").strip()
    if pref and pref.lower() not in ("auto", "otomatik"):
        return pref

    chosen: str | None = None
    if color is not None and hasattr(spooler, "list_printers"):
        try:
            printers = spooler.list_printers()
            chosen = select_idle_printer_from_list(printers, pref, color=color)
        except Exception as exc:  # noqa: BLE001
            logger.warning("spooler.list_printers call failed: %s", exc)

    if not chosen and hasattr(spooler, "select_idle_printer"):
        try:
            if color is not None:
                try:
                    chosen = spooler.select_idle_printer(pref, color=color)
                except TypeError:
                    chosen = spooler.select_idle_printer(pref)
            else:
                chosen = spooler.select_idle_printer(pref)
        except Exception as exc:  # noqa: BLE001
            logger.warning("select_idle_printer call failed: %s", exc)

    if not chosen and hasattr(spooler, "list_printers"):
        try:
            printers = spooler.list_printers()
            chosen = select_idle_printer_from_list(printers, pref, color=color)
        except Exception as exc:  # noqa: BLE001
            logger.warning("spooler.list_printers call failed: %s", exc)

    if not chosen:
        raise HTTPException(
            status_code=502, detail="Bagli veya uygun yazici bulunamadi"
        )

    return chosen


def select_smart_printer(
    spooler: Any,
    preferred: str | None = None,
    color: bool = False,
    supplies_tracker: Any = None,
) -> dict[str, Any]:
    """Select the optimal printer with routing explanation and live hardware/supplies alerts.

    Returns:
        dict with keys:
            - "printer": Selected printer name.
            - "routing_reason": Human-readable Turkish explanation of the routing decision.
            - "alerts": Combined list of structured alert dicts from hardware & supplies.
    """
    pref = (preferred or "").strip()
    printers: list[Any] = []
    if hasattr(spooler, "list_printers"):
        try:
            printers = list(spooler.list_printers() or [])
        except Exception as exc:  # noqa: BLE001
            logger.warning("spooler.list_printers call failed: %s", exc)
            printers = []

    alerts: list[dict[str, Any]] = []
    for p in printers:
        alerts.extend(get_printer_alerts(p))

    is_manual = bool(pref and pref.lower() not in ("auto", "otomatik"))
    if is_manual:
        chosen = pref
        routing_reason = f"Manuel yazıcı seçimi: {chosen}"
    else:
        chosen = select_idle_printer_from_list(printers, pref, color=color)
        if not chosen:
            chosen = resolve_target_printer(spooler, pref, color=color)

        chosen_entry = next(
            (
                _normalize_printer_entry(p)
                for p in printers
                if (_normalize_printer_entry(p) or {}).get("name") == chosen
            ),
            None,
        )
        chosen_is_color = (
            chosen_entry["supports_color"]
            if chosen_entry is not None
            else infer_printer_color_support(chosen)
        )

        if color:
            if chosen_is_color:
                routing_reason = (
                    f"Renkli baskı için uygun renkli yazıcı seçildi: {chosen}"
                )
            else:
                routing_reason = f"Uygun renkli yazıcı bulunamadı; hazır yazıcıya yönlendirildi: {chosen}"
                alerts.append(
                    {
                        "code": "color_fallback_mono",
                        "severity": "warning",
                        "message": f"Renkli yazıcı hazır değil, {chosen} (siyah-beyaz) kullanılıyor.",
                        "printer": chosen,
                    }
                )
        else:
            if not chosen_is_color:
                routing_reason = (
                    f"Siyah-beyaz baskı için hızlı mono/lazer yazıcı seçildi: {chosen}"
                )
            else:
                routing_reason = f"Uygun mono yazıcı bulunamadı; hazır yazıcıya yönlendirildi: {chosen}"

    if supplies_tracker is not None:
        chosen_status_mask = 0
        for p in printers:
            entry = _normalize_printer_entry(p)
            if entry and entry["name"] == chosen:
                chosen_status_mask = entry["status"]
                break

        if hasattr(supplies_tracker, "get_alerts"):
            try:
                supply_alerts = supplies_tracker.get_alerts(
                    printer_status_mask=chosen_status_mask,
                    printer_name=chosen,
                )
                for sa in supply_alerts:
                    if sa.get("item") in ("paper", "toner_mono", "toner_color"):
                        alerts.append(sa)
            except Exception as exc:  # noqa: BLE001
                logger.warning("supplies_tracker.get_alerts failed: %s", exc)

    return {
        "printer": chosen,
        "routing_reason": routing_reason,
        "alerts": alerts,
    }


class WindowsSpooler:
    """Interface for Windows Print Spooler management and raw stream transmission."""

    def decode_status(self, status_mask: int) -> list[str]:
        """Decode a Windows spooler status bitmask into human-readable alerts."""
        return decode_printer_status(status_mask)

    def select_idle_printer(
        self,
        preferred: str | None = None,
        color: bool | None = None,
    ) -> str | None:
        """Select the best ready/idle printer, supporting manual override.

        Args:
            preferred: Optional preferred printer name or 'auto'/'otomatik'.
            color: Optional color requirement (True=color, False=mono, None=any).

        Returns:
            str | None: Selected printer name, or None if no printers available.
        """
        pref = (preferred or "").strip()
        if pref and pref.lower() not in ("auto", "otomatik"):
            return pref

        printers = self.list_printers()
        return select_idle_printer_from_list(printers, pref, color=color)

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
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to retrieve default printer: %s", exc)
                default_printer = None

        try:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            raw_printers = win32print.EnumPrinters(flags)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to enumerate printers via win32print: %s", exc)
            return []

        if not raw_printers:
            return []

        printers: list[PrinterInfo] = []
        seen_names: set[str] = set()

        for item in raw_printers:
            name = ""
            status = 0
            attrs = 0
            port_name: str | None = None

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
                if "Attributes" in item:
                    try:
                        attrs = int(item["Attributes"])
                    except (ValueError, TypeError):
                        attrs = 0
                elif "attributes" in item:
                    try:
                        attrs = int(item["attributes"])
                    except (ValueError, TypeError):
                        attrs = 0
                raw_port = item.get("pPortName") or item.get("port_name")
                if isinstance(raw_port, str) and raw_port.strip():
                    port_name = raw_port.strip()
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
                    if len(item) > 13 and isinstance(item[13], int):
                        attrs = int(item[13])
                    if len(item) >= 19 and isinstance(item[3], str) and item[3].strip():
                        port_name = item[3].strip()
            elif isinstance(item, str):
                name = item.strip()

            if not name or name in seen_names:
                continue

            seen_names.add(name)

            if bool(attrs & PRINTER_ATTRIBUTE_WORK_OFFLINE):
                status |= PRINTER_STATUS_OFFLINE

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
                            if "Attributes" in info_dict:
                                try:
                                    attrs = int(info_dict["Attributes"])
                                except (ValueError, TypeError):
                                    pass
                            elif "attributes" in info_dict:
                                try:
                                    attrs = int(info_dict["attributes"])
                                except (ValueError, TypeError):
                                    pass
                            raw_port = info_dict.get("pPortName") or info_dict.get(
                                "port_name"
                            )
                            if isinstance(raw_port, str) and raw_port.strip():
                                port_name = raw_port.strip()
                        elif isinstance(info_dict, (tuple, list)):
                            if len(info_dict) > 18:
                                status = int(info_dict[18])
                            if len(info_dict) > 13:
                                try:
                                    attrs = int(info_dict[13])
                                except (ValueError, TypeError):
                                    pass
                            if (
                                len(info_dict) > 3
                                and isinstance(info_dict[3], str)
                                and info_dict[3].strip()
                            ):
                                port_name = info_dict[3].strip()
                    finally:
                        win32print.ClosePrinter(h_printer)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("GetPrinter failed for '%s': %s", name, exc)

            if bool(attrs & PRINTER_ATTRIBUTE_WORK_OFFLINE):
                status |= PRINTER_STATUS_OFFLINE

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
                    port_name=port_name,
                )
            )

        return printers

    def get_printer_port(self, printer_name: str) -> str | None:
        """Safely query the Windows Spooler port name (pPortName) for a printer."""
        if (
            not printer_name
            or not printer_name.strip()
            or win32print is None
            or not hasattr(win32print, "OpenPrinter")
            or not hasattr(win32print, "GetPrinter")
        ):
            return None
        try:
            h_printer = win32print.OpenPrinter(printer_name)
            try:
                info = win32print.GetPrinter(h_printer, 2)
                if isinstance(info, dict):
                    raw_port = info.get("pPortName") or info.get("port_name")
                    if isinstance(raw_port, str) and raw_port.strip():
                        return raw_port.strip()
                elif (
                    isinstance(info, (tuple, list))
                    and len(info) > 3
                    and isinstance(info[3], str)
                    and info[3].strip()
                ):
                    return info[3].strip()
            finally:
                win32print.ClosePrinter(h_printer)
        except Exception as exc:  # noqa: BLE001
            logger.debug("get_printer_port failed for '%s': %s", printer_name, exc)
            return None
        return None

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
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "EndPagePrinter error on '%s': %s", printer_name, exc
                        )
            finally:
                try:
                    win32print.EndDocPrinter(h_printer)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("EndDocPrinter error on '%s': %s", printer_name, exc)

            try:
                return int(job_id)
            except (TypeError, ValueError):
                return 1
        finally:
            win32print.ClosePrinter(h_printer)

    def get_printer_devmode(self, printer_name: str) -> Any:
        """Retrieve the PyDEVMODE structure for the specified printer, or None."""
        if (
            win32print is None
            or not hasattr(win32print, "OpenPrinter")
            or not hasattr(win32print, "GetPrinter")
        ):
            return None
        try:
            h_printer = win32print.OpenPrinter(printer_name)
            try:
                info = win32print.GetPrinter(h_printer, 2)
                if isinstance(info, dict):
                    return info.get("pDevMode")
                elif isinstance(info, (tuple, list)) and len(info) > 7:
                    return info[7]
            finally:
                win32print.ClosePrinter(h_printer)
        except Exception as exc:  # noqa: BLE001
            logger.debug("get_printer_devmode failed for '%s': %s", printer_name, exc)
            return None
        return None

    def _apply_devmode(
        self,
        printer_name: str,
        dc: Any,
        duplex: bool | str | int = False,
        paper_size: str | int = "A4",
        orientation: str | int = "auto",
        color: bool | int = False,
        copies: int = 1,
    ) -> Any:
        """Configures DEVMODE (duplex, paper size, orientation, color) on printer DC."""
        if win32print is None or win32gui is None or dc is None:
            return None

        devmode = self.get_printer_devmode(printer_name)
        if devmode is None:
            return None

        try:
            configure_devmode(
                devmode,
                duplex=duplex,
                paper_size=paper_size,
                orientation=orientation,
                color=color,
                copies=copies,
            )
            hdc = dc.GetHandleOutput() if hasattr(dc, "GetHandleOutput") else None
            if hdc and hasattr(win32gui, "ResetDC"):
                reset_res = win32gui.ResetDC(hdc, devmode)
                if not reset_res:
                    logger.warning(
                        "win32gui.ResetDC failed for '%s' (hdc=%s); reverting to default DC settings.",
                        printer_name,
                        hdc,
                    )
                    return None
                logger.debug(
                    "Applied DEVMODE to '%s': duplex=%s, paper=%s, orient=%s, color=%s, copies=%s",
                    printer_name,
                    duplex,
                    paper_size,
                    orientation,
                    color,
                    copies,
                )
            return devmode
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to apply DEVMODE on '%s': %s", printer_name, exc)
            return None

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        dpi: int = 200,
        duplex: bool | str = False,
        paper_size: str = "A4",
        orientation: str = "auto",
        copies: int = 1,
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
            paper_size: Target paper format (e.g. 'A4', 'A3', 'Letter').
            orientation: Page orientation ('auto', 'portrait', 'landscape').
            copies: Number of copies to configure on the print device.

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
        com_initialized = False

        if pythoncom is not None and hasattr(pythoncom, "CoInitialize"):
            try:
                pythoncom.CoInitialize()
                com_initialized = True
            except Exception as exc:  # noqa: BLE001
                logger.debug("CoInitialize skipped: %s", exc)

        try:
            doc = pymupdf.open(stream=bytes(pdf_data), filetype="pdf")

            # Determine auto orientation if requested
            resolved_orientation = orientation
            if resolved_orientation == "auto":
                try:
                    first_page = doc[0]
                    resolved_orientation = (
                        "landscape"
                        if first_page.rect.width > first_page.rect.height
                        else "portrait"
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Auto orientation check failed: %s", exc)
                    resolved_orientation = "portrait"

            dc = win32ui.CreateDC()
            dc.CreatePrinterDC(printer_name)

            self._apply_devmode(
                printer_name=printer_name,
                dc=dc,
                duplex=duplex,
                paper_size=paper_size,
                orientation=resolved_orientation,
                color=color,
                copies=copies,
            )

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
                except Exception as abort_exc:  # noqa: BLE001
                    logger.warning(
                        "AbortDoc error on '%s': %s", printer_name, abort_exc
                    )
            raise
        finally:
            if dc is not None:
                try:
                    dc.DeleteDC()
                except Exception as del_exc:  # noqa: BLE001
                    logger.warning("DeleteDC error on '%s': %s", printer_name, del_exc)
            if doc is not None:
                try:
                    doc.close()
                except Exception as close_exc:  # noqa: BLE001
                    logger.debug(
                        "doc.close() error on '%s': %s", printer_name, close_exc
                    )
            if (
                com_initialized
                and pythoncom is not None
                and hasattr(pythoncom, "CoUninitialize")
            ):
                try:
                    pythoncom.CoUninitialize()
                except Exception as com_exc:  # noqa: BLE001
                    logger.debug("CoUninitialize error: %s", com_exc)
