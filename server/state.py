"""ZeroPrint server application state management.

Provides singleton AppState container holding core managers, store, spooler,
and WebSocket connection manager, with override support for unit/integration testing.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from core.accounting import AccountingStore, get_accounting_store
from core.autopilot import AutoPilotManager
from core.memory_store import EphemeralMemoryStore
from core.sanitizer import FileSanitizer
from core.status_tracker import CustomerStatusTracker
from core.supplies import SuppliesTracker, get_supplies_tracker, reset_supplies_tracker
from server.websocket import CustomerStatusWSManager, KioskConnectionManager
from spooler.win_spooler import WindowsSpooler

logger = logging.getLogger(__name__)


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
    station_ws_manager: KioskConnectionManager = field(
        default_factory=KioskConnectionManager
    )
    customer_status_tracker: CustomerStatusTracker = field(
        default_factory=CustomerStatusTracker
    )
    customer_ws_manager: CustomerStatusWSManager = field(
        default_factory=CustomerStatusWSManager
    )
    job_clients: dict[str, str] = field(default_factory=dict)
    job_pages: dict[str, int | None] = field(default_factory=dict)
    public_base_url: str | None = field(default_factory=_default_public_base_url)
    station_theme: str = "system"
    accounting: AccountingStore = field(default_factory=get_accounting_store)
    supplies: SuppliesTracker = field(default_factory=get_supplies_tracker)
    autopilot: AutoPilotManager = field(default_factory=AutoPilotManager)
    printing_jobs: set[str] = field(default_factory=set)
    _printing_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )
    bundle_pending_bytes: dict[str, int] = field(default_factory=dict)
    _bundle_quota_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    def claim_job_for_print(self, job_id: str) -> bool:
        """Atomically claim `job_id` for printing; return False if already printing."""
        with self._printing_lock:
            if job_id in self.printing_jobs:
                return False
            self.printing_jobs.add(job_id)
            return True

    def release_job_for_print(self, job_id: str) -> None:
        """Release the in-progress print claim for `job_id`."""
        with self._printing_lock:
            self.printing_jobs.discard(job_id)

    async def notify_customer_status_subscribers(self) -> None:
        """Push changed queue-status snapshots to connected customer WebSockets."""
        await self.customer_ws_manager.notify_subscribers(
            self.customer_status_tracker,
            self.store,
        )

    def cleanup_expired(self, ttl_seconds: float = 180.0) -> int:
        """Shreds expired print jobs from store and releases their quota reservation."""
        now = time.time()
        if hasattr(self.store, "pop_expired_jobs"):
            expired_jobs = self.store.pop_expired_jobs(ttl_seconds=ttl_seconds, now=now)
        else:
            with self.store.locked():
                expired_jobs = [
                    job
                    for job in self.store.list_jobs()
                    if (now - job.created_at) >= ttl_seconds
                ]
                self.store.cleanup_expired(ttl_seconds)

        checked_bundles: set[tuple[str, str]] = set()
        for job in expired_jobs:
            jid = job.job_id
            self.customer_status_tracker.mark_expired(jid, now=now)
            client_id = self.job_clients.pop(jid, None)
            self.job_pages.pop(jid, None)
            if not client_id or self.quota_manager is None:
                continue

            bundle_id = getattr(job, "bundle_id", None)
            if bundle_id:
                bundle_key = (client_id, bundle_id)
                if bundle_key in checked_bundles:
                    continue
                checked_bundles.add(bundle_key)
                if hasattr(self.store, "get_bundle_jobs"):
                    remaining = self.store.get_bundle_jobs(bundle_id)
                    if any(
                        self.job_clients.get(bj.job_id) == client_id for bj in remaining
                    ):
                        continue

            try:
                self.quota_manager.release(client_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to release quota for %s: %s", client_id, exc)

        self.customer_status_tracker.prune(now=now)
        return len(expired_jobs)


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
