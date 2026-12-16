@echo off
@setlocal enableextensions
@cd /d "%~dp0"

echo ====================================================
echo  ZeroPrint - .gitignore Olusturucu (Windows)
echo ====================================================

set "GITIGNORE=.gitignore"

if exist "%GITIGNORE%" (
    echo Mevcut %GITIGNORE% yedekleniyor: .gitignore.backup
    copy /Y "%GITIGNORE%" "%GITIGNORE%.backup" >nul
)

(
echo # Virtual Environment
echo .venv/
echo venv/
echo ENV/
echo env/
echo.
echo # Python cache ^& bytecode
echo __pycache__/
echo *.py[cod]
echo *$py.class
echo.
echo # Testing ^& Coverage
echo .pytest_cache/
echo .ruff_cache/
echo .coverage
echo htmlcov/
echo.
echo # ZeroPrint Gecici Baski Dosyalari
echo *.tmp
echo *.prn
echo /storage/temp/
echo /storage/jobs/
echo.
echo # Build ^& Distribution
echo dist/
echo build/
echo *.spec
echo !ZeroPrint.spec
echo *.egg-info/
echo.
echo # Environment ^& Secrets
echo .env
echo *.env.local
echo.
echo # Operating System Files
echo .DS_Store
echo Thumbs.db
echo desktop.ini
echo.
echo # IDE ^& Editors
echo .vscode/
echo .idea/
echo.
echo # Tools ^& Local Binaries
echo tools/*
echo !tools/*.py
echo *.exe
echo.
echo # Accounting SQLite Database ^& Backups
echo data/
echo *.db
echo *.db.bak
) > "%GITIGNORE%"

echo [OK] %GITIGNORE% basariyla olusturuldu/guncellendi.
echo.
if not defined NO_PAUSE pause
exit /b 0
