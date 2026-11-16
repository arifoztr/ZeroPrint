"""Cloudflare Quick Tunnel lifecycle manager for ZeroPrint.

Provides automatic zero-configuration public HTTPS tunneling for mobile QR
access over cellular (4.5G/5G) or isolated guest/university Wi-Fi networks.
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from server.state import AppState

logger = logging.getLogger(__name__)


def get_base_dir() -> Path:
    """Resolve project base directory (handles PyInstaller frozen bundles)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_cloudflared(base_dir: Path | None = None) -> str | None:
    """Locate the cloudflared executable in external dir, PyInstaller bundle, or PATH."""
    resolved_base = base_dir or get_base_dir()
    search_roots: list[Path] = [resolved_base]
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        meipass_path = Path(meipass)
        if meipass_path != resolved_base:
            search_roots.append(meipass_path)

    for root in search_roots:
        for rel in (
            Path("tools") / "cloudflared.exe",
            Path("tools") / "cloudflared",
            Path("cloudflared.exe"),
            Path("cloudflared"),
        ):
            candidate = str(root / rel)
            if os.path.isfile(candidate):
                return candidate

    which_bin = shutil.which("cloudflared")
    if which_bin:
        return which_bin
    if sys.platform == "win32":
        which_exe = shutil.which("cloudflared.exe")
        if which_exe:
            return which_exe
    return None


def extract_trycloudflare_url(log_text: str) -> str | None:
    """Extract trycloudflare.com HTTPS URL from cloudflared log output."""
    if not log_text:
        return None
    matches = re.findall(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", log_text)
    if matches:
        return matches[-1]  # Return the most recent URL match
    return None


class TunnelManager:
    """Manages cloudflared tunnel lifecycle and updates server state."""

    def __init__(self, port: int = 8000) -> None:
        self.port = port
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._public_url: str | None = None
        self._atexit_registered: bool = False

    @property
    def public_url(self) -> str | None:
        with self._lock:
            return self._public_url

    def is_running(self) -> bool:
        with self._lock:
            proc = self._proc
        return proc is not None and proc.poll() is None

    def start(self, state: AppState | None = None) -> None:
        """Start the tunnel manager watchdog in a daemon thread."""
        if (
            "pytest" in sys.modules
            or os.environ.get("PYTEST_CURRENT_TEST")
            or os.environ.get("ZEROPRINT_NO_TUNNEL", "").strip().lower()
            in ("1", "true", "yes")
        ):
            logger.info(
                "Tunnel skipped during automated tests or via environment variable."
            )
            return

        bin_path = find_cloudflared()
        if not bin_path:
            logger.info(
                "cloudflared executable not found. Running in local Wi-Fi mode."
            )
            return

        with self._lock:
            if self._thread and self._thread.is_alive():
                return

            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._watchdog_loop,
                args=(bin_path, state),
                daemon=True,
                name="CloudflareTunnelWatchdog",
            )
            self._thread.start()
            if not self._atexit_registered:
                atexit.register(self.stop, state=state)
                self._atexit_registered = True

    def stop(self, state: AppState | None = None) -> None:
        """Stop the cloudflared process and clear public URL."""
        self._stop_event.set()
        if state is not None:
            state.public_base_url = None
        with self._lock:
            self._public_url = None
            proc = self._proc
            self._proc = None

        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Error while terminating cloudflared process: %s", exc)

    @staticmethod
    def _tunnel_is_dead(log_path: Path) -> bool:
        """Detect a quick tunnel that Cloudflare has deleted server-side.

        cloudflared keeps running and retrying forever in this case, so the
        process-exit check alone never notices the stale public URL.
        """
        try:
            with open(log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 8192))
                tail = f.read().decode("utf-8", errors="ignore")
        except OSError:
            return False
        last_error = tail.rfind("Tunnel not found")
        if last_error == -1:
            return False
        last_ok = tail.rfind("Registered tunnel connection")
        return last_error > last_ok

    def _watchdog_loop(self, bin_path: str, state: AppState | None) -> None:
        """Continuously maintain the cloudflared tunnel process."""
        tools_dir = get_base_dir() / "tools"
        tools_dir.mkdir(parents=True, exist_ok=True)
        log_path = tools_dir / "tunnel.log"

        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

        while not self._stop_event.is_set():
            try:
                with open(log_path, "w", encoding="utf-8") as f:
                    f.truncate(0)
            except OSError:
                pass

            cmd = [
                bin_path,
                "tunnel",
                "--url",
                f"http://127.0.0.1:{self.port}",
                "--logfile",
                str(log_path),
            ]

            try:
                proc = subprocess.Popen(cmd, creationflags=creationflags)
                with self._lock:
                    self._proc = proc
                logger.info("cloudflared process started (PID: %d)", proc.pid)
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to start cloudflared: %s", exc)
                time.sleep(5.0)
                continue

            # Wait for trycloudflare URL to appear in logs
            url_found: str | None = None
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline and not self._stop_event.is_set():
                if proc.poll() is not None:
                    break
                if log_path.is_file():
                    try:
                        with open(
                            log_path, "r", encoding="utf-8", errors="ignore"
                        ) as f:
                            content = f.read()
                        url_found = extract_trycloudflare_url(content)
                        if url_found:
                            break
                    except OSError:
                        pass
                time.sleep(0.4)

            if url_found and not self._stop_event.is_set():
                with self._lock:
                    self._public_url = url_found
                if state is not None:
                    state.public_base_url = url_found
                logger.info(
                    "Cloudflare Tunnel active (4.5G/5G mobile QR): %s", url_found
                )
                print(f"  * Cloudflare Tunnel aktif: {url_found}", flush=True)

                # Monitor running tunnel process
                while not self._stop_event.is_set():
                    if proc.poll() is not None:
                        logger.warning(
                            "cloudflared process exited unexpectedly. Restarting..."
                        )
                        break
                    if self._tunnel_is_dead(log_path):
                        logger.warning(
                            "Quick tunnel was revoked by Cloudflare "
                            "(Tunnel not found). Requesting a new one..."
                        )
                        break
                    time.sleep(3.0)
            else:
                logger.warning("cloudflared tunnel URL not acquired within timeout.")

            # Tunnel died or failed to acquire URL, clear stale state
            with self._lock:
                self._public_url = None
                if self._proc is proc:
                    self._proc = None
            if state is not None:
                state.public_base_url = None

            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "Failed to stop timed-out cloudflared process: %s", exc
                    )

            if not self._stop_event.is_set():
                time.sleep(3.0)
