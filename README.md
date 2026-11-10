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
- **🧠 Doğal Dil Baskı Terminali (Yerel LLM & Sıfır-Hata Kural Motoru):** Kullanıcı veya operatör *"İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al"* gibi serbest Türkçe cümlelerle yazdırma parametrelerini anında belirleyebilir. Buluta hiçbir veri gitmez; yerel Ollama (`qwen2.5:7b`) veya çevrimdışı Türkçe kural motoruyla çözümlenir.
- **💰 Canlı Kasa / Fiyat Hesaplayıcı & 🔔 Sesli Zil Bildirimi:** Kiosk ekranında S/B ve Renkli birim fiyatları ayarlanabilir, her iş kartında tahmini tutar (`₺`) otomatik hesaplanır ve yeni belge geldiğinde Web Audio API ile çift tonlu zil sesi çalar.
- **📡 Otomatik LAN IP Algılama:** Kiosk `localhost` üzerinden açılsa bile QR kodun içine bilgisayarın yerel Wi-Fi IPv4 adresi (`http://192.168.x.x:8000/mobile/?t=...`) gömülür.

---

## 🏗️ Mimari Yapı

```text
ZeroPrint/
├── core/
│   ├── memory_store.py     # AES-256-GCM şifreli RAM kuyruğu, TTL bekçisi ve 0x00 imha motoru
│   ├── nlp_parser.py       # Yerel Ollama (qwen2.5:7b) ve deterministik Türkçe kural motoru (Zero-Trace NLP)
│   ├── pdf_engine.py       # RAM içi PDF/Görsel doğrulama, JPG/PNG -> A4 PDF dönüşümü, GDI/BMP rasterizasyon
│   └── security.py         # HMAC-SHA256 dinamik QR Token ve SHA-256 Proof-of-Work (PoW) doğrulayıcı
├── spooler/
│   └── win_spooler.py      # Win32 GDI (CreateDC + DEVMODE Renk/Duplex/Kopya) ve RAW Spooler motoru
├── server/
│   └── app.py              # FastAPI REST & WebSocket sunucusu, LAN IP algılama, QR üretimi
├── client/
│   ├── kiosk/index.html    # Fotokopici Ana Kasa Kiosk Paneli (Canlı kuyruk, fiyat hesaplayıcı, sesli zil, NLP terminali)
│   ├── station/index.html  # Müşteri / E-Devlet Laptopu İstasyonu (Dev QR + Sürükle-Bırak Gönderim, NLP terminali)
│   └── mobile/index.html   # Müşteri Mobil Yükleme Ekranı (PoW çözücü, PDF/JPG/PNG, Duplex seçimi, NLP komut kutusu)
├── tests/                  # Pytest birim ve uçtan uca entegrasyon testleri
├── kiosk_desktop.py        # Tek tıkla masaüstü uygulama başlatıcısı (PyWebView / Edge App Modu / Sessiz Mod)
├── 4-install-tools-windows.bat      # Sanal ortam (.venv) ve bağımlılık kurulum betiği
├── 5-format-code-windows.bat        # Ruff ile kod formatlama ve lint betiği
├── 6-build-and-test-windows.bat     # Otomatik test koşucu betik
├── 8-run-app-windows.bat            # Yerel ağda (0.0.0.0:8000) sunucuyu başlatan betik
├── 9-open-site-windows.bat          # Kiosk ekranını tarayıcıda açan yardımcı betik
└── 10-install-autostart-windows.bat # Tek tıkla Windows Başlangıç (Startup), Firewall ve Masaüstü kısayol kurucu
```

---

## 🏪 Fotokopici & Kırtasiye Kurulum Rehberi (Ana Kasa + Müşteri E-Devlet Laptopu)

Fotokopicilerde ve kırtasiyelerde genellikle **2 bilgisayar** bulunur:
1. **1. Bilgisayar (Ana Kasa — Yazıcının Bağlı Olduğu PC):** Sadece fotokopici personelin gördüğü, gelen belgelerin sıra numarasıyla (`#A42`) ve tahmini ücretiyle (`₺`) listelendiği ekran (`/kiosk/`).
2. **2. Bilgisayar (Müşteri / E-Devlet Laptopu — Tezgah Üstü PC):** Müşterilerin E-Devlet'ten barkodlu belge indirdiği veya kendi telefonlarından QR okuttuğu ekran (`/station/`). **Bu ekranda diğer müşterilerin belgeleri, kuyruk listesi veya yazdırma/silme butonları kesinlikle görünmez!**

### Adım 1: Ana Kasa Bilgisayarında Tek Seferlik Kurulum
1. Proje klasöründeki **`4-install-tools-windows.bat`** dosyasına çift tıklayın (Python sanal ortamını kurar).
2. **`10-install-autostart-windows.bat`** dosyasına **Sağ Tık -> Yönetici olarak çalıştır** deyin. Bu işlem:
   - Windows Güvenlik Duvarı'nda `8000` portunu yerel ağ (Wi-Fi/LAN) için açar.
   - Windows Başlangıç (`Startup`) klasörüne görünmez başlatıcı (`ZeroPrint-AutoStart.vbs`) ekler; bilgisayar her sabah açıldığında **siyah CMD penceresi bile çıkmadan** Kiosk ekranı otomatik açılır.
   - Masaüstüne **"ZeroPrint Kiosk (Ana Kasa)"** ve **"ZeroPrint Müşteri Ekranı (QR)"** kısayollarını bırakır.

### Adım 2: Müşteri / E-Devlet Laptopunda (2. Bilgisayar) Kurulum
- **2. bilgisayara hiçbir program veya Python kurmanıza gerek yoktur!**
- Ana Kasa Kiosk ekranının sol panelinde yazan **💻 Müşteri Laptopu (2. Ekran) Adresi**ni (Örn: `http://192.168.1.45:8000/station/`) müşteri laptopunun web tarayıcısında açın ve `F11` ile tam ekran yapıp yer imlerine ekleyin:
  - **Sol Sütun (📱 Telefondan Gönder):** Müşteri telefon kamerasıyla dev QR kodu okutup WhatsApp açmadan belgesini gönderir.
  - **Sağ Sütun (💻 Bu Bilgisayardan / E-Devlet'ten Gönder):** Müşteri o laptopta E-Devlet'ten indirdiği PDF'i doğrudan kutuya sürükleyip bırakır, **#Sıra Numarasını** alır; ekran 15 saniye sonra bir sonraki müşteri için otomatik sıfırlanır.

---

## 🧠 Doğal Dil Baskı Terminali (NLP) & Yerel LLM / Ollama Kurulumu

ZeroPrint; fotokopici operatörlerinin ve kullanıcıların karmaşık butonlarla uğraşmadan, günlük konuşma diliyle baskı parametrelerini belirlemesini sağlayan **Doğal Dil Baskı Terminali (NLP-Baskı-Terminali)** içerir. Kiosk, Müşteri İstasyonu ve Mobil arayüzlerin tümünde yer alan bu terminal; serbest Türkçe komutları anında yapılandırılmış baskı ayarlarına (`copies`, `color`, `duplex`, `page_range`, `orientation`) çevirir.

### 1. 🛡️ Genel Bakış & Gizlilik (Zero-Trace / Yerel LLM)
- **Sıfır Bulut Bağımlılığı (Zero-Trace):** Kullanıcının yazdığı hiçbir komut veya belge bilgisi OpenAI, Anthropic veya harici bir bulut API'sine **kesinlikle gönderilmez**.
- **Çift Katmanlı Ayrıştırma:**
  1. **Birincil Motor (Yerel LLM):** Makinede yerel olarak çalışan Ollama (`qwen2.5:7b`) ile bağlamsal ve esnek doğal dil çıkarımı.
  2. **İkincil Motor (Zero-Failure Fallback):** Ollama yüklü değilse veya servis kapalıysa sıfır gecikmeli (<5ms) yerel deterministik Türkçe kural/regex motoru devreye girer.

---

### 2. 🦙 Ollama Kurulumu (Adım Adım)

Doğal dil modelini yerelde çalıştırmak için Ollama'yı kurun:

- **Windows:**
  ```powershell
  winget install Ollama.Ollama
  ```
  *(veya [ollama.com/download](https://ollama.com/download) adresinden `.exe` yükleyicisini indirip kurun)*

- **Linux / macOS:**
  ```bash
  curl -fsSL https://ollama.com/install.sh | sh
  ```

---

### 3. 📦 Modeli İndirme ve Servisi Başlatma

ZeroPrint, Türkçe anlama ve JSON çıktı üretme performansı optimize edilmiş **`qwen2.5:7b`** modelini varsayılan olarak kullanır:

```bash
# Modeli yerel diskte önbelleğe alın:
ollama pull qwen2.5:7b

# (İsteğe bağlı) Modeli test etmek ve servisi tetiklemek için:
ollama run qwen2.5:7b
```

**Servisin Çalıştığını Doğrulama:**
Tarayıcınızda `http://localhost:11434` adresini açarak veya terminalden sorgulayarak doğrulayabilirsiniz:
```powershell
curl http://localhost:11434
# Dönen yanıt: "Ollama is running"
```

---

### 4. ⚙️ Ortam Değişkenleri & Konfigürasyon

ZeroPrint varsayılan parametrelerle ek ayar yapmadan doğrudan çalışır. Düşük donanımlı sistemlerde veya farklı LLM modelleri kullanmak istediğinizde aşağıdaki ortam değişkenlerini ayarlayabilirsiniz:

| Ortam Değişkeni | Varsayılan | Açıklama |
|---|---|---|
| `ZEROPRINT_OLLAMA_MODEL` | `qwen2.5:7b` | Kullanılacak yerel LLM modeli (`qwen2.5:3b`, `llama3.1:8b`, `mistral` vb.). |
| `ZEROPRINT_OLLAMA_URL` | `http://localhost:11434` | Ollama API adresi (varsayılan: `http://localhost:11434/api/chat`). |
| `ZEROPRINT_OLLAMA_TIMEOUT` | `2.5` | LLM istek zaman aşımı (saniye). Model 2.5 sn içinde yanıt vermezse otomatik fallback devreye girer. |
| `ZEROPRINT_NLP_OFFLINE` | `0` | `1` veya `true` yapılırsa Ollama servisine hiç bağlanmadan doğrudan yerleşik kural motorunu çalıştırır. |

**Örnek (Daha düşük bellekli sistemler için `qwen2.5:3b` kullanımı):**
```powershell
$env:ZEROPRINT_OLLAMA_MODEL = "qwen2.5:3b"
.\.venv\Scripts\python.exe -m uvicorn server.app:app --host 0.0.0.0 --port 8000
```

---

### 5. 🔌 Çevrimdışı & Güvenli Çalışma (Deterministic Fallback)

ZeroPrint, **endüstriyel sıfır hata toleransı** ile geliştirilmiştir:
- Bilgisayarda Ollama kurulu olmasa, servis çökmüş olsa veya makine tamamen internete/ağa kapalı olsa dahi **sistem asla hata vermez ve çalışmayı durdurmaz**.
- Yerleşik Türkçe regex ve morfolojik kural motoru (`core/nlp_parser.py`); sayı kelimelerini (`birer`, `ikişer`, `on beş`), sayfa aralıklarını (`tek sayfalar`, `çiftler`, `1-5`, `3, 7-9`), renk (`renkli`, `s/b`, `siyah-beyaz`), duplex (`arkalı önlü`, `çift taraflı`, `tek yüz`) ve yönelim (`yatay`, `dikey`) parametrelerini mikrosaniyeler içinde ayrıştırır.

---

### 6. 🗣️ Örnek Komutlar & Kullanım Senaryoları

Operatör veya müşteri serbest dilde aşağıdaki gibi komutlar girebilir:

| Kullanıcı Doğal Dil Komutu | Çıkarılan Yapılandırılmış Ayarlar (JSON) |
|---|---|
| `"İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al"` | `copies: 2`, `color: false`, `duplex: true`, `page_range: "1-5"` |
| `"Tek sayfaları yatay renkli bas"` | `copies: 1`, `color: true`, `duplex: false`, `page_range: "odd"`, `orientation: "landscape"` |
| `"Çift sayfaları S/B tek yüz 3 adet çıkar"` | `copies: 3`, `color: false`, `duplex: false`, `page_range: "even"` |
| `"Sadece 3. sayfayı renkli 5 nüsha çıkar"` | `copies: 5`, `color: true`, `page_range: "3"` |
| `"Tüm sayfaları arkalı önlü dikey birer kopya bas"` | `copies: 1`, `duplex: true`, `page_range: "all"`, `orientation: "portrait"` |

---

### 7. 📡 Geliştirici & Entegrasyon API Uç Noktaları

ZeroPrint NLP motoru iki ana REST uç noktası üzerinden servis verir:

#### 1. Metin Ayrıştırma: `POST /api/smart/nlp-parse`
Girilen doğal dil komutunu JSON baskı ayarlarına dönüştürür.
- **İstek Gövdesi (Request Body):**
  ```json
  {
    "prompt": "İlk 5 sayfayı arkalı önlü siyah-beyaz 2 kopya al"
  }
  ```
- **Başarılı Yanıt (Response 200):**
  ```json
  {
    "copies": 2,
    "color": false,
    "duplex": true,
    "page_range": "1-5",
    "orientation": "portrait",
    "source": "ollama"
  }
  ```
  *(Ollama kapalıysa `"source": "fallback"` döner; yanıt şeması birebir aynıdır).*

#### 2. Canlı İş Ayarı Güncelleme: `PATCH /api/kiosk/jobs/{job_id}/settings`
Kuyrukta bekleyen bir belgenin baskı ayarlarını doğal dil komutuyla veya doğrudan parametrelerle günceller. RAM'deki PDF sayfa sayısını ve maliyeti anında yeniden hesaplar, WebSocket (`job_updated`) ile Kiosk ekranını canlı olarak günceller.
- **İstek Gövdesi (NLP Prompt ile Güncelleme):**
  ```json
  {
    "prompt": "Arkalı önlü renkli 3 adet yap"
  }
  ```
- **İstek Gövdesi (Doğrudan Değerlerle Güncelleme):**
  ```json
  {
    "copies": 3,
    "color": true,
    "duplex": true,
    "page_range": "all"
  }
  ```
- **Başarılı Yanıt (Response 200):**
  ```json
  {
    "status": "ok",
    "job_id": "job_e3b0c442",
    "copies": 3,
    "color": true,
    "duplex": true,
    "page_range": "all",
    "effective_sheets": 6,
    "estimated_cost": 18.0
  }
  ```

---

## 🚀 Geliştirici Kurulumu ve Çalıştırma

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
- **Ana Kasa Kiosk Ekranı (Fotokopici):** `http://127.0.0.1:8000/kiosk/`
- **Müşteri / E-Devlet Laptopu İstasyonu (2. PC):** `http://<YEREL_WIFI_IP>:8000/station/`
- **Mobil Yükleme Ekranı (Müşteri Telefonu):** `http://<YEREL_WIFI_IP>:8000/mobile/?t=<TOKEN>`
- **API Dokümantasyonu (Swagger):** `http://127.0.0.1:8000/docs`
