@echo off
setlocal
chcp 65001 >nul

echo ============================================================================
echo   ZeroPrint - Tek Tikla Windows Baslangic ve Masaustu Kisayol Kurulumu
echo ============================================================================
echo.

set "PROJECT_DIR=%~dp0"
if "%PROJECT_DIR:~-1%"=="\" set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"

set "PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe"
set "PYTHONW_EXE=%PROJECT_DIR%\.venv\Scripts\pythonw.exe"

if not exist "%PYTHONW_EXE%" (
    echo [UYARI] Sanal ortam veya pythonw.exe bulunamadi.
    if exist "%PROJECT_DIR%\4-install-tools-windows.bat" (
        echo [BILGI] 4-install-tools-windows.bat calistiriliyor...
        call "%PROJECT_DIR%\4-install-tools-windows.bat"
    )
)

echo [1/2] Windows Guvenlik Duvari (Firewall) 8000 Portu Izni Ekleniyor...
netsh advfirewall firewall delete rule name="ZeroPrint LAN Server (TCP 8000)" >nul 2>&1
netsh advfirewall firewall add rule name="ZeroPrint LAN Server (TCP 8000)" dir=in action=allow protocol=TCP localport=8000 profile=any >nul 2>&1
if %errorlevel% equ 0 (
    echo       [OK] Guvenlik duvari kurali basariyla eklendi.
) else (
    echo       [BILGI] Guvenlik duvari kurali icin Yonetici izni gerekebilir.
)

echo.
echo [2/2] PowerShell ile Unicode (.lnk) Kisayollari Olusturuluyor...
set "ZP_INSTALL_DIR=%PROJECT_DIR%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ProjectDir = $env:ZP_INSTALL_DIR;" ^
    "$pythonw = Join-Path $ProjectDir '.venv\Scripts\pythonw.exe';" ^
    "if (-not (Test-Path -LiteralPath $pythonw)) { Write-Error 'pythonw.exe bulunamadi: ' + $pythonw; exit 1 };" ^
    "$desktop = [System.Environment]::GetFolderPath([System.Environment+SpecialFolder]::Desktop);" ^
    "$startup = [System.Environment]::GetFolderPath([System.Environment+SpecialFolder]::Startup);" ^
    "$wsh = New-Object -ComObject WScript.Shell;" ^
    "$scStartup = $wsh.CreateShortcut((Join-Path $startup 'ZeroPrint-AutoStart.lnk'));" ^
    "$scStartup.TargetPath = $pythonw;" ^
    "$scStartup.Arguments = 'kiosk_desktop.py --silent';" ^
    "$scStartup.WorkingDirectory = $ProjectDir;" ^
    "$scStartup.Description = 'ZeroPrint Ephemeral Kiosk Server AutoStart';" ^
    "$scStartup.Save();" ^
    "Write-Host '      [OK] Baslangic kisayolu olusturuldu: ZeroPrint-AutoStart.lnk';" ^
    "$scKiosk = $wsh.CreateShortcut((Join-Path $desktop 'ZeroPrint Kiosk (Ana Kasa).lnk'));" ^
    "$scKiosk.TargetPath = $pythonw;" ^
    "$scKiosk.Arguments = 'kiosk_desktop.py';" ^
    "$scKiosk.WorkingDirectory = $ProjectDir;" ^
    "$zpIco = Join-Path $ProjectDir 'client\assets\zeroprint.ico';" ^
    "$scKiosk.IconLocation = if (Test-Path -LiteralPath $zpIco) { $zpIco } else { 'shell32.dll,16' };" ^
    "$scKiosk.Description = 'ZeroPrint Ana Kasa Kiosk Ekranini Acar';" ^
    "$scKiosk.Save();" ^
    "Write-Host '      [OK] Masaustu Kiosk kisayolu olusturuldu: ZeroPrint Kiosk (Ana Kasa).lnk';" ^
    "$scStation = $wsh.CreateShortcut((Join-Path $desktop 'ZeroPrint Musteri Ekrani (QR).lnk'));" ^
    "$scStation.TargetPath = $pythonw;" ^
    "$scStation.Arguments = 'kiosk_desktop.py --station';" ^
    "$scStation.WorkingDirectory = $ProjectDir;" ^
    "$scStation.IconLocation = if (Test-Path -LiteralPath $zpIco) { $zpIco } else { 'shell32.dll,13' };" ^
    "$scStation.Description = 'ZeroPrint Musteri / E-Devlet Belge Gonderim Istasyonu Ekranini Acar';" ^
    "$scStation.Save();" ^
    "Write-Host '      [OK] Masaustu Musteri Istasyonu kisayolu olusturuldu: ZeroPrint Musteri Ekrani (QR).lnk';" ^
    "$oldVbsStartup = Join-Path $startup 'ZeroPrint-AutoStart.vbs';" ^
    "if (Test-Path -LiteralPath $oldVbsStartup) { Remove-Item -LiteralPath $oldVbsStartup -Force -ErrorAction SilentlyContinue; Write-Host '      [TEMIZLIK] Eski ZeroPrint-AutoStart.vbs kaldirildi.' };" ^
    "$oldVbsStation = Join-Path $ProjectDir 'launch-station-silent.vbs';" ^
    "if (Test-Path -LiteralPath $oldVbsStation) { Remove-Item -LiteralPath $oldVbsStation -Force -ErrorAction SilentlyContinue; Write-Host '      [TEMIZLIK] Eski launch-station-silent.vbs kaldirildi.' };"

if %errorlevel% neq 0 (
    echo       [HATA] Kisayollar olusturulurken bir hata meydana geldi.
) else (
    echo.
    echo ============================================================================
    echo   KURULUM BASARIYLA TAMAMLANDI.
    echo   * Bilgisayar her acildiginda ZeroPrint arka planda siyah CMD penceresi
    echo     olmadan pythonw.exe ile otomatik baslayacak.
    echo   * Masaustunde "ZeroPrint Kiosk (Ana Kasa)" ve
    echo     "ZeroPrint Musteri Ekrani (QR)" kisayollari hazir.
    echo ============================================================================
)

echo.
pause
