"""ZeroPrint Hardware & Software Supplies Tracker.

Thread-safe tracker for paper sheets and toner (mono and color CMY) levels,
integrating software consumption estimation with Windows Spooler hardware telemetry.
"""

from __future__ import annotations

import threading
from typing import Any

from spooler.win_spooler import (
    PRINTER_STATUS_NO_TONER,
    PRINTER_STATUS_PAPER_OUT,
    PRINTER_STATUS_TONER_LOW,
    decode_printer_status,
    get_printer_alerts,
)


class SuppliesTracker:
    """Thread-safe singleton tracking paper and toner supplies."""

    DEFAULT_PAPER_CAPACITY: int = 500
    DEFAULT_TONER_MONO_CAPACITY: int = 2500
    DEFAULT_TONER_COLOR_CAPACITY: int = 1500

    _instance: SuppliesTracker | None = None
    _singleton_lock = threading.Lock()

    def __init__(
        self,
        paper_capacity: int = DEFAULT_PAPER_CAPACITY,
        toner_mono_capacity: int = DEFAULT_TONER_MONO_CAPACITY,
        toner_color_capacity: int = DEFAULT_TONER_COLOR_CAPACITY,
    ) -> None:
        if paper_capacity <= 0:
            raise ValueError(
                f"paper_capacity must be greater than 0, got {paper_capacity}"
            )
        if toner_mono_capacity <= 0:
            raise ValueError(
                f"toner_mono_capacity must be greater than 0, got {toner_mono_capacity}"
            )
        if toner_color_capacity <= 0:
            raise ValueError(
                f"toner_color_capacity must be greater than 0, got {toner_color_capacity}"
            )

        self._lock = threading.RLock()
        self.paper_capacity = int(paper_capacity)
        self.paper_remaining = int(paper_capacity)
        self.toner_mono_capacity = int(toner_mono_capacity)
        self.toner_mono_remaining = int(toner_mono_capacity)
        self.toner_color_capacity = int(toner_color_capacity)
        self.toner_color_remaining = int(toner_color_capacity)

    @classmethod
    def get_instance(cls) -> SuppliesTracker:
        """Retrieve the process-wide SuppliesTracker singleton instance."""
        if cls._instance is None:
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def reset_tracker(self) -> None:
        """Reset supplies to initial default capacities."""
        with self._lock:
            self.paper_capacity = self.DEFAULT_PAPER_CAPACITY
            self.paper_remaining = self.DEFAULT_PAPER_CAPACITY
            self.toner_mono_capacity = self.DEFAULT_TONER_MONO_CAPACITY
            self.toner_mono_remaining = self.DEFAULT_TONER_MONO_CAPACITY
            self.toner_color_capacity = self.DEFAULT_TONER_COLOR_CAPACITY
            self.toner_color_remaining = self.DEFAULT_TONER_COLOR_CAPACITY

    def record_print(self, mono_sheets: int = 0, color_sheets: int = 0) -> None:
        """Deduct paper and toner according to printed sheets (never drops below 0)."""
        m = max(0, int(mono_sheets))
        c = max(0, int(color_sheets))
        total_sheets = m + c
        with self._lock:
            self.paper_remaining = max(0, self.paper_remaining - total_sheets)
            self.toner_mono_remaining = max(0, self.toner_mono_remaining - m)
            self.toner_color_remaining = max(0, self.toner_color_remaining - c)

    def reload_paper(self, capacity: int = DEFAULT_PAPER_CAPACITY) -> None:
        """Refill paper tray to full capacity."""
        cap = int(capacity)
        if cap <= 0:
            raise ValueError(f"Paper capacity must be greater than 0, got {capacity}")
        with self._lock:
            self.paper_capacity = cap
            self.paper_remaining = self.paper_capacity

    def reload_toner(self, item: str = "all", capacity: int | None = None) -> None:
        """Refill toner cartridges ('mono', 'color', or 'all') to capacity."""
        if not item or not isinstance(item, str):
            raise ValueError("Invalid toner item")
        norm_item = item.strip().lower()
        cap: int | None = None
        if capacity is not None:
            cap = int(capacity)
            if cap <= 0:
                raise ValueError(
                    f"Toner capacity must be greater than 0, got {capacity}"
                )

        with self._lock:
            if norm_item in ("mono", "toner_mono", "black"):
                if cap is not None:
                    self.toner_mono_capacity = cap
                self.toner_mono_remaining = self.toner_mono_capacity
            elif norm_item in ("color", "toner_color", "cmy"):
                if cap is not None:
                    self.toner_color_capacity = cap
                self.toner_color_remaining = self.toner_color_capacity
            elif norm_item == "all":
                if cap is not None:
                    self.toner_mono_capacity = cap
                    self.toner_color_capacity = cap
                self.toner_mono_remaining = self.toner_mono_capacity
                self.toner_color_remaining = self.toner_color_capacity
            else:
                raise ValueError(
                    f"Unknown toner item: '{item}'. Must be 'mono', 'color', or 'all'."
                )

    def get_status(self, printer_status_mask: int = 0) -> dict[str, Any]:
        """Combine hardware spooler telemetry with software consumption status."""
        try:
            status_mask = int(printer_status_mask or 0)
        except (ValueError, TypeError):
            status_mask = 0

        with self._lock:
            # Paper calculation
            paper_pct = (
                round((self.paper_remaining / self.paper_capacity) * 100, 1)
                if self.paper_capacity > 0
                else 0.0
            )
            if self.paper_remaining == 0 or (status_mask & PRINTER_STATUS_PAPER_OUT):
                paper_status = "critical"
                paper_msg = "KÂĞIT BİTTİ"
            elif self.paper_remaining < (self.paper_capacity * 0.15):
                paper_status = "warning"
                paper_msg = "KÂĞIT AZALIYOR"
            else:
                paper_status = "ok"
                paper_msg = "NORMAL"

            # Mono toner calculation
            mono_pct = (
                round((self.toner_mono_remaining / self.toner_mono_capacity) * 100, 1)
                if self.toner_mono_capacity > 0
                else 0.0
            )
            if self.toner_mono_remaining == 0 or (
                status_mask & PRINTER_STATUS_NO_TONER
            ):
                mono_status = "critical"
                mono_msg = "TONER BİTTİ"
            elif (self.toner_mono_remaining < (self.toner_mono_capacity * 0.10)) or (
                status_mask & PRINTER_STATUS_TONER_LOW
            ):
                mono_status = "warning"
                mono_msg = "TONER AZALIYOR"
            else:
                mono_status = "ok"
                mono_msg = "NORMAL"

            # Color toner calculation
            color_pct = (
                round((self.toner_color_remaining / self.toner_color_capacity) * 100, 1)
                if self.toner_color_capacity > 0
                else 0.0
            )
            if self.toner_color_remaining == 0:
                color_status = "critical"
                color_msg = "RENKLİ TONER BİTTİ"
            elif self.toner_color_remaining < (self.toner_color_capacity * 0.10):
                color_status = "warning"
                color_msg = "RENKLİ TONER AZALIYOR"
            else:
                color_status = "ok"
                color_msg = "NORMAL"

            # Hardware alerts
            hardware_alerts = decode_printer_status(status_mask)

            status_payload: dict[str, Any] = {
                "paper": {
                    "capacity": self.paper_capacity,
                    "remaining": self.paper_remaining,
                    "percent": paper_pct,
                    "status": paper_status,
                    "message": paper_msg,
                },
                "toner_mono": {
                    "capacity": self.toner_mono_capacity,
                    "remaining": self.toner_mono_remaining,
                    "percent": mono_pct,
                    "status": mono_status,
                    "message": mono_msg,
                },
                "toner_color": {
                    "capacity": self.toner_color_capacity,
                    "remaining": self.toner_color_remaining,
                    "percent": color_pct,
                    "status": color_status,
                    "message": color_msg,
                },
                "hardware_alerts": hardware_alerts,
                "status_mask": status_mask,
            }
            status_payload["alerts"] = self._build_alerts(status_payload, status_mask)
            return status_payload

    def _build_alerts(
        self,
        status_payload: dict[str, Any],
        status_mask: int,
        printer_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Build structured Turkish alerts from supply levels and hardware flags."""
        alerts: list[dict[str, Any]] = []
        paper = status_payload["paper"]
        mono = status_payload["toner_mono"]
        color = status_payload["toner_color"]

        def _make_alert(
            code: str,
            severity: str,
            item: str,
            message: str,
            remaining: int,
            percent: float,
        ) -> dict[str, Any]:
            entry: dict[str, Any] = {
                "code": code,
                "severity": severity,
                "item": item,
                "message": message,
                "remaining": remaining,
                "percent": percent,
            }
            if printer_name:
                entry["printer"] = printer_name
            return entry

        # Paper alerts (empty=0 or hardware PAPER_OUT; low <= 10% or warning)
        if paper["status"] == "critical":
            alerts.append(
                _make_alert(
                    "paper_empty",
                    "critical",
                    "paper",
                    "Kâğıt bitti! Lütfen kâğıt tepsisini doldurun.",
                    paper["remaining"],
                    paper["percent"],
                )
            )
        elif paper["percent"] <= 10.0 or paper["status"] == "warning":
            alerts.append(
                _make_alert(
                    "paper_low",
                    "warning",
                    "paper",
                    f"Kâğıt azalıyor (%{paper['percent']}, {paper['remaining']} yaprak kaldı).",
                    paper["remaining"],
                    paper["percent"],
                )
            )

        # Mono toner alerts (empty=0 or hardware NO_TONER; low <= 10% or hardware TONER_LOW)
        if mono["status"] == "critical":
            alerts.append(
                _make_alert(
                    "toner_mono_empty",
                    "critical",
                    "toner_mono",
                    "Siyah (Mono) toner bitti! Lütfen kartuşu değiştirin.",
                    mono["remaining"],
                    mono["percent"],
                )
            )
        elif mono["percent"] <= 10.0 or mono["status"] == "warning":
            alerts.append(
                _make_alert(
                    "toner_mono_low",
                    "warning",
                    "toner_mono",
                    f"Siyah (Mono) toner azalıyor (%{mono['percent']}).",
                    mono["remaining"],
                    mono["percent"],
                )
            )

        # Color toner alerts (empty=0; low <= 10% or warning)
        if color["status"] == "critical":
            alerts.append(
                _make_alert(
                    "toner_color_empty",
                    "critical",
                    "toner_color",
                    "Renkli toner bitti! Lütfen renkli kartuşu değiştirin.",
                    color["remaining"],
                    color["percent"],
                )
            )
        elif color["percent"] <= 10.0 or color["status"] == "warning":
            alerts.append(
                _make_alert(
                    "toner_color_low",
                    "warning",
                    "toner_color",
                    f"Renkli toner azalıyor (%{color['percent']}).",
                    color["remaining"],
                    color["percent"],
                )
            )

        # Combine non-duplicate hardware status alerts (offline, paper_jam, door_open, etc.)
        if status_mask:
            hw_alerts = get_printer_alerts(
                {"name": printer_name or "", "status": status_mask}
            )
            redundant_codes = {"paper_out", "no_toner", "toner_low"}
            for hw in hw_alerts:
                if hw["code"] not in redundant_codes:
                    entry: dict[str, Any] = {
                        "code": hw["code"],
                        "severity": hw["severity"],
                        "item": "hardware",
                        "message": hw["message"],
                    }
                    if printer_name:
                        entry["printer"] = printer_name
                    alerts.append(entry)

        return alerts

    def get_alerts(
        self,
        printer_status_mask: int = 0,
        printer_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return structured Turkish alerts combining supply levels and hardware status."""
        try:
            status_mask = int(printer_status_mask or 0)
        except (ValueError, TypeError):
            status_mask = 0

        with self._lock:
            status_payload = self.get_status(status_mask)
            return self._build_alerts(
                status_payload, status_mask, printer_name=printer_name
            )


def get_supplies_tracker() -> SuppliesTracker:
    """Convenience getter for the SuppliesTracker singleton."""
    return SuppliesTracker.get_instance()


def reset_supplies_tracker() -> SuppliesTracker:
    """Convenience reset function for the SuppliesTracker singleton."""
    tracker = SuppliesTracker.get_instance()
    tracker.reset_tracker()
    return tracker
