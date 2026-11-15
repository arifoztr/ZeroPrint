"""Kiosk accounting reports, print history, and CSV export routes."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from server.state import get_state

from .common import _routes_attr

router = APIRouter()


class DailyClosureRequest(BaseModel):
    """Request body for closing and locking a daily accounting ledger."""

    date: str | None = None
    counted_amount: float
    note: str = ""


@router.get("/kiosk/accounting/report")
async def get_accounting_daily_report(date: str | None = None) -> dict[str, Any]:
    """Return daily financial summary, sheet counts, and 24h hourly distribution for Z-Report."""
    state = _routes_attr("get_state", get_state)()
    return state.accounting.get_daily_report(date)


@router.get("/kiosk/history")
@router.get("/jobs/history")
async def get_print_history(limit: int = 100) -> list[dict[str, Any]]:
    """Return past completed print jobs metadata strictly within volatile RAM."""
    state = _routes_attr("get_state", get_state)()
    return state.accounting.get_history(limit=limit)


@router.delete("/kiosk/history")
@router.delete("/jobs/history")
async def clear_print_history() -> dict[str, Any]:
    """Hide all visible print history entries while preserving accounting reports."""
    state = _routes_attr("get_state", get_state)()
    cleared_count = state.accounting.clear_history()
    if hasattr(state, "ws_manager") and state.ws_manager is not None:
        await state.ws_manager.broadcast_json(
            {"event": "history_cleared", "job_id": None, "cleared_count": cleared_count}
        )
    return {"status": "cleared", "cleared_count": cleared_count}


@router.delete("/kiosk/history/{job_id}")
@router.delete("/jobs/history/{job_id}")
async def delete_print_history_item(job_id: str) -> dict[str, Any]:
    """Hide a single print history entry while preserving accounting reports."""
    state = _routes_attr("get_state", get_state)()
    cleared_count = state.accounting.clear_history(job_id=job_id)
    if cleared_count == 0:
        raise HTTPException(status_code=404, detail="Geçmiş kaydı bulunamadı.")
    if hasattr(state, "ws_manager") and state.ws_manager is not None:
        await state.ws_manager.broadcast_json(
            {
                "event": "history_cleared",
                "job_id": job_id,
                "cleared_count": cleared_count,
            }
        )
    return {"status": "deleted", "job_id": job_id, "cleared_count": cleared_count}


@router.get("/kiosk/accounting/export")
async def export_accounting_report(
    format: str = "csv",
    date: str | None = None,
) -> Response:
    """Export accounting transactions ledger as CSV file."""
    state = _routes_attr("get_state", get_state)()
    norm_format = (format or "csv").lower().strip()
    if norm_format != "csv":
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported export format: {format}. Supported: 'csv'",
        )
    csv_content = state.accounting.export_csv(date)
    csv_bytes = csv_content.encode("utf-8-sig")
    safe_date = re.sub(r"[^0-9A-Za-z_-]", "", date or "") or "today"
    filename = f"z_report_{safe_date}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/kiosk/accounting/closure/status")
async def get_accounting_closure_status(date: str | None = None) -> dict[str, Any]:
    """Return daily closure status, unclosed summary, and previous unclosed date."""
    state = _routes_attr("get_state", get_state)()
    return state.accounting.get_closure_status(date)


@router.post("/kiosk/accounting/closure")
async def close_accounting_day(body: DailyClosureRequest) -> dict[str, Any]:
    """Close and lock the specified accounting day with counted cash verification."""
    state = _routes_attr("get_state", get_state)()
    try:
        result = state.accounting.close_day(
            date_str=body.date,
            counted_amount=body.counted_amount,
            note=body.note,
        )
        if hasattr(state, "ws_manager") and state.ws_manager is not None:
            await state.ws_manager.broadcast_json(
                {
                    "event": "daily_closed",
                    "date": result["closure"]["date_str"],
                }
            )
        return result
    except ValueError as exc:
        code = str(exc)
        if code == "ALREADY_CLOSED":
            raise HTTPException(
                status_code=409,
                detail="Bu gün zaten kapatılmış.",
            ) from exc
        if code == "NOTE_REQUIRED":
            raise HTTPException(
                status_code=400,
                detail="Kasa farkı için açıklama notu zorunludur.",
            ) from exc
        raise HTTPException(status_code=400, detail=code) from exc


@router.get("/kiosk/accounting/summary")
async def get_accounting_summary_report(
    period: str = "week",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Return period-based accounting KPIs, charts, and daily closures."""
    state = _routes_attr("get_state", get_state)()
    try:
        return state.accounting.get_summary_report(
            period=period,
            start_date=start_date,
            end_date=end_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/kiosk/accounting/summary/export")
async def export_accounting_summary_csv(
    period: str = "week",
    start_date: str | None = None,
    end_date: str | None = None,
    scope: str = "closures",
) -> Response:
    """Export period closures or job records as UTF-8 BOM CSV."""
    state = _routes_attr("get_state", get_state)()
    try:
        csv_bytes = state.accounting.export_period_csv(
            period=period,
            start_date=start_date,
            end_date=end_date,
            scope=scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    norm_scope = (scope or "closures").strip().lower()
    norm_period = (period or "week").strip().lower()
    filename = f"zeroprint_{norm_scope}_{norm_period}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
