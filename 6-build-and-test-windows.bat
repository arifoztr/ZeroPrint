@echo off
@setlocal enableextensions
@cd /d "%~dp0"
set "EXIT_CODE=0"

echo ====================================================
echo  ZeroPrint - Test Kosumu (Pytest)
echo ====================================================

if not exist ".venv\Scripts\pytest.exe" (
    echo [HATA] .venv icinde pytest bulunamadi. Once 4-install-tools-windows.bat calistirin.
    set "EXIT_CODE=1"
    goto end
)

echo Testler calistiriliyor...
echo.
call .venv\Scripts\pytest.exe tests/ -v --color=yes
if errorlevel 1 (
    echo.
    echo ====================================================
    echo  [HATA] Bazi testler basarisiz oldu!
    echo ====================================================
    set "EXIT_CODE=1"
    goto end
)

echo.
echo ====================================================
echo  [BASARILI] Tum birim ve entegrasyon testleri gecti!
echo ====================================================

:end
echo.
if not defined NO_PAUSE pause
exit /b %EXIT_CODE%
