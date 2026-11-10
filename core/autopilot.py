"""
ZeroPrint Auto-Pilot (Timed Automatic Printing) Manager.

Provides thread-safe state management for Kiosk Auto-Pilot mode, allowing
the station operator to enable automatic printing for a specified duration
(e.g., 30 or 60 minutes) and automatically expiring when the timer elapses.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from spooler.win_spooler import is_virtual_printer, resolve_target_printer

logger = logging.getLogger(__name__)

DEFAULT_AUTOPILOT_MINUTES: Final[int] = 60
MAX_AUTOPILOT_MINUTES: Final[int] = 720  # 12 hours max cap


class AutoPilotManager:
    """
    Thread-safe manager for Kiosk timed auto-print (Auto-Pilot) mode.

    Tracks active status, start/expiration timestamps, configured duration,
    and count of jobs automatically printed during the active session.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        print_handler: Callable[..., Any] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._clock: Callable[[], float] = clock
        self._print_handler: Callable[..., Any] | None = print_handler
        self._is_active: bool = False
        self._started_at: float | None = None
        self._expires_at: float | None = None
        self._duration_minutes: int = 0
        self._auto_printed_count: int = 0

    def set_print_handler(self, handler: Callable[..., Any]) -> None:
        """Register the print execution callback/coroutine."""
        with self._lock:
            self._print_handler = handler

    def _check_expiration_unlocked(self) -> bool:
        """Check and update active flag if timer has elapsed. Must hold lock."""
        if (
            self._is_active
            and self._expires_at is not None
            and self._clock() >= self._expires_at
        ):
            self._is_active = False
            self._expires_at = None
        return self._is_active

    @property
    def is_active(self) -> bool:
        """Return True if Auto-Pilot is currently active and unexpired."""
        with self._lock:
            return self._check_expiration_unlocked()

    def start(
        self, duration_minutes: int = DEFAULT_AUTOPILOT_MINUTES
    ) -> dict[str, Any]:
        """
        Activate Auto-Pilot mode for the specified duration in minutes.

        Args:
            duration_minutes: Duration in minutes (clamped between 1 and 720).

        Returns:
            Current Auto-Pilot status dictionary.
        """
        try:
            clamped_minutes = max(
                1,
                min(
                    MAX_AUTOPILOT_MINUTES,
                    int(duration_minutes or DEFAULT_AUTOPILOT_MINUTES),
                ),
            )
        except (ValueError, TypeError):
            clamped_minutes = DEFAULT_AUTOPILOT_MINUTES

        with self._lock:
            now = self._clock()
            self._is_active = True
            self._started_at = now
            self._duration_minutes = clamped_minutes
            self._expires_at = now + (clamped_minutes * 60.0)
            self._auto_printed_count = 0
            return self.get_status()

    def stop(self) -> dict[str, Any]:
        """
        Deactivate Auto-Pilot mode immediately.

        Returns:
            Current Auto-Pilot status dictionary.
        """
        with self._lock:
            self._is_active = False
            self._expires_at = None
            return self.get_status()

    def record_auto_print(self, count: int = 1) -> None:
        """Increment the counter of jobs printed by Auto-Pilot."""
        with self._lock:
            self._auto_printed_count += max(0, int(count))

    def get_status(self) -> dict[str, Any]:
        """Return a snapshot dictionary of the current Auto-Pilot state."""
        with self._lock:
            active = self._check_expiration_unlocked()
            now = self._clock()
            if active and self._expires_at is not None:
                remaining_seconds = max(0, round(self._expires_at - now))
                expires_iso: str | None = datetime.fromtimestamp(
                    self._expires_at, tz=UTC
                ).isoformat()
                started_iso: str | None = (
                    datetime.fromtimestamp(self._started_at, tz=UTC).isoformat()
                    if self._started_at is not None
                    else None
                )
            else:
                remaining_seconds = 0
                expires_iso = None
                started_iso = None

            return {
                "is_active": active,
                "started_at": self._started_at if active else None,
                "started_at_iso": started_iso,
                "expires_at": self._expires_at if active else None,
                "expires_at_iso": expires_iso,
                "remaining_seconds": remaining_seconds,
                "duration_minutes": self._duration_minutes if active else 0,
                "auto_printed_count": self._auto_printed_count,
            }

    def process_job(self, job_id: str, **kwargs: Any) -> Any:
        """
        Process a job under Auto-Pilot mode.

        If Auto-Pilot is inactive, returns False immediately.
        If active, delegates to the registered print handler. If the handler returns
        an awaitable (coroutine), returns an awaitable that increments the auto-print
        count upon successful completion. If the handler is synchronous, increments
        the counter immediately and returns the result.
        """
        with self._lock:
            if not self._check_expiration_unlocked():
                return False

        handler = self._print_handler
        if handler is None:
            self.record_auto_print(1)
            return True

        res = handler(job_id, **kwargs)
        if inspect.isawaitable(res):

            async def _await_and_record() -> Any:
                ret = await res
                self.record_auto_print(1)
                return ret

            return _await_and_record()

        self.record_auto_print(1)
        return res


def select_best_printer_for_job(
    spooler: Any,
    color: bool = False,
    preferred: str | None = "auto",
) -> str:
    """
    Select the most appropriate ready printer for a print job.

    If `preferred` is a specific printer name, uses it directly.
    If `color=True` and `preferred` is 'auto', prefers a ready physical printer
    with 'color' or 'renkli' in its name if available, otherwise falls back to
    `resolve_target_printer(spooler, preferred)`.
    """
    pref = (preferred or "").strip()
    if pref and pref.lower() not in ("auto", "otomatik"):
        return pref

    if color and hasattr(spooler, "list_printers"):
        try:
            printers = spooler.list_printers() or []
            for p in printers:
                if isinstance(p, dict):
                    name = str(p.get("name") or p.get("pPrinterName") or "").strip()
                    status = int(p.get("status", 0) or 0)
                    is_ready = bool(p.get("is_ready", status == 0))
                    is_color_flag = bool(p.get("is_color", False))
                else:
                    name = str(getattr(p, "name", "")).strip()
                    status = int(getattr(p, "status", 0) or 0)
                    is_ready = bool(getattr(p, "is_ready", status == 0))
                    is_color_flag = bool(getattr(p, "is_color", False))

                if not name or is_virtual_printer(name) or not is_ready or status != 0:
                    continue

                low_name = name.lower()
                if is_color_flag or any(
                    kw in low_name for kw in ("color", "colour", "renkli")
                ):
                    return name
        except Exception:  # noqa: BLE001, S110
            pass

    return resolve_target_printer(spooler, preferred)
