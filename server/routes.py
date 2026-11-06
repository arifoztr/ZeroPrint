"""REST API routes for ZeroPrint server."""

from typing import Any, Dict
from fastapi import APIRouter

router = APIRouter(prefix="/api")


@router.get("/health")
async def health_check() -> Dict[str, Any]:
    """Health check endpoint indicating server and zero-trace operational status."""
    return {
        "status": "ok",
        "service": "ZeroPrint",
        "mode": "zero-trace",
    }


@router.get("/status")
async def queue_status() -> Dict[str, Any]:
    """Return basic queue metadata and TTL parameters."""
    return {
        "active_jobs": 0,
        "ttl_seconds": 180,
    }
