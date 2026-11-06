@echo off
@setlocal enableextensions
@cd /d "%~dp0"

echo ====================================================
echo  ZeroPrint - Kiosk Arayuzu Aciliyor
echo ====================================================

echo Kiosk ekrani ve API dokumantasyonu tarayicida aciliyor...
start http://127.0.0.1:8000/kiosk/
start http://127.0.0.1:8000/docs

timeout /t 2 >nul
exit /b 0
