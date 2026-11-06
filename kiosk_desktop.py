"""
ZeroPrint — Tek Tıkla Masaüstü Kiosk Başlatıcısı (kiosk_desktop.py)

Bu betik fotokopiciler ve kırtasiyeler için ZeroPrint sunucusunu arka planda
yerel ağa (0.0.0.0:8000) açar ve Kiosk kontrol panelini bağımsız bir masaüstü
uygulama penceresi olarak başlatır:
1. Eğer sistemde `pywebview` kuruluysa doğrudan native masaüstü penceresi açar.
2. Kurulu değilse Windows Microsoft Edge / Google Chrome `--app` (Uygulama Modu)
   veya varsayılan web tarayıcısı üzerinden Kiosk ekranını otomatik başlatır.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
import webbrowser

import uvicorn

HOST = "0.0.0.0"
PORT = 8000
KIOSK_URL = f"http://127.0.0.1:{PORT}/kiosk/"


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


def wait_for_server(
    host: str = "127.0.0.1", port: int = PORT, timeout: float = 10.0
) -> bool:
    """Sunucu portu dinlemeye başlayana kadar bekler."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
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
    lan_ip = get_lan_ip()
    print("=" * 60)
    print("  ZeroPrint — Sıfır-İzli Fotokopici Kiosk Başlatıcısı")
    print("=" * 60)
    print(f"  * Kiosk Ekranı (Yerel) : {KIOSK_URL}")
    print(f"  * Mobil Yükleme (Wi-Fi): http://{lan_ip}:{PORT}/mobile/")
    print("=" * 60)

    # PyWebView varsa native pencerede çalıştır
    try:
        import webview  # type: ignore

        server_thread = threading.Thread(target=run_server, daemon=True)
        server_thread.start()
        wait_for_server()
        webview.create_window(
            "ZeroPrint — Kiosk Paneli",
            KIOSK_URL,
            width=1280,
            height=820,
            min_size=(960, 640),
        )
        webview.start()
        return
    except ImportError:
        pass

    # PyWebView yoksa tarayıcıyı --app modunda aç ve sunucuyu ana thread'de tut
    def _open_when_ready() -> None:
        if wait_for_server():
            launch_app_browser(KIOSK_URL)

    threading.Thread(target=_open_when_ready, daemon=True).start()
    run_server()


if __name__ == "__main__":
    main()
