@echo off
@setlocal enableextensions
@cd /d "%~dp0"

echo ====================================================
echo  ZeroPrint - Cloudflare Quick Tunnel Baslatici
echo ====================================================

if not exist "tools\cloudflared.exe" (
    echo [HATA] tools\cloudflared.exe bulunamadi!
    echo Lutfen once cloudflared.exe'yi tools\ klasorune ekleyin.
    pause
    exit /b 1
)

set "ACTIVE_TUNNEL_URL="
for /f "usebackq delims=" %%u in (`powershell -NoProfile -Command "try { $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/kiosk/tunnel' -TimeoutSec 2 -ErrorAction Stop; if ($r.public_base_url) { $r.public_base_url } } catch {}"`) do set "ACTIVE_TUNNEL_URL=%%u"

if defined ACTIVE_TUNNEL_URL (
    echo [UYARI] ZeroPrint sunucusu halihazirda otomatik bir Cloudflare Tuneli yonetiyor:
    echo         %ACTIVE_TUNNEL_URL%
    echo         Cakismayi onlemek icin ikinci bir cloudflared.exe baslatilmadi.
    if not defined NO_PAUSE pause
    exit /b 0
)

tasklist /FI "IMAGENAME eq cloudflared.exe" 2>nul | find /I "cloudflared.exe" >nul
if %errorlevel% equ 0 (
    echo [UYARI] Sistemde zaten calisan bir cloudflared.exe sureci tespit edildi.
    echo         TunnelManager ile cakismayi ve log bozulmasini onlemek icin
    echo         ikinci bir tunel baslatilmadi.
    if not defined NO_PAUSE pause
    exit /b 0
)

echo [*] Cloudflare Hizli Tuneli baslatiliyor (manuel log: tools\tunnel-manual.log)...
if exist "tools\tunnel-manual.log" del "tools\tunnel-manual.log" >nul 2>&1

start "" /b tools\cloudflared.exe tunnel --url http://127.0.0.1:8000 --logfile tools\tunnel-manual.log

echo [*] Tunel URL'i bekleniyor (trycloudflare.com)...
set "TUNNEL_URL="
for /l %%i in (1,1,20) do (
    timeout /t 1 /nobreak >nul
    for /f "tokens=*" %%a in ('powershell -NoProfile -Command "(Get-Content tools\tunnel-manual.log -ErrorAction SilentlyContinue | Select-String -Pattern 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' | Select-Object -First 1).Matches.Value"') do (
        set "TUNNEL_URL=%%a"
    )
    if defined TUNNEL_URL goto :url_found
)

echo [UYARI] Tunel URL'i alinamadi. tools\tunnel-manual.log dosyasini kontrol edin.
pause
exit /b 1

:url_found
echo.
echo ====================================================
echo  Tunel Basariyla Olusturuldu!
echo  Public URL: %TUNNEL_URL%
echo ====================================================
echo.
echo [*] ZeroPrint sunucusuna tanitiliyor...
powershell -NoProfile -Command "try { Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/kiosk/config' -Method Post -ContentType 'application/json' -Body (@{public_base_url='%TUNNEL_URL%'} | ConvertTo-Json) -ErrorAction Stop; Write-Host '[OK] QR kodlari dis ag adresine guncellendi.' -ForegroundColor Green } catch { Write-Host '[INFO] ZeroPrint sunucusu henuz calismiyor olabilir. Sunucu acildiginda adresi otomatik kullanabilir.' -ForegroundColor Yellow }"

echo.
echo Tunel arka planda aktif kalacaktir.
echo Bu pencereyi kapatirsaniz tunel durur.
echo ----------------------------------------------------
pause
