@echo off
@setlocal enableextensions
@cd /d "%~dp0"
set "EXIT_CODE=0"

echo ====================================================
echo  ZeroPrint - Bagimlilik ve Arac Kurulumu (Windows)
echo ====================================================

rem Python calistiricisini tespit et (py -3 veya python)
set "PY_CMD="
py -3 --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py -3"
) else (
    python --version >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=python"
    )
)

if "%PY_CMD%"=="" (
    echo [HATA] Python bulunamadi! Lutfen Python 3.10+ yukleyin ve PATH'e ekleyin.
    set "EXIT_CODE=1"
    goto end
)

echo [1/3] Python kontrol edildi:
%PY_CMD% --version

rem Sanal ortam (.venv) kontrolü ve oluşturulması
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo [2/3] .venv sanal ortami olusturuluyor...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [HATA] Sanal ortam olusturulamadi!
        set "EXIT_CODE=1"
        goto end
    )
    echo [OK] .venv basariyla olusturuldu.
) else (
    echo.
    echo [2/3] Mevcut .venv sanal ortami tespit edildi.
)

rem Pip ve bagimliliklarin kurulumu
echo.
echo [3/3] Bagimliliklar requirements.txt dosyasindan kuruluyor...
call .venv\Scripts\python.exe -m pip install --upgrade pip
call .venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [HATA] Bagimlilik kurulumunda hata olustu!
    set "EXIT_CODE=1"
    goto end
)

echo.
echo ====================================================
echo  [BASARILI] Tum araclar ve paketler kullanima hazir!
echo ====================================================

:end
echo.
if not defined NO_PAUSE pause
exit /b %EXIT_CODE%
