# ZeroPrint — Sıfır-İzli (Zero-Trace) Ephemeral Baskı Sistemi

> **Kampüslerde, kırtasiyelerde ve fotokopicilerde USB virüslerine ve kişisel veri sızıntılarına son!**

ZeroPrint; kullanıcıların belge yazdırmak için USB bellek takma, WhatsApp Web açma veya e-posta hesaplarına giriş yapma zorunluluğunu ortadan kaldıran, dosyaları fiziksel diske kalıcı olarak indirmeden doğrudan Windows Spooler aracılığıyla yazdıran **sıfır-izli (zero-trace)** ve **geçici (ephemeral)** bir baskı yönetim sistemidir.

---

## 🎯 Vizyon ve Problem Tanımı

Fotokopicilerde ve üniversite kampüslerindeki yazdırma istasyonlarında yaşanan en büyük güvenlik ve gizlilik problemleri:
1. **USB Zararlı Yazılımları (Malware):** Ortak bilgisayarlara takılan USB flash belleklerin virüs kapması ve diğer bilgisayarlara yayılması.
2. **Hesap Güvenliği Açıkları:** WhatsApp Web, Gmail vb. hesapların ortak makinelerde açık unutulması, oturumların kapatılmaması.
3. **Kişisel Veri Sızıntıları:** İndirilen PDF ve belgelerin masaüstünde veya `Downloads` klasöründe kalıcı olarak depolanması, üçüncü şahıslar tarafından erişilebilir olması.

**ZeroPrint Çözümü:**
- Kullanıcı kırtasiye ekranındaki dinamik **QR kodu** telefon kamerasıyla okutur.
- Belge doğrudan mobil tarayıcıdan yüklenir.
- Sunucu tarafında dosya yalnızca **bellekte (RAM Buffer)** veya **geçici şifreli geçici depolamada (Ephemeral Storage)** tutulur.
- **Sıfır-İndirme (Zero-Download Silent Print):** Dosya masaüstüne/diske kaydedilmeden doğrudan Windows Spooler (`win32print`) API'sine gönderilir.
- Yazdırma bittiği anda tüm bellek ve geçici izler derhal silinir.

---

## 🏗️ Mimari Yapı

Proje modüler ve ayrık bir mimari üzerine kurulmuştur:

```
ZeroPrint/
├── core/               # Çekirdek mantık, güvenlik, geçici bellek yönetimi
│   ├── config.py       # Sistem ve güvenlik yapılandırmaları
│   ├── ephemeral.py    # RAM buffer ve güvenli geçici dosya temizliği
│   ├── pdf_utils.py    # Sayfa sayısı, renk analizi ve maliyet hesaplama
│   └── security.py     # Token üretimi, QR kod doğrulama ve oturum yönetimi
├── spooler/            # Windows Yazdırma Kuyruğu (Spooler) Entegrasyonu
│   ├── printer.py      # win32print ile sessiz yazdırma ve yazıcı yönetimi
│   └── mock_spooler.py # Windows dışı ortamlar ve testler için sahte spooler
├── server/             # FastAPI Backend & WebSocket Sunucusu
│   ├── main.py         # API rotaları, WebSocket ve uygulama başlangıcı
│   └── qr.py           # Dinamik QR kod oluşturma ve servis etme
├── client/             # Kullanıcı ve Kiosk İstemci Arayüzleri
│   ├── kiosk/          # Fotokopici/Kırtasiye Kiosk Ekranı (HTML/JS/CSS)
│   └── mobile/         # Kullanıcı/Öğrenci Mobil Web Arayüzü (HTML/JS/CSS)
├── tests/              # Birim ve entegrasyon testleri (Pytest)
├── requirements.txt    # Python bağımlılıkları
├── .gitignore          # Sürüm kontrolü dışı bırakılan dosyalar
└── README.md           # Proje dökümantasyonu
```

---

## 🖨️ Sıfır-İndirme Sessiz Yazdırma (Zero-Download Silent Print)

Geleneksel yazdırma süreçlerinin aksine, ZeroPrint dosyaları hiçbir zaman dosya sistemine veya diske yazmaz:
1. **In-Memory Streaming:** İstemciden gelen PDF bayt dizisi doğrudan bellek üzerinde ayrıştırılır ve sayfa aralıkları filtrelenir.
2. **RAM Rasterizasyonu & Windows GDI:** PDF sayfaları PyMuPDF (`pymupdf`) ile doğrudan RAM içerisinde rasterize edilir (gri tonlama veya RGB renk desteğiyle bitmap'e dönüştürülür). Elde edilen sayfa görüntüleri Windows GDI (`win32ui`, `win32con`, Pillow `ImageWin`) aracılığıyla yazıcı Device Context'ine (DC) aktarılır. Bu yöntem, sürücü veya donanım kısıtlaması olmaksızın **tüm Windows yazıcılarında** sorunsuz ve sessiz yazdırma sağlar.
3. **Düşük Seviye RAW Desteği:** `raw_print_bytes` fonksiyonu, doğrudan RAW/ESC-POS/PCL bayt akışı basmak isteyen senaryolar için düşük seviyeli yardımcı fonksiyon olarak korunmaktadır.
4. **DOCX / PPTX Desteği Durumu:** DOCX ve PPTX dosyaları bellek içi güvenlik denetimlerinden geçirilerek kuyruğa kabul edilir; ancak doğrudan GDI yazdırma şu an yalnızca PDF için geçerlidir (sunucu taraflı dönüştürme planlanmaktadır). DOCX/PPTX işleri yazdırılmak istendiğinde sistem 415 HTTP kodu (`"Bu format henuz yazdirilamiyor"`) döner ve iş kuyrukta tutularak işletmecinin dilerse işi iptal edebilmesine olanak tanır.
5. **Anında Bellek Sıfırlama (Instant Eviction & Zeroization):** Yazdırma işlemi tamamlandığında veya hata alındığında bellek blokları güvenli şekilde sıfırlanır (`shred_job`), yazıcı DC kaynakları serbest bırakılır ve çöp toplayıcı tetiklenir.

---

## 🚀 Kurulum ve Çalıştırma

### 1. Gereksinimler
- Windows 10/11 (Gerçek yazıcı çıktısı için) veya Linux/macOS (Test ve mock modu)
- Python 3.10+ (Önerilen: Python 3.11 veya üstü)

### 2. Sanal Ortamın (.venv) Hazırlanması

```powershell
# Proje kök dizininde sanal ortamı oluşturun
py -3 -m venv .venv

# Sanal ortamı aktif edin (PowerShell)
.\.venv\Scripts\Activate.ps1

# Bağımlılıkları yükleyin
pip install -r requirements.txt
```

> **Not (PowerShell İzin Hatası):** Eğer `Activate.ps1` çalıştırma politikası hatası verirse:
> `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser` komutunu çalıştırabilirsiniz.

### 3. Testleri Çalıştırma

Tüm birim ve entegrasyon testlerini koşturmak için:
```powershell
pytest -v
```

### 4. Sunucuyu Başlatma

FastAPI ve WebSocket sunucusunu yerel ağda çalıştırmak için:
```powershell
uvicorn server.main:app --host 0.0.0.0 --port 8000 --reload
```

Sunucu açıldıktan sonra:
- **Kiosk Arayüzü:** `http://localhost:8000/kiosk/`
- **Mobil Arayüz:** `http://localhost:8000/mobile/`
- **API Dokümantasyonu (Swagger):** `http://localhost:8000/docs`
