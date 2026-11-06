@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

echo ============================================================================
echo   ZeroPrint — Tek Tikla Windows Baslangic ve Masaustu Kisayol Kurulumu
echo ============================================================================
echo.

set "PROJECT_DIR=%~dp0"
if "%PROJECT_DIR:~-1%"=="\" set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"

set "PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe"
set "PYTHONW_EXE=%PROJECT_DIR%\.venv\Scripts\pythonw.exe"

if not exist "%PYTHON_EXE%" (
    echo [UYARI] Sanal ortam (.venv) bulunamadi! Once 4-install-tools-windows.bat calistiriliyor...
    call "%PROJECT_DIR%\4-install-tools-windows.bat"
)

echo [1/3] Windows Guvenlik Duvari (Firewall) 8000 Portu Izni Ekleniyor...
netsh advfirewall firewall delete rule name="ZeroPrint LAN Server (TCP 8000)" >nul 2>&1
netsh advfirewall firewall add rule name="ZeroPrint LAN Server (TCP 8000)" dir=in action=allow protocol=TCP localport=8000 profile=any >nul 2>&1
if %errorlevel% equ 0 (
    echo       [OK] Guvenlik duvari kurali basariyla eklendi.
) else (
    echo       [BILGI] Guvenlik duvari kurali icin Yonetici izni gerekebilir ^(Sag tik -> Yonetici olarak calistir^).
)

echo.
echo [2/3] Windows Baslangic ^(Startup^) Arka Plan Baslaticisi Olusturuluyor...
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "VBS_FILE=%STARTUP_DIR%\ZeroPrint-AutoStart.vbs"

(
    echo Set WshShell = CreateObject^("WScript.Shell"^)
    echo WshShell.CurrentDirectory = "%PROJECT_DIR%"
    echo WshShell.Run """%PYTHON_EXE%"" ""%PROJECT_DIR%\kiosk_desktop.py""", 0, False
) > "%VBS_FILE%"

if exist "%VBS_FILE%" (
    echo       [OK] "%VBS_FILE%" olusturuldu.
    echo            Bilgisayar acildiginda siyah CMD penceresi cikmadan ZeroPrint otomatik baslayacak!
) else (
    echo       [HATA] Startup VBS dosyasi olusturulamadi!
)

echo.
echo [3/3] Masaustu Kisayollari Olusturuluyor...
set "STATION_VBS_FILE=%PROJECT_DIR%\launch-station-silent.vbs"
(
    echo Set WshShell = CreateObject^("WScript.Shell"^)
    echo WshShell.CurrentDirectory = "%PROJECT_DIR%"
    echo WshShell.Run """%PYTHON_EXE%"" ""%PROJECT_DIR%\kiosk_desktop.py"" --station", 0, False
) > "%STATION_VBS_FILE%"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$desktop = [Environment]::GetFolderPath('Desktop');" ^
    "$wsh = New-Object -ComObject WScript.Shell;" ^
    "$s1 = $wsh.CreateShortcut((Join-Path $desktop 'ZeroPrint Kiosk (Ana Kasa).lnk'));" ^
    "$s1.TargetPath = 'wscript.exe';" ^
    "$s1.Arguments = '//B ""%VBS_FILE%""';" ^
    "$s1.WorkingDirectory = '%PROJECT_DIR%';" ^
    "$s1.IconLocation = 'shell32.dll,16';" ^
    "$s1.Description = 'ZeroPrint Ana Kasa Kiosk Ekranini Acar';" ^
    "$s1.Save();" ^
    "$s2 = $wsh.CreateShortcut((Join-Path $desktop 'ZeroPrint Musteri Ekrani (QR).lnk'));" ^
    "$s2.TargetPath = 'wscript.exe';" ^
    "$s2.Arguments = '//B ""%STATION_VBS_FILE%""';" ^
    "$s2.WorkingDirectory = '%PROJECT_DIR%';" ^
    "$s2.IconLocation = 'shell32.dll,13';" ^
    "$s2.Description = 'ZeroPrint Musteri / E-Devlet Belge Gonderim Istasyonu Ekranini Acar';" ^
    "$s2.Save();"

echo       [OK] Masaustune "ZeroPrint Kiosk (Ana Kasa)" ve "ZeroPrint Musteri Ekrani (QR)" kisayollari eklendi.
echo.
echo ============================================================================
echo   KURULUM TAMAMLANDI!
echo   * Ana Kasa bilgisayari her acildiginda ZeroPrint otomatik baslar.
echo   * 2. Bilgisayarda ^(Musteri / E-Devlet Laptopu^) Kiosk ekraninda yazan
echo     "http://192.168.x.x:8000/station/" adresini tarayicida acip yer imlerine ekleyin!
echo ============================================================================
pause
