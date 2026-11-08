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

        Returns:
            The created PrintJob instance.
        """
        with self._lock:
            tag = self._allocate_tag_unlocked()
            job_id = str(uuid.uuid4())
            payload = bytearray(data)
            timestamp = created_at if created_at is not None else time.time()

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

    def list_jobs(self) -> list[PrintJob]:
        """Returns a snapshot list of all currently active jobs."""
        with self._lock:
            return list(self._jobs.values())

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
            return len(job_ids)

    def __len__(self) -> int:
        """Returns the number of active jobs."""
        with self._lock:
            return len(self._jobs)


# Backward-compatible alias
MemoryJobStore = EphemeralMemoryStore
