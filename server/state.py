"""ZeroPrint server application state management.

Provides singleton AppState container holding core managers, store, spooler,
and WebSocket connection manager, with override support for unit/integration testing.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

from core.accounting import AccountingStore, get_accounting_store
from core.autopilot import AutoPilotManager
from core.memory_store import EphemeralMemoryStore
from core.sanitizer import FileSanitizer
from core.supplies import SuppliesTracker, get_supplies_tracker, reset_supplies_tracker
from server.websocket import KioskConnectionManager
from spooler.win_spooler import WindowsSpooler


def _create_default_qr_manager() -> Any:
    try:
        from core.security import QRTokenManager

        return QRTokenManager()
    except ImportError:  # pragma: no cover
        return None


def _create_default_pow_manager() -> Any:
    try:
        from core.security import ProofOfWork

        return ProofOfWork()
    except ImportError:  # pragma: no cover
        return None


def _create_default_quota_manager() -> Any:
    try:
        from core.security import QuotaManager

        raw = os.environ.get("ZEROPRINT_MAX_ACTIVE_JOBS", "5").strip()
        try:
            max_active = max(1, int(raw))
        except ValueError:
            max_active = 5
        return QuotaManager(max_active=max_active)
    except ImportError:  # pragma: no cover
        return None


def _default_public_base_url() -> str | None:
    val = os.environ.get("ZEROPRINT_PUBLIC_URL", "").strip()
    return val.rstrip("/") if val else None


@dataclass
class AppState:
    """Encapsulates server state and operational singletons."""

    qr_manager: Any = field(default_factory=_create_default_qr_manager)
    pow_manager: Any = field(default_factory=_create_default_pow_manager)
    quota_manager: Any = field(default_factory=_create_default_quota_manager)
    store: EphemeralMemoryStore = field(default_factory=EphemeralMemoryStore)
    spooler: WindowsSpooler = field(default_factory=WindowsSpooler)
    sanitizer: FileSanitizer = field(default_factory=FileSanitizer)
    ws_manager: KioskConnectionManager = field(default_factory=KioskConnectionManager)
    job_clients: dict[str, str] = field(default_factory=dict)
    job_pages: dict[str, int | None] = field(default_factory=dict)
    public_base_url: str | None = field(default_factory=_default_public_base_url)
    accounting: AccountingStore = field(default_factory=get_accounting_store)
    supplies: SuppliesTracker = field(default_factory=get_supplies_tracker)
    autopilot: AutoPilotManager = field(default_factory=AutoPilotManager)

    def cleanup_expired(self, ttl_seconds: float = 180.0) -> int:
        """Shreds expired print jobs from store and releases their quota reservation."""
        now = time.time()
        with self.store._lock:
            expired_ids = [
                job.job_id
                for job in self.store.list_jobs()
                if (now - job.created_at) >= ttl_seconds
            ]
            count = self.store.cleanup_expired(ttl_seconds)

        for jid in expired_ids:
            client_id = self.job_clients.pop(jid, None)
            if client_id and self.quota_manager is not None:
                try:
                    self.quota_manager.release(client_id)
                except Exception:
                    pass
            self.job_pages.pop(jid, None)

        return count


_global_state: AppState | None = None


def get_state() -> AppState:
    """Retrieve the global AppState singleton, initializing it if necessary."""
    global _global_state
    if _global_state is None:
        _global_state = AppState()
    return _global_state


def set_state(new_state: AppState) -> None:
    """Override the global AppState singleton (primarily used for testing)."""
    global _global_state
    _global_state = new_state


def reset_state() -> AppState:
    """Reset and reinitialize the global AppState singleton."""
    global _global_state
    reset_supplies_tracker()
    _global_state = AppState()
    return _global_state
