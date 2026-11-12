"""Kiosk paper and toner supply monitoring and reset routes."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from server.state import get_state
from spooler.win_spooler import (
    get_printer_alerts,
    infer_printer_color_support,
    is_virtual_printer,
)

from .common import SuppliesResetRequest, _dedupe_alerts, _routes_attr

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/kiosk/supplies")
async def get_kiosk_supplies() -> dict[str, Any]:
    """Return paper, toner supply levels, per-printer health, and merged hardware alerts."""
    state = _routes_attr("get_state", get_state)()
    combined_status_mask = 0
    printers_health: list[dict[str, Any]] = []
    printer_hw_alerts: list[dict[str, Any]] = []

    try:
        if hasattr(state, "spooler") and state.spooler:
            printers = list(state.spooler.list_printers() or [])
            physical_printers = [
                p
                for p in printers
                if not is_virtual_printer(
                    str(
                        (
                            p.get("name") or p.get("pPrinterName")
                            if isinstance(p, dict)
                            else getattr(p, "name", "")
                        )
                        or ""
                    )
                )
            ]
            active_printers = physical_printers if physical_printers else printers

            for p in printers:
                if isinstance(p, dict):
                    p_name = str(p.get("name") or p.get("pPrinterName") or "").strip()
                    is_def = bool(p.get("is_default", False))
                    p_status = int(p.get("status", 0) or 0)
                    is_ready = bool(p.get("is_ready", p_status == 0))
                    raw_online = p.get("is_online")
                    is_online = True if raw_online is None else bool(raw_online)
                else:
                    p_name = str(getattr(p, "name", "") or "").strip()
                    is_def = bool(getattr(p, "is_default", False))
                    p_status = int(getattr(p, "status", 0) or 0)
                    is_ready = bool(getattr(p, "is_ready", p_status == 0))
                    raw_online = getattr(p, "is_online", True)
                    is_online = True if raw_online is None else bool(raw_online)

                p_alerts = get_printer_alerts(p)
                printers_health.append(
                    {
                        "name": p_name,
                        "is_default": is_def,
                        "is_online": is_online,
                        "supports_color": infer_printer_color_support(p),
                        "is_ready": is_ready,
                        "alerts": p_alerts,
                    }
                )

            for p in active_printers:
                p_status = int(
                    (
                        p.get("status", 0)
                        if isinstance(p, dict)
                        else getattr(p, "status", 0)
                    )
                    or 0
                )
                combined_status_mask |= p_status
                for pa in get_printer_alerts(p):
                    printer_hw_alerts.append({**pa, "item": "hardware"})
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to query printer status mask: %s", exc)

    status_payload = state.supplies.get_status(combined_status_mask)

    # Merge hardware alerts with supply alerts without duplicating nameless generic hardware alerts
    supply_alerts = [
        a for a in status_payload.get("alerts", []) if a.get("item") != "hardware"
    ]
    deduped_hw_alerts = _dedupe_alerts(printer_hw_alerts)
    covered_codes = {a.get("code") for a in deduped_hw_alerts}
    extra_generic_hw = [
        a
        for a in status_payload.get("alerts", [])
        if a.get("item") == "hardware" and a.get("code") not in covered_codes
    ]
    status_payload["alerts"] = _dedupe_alerts(
        supply_alerts + deduped_hw_alerts + extra_generic_hw
    )

    hw_messages: list[str] = list(status_payload.get("hardware_alerts") or [])
    for pa in deduped_hw_alerts:
        msg = pa.get("message")
        if msg and msg not in hw_messages:
            hw_messages.append(msg)
    status_payload["hardware_alerts"] = hw_messages
    status_payload["printers_health"] = printers_health

    return status_payload


@router.post("/kiosk/supplies/reset")
async def reset_kiosk_supplies(
    body: SuppliesResetRequest | None = None,
) -> dict[str, Any]:
    """Reload paper or toner levels to full capacity."""
    state = _routes_attr("get_state", get_state)()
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
