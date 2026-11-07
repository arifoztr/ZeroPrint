"""FastAPI main entry point and PyInstaller resource path resolver for ZeroPrint."""

from __future__ import annotations

import sys
from pathlib import Path

from .app import app, create_app, kiosk_manager, lifespan


def get_resource_base_dir() -> Path:
    """Resolve base directory for static resources (supports PyInstaller sys._MEIPASS)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_client_dir() -> Path:
    """Return the resolved client static files directory."""
    return get_resource_base_dir() / "client"


CLIENT_DIR: Path = get_client_dir()

__all__ = [
    "CLIENT_DIR",
    "app",
    "create_app",
    "get_client_dir",
    "get_resource_base_dir",
    "kiosk_manager",
    "lifespan",
]
