"""
ZeroPrint Ephemeral In-Memory Store.

Guarantees Zero-Trace (G-S5) compliance by retaining print jobs exclusively
in volatile RAM memory using mutable bytearrays, completely avoiding disk writes,
and wiping payload buffers with 0x00 bytes upon shredding or TTL expiration.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Final


@dataclass
class PrintJob:
    """Represents an ephemeral in-memory print job."""

    job_id: str
    tag: str
    filename: str
    payload: bytearray
    created_at: float = field(default_factory=time.time)
    copies: int = 1
    color: bool = False
    page_range: str = "all"
    file_type: str = ""
    duplex: bool = False
    color_pages: int = 0
    bw_pages: int = 0
    pages: int | None = None
    paper_size: str = "A4"
    orientation: str = "auto"
    nup: int = 1
    total_faces: int = 0
    is_vip: bool = False
    order_index: int = 0

    def shred(self) -> None:
        """
        Securely zeroizes the payload buffer in-place (Zeroization).
        Overwrites each byte with 0x00 to prevent RAM memory forensics.
        """
        if self.payload:
            self.payload[:] = b"\x00" * len(self.payload)

    @property
    def size(self) -> int:
        """Returns the payload size in bytes."""
        return len(self.payload)

    @property
    def is_shredded(self) -> bool:
        """Checks if the payload has been zeroized."""
        return len(self.payload) == 0 or all(b == 0 for b in self.payload)


class EphemeralMemoryStore:
    """
    Thread-safe ephemeral memory store.

    Jobs are stored strictly in memory without ever touching persistent storage.
    Tags are assigned sequentially (#01 to #99) and recycled when freed.
    """

    DEFAULT_TTL_SECONDS: Final[float] = 180.0  # 3 minutes default lifetime
    MAX_CAPACITY: Final[int] = 99

    def __init__(self, max_capacity: int = 99) -> None:
        self._jobs: dict[str, PrintJob] = {}
        self._lock = threading.RLock()
        self._tag_counter: int = 1
        self._max_capacity = max_capacity
        self._order_counter: int = 0

    def _allocate_tag_unlocked(self) -> str:
        """Allocates next available 2-digit tag (#01..#99). Must be called with lock held."""
        active_tags = {job.tag for job in self._jobs.values()}
        for _ in range(self._max_capacity):
            candidate = f"#{self._tag_counter:02d}"
            self._tag_counter += 1
            if self._tag_counter > self._max_capacity:
                self._tag_counter = 1
            if candidate not in active_tags:
                return candidate
        # Store full fallback
        raise RuntimeError(
            f"EphemeralMemoryStore is full: all {self._max_capacity} tags are currently active."
        )

    def add_job(
        self,
        filename: str,
        data: bytes | bytearray,
        copies: int = 1,
        color: bool = False,
        page_range: str = "all",
        created_at: float | None = None,
        file_type: str = "",
        duplex: bool = False,
        color_pages: int = 0,
        bw_pages: int = 0,
        paper_size: str = "A4",
        orientation: str = "auto",
        nup: int = 1,
        total_faces: int = 0,
        is_vip: bool = False,
        order_index: int | None = None,
    ) -> PrintJob:
        """
        Stores a new print job in volatile RAM memory.

        Args:
            filename: Original file name.
            data: Raw binary payload.
            copies: Number of print copies (default 1).
            color: Color printing requested (default False).
            page_range: Page range specification (default 'all').
            created_at: Optional timestamp override (defaults to current time).
            file_type: Optional detected file type string.
            duplex: Double-sided (duplex) printing requested (default False).
            color_pages: Count of color pages detected/assigned (default 0).
            bw_pages: Count of black & white pages detected/assigned (default 0).
            paper_size: Target paper format ('A4' or 'A3', default 'A4').
            orientation: Orientation ('auto', 'portrait', 'landscape', default 'auto').
            nup: Handout pages per sheet (1, 2, or 4, default 1).
            total_faces: Number of printed faces (default 0).
            is_vip: High-priority VIP status (default False).
            order_index: Custom queue ordering position (defaults to auto-increment).

        Returns:
            The created PrintJob instance.
        """
        with self._lock:
            tag = self._allocate_tag_unlocked()
            job_id = str(uuid.uuid4())
            payload = bytearray(data)
            timestamp = created_at if created_at is not None else time.time()
            if order_index is None:
                assigned_order = self._order_counter
                self._order_counter += 1
            else:
                assigned_order = order_index
                if assigned_order >= self._order_counter:
                    self._order_counter = assigned_order + 1

            job = PrintJob(
                job_id=job_id,
                tag=tag,
                filename=filename,
                payload=payload,
                created_at=timestamp,
                copies=copies,
                color=color,
                page_range=page_range,
                file_type=file_type,
                duplex=duplex,
                color_pages=color_pages,
                bw_pages=bw_pages,
                paper_size=paper_size,
                orientation=orientation,
                nup=nup,
                total_faces=total_faces,
                is_vip=is_vip,
                order_index=assigned_order,
            )
            self._jobs[job_id] = job
            return job

    def get_job(self, job_id: str) -> PrintJob | None:
        """Retrieves a print job by its unique ID, or None if not found."""
        with self._lock:
            return self._jobs.get(job_id)

    def get_job_by_tag(self, tag: str) -> PrintJob | None:
        """Finds a job by its display tag (e.g. '#01')."""
        with self._lock:
            normalized = tag.strip().upper()
            for job in self._jobs.values():
                if job.tag.upper() == normalized:
                    return job
            return None

    def update_job_settings(
        self,
        job_id: str,
        *,
        copies: int | None = None,
        color: bool | None = None,
        duplex: bool | None = None,
        page_range: str | None = None,
        orientation: str | None = None,
        paper_size: str | None = None,
        nup: int | None = None,
        color_pages: int | None = None,
        bw_pages: int | None = None,
        total_faces: int | None = None,
    ) -> PrintJob | None:
        """
        Updates print settings of an active queued job in volatile RAM.

        Args:
            job_id: Unique identifier of the target job.
            copies: Updated copy count (1..99).
            color: Updated color print flag.
            duplex: Updated double-sided print flag.
            page_range: Updated page range specification ('all', 'odd', 'even', '1-5', etc.).
            orientation: Updated page orientation ('auto', 'portrait', 'landscape').
            paper_size: Updated paper size ('A4', 'A3').
            nup: Updated handout pages per sheet (1, 2, 4).
            color_pages: Recalculated color sheet count.
            bw_pages: Recalculated black & white sheet count.
            total_faces: Recalculated total faces count.

        Returns:
            The updated PrintJob instance if found, or None if not found.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if copies is not None:
                job.copies = max(1, min(99, int(copies)))
            if color is not None:
                job.color = bool(color)
            if duplex is not None:
                job.duplex = bool(duplex)
            if page_range is not None:
                job.page_range = str(page_range).strip() or "all"
            if orientation is not None:
                job.orientation = str(orientation).strip().lower() or "auto"
            if paper_size is not None:
                job.paper_size = str(paper_size).strip().upper() or "A4"
            if nup is not None:
                job.nup = int(nup)
            if color_pages is not None:
                job.color_pages = int(color_pages)
            if bw_pages is not None:
                job.bw_pages = int(bw_pages)
            if total_faces is not None:
                job.total_faces = int(total_faces)
            return job

    def set_job_vip(self, job_id: str, is_vip: bool = True) -> bool:
        """
        Marks or unmarks a job as VIP, prioritizing VIP jobs at the top of the queue.

        Args:
            job_id: Unique identifier of the target job.
            is_vip: True to promote to VIP, False to demote to regular queue.

        Returns:
            True if target job exists and status updated, False if not found.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job.is_vip == is_vip:
                return True
            job.is_vip = is_vip
            if is_vip:
                vip_orders = [
                    j.order_index
                    for j in self._jobs.values()
                    if j.is_vip and j.job_id != job_id
                ]
                job.order_index = (max(vip_orders) + 1) if vip_orders else 0
            else:
                norm_orders = [
                    j.order_index
                    for j in self._jobs.values()
                    if not j.is_vip and j.job_id != job_id
                ]
                job.order_index = (max(norm_orders) + 1) if norm_orders else 0
            return True

    def reorder_jobs(self, job_ids: list[str]) -> bool:
        """
        Reorders queued jobs according to the given sequence of job IDs.

        Args:
            job_ids: List of job IDs in the desired order.

        Returns:
            True if reordering succeeded, False if none of the IDs were found.
        """
        with self._lock:
            if not job_ids:
                return True
            valid_ids = [jid for jid in job_ids if jid in self._jobs]
            if not valid_ids:
                return False
            for idx, jid in enumerate(job_ids):
                if jid in self._jobs:
                    self._jobs[jid].order_index = idx
            return True

    def move_job(self, job_id: str, direction: str) -> bool:
        """
        Moves a job one step 'up' or 'down' within its priority tier (VIP or Normal).

        Args:
            job_id: Identifier of the job to move.
            direction: 'up' to move towards front, 'down' to move towards rear.

        Returns:
            True if job was moved, False if job not found or cannot move further.
        """
        norm_dir = direction.strip().lower()
        if norm_dir not in ("up", "down"):
            return False
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            # Order within its priority group
            group = [j for j in self.list_jobs() if j.is_vip == job.is_vip]
            idx = next((i for i, j in enumerate(group) if j.job_id == job_id), None)
            if idx is None:
                return False
            target_idx = idx - 1 if norm_dir == "up" else idx + 1
            if target_idx < 0 or target_idx >= len(group):
                return False
            group[idx], group[target_idx] = group[target_idx], group[idx]
            for i, j in enumerate(group):
                j.order_index = i
            return True

    def list_jobs(self) -> list[PrintJob]:
        """
        Returns a snapshot list of all currently active jobs.

        VIP jobs (is_vip=True) are strictly listed first, followed by regular jobs.
        Jobs within each group are ordered by order_index and created_at.
        """
        with self._lock:
            return sorted(
                self._jobs.values(),
                key=lambda j: (
                    0 if getattr(j, "is_vip", False) else 1,
                    getattr(j, "order_index", 0),
                    j.created_at,
                ),
            )

    def shred_job(self, job_id: str) -> bool:
        """
        Securely shreds a job by overwriting its payload with 0x00 bytes
        in place before removing it from memory (Zeroization requirement).

        Args:
            job_id: Identifier of the job to shred.

        Returns:
            True if the job existed and was shredded, False otherwise.
        """
        with self._lock:
            job = self._jobs.pop(job_id, None)
            if job is None:
                return False
            job.shred()
            return True

    def cleanup_expired(self, ttl_seconds: float = DEFAULT_TTL_SECONDS) -> int:
        """
        Shreds all jobs older than the given TTL.

        Args:
            ttl_seconds: Job expiration timeout in seconds (default 180s = 3 minutes).

        Returns:
            The number of expired jobs shredded.
        """
        now = time.time()
        count = 0
        with self._lock:
            expired_ids = [
                jid
                for jid, job in self._jobs.items()
                if (now - job.created_at) >= ttl_seconds
            ]
            for jid in expired_ids:
                if self.shred_job(jid):
                    count += 1
        return count

    def clear(self) -> int:
        """Shreds and removes all jobs currently in the store."""
        with self._lock:
            job_ids = list(self._jobs.keys())
            for jid in job_ids:
                self.shred_job(jid)
            self._order_counter = 0
            return len(job_ids)

    def __len__(self) -> int:
        """Returns the number of active jobs."""
        with self._lock:
            return len(self._jobs)


# Backward-compatible alias
MemoryJobStore = EphemeralMemoryStore
