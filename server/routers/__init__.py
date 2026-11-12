"""Modular REST API router package for ZeroPrint server."""

from __future__ import annotations

from fastapi import APIRouter

from . import accounting, common, jobs, kiosk, nlp, supplies

router = APIRouter(prefix="/api")
router.include_router(common.router)
router.include_router(jobs.router)
router.include_router(kiosk.router)
router.include_router(nlp.router)
router.include_router(supplies.router)
router.include_router(accounting.router)

__all__ = [
    "router",
    "accounting",
    "common",
    "jobs",
    "kiosk",
    "nlp",
    "supplies",
]
