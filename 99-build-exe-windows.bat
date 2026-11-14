@echo off
setlocal enableextensions
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================================
echo   ZeroPrint - Tek Parca Calistirilabilir Paket (ZeroPrint.exe) Insa Araci
echo ============================================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv sanal ortami bulunamadi!
    echo Lutfen once 4-install-tools-windows.bat betigini calistirin.
    if not defined NO_PAUSE pause
    exit /b 1
)

echo [1/2] Paketleme on kosullari ve ZeroPrint.spec dogrulaniyor...
call ".venv\Scripts\python.exe" scripts\build_exe.py --verify
if %errorlevel% neq 0 (
    echo.
    echo [HATA] Paketleme dogrulamasi basarisiz oldu!
    if not defined NO_PAUSE pause
    exit /b %errorlevel%
)

echo.
echo [2/2] PyInstaller ile dist\ZeroPrint.exe uretiliyor...
call ".venv\Scripts\python.exe" scripts\build_exe.py %*
set "BUILD_EXIT=%errorlevel%"

if %BUILD_EXIT% equ 2 (
    echo.
    echo [BILGI] PyInstaller kurulu degil. Kurmak icin:
    echo         .venv\Scripts\python.exe -m pip install pyinstaller
    echo         Ardindan bu betigi tekrar calistirabilirsiniz.
    if not defined NO_PAUSE pause
    exit /b 2
)

if %BUILD_EXIT% neq 0 (
    echo.
    echo [HATA] ZeroPrint.exe olusturulurken hata meydana geldi (Kod: %BUILD_EXIT%).
    if not defined NO_PAUSE pause
    exit /b %BUILD_EXIT%
)

echo.
echo ============================================================================
echo   [BASARILI] dist\ZeroPrint.exe hazir!
echo   Not: Harici cloudflared tuneli kullaniyorsaniz tools\cloudflared.exe
echo   dosyasini ZeroPrint.exe'nin yanindaki tools\ klasorune kopyalayin.
echo ============================================================================
if not defined NO_PAUSE pause
exit /b 0
