<p align="center">
  <img src="client/assets/zeroprint-logo.svg" alt="ZeroPrint Logo" width="96" height="96" />
</p>

<h1 align="center">ZeroPrint</h1>

<p align="center">
  <strong>Sıfır-İzli (Zero-Trace) &amp; Geçici (Ephemeral) Fotokopi / Kiosk Baskı Yönetim Sistemi</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows&logoColor=white" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Security-AES--256--GCM%20%7C%20Zero--Trace-22C55E" alt="AES-256-GCM Zero-Trace" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg" alt="License: AGPL-3.0" /></a>
</p>

> **Kampüslerde, kırtasiyelerde ve fotokopicilerde USB virüslerine, WhatsApp Web açık unutulan oturumlarına ve kişisel veri sızıntılarına son!**

ZeroPrint; kullanıcıların belge yazdırmak için USB bellek takma, WhatsApp Web açma veya e-posta hesaplarına giriş yapma zorunluluğunu ortadan kaldıran, belgeleri fiziksel diske **tek bir bayt bile yazmadan** doğrudan RAM üzerinden Windows Spooler aracılığıyla yazdıran **sıfır-izli (zero-trace)** ve **geçici (ephemeral)** bir baskı yönetim sistemidir.

---

## 🎯 Vizyon ve Problem Tanımı

Fotokopicilerde ve üniversite kampüslerindeki yazdırma istasyonlarında yaşanan en büyük güvenlik ve gizlilik problemleri:

1. **USB Zararlı Yazılımları (Malware):** Ortak bilgisayarlara takılan USB flash belleklerin virüs kapması ve diğer bilgisayarlara yayılması.
2. **Hesap Güvenliği Açıkları:** WhatsApp Web, Telegram, Gmail vb. hesapların ortak makinelerde açık unutulması, oturumların kapatılmaması.
3. **Kişisel Veri Sızıntıları:** İndirilen PDF, kimlik fotokopisi, tapu ve özel belgelerin masaüstünde veya `Downloads` klasöründe kalıcı olarak depolanması, üçüncü şahıslar tarafından erişilebilir olması.

**ZeroPrint Çözümü:**
- Müşteri kırtasiye ekranındaki dinamik **QR kodu** telefon kamerasıyla okutur (yerel Wi-Fi ağı üzerinden otomatik LAN IP algılamasıyla veya **Cloudflare Quick Tunnel** ile 4.5G/5G üzerinden doğrudan bağlanır).
- Belge (**PDF, şifreli PDF, JPG/PNG, DOCX, PPTX, XLSX, TXT**) mobil tarayıcıdan veya müşteri istasyonundan yüklenir; görseller ve ofis belgeleri diske değmeden RAM içinde temiz A4 PDF'e dönüştürülür.
- Sunucu tarafında belge kuyrukta beklemede **AES-256-GCM şifreli** olarak (`EphemeralMemoryStore`) tutulur; **yalnızca baskı/işlem anında kısa süreliğine bellekte açılır ve hemen sıfırlanır**. Maksimum 180 saniye (TTL) sonunda veya işlem tamamlandığında tüm tamponlar (`bytearray` `0x00` zero-fill) imha edilir.
- **Sıfır-İndirme (Zero-Download Silent Print):** Dosya masaüstüne/diske kaydedilmeden doğrudan Windows GDI / Win32 Spooler API'sine gönderilir.

---

## ✨ Öne Çıkan Özellikler

### 🔒 Güvenlik & Sıfır-İz (Zero-Trace) Mimarisi
- **AES-256-GCM Şifreli RAM Kuyruğu & `0x00` İmha:** Her baskı işi için tek kullanımlık 256-bit anahtar ve 96-bit nonce üretilir. Yazdırma, iptal veya 180 saniyelik TTL bitiminde bellekteki tüm tamponlar `0x00` ile ezilir.
- **İstemci Taraflı Proof-of-Work (SHA-256) & Dinamik HMAC QR Token:** Ağdaki botların RAM'i doldurmasını (DoS) önlemek için telefon tarayıcısı yükleme öncesi ~50–150 ms süren kriptografik bir bulmaca çözer. QR kod token'ı her 45 saniyede bir yenilenir.
- **Sihirli Bayt & XXE/ZIP Bombası Koruması:** Yüklenen tüm dosyalar gerçek dosya imzasına göre doğrulanır; Office (OOXML) arşivleri diske açılmadan RAM'de taranarak makro, XXE ve ZIP bombası saldırılarına karşı düzleştirilmiş (flattened) PDF'e çevrilir.
- **Anonim Canlı Kuyruk Takibi (`status_tracker.py`):** Müşteriler dosya adı, IP veya belge içeriği saklanmadan yalnızca RAM'de tutulan anonim takip token'ı ile WebSocket/HTTP üzerinden *"Önünüzde X iş var / Yazdırılıyor / Hazır"* durumunu canlı izler.

### 📄 Belge İşleme & Akıllı Tarama
- **Geniş Format Desteği (Harici Araçsız, %100 RAM İçi):** `PDF`, `JPG/PNG`, `DOCX`, `PPTX`, `XLSX` ve `TXT` dosyaları LibreOffice/MS Office gerekmeden bellek içinde baskıya hazır PDF'e dönüştürülür.
- **Şifreli PDF Kilidi Açma:** Parola korumalı PDF'ler (e-Devlet, banka ekstreleri vb.) mobil/istasyon arayüzünde satır içi parola doğrulamasıyla yalnızca RAM içinde açılır ve parola anında bellekten temizlenir.
- **CamScanner Tarzı Belge Tarayıcı & 2'si 1 Arada Kimlik Modu:** Telefondan çekilen fotoğraflar RAM içinde kırpılabilir, döndürülebilir, S/B ikili eşikleme / gri ton / gelişmiş renk filtresinden geçirilebilir. **85.6 × 54 mm Kimlik Modu** ile ön ve arka yüz tek A4 sayfaya otomatik yerleştirilir.
- **Çoklu Dosya Paket (Bundle) Gönderimi:** Müşteriler birden fazla belgeyi tek sipariş numarası altında paket olarak gönderebilir.

### 🏪 Fotokopici & Kiosk Yönetimi
- **Ana Kasa Kiosk (`/kiosk/`) + İzole Müşteri İstasyonu (`/station/`):** Müşteri ekranında diğer müşterilerin belgeleri, kuyruk veya yazdırma butonları kesinlikle görünmez; 15 saniye sonra ekran otomatik sıfırlanır.
- **Canlı Kasa, Muhasebe & Gün Sonu Kapama:** S/B ve Renkli birim fiyatlandırma, iş bazlı tahmini tutar (`₺`), günlük/dönemlik ciro raporları, yazıcı bazlı dağılım, çoklu gün sonu kapama ve Excel uyumlu (UTF-8 BOM, `;` ayraçlı) CSV dışa aktarım.
- **Akıllı Yazıcı Yönlendirme (Autopilot) & VIP Kuyruk:** Renkli/Siyah-Beyaz ve iş yüküne göre otomatik yazıcı eşleştirme, acil işler için öncelikli kuyruk ve Web Audio API çift tonlu zil bildirimi.
- **Açık / Koyu / Sistem Teması & Daraltılabilir QR Paneli:** Masaüstü kiosk ve istasyon arayüzleri için tam tema desteği.

### 🖨️ Donanım & Ağ Entegrasyonu
- **Win32 GDI `DEVMODE` Donanım Kontrolü:** Mobil/kiosk üzerinden seçilen **Tek Yön / Arkalı-Önlü (Duplex)**, **Renkli / Siyah-Beyaz**, **Kopya Sayısı**, **Yatay/Dikey** ve **2-up** tercihleri doğrudan Windows yazıcı sürücüsünün `DEVMODE` (`dmDuplex`, `dmColor`, `dmCopies`) bayraklarına işlenir.
- **RFC 3805 SNMP Yazıcı Telemetrisi:** Harici bağımlılık olmadan (saf Python stdlib SNMPv2c/v1) ağ yazıcılarının gerçek zamanlı toner/kartuş ve kağıt çekmecesi seviyelerini izler; manuel sarf malzeme eşik uyarılarıyla birlikte çalışır.
- **Otomatik LAN IP & Cloudflare Quick Tunnel (4.5G/5G):** Aynı Wi-Fi ağına bağlı müşteriler için yerel IPv4 otomatik algılanır; Wi-Fi şifresi paylaşmak istemeyen işletmeler için tek tıkla Cloudflare Tunnel üzerinden HTTPS uzaktan erişim açılır.

---

## 🛡️ Gizlilik & Veri Saklama Özeti

| Veri Türü | Depolama Yeri | Yaşam Süresi |
| --- | --- | --- |
| Müşteri belgeleri (PDF, görsel, Office) | Yalnızca RAM (AES-256-GCM şifreli) | Baskı/iptal anında veya en geç 180 sn sonra `0x00` ile imha |
| Şifreli PDF parolaları | Yalnızca RAM (geçici) | PDF açıldığı anda bellekten silinir |
| Müşteri kuyruk takip durumu | Yalnızca RAM (anonim token) | Sipariş tamamlandıktan sonra otomatik temizlenir |
| Muhasebe / ciro kayıtları (`data/`) | Yerel SQLite | Yalnızca tarih, sayfa sayısı, renk/duplex, yazıcı adı ve tutar — **dosya adı veya içerik asla kaydedilmez** |

---

## 🏗️ Mimari Yapı

```text
ZeroPrint/
├── core/
│   ├── accounting.py          # SQLite muhasebe/ciro kayıtları, gün sonu kapama ve CSV dışa aktarım
│   ├── autopilot.py           # Akıllı otomatik yazıcı yönlendirme ve kuyruk dengeleyici
│   ├── image_scanner.py       # RAM içi CamScanner filtreleri, kırpma/döndürme ve 85.6×54mm kimlik 2'si 1 arada A4 modu
│   ├── memory_store.py        # AES-256-GCM şifreli RAM kuyruğu, paket (bundle) deposu, TTL bekçisi ve 0x00 imha motoru
│   ├── office_converter.py    # DOCX/PPTX/XLSX/TXT belgelerini harici araç olmadan RAM içinde PDF'e dönüştürücü
│   ├── pdf_engine.py          # RAM içi PDF/görsel doğrulama, şifreli PDF açma, A4 PDF dönüşümü, GDI/BMP rasterizasyon
│   ├── sanitizer.py           # Yüklenen dosya türleri için sihirli bayt doğrulama ve içerik temizleyici
│   ├── security.py            # HMAC-SHA256 dinamik QR Token ve SHA-256 Proof-of-Work (PoW) doğrulayıcı
│   ├── snmp_supplies.py       # Saf Python RFC 3805 Printer-MIB SNMPv1/v2c toner ve kağıt çekmecesi telemetrisi
│   ├── status_tracker.py      # Sıfır-izli anonim canlı müşteri kuyruk takip motoru
│   └── supplies.py            # Sarf malzeme (kağıt, toner) takip ve eşik uyarı modülü
├── spooler/
│   └── win_spooler.py         # Win32 GDI (CreateDC + DEVMODE Renk/Duplex/Kopya) ve RAW Spooler motoru
├── server/
│   ├── routers/               # Modüler FastAPI yönlendiricileri (common, jobs, kiosk, accounting, supplies)
│   ├── app.py                 # FastAPI uygulama kurulumu ve yaşam döngüsü yönetimi
│   ├── main.py                # PyInstaller/frozen uyumlu ASGI giriş noktası ve statik dosya bağlayıcısı
│   ├── routes.py              # API ve WebSocket rotalarının merkezi birleştiricisi
│   ├── state.py               # Paylaşılan uygulama durumu ve kuyruk/yazıcı yöneticisi
│   ├── tunnel.py              # Cloudflare Quick Tunnel yönetimi ve genel erişim adresi takibi
│   └── websocket.py           # Kiosk/istasyon/müşteri gerçek zamanlı WebSocket yayın yöneticisi
├── client/
│   ├── assets/                # ZeroPrint SVG logosu, PNG ve Windows .ico uygulama simgeleri
│   ├── kiosk/                 # Fotokopici Ana Kasa Kiosk Paneli (canlı kuyruk, muhasebe, SNMP, seri baskı)
│   ├── station/               # Müşteri / E-Devlet Laptopu İstasyonu (dev QR + sürükle-bırak gönderim)
│   └── mobile/                # Müşteri Mobil Yükleme Ekranı (PoW çözücü, belge tarama, kimlik modu, canlı takip)
├── scripts/
│   ├── build_exe.py           # PyInstaller (--onedir) paketleme ve ön koşul doğrulama betiği
│   └── hooks/pre-commit       # Commit öncesi Ruff + Pytest doğrulama kancası
├── tools/
│   ├── seed_mock_jobs.py      # Kiosk grafikleri için sentetik muhasebe verisi oluşturucu
│   └── virtual_hardware_audit.py  # 12 senaryolu sanal yazıcı / Windows Spooler saha denetim aracı
├── tests/                     # Pytest birim, güvenlik (pentest) ve uçtan uca entegrasyon testleri
├── kiosk_desktop.py           # Tek tıkla masaüstü uygulama başlatıcısı (Edge App Modu / Sessiz Mod / Tunnel)
├── ZeroPrint.spec             # PyInstaller --onedir (dist/ZeroPrint/ZeroPrint.exe) derleme tanımı
├── LICENSE                    # GNU Affero General Public License v3.0 (AGPL-3.0)
├── requirements.txt           # Python bağımlılık listesi
├── 1-configure-git-hooks-windows.bat  # Pre-commit Git hook kurulum betiği
├── 2-create-gitignore-windows.bat     # .gitignore oluşturma/güncelleme betiği
├── 4-install-tools-windows.bat        # Sanal ortam (.venv) ve bağımlılık kurulum betiği
├── 5-format-code-windows.bat          # Ruff ile kod formatlama ve lint betiği
├── 6-build-and-test-windows.bat       # Otomatik test koşucu betik
├── 8-run-app-windows.bat              # Yerel ağda (0.0.0.0:8000) sunucuyu başlatan betik
├── 8-run-tunnel-windows.bat           # Cloudflare Tunnel ile 4.5G/5G uzaktan erişim başlatıcısı
├── 9-open-site-windows.bat            # Kiosk ekranını tarayıcıda açan yardımcı betik
├── 10-install-autostart-windows.bat   # Tek tıkla Windows Başlangıç (Startup), Firewall ve Masaüstü kısayol kurucu
├── 11-clean-windows.bat               # Geçici derleme, önbellek ve çalışma kalıntılarını temizleme betiği
└── 99-build-exe-windows.bat           # dist/ZeroPrint/ZeroPrint.exe (--onedir) paket üretme betiği
```

---

## 🏪 Fotokopici & Kırtasiye Kurulum Rehberi (Ana Kasa + Müşteri E-Devlet Laptopu)

Fotokopicilerde ve kırtasiyelerde genellikle **2 bilgisayar** bulunur:
1. **1. Bilgisayar (Ana Kasa — Yazıcının Bağlı Olduğu PC):** Sadece fotokopici personelin gördüğü, gelen belgelerin sıra numarasıyla (`#A42`) ve tahmini ücretiyle (`₺`) listelendiği ekran (`/kiosk/`).
2. **2. Bilgisayar (Müşteri / E-Devlet Laptopu — Tezgah Üstü PC):** Müşterilerin E-Devlet'ten barkodlu belge indirdiği veya kendi telefonlarından QR okuttuğu ekran (`/station/`). **Bu ekranda diğer müşterilerin belgeleri, kuyruk listesi veya yazdırma/silme butonları kesinlikle görünmez!**

### Adım 1: Ana Kasa Bilgisayarında Tek Seferlik Kurulum
1. Proje klasöründeki **`4-install-tools-windows.bat`** dosyasına çift tıklayın (Python sanal ortamını ve bağımlılıkları kurar).
2. **`10-install-autostart-windows.bat`** dosyasına **Sağ Tık → Yönetici olarak çalıştır** deyin. Bu işlem:
   - Windows Güvenlik Duvarı'nda `8000` portunu yerel ağ (Wi-Fi/LAN) için açar.
   - Windows Başlangıç (`Startup`) klasörüne görünmez başlatıcı (`ZeroPrint-AutoStart.vbs`) ekler; bilgisayar her sabah açıldığında **siyah CMD penceresi bile çıkmadan** Kiosk ekranı otomatik açılır.
   - Masaüstüne **"ZeroPrint Kiosk (Ana Kasa)"** ve **"ZeroPrint Müşteri Ekranı (QR)"** kısayollarını bırakır.

### Adım 2: Müşteri / E-Devlet Laptopunda (2. Bilgisayar) Kurulum
- **2. bilgisayara hiçbir program veya Python kurmanıza gerek yoktur!**
- Ana Kasa Kiosk ekranının sol panelinde yazan **💻 Müşteri Laptopu (2. Ekran) Adresi**ni (ör. `http://192.168.1.45:8000/station/`) müşteri laptopunun web tarayıcısında açın ve `F11` ile tam ekran yapıp yer imlerine ekleyin:
  - **Sol Sütun (📱 Telefondan Gönder):** Müşteri telefon kamerasıyla dev QR kodu okutup WhatsApp açmadan belgesini gönderir.
  - **Sağ Sütun (💻 Bu Bilgisayardan / E-Devlet'ten Gönder):** Müşteri o laptopta E-Devlet'ten indirdiği PDF'i doğrudan kutuya sürükleyip bırakır, **#Sıra Numarasını** alır; ekran 15 saniye sonra bir sonraki müşteri için otomatik sıfırlanır.

### Adım 3 (Opsiyonel): 4.5G/5G Uzaktan Erişim (Cloudflare Quick Tunnel)
Müşterilerin işletme Wi-Fi ağına bağlanmasına gerek kalmadan kendi mobil internetlerinden QR okutup belge göndermesi için:
- **`8-run-tunnel-windows.bat`** betiğini çalıştırın (veya `tools/cloudflared.exe` mevcutsa Kiosk arayüzünden tüneli tek tıkla başlatın).
- Oluşan `https://*.trycloudflare.com` adresi otomatik olarak Kiosk QR koduna ve müşteri istasyonuna yansıtılır.

---

## 🚀 Geliştirici Kurulumu, Testler ve Paketleme

### Gereksinimler
- **İşletim Sistemi:** Windows 10 / 11 (Win32 Spooler & GDI baskı motoru için)
- **Python:** 3.10 veya üzeri

### 1. Hızlı Kurulum (Windows `.bat` Betikleri ile)
1. **`4-install-tools-windows.bat`** dosyasına çift tıklayarak `.venv` sanal ortamını ve tüm gerekli kütüphaneleri kurun.
2. **`8-run-app-windows.bat`** ile sunucuyu yerel ağda (`0.0.0.0:8000`) başlatın veya doğrudan masaüstü uygulama modunda açmak için:
   ```powershell
   .\.venv\Scripts\python.exe kiosk_desktop.py
   ```
   komutunu çalıştırın.

### 2. Manuel Kurulum (PowerShell)
```powershell
git clone https://github.com/arifoztr/ZeroPrint.git
cd ZeroPrint
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Testler ve Kod Kalitesi
```powershell
# Tüm birim, entegrasyon ve güvenlik testlerini çalıştır
.\.venv\Scripts\python.exe -m pytest -v

# Kod formatlama ve lint kontrolü (Ruff)
.\.venv\Scripts\ruff.exe check .
```
*(Alternatif olarak `6-build-and-test-windows.bat` ve `5-format-code-windows.bat` betiklerini kullanabilirsiniz.)*

### 4. Windows Dağıtım Paketi (`--onedir`) Derleme
PyInstaller ile hızlı açılan `--onedir` dağıtım paketi (`dist\ZeroPrint\ZeroPrint.exe`) üretmek için:
```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\99-build-exe-windows.bat
```
*(Eğer `tools\cloudflared.exe` mevcutsa derleme betiği onu otomatik olarak `dist\ZeroPrint\tools\cloudflared.exe` konumuna harici olarak kopyalar.)*

### 5. Erişim Adresleri
- **Ana Kasa Kiosk Ekranı (Fotokopici):** `http://127.0.0.1:8000/kiosk/`
- **Müşteri / E-Devlet Laptopu İstasyonu (2. PC):** `http://<YEREL_WIFI_IP>:8000/station/`
- **Mobil Yükleme Ekranı (Müşteri Telefonu):** `http://<YEREL_WIFI_IP>:8000/mobile/?t=<TOKEN>`
- **API Dokümantasyonu (Swagger):** `http://127.0.0.1:8000/docs`

---

## 📄 Lisans

Bu proje **GNU Affero General Public License v3.0 (AGPL-3.0)** ile lisanslanmıştır. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakabilirsiniz.
