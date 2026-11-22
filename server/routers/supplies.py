"""Kiosk paper and toner supply monitoring, SNMP telemetry, and reset routes."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from core.snmp_supplies import (
    get_snmp_monitor,
    validate_printer_name,
    validate_snmp_community,
    validate_snmp_host,
)
from server.state import get_state
from spooler.win_spooler import (
    PRINTER_STATUS_NO_TONER,
    PRINTER_STATUS_PAPER_OUT,
    PRINTER_STATUS_TONER_LOW,
    get_printer_alerts,
    infer_printer_color_support,
    is_virtual_printer,
)

from .common import (
    SnmpPrinterConfigRequest,
    SuppliesResetRequest,
    _dedupe_alerts,
    _routes_attr,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _extract_printer_fields(spooler: Any, p: Any) -> dict[str, Any]:
    if isinstance(p, dict):
        p_name = str(p.get("name") or p.get("pPrinterName") or "").strip()
        is_def = bool(p.get("is_default", False))
        p_status = int(p.get("status", 0) or 0)
        is_ready = bool(p.get("is_ready", p_status == 0))
        raw_online = p.get("is_online")
        is_online = True if raw_online is None else bool(raw_online)
        raw_port = p.get("port_name") or p.get("pPortName")
    else:
        p_name = str(getattr(p, "name", "") or "").strip()
        is_def = bool(getattr(p, "is_default", False))
        p_status = int(getattr(p, "status", 0) or 0)
        is_ready = bool(getattr(p, "is_ready", p_status == 0))
        raw_online = getattr(p, "is_online", True)
        is_online = True if raw_online is None else bool(raw_online)
        raw_port = getattr(p, "port_name", None)

    port_name = (
        raw_port.strip() if isinstance(raw_port, str) and raw_port.strip() else None
    )
    if port_name is None and p_name and hasattr(spooler, "get_printer_port"):
        try:
            queried_port = spooler.get_printer_port(p_name)
            if isinstance(queried_port, str) and queried_port.strip():
                port_name = queried_port.strip()
        except Exception as exc:  # noqa: BLE001
            logger.debug("get_printer_port failed for '%s': %s", p_name, exc)

    return {
        "raw": p,
        "name": p_name,
        "is_default": is_def,
        "status": p_status,
        "is_ready": is_ready,
        "is_online": is_online,
        "port_name": port_name,
        "is_virtual": is_virtual_printer(p_name),
        "alerts": get_printer_alerts(p),
    }


def _build_snmp_supply_alert(
    item: str,
    item_payload: dict[str, Any],
    printer_name: str,
) -> dict[str, Any] | None:
    status = item_payload.get("status")
    remaining = int(item_payload.get("remaining") or 0)
    percent = float(item_payload.get("percent") or 0.0)

    if item == "paper":
        if status == "critical":
            return {
                "code": "paper_empty",
                "severity": "critical",
                "item": "paper",
                "message": "Kâğıt bitti! Lütfen kâğıt tepsisini doldurun.",
                "remaining": remaining,
                "percent": percent,
                "printer": printer_name,
            }
        if percent <= 10.0 or status == "warning":
            return {
                "code": "paper_low",
                "severity": "warning",
                "item": "paper",
                "message": f"Kâğıt azalıyor (%{percent}, {remaining} yaprak kaldı).",
                "remaining": remaining,
                "percent": percent,
                "printer": printer_name,
            }
        return None

    if item == "toner_mono":
        if status == "critical":
            return {
                "code": "toner_mono_empty",
                "severity": "critical",
                "item": "toner_mono",
                "message": "Siyah (Mono) toner bitti! Lütfen kartuşu değiştirin.",
                "remaining": remaining,
                "percent": percent,
                "printer": printer_name,
            }
        if percent < 10.0 or status == "warning":
            return {
                "code": "toner_mono_low",
                "severity": "warning",
                "item": "toner_mono",
                "message": f"Siyah (Mono) toner azalıyor (%{percent}).",
                "remaining": remaining,
                "percent": percent,
                "printer": printer_name,
            }
        return None

    if item == "toner_color":
        if status == "critical":
            return {
                "code": "toner_color_empty",
                "severity": "critical",
                "item": "toner_color",
                "message": "Renkli toner bitti! Lütfen renkli kartuşu değiştirin.",
                "remaining": remaining,
                "percent": percent,
                "printer": printer_name,
            }
        if percent < 10.0 or status == "warning":
            return {
                "code": "toner_color_low",
                "severity": "warning",
                "item": "toner_color",
                "message": f"Renkli toner azalıyor (%{percent}).",
                "remaining": remaining,
                "percent": percent,
                "printer": printer_name,
            }
        return None

    return None


@router.get("/kiosk/supplies")
async def get_kiosk_supplies(
    refresh: bool = False,
    printer: str | None = None,
) -> dict[str, Any]:
    """Return paper, toner supply levels, per-printer health, and merged hardware alerts."""
    state = _routes_attr("get_state", get_state)()
    combined_status_mask = 0
    printers_health: list[dict[str, Any]] = []
    printer_hw_alerts: list[dict[str, Any]] = []
    printer_entries: list[dict[str, Any]] = []
    active_entries: list[dict[str, Any]] = []

    try:
        if hasattr(state, "spooler") and state.spooler:
            raw_printers = list(state.spooler.list_printers() or [])
            printer_entries = [
                _extract_printer_fields(state.spooler, p) for p in raw_printers
            ]
            physical_entries = [e for e in printer_entries if not e["is_virtual"]]
            active_entries = physical_entries if physical_entries else printer_entries

            for entry in active_entries:
                combined_status_mask |= entry["status"]
                for pa in entry["alerts"]:
                    printer_hw_alerts.append({**pa, "item": "hardware"})
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to query printer status mask: %s", exc)

    monitor = get_snmp_monitor()
    snmp_config = monitor.get_config()
    configured_printers = snmp_config.get("printers", {})

    active_names = {e["name"] for e in active_entries}
    resolved_targets: dict[str, tuple[str | None, str, bool]] = {}
    query_tasks: list[tuple[str, str | None]] = []

    for entry in printer_entries:
        p_name = entry["name"]
        ip, community, enabled = monitor.resolve_target(
            p_name, port_name=entry["port_name"]
        )
        resolved_targets[p_name] = (ip, community, enabled)
        if p_name in active_names and enabled and ip:
            query_tasks.append((p_name, entry["port_name"]))

    snmp_results: dict[str, dict[str, Any]] = {}
    if query_tasks:
        results_list = await asyncio.gather(
            *(
                asyncio.to_thread(
                    monitor.get_printer_supplies,
                    p_name,
                    p_port,
                    force_refresh=refresh,
                )
                for p_name, p_port in query_tasks
            ),
            return_exceptions=True,
        )
        for (p_name, _), res in zip(query_tasks, results_list, strict=True):
            if isinstance(res, dict):
                snmp_results[p_name] = res
            elif isinstance(res, Exception):
                logger.debug("SNMP query raised for '%s': %s", p_name, res)

    for entry in printer_entries:
        p_name = entry["name"]
        ip, _comm, enabled = resolved_targets.get(p_name, (None, "public", True))
        snmp_res = snmp_results.get(p_name)
        if snmp_res is not None:
            snmp_summary = {
                "available": bool(snmp_res.get("available", False)),
                "source": "snmp" if snmp_res.get("available") else "software",
                "model": snmp_res.get("model"),
                "paper_exact": bool(snmp_res.get("paper_exact", False)),
                "cartridges": list(snmp_res.get("cartridges") or []),
                "trays": list(snmp_res.get("trays") or []),
                "queried_at": snmp_res.get("queried_at"),
                "error": snmp_res.get("error"),
            }
        else:
            snmp_summary = {
                "available": False,
                "source": "software",
                "model": None,
                "paper_exact": False,
                "cartridges": [],
                "trays": [],
                "queried_at": None,
                "error": None if enabled else "SNMP devre dışı",
            }

        printers_health.append(
            {
                "name": p_name,
                "is_default": entry["is_default"],
                "is_online": entry["is_online"],
                "supports_color": infer_printer_color_support(entry["raw"]),
                "is_ready": entry["is_ready"],
                "alerts": entry["alerts"],
                "port_name": entry["port_name"],
                "ip": ip,
                "snmp": snmp_summary,
            }
        )

    status_payload = state.supplies.get_status(combined_status_mask)
    for key in ("paper", "toner_mono", "toner_color"):
        status_payload[key]["source"] = "software"

    # Select primary SNMP printer
    primary_entry: dict[str, Any] | None = None
    primary_snmp: dict[str, Any] | None = None
    requested_printer = (printer or "").strip()

    if requested_printer:
        req_low = requested_printer.lower()
        matched = next(
            (e for e in active_entries if e["name"] == requested_printer),
            None,
        ) or next(
            (e for e in active_entries if e["name"].lower() == req_low),
            None,
        )
        if matched is not None:
            cand_snmp = snmp_results.get(matched["name"])
            if cand_snmp and cand_snmp.get("available"):
                primary_entry = matched
                primary_snmp = cand_snmp
    else:
        default_cand = next(
            (
                e
                for e in active_entries
                if e["is_default"]
                and (snmp_results.get(e["name"]) or {}).get("available")
            ),
            None,
        )
        if default_cand is not None:
            primary_entry = default_cand
            primary_snmp = snmp_results[default_cand["name"]]
        else:
            first_avail = next(
                (
                    e
                    for e in active_entries
                    if (snmp_results.get(e["name"]) or {}).get("available")
                ),
                None,
            )
            if first_avail is not None:
                primary_entry = first_avail
                primary_snmp = snmp_results[first_avail["name"]]

    # Field-level hybrid merge
    if primary_snmp is not None and primary_entry is not None:
        primary_name = primary_entry["name"]
        primary_mask = primary_entry["status"]
        trays = list(primary_snmp.get("trays") or [])
        cartridges = list(primary_snmp.get("cartridges") or [])

        # Paper merge
        if primary_snmp.get("paper_exact"):
            p_cap = int(primary_snmp.get("paper_capacity") or 0)
            p_rem = int(primary_snmp.get("paper_remaining") or 0)
            p_pct = float(
                primary_snmp["paper_percent"]
                if primary_snmp.get("paper_percent") is not None
                else 0.0
            )
            if p_rem == 0 or (primary_mask & PRINTER_STATUS_PAPER_OUT):
                p_status, p_msg = "critical", "KÂĞIT BİTTİ"
            elif (p_cap > 0 and p_rem < (p_cap * 0.15)) or p_pct < 15.0:
                p_status, p_msg = "warning", "KÂĞIT AZALIYOR"
            else:
                p_status, p_msg = "ok", "NORMAL"

            status_payload["paper"] = {
                "capacity": p_cap,
                "remaining": p_rem,
                "percent": p_pct,
                "status": p_status,
                "message": p_msg,
                "source": "snmp",
                "printer_name": primary_name,
                "trays": trays,
            }
        elif trays:
            status_payload["paper"]["trays"] = trays
            status_payload["paper"]["printer_name"] = primary_name

        # Mono toner merge
        snmp_mono = primary_snmp.get("toner_mono")
        if isinstance(snmp_mono, dict):
            m_cap = int(snmp_mono.get("capacity") or 100)
            m_rem = int(snmp_mono.get("remaining") or 0)
            m_pct = float(snmp_mono.get("percent") or 0.0)
            if m_rem == 0 or m_pct == 0.0 or (primary_mask & PRINTER_STATUS_NO_TONER):
                m_status, m_msg = "critical", "TONER BİTTİ"
            elif m_pct < 10.0 or (primary_mask & PRINTER_STATUS_TONER_LOW):
                m_status, m_msg = "warning", "TONER AZALIYOR"
            else:
                m_status, m_msg = "ok", "NORMAL"

            mono_cartridges = [c for c in cartridges if c.get("color") == "black"]
            status_payload["toner_mono"] = {
                "capacity": m_cap,
                "remaining": m_rem,
                "percent": m_pct,
                "status": m_status,
                "message": m_msg,
                "source": "snmp",
                "printer_name": primary_name,
                "cartridges": mono_cartridges,
            }

        # Color toner merge (lowest C/M/Y channel bottleneck)
        snmp_color = primary_snmp.get("toner_color")
        if isinstance(snmp_color, dict):
            c_cap = int(snmp_color.get("capacity") or 100)
            c_rem = int(snmp_color.get("remaining") or 0)
            c_pct = float(snmp_color.get("percent") or 0.0)
            if c_rem == 0 or c_pct == 0.0:
                c_status, c_msg = "critical", "RENKLİ TONER BİTTİ"
            elif c_pct < 10.0:
                c_status, c_msg = "warning", "RENKLİ TONER AZALIYOR"
            else:
                c_status, c_msg = "ok", "NORMAL"

            color_cartridges = [
                c for c in cartridges if c.get("color") in ("cyan", "magenta", "yellow")
            ]
            status_payload["toner_color"] = {
                "capacity": c_cap,
                "remaining": c_rem,
                "percent": c_pct,
                "status": c_status,
                "message": c_msg,
                "source": "snmp",
                "printer_name": primary_name,
                "cartridges": color_cartridges,
            }

    # Build supply alerts respecting per-item source (SNMP vs software)
    base_supply_alerts = [
        a for a in status_payload.get("alerts", []) if a.get("item") != "hardware"
    ]
    merged_supply_alerts: list[dict[str, Any]] = []
    for item_key in ("paper", "toner_mono", "toner_color"):
        item_payload = status_payload[item_key]
        if item_payload.get("source") == "snmp" and primary_entry is not None:
            alert = _build_snmp_supply_alert(
                item_key, item_payload, primary_entry["name"]
            )
            if alert is not None:
                merged_supply_alerts.append(alert)
        else:
            for sa in base_supply_alerts:
                if sa.get("item") == item_key:
                    merged_supply_alerts.append(sa)

    # Merge hardware alerts without duplicating nameless generic hardware alerts
    deduped_hw_alerts = _dedupe_alerts(printer_hw_alerts)
    covered_codes = {a.get("code") for a in deduped_hw_alerts}
    extra_generic_hw = [
        a
        for a in status_payload.get("alerts", [])
        if a.get("item") == "hardware" and a.get("code") not in covered_codes
    ]
    status_payload["alerts"] = _dedupe_alerts(
        merged_supply_alerts + deduped_hw_alerts + extra_generic_hw
    )

    hw_messages: list[str] = list(status_payload.get("hardware_alerts") or [])
    for pa in deduped_hw_alerts:
        msg = pa.get("message")
        if msg and msg not in hw_messages:
            hw_messages.append(msg)
    status_payload["hardware_alerts"] = hw_messages
    status_payload["printers_health"] = printers_health

    sources = {
        status_payload["paper"]["source"],
        status_payload["toner_mono"]["source"],
        status_payload["toner_color"]["source"],
    }
    if sources == {"snmp"}:
        telemetry_source = "snmp"
    elif "snmp" in sources:
        telemetry_source = "hybrid"
    else:
        telemetry_source = "software"
    status_payload["telemetry_source"] = telemetry_source

    snmp_printers_summary: list[dict[str, Any]] = []
    seen_summary_names: set[str] = set()
    for health in printers_health:
        h_name = health["name"]
        if (
            health.get("ip")
            or h_name in configured_printers
            or health["snmp"]["available"]
        ):
            seen_summary_names.add(h_name)
            snmp_printers_summary.append(
                {
                    "name": h_name,
                    "port_name": health.get("port_name"),
                    "ip": health.get("ip"),
                    "enabled": bool(
                        configured_printers.get(h_name, {}).get("enabled", True)
                    ),
                    "available": health["snmp"]["available"],
                    "model": health["snmp"]["model"],
                    "paper_exact": health["snmp"]["paper_exact"],
                    "error": health["snmp"]["error"],
                }
            )
    for cfg_name, cfg_entry in configured_printers.items():
        if cfg_name not in seen_summary_names:
            snmp_printers_summary.append(
                {
                    "name": cfg_name,
                    "port_name": None,
                    "ip": cfg_entry.get("ip"),
                    "enabled": bool(cfg_entry.get("enabled", True)),
                    "available": False,
                    "model": None,
                    "paper_exact": False,
                    "error": None,
                }
            )
    status_payload["snmp_printers"] = snmp_printers_summary

    return status_payload


@router.get("/kiosk/supplies/snmp-config")
async def get_kiosk_snmp_config() -> dict[str, Any]:
    """Return saved SNMP printer overrides and discovered physical printer port/IP summary."""
    state = _routes_attr("get_state", get_state)()
    monitor = get_snmp_monitor()
    config = monitor.get_config()
    overrides = config.get("printers", {})

    discovered_printers: list[dict[str, Any]] = []
    try:
        if hasattr(state, "spooler") and state.spooler:
            raw_printers = list(state.spooler.list_printers() or [])
            for p in raw_printers:
                entry = _extract_printer_fields(state.spooler, p)
                p_name = entry["name"]
                ip, _comm, enabled = monitor.resolve_target(
                    p_name, port_name=entry["port_name"]
                )
                discovered_printers.append(
                    {
                        "name": p_name,
                        "is_default": entry["is_default"],
                        "is_virtual": entry["is_virtual"],
                        "port_name": entry["port_name"],
                        "ip": ip,
                        "enabled": enabled,
                        "override": overrides.get(p_name),
                    }
                )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to list printers for snmp-config: %s", exc)

    return {
        "config": config,
        "printers": discovered_printers,
    }


@router.post("/kiosk/supplies/snmp-config")
async def update_kiosk_snmp_config(
    body: SnmpPrinterConfigRequest,
) -> dict[str, Any]:
    """Create, update, or remove a manual SNMP printer IP/community configuration."""
    try:
        printer_name = validate_printer_name(body.printer_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    monitor = get_snmp_monitor()
    raw_ip = (body.ip or "").strip()

    if not raw_ip:
        updated = monitor.remove_printer_config(printer_name)
        monitor.invalidate_cache(printer_name)
        return {"status": "ok", "config": updated}

    try:
        validated_ip = validate_snmp_host(raw_ip, allow_loopback=False)
        validated_comm = validate_snmp_community(body.community)
        updated = monitor.set_printer_config(
            printer_name=printer_name,
            ip=validated_ip,
            community=validated_comm,
            enabled=bool(body.enabled),
            allow_loopback=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    monitor.invalidate_cache(printer_name)
    return {"status": "ok", "config": updated}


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
