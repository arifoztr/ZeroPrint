"""
ZeroPrint — Tek Tıkla Masaüstü Kiosk Başlatıcısı (kiosk_desktop.py)

Bu betik fotokopiciler ve kırtasiyeler için ZeroPrint sunucusunu arka planda
yerel ağa (0.0.0.0:8000) açar ve Kiosk kontrol panelini bağımsız bir masaüstü
uygulama penceresi olarak başlatır:
1. Eğer 8000 portu zaten açıksa (sunucu arka planda çalışıyorsa), çökmeden
   doğrudan Kiosk veya Müşteri İstasyonu penceresini açar.
2. `--silent` veya `--background` parametresi verilirse pencere açmadan yalnızca
   arka plan sunucusu olarak çalışır (Windows Otomatik Başlangıç için).
3. `--station` parametresi verilirse Müşteri / E-Devlet Laptopu (`/station/`)
   ekranını tam ekran uygulama modunda açar.
4. Cloudflare Tunnel (`cloudflared.exe`) mevcutsa tamamen arka planda (konsol
   penceresi açmadan) çalıştırılarak Kiosk dinamik QR kodu mobil 4.5G/5G
   erişimine otomatik bağlanır.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

HOST = "0.0.0.0"
PORT = 8000
KIOSK_URL = f"http://127.0.0.1:{PORT}/kiosk/"
STATION_URL = f"http://127.0.0.1:{PORT}/station/"
SINGLE_INSTANCE_MUTEX_NAME = "Local\\ZeroPrint_SingleInstance_Mutex"
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_WAIT_TIMEOUT = 0x00000102


def get_app_base_dir() -> Path:
    """Uygulama taban dizinini döndürür: PyInstaller (.exe) modunda sys.executable dizini, normal modda betik dizini."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(os.path.dirname(os.path.abspath(__file__)))


def ensure_standard_streams() -> None:
    """pythonw.exe veya frozen --noconsole altında sys.stdout ve sys.stderr None olduğunda log dosyasına yönlendirir."""
    base_dir = str(get_app_base_dir())
    tools_dir = os.path.join(base_dir, "tools")
    os.makedirs(tools_dir, exist_ok=True)
    log_path = os.path.join(tools_dir, "kiosk_startup.log")

    if sys.stdout is None:
        try:
            sys.stdout = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        except OSError:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

    if sys.stderr is None:
        try:
            sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        except OSError:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


ensure_standard_streams()


def get_lan_ip() -> str:
    """Yerel Wi-Fi / LAN IPv4 adresini tespit eder."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        return "127.0.0.1"
    return "127.0.0.1"


def is_port_in_use(
    host: str = "127.0.0.1", port: int = PORT, timeout: float = 0.05
) -> bool:
    """Belirtilen portun halihazırda dinlenip dinlenmediğini kontrol eder."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class SingleInstanceMutex:
    """Windows Named Mutex ile çoklu tıklama ve eşzamanlı başlatma yarışını engeller."""

    def __init__(self, name: str = SINGLE_INSTANCE_MUTEX_NAME) -> None:
        self.name = name
        self._handle: Any = None
        self._owned = False
        self._kernel32: Any = None

    def acquire(self) -> bool:
        if self._handle is not None:
            return self._owned
        if sys.platform != "win32":
            self._owned = True
            return True

        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        ]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            return True

        wait_res = kernel32.WaitForSingleObject(handle, 0)
        if wait_res in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            self._kernel32 = kernel32
            self._handle = handle
            self._owned = True
            return True

        kernel32.CloseHandle(handle)
        return False

    def release(self) -> None:
        if self._handle is not None:
            try:
                if self._owned and self._kernel32 is not None:
                    self._kernel32.ReleaseMutex(self._handle)
            finally:
                if self._kernel32 is not None:
                    self._kernel32.CloseHandle(self._handle)
                self._handle = None
                self._owned = False
                self._kernel32 = None

    def __enter__(self) -> Self:
        self.acquire()
        return self

    def __exit__(self, *args: object) -> None:
        self.release()


def is_zeroprint_running(
    host: str = "127.0.0.1", port: int = PORT, timeout: float = 1.0
) -> bool:
    """Belirtilen adreste çalışan servisin ZeroPrint olduğunu /api/health üzerinden doğrular."""
    url = f"http://{host}:{port}/api/health"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", None) != 200:
                return False
            payload = json.loads(resp.read().decode("utf-8"))
            return isinstance(payload, dict) and payload.get("service") == "ZeroPrint"
    except (OSError, urllib.error.URLError, ValueError):
        return False


def wait_for_server(
    host: str = "127.0.0.1", port: int = PORT, timeout: float = 10.0
) -> bool:
    """Sunucu portu dinlemeye başlayana kadar bekler."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_port_in_use(host, port):
            return True
        time.sleep(0.15)
    return False


def find_cloudflared() -> str | None:
    """Cloudflared çalıştırılabilir dosyasını proje dizini, gömülü paket veya PATH'te arar."""
    from server.tunnel import find_cloudflared as _find_cloudflared

    return _find_cloudflared(base_dir=get_app_base_dir())


def extract_trycloudflare_url(log_text: str) -> str | None:
    """Verilen log metni içinden trycloudflare.com HTTPS bağlantısını regex ile yakalar."""
    if not log_text:
        return None
    match = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", log_text)
    return match.group(0) if match else None


def _watch_and_update_tunnel(
    proc: subprocess.Popen,
    log_path: str,
    port: int,
    timeout: float,
) -> str | None:
    """Arka planda tunnel.log dosyasını izler, URL yakalandığında sunucu QR kodunu günceller.

    Not: Geriye dönük uyumluluk ve mevcut testler için korunmuştur; main() tarafından
    çağrılmaz. Aktif tünel yönetimi FastAPI lifespan içindeki TunnelManager ile yapılır,
    bu nedenle TunnelManager ile çakışma üretmez.
    """
    deadline = time.monotonic() + timeout
    found_url: str | None = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        if os.path.isfile(log_path):
            try:
                with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                found_url = extract_trycloudflare_url(content)
                if found_url:
                    break
            except OSError:
                pass
        time.sleep(0.4)

    if not found_url:
        print("  * [Tunnel] Cloudflare Tunnel URL alınamadı veya zaman aşımına uğradı.")
        return None

    print(f"  * Cloudflare Tunnel (4.5G/5G) : {found_url}")
    os.environ["ZEROPRINT_PUBLIC_URL"] = found_url

    # Yerel sunucu dinlemeye başlayana kadar bekle
    if wait_for_server("127.0.0.1", port=port, timeout=15.0):
        try:
            req_data = json.dumps({"public_base_url": found_url}).encode("utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/kiosk/config",
                data=req_data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5.0):
                pass
            print(f"  * Kiosk QR kodu tünel adresi ile güncellendi: {found_url}")
        except Exception as exc:  # noqa: BLE001
            print(f"  * Kiosk QR tünel adresi güncellenemedi: {exc}")

    return found_url


def start_cloudflare_tunnel(
    port: int = PORT, timeout: float = 25.0
) -> subprocess.Popen | None:
    """Cloudflare Quick Tunnel sürecini arka planda başlatır ve QR koduna bağlar.

    Not: Geriye dönük uyumluluk ve mevcut testler için korunmuştur; main() tarafından
    çağrılmaz. Aktif tünel yaşam döngüsü FastAPI lifespan içindeki server.tunnel.TunnelManager
    tarafından yönetildiği için TunnelManager ile çift tünel çakışması oluşturmaz.
    """
    if os.environ.get("ZEROPRINT_PUBLIC_URL"):
        print("  * [Tunnel] ZEROPRINT_PUBLIC_URL tanımlı, otomatik tünel atlandı.")
        return None

    if any(arg.lower() == "--no-tunnel" for arg in sys.argv):
        print("  * [Tunnel] --no-tunnel bayrağı verildi, tünel başlatılmadı.")
        return None

    bin_path = find_cloudflared()
    if not bin_path:
        print(
            "  * [Tunnel] cloudflared bulunamadı. Yerel Wi-Fi modunda devam ediliyor."
        )
        return None

    base_dir = str(get_app_base_dir())
    tools_dir = os.path.join(base_dir, "tools")
    os.makedirs(tools_dir, exist_ok=True)
    log_path = os.path.join(tools_dir, "tunnel.log")

    try:
        with open(log_path, "w", encoding="utf-8") as f:
            f.truncate(0)
    except OSError:
        pass

    cmd = [
        bin_path,
        "tunnel",
        "--url",
        f"http://127.0.0.1:{port}",
        "--logfile",
        log_path,
    ]

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    try:
        proc = subprocess.Popen(cmd, creationflags=creationflags)
    except OSError as exc:
        print(f"  * [Tunnel] cloudflared başlatılamadı: {exc}")
        return None

    def _cleanup_proc() -> None:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except (OSError, subprocess.SubprocessError):
                with contextlib.suppress(OSError):
                    proc.kill()

    atexit.register(_cleanup_proc)

    watcher = threading.Thread(
        target=_watch_and_update_tunnel,
        args=(proc, log_path, port, timeout),
        daemon=True,
    )
    watcher.start()

    return proc


def launch_app_browser(url: str) -> None:
    """Edge veya Chrome --app modunda çerçevesiz masaüstü penceresi açar."""
    candidate_paths = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidate_paths:
        if path and os.path.isfile(path):
            try:
                subprocess.Popen([path, f"--app={url}", "--start-maximized"])
                return
            except OSError:
                pass
    webbrowser.open(url)


def run_server(
    ready_event: threading.Event | None = None,
    on_ready: Callable[[], None] | None = None,
) -> None:
    """Uvicorn ASGI sunucusunu başlatır."""
    import uvicorn

    if getattr(sys, "frozen", False):
        app_dir = get_app_base_dir()
        os.environ.setdefault(
            "ZEROPRINT_DB_PATH", str(app_dir / "data" / "zeroprint.db")
        )
        os.environ.setdefault(
            "ZEROPRINT_SNMP_CONFIG_PATH", str(app_dir / "data" / "snmp_config.json")
        )
        from server.main import app as fastapi_app

        app_target: Any = fastapi_app
    else:
        app_target = "server.app:app"

    config = uvicorn.Config(app_target, host=HOST, port=PORT, log_level="info")

    class _SignalingServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                if ready_event is not None:
                    ready_event.set()
                if on_ready is not None:
                    on_ready()

    server = _SignalingServer(config=config)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    if not server.started:
        sys.exit(3)


def main() -> None:
    args = {a.lower() for a in sys.argv[1:]}
    silent_mode = bool(args & {"--silent", "--background", "--minimized"})
    station_mode = "--station" in args
    target_url = STATION_URL if station_mode else KIOSK_URL
    window_title = (
        "ZeroPrint — Müşteri Belge İstasyonu"
        if station_mode
        else "ZeroPrint — Kiosk Paneli"
    )

    lan_ip = get_lan_ip()
    print("=" * 64)
    print("  ZeroPrint — Sıfır-İzli Fotokopici Kiosk Başlatıcısı")
    print("=" * 64)
    print(f"  * Ana Kasa Kiosk Ekranı   : {KIOSK_URL}")
    print(f"  * Müşteri Laptopu (2. PC) : http://{lan_ip}:{PORT}/station/")
    print(f"  * Mobil Yükleme (Wi-Fi)   : http://{lan_ip}:{PORT}/mobile/")
    print("=" * 64)

    # 1. Önce 50 ms TCP yoklaması ile portun açık olup olmadığını kontrol et;
    #    kapalıysa /api/health HTTP zaman aşımını atla. Açıksa ZeroPrint olduğunu doğrula.
    if is_port_in_use("127.0.0.1", PORT):
        if is_zeroprint_running("127.0.0.1", PORT):
            if not silent_mode:
                launch_app_browser(target_url)
            return
        conflict_msg = (
            f"[HATA] 127.0.0.1:{PORT} portu başka bir uygulama tarafından kullanılıyor "
            "(ZeroPrint /api/health doğrulanamadı). Tarayıcı açılmadı."
        )
        print(conflict_msg, file=sys.stderr)
        if not silent_mode and sys.platform == "win32":
            with contextlib.suppress(Exception):
                import ctypes

                ctypes.windll.user32.MessageBoxW(
                    0,
                    conflict_msg,
                    "ZeroPrint — Port Çakışması",
                    0x10,
                )
        sys.exit(1)

    # 2. Çoklu tıklama ve eşzamanlı başlatma yarışını Windows Named Mutex ile engelle
    mutex = SingleInstanceMutex()
    if not mutex.acquire():
        if is_port_in_use("127.0.0.1", PORT) and is_zeroprint_running(
            "127.0.0.1", PORT
        ):
            if not silent_mode:
                launch_app_browser(target_url)
            return
        if station_mode and wait_for_server("127.0.0.1", PORT, timeout=10.0):
            if is_zeroprint_running("127.0.0.1", PORT):
                launch_app_browser(target_url)
            return
        print(
            "[ZeroPrint] Başka bir başlatma örneği zaten çalışıyor; çoklu tıklama engellendi."
        )
        return

    try:
        # 3. Sessiz / Arka Plan modu (--silent / --background): sadece sunucuyu çalıştır
        if silent_mode:
            run_server()
            return

        # 4. PyWebView varsa native pencerede çalıştır
        try:
            import webview  # type: ignore

            ready_event = threading.Event()
            server_thread = threading.Thread(
                target=run_server,
                kwargs={"ready_event": ready_event},
                daemon=True,
            )
            server_thread.start()
            while server_thread.is_alive() and not ready_event.wait(timeout=0.05):
                pass
            if not ready_event.is_set():
                return
            webview.create_window(
                window_title,
                target_url,
                width=1280,
                height=820,
                min_size=(960, 640),
            )
            webview.start()
            return
        except ImportError:
            pass

        # 5. PyWebView yoksa tarayıcıyı sunucu hazır sinyaliyle --app modunda aç
        def _on_server_ready() -> None:
            threading.Thread(
                target=launch_app_browser,
                args=(target_url,),
                daemon=True,
            ).start()

        run_server(on_ready=_on_server_ready)
    finally:
        mutex.release()


if __name__ == "__main__":
    main()
