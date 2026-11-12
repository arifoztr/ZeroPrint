"""Kiosk accounting reports, print history, and CSV export routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response

from server.state import get_state

from .common import _routes_attr

router = APIRouter()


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
    filename = f"z_report_{date or 'daily'}.csv"
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
