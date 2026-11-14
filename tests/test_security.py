"""
Tests for ZeroPrint Security Module (core/security.py).

Covers:
- QRTokenManager: stability within window, rollover across windows, grace period,
  rejection of forged/empty tokens, seconds_remaining, QR generation to PNG in RAM.
- ProofOfWork: valid solve, wrong nonce, single-use reuse rejection, expiration, unknown challenge.
- QuotaManager: size limit enforcement, concurrency limit, release mechanism, thread safety.
"""

from __future__ import annotations

import base64
import hashlib
import threading
import time

import pytest

from core.security import (
    ProofOfWork,
    QRTokenManager,
    QuotaExceededError,
    QuotaManager,
    SecurityError,
)


class FakeClock:
    """Controllable clock for deterministic time testing."""

    def __init__(self, start_time: float = 1000.0) -> None:
        self.current_time = float(start_time)

    def __call__(self) -> float:
        return self.current_time

    def advance(self, seconds: float) -> None:
        self.current_time += float(seconds)

    def set(self, time_val: float) -> None:
        self.current_time = float(time_val)


# ============================================================================
# QRTokenManager Tests
# ============================================================================


def test_qr_token_default_initialization():
    """Verify QRTokenManager initializes properly with default random secret and step."""
    mgr = QRTokenManager()
    assert len(mgr.secret) == 32
    assert mgr.step == 45
    token = mgr.current_token()
    assert isinstance(token, str)
    assert len(token) == 32
    assert mgr.verify(token) is True
    assert 1 <= mgr.seconds_remaining() <= 45


def test_qr_token_stable_within_window_and_changes_across_windows():
    """Token remains identical within a step window and rotates on step boundary."""
    clock = FakeClock(start_time=90.0)  # window = 90 // 45 = 2
    mgr = QRTokenManager(
        secret=b"test_secret_32_bytes_long_12345", step=45, clock=clock
    )

    token_at_90 = mgr.current_token()
    assert len(token_at_90) == 32

    # Advance clock within the same window (window 2: [90.0, 135.0))
    clock.advance(10.0)  # t = 100.0
    assert mgr.current_token() == token_at_90

    clock.advance(34.0)  # t = 134.0
    assert mgr.current_token() == token_at_90

    # Advance across the window boundary (window 3: [135.0, 180.0))
    clock.advance(1.0)  # t = 135.0
    token_at_135 = mgr.current_token()
    assert token_at_135 != token_at_90
    assert len(token_at_135) == 32


def test_qr_token_seconds_remaining():
    """Verify seconds_remaining counts down accurately towards next window."""
    clock = FakeClock(start_time=90.0)
    mgr = QRTokenManager(secret=b"dummy_secret", step=45, clock=clock)

    assert mgr.seconds_remaining() == 45

    clock.advance(10.0)  # t = 100.0, 135 - 100 = 35
    assert mgr.seconds_remaining() == 35

    clock.advance(34.0)  # t = 134.0, 135 - 134 = 1
    assert mgr.seconds_remaining() == 1

    clock.advance(1.0)  # t = 135.0, next window begins
    assert mgr.seconds_remaining() == 45


def test_qr_token_previous_window_grace():
    """A token from the immediately preceding window must be accepted (grace window)."""
    clock = FakeClock(start_time=90.0)  # Window 2
    mgr = QRTokenManager(secret=b"fixed_secret_for_grace_test_01", step=45, clock=clock)

    token_win2 = mgr.current_token()
    assert mgr.verify(token_win2) is True

    # Move to Window 3: token from Window 2 should still be accepted
    clock.advance(45.0)  # t = 135.0
    assert mgr.verify(token_win2) is True

    # Move to Window 4: token from Window 2 is now two windows old -> rejected
    clock.advance(45.0)  # t = 180.0
    assert mgr.verify(token_win2) is False


def test_qr_token_rejection_of_forged_or_empty_tokens():
    """Verify forged, malformed, empty, or whitespace tokens are rejected."""
    clock = FakeClock(start_time=100.0)
    mgr = QRTokenManager(secret=b"secret_key_rejection_test_123", step=45, clock=clock)

    # Empty and whitespace tokens
    assert mgr.verify("") is False
    assert mgr.verify("   ") is False
    assert mgr.verify(None) is False  # type: ignore[arg-type]

    # Forged tokens
    assert mgr.verify("0" * 32) is False
    assert mgr.verify("a" * 32) is False
    assert mgr.verify("invalid_token_12345678901234567") is False


def test_qr_token_case_insensitivity():
    """Tokens should verify successfully regardless of uppercase or lowercase hex."""
    clock = FakeClock(start_time=100.0)
    mgr = QRTokenManager(secret=b"secret_key_case_test_12345678", step=45, clock=clock)

    token = mgr.current_token()
    assert mgr.verify(token.lower()) is True
    assert mgr.verify(token.upper()) is True


def test_qr_png_base64_decodes_to_png_header():
    """Verify QR code generation produces a valid base64-encoded PNG image entirely in RAM."""
    url = "https://zeroprint.local/auth?token=abcdef0123456789abcdef0123456789"
    b64_output = QRTokenManager.qr_png_base64(url)

    assert isinstance(b64_output, str)
    raw_bytes = base64.b64decode(b64_output)

    # PNG magic bytes: \x89PNG\r\n\x1a\n
    png_signature = b"\x89PNG\r\n\x1a\n"
    assert raw_bytes.startswith(png_signature)
    assert len(raw_bytes) > 64


# ============================================================================
# ProofOfWork Tests
# ============================================================================


def test_pow_generate_challenge_structure():
    """Verify challenge dictionary structure and expiration timestamp."""
    clock = FakeClock(start_time=2000.0)
    pow_mgr = ProofOfWork(difficulty_bits=12, ttl=60.0, clock=clock)

    ch = pow_mgr.generate_challenge()
    assert isinstance(ch, dict)
    assert "challenge" in ch
    assert "difficulty" in ch
    assert "expires" in ch
    assert ch["difficulty"] == 12
    assert ch["expires"] == 2060.0
    assert len(ch["challenge"]) == 32  # 16 bytes hex


def test_pow_valid_solve():
    """Brute-force a valid nonce at low difficulty (8 bits) and verify success."""
    pow_mgr = ProofOfWork(difficulty_bits=8, ttl=120.0)
    ch = pow_mgr.generate_challenge()
    challenge_hex = ch["challenge"]

    # Solve by brute-forcing nonce until first byte of sha256 is 0x00
    nonce = 0
    while True:
        candidate_nonce = str(nonce)
        digest = hashlib.sha256(
            (challenge_hex + candidate_nonce).encode("utf-8")
        ).digest()
        if digest[0] == 0:  # 8 leading zero bits
            break
        nonce += 1

    # Successful verification
    assert pow_mgr.verify(challenge_hex, str(nonce)) is True


def test_pow_wrong_nonce_fails_and_consumes_challenge():
    """Verify wrong nonce returns False and consumes the challenge (single-use)."""
    pow_mgr = ProofOfWork(difficulty_bits=8, ttl=120.0)
    ch = pow_mgr.generate_challenge()
    challenge_hex = ch["challenge"]

    # Attempt with known incorrect nonce (find one where digest[0] != 0)
    wrong_nonce = "definitely_wrong_nonce"
    digest = hashlib.sha256((challenge_hex + wrong_nonce).encode("utf-8")).digest()
    if digest[0] == 0:
        wrong_nonce = "alternative_wrong_nonce"

    assert pow_mgr.verify(challenge_hex, wrong_nonce) is False

    # Second attempt (even with valid solution) must fail because challenge was consumed
    nonce = 0
    while True:
        candidate_nonce = str(nonce)
        digest = hashlib.sha256(
            (challenge_hex + candidate_nonce).encode("utf-8")
        ).digest()
        if digest[0] == 0:
            break
        nonce += 1

    assert pow_mgr.verify(challenge_hex, str(nonce)) is False


def test_pow_single_use_reuse_rejection():
    """A solved challenge cannot be reused."""
    pow_mgr = ProofOfWork(difficulty_bits=8, ttl=120.0)
    ch = pow_mgr.generate_challenge()
    challenge_hex = ch["challenge"]

    nonce = 0
    while True:
        candidate = str(nonce)
        if hashlib.sha256((challenge_hex + candidate).encode("utf-8")).digest()[0] == 0:
            break
        nonce += 1

    assert pow_mgr.verify(challenge_hex, str(nonce)) is True
    # Reusing the exact same solution must fail
    assert pow_mgr.verify(challenge_hex, str(nonce)) is False


def test_pow_expiry():
    """Challenges that exceed TTL must be rejected."""
    clock = FakeClock(start_time=1000.0)
    pow_mgr = ProofOfWork(difficulty_bits=8, ttl=30.0, clock=clock)

    ch = pow_mgr.generate_challenge()
    challenge_hex = ch["challenge"]

    # Find valid nonce
    nonce = 0
    while True:
        candidate = str(nonce)
        if hashlib.sha256((challenge_hex + candidate).encode("utf-8")).digest()[0] == 0:
            break
        nonce += 1

    # Advance clock past TTL (30s)
    clock.advance(35.0)

    # Must be rejected due to expiration
    assert pow_mgr.verify(challenge_hex, str(nonce)) is False


def test_pow_unknown_challenge():
    """Verification of an unknown challenge returns False."""
    pow_mgr = ProofOfWork(difficulty_bits=8, ttl=60.0)
    assert pow_mgr.verify("non_existent_hex_challenge_123456", "nonce123") is False
    assert pow_mgr.verify("", "nonce123") is False


def test_qr_token_manager_rejects_empty_secret():
    """Explicit empty secret (b'' or '') must raise ValueError."""
    with pytest.raises(ValueError, match="must not be empty"):
        QRTokenManager(secret=b"")
    with pytest.raises(ValueError, match="must not be empty"):
        QRTokenManager(secret="")  # type: ignore[arg-type]


def test_pow_rejects_bool_nonce_and_oversized_inputs():
    """ProofOfWork.verify rejects bool nonces and inputs > 128 chars while consuming challenge."""
    pow_mgr = ProofOfWork(difficulty_bits=0, ttl=60.0)

    ch1 = pow_mgr.generate_challenge()["challenge"]
    assert pow_mgr.verify(ch1, True) is False  # type: ignore[arg-type]
    assert pow_mgr.verify(ch1, "0") is False  # consumed

    ch2 = pow_mgr.generate_challenge()["challenge"]
    assert pow_mgr.verify(ch2, False) is False  # type: ignore[arg-type]

    ch3 = pow_mgr.generate_challenge()["challenge"]
    assert pow_mgr.verify(ch3, "x" * 129) is False
    assert pow_mgr.verify(ch3, "0") is False  # consumed

    assert pow_mgr.verify("a" * 129, "0") is False


def test_pow_evicts_oldest_when_max_active_challenges_reached(monkeypatch):
    """ProofOfWork caps active challenges at MAX_ACTIVE_CHALLENGES by evicting oldest."""
    pow_mgr = ProofOfWork(difficulty_bits=4, ttl=120.0)
    monkeypatch.setattr(pow_mgr, "MAX_ACTIVE_CHALLENGES", 3)

    c1 = pow_mgr.generate_challenge()["challenge"]
    c2 = pow_mgr.generate_challenge()["challenge"]
    c3 = pow_mgr.generate_challenge()["challenge"]
    c4 = pow_mgr.generate_challenge()["challenge"]

    assert len(pow_mgr._challenges) == 3
    assert c1 not in pow_mgr._challenges
    assert c2 in pow_mgr._challenges
    assert c3 in pow_mgr._challenges
    assert c4 in pow_mgr._challenges


# ============================================================================
# QuotaManager Tests
# ============================================================================


def test_quota_manager_exception_hierarchy():
    """Verify QuotaExceededError inherits from SecurityError."""
    assert issubclass(QuotaExceededError, SecurityError)
    assert issubclass(SecurityError, Exception)


def test_quota_manager_size_limits():
    """Verify payload size limits (size <= 0 and size > max_bytes) raise QuotaExceededError."""
    qm = QuotaManager(max_bytes=1000, max_active=1)

    # Negative and zero sizes
    with pytest.raises(QuotaExceededError, match="must be positive"):
        qm.check_and_reserve("client_a", 0)

    with pytest.raises(QuotaExceededError, match="must be positive"):
        qm.check_and_reserve("client_a", -50)

    # Size exceeding max_bytes
    with pytest.raises(QuotaExceededError, match="exceeds maximum"):
        qm.check_and_reserve("client_a", 1001)

    # Exact max_bytes and normal sizes are accepted
    qm.check_and_reserve("client_a", 1000)
    assert qm.active_count("client_a") == 1


def test_quota_manager_concurrent_job_rejection():
    """Client cannot exceed max_active concurrent jobs."""
    qm = QuotaManager(max_bytes=1024 * 1024, max_active=1)

    # First job succeeds
    qm.check_and_reserve("client_1", 500)
    assert qm.active_count("client_1") == 1

    # 2nd concurrent job for client_1 must be rejected
    with pytest.raises(QuotaExceededError, match="already has 1 active job"):
        qm.check_and_reserve("client_1", 200)

    # Another client can still reserve
    qm.check_and_reserve("client_2", 200)
    assert qm.active_count("client_2") == 1


def test_quota_manager_release_re_allows():
    """Releasing an active job decrements count and allows subsequent reservations."""
    qm = QuotaManager(max_bytes=1024 * 1024, max_active=1)

    qm.check_and_reserve("client_x", 100)
    assert qm.active_count("client_x") == 1

    # Release job
    qm.release("client_x")
    assert qm.active_count("client_x") == 0

    # Reserving again succeeds
    qm.check_and_reserve("client_x", 150)
    assert qm.active_count("client_x") == 1

    # Extra releases do not make count negative
    qm.release("client_x")
    qm.release("client_x")
    assert qm.active_count("client_x") == 0


def test_quota_manager_thread_safety():
    """Verify thread-safety of QuotaManager under concurrent reserve and release."""
    qm = QuotaManager(max_bytes=10 * 1024 * 1024, max_active=5)
    client = "concurrent_client"
    errors = []

    def worker():
        try:
            for _ in range(50):
                qm.check_and_reserve(client, 1024)
                time.sleep(0.0001)
                qm.release(client)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # If any error occurred, make sure it was only QuotaExceededError (if limit was reached)
    for err in errors:
        assert isinstance(err, QuotaExceededError)

    assert qm.active_count(client) == 0
