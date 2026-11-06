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
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

import uvicorn

HOST = "0.0.0.0"
PORT = 8000
KIOSK_URL = f"http://127.0.0.1:{PORT}/kiosk/"
STATION_URL = f"http://127.0.0.1:{PORT}/station/"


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


def is_port_in_use(host: str = "127.0.0.1", port: int = PORT) -> bool:
    """Belirtilen portun halihazırda dinlenip dinlenmediğini kontrol eder."""
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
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


def run_server() -> None:
    """Uvicorn ASGI sunucusunu başlatır."""
    uvicorn.run("server.app:app", host=HOST, port=PORT, log_level="info")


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

    # 1. Sunucu zaten arka planda çalışıyorsa çökmeden doğrudan pencereyi aç
    if is_port_in_use("127.0.0.1", PORT):
        if not silent_mode:
            launch_app_browser(target_url)
        return

    # 2. Sessiz / Arka Plan modu (--silent / --background): sadece sunucuyu çalıştır
    if silent_mode:
        run_server()
        return

    # 3. PyWebView varsa native pencerede çalıştır
    try:
        import webview  # type: ignore

        server_thread = threading.Thread(target=run_server, daemon=True)
        server_thread.start()
        wait_for_server()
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

    # 4. PyWebView yoksa tarayıcıyı --app modunda aç ve sunucuyu ana thread'de tut
    def _open_when_ready() -> None:
        if wait_for_server():
            launch_app_browser(target_url)

    threading.Thread(target=_open_when_ready, daemon=True).start()
    run_server()


if __name__ == "__main__":
    main()
