"""Zero-Trace in-RAM customer live queue status tracker.

Stores only anonymous capability tokens and order-level job ID references in RAM.
Never stores filenames, client IPs, or document payloads.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Final


def _format_status_label_tr(status: str, ahead_count: int) -> str:
    """Return the exact Turkish status label for a customer order snapshot."""
    if status == "queued":
        if ahead_count <= 0:
            return "Sırada Bekliyor — Sıradaki iş sizinki"
        return f"Sırada Bekliyor — Önünüzde {ahead_count} iş var"
    if status == "printing":
        return "Yazdırılıyor — Belgeniz şu an basılıyor"
    if status == "completed":
        return "Hazır — Kasadan teslim alabilirsiniz"
    if status == "cancelled":
        return "İptal Edildi"
    if status == "failed":
        return "Yazıcı Hatası — Lütfen görevliye sıra kodunuzu iletin"
    return "Süre Doldu — Güvenlik gereği bellekten silindi"


@dataclass
class OrderTrackingRecord:
    """Anonymous in-RAM tracking state for a single customer order or bundle."""

    token: str
    tag: str
    bundle_id: str | None = None
    job_ids: list[str] = field(default_factory=list)
    printing_job_ids: set[str] = field(default_factory=set)
    completed_job_ids: set[str] = field(default_factory=set)
    failed_job_ids: set[str] = field(default_factory=set)
    cancelled_job_ids: set[str] = field(default_factory=set)
    expired_job_ids: set[str] = field(default_factory=set)
    created_at: float = field(default_factory=time.time)
    terminal_at: float | None = None

    def is_all_jobs_terminal(self) -> bool:
        """Return True when every job in the order has reached a terminal state."""
        if not self.job_ids or self.printing_job_ids:
            return False
        terminal_ids = (
            self.completed_job_ids
            | self.failed_job_ids
            | self.cancelled_job_ids
            | self.expired_job_ids
        )
        return all(jid in terminal_ids for jid in self.job_ids)

    def is_expired_only_terminal(self) -> bool:
        """Return True when the order terminated solely via expiration."""
        return (
            self.terminal_at is not None
            and not self.printing_job_ids
            and not self.completed_job_ids
            and not self.failed_job_ids
            and not self.cancelled_job_ids
            and bool(self.expired_job_ids)
        )


class CustomerStatusTracker:
    """Thread-safe, Zero-Trace tracker mapping capability tokens to order status."""

    TERMINAL_RETENTION_SECONDS: Final[float] = 300.0
    MAX_RECORDS: Final[int] = 500
    DEFAULT_JOB_TTL_SECONDS: Final[float] = 180.0

    def __init__(
        self,
        *,
        terminal_retention_seconds: float = TERMINAL_RETENTION_SECONDS,
        max_records: int = MAX_RECORDS,
        job_ttl_seconds: float = DEFAULT_JOB_TTL_SECONDS,
    ) -> None:
        self._lock = threading.RLock()
        self._terminal_retention_seconds = float(terminal_retention_seconds)
        self._max_records = max(1, int(max_records))
        self._job_ttl_seconds = float(job_ttl_seconds)
        self._records: dict[str, OrderTrackingRecord] = {}
        self._job_to_token: dict[str, str] = {}
        self._bundle_tokens: dict[str, str] = {}

    def _evict_record_unlocked(self, token: str) -> None:
        record = self._records.pop(token, None)
        if record is None:
            return
        for jid in record.job_ids:
            if self._job_to_token.get(jid) == token:
                self._job_to_token.pop(jid, None)
        if record.bundle_id and self._bundle_tokens.get(record.bundle_id) == token:
            self._bundle_tokens.pop(record.bundle_id, None)

    def _prune_unlocked(self, current_time: float) -> None:
        expired_tokens = [
            tok
            for tok, rec in self._records.items()
            if rec.terminal_at is not None
            and (current_time - rec.terminal_at) >= self._terminal_retention_seconds
        ]
        for tok in expired_tokens:
            self._evict_record_unlocked(tok)

        if len(self._records) > self._max_records:
            terminal_candidates = sorted(
                (
                    (rec.terminal_at, rec.created_at, tok)
                    for tok, rec in self._records.items()
                    if rec.terminal_at is not None
                ),
                key=lambda item: (item[0] if item[0] is not None else 0.0, item[1]),
            )
            for _, _, tok in terminal_candidates:
                if len(self._records) <= self._max_records:
                    break
                self._evict_record_unlocked(tok)

        if len(self._records) > self._max_records:
            oldest_candidates = sorted(
                ((rec.created_at, tok) for tok, rec in self._records.items()),
                key=lambda item: item[0],
            )
            for _, tok in oldest_candidates:
                if len(self._records) <= self._max_records:
                    break
                self._evict_record_unlocked(tok)

    def prune(self, now: float | None = None) -> int:
        """Evict expired terminal records and enforce the maximum record cap."""
        current_time = time.time() if now is None else float(now)
        with self._lock:
            before = len(self._records)
            self._prune_unlocked(current_time)
            return max(0, before - len(self._records))

    def register_order(
        self,
        tag: str,
        job_ids: list[str],
        bundle_id: str | None = None,
        now: float | None = None,
    ) -> str:
        """Register an uploaded order (or append to an active bundle) and return status_token."""
        current_time = time.time() if now is None else float(now)
        norm_bundle_id = (bundle_id or "").strip() or None
        clean_job_ids = [jid for jid in job_ids if jid]

        with self._lock:
            self._prune_unlocked(current_time)

            if norm_bundle_id is not None:
                existing_token = self._bundle_tokens.get(norm_bundle_id)
                existing_record = (
                    self._records.get(existing_token) if existing_token else None
                )
                if (
                    existing_record is not None
                    and not existing_record.is_expired_only_terminal()
                ):
                    for jid in clean_job_ids:
                        if jid not in existing_record.job_ids:
                            existing_record.job_ids.append(jid)
                        self._job_to_token[jid] = existing_record.token
                    existing_record.tag = tag
                    existing_record.terminal_at = None
                    return existing_record.token

            token = secrets.token_urlsafe(24)
            record = OrderTrackingRecord(
                token=token,
                tag=tag,
                bundle_id=norm_bundle_id,
                job_ids=list(dict.fromkeys(clean_job_ids)),
                created_at=current_time,
                terminal_at=None,
            )
            self._records[token] = record
            for jid in record.job_ids:
                self._job_to_token[jid] = token
            if norm_bundle_id is not None:
                self._bundle_tokens[norm_bundle_id] = token

            self._prune_unlocked(current_time)
            return token

    def mark_printing(self, job_id: str, now: float | None = None) -> None:
        """Mark a job as currently printing."""
        with self._lock:
            token = self._job_to_token.get(job_id)
            if not token:
                return
            record = self._records.get(token)
            if record is None:
                return
            record.printing_job_ids.add(job_id)
            record.terminal_at = None

    def mark_completed(self, job_id: str, now: float | None = None) -> None:
        """Mark a job as completed; sets terminal_at once all order jobs finish."""
        current_time = time.time() if now is None else float(now)
        with self._lock:
            token = self._job_to_token.get(job_id)
            if not token:
                return
            record = self._records.get(token)
            if record is None:
                return
            record.printing_job_ids.discard(job_id)
            record.completed_job_ids.add(job_id)
            if record.is_all_jobs_terminal() and record.terminal_at is None:
                record.terminal_at = current_time

    def mark_failed(self, job_id: str, now: float | None = None) -> None:
        """Mark a job as failed; sets terminal_at once all order jobs finish."""
        current_time = time.time() if now is None else float(now)
        with self._lock:
            token = self._job_to_token.get(job_id)
            if not token:
                return
            record = self._records.get(token)
            if record is None:
                return
            record.printing_job_ids.discard(job_id)
            record.failed_job_ids.add(job_id)
            if record.is_all_jobs_terminal() and record.terminal_at is None:
                record.terminal_at = current_time

    def mark_cancelled(self, job_id: str, now: float | None = None) -> None:
        """Mark a job as cancelled; sets terminal_at once all order jobs finish."""
        current_time = time.time() if now is None else float(now)
        with self._lock:
            token = self._job_to_token.get(job_id)
            if not token:
                return
            record = self._records.get(token)
            if record is None:
                return
            record.printing_job_ids.discard(job_id)
            record.cancelled_job_ids.add(job_id)
            if record.is_all_jobs_terminal() and record.terminal_at is None:
                record.terminal_at = current_time

    def mark_expired(self, job_id: str, now: float | None = None) -> None:
        """Mark a job as expired; sets terminal_at once all order jobs finish."""
        current_time = time.time() if now is None else float(now)
        with self._lock:
            token = self._job_to_token.get(job_id)
            if not token:
                return
            record = self._records.get(token)
            if record is None:
                return
            record.printing_job_ids.discard(job_id)
            record.expired_job_ids.add(job_id)
            if record.is_all_jobs_terminal() and record.terminal_at is None:
                record.terminal_at = current_time

    def get_snapshot(
        self,
        token: str,
        memory_store: Any,
        *,
        ttl_seconds: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Compute an anonymous live queue-status snapshot for `token`, or None if invalid/evicted."""
        current_time = time.time() if now is None else float(now)
        effective_ttl = (
            self._job_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        )

        with self._lock:
            self._prune_unlocked(current_time)
            record = self._records.get(token)
            if record is None:
                return None

            bundles = memory_store.list_bundles()
            present_jobs: dict[str, Any] = {}
            for group in bundles:
                for job in group.get("jobs", []):
                    present_jobs[job.job_id] = job

            known_other = (
                record.printing_job_ids
                | record.completed_job_ids
                | record.failed_job_ids
                | record.cancelled_job_ids
            )
            for jid in record.job_ids:
                if jid not in present_jobs and jid not in known_other:
                    record.expired_job_ids.add(jid)

            total_files = len(record.job_ids)
            printed_files = len(record.completed_job_ids)
            active_waiting_jobs = [
                present_jobs[jid]
                for jid in record.job_ids
                if jid in present_jobs and jid not in record.printing_job_ids
            ]

            if record.printing_job_ids or (
                printed_files > 0 and len(active_waiting_jobs) > 0
            ):
                status = "printing"
                ahead_count = 0
                queue_position = 0
            elif len(active_waiting_jobs) > 0:
                status = "queued"
                all_printing_ids: set[str] = set()
                for rec in self._records.values():
                    all_printing_ids.update(rec.printing_job_ids)

                record_job_set = set(record.job_ids)
                ahead_count = 0
                for group in bundles:
                    group_jobs = group.get("jobs", [])
                    group_job_ids = {j.job_id for j in group_jobs}
                    is_own_group = (
                        record.bundle_id is not None
                        and group.get("bundle_id") == record.bundle_id
                    ) or bool(group_job_ids & record_job_set)
                    if is_own_group:
                        break
                    if any(j.job_id not in all_printing_ids for j in group_jobs):
                        ahead_count += 1
                queue_position = ahead_count + 1
            elif record.failed_job_ids:
                status = "failed"
                ahead_count = 0
                queue_position = 0
            elif printed_files > 0:
                status = "completed"
                ahead_count = 0
                queue_position = 0
            elif record.cancelled_job_ids:
                status = "cancelled"
                ahead_count = 0
                queue_position = 0
            else:
                status = "expired"
                ahead_count = 0
                queue_position = 0

            if status in ("completed", "cancelled", "failed", "expired"):
                if record.terminal_at is None:
                    record.terminal_at = current_time
            else:
                record.terminal_at = None

            order_present_jobs = [
                present_jobs[jid] for jid in record.job_ids if jid in present_jobs
            ]
            if status in ("queued", "printing") and order_present_jobs:
                max_remaining = max(
                    effective_ttl - (current_time - job.created_at)
                    for job in order_present_jobs
                )
                remaining_ttl_seconds = int(max(0.0, max_remaining))
            else:
                remaining_ttl_seconds = 0

            return {
                "type": "job_status",
                "tag": record.tag,
                "status": status,
                "ahead_count": ahead_count,
                "queue_position": queue_position,
                "total_files": total_files,
                "printed_files": printed_files,
                "remaining_ttl_seconds": remaining_ttl_seconds,
                "label_tr": _format_status_label_tr(status, ahead_count),
            }
