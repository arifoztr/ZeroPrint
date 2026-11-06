@echo off
@setlocal enableextensions
@cd /d "%~dp0"

echo ====================================================
echo  ZeroPrint - Git Hook Yapilandirmasi (Windows)
echo ====================================================

set "HOOKS_DIR=.git\hooks"
if not exist "%HOOKS_DIR%" (
    echo [HATA] .git\hooks klasoru bulunamadi. Lutfen git deposu kokunde calistirin.
    goto end
)

if not exist "scripts\hooks\pre-commit" (
    echo [HATA] scripts\hooks\pre-commit dosyasi bulunamadi.
    goto end
)

if exist "%HOOKS_DIR%\pre-commit" (
    echo Mevcut pre-commit hook'u yedekleniyor: pre-commit.backup
    copy /Y "%HOOKS_DIR%\pre-commit" "%HOOKS_DIR%\pre-commit.backup" >nul
)

copy /Y "scripts\hooks\pre-commit" "%HOOKS_DIR%\pre-commit" >nul
echo [OK] Pre-commit hook basariyla kuruldu!
echo Commit oncesinde otomatik olarak kod formati ve pytest calisacaktir.

:end
echo.
if not defined NO_PAUSE pause
exit /b 0
