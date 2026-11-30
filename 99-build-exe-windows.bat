@echo off
setlocal enableextensions
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================================
echo   ZeroPrint - --onedir Paket (dist\ZeroPrint\ZeroPrint.exe) Insa Araci
echo ============================================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv sanal ortami bulunamadi!
    echo Lutfen once 4-install-tools-windows.bat betigini calistirin.
    if "%NO_PAUSE%"=="" pause
    exit /b 1
)

echo [1/2] Paketleme on kosullari ve ZeroPrint.spec dogrulaniyor...
call ".venv\Scripts\python.exe" scripts\build_exe.py --verify
if %errorlevel% neq 0 (
    echo.
    echo [HATA] Paketleme dogrulamasi basarisiz oldu!
    if "%NO_PAUSE%"=="" pause
    exit /b %errorlevel%
)

echo.
echo [2/2] PyInstaller (--onedir) ile dist\ZeroPrint\ZeroPrint.exe uretiliyor...
call ".venv\Scripts\python.exe" scripts\build_exe.py %*
set "BUILD_EXIT=%errorlevel%"

if %BUILD_EXIT% equ 2 (
    echo.
    echo [BILGI] PyInstaller kurulu degil. Kurmak icin:
    echo         .venv\Scripts\python.exe -m pip install pyinstaller
    echo         Ardindan bu betigi tekrar calistirabilirsiniz.
    if "%NO_PAUSE%"=="" pause
    exit /b 2
)

if %BUILD_EXIT% neq 0 (
    echo.
    echo [HATA] ZeroPrint --onedir paketi olusturulurken hata meydana geldi (Kod: %BUILD_EXIT%).
    if "%NO_PAUSE%"=="" pause
    exit /b %BUILD_EXIT%
)

echo.
echo ============================================================================
echo   [BASARILI] dist\ZeroPrint\ZeroPrint.exe hazir!
echo   Not: tools\cloudflared.exe mevcutsa otomatik olarak
echo   dist\ZeroPrint\tools\cloudflared.exe konumuna harici olarak kopyalanir.
echo ============================================================================
if "%NO_PAUSE%"=="" pause
exit /b 0
