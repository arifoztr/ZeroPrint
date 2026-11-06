"""Windows Print Spooler integration module for ZeroPrint.

Provides direct interaction with the Windows Spooler API (via pywin32 / win32print)
to enumerate installed printers and send raw byte payloads directly from memory
without disk serialization (Zero-Download Silent Print / G-D6).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Union

logger = logging.getLogger(__name__)

try:
    import win32print
except ImportError:  # pragma: no cover
    win32print = None  # type: ignore[assignment]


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


class WindowsSpooler:
    """Interface for Windows Print Spooler management and raw stream transmission."""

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
            logger.warning("win32print module is not available; returning empty printer list.")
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
            if status == 0 and hasattr(win32print, "OpenPrinter") and hasattr(win32print, "GetPrinter"):
                try:
                    h_printer = win32print.OpenPrinter(name)
                    try:
                        info_dict = win32print.GetPrinter(h_printer, 2)
                        if isinstance(info_dict, dict):
                            status = int(info_dict.get("Status", 0))
                        elif isinstance(info_dict, (tuple, list)) and len(info_dict) > 18:
                            status = int(info_dict[18])
                    finally:
                        win32print.ClosePrinter(h_printer)
                except Exception:
                    pass

            is_def = False
            if default_printer:
                is_def = (name == default_printer) or (name.lower() == default_printer.lower())

            is_ready = (status == 0)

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
        data: Union[bytes, bytearray],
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
            raise TypeError(f"data must be bytes or bytearray, got {type(data).__name__}")
        if not printer_name or not printer_name.strip():
            raise ValueError("printer_name cannot be empty.")
        if not job_title or not job_title.strip():
            job_title = "ZeroPrint Document"

        if win32print is None:
            raise RuntimeError("win32print module is not available in the current environment.")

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
                        logger.warning("EndPagePrinter error on '%s': %s", printer_name, exc)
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
