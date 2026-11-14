"""
ZeroPrint Security Module.

Provides security primitives:
- QRTokenManager: TOTP-like time-windowed HMAC tokens with QR code rendering in RAM.
- ProofOfWork: Challenge-response mechanism to mitigate denial-of-service / spam.
- QuotaManager: Thread-safe per-client concurrency and job size quota enforcement.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import io
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any


class SecurityError(Exception):
    """Base exception for ZeroPrint security violations."""


class QuotaExceededError(SecurityError):
    """Exception raised when a client exceeds active job or size quotas."""


class QRTokenManager:
    """
    Manages time-windowed HMAC-SHA256 tokens and ephemeral QR code rendering.

    Tokens roll over every `step` seconds. Verification allows the current window
    and the immediately preceding window for grace.
    """

    def __init__(
        self,
        secret: bytes | str | None = None,
        step: int = 45,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """
        Initialize QRTokenManager.

        :param secret: 32-byte secret key. If None, random bytes are generated.
        :param step: Time window duration in seconds (default 45s).
        :param clock: Callable returning current epoch time in seconds.
        """
        if secret is None:
            self.secret: bytes = secrets.token_bytes(32)
        else:
            raw_secret = (
                secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
            )
            if len(raw_secret) == 0:
                raise ValueError("Secret key must not be empty.")
            self.secret = raw_secret

        self.step: int = max(1, int(step))
        self.clock: Callable[[], float] = clock

    def _token_for_window(self, window: int) -> str:
        """Compute 32-character hex HMAC-SHA256 token for a given integer window."""
        msg = str(window).encode("utf-8")
        digest = hmac.new(self.secret, msg, hashlib.sha256).hexdigest()
        return digest[:32]

    def current_token(self) -> str:
        """Generate current HMAC-SHA256 token truncated to 32 hex characters."""
        window = int(self.clock() // self.step)
        return self._token_for_window(window)

    def seconds_remaining(self) -> int:
        """Return the number of seconds remaining in the current time window."""
        now = self.clock()
        rem = int(self.step - (int(now) % self.step))
        return rem if rem > 0 else self.step

    def verify(self, token: str) -> bool:
        """
        Verify token validity using constant-time comparison.

        Accepts tokens from the current window and the previous window (grace period).
        """
        if not token or not isinstance(token, str):
            return False

        clean_token = token.strip().lower()
        current_w = int(self.clock() // self.step)

        expected_curr = self._token_for_window(current_w)
        expected_prev = self._token_for_window(current_w - 1)

        match_curr = hmac.compare_digest(clean_token, expected_curr)
        match_prev = hmac.compare_digest(clean_token, expected_prev)
        return match_curr or match_prev

    @staticmethod
    def qr_png_base64(url: str) -> str:
        """
        Render a QR code for the given URL into a base64-encoded PNG string in RAM.

        Nothing is written to disk.
        """
        import qrcode

        qr = qrcode.QRCode()
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image()

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")


class ProofOfWork:
    """
    Challenge-response proof-of-work mechanism to deter spam and denial-of-service.

    Challenges are single-use and expire after `ttl` seconds.
    """

    MAX_ACTIVE_CHALLENGES: int = 10_000

    def __init__(
        self,
        difficulty_bits: int = 16,
        ttl: float = 120.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """
        Initialize ProofOfWork manager.

        :param difficulty_bits: Number of required leading zero bits in SHA-256 hash.
        :param ttl: Time-to-live for challenges in seconds.
        :param clock: Callable returning current epoch time in seconds.
        """
        self.difficulty_bits: int = max(0, int(difficulty_bits))
        self.ttl: float = float(ttl)
        self.clock: Callable[[], float] = clock
        self._challenges: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _count_leading_zero_bits(data: bytes) -> int:
        """Count leading zero bits in a byte sequence."""
        count = 0
        for byte in data:
            if byte == 0:
                count += 8
            else:
                count += 8 - byte.bit_length()
                break
        return count

    def _purge_expired(self) -> None:
        """Remove challenges that have passed their expiration timestamp."""
        now = self.clock()
        expired = [k for k, v in self._challenges.items() if v["expires"] <= now]
        for k in expired:
            del self._challenges[k]

    def generate_challenge(self) -> dict[str, Any]:
        """
        Generate and remember a new proof-of-work challenge.

        :return: Dict containing challenge hex, difficulty, and expiration epoch.
        """
        with self._lock:
            self._purge_expired()
            while len(self._challenges) >= self.MAX_ACTIVE_CHALLENGES:
                oldest_key = next(iter(self._challenges))
                del self._challenges[oldest_key]
            challenge_hex = secrets.token_hex(16)
            expires = self.clock() + self.ttl
            self._challenges[challenge_hex] = {
                "difficulty": self.difficulty_bits,
                "expires": expires,
            }
            return {
                "challenge": challenge_hex,
                "difficulty": self.difficulty_bits,
                "expires": expires,
            }

    def verify(self, challenge: str, nonce: str) -> bool:
        """
        Verify a proof-of-work solution.

        Valid iff challenge is known, unexpired, and SHA-256(challenge + nonce) has
        at least difficulty_bits leading zero bits.

        The challenge is consumed on any verify attempt (single-use).
        """
        if not challenge or not isinstance(challenge, str):
            return False

        if (
            nonce is None
            or isinstance(nonce, bool)
            or not isinstance(nonce, (str, int))
            or len(challenge) > 128
            or len(str(nonce)) > 128
        ):
            with self._lock:
                self._purge_expired()
                self._challenges.pop(challenge, None)
            return False

        nonce_str = str(nonce)

        with self._lock:
            self._purge_expired()
            info = self._challenges.pop(challenge, None)

        if info is None:
            return False

        if self.clock() > info["expires"]:
            return False

        digest = hashlib.sha256((challenge + nonce_str).encode("utf-8")).digest()
        leading_zeros = self._count_leading_zero_bits(digest)
        return leading_zeros >= info["difficulty"]


class QuotaManager:
    """
    Thread-safe quota manager for active print jobs and payload sizes.
    """

    def __init__(
        self,
        max_bytes: int = 30 * 1024 * 1024,
        max_active: int = 1,
    ) -> None:
        """
        Initialize QuotaManager.

        :param max_bytes: Maximum allowed job size in bytes (default 30MB).
        :param max_active: Maximum concurrent active jobs per client (default 1).
        """
        self.max_bytes: int = int(max_bytes)
        self.max_active: int = int(max_active)
        self._active: dict[str, int] = collections.defaultdict(int)
        self._lock = threading.Lock()

    def check_and_reserve(self, client_id: str, size: int) -> None:
        """
        Check size and active job quota, and reserve job slot for client.

        :raises QuotaExceededError: If size <= 0, size > max_bytes, or active >= max_active.
        """
        with self._lock:
            if size <= 0:
                raise QuotaExceededError(
                    f"Job size {size} bytes is invalid; size must be positive."
                )

            if size > self.max_bytes:
                raise QuotaExceededError(
                    f"Job size {size} bytes exceeds maximum allowed limit of {self.max_bytes} bytes."
                )

            current_active = self._active[client_id]
            if current_active >= self.max_active:
                raise QuotaExceededError(
                    f"Client '{client_id}' already has {current_active} active job(s) "
                    f"(limit: {self.max_active})."
                )

            self._active[client_id] = current_active + 1

    def release(self, client_id: str) -> None:
        """Release an active job slot for the given client."""
        with self._lock:
            if client_id in self._active:
                self._active[client_id] -= 1
                if self._active[client_id] <= 0:
                    del self._active[client_id]

    def active_count(self, client_id: str) -> int:
        """Return the count of currently active jobs for the given client."""
        with self._lock:
            return self._active.get(client_id, 0)
