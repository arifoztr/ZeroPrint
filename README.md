# ZeroPrint — Sıfır-İzli (Zero-Trace) Ephemeral Baskı Sistemi

> **Kampüslerde, kırtasiyelerde ve fotokopicilerde USB virüslerine, WhatsApp Web açık unutulan oturumlarına ve kişisel veri sızıntılarına son!**

ZeroPrint; kullanıcıların belge yazdırmak için USB bellek takma, WhatsApp Web açma veya e-posta hesaplarına giriş yapma zorunluluğunu ortadan kaldıran, dosyaları fiziksel diske **tek bir bayt bile yazmadan** doğrudan RAM üzerinden Windows Spooler aracılığıyla yazdıran **sıfır-izli (zero-trace)** ve **geçici (ephemeral)** bir baskı yönetim sistemidir.

---

## 🎯 Vizyon ve Problem Tanımı

Fotokopicilerde ve üniversite kampüslerindeki yazdırma istasyonlarında yaşanan en büyük güvenlik ve gizlilik problemleri:
1. **USB Zararlı Yazılımları (Malware):** Ortak bilgisayarlara takılan USB flash belleklerin virüs kapması ve diğer bilgisayarlara yayılması.
2. **Hesap Güvenliği Açıkları:** WhatsApp Web, Telegram, Gmail vb. hesapların ortak makinelerde açık unutulması, oturumların kapatılmaması.
3. **Kişisel Veri Sızıntıları:** İndirilen PDF, kimlik fotokopisi, tapu ve özel belgelerin masaüstünde veya `Downloads` klasöründe kalıcı olarak depolanması, üçüncü şahıslar tarafından erişilebilir olması.

**ZeroPrint Çözümü:**
- Müşteri kırtasiye ekranındaki dinamik **QR kodu** telefon kamerasıyla okutur (aynı Wi-Fi ağı üzerinden otomatik LAN IP algılaması ile doğrudan bağlanır).
- Belge (PDF, PNG veya JPG) doğrudan mobil tarayıcıdan yüklenir; görseller RAM içinde otomatik olarak A4 PDF sayfasına dönüştürülür.
- Sunucu tarafında dosya yalnızca **RAM'de AES-256-GCM ile şifrelenmiş olarak (`EphemeralMemoryStore`)** tutulur; maksimum 180 saniye (TTL) sonunda veya basıldığı anda kriptografik olarak sıfırlanarak (`bytearray` zero-fill) imha edilir.
- **Sıfır-İndirme (Zero-Download Silent Print):** Dosya masaüstüne/diske kaydedilmeden doğrudan Windows GDI / Win32 Spooler API'sine gönderilir.

---

## ✨ Öne Çıkan Fotokopici & Güvenlik Özellikleri

- **🔒 AES-256-GCM Şifreli RAM Kuyruğu & 0x00 İmha:** Belgeler RAM'de dahi açık (plaintext) durmaz; her iş için tek kullanımlık 256-bit anahtar ve 96-bit nonce üretilir. Yazdırma veya iptal sonrası `bytearray` içeriği `0x00` ile ezilir.
- **🛡️ İstemci Taraflı Proof-of-Work (SHA-256) & Dinamik HMAC QR Token:** Ağdaki botların RAM'i doldurmasını (DoS) önlemek için telefon tarayıcısı yükleme öncesi ~50-150ms süren kriptografik bir bulmaca çözer. QR kod her 45 saniyede bir yenilenir.
- **🖼️ Görselden (JPG/PNG) A4 PDF'e RAM İçi Dönüşüm:** Telefondan çekilen kimlik, fiş veya ders notu fotoğrafları diske değmeden PyMuPDF ile A4 PDF sayfasına dönüştürülür.
- **📄 Arkalı-Önlü (Duplex) ve Renkli/Siyah-Beyaz Donanım Kontrolü:** Mobil arayüzden seçilen **Tek Yön / Arkalı-Önlü (Çift Yön)** ve **Renkli / Siyah-Beyaz** tercihleri doğrudan Windows yazıcı sürücüsünün `DEVMODE` (`dmDuplex`, `dmColor`, `dmCopies`) bayraklarına işlenir.
- **💰 Canlı Kasa / Fiyat Hesaplayıcı & 🔔 Sesli Zil Bildirimi:** Kiosk ekranında S/B ve Renkli birim fiyatları ayarlanabilir, her iş kartında tahmini tutar (`₺`) otomatik hesaplanır ve yeni belge geldiğinde Web Audio API ile çift tonlu zil sesi çalar.
- **📡 Otomatik LAN IP Algılama:** Kiosk `localhost` üzerinden açılsa bile QR kodun içine bilgisayarın yerel Wi-Fi IPv4 adresi (`http://192.168.x.x:8000/mobile/?t=...`) gömülür.

---

## 🏗️ Mimari Yapı

```text
ZeroPrint/
├── core/
│   ├── memory_store.py     # AES-256-GCM şifreli RAM kuyruğu, TTL bekçisi ve 0x00 imha motoru
│   ├── pdf_engine.py       # RAM içi PDF/Görsel doğrulama, JPG/PNG -> A4 PDF dönüşümü, GDI/BMP rasterizasyon
│   └── security.py         # HMAC-SHA256 dinamik QR Token ve SHA-256 Proof-of-Work (PoW) doğrulayıcı
├── spooler/
│   └── win_spooler.py      # Win32 GDI (CreateDC + DEVMODE Renk/Duplex/Kopya) ve RAW Spooler motoru
├── server/
│   └── app.py              # FastAPI REST & WebSocket sunucusu, LAN IP algılama, QR üretimi
├── client/
│   ├── kiosk/index.html    # Fotokopici Kiosk Paneli (Canlı kuyruk, fiyat hesaplayıcı, sesli bildirim)
│   └── mobile/index.html   # Müşteri Mobil Yükleme Ekranı (PoW çözücü, PDF/JPG/PNG, Duplex seçimi)
├── tests/                  # Pytest birim ve uçtan uca entegrasyon testleri
├── kiosk_desktop.py        # Tek tıkla masaüstü uygulama başlatıcısı (PyWebView / Edge App Modu)
├── 4-install-tools-windows.bat # Sanal ortam (.venv) ve bağımlılık kurulum betiği
├── 5-format-code-windows.bat   # Ruff ile kod formatlama ve lint betiği
├── 6-build-and-test-windows.bat # Otomatik test koşucu betik
├── 8-run-app-windows.bat       # Yerel ağda (0.0.0.0:8000) sunucuyu başlatan betik
└── 9-open-site-windows.bat     # Kiosk ekranını tarayıcıda açan yardımcı betik
```

---

## 🚀 Kurulum ve Çalıştırma

### 1. Hızlı Kurulum (Windows `.bat` Betikleri ile)
1. **`4-install-tools-windows.bat`** dosyasına çift tıklayarak `.venv` sanal ortamını ve tüm gerekli kütüphaneleri kurun.
2. **`8-run-app-windows.bat`** ile sunucuyu yerel ağda (`0.0.0.0:8000`) başlatın veya doğrudan masaüstü uygulama modunda açmak için:
   ```powershell
   .\.venv\Scripts\python.exe kiosk_desktop.py
   ```
   komutunu çalıştırın.

### 2. Manuel Kurulum (PowerShell)
```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Testleri Çalıştırma
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
*(veya `6-build-and-test-windows.bat` dosyasına çift tıklayın)*

### 4. Erişim Adresleri
- **Kiosk Ekranı (Fotokopici):** `http://127.0.0.1:8000/kiosk/`
- **Mobil Yükleme Ekranı (Müşteri):** Kiosk ekranındaki QR kodu telefon kamerasıyla okutun (`http://<YEREL_WIFI_IP>:8000/mobile/?t=<TOKEN>`)
- **API Dokümantasyonu (Swagger):** `http://127.0.0.1:8000/docs`
