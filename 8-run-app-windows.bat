@echo off
@setlocal enableextensions
@cd /d "%~dp0"

echo ====================================================
echo  ZeroPrint - Sunucu Baslatiliyor (Uvicorn / FastAPI)
echo ====================================================

if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv sanal ortami bulunamadi!
    echo Lutfen once 4-install-tools-windows.bat calistirarak ortami kurun.
    pause
    exit /b 1
)

echo.
echo Adresler:
echo  * Kiosk Ekrani : http://127.0.0.1:8000/kiosk/
echo  * Mobil Ekrani : http://127.0.0.1:8000/mobile/ (QR kod ile yerel Wi-Fi IP'si kullanilir)
echo  * API Belgeleri: http://127.0.0.1:8000/docs
echo  * WebSocket    : ws://127.0.0.1:8000/ws/kiosk
echo.
echo Sunucu yerel agda (0.0.0.0:8000) calisiyor (Durdurmak icin Ctrl+C)...
echo ----------------------------------------------------

rem Not: TunnelManager lifespan icinde cloudflared.exe baslattigi icin --reload parent/child sureclerinde cift tunel/zombi riski uretir.
rem Gelistirme icin gerekirse --reload manuel eklenebilir (ZEROPRINT_NO_TUNNEL=1 ile).
call .venv\Scripts\python.exe -m uvicorn server.app:app --host 0.0.0.0 --port 8000

if not defined NO_PAUSE pause
exit /b 0
