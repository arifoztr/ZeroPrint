@echo off
@setlocal enableextensions
@cd /d "%~dp0"

echo ====================================================
echo  ZeroPrint - Gecici Dosyalari Temizleme (Windows)
echo ====================================================

echo [1/3] Python onbellekleri (__pycache__, *.pyc, *.pyo) temizleniyor...
for /d /r . %%d in (__pycache__) do @if exist "%%d" rd /s /q "%%d" 2>nul
del /s /q /f *.pyc *.pyo 2>nul

echo [2/3] Test onbellekleri (.pytest_cache, .coverage, htmlcov) temizleniyor...
if exist ".pytest_cache" rd /s /q ".pytest_cache" 2>nul
if exist ".coverage" del /f /q ".coverage" 2>nul
if exist "htmlcov" rd /s /q "htmlcov" 2>nul

echo [3/3] Gecici dosyalar ve bilinen calisma loglari temizleniyor...
if exist "tools\tunnel.log" del /f /q "tools\tunnel.log" 2>nul
if exist "tools\tunnel-manual.log" del /f /q "tools\tunnel-manual.log" 2>nul
if exist "tools\kiosk_startup.log" del /f /q "tools\kiosk_startup.log" 2>nul
del /q /f *.tmp *.prn 2>nul
if exist "dist" rd /s /q "dist" 2>nul
if exist "build" rd /s /q "build" 2>nul

echo.
echo ====================================================
echo  [OK] Temizlik islemi basariyla tamamlandi!
echo ====================================================

if not defined NO_PAUSE pause
exit /b 0
