@echo off
@setlocal enableextensions
@cd /d "%~dp0"
set "EXIT_CODE=0"

echo ====================================================
echo  ZeroPrint - Kod Formatlama ve Linting (Ruff)
echo ====================================================

if not exist ".venv\Scripts\ruff.exe" (
    echo [HATA] .venv icinde ruff bulunamadi. Once 4-install-tools-windows.bat calistirin.
    set "EXIT_CODE=1"
    goto end
)

echo [1/2] Kodlar Ruff ile formatlaniyor...
call .venv\Scripts\ruff.exe format .
if errorlevel 1 (
    echo [UYARI] Kod formatlamada bazi sorunlar tespit edildi.
    set "EXIT_CODE=1"
) else (
    echo [OK] Kod formati tamamlandi.
)

echo.
echo [2/2] Ruff linter ile stil ve import kurallari duzeltiliyor...
call .venv\Scripts\ruff.exe check --fix .
if errorlevel 1 (
    echo [UYARI] Cozulemeyen bazi lint uyarilari olabilir.
    set "EXIT_CODE=1"
) else (
    echo [OK] Lint kontrolleri tamamlandi.
)

:end
echo.
if not defined NO_PAUSE pause
exit /b %EXIT_CODE%
