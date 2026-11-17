"""
ZeroPrint Ephemeral In-Memory Store.

Guarantees Zero-Trace (G-S5) compliance by retaining print jobs exclusively
in volatile RAM memory using mutable bytearrays, completely avoiding disk writes,
and wiping payload buffers with 0x00 bytes upon shredding or TTL expiration.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final


def _ctr_sha256_xor(key_bytes: bytes, nonce_bytes: bytes, data: bytes) -> bytes:
    """Generate a counter-mode SHA-256 keystream and XOR it with `data`."""
    out = bytearray(len(data))
    offset = 0
    counter = 0
    total = len(data)
    while offset < total:
        block = hashlib.sha256(
            key_bytes + nonce_bytes + counter.to_bytes(8, "big")
        ).digest()
        take = min(len(block), total - offset)
        for i in range(take):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += take
        counter += 1
    return bytes(out)


def _seal_envelope(
    key_buf: bytearray, nonce_buf: bytearray, plaintext: bytes | bytearray
) -> bytearray:
    """Encrypt plaintext into an authenticated envelope (AES-256-GCM or CTR+HMAC fallback)."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        aesgcm = AESGCM(bytes(key_buf))
        return bytearray(aesgcm.encrypt(bytes(nonce_buf), bytes(plaintext), None))
    except ImportError:
        raw_plain = bytes(plaintext)
        key_bytes = bytes(key_buf)
        nonce_bytes = bytes(nonce_buf)
        ciphertext = _ctr_sha256_xor(key_bytes, nonce_bytes, raw_plain)
        tag = hmac.new(key_bytes, nonce_bytes + ciphertext, hashlib.sha256).digest()
        return bytearray(ciphertext + tag)


def _open_envelope(
    key_buf: bytearray, nonce_buf: bytearray, ciphertext_buf: bytearray
) -> bytearray:
    """Decrypt an authenticated envelope back into a mutable bytearray."""
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        aesgcm = AESGCM(bytes(key_buf))
        try:
            return bytearray(
                aesgcm.decrypt(bytes(nonce_buf), bytes(ciphertext_buf), None)
            )
        except InvalidTag:
            raise ValueError("Envelope authentication failed") from None
    except ImportError:
        raw_ct = bytes(ciphertext_buf)
        if len(raw_ct) < 32:
            raise ValueError("Corrupted encrypted envelope") from None
        ct_body, tag = raw_ct[:-32], raw_ct[-32:]
        key_bytes = bytes(key_buf)
        nonce_bytes = bytes(nonce_buf)
        expected_tag = hmac.new(
            key_bytes, nonce_bytes + ct_body, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("Envelope authentication failed")
        return bytearray(_ctr_sha256_xor(key_bytes, nonce_bytes, ct_body))


@dataclass
class PrintJob:
    """Represents an ephemeral in-memory print job."""

    job_id: str
    tag: str
    filename: str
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
    bundle_id: str | None = None
    _plaintext_size: int = field(default=0, repr=False)
    _aes_key: bytearray = field(default_factory=bytearray, repr=False)
    _aes_nonce: bytearray = field(default_factory=bytearray, repr=False)
    _ciphertext: bytearray = field(default_factory=bytearray, repr=False)

    def decrypt_payload(self) -> bytearray:
        """Decrypt the sealed RAM envelope into a mutable bytearray."""
        if not self._ciphertext or not self._aes_key or not self._aes_nonce:
            raise ValueError("Encrypted envelope is empty or shredded")
        return _open_envelope(self._aes_key, self._aes_nonce, self._ciphertext)

    def shred(self) -> None:
        """
        Securely zeroizes ciphertext, key, and nonce buffers in-place (Zeroization).
        Overwrites each byte with 0x00 to prevent RAM memory forensics.
        """
        for buf in (self._ciphertext, self._aes_key, self._aes_nonce):
            if buf:
                buf[:] = b"\x00" * len(buf)

    @property
    def size(self) -> int:
        """Returns the payload size in bytes."""
        if not self._ciphertext:
            return 0
        return self._plaintext_size

    @property
    def is_shredded(self) -> bool:
        """Checks if the encrypted envelope buffers have been zeroized."""
        return all(
            len(buf) == 0 or all(b == 0 for b in buf)
            for buf in (self._ciphertext, self._aes_key, self._aes_nonce)
        )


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

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Acquire the store's re-entrant lock for compound operations."""
        with self._lock:
            yield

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
        bundle_id: str | None = None,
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
            bundle_id: Optional bundle identifier for grouping multi-file uploads under one tag.

        Returns:
            The created PrintJob instance.
        """
        with self._lock:
            norm_bundle_id = bundle_id if bundle_id else None
            effective_is_vip = bool(is_vip)
            if norm_bundle_id is not None:
                existing_bundle_jobs = [
                    j for j in self._jobs.values() if j.bundle_id == norm_bundle_id
                ]
                if existing_bundle_jobs:
                    tag = existing_bundle_jobs[0].tag
                    if any(j.is_vip for j in existing_bundle_jobs):
                        effective_is_vip = True
                    elif effective_is_vip:
                        for j in existing_bundle_jobs:
                            j.is_vip = True
                else:
                    tag = self._allocate_tag_unlocked()
            else:
                tag = self._allocate_tag_unlocked()

            job_id = str(uuid.uuid4())
            plaintext_buf = bytearray(data)
            plaintext_size = len(plaintext_buf)
            aes_key = bytearray(secrets.token_bytes(32))
            aes_nonce = bytearray(secrets.token_bytes(12))
            try:
                ciphertext = _seal_envelope(aes_key, aes_nonce, plaintext_buf)
            finally:
                if plaintext_buf:
                    plaintext_buf[:] = b"\x00" * len(plaintext_buf)
                if isinstance(data, bytearray) and data:
                    data[:] = b"\x00" * len(data)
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
                is_vip=effective_is_vip,
                order_index=assigned_order,
                bundle_id=norm_bundle_id,
                _plaintext_size=plaintext_size,
                _aes_key=aes_key,
                _aes_nonce=aes_nonce,
                _ciphertext=ciphertext,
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

    def get_jobs_by_tag(self, tag: str) -> list[PrintJob]:
        """Returns all active jobs sharing the given display tag (e.g. '#01')."""
        normalized = tag.strip().upper()
        if not normalized:
            return []
        with self._lock:
            return sorted(
                (j for j in self._jobs.values() if j.tag.upper() == normalized),
                key=lambda j: (j.order_index, j.created_at),
            )

    def get_bundle_jobs(self, bundle_id: str) -> list[PrintJob]:
        """Returns all active jobs in the given bundle sorted by order_index and created_at."""
        if not bundle_id:
            return []
        with self._lock:
            return sorted(
                (j for j in self._jobs.values() if j.bundle_id == bundle_id),
                key=lambda j: (j.order_index, j.created_at),
            )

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

            norm_orientation: str | None = None
            if orientation is not None:
                norm_orientation = str(orientation).strip().lower() or "auto"
                if norm_orientation not in ("auto", "portrait", "landscape"):
                    raise ValueError(f"Invalid orientation: {orientation}")

            norm_paper_size: str | None = None
            if paper_size is not None:
                norm_paper_size = str(paper_size).strip().upper() or "A4"
                if norm_paper_size not in ("A4", "A3"):
                    raise ValueError(f"Invalid paper_size: {paper_size}")

            norm_nup: int | None = None
            if nup is not None:
                norm_nup = int(nup)
                if norm_nup not in (1, 2, 4):
                    raise ValueError(f"Invalid nup value: {nup}")

            if copies is not None:
                job.copies = max(1, min(99, int(copies)))
            if color is not None:
                job.color = bool(color)
            if duplex is not None:
                job.duplex = bool(duplex)
            if page_range is not None:
                job.page_range = str(page_range).strip() or "all"
            if norm_orientation is not None:
                job.orientation = norm_orientation
            if norm_paper_size is not None:
                job.paper_size = norm_paper_size
            if norm_nup is not None:
                job.nup = norm_nup
            if color_pages is not None:
                job.color_pages = max(0, int(color_pages))
            if bw_pages is not None:
                job.bw_pages = max(0, int(bw_pages))
            if total_faces is not None:
                job.total_faces = max(0, int(total_faces))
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
            if job.bundle_id is not None:
                updated = self.set_bundle_vip(job.bundle_id, is_vip=is_vip)
                return bool(updated)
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

    def set_bundle_vip(self, bundle_id: str, is_vip: bool = True) -> list[PrintJob]:
        """
        Updates VIP status for all active jobs in the given bundle.

        Returns:
            List of updated PrintJob instances in the bundle (empty if bundle not found).
        """
        if not bundle_id:
            return []
        with self._lock:
            bundle_jobs = self.get_bundle_jobs(bundle_id)
            if not bundle_jobs:
                return []
            if all(j.is_vip == is_vip for j in bundle_jobs):
                return bundle_jobs
            if is_vip:
                vip_orders = [
                    j.order_index
                    for j in self._jobs.values()
                    if j.is_vip and j.bundle_id != bundle_id
                ]
                base_order = (max(vip_orders) + 1) if vip_orders else 0
            else:
                norm_orders = [
                    j.order_index
                    for j in self._jobs.values()
                    if not j.is_vip and j.bundle_id != bundle_id
                ]
                base_order = (max(norm_orders) + 1) if norm_orders else 0
            for idx, job in enumerate(bundle_jobs):
                job.is_vip = is_vip
                job.order_index = base_order + idx
            return bundle_jobs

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
            seen: set[str] = set()
            valid_ids: list[str] = []
            for jid in job_ids:
                if jid in self._jobs and jid not in seen:
                    seen.add(jid)
                    valid_ids.append(jid)
            if not valid_ids:
                return False
            remaining_jobs = sorted(
                (j for jid, j in self._jobs.items() if jid not in seen),
                key=lambda j: (j.order_index, j.created_at),
            )
            for idx, jid in enumerate(valid_ids):
                self._jobs[jid].order_index = idx
            offset = len(valid_ids)
            for idx, job in enumerate(remaining_jobs):
                job.order_index = offset + idx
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

    def list_bundles(self) -> list[dict]:
        """
        Groups active jobs into bundles preserving queue order (VIP first, then order_index, created_at).

        Jobs with a bundle_id are grouped together; standalone jobs (bundle_id=None)
        each form a single-item group.
        """
        with self._lock:
            ordered_jobs = self.list_jobs()
            groups: list[dict] = []
            bundle_map: dict[str, dict] = {}
            for job in ordered_jobs:
                if job.bundle_id is not None:
                    group = bundle_map.get(job.bundle_id)
                    if group is None:
                        group = {
                            "bundle_id": job.bundle_id,
                            "tag": job.tag,
                            "is_vip": job.is_vip,
                            "jobs": [job],
                            "count": 1,
                            "created_at": job.created_at,
                        }
                        bundle_map[job.bundle_id] = group
                        groups.append(group)
                    else:
                        group["jobs"].append(job)
                        group["count"] = len(group["jobs"])
                        group["is_vip"] = group["is_vip"] or job.is_vip
                        group["created_at"] = min(group["created_at"], job.created_at)
                else:
                    groups.append(
                        {
                            "bundle_id": None,
                            "tag": job.tag,
                            "is_vip": job.is_vip,
                            "jobs": [job],
                            "count": 1,
                            "created_at": job.created_at,
                        }
                    )
            return groups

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

    def shred_bundle(self, bundle_id: str) -> int:
        """
        Securely shreds (0x00 zero-fill) and removes all jobs in the given bundle.

        Returns:
            The number of jobs shredded.
        """
        if not bundle_id:
            return 0
        with self._lock:
            target_ids = [
                jid for jid, job in self._jobs.items() if job.bundle_id == bundle_id
            ]
            count = 0
            for jid in target_ids:
                if self.shred_job(jid):
                    count += 1
            return count

    def pop_expired_jobs(
        self, ttl_seconds: float = DEFAULT_TTL_SECONDS, now: float | None = None
    ) -> list[PrintJob]:
        """
        Atomically shreds and removes all jobs older than the given TTL.

        Args:
            ttl_seconds: Job expiration timeout in seconds (default 180s = 3 minutes).
            now: Optional epoch timestamp override for deterministic expiration checks.

        Returns:
            List of expired PrintJob instances that were shredded and removed.
        """
        current_time = now if now is not None else time.time()
        expired_jobs: list[PrintJob] = []
        with self._lock:
            expired_ids = [
                jid
                for jid, job in self._jobs.items()
                if (current_time - job.created_at) >= ttl_seconds
            ]
            for jid in expired_ids:
                job = self._jobs.pop(jid, None)
                if job is not None:
                    job.shred()
                    expired_jobs.append(job)
        return expired_jobs

    def cleanup_expired(
        self, ttl_seconds: float = DEFAULT_TTL_SECONDS, now: float | None = None
    ) -> int:
        """
        Shreds all jobs older than the given TTL.

        Args:
            ttl_seconds: Job expiration timeout in seconds (default 180s = 3 minutes).
            now: Optional epoch timestamp override for deterministic expiration checks.

        Returns:
            The number of expired jobs shredded.
        """
        return len(self.pop_expired_jobs(ttl_seconds=ttl_seconds, now=now))

    def clear(self) -> int:
        """Shreds and removes all jobs currently in the store."""
        with self._lock:
            job_ids = list(self._jobs.keys())
            for jid in job_ids:
                self.shred_job(jid)
            self._order_counter = 0
            return len(job_ids)

    def shred_all(self) -> int:
        """Alias for clear(): shreds and removes all jobs currently in the store."""
        return self.clear()

    def __len__(self) -> int:
        """Returns the number of active jobs."""
        with self._lock:
            return len(self._jobs)


# Backward-compatible alias
MemoryJobStore = EphemeralMemoryStore
