"""
ZeroPrint Natural Language Print Settings Parser (NLP-Baski-Terminali v2).

Translates natural language Turkish print instructions into structured print
parameters (`copies`, `color`, `duplex`, `page_range`, `orientation`,
`paper_size`, `nup`, `rotation`, `image_filter`) and context-aware multi-file
operations (`operations`, `ambiguous`, `clarification`).

Zero-Trace Compliance:
- Never communicates with external cloud LLM APIs.
- Queries only the local Ollama server (`http://localhost:11434`) when available.
- Automatically falls back to a deterministic rule-based Turkish NLP parser when
  Ollama is offline, unreachable, or returns malformed data.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
from typing import Any, Final

import httpx

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL: Final[str] = "http://localhost:11434/api/chat"
DEFAULT_OLLAMA_MODEL: Final[str] = "qwen2.5:7b"
DEFAULT_OLLAMA_TIMEOUT: Final[float] = 2.5

VALID_PAPER_SIZES: Final[frozenset[str]] = frozenset({"A4", "A3"})
VALID_NUPS: Final[frozenset[int]] = frozenset({1, 2, 4})
VALID_ROTATIONS: Final[frozenset[int]] = frozenset({0, 90, 180, 270})
VALID_IMAGE_FILTERS: Final[frozenset[str]] = frozenset(
    {"original", "bw_binarize", "grayscale", "color_enhanced"}
)
VALID_ACTIONS: Final[frozenset[str]] = frozenset(
    {"set_settings", "print_job", "start_autopilot", "stop_autopilot"}
)

IMAGE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
)
PDF_EXTENSIONS: Final[frozenset[str]] = frozenset({".pdf"})
PRESENTATION_EXTENSIONS: Final[frozenset[str]] = frozenset({".pptx", ".ppt"})
WORD_EXTENSIONS: Final[frozenset[str]] = frozenset({".docx", ".doc"})

SYSTEM_PROMPT: Final[
    str
] = """Sen ZeroPrint baskı sistemi için doğal dili komut ve yazıcı ayarlarına çeviren bir asistansın.
Görevin, kullanıcının Türkçe isteğini analiz edip SADECE aşağıdaki JSON şemasına uygun çıktı üretmektir.
Asla açıklama yapma, fazladan kelime yazma, sadece saf JSON döndür.

JSON Şeması:
{
  "action": str ("set_settings", "print_job", "start_autopilot" veya "stop_autopilot"),
  "target": str veya null ("next", "all" veya iş kimliği/etiketi örn: "#ABC", "3"),
  "duration_minutes": int veya null (otopilot süresi dakika cinsinden, örn: 60),
  "copies": int (varsayılan: 1),
  "color": bool (renkli mi? varsayılan: false),
  "duplex": bool (arkalı önlü / çift taraflı mı? varsayılan: true),
  "page_range": str ("all", "odd", "even" veya "1-5" gibi aralık, varsayılan: "all"),
  "orientation": str ("portrait" veya "landscape", varsayılan: "portrait"),
  "paper_size": str ("A4" veya "A3", varsayılan: "A4"),
  "nup": int (1, 2 veya 4; sayfaya yerleşim düzeni, varsayılan: 1),
  "rotation": int (0, 90, 180 veya 270; döndürme açısı, varsayılan: 0),
  "image_filter": str ("original", "bw_binarize", "grayscale" veya "color_enhanced", varsayılan: "original")
}

Kurallar:
- "Kuyruktaki ilk işi yazdır", "Sıradaki işi çıkar", "İlk işi bas" -> action: "print_job", target: "next"
- "Tüm kuyruğu yazdır", "Bekleyen tüm işleri bas", "Hepsini bas" -> action: "print_job", target: "all"
- "#ABC nolu işi yazdır", "3. işi yazdır" -> action: "print_job", target: "#ABC" veya "3"
- "Önümüzdeki 1 saat boyunca kuyruğa gelen işleri yazdır", "30 dakika boyunca gelen tüm işleri otomatik bas", "1 saat otomatik yazdır" -> action: "start_autopilot", duration_minutes: 60 (veya dakika)
- "Otopilotu durdur", "Otomatik yazdırmayı kapat" -> action: "stop_autopilot"
- Belirli yazdırma ayarları ("2 kopya renkli arkalı önlü", vs.) -> action: "set_settings"
- Kağıt boyutu: "A3", "büyük kağıt" -> paper_size: "A3"; "A4", "normal kağıt" -> paper_size: "A4"
- Sayfa düzeni (nup): "2'li", "ikili", "sayfaya 2" -> nup: 2; "4'lü", "dörtlü", "sayfaya 4" -> nup: 4; "1'li", "tekli", "normal düzen" -> nup: 1
- Döndürme (rotation): "90 derece", "sağa döndür" -> 90; "180 derece", "ters çevir" -> 180; "270 derece", "sola döndür" -> 270; "0 derece", "döndürmeyi sıfırla" -> 0
- Görsel filtresi (image_filter): "tarama modu", "belge tarama", "camscanner", "temizle" -> "bw_binarize"; "gri ton", "gri tonlama" -> "grayscale"; "renk iyileştir", "canlı renk", "parlat" -> "color_enhanced"; "orijinal", "filtresiz" -> "original"
- Baskı yüzü (duplex) belirtilmemişse varsayılan olarak HER ZAMAN true (arkalı önlü) olmalıdır. Yalnızca kullanıcı açıkça "tek yüz", "tek taraflı", "tek yönlü", "simplex", "ön yüz" veya "arkalı önlü olmasın" dediğinde false yapılmalıdır.
"""

SYSTEM_PROMPT_V2_CONTEXT: Final[
    str
] = """Sen ZeroPrint baskı sistemi için çoklu dosya bağlamına duyarlı doğal dil komut çözümleyicisisin.
Kullanıcının Türkçe isteğini ve verilen dosya listesini analiz ederek SADECE aşağıdaki JSON şemasına uygun saf JSON döndür.

JSON Şeması:
{
  "action": str ("set_settings", "print_job", "start_autopilot" veya "stop_autopilot"),
  "target": str veya null,
  "duration_minutes": int veya null,
  "copies": int (1..99, varsayılan: 1),
  "color": bool (varsayılan: false),
  "duplex": bool (belirtilmedikçe HER ZAMAN true),
  "page_range": str ("all", "odd", "even" veya "1-5", varsayılan: "all"),
  "orientation": str ("portrait" veya "landscape", varsayılan: "portrait"),
  "paper_size": str ("A4" veya "A3", varsayılan: "A4"),
  "nup": int (1, 2 veya 4, varsayılan: 1),
  "rotation": int (0, 90, 180 veya 270, varsayılan: 0),
  "image_filter": str ("original", "bw_binarize", "grayscale" veya "color_enhanced", varsayılan: "original"),
  "ambiguous": bool,
  "clarification": null veya {"message": str, "query": str, "candidates": [{"index": int, "id": str|null, "filename": str}], "pending_action": str, "pending_settings": dict},
  "operations": [
    {
      "target_type": str ("all", "index", "remaining", "active", "type", "filename"),
      "target_indices": [int],
      "target_ids": [str|null],
      "action": str,
      "target": str|null,
      "duration_minutes": int|null,
      "settings": {yalnızca o işlemde açıkça istenen ayar anahtarları}
    }
  ]
}

Kurallar:
- Her `operations[i].settings` sözlüğü YALNIZCA ilgili alt cümlede açıkça istenen alanları içermelidir (sparse delta).
- Baskı yüzü (duplex) açıkça tek yüz olarak belirtilmedikçe top-level `duplex` HER ZAMAN true olmalıdır.
- Tekil bir dosya adı birden fazla dosyayla belirsiz eşleşiyorsa `ambiguous: true` ve `clarification` döndür. Tür hedefleri ("fotoğrafları", "pdf'leri") belirsiz değildir.
"""

# Turkish number words mapped to integer values
_TURKISH_NUMBERS: Final[dict[str, int]] = {
    "bir": 1,
    "birer": 1,
    "tek": 1,
    "iki": 2,
    "ikişer": 2,
    "ikiser": 2,
    "çift": 2,
    "cift": 2,
    "üç": 3,
    "uc": 3,
    "üçer": 3,
    "ucer": 3,
    "dört": 4,
    "dort": 4,
    "dörder": 4,
    "dorder": 4,
    "beş": 5,
    "bes": 5,
    "beşer": 5,
    "beser": 5,
    "altı": 6,
    "alti": 6,
    "altışar": 6,
    "yedi": 7,
    "yedişer": 7,
    "sekiz": 8,
    "sekizer": 8,
    "dokuz": 9,
    "dokuzar": 9,
    "on": 10,
    "onar": 10,
    "on bir": 11,
    "onbir": 11,
    "on iki": 12,
    "oniki": 12,
    "on beş": 15,
    "onbes": 15,
    "yirmi": 20,
    "otuz": 30,
    "kırk": 40,
    "kirk": 40,
    "elli": 50,
}

_VALID_PAGE_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:all|odd|even|\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)*)$",
    re.IGNORECASE,
)

_ORDINAL_WORDS: Final[dict[str, int]] = {
    "ilk": 0,
    "ilki": 0,
    "ilkini": 0,
    "ilkine": 0,
    "birinci": 0,
    "birinciyi": 0,
    "birincisi": 0,
    "ikinci": 1,
    "ikinciyi": 1,
    "ikincisi": 1,
    "üçüncü": 2,
    "ucuncu": 2,
    "üçüncüyü": 2,
    "ucuncuyu": 2,
    "üçüncüsü": 2,
    "dördüncü": 3,
    "dorduncu": 3,
    "dördüncüyü": 3,
    "dorduncuyu": 3,
    "beşinci": 4,
    "besinci": 4,
    "beşinciyi": 4,
    "besinciyi": 4,
    "altıncı": 5,
    "altinci": 5,
    "altıncıyı": 5,
    "altinciyi": 5,
    "yedinci": 6,
    "yedinciyi": 6,
    "sekizinci": 7,
    "sekizinciyi": 7,
    "dokuzuncu": 8,
    "dokuzuncuyu": 8,
    "onuncu": 9,
    "onuncuyu": 9,
}

_FILE_TYPE_SPECS: Final[tuple[tuple[str, str, frozenset[str]], ...]] = (
    (
        "image",
        (
            r"\b(?:fotoğraflar\w*|fotograflar\w*|fotoğraf\w*|fotograf\w*|fotolar\w*|foto\w*|resimler\w*|resim\w*|görseller\w*|gorseller\w*|görsel\w*|gorsel\w*|taramalar\w*|jpg(?:'?ler\w*|'?lar\w*)?|jpeg(?:'?ler\w*|'?lar\w*)?|png(?:'?ler\w*|'?lar\w*)?|webp(?:'?ler\w*|'?lar\w*)?)\b"
            r"|\btarama\b(?!\s+mod\w*)"
        ),
        IMAGE_EXTENSIONS,
    ),
    (
        "pdf",
        r"\b(?:pdf(?:'?(?:ler|lar)\w*)?|pdfler\w*|pdf'?\w*)\b",
        PDF_EXTENSIONS,
    ),
    (
        "presentation",
        r"\b(?:sunumlar\w*|sunum\w*|slaytlar\w*|slayt\w*|pptx(?:'?(?:ler|lar)\w*)?|ppt(?:'?(?:ler|lar)\w*)?)\b",
        PRESENTATION_EXTENSIONS,
    ),
    (
        "word",
        r"\b(?:word(?:\s+dosya\w*)?|docx(?:'?(?:ler|lar)\w*)?|doc(?:'?(?:ler|lar)\w*)?)\b",
        WORD_EXTENSIONS,
    ),
)

_PAGE_PHRASE_MASK_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:ilk|birinci|ikinci|üçüncü|ucuncu|dördüncü|dorduncu|beşinci|besinci|altıncı|altinci|yedinci|sekizinci|dokuzuncu|onuncu|baştan|bastan|son)\s+"
    r"(?:\d+|bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|yedi|sekiz|dokuz|on|on\s+beş|yirmi)?\s*sayfa\w*\b"
    r"|\b(?:\d+\s*\.\s*(?:(?:ve|,)\s*)?)+\s*sayfa\w*\b",
    re.IGNORECASE,
)

_FILENAME_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "yap",
        "olsun",
        "bas",
        "yazdir",
        "cikar",
        "ayarla",
        "cevir",
        "dondur",
        "uygula",
        "getir",
        "al",
        "et",
        "ver",
        "guncelle",
        "degistir",
        "sec",
        "ekle",
        "sil",
        "kaldir",
        "ve",
        "ile",
        "ama",
        "ayrica",
        "sonra",
        "bir",
        "de",
        "da",
        "renkli",
        "siyah",
        "beyaz",
        "s",
        "b",
        "sb",
        "s/b",
        "s-b",
        "renksiz",
        "arkali",
        "onlu",
        "cift",
        "tarafli",
        "tek",
        "yuz",
        "yuzlu",
        "yon",
        "yonlu",
        "taraf",
        "simplex",
        "duplex",
        "dubleks",
        "yatay",
        "dikey",
        "yan",
        "portrait",
        "landscape",
        "kopya",
        "adet",
        "tane",
        "nusha",
        "sayfa",
        "sayfalari",
        "sayfayi",
        "sayfaya",
        "sayfadan",
        "sayfalar",
        "kadar",
        "arasi",
        "sadece",
        "yalnizca",
        "yalniz",
        "olmasin",
        "degil",
        "istemiyorum",
        "a4",
        "a3",
        "kagit",
        "buyuk",
        "normal",
        "standart",
        "duzen",
        "ikili",
        "dortlu",
        "tekli",
        "2li",
        "4lu",
        "1li",
        "2'li",
        "4'lu",
        "1'li",
        "2-up",
        "4-up",
        "1-up",
        "2up",
        "4up",
        "1up",
        "derece",
        "saga",
        "sola",
        "ters",
        "sifirla",
        "dondurmeyi",
        "tarama",
        "modu",
        "moduna",
        "modunda",
        "belge",
        "belgeyi",
        "camscanner",
        "binarize",
        "taranmis",
        "gibi",
        "temizle",
        "gri",
        "ton",
        "tonlama",
        "tonlamali",
        "grayscale",
        "canli",
        "renk",
        "renkleri",
        "iyilestir",
        "canlandir",
        "parlat",
        "orijinal",
        "filtresiz",
        "filtre",
        "yok",
        "ham",
        "dosya",
        "dosyayi",
        "dosyasi",
        "dosyasini",
        "dosyalar",
        "dosyalari",
        "nolu",
        "numarali",
        "tum",
        "butun",
        "hepsi",
        "hepsini",
        "tekler",
        "tekleri",
        "ciftler",
        "ciftleri",
        "odd",
        "even",
        "all",
        "tam",
        "olarak",
        "otomatik",
        "boyunca",
        "kuyruk",
        "kuyruktaki",
        "otopilot",
        "otopilotu",
    }
)


def _turkish_lower(text: str) -> str:
    """Lowercase string preserving Turkish dotted/dotless I conventions."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def _normalize_tr_ascii(text: str) -> str:
    """Normalize Turkish characters to ASCII lowercase for fuzzy comparisons."""
    low = _turkish_lower(text)
    return low.translate(
        str.maketrans(
            {
                "ç": "c",
                "ğ": "g",
                "ı": "i",
                "ö": "o",
                "ş": "s",
                "ü": "u",
            }
        )
    )


def _normalize_paper_size(raw_value: Any, default: str = "A4") -> str:
    """Normalize paper_size value to 'A4' or 'A3'."""
    if isinstance(raw_value, str):
        val = _normalize_tr_ascii(raw_value).replace("-", "").replace(" ", "")
        if val in ("a3", "a3kagit", "buyukkagit"):
            return "A3"
        if val in ("a4", "a4kagit", "normalkagit", "standartkagit"):
            return "A4"
    return default


def _normalize_nup(raw_value: Any, default: int = 1) -> int:
    """Normalize nup layout value to 1, 2, or 4."""
    if isinstance(raw_value, bool):
        return default
    if isinstance(raw_value, (int, float)):
        iv = int(raw_value)
        return iv if iv in VALID_NUPS else default
    if isinstance(raw_value, str):
        s = _normalize_tr_ascii(raw_value).strip()
        compact = s.replace("-", "").replace("'", "").replace("’", "").replace(" ", "")
        if compact in ("4", "4up", "4lu", "dortlu", "sayfaya4"):
            return 4
        if compact in ("2", "2up", "2li", "ikili", "sayfaya2"):
            return 2
        if compact in ("1", "1up", "1li", "tekli", "normalduzen"):
            return 1
        try:
            iv = int(s)
            if iv in VALID_NUPS:
                return iv
        except ValueError:
            pass
    return default


def _normalize_rotation(raw_value: Any, default: int = 0) -> int:
    """Normalize rotation angle to 0, 90, 180, or 270."""
    if isinstance(raw_value, bool):
        return default
    if isinstance(raw_value, (int, float)):
        iv = int(raw_value) % 360
        return iv if iv in VALID_ROTATIONS else default
    if isinstance(raw_value, str):
        s = _normalize_tr_ascii(raw_value).strip()
        s = s.replace("°", "").replace("derece", "").strip()
        if s in ("saga", "sag"):
            return 90
        if s in ("sola", "sol"):
            return 270
        if s in ("ters",):
            return 180
        try:
            iv = int(s) % 360
            if iv in VALID_ROTATIONS:
                return iv
        except ValueError:
            pass
    return default


def _normalize_image_filter(raw_value: Any, default: str = "original") -> str:
    """Normalize image_filter to one of the 4 supported scanner filters."""
    if isinstance(raw_value, str):
        s = _normalize_tr_ascii(raw_value).strip()
        if s in VALID_IMAGE_FILTERS:
            return s
        if s in (
            "bw",
            "binarize",
            "scan",
            "tarama",
            "tarama modu",
            "belge",
            "camscanner",
            "cam scanner",
        ):
            return "bw_binarize"
        if s in ("gray", "grey", "greyscale", "gri", "gri ton", "gri tonlama"):
            return "grayscale"
        if s in ("enhanced", "enhance", "vivid", "color_enhance", "canli", "parlat"):
            return "color_enhanced"
        if s in ("none", "normal", "orijinal", "ham", "filtresiz"):
            return "original"
    return default


def _detect_v2_params(text: str) -> tuple[dict[str, Any], set[str]]:
    """Extract v2 settings (`paper_size`, `nup`, `rotation`, `image_filter`) and explicit keys."""
    values: dict[str, Any] = {
        "paper_size": "A4",
        "nup": 1,
        "rotation": 0,
        "image_filter": "original",
    }
    explicit: set[str] = set()
    if not text:
        return values, explicit

    # 1. paper_size
    has_a3 = bool(
        re.search(
            r"\b(?:a\s*[-]?\s*3(?:\s*(?:kağıt|kagit|boyut\w*))?|büyük\s+kağıt|buyuk\s+kagit)\b"
            r"(?!\s+(?:olmasın|olmasin|değil|degil|istemiyorum))",
            text,
        )
    )
    has_a4 = bool(
        re.search(
            r"\b(?:a\s*[-]?\s*4(?:\s*(?:kağıt|kagit|boyut\w*))?|normal\s+kağıt|normal\s+kagit|standart\s+kağıt|standart\s+kagit)\b"
            r"(?!\s+(?:olmasın|olmasin|değil|degil|istemiyorum))",
            text,
        )
    )
    if has_a3 and not has_a4:
        values["paper_size"] = "A3"
        explicit.add("paper_size")
    elif has_a4:
        values["paper_size"] = "A4"
        explicit.add("paper_size")

    # 2. nup
    if re.search(
        r"\b(?:4\s*['’]?\s*(?:lü|lu)\w*|dörtlü\w*|dortlu\w*|4\s*[-]?\s*up|(?:(?:bir|1)\s+)?sayfaya\s+4(?:\s+sayfa\w*)?)\b",
        text,
    ):
        values["nup"] = 4
        explicit.add("nup")
    elif re.search(
        r"\b(?:2\s*['’]?\s*li\w*|ikili\w*|2\s*[-]?\s*up|(?:(?:bir|1)\s+)?sayfaya\s+2(?:\s+sayfa\w*)?)\b",
        text,
    ):
        values["nup"] = 2
        explicit.add("nup")
    elif re.search(
        r"\b(?:1\s*['’]?\s*li\w*|tekli\w*|1\s*[-]?\s*up|normal\s+düzen\w*|normal\s+duzen\w*)\b",
        text,
    ):
        values["nup"] = 1
        explicit.add("nup")

    # 3. rotation (check 270 and 180 before 90 so "sola 90 derece döndür" resolves to 270)
    if re.search(
        r"\b270\s*(?:°|derece\b)|\bsola\s+(?:90\s*(?:°|derece)?\s*)?(?:döndür\w*|dondur\w*|çevir\w*|cevir\w*)\b",
        text,
    ):
        values["rotation"] = 270
        explicit.add("rotation")
    elif re.search(
        r"\b180\s*(?:°|derece\b)|\bters\s+(?:çevir\w*|cevir\w*|döndür\w*|dondur\w*)\b",
        text,
    ):
        values["rotation"] = 180
        explicit.add("rotation")
    elif re.search(
        r"\b90\s*(?:°|derece\b)|\b(?:sağa|saga)\s+(?:90\s*(?:°|derece)?\s*)?(?:döndür\w*|dondur\w*|çevir\w*|cevir\w*)\b",
        text,
    ):
        values["rotation"] = 90
        explicit.add("rotation")
    elif re.search(
        r"\b0\s*(?:°|derece\b)|\b(?:döndürmeyi\s+sıfırla\w*|dondurmeyi\s+sifirla\w*|döndürme\s+yok|dondurme\s+yok)\b",
        text,
    ):
        values["rotation"] = 0
        explicit.add("rotation")

    # 4. image_filter
    if re.search(
        r"\b(?:tarama\s+modu\w*|belge\s+tarama\w*|belge\s+modu\w*|camscanner|binarize|taranmış\s+gibi|taranmis\s+gibi|siyah\s+beyaz\s+belge\w*|temizle\w*)\b",
        text,
    ):
        values["image_filter"] = "bw_binarize"
        explicit.add("image_filter")
    elif re.search(r"\b(?:gri\s+ton(?:lama(?:lı|li)?)?|grayscale)\b", text):
        values["image_filter"] = "grayscale"
        explicit.add("image_filter")
    elif re.search(
        r"\b(?:renk(?:leri)?\s+(?:iyileştir\w*|iyilestir\w*|canlandır\w*|canlandir\w*)|canlı\s+renk\w*|canli\s+renk\w*|parlat\w*)\b",
        text,
    ):
        values["image_filter"] = "color_enhanced"
        explicit.add("image_filter")
    elif re.search(r"\b(?:orijinal\w*|filtresiz|filtre\s+yok|ham)\b", text):
        values["image_filter"] = "original"
        explicit.add("image_filter")

    return values, explicit


def _extract_action_and_target(text: str) -> tuple[str, str | None, int | None]:
    """Extract queue/autopilot action, queue target, and duration_minutes."""
    if not text:
        return "set_settings", None, None

    # --- A. STOP AUTOPILOT ---
    if re.search(
        r"\b(?:otopilot(?:u)?|otomatik\s+(?:yazdırma|yazdirma|baskı|baski)(?:yı|yi|ya|ye)?)\s*"
        r"(?:durdur|kapat|iptal|bitir|sonlandır|sonlandir|off)\b"
        r"|\b(?:durdur|kapat|iptal\s+et)\s+(?:otopilot(?:u)?|otomatik\s+(?:yazdırma|yazdirma|baskı|baski)(?:yı|yi|ya|ye)?)\b",
        text,
    ):
        return "stop_autopilot", None, None

    # --- B. START AUTOPILOT ---
    if re.search(
        r"\b(?:otopilot(?:u)?\s*(?:başlat|baslat|aç|ac|devreye\s+al|etkinleştir|etkinlestir|aktif\s+et)"
        r"|otomatik\s+(?:yazdırma|yazdirma|baskı|baski)(?:yı|yi)?\s*(?:aç|ac|başlat|baslat|devreye\s+al|etkinleştir|etkinlestir|aktif\s+et))\b"
        r"|(?:(?:boyunca|kadar|süresince)\s+.*(?:otomatik\s*(?:yazdır|yazdir|bas)\b|kuyruğa\s+gelen|gelen\s+(?:tüm\s+)?işleri))"
        r"|(?:otomatik\s*(?:olarak\s*)?(?:yazdır|yazdir|bas|çıkar|cikar)\b)"
        r"|(?:(?:saat|dakika|dk)\s+boyunca\s+.*(?:yazdır|yazdir|bas)\b)",
        text,
    ):
        duration = 60
        if re.search(r"\b(?:yarım|yarim|buçuk|bucuk)\s+saat\b", text):
            duration = 30
        else:
            m_match = re.search(r"\b(\d+)\s*(?:dakika|dk)\b", text)
            if m_match:
                duration = int(m_match.group(1))
            else:
                h_match = re.search(r"\b(\d+)\s*(?:saat|st)\b", text)
                if h_match:
                    duration = int(h_match.group(1)) * 60
                else:
                    hour_words = {
                        "bir": 1,
                        "iki": 2,
                        "üç": 3,
                        "uc": 3,
                        "dört": 4,
                        "dort": 4,
                        "beş": 5,
                        "bes": 5,
                    }
                    for hw, hv in hour_words.items():
                        if re.search(rf"\b{hw}\s+saat\b", text):
                            duration = hv * 60
                            break
                    else:
                        min_words = {
                            "on": 10,
                            "on beş": 15,
                            "onbes": 15,
                            "yirmi": 20,
                            "otuz": 30,
                            "kırk": 40,
                            "kirk": 40,
                            "kırk beş": 45,
                            "elli": 50,
                        }
                        for mw, mv in min_words.items():
                            if re.search(rf"\b{mw}\s+(?:dakika|dk)\b", text):
                                duration = mv
                                break
        return "start_autopilot", None, max(1, min(720, duration))

    # --- C. QUEUE PRINT ACTIONS ---
    all_match = re.search(
        r"\b(?:tüm\s+kuyruğu|tum\s+kuyrugu|bütün\s+kuyruğu|butun\s+kuyrugu|tüm\s+kuyruk|tum\s+kuyruk"
        r"|bekleyen\s+(?:tüm|tum|bütün|butun)\s+işleri|bekleyen\s+(?:tüm|tum|bütün|butun)\s+isleri"
        r"|kuyruktaki\s+(?:tüm|tum|bütün|butun|her)\s+(?:işleri|isleri|şeyi|seyi)"
        r"|tüm\s+işleri|tum\s+isleri|bütün\s+işleri|butun\s+isleri"
        r"|tümünü|tumunu|hepsini)\s*(?:yazdır|yazdir|bas|çıkar|cikar)\b"
        r"|\b(?:yazdır|yazdir|bas|çıkar|cikar)\s+(?:tüm\s+kuyruğu|tum\s+kuyrugu|bütün\s+kuyruğu|tüm\s+işleri|hepsini|tümünü)\b",
        text,
    )
    if all_match:
        return "print_job", "all", None

    is_page_spec = bool(
        re.search(
            r"\b(?:ilk|baştan|bastan)\s+(?:\d+|bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|yedi|sekiz|dokuz|on|yirmi)?\s*sayfa\w*\b",
            text,
        )
    )
    next_match = re.search(
        r"\b(?:kuyruktaki\s+ilk\s+(?:işi|isi|belgeyi|dokümanı|dokumani)?|sıradaki\s+(?:işi|isi|belgeyi|dokümanı|dokumani)?|sıradakini|siradakini|siradaki\s+(?:işi|isi)?|ilk\s+(?:işi|isi|belgeyi|dokümanı|dokumani))\s*(?:yazdır|yazdir|bas|çıkar|cikar)\b"
        r"|\b(?:yazdır|yazdir|bas|çıkar|cikar)\s+(?:kuyruktaki\s+ilk\s+(?:işi|isi)?|sıradaki\s+(?:işi|isi)?|sıradakini|siradakini|ilk\s+(?:işi|isi))\b"
        r"|^(?:kuyruktaki\s+)?ilk\s+(?:işi|isi)\s*(?:yazdır|yazdir|bas|çıkar|cikar)$",
        text,
    )
    if next_match and not is_page_spec:
        return "print_job", "next", None

    tag_match = re.search(
        r"#([a-zA-Z0-9]+)\s*(?:nolu|numaralı|numarali)?\s*(?:işi|isi)?\s*(?:yazdır|yazdir|bas|çıkar|cikar)",
        text,
    )
    if tag_match:
        return "print_job", f"#{tag_match.group(1).upper()}", None

    index_match = re.search(
        r"\b(\d+)\s*\.\s*(?:sıradaki\s+)?(?:işi|isi)\s*(?:yazdır|yazdir|bas|çıkar|cikar)",
        text,
    )
    if index_match:
        return "print_job", index_match.group(1), None

    named_match = re.search(
        r"\b([a-zA-Z0-9_-]{2,})\s+(?:nolu|numaralı|numarali)\s+işi\s*(?:yazdır|yazdir|bas|çıkar|cikar)",
        text,
    )
    if named_match:
        return "print_job", named_match.group(1).upper(), None

    return "set_settings", None, None


def _extract_all_params(prompt: str) -> tuple[dict[str, Any], set[str]]:
    """Extract all v1 + v2 parameters and the set of explicitly matched setting keys."""
    text = _turkish_lower(prompt or "").strip()
    action, target, duration_minutes = _extract_action_and_target(text)

    copies = 1
    color = False
    duplex = True
    page_range = "all"
    orientation = "portrait"
    explicit: set[str] = set()

    if not text:
        v2_vals, _v2_exp = _detect_v2_params("")
        return {
            "action": action,
            "target": target,
            "duration_minutes": duration_minutes,
            "copies": copies,
            "color": color,
            "duplex": duplex,
            "page_range": page_range,
            "orientation": orientation,
            **v2_vals,
        }, explicit

    # --- 1. COPIES ---
    num_copy_match = re.search(
        r"\b(\d+)\s*(?:['’]?(?:şer|ser|er|ar))?\s*(?:kopya|adet|tane|nüsha|nusha|sefer|defa|kez|çıktı|cikti)\b",
        text,
    )
    if not num_copy_match:
        num_copy_match = re.search(
            r"\b(?:kopya|adet|nüsha|nusha)(?:\s+sayısı|\s+sayisi)?\s*[:=]?\s*(\d+)\b",
            text,
        )

    if num_copy_match:
        copies = max(1, min(99, int(num_copy_match.group(1))))
        explicit.add("copies")
    else:
        for word, val in sorted(_TURKISH_NUMBERS.items(), key=lambda x: -len(x[0])):
            pattern = (
                rf"\b{re.escape(word)}\s+"
                r"(?:kopya|adet|tane|nüsha|nusha|sefer|defa|kez|çıktı|cikti)\b"
            )
            if re.search(pattern, text):
                copies = max(1, min(99, val))
                explicit.add("copies")
                break
        else:
            for dist_word, val in (
                ("ikişer", 2),
                ("ikiser", 2),
                ("üçer", 3),
                ("ucer", 3),
                ("dörder", 4),
                ("dorder", 4),
                ("beşer", 5),
                ("beser", 5),
            ):
                if re.search(rf"\b{dist_word}\b", text):
                    copies = val
                    explicit.add("copies")
                    break

    # --- 2. COLOR ---
    has_bw = bool(
        re.search(
            r"\b(?:siyah[\s\-/]*beyaz|renksiz|gri\s*ton(?:lamalı|lama)?|grayscale|mono(?:chrome)?|s/b|sb)\b"
            r"|renkli\s+(?:olmasın|olmasin|değil|degil|istemiyorum)",
            text,
        )
    )
    has_color = bool(
        re.search(
            r"\b(?:renkli|color|tam\s+renk(?:li)?)\b(?!\s+(?:olmasın|olmasin|değil|degil|istemiyorum))",
            text,
        )
    )
    if has_color and not has_bw:
        color = True
        explicit.add("color")
    elif has_bw:
        color = False
        explicit.add("color")

    # --- 3. DUPLEX ---
    has_simplex = bool(
        re.search(
            r"\b(?:tek\s+(?:yüz(?:lü)?|yuz(?:lu)?|taraf(?:lı)?|taraf(?:li)?|yön(?:lü)?|yon(?:lu)?)|simplex|(?:sadece\s+|yalnızca\s+)?ön\s+yüz(?:ü)?)\b(?!\s+(?:olmasın|olmasin|değil|degil|istemiyorum))"
            r"|(?:arkalı\s*[\-/]?\s*önlü|önlü\s*[\-/]?\s*arkalı|çift\s+(?:taraflı|tarafli|yüz(?:lü)?|yuz(?:lu)?|taraf)|duplex|dubleks)\s+(?:olmasın|olmasin|değil|degil|istemiyorum)",
            text,
        )
    )
    has_duplex = bool(
        re.search(
            r"\b(?:arkalı\s*[\-/]?\s*önlü|arkali\s*[\-/]?\s*onlu|önlü\s*[\-/]?\s*arkalı|onlu\s*[\-/]?\s*arkali"
            r"|çift\s+(?:taraflı|tarafli|yüz(?:lü)?|yuz(?:lu)?|yön(?:lü)?|yon(?:lu)?|taraf)"
            r"|cift\s+(?:tarafli|yuz(?:lu)?|yon(?:lu)?|taraf)"
            r"|iki\s+(?:taraflı|tarafli|yüz(?:lü)?|yuz(?:lu)?|yön(?:lü)?|yon(?:lu)?|taraf)"
            r"|duplex|dubleks)\b(?!\s+(?:olmasın|olmasin|değil|degil|istemiyorum))"
            r"|(?:tek\s+(?:yüz(?:lü)?|yuz(?:lu)?|taraf(?:lı)?|taraf(?:li)?|yön(?:lü)?|yon(?:lu)?)|simplex)\s+(?:olmasın|olmasin|değil|degil|istemiyorum)",
            text,
        )
    )
    if has_simplex and not has_duplex:
        duplex = False
        explicit.add("duplex")
    elif has_duplex:
        duplex = True
        explicit.add("duplex")
    else:
        duplex = True

    # --- 4. ORIENTATION ---
    if re.search(r"\b(?:yatay|yan(?:dan)?|landscape|enine)\b", text):
        orientation = "landscape"
        explicit.add("orientation")
    elif re.search(r"\b(?:dikey|dik(?:ine)?|portrait|boyuna)\b", text):
        orientation = "portrait"
        explicit.add("orientation")

    # --- 5. PAGE RANGE ---
    if re.search(
        r"\b(?:tek\s+(?:sayfalar\w*|sayılı\s+sayfalar\w*|numaralı\s+sayfalar\w*|olan\s+sayfalar\w*)"
        r"|sadece\s+tekler\w*|yalnızca\s+tekler\w*|tekleri|odd\s+pages|odd)\b",
        text,
    ):
        page_range = "odd"
        explicit.add("page_range")
    elif re.search(
        r"\b(?:(?:çift|cift)\s+(?:sayfalar\w*|sayılı\s+sayfalar\w*|numaralı\s+sayfalar\w*|olan\s+sayfalar\w*)"
        r"|sadece\s+(?:çiftler\w*|ciftler\w*)|yalnızca\s+(?:çiftler\w*|ciftler\w*)|çiftleri|ciftleri|even\s+pages|even)\b",
        text,
    ):
        page_range = "even"
        explicit.add("page_range")
    else:
        first_n_match = re.search(
            r"\b(?:ilk|baştan|bastan)\s+(\d+|bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|yedi|sekiz|dokuz|on|on\s+beş|yirmi)\s+sayfa\w*",
            text,
        )
        if first_n_match:
            token = first_n_match.group(1).strip()
            n_val = int(token) if token.isdigit() else _TURKISH_NUMBERS.get(token, 1)
            page_range = "1" if n_val <= 1 else f"1-{n_val}"
            explicit.add("page_range")
        elif re.search(r"\b(?:ilk|birinci)\s+sayfa\w*\b", text):
            page_range = "1"
            explicit.add("page_range")
        else:
            comma_match = re.search(
                r"\b(\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)+)\b"
                r"(?!\s*\.\s*(?:dosya|pdf|resim|foto|belge|slayt|sunum|iş))",
                text,
            )
            if comma_match:
                raw_comma = comma_match.group(1)
                cleaned_tokens = []
                for part in raw_comma.split(","):
                    part = part.strip()
                    if "-" in part:
                        ab = [p.strip() for p in part.split("-")]
                        if len(ab) == 2 and ab[0].isdigit() and ab[1].isdigit():
                            a, b = int(ab[0]), int(ab[1])
                            if 1 <= a <= b:
                                cleaned_tokens.append(f"{a}-{b}")
                    elif part.isdigit() and int(part) >= 1:
                        cleaned_tokens.append(str(int(part)))
                if cleaned_tokens:
                    page_range = ",".join(cleaned_tokens)
                    explicit.add("page_range")

            if "page_range" not in explicit:
                range_match = re.search(
                    r"(?<!dosya\s)\b(\d+)\s*(?:\.\s*sayfadan|\s*['’]?(?:den|dan|ten|tan))?\s*"
                    r"(?:[-–]|ile)\s*"
                    r"(\d+)\s*(?:\.\s*sayfaya|\s*['’]?(?:e|a|ye|ya)\s*kadar|\s*arası|\s*arasi|\s*sayfa\w*)?\b",
                    text,
                )
                if not range_match:
                    range_match = re.search(
                        r"\b(\d+)\s*(?:\.\s*sayfadan|['’]?(?:den|dan|ten|tan))\s*"
                        r"(\d+)\s*(?:\.\s*sayfaya|['’]?(?:e|a|ye|ya))(?:\s*kadar)?\b",
                        text,
                    )
                if range_match:
                    start_p = int(range_match.group(1))
                    end_p = int(range_match.group(2))
                    if 1 <= start_p <= end_p:
                        page_range = f"{start_p}-{end_p}"
                        explicit.add("page_range")

            if "page_range" not in explicit:
                single_dot_match = re.search(
                    r"\b(?:sadece\s+|yalnızca\s+|yalnız\s+)?(\d+)\s*\.\s*sayfa\w*",
                    text,
                )
                if single_dot_match:
                    p_num = int(single_dot_match.group(1))
                    if p_num >= 1:
                        page_range = str(p_num)
                        explicit.add("page_range")
                else:
                    single_word_match = re.search(
                        r"\b(?:sadece\s+|yalnızca\s+)?sayfa\s+(\d+)\b",
                        text,
                    )
                    if single_word_match:
                        p_num = int(single_word_match.group(1))
                        if p_num >= 1:
                            page_range = str(p_num)
                            explicit.add("page_range")

            if "page_range" not in explicit and re.search(
                r"\b(?:tüm\s+sayfalar\w*|tum\s+sayfalar\w*|bütün\s+sayfalar\w*|butun\s+sayfalar\w*|sayfaların\s+(?:hepsi\w*|tamamı\w*|tümü\w*))\b",
                text,
            ):
                page_range = "all"
                explicit.add("page_range")

    # --- 6. V2 PARAMETERS ---
    v2_vals, v2_explicit = _detect_v2_params(text)
    explicit |= v2_explicit

    return {
        "action": action,
        "target": target,
        "duration_minutes": duration_minutes,
        "copies": copies,
        "color": color,
        "duplex": duplex,
        "page_range": page_range,
        "orientation": orientation,
        **v2_vals,
    }, explicit


def normalize_print_settings(
    raw: dict[str, Any] | None,
    fallback_prompt: str = "",
    *,
    include_v2: bool = False,
) -> dict[str, Any]:
    """
    Validate and normalize raw dictionary into strict ZeroPrint NLP print schema.

    Guarantees valid types and bounds for:
    - action: str ("set_settings", "print_job", "start_autopilot", "stop_autopilot")
    - target: str | None ("next", "all", or job identifier / index)
    - duration_minutes: int | None (1..720 or None)
    - copies: int (1..99, default 1)
    - color: bool (default False)
    - duplex: bool (default True)
    - page_range: str ("all", "odd", "even", or valid numeric spec, default "all")
    - orientation: str ("portrait" or "landscape", default "portrait")
    And when v2 keys are present or `include_v2=True`:
    - paper_size: str ("A4" or "A3", default "A4")
    - nup: int (1, 2, or 4, default 1)
    - rotation: int (0, 90, 180, or 270, default 0)
    - image_filter: str ("original", "bw_binarize", "grayscale", "color_enhanced", default "original")
    """
    fallback = (
        parse_turkish_print_command_fallback(fallback_prompt, include_v2=include_v2)
        if fallback_prompt.strip()
        else {
            "action": "set_settings",
            "target": None,
            "duration_minutes": None,
            "copies": 1,
            "color": False,
            "duplex": True,
            "page_range": "all",
            "orientation": "portrait",
            **(
                {
                    "paper_size": "A4",
                    "nup": 1,
                    "rotation": 0,
                    "image_filter": "original",
                }
                if include_v2
                else {}
            ),
        }
    )

    raw_has_v2 = isinstance(raw, dict) and any(
        k in raw for k in ("paper_size", "nup", "rotation", "image_filter")
    )
    fallback_has_v2 = any(
        k in fallback for k in ("paper_size", "nup", "rotation", "image_filter")
    )
    emit_v2 = include_v2 or raw_has_v2 or fallback_has_v2

    if not isinstance(raw, dict):
        result = {
            "action": fallback["action"],
            "target": fallback["target"],
            "duration_minutes": fallback["duration_minutes"],
            "copies": fallback["copies"],
            "color": fallback["color"],
            "duplex": fallback["duplex"],
            "page_range": fallback["page_range"],
            "orientation": fallback["orientation"],
        }
        if emit_v2:
            result.update(
                {
                    "paper_size": fallback.get("paper_size", "A4"),
                    "nup": fallback.get("nup", 1),
                    "rotation": fallback.get("rotation", 0),
                    "image_filter": fallback.get("image_filter", "original"),
                }
            )
        return result

    # 1. action
    raw_action = raw.get("action", fallback.get("action", "set_settings"))
    if isinstance(raw_action, str):
        act_low = _turkish_lower(raw_action.strip())
        if act_low in VALID_ACTIONS:
            action = act_low
        elif act_low in ("print", "print_queue", "yazdir", "bas"):
            action = "print_job"
        elif act_low in ("start_auto", "autopilot_start", "autopilot_on", "otopilot"):
            action = "start_autopilot"
        elif act_low in ("stop_auto", "autopilot_stop", "autopilot_off"):
            action = "stop_autopilot"
        else:
            action = fallback.get("action", "set_settings")
    else:
        action = fallback.get("action", "set_settings")

    # 2. target
    raw_target = raw.get("target", fallback.get("target"))
    if raw_target is not None:
        target_str = str(raw_target).strip()
        target: str | None = target_str if target_str else None
    else:
        target = fallback.get("target")

    # 3. duration_minutes
    raw_dur = raw.get("duration_minutes", fallback.get("duration_minutes"))
    duration_minutes: int | None = None
    if raw_dur is not None:
        try:
            dur_int = int(raw_dur)
            duration_minutes = max(1, min(720, dur_int))
        except (ValueError, TypeError):
            duration_minutes = fallback.get("duration_minutes")

    # 4. copies (int, clamped 1..99)
    raw_copies = raw.get("copies", fallback["copies"])
    try:
        if isinstance(raw_copies, bool):
            copies = fallback["copies"]
        else:
            copies = int(raw_copies)
    except (ValueError, TypeError):
        copies = fallback["copies"]
    copies = max(1, min(99, copies))

    # 5. color (bool)
    raw_color = raw.get("color", fallback["color"])
    if isinstance(raw_color, bool):
        color = raw_color
    elif isinstance(raw_color, str):
        c_low = _turkish_lower(raw_color.strip())
        if c_low in ("true", "1", "yes", "evet", "renkli", "color"):
            color = True
        elif c_low in ("false", "0", "no", "hayır", "hayir", "siyah-beyaz", "sb", "bw"):
            color = False
        else:
            color = fallback["color"]
    elif isinstance(raw_color, (int, float)):
        color = bool(raw_color)
    else:
        color = fallback["color"]

    # 6. duplex (bool)
    raw_duplex = raw.get("duplex", fallback["duplex"])
    if isinstance(raw_duplex, bool):
        duplex = raw_duplex
    elif isinstance(raw_duplex, str):
        d_low = _turkish_lower(raw_duplex.strip())
        if d_low in (
            "true",
            "1",
            "yes",
            "evet",
            "duplex",
            "arkalı önlü",
            "çift taraflı",
        ):
            duplex = True
        elif d_low in ("false", "0", "no", "hayır", "hayir", "simplex", "tek yüz"):
            duplex = False
        else:
            duplex = fallback["duplex"]
    elif isinstance(raw_duplex, (int, float)):
        duplex = bool(raw_duplex)
    else:
        duplex = fallback["duplex"]

    if fallback_prompt.strip() and not duplex and fallback.get("duplex") is True:
        duplex = True

    # 7. page_range (str)
    raw_range = raw.get("page_range", fallback["page_range"])
    page_range = fallback["page_range"]
    if (
        isinstance(raw_range, int)
        and not isinstance(raw_range, bool)
        and raw_range >= 1
    ):
        page_range = str(raw_range)
    elif isinstance(raw_range, str):
        cand = _turkish_lower(raw_range.strip())
        if cand in ("", "all", "tümü", "tumu", "hepsi", "tamamı"):
            page_range = "all"
        elif cand in ("odd", "tek", "tekler", "tek sayfalar"):
            page_range = "odd"
        elif cand in ("even", "çift", "cift", "çiftler", "çift sayfalar"):
            page_range = "even"
        elif _VALID_PAGE_RANGE_RE.match(cand):
            parts = []
            valid_spec = True
            for tok in cand.split(","):
                tok = tok.strip()
                if "-" in tok:
                    ab = [x.strip() for x in tok.split("-")]
                    if len(ab) == 2 and ab[0].isdigit() and ab[1].isdigit():
                        a, b = int(ab[0]), int(ab[1])
                        if 1 <= a <= b:
                            parts.append(f"{a}-{b}")
                        else:
                            valid_spec = False
                    else:
                        valid_spec = False
                elif tok.isdigit() and int(tok) >= 1:
                    parts.append(str(int(tok)))
                else:
                    valid_spec = False
            if valid_spec and parts:
                page_range = ",".join(parts)

    # 8. orientation (str: "portrait" | "landscape")
    raw_orient = raw.get("orientation", fallback["orientation"])
    orientation = fallback["orientation"]
    if isinstance(raw_orient, str):
        o_low = _turkish_lower(raw_orient.strip())
        if o_low in ("landscape", "yatay", "yan", "enine"):
            orientation = "landscape"
        elif o_low in ("portrait", "dikey", "dik", "boyuna", "auto"):
            orientation = "portrait"

    normalized: dict[str, Any] = {
        "action": action,
        "target": target,
        "duration_minutes": duration_minutes,
        "copies": copies,
        "color": color,
        "duplex": duplex,
        "page_range": page_range,
        "orientation": orientation,
    }

    if emit_v2:
        normalized["paper_size"] = _normalize_paper_size(
            raw.get("paper_size", fallback.get("paper_size", "A4")),
            default=fallback.get("paper_size", "A4"),
        )
        normalized["nup"] = _normalize_nup(
            raw.get("nup", fallback.get("nup", 1)),
            default=fallback.get("nup", 1),
        )
        normalized["rotation"] = _normalize_rotation(
            raw.get("rotation", fallback.get("rotation", 0)),
            default=fallback.get("rotation", 0),
        )
        normalized["image_filter"] = _normalize_image_filter(
            raw.get("image_filter", fallback.get("image_filter", "original")),
            default=fallback.get("image_filter", "original"),
        )

    return normalized


def parse_turkish_print_command_fallback(
    prompt: str,
    *,
    include_v2: bool = False,
) -> dict[str, Any]:
    """
    Deterministic rule-based Turkish NLP fallback parser for print commands and settings.

    Returns v1 fields (`action`, `target`, `duration_minutes`, `copies`, `color`,
    `duplex`, `page_range`, `orientation`, `source="fallback"`), and includes v2 fields
    (`paper_size`, `nup`, `rotation`, `image_filter`) when any v2 setting is detected
    or `include_v2=True`.
    """
    params, explicit = _extract_all_params(prompt)
    result: dict[str, Any] = {
        "action": params["action"],
        "target": params["target"],
        "duration_minutes": params["duration_minutes"],
        "copies": params["copies"],
        "color": params["color"],
        "duplex": params["duplex"],
        "page_range": params["page_range"],
        "orientation": params["orientation"],
        "source": "fallback",
    }
    if include_v2 or (explicit & {"paper_size", "nup", "rotation", "image_filter"}):
        result["paper_size"] = params["paper_size"]
        result["nup"] = params["nup"]
        result["rotation"] = params["rotation"]
        result["image_filter"] = params["image_filter"]
    return result


# ---------------------------------------------------------------------------
# Phase 2: Multi-clause splitter, Target Resolver & Fuzzy Filename Matcher
# ---------------------------------------------------------------------------


def _clause_has_explicit_target(
    segment: str,
    files: list[dict[str, Any]] | None = None,
) -> bool:
    """Return True if `segment` references a file target or a queue/autopilot command."""
    low = _turkish_lower(segment).strip()
    if not low:
        return False

    action, _, _ = _extract_action_and_target(low)
    if action != "set_settings":
        return True

    masked = _PAGE_PHRASE_MASK_RE.sub(" ", low)

    # 1. "All" targets
    if re.search(
        r"\b(?:hepsi(?:ni|ne)?|tümü(?:nü|ne)?|tumu(?:nu|ne)?|tamamı(?:nı|na)?|tamami(?:ni|na)?|(?:tüm|tum|bütün|butun)\s+dosyalar\w*)\b",
        masked,
    ):
        return True

    # 2. Positional / remaining / active targets
    if re.search(
        r"\b(?:ilk\w*|birinci\w*|ikinci\w*|üçüncü\w*|ucuncu\w*|dördüncü\w*|dorduncu\w*|beşinci\w*|besinci\w*"
        r"|altıncı\w*|altinci\w*|yedinci\w*|sekizinci\w*|dokuzuncu\w*|onuncu\w*"
        r"|son|sonuncu\w*|diğer\w*|diger\w*|geri\s+kalan\w*|kalanlar\w*|kalan\s+dosya\w*"
        r"|bu\s+dosya\w*|aktif(?:\s+dosya\w*)?|seçili(?:\s+dosya\w*)?|secili(?:\s+dosya\w*)?|bunu|buna)\b"
        r"|\b\d+\s*\.(?:(?=\s*(?:dosya|belge|pdf|resim|fotoğraf|fotograf|slayt|sunum|görsel|gorsel)\b)|\s*(?!\d|\w))"
        r"|\b\d+\s*['’]?(?:inci|ıncı|uncu|üncü|nci|ncı|yi|yı|yu|yü|si|sı)\b"
        r"|\bdosya\s+\d+\b",
        masked,
    ):
        return True

    # 3. File-type targets
    for _, pattern, _ in _FILE_TYPE_SPECS:
        if re.search(pattern, masked):
            return True

    # 4. Filename match against known files
    if files:
        query, _ = _extract_filename_query(masked)
        if query and _score_filenames(query, masked, files):
            return True

    return False


def _split_sentence_dots_and_semicolons(text: str) -> list[str]:
    """Split text by ';' and sentence-ending '.' while preserving extensions, decimals, and ordinals."""
    # Protect file extensions, decimals, and numeric ordinals before splitting
    protected = re.sub(
        r"\.(?=(?:pdf|docx?|pptx?|png|jpe?g|webp)\b)",
        "__DOT_EXT__",
        text,
        flags=re.IGNORECASE,
    )
    protected = re.sub(r"(?<=\d)\.", "__DOT_NUM__", protected)

    # Split on ';' or sentence-ending '.' (followed by whitespace or end)
    raw_parts = re.split(r";|\.(?=\s+\S|$)", protected)
    restored: list[str] = []
    for idx, part in enumerate(raw_parts):
        clean = part.replace("__DOT_EXT__", ".").replace("__DOT_NUM__", ".").strip()
        if idx > 0:
            clean = re.sub(
                r"^(?:bir\s+de|ayrıca|ayrica|sonra|ama|ve)\s+",
                "",
                clean,
                flags=re.IGNORECASE,
            ).strip()
        if clean:
            restored.append(clean)
    return restored


def _tokenize_conjunction_delimiters(clause: str) -> list[str]:
    """Split a clause into alternating [segment, delimiter, segment, ...] without splitting numeric page lists."""
    delim_re = re.compile(
        r"(\s*,\s*(?:(?:bir\s+de|ayrıca|ayrica|sonra|ama|ve)\s+)?|\s+(?:bir\s+de|ayrıca|ayrica|sonra|ama|ve)\s+)",
        re.IGNORECASE,
    )
    tokens: list[str] = []
    pos = 0
    for match in delim_re.finditer(clause):
        sep = match.group(1)
        left_so_far = clause[pos : match.start()]
        right_rest = clause[match.end() :]

        # Protect numeric page lists like "1, 3, 5" or "1-2, 4"
        if "," in sep and sep.strip() == ",":
            left_full = clause[: match.start()].rstrip()
            right_clean = right_rest.lstrip()
            ends_with_num = bool(
                re.search(r"(?<!dosya\s)\b\d+$", left_full, re.IGNORECASE)
            )
            starts_with_ordinal_file = bool(
                re.match(
                    r"^\d+\s*(?:\.\s*(?:dosya|pdf|resim|foto|belge|slayt|sunum|görsel|gorsel)?(?!\d|\w)|['’]?(?:inci|ıncı|uncu|üncü|nci|ncı|yi|yı|yu|yü|si|sı)\b)",
                    right_clean,
                    re.IGNORECASE,
                )
            )
            starts_with_num = bool(re.match(r"^\d+\b", right_clean))
            if ends_with_num and starts_with_num and not starts_with_ordinal_file:
                continue

        tokens.append(left_so_far)
        tokens.append(sep)
        pos = match.end()

    tokens.append(clause[pos:])
    return tokens


def _clause_has_setting_or_action(segment: str) -> bool:
    """Return True if `segment` expresses at least one print setting or queue/autopilot action."""
    params, delta = _extract_clause_delta_settings(segment)
    return bool(delta) or params["action"] != "set_settings"


def split_nlp_clauses(
    prompt: str,
    files: list[dict[str, Any]] | None = None,
) -> list[str]:
    """
    Split a multi-instruction Turkish prompt into individual clauses.

    Splits on ';', sentence-ending '.' (preserving file extensions, decimals, and
    numeric ordinals), and on ',', 've', 'ayrıca', 'sonra', 'bir de', 'ama' ONLY
    when the current segment already carries a setting/action and the next segment
    introduces a distinct file target or queue/autopilot action.
    """
    clean = (prompt or "").strip()
    if not clean:
        return []

    clauses: list[str] = []
    for base_part in _split_sentence_dots_and_semicolons(clean):
        tokens = _tokenize_conjunction_delimiters(base_part)
        if len(tokens) == 1:
            clauses.append(base_part)
            continue

        current = tokens[0]
        idx = 1
        while idx < len(tokens):
            sep = tokens[idx]
            next_seg = tokens[idx + 1] if idx + 1 < len(tokens) else ""
            if _clause_has_setting_or_action(current) and _clause_has_explicit_target(
                next_seg, files=files
            ):
                if current.strip():
                    clauses.append(current.strip())
                current = next_seg
            else:
                current = f"{current}{sep}{next_seg}"
            idx += 2

        if current.strip():
            clauses.append(current.strip())

    return clauses


def _strip_tr_case_suffix(word: str) -> tuple[str, bool]:
    """Strip common Turkish inflectional suffixes and report whether the word is plural."""
    is_plural = False
    w = word
    if "'" in w or "’" in w:
        w = re.split(r"['’]", w, maxsplit=1)[0]

    for pl_suf in ("lari", "leri", "lara", "lere", "lar", "ler"):
        if len(w) > len(pl_suf) + 2 and w.endswith(pl_suf):
            is_plural = True
            w = w[: -len(pl_suf)]
            break

    suffixes = (
        "nini",
        "nunu",
        "ndan",
        "nden",
        "nda",
        "nde",
        "ini",
        "unu",
        "sin",
        "sun",
        "yi",
        "yu",
        "ya",
        "ye",
        "si",
        "su",
        "nu",
        "ni",
        "na",
        "ne",
        "dan",
        "den",
        "tan",
        "ten",
        "da",
        "de",
        "ta",
        "te",
        "un",
        "in",
        "i",
        "u",
        "a",
        "e",
    )
    for suf in suffixes:
        if len(w) >= len(suf) + 3 and w.endswith(suf):
            w = w[: -len(suf)]
            break

    return w, is_plural


def _extract_filename_query(clause: str) -> tuple[str, bool]:
    """Extract cleaned ASCII query tokens and plurality flag from a clause."""
    cleaned = _PAGE_PHRASE_MASK_RE.sub(" ", _turkish_lower(clause))
    # Mask explicit numeric / setting / abbreviation expressions before tokenizing
    cleaned = re.sub(
        r"\b\d+\s*(?:['’]?(?:şer|ser|er|ar))?\s*(?:kopya|adet|tane|nüsha|nusha|sefer|defa|kez|çıktı|cikti)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"\bs\s*[/\-]\s*b\b", " ", cleaned)
    cleaned = re.sub(r"\b[124]\s*['’]?\s*(?:li|lı|lu|lü)\w*\b", " ", cleaned)
    cleaned = re.sub(r"\b[124]\s*[-–]?\s*up\b", " ", cleaned)
    cleaned = re.sub(r"\b\d+\s*(?:°|derece)\b", " ", cleaned)
    cleaned = re.sub(
        r"\b\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)+\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"\b\d+\s*[-–]\s*\d+\b", " ", cleaned)
    cleaned = re.sub(r"\bsayfa\s+\d+\b", " ", cleaned)
    cleaned = re.sub(r"\b\d+\s*\.(?!\d|\w)", " ", cleaned)

    ascii_text = _normalize_tr_ascii(cleaned)
    raw_words = re.findall(r"[a-z0-9_.'’\-]+", ascii_text)

    kept: list[str] = []
    is_plural = False
    for raw_w in raw_words:
        w = raw_w.strip("._-'’")
        if not w:
            continue
        if w in _FILENAME_STOPWORDS:
            if w in ("dosyalar", "dosyalari", "hepsi", "hepsini"):
                is_plural = True
            continue
        # Strip Turkish suffix for stopword check as well
        root, word_plural = _strip_tr_case_suffix(w)
        if root in _FILENAME_STOPWORDS:
            if word_plural:
                is_plural = True
            continue
        if word_plural:
            is_plural = True
        kept.append(w)

    return " ".join(kept).strip(), is_plural


def _score_filenames(
    query: str,
    raw_clause: str,
    files: list[dict[str, Any]],
) -> list[tuple[float, dict[str, Any]]]:
    """Score each file in `files` against `query` and `raw_clause` using fuzzy Turkish matching."""
    if not query and not raw_clause:
        return []

    clause_ascii = _normalize_tr_ascii(raw_clause)
    q_words = [w for w in query.split() if w]
    q_roots = [_strip_tr_case_suffix(w)[0] for w in q_words]
    q_roots_ge2 = [qr for qr in q_roots if len(qr) >= 2]
    q_raw_norm = " ".join(re.sub(r"[^a-z0-9]+", " ", query).split())
    q_root_norm = " ".join(re.sub(r"[^a-z0-9]+", " ", " ".join(q_roots)).split())
    q_compact = q_root_norm.replace(" ", "")
    q_raw_compact = q_raw_norm.replace(" ", "")

    if len(q_compact) < 2 and len(q_raw_compact) < 2:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    for pos, item in enumerate(files):
        filename = str(item.get("filename") or "")
        fn_ascii = _normalize_tr_ascii(filename)
        stem = os.path.splitext(filename)[0]
        stem_ascii = _normalize_tr_ascii(stem)
        stem_words = [t for t in re.split(r"[^a-z0-9]+", stem_ascii) if t]
        stem_norm = " ".join(stem_words)
        stem_compact = stem_norm.replace(" ", "")

        best_score = 0.0

        # 1. Literal filename (with extension) mentioned in clause
        if fn_ascii and re.search(
            rf"(?<![a-z0-9]){re.escape(fn_ascii)}(?![a-z0-9])", clause_ascii
        ):
            best_score = 1.0
        else:
            # 2. Exact stem match
            if stem_norm and (
                q_raw_norm == stem_norm
                or q_root_norm == stem_norm
                or q_compact == stem_compact
            ):
                best_score = 0.98
            # 3. Substring / prefix match across stem tokens (requires >= 3 chars and non-empty >=2-char roots)
            elif (
                stem_compact
                and len(q_compact) >= 3
                and (
                    q_compact in stem_compact
                    or (len(q_raw_compact) >= 3 and q_raw_compact in stem_compact)
                    or (
                        bool(q_roots_ge2)
                        and all(
                            any(sw.startswith(qr) or qr in sw for sw in stem_words)
                            for qr in q_roots_ge2
                        )
                    )
                )
            ):
                coverage = len(q_compact) / max(len(stem_compact), 1)
                best_score = max(best_score, 0.84 + 0.12 * min(1.0, coverage))

            # 4. SequenceMatcher fuzzy similarity >= 0.72
            if best_score < 0.72 and stem_compact and len(q_compact) >= 3:
                ratio_root = difflib.SequenceMatcher(
                    None, q_compact, stem_compact
                ).ratio()
                ratio_raw = (
                    difflib.SequenceMatcher(None, q_raw_compact, stem_compact).ratio()
                    if len(q_raw_compact) >= 3
                    else 0.0
                )
                token_ratios = [
                    difflib.SequenceMatcher(None, qr, sw).ratio()
                    for qr in q_roots
                    for sw in stem_words
                    if len(qr) >= 3
                ]
                best_fuzzy = max([ratio_root, ratio_raw, *token_ratios])
                if best_fuzzy >= 0.72:
                    best_score = max(best_score, best_fuzzy)

        if best_score >= 0.72:
            scored.append((best_score, {**item, "_pos": pos}))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["_pos"]))
    return scored


def _file_matches_extensions(
    item: dict[str, Any], type_key: str, exts: frozenset[str]
) -> bool:
    """Check whether a file context item matches the given type category."""
    filename = str(item.get("filename") or "").lower().strip()
    ext = os.path.splitext(filename)[1]
    if type_key == "image" and item.get("is_image") is True:
        return True
    return ext in exts


def _extract_positional_slots(masked_text: str) -> list[tuple[str, int | None]]:
    """Extract all positional slots ('last' or 0-based index) in order of appearance."""
    found: list[tuple[int, str, int | None]] = []

    for m in re.finditer(r"\b(?:son|sonuncu\w*)\b", masked_text):
        found.append((m.start(), "last", None))

    for word, idx in sorted(_ORDINAL_WORDS.items(), key=lambda x: -len(x[0])):
        for m in re.finditer(rf"\b{re.escape(word)}\b", masked_text):
            found.append((m.start(), "pos", idx))

    for m in re.finditer(
        r"\b(\d+)\s*(?:\.(?:(?=\s*(?:dosya|belge|pdf|resim|fotoğraf|fotograf|slayt|sunum|görsel|gorsel)\b)|(?![\d\w]))"
        r"|['’]?(?:inci|ıncı|uncu|üncü|nci|ncı|yi|yı|yu|yü|si|sı)\b)",
        masked_text,
    ):
        pos = int(m.group(1)) - 1
        if pos >= 0:
            found.append((m.start(), "pos", pos))

    for m in re.finditer(r"\bdosya\s+(\d+)\b", masked_text):
        pos = int(m.group(1)) - 1
        if pos >= 0:
            found.append((m.start(), "pos", pos))

    found.sort(key=lambda item: item[0])
    slots: list[tuple[str, int | None]] = []
    for _, kind, val in found:
        if (kind, val) not in slots:
            slots.append((kind, val))
    return slots


def _resolve_active_file_index(
    files: list[dict[str, Any]],
    active_index: int | None,
) -> int:
    """Resolve valid active file index from `files`, defaulting to the first item."""
    if not files:
        return 0
    valid_indices = [int(f.get("index", pos)) for pos, f in enumerate(files)]
    if active_index is not None and active_index in valid_indices:
        return active_index
    return valid_indices[0]


def resolve_target_files(
    clause: str,
    files: list[dict[str, Any]],
    active_index: int | None = None,
    previously_targeted: set[int] | None = None,
) -> dict[str, Any]:
    """
    Resolve which uploaded files a Turkish NLP clause targets.

    Priority order:
    1. All ("hepsi", "tümü", "tüm dosyalar", "bütün dosyalar", "tamamı")
    2. Remaining / Active / Positional ("diğerleri", "bu dosya", "ilk", "ikinci", "son", etc.)
    3. File type / extension ("fotoğraflar", "pdf'ler", "sunumlar", "word", etc.)
    4. Turkish fuzzy filename matching (with ambiguity detection for singular queries)
    5. Fallback to `active_index` (or index 0)
    """
    if not files:
        return {
            "target_type": "active",
            "target_indices": [],
            "target_ids": [],
            "ambiguous": False,
            "query": None,
            "candidates": [],
        }

    file_by_index = {int(f.get("index", pos)): f for pos, f in enumerate(files)}
    all_indices = [int(f.get("index", pos)) for pos, f in enumerate(files)]
    resolved_active = _resolve_active_file_index(files, active_index)
    low = _turkish_lower(clause or "").strip()
    masked = _PAGE_PHRASE_MASK_RE.sub(" ", low)

    def _pack(
        target_type: str,
        indices: list[int],
        *,
        ambiguous: bool = False,
        query: str | None = None,
        candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ids = [file_by_index[idx].get("id") for idx in indices if idx in file_by_index]
        return {
            "target_type": target_type,
            "target_indices": indices,
            "target_ids": ids,
            "ambiguous": ambiguous,
            "query": query,
            "candidates": candidates or [],
        }

    # 1. ALL
    if re.search(
        r"\b(?:hepsi(?:ni|ne)?|tümü(?:nü|ne)?|tumu(?:nu|ne)?|tamamı(?:nı|na)?|tamami(?:ni|na)?|(?:tüm|tum|bütün|butun)\s+dosyalar\w*)\b",
        masked,
    ):
        return _pack("all", all_indices)

    # 2a. REMAINING ("diğerleri", "geri kalan", "kalanlar")
    if re.search(
        r"\b(?:diğerleri\w*|digerleri\w*|diğer\s+dosyalar\w*|diger\s+dosyalar\w*|geri\s+kalan\w*|kalanlar\w*|kalan\s+dosyalar\w*)\b",
        masked,
    ):
        excluded = previously_targeted if previously_targeted else {resolved_active}
        remaining = [idx for idx in all_indices if idx not in excluded]
        return _pack("remaining", remaining)

    # 2b. ACTIVE ("bu dosya", "aktif", "seçili", "bunu")
    if re.search(
        r"\b(?:bu\s+dosya\w*|aktif(?:\s+dosya\w*)?|seçili(?:\s+dosya\w*)?|secili(?:\s+dosya\w*)?|bunu|buna)\b",
        masked,
    ):
        return _pack("active", [resolved_active])

    # Check if positional qualifiers and/or a file type exist (e.g., "ilk pdf'i", "2. ve 3. dosyayı")
    pos_slots = _extract_positional_slots(masked)
    matched_type_key: str | None = None
    matched_type_indices: list[int] = []
    for type_key, pattern, exts in _FILE_TYPE_SPECS:
        if re.search(pattern, masked):
            matched_type_key = type_key
            matched_type_indices = [
                int(f.get("index", pos))
                for pos, f in enumerate(files)
                if _file_matches_extensions(f, type_key, exts)
            ]
            break

    # 2c. POSITIONAL (with optional type filter like "ilk pdf'i", or multiple slots like "2. ve 3. dosyayı")
    if pos_slots:
        pool = matched_type_indices if matched_type_key is not None else all_indices
        if not pool:
            return _pack("index", [])
        selected: list[int] = []
        for pos_kind, pos_val in pos_slots:
            if pos_kind == "last":
                cand_idx = pool[-1]
            else:
                assert pos_val is not None
                if not (0 <= pos_val < len(pool)):
                    continue
                cand_idx = pool[pos_val]
            if cand_idx not in selected:
                selected.append(cand_idx)
        return _pack("index", selected)

    # 3. TYPE / EXTENSION
    if matched_type_key is not None:
        return _pack("type", matched_type_indices)

    # 4. TURKISH FUZZY FILENAME MATCHING
    query, is_plural = _extract_filename_query(clause)
    scored = _score_filenames(query, clause, files)
    if scored:
        top_score = scored[0][0]
        if len(scored) == 1:
            chosen = scored[0][1]
            return _pack("filename", [int(chosen.get("index", chosen["_pos"]))])

        second_score = scored[1][0]
        if top_score >= 0.97 and second_score < 0.95:
            chosen = scored[0][1]
            return _pack("filename", [int(chosen.get("index", chosen["_pos"]))])

        close_matches = [item for score, item in scored if top_score - score <= 0.15]
        if len(close_matches) > 1:
            close_indices = [int(m.get("index", m["_pos"])) for m in close_matches]
            if is_plural:
                return _pack("filename", close_indices)
            candidates = [
                {
                    "index": int(m.get("index", m["_pos"])),
                    "id": m.get("id"),
                    "filename": m.get("filename"),
                }
                for m in close_matches
            ]
            return _pack(
                "filename",
                [],
                ambiguous=True,
                query=query,
                candidates=candidates,
            )

        chosen = scored[0][1]
        return _pack("filename", [int(chosen.get("index", chosen["_pos"]))])

    # 5. DEFAULT ACTIVE FILE
    return _pack("active", [resolved_active])


# ---------------------------------------------------------------------------
# Phase 2: Context-Aware Multi-File Orchestration & Ollama Integration
# ---------------------------------------------------------------------------


def _extract_clause_delta_settings(
    clause: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (full_params, sparse_delta_settings) for a single NLP clause."""
    params, explicit = _extract_all_params(clause)
    setting_keys = (
        "copies",
        "color",
        "duplex",
        "page_range",
        "orientation",
        "paper_size",
        "nup",
        "rotation",
        "image_filter",
    )
    delta = {k: params[k] for k in setting_keys if k in explicit}
    return params, delta


def _merge_v2_summary(
    operations: list[dict[str, Any]],
    fallback_params: dict[str, Any],
) -> dict[str, Any]:
    """Compute top-level v1+v2 summary fields from operations preserving duplex=True default."""
    summary: dict[str, Any] = {
        "action": fallback_params.get("action", "set_settings"),
        "target": fallback_params.get("target"),
        "duration_minutes": fallback_params.get("duration_minutes"),
        "copies": 1,
        "color": False,
        "duplex": True,
        "page_range": "all",
        "orientation": "portrait",
        "paper_size": "A4",
        "nup": 1,
        "rotation": 0,
        "image_filter": "original",
    }

    if operations:
        summary["action"] = operations[0].get("action", summary["action"])
        summary["target"] = operations[0].get("target", summary["target"])
        summary["duration_minutes"] = operations[0].get(
            "duration_minutes", summary["duration_minutes"]
        )
        for op in operations:
            op_settings = op.get("settings") or {}
            for key, val in op_settings.items():
                if key in summary:
                    summary[key] = val
    else:
        for key in (
            "copies",
            "color",
            "duplex",
            "page_range",
            "orientation",
            "paper_size",
            "nup",
            "rotation",
            "image_filter",
        ):
            if key in fallback_params:
                summary[key] = fallback_params[key]

    return summary


def _parse_v2_fallback(
    prompt: str,
    files: list[dict[str, Any]],
    active_index: int | None = None,
) -> dict[str, Any]:
    """Deterministic v2 multi-file fallback parser."""
    clauses = split_nlp_clauses(prompt, files=files)
    if not clauses:
        clauses = [prompt] if prompt.strip() else []

    previously_targeted: set[int] = set()
    operations: list[dict[str, Any]] = []
    ambiguous = False
    clarification: dict[str, Any] | None = None
    last_params, _ = _extract_all_params(prompt)

    for clause in clauses:
        params, delta = _extract_clause_delta_settings(clause)
        last_params = params

        if params["action"] in ("start_autopilot", "stop_autopilot"):
            operations.append(
                {
                    "target_type": "all",
                    "target_indices": [],
                    "target_ids": [],
                    "action": params["action"],
                    "target": params["target"],
                    "duration_minutes": params["duration_minutes"],
                    "settings": {},
                }
            )
            continue

        resolved = resolve_target_files(
            clause,
            files=files,
            active_index=active_index,
            previously_targeted=previously_targeted,
        )
        if resolved["ambiguous"]:
            ambiguous = True
            clarification = {
                "message": "Birden fazla dosya eşleşti. Hangi dosyayı kastettiniz?",
                "query": resolved["query"],
                "candidates": resolved["candidates"],
                "pending_action": params["action"],
                "pending_settings": delta,
            }
            continue

        previously_targeted.update(resolved["target_indices"])
        operations.append(
            {
                "target_type": resolved["target_type"],
                "target_indices": resolved["target_indices"],
                "target_ids": resolved["target_ids"],
                "action": params["action"],
                "target": params["target"],
                "duration_minutes": params["duration_minutes"],
                "settings": delta,
            }
        )

    summary = _merge_v2_summary(operations, last_params)
    if ambiguous and clarification and not operations:
        for k, v in (clarification.get("pending_settings") or {}).items():
            if k in summary:
                summary[k] = v

    return {
        **summary,
        "ambiguous": ambiguous,
        "clarification": clarification,
        "operations": operations,
        "source": "fallback",
    }


def _build_v2_ollama_messages(
    prompt: str,
    files: list[dict[str, Any]],
    active_index: int | None,
) -> list[dict[str, str]]:
    """Construct Ollama system + user messages with injected file context table."""
    resolved_active = _resolve_active_file_index(files, active_index)
    lines = [
        f"Aktif dosya indeksi (active_index): {resolved_active}",
        "Yüklü dosyalar:",
    ]
    for pos, item in enumerate(files):
        idx = int(item.get("index", pos))
        fn = item.get("filename", f"dosya_{idx}")
        is_img = item.get("is_image")
        curr = json.dumps(item.get("current_settings") or {}, ensure_ascii=False)
        lines.append(
            f"[{idx}] {fn} (id={item.get('id')}, is_image={is_img}, current={curr})"
        )
    lines.append(f"\nKullanıcı komutu: {prompt}")
    return [
        {"role": "system", "content": SYSTEM_PROMPT_V2_CONTEXT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def _normalize_delta_settings(
    raw_settings: Any,
    fallback_prompt: str,
) -> dict[str, Any]:
    """Validate sparse delta settings returned by Ollama for a single operation."""
    if not isinstance(raw_settings, dict):
        return {}
    allowed_keys = {
        "copies",
        "color",
        "duplex",
        "page_range",
        "orientation",
        "paper_size",
        "nup",
        "rotation",
        "image_filter",
    }
    subset = {
        k: v for k, v in raw_settings.items() if k in allowed_keys and v is not None
    }
    if not subset:
        return {}
    normalized_full = normalize_print_settings(
        subset, fallback_prompt=fallback_prompt, include_v2=True
    )
    return {k: normalized_full[k] for k in subset}


def _normalize_v2_ollama_output(
    raw: dict[str, Any],
    prompt: str,
    files: list[dict[str, Any]],
    active_index: int | None,
) -> dict[str, Any]:
    """Validate and clamp Ollama v2 response against file bounds and duplex rules."""
    fallback_v2 = _parse_v2_fallback(prompt, files=files, active_index=active_index)
    file_by_index = {int(f.get("index", pos)): f for pos, f in enumerate(files)}
    valid_indices = set(file_by_index.keys())
    resolved_active = _resolve_active_file_index(files, active_index)

    top_norm = normalize_print_settings(raw, fallback_prompt=prompt, include_v2=True)
    raw_ops = raw.get("operations")
    raw_ambiguous = bool(raw.get("ambiguous", False))

    if not isinstance(raw_ops, list) or (not raw_ops and not raw_ambiguous):
        return {
            **fallback_v2,
            **{
                k: top_norm[k]
                for k in (
                    "copies",
                    "color",
                    "duplex",
                    "page_range",
                    "orientation",
                    "paper_size",
                    "nup",
                    "rotation",
                    "image_filter",
                )
            },
            "source": "ollama",
        }

    norm_ops: list[dict[str, Any]] = []
    valid_target_types = {"all", "index", "remaining", "active", "type", "filename"}
    for op in raw_ops:
        if not isinstance(op, dict):
            continue
        op_action = op.get("action", top_norm["action"])
        if op_action not in VALID_ACTIONS:
            op_action = top_norm["action"]

        raw_indices = op.get("target_indices")
        clamped_indices: list[int] = []
        if isinstance(raw_indices, list):
            for val in raw_indices:
                if (
                    isinstance(val, int)
                    and not isinstance(val, bool)
                    and val in valid_indices
                    and val not in clamped_indices
                ):
                    clamped_indices.append(val)

        if not clamped_indices and op_action not in (
            "start_autopilot",
            "stop_autopilot",
        ):
            clamped_indices = [resolved_active] if valid_indices else []

        target_type = str(op.get("target_type") or "active").lower().strip()
        if target_type not in valid_target_types:
            target_type = "index" if clamped_indices else "active"

        op_delta = _normalize_delta_settings(op.get("settings"), fallback_prompt=prompt)
        norm_ops.append(
            {
                "target_type": target_type,
                "target_indices": clamped_indices,
                "target_ids": [file_by_index[idx].get("id") for idx in clamped_indices],
                "action": op_action,
                "target": op.get("target"),
                "duration_minutes": op.get("duration_minutes"),
                "settings": op_delta,
            }
        )

    clarification = None
    if raw_ambiguous and isinstance(raw.get("clarification"), dict):
        raw_clar = raw["clarification"]
        cand_list = []
        for cand in raw_clar.get("candidates") or []:
            if (
                isinstance(cand, dict)
                and isinstance(cand.get("index"), int)
                and cand["index"] in valid_indices
            ):
                f_item = file_by_index[cand["index"]]
                cand_list.append(
                    {
                        "index": cand["index"],
                        "id": f_item.get("id"),
                        "filename": f_item.get("filename"),
                    }
                )
        if cand_list:
            clarification = {
                "message": str(
                    raw_clar.get("message")
                    or "Birden fazla dosya eşleşti. Hangi dosyayı kastettiniz?"
                ),
                "query": raw_clar.get("query"),
                "candidates": cand_list,
                "pending_action": raw_clar.get("pending_action") or top_norm["action"],
                "pending_settings": _normalize_delta_settings(
                    raw_clar.get("pending_settings"), fallback_prompt=prompt
                ),
            }
        else:
            raw_ambiguous = False

    return {
        **top_norm,
        "ambiguous": raw_ambiguous,
        "clarification": clarification,
        "operations": norm_ops,
        "source": "ollama",
    }


def _extract_json_dict(raw_content: str) -> dict[str, Any]:
    """Extract and parse a JSON object from LLM text response."""
    content = (raw_content or "").strip()
    if not content:
        raise ValueError("Empty LLM response")

    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.IGNORECASE)
        content = re.sub(r"\s*```$", "", content)
        content = content.strip()

    try:
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(content[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Response does not contain a valid JSON object")


def _resolve_ollama_config(
    model: str | None,
    ollama_url: str | None,
    timeout: float | None,
) -> tuple[str, str, float]:
    """Resolve model, local Ollama URL, and timeout from args or env vars."""
    target_model = (
        model
        or os.environ.get("ZEROPRINT_OLLAMA_MODEL", "").strip()
        or DEFAULT_OLLAMA_MODEL
    )
    target_url = (
        ollama_url
        or os.environ.get("ZEROPRINT_OLLAMA_URL", "").strip()
        or DEFAULT_OLLAMA_URL
    )
    req_timeout = (
        timeout
        if timeout is not None
        else float(os.environ.get("ZEROPRINT_OLLAMA_TIMEOUT", DEFAULT_OLLAMA_TIMEOUT))
    )
    return target_model, target_url, req_timeout


def _is_offline_mode() -> bool:
    """Return True if ZEROPRINT_NLP_OFFLINE forces deterministic local fallback."""
    return os.environ.get("ZEROPRINT_NLP_OFFLINE", "").strip() in ("1", "true", "yes")


def _run_fallback(
    prompt: str,
    files: list[dict[str, Any]] | None,
    active_index: int | None,
) -> dict[str, Any]:
    """Dispatch to v1 or v2 deterministic fallback depending on `files` context."""
    if files is not None:
        return _parse_v2_fallback(prompt, files=files, active_index=active_index)
    return parse_turkish_print_command_fallback(prompt)


def _normalize_ollama_result(
    parsed_raw: dict[str, Any],
    clean_prompt: str,
    files: list[dict[str, Any]] | None,
    active_index: int | None,
) -> dict[str, Any]:
    """Normalize Ollama JSON response for v1 (files=None) or v2 (files provided)."""
    if files is not None:
        return _normalize_v2_ollama_output(
            parsed_raw, prompt=clean_prompt, files=files, active_index=active_index
        )
    normalized = normalize_print_settings(parsed_raw, fallback_prompt=clean_prompt)
    normalized["source"] = "ollama"
    return normalized


def parse_print_command(
    user_text: str,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout: float | None = None,
    files: list[dict[str, Any]] | None = None,
    active_index: int | None = None,
) -> dict[str, Any]:
    """
    Synchronous NLP print command parser using local Ollama with rule-based fallback.

    First attempts `ollama.chat` (if the `ollama` package is installed) or a local
    HTTP POST to `http://localhost:11434/api/chat`. If Ollama is unavailable or
    returns invalid output, falls back deterministically.
    """
    clean_prompt = (user_text or "").strip()
    if not clean_prompt:
        return _run_fallback("", files=files, active_index=active_index)

    if _is_offline_mode():
        return _run_fallback(clean_prompt, files=files, active_index=active_index)

    target_model, target_url, req_timeout = _resolve_ollama_config(
        model, ollama_url, timeout
    )
    messages = (
        _build_v2_ollama_messages(clean_prompt, files=files, active_index=active_index)
        if files is not None
        else [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": clean_prompt},
        ]
    )

    # 1. Try optional `ollama` Python client if installed
    try:
        import ollama  # type: ignore[import-not-found]

        response = ollama.chat(
            model=target_model,
            format="json",
            messages=messages,
        )
        content = response["message"]["content"]
        parsed_raw = _extract_json_dict(content)
        return _normalize_ollama_result(
            parsed_raw,
            clean_prompt=clean_prompt,
            files=files,
            active_index=active_index,
        )
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.debug("ollama.chat failed, trying httpx/fallback: %s", exc)

    # 2. Try local Ollama HTTP API directly via httpx
    try:
        payload = {
            "model": target_model,
            "format": "json",
            "stream": False,
            "messages": messages,
        }
        with httpx.Client(timeout=req_timeout) as client:
            resp = client.post(target_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data.get("message", {}).get("content", "")
            parsed_raw = _extract_json_dict(content)
            return _normalize_ollama_result(
                parsed_raw,
                clean_prompt=clean_prompt,
                files=files,
                active_index=active_index,
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Local Ollama unreachable or returned invalid response (%s); using deterministic fallback.",
            type(exc).__name__,
        )
        return _run_fallback(clean_prompt, files=files, active_index=active_index)


async def parse_print_command_async(
    user_text: str,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout: float | None = None,
    files: list[dict[str, Any]] | None = None,
    active_index: int | None = None,
) -> dict[str, Any]:
    """
    Asynchronous NLP print command parser for FastAPI endpoints.

    Communicates exclusively with local `http://localhost:11434/api/chat` and
    seamlessly falls back to deterministic Turkish rule-based NLP if offline.
    """
    clean_prompt = (user_text or "").strip()
    if not clean_prompt:
        return _run_fallback("", files=files, active_index=active_index)

    if _is_offline_mode():
        return _run_fallback(clean_prompt, files=files, active_index=active_index)

    target_model, target_url, req_timeout = _resolve_ollama_config(
        model, ollama_url, timeout
    )
    messages = (
        _build_v2_ollama_messages(clean_prompt, files=files, active_index=active_index)
        if files is not None
        else [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": clean_prompt},
        ]
    )

    try:
        payload = {
            "model": target_model,
            "format": "json",
            "stream": False,
            "messages": messages,
        }
        async with httpx.AsyncClient(timeout=req_timeout) as client:
            resp = await client.post(target_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data.get("message", {}).get("content", "")
            parsed_raw = _extract_json_dict(content)
            return _normalize_ollama_result(
                parsed_raw,
                clean_prompt=clean_prompt,
                files=files,
                active_index=active_index,
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Async local Ollama call failed (%s); falling back to Turkish rule-based NLP.",
            type(exc).__name__,
        )
        return _run_fallback(clean_prompt, files=files, active_index=active_index)
