"""
ZeroPrint Natural Language Print Settings Parser (NLP-Baski-Terminali).

Translates natural language Turkish print instructions into structured print
parameters (`copies`, `color`, `duplex`, `page_range`, `orientation`).

Zero-Trace Compliance:
- Never communicates with external cloud LLM APIs.
- Queries only the local Ollama server (`http://localhost:11434`) when available.
- Automatically falls back to a deterministic rule-based Turkish NLP parser when
  Ollama is offline, unreachable, or returns malformed data.
"""

from __future__ import annotations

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
  "orientation": str ("portrait" veya "landscape", varsayılan: "portrait")
}

Kurallar:
- "Kuyruktaki ilk işi yazdır", "Sıradaki işi çıkar", "İlk işi bas" -> action: "print_job", target: "next"
- "Tüm kuyruğu yazdır", "Bekleyen tüm işleri bas", "Hepsini bas" -> action: "print_job", target: "all"
- "#ABC nolu işi yazdır", "3. işi yazdır" -> action: "print_job", target: "#ABC" veya "3"
- "Önümüzdeki 1 saat boyunca kuyruğa gelen işleri yazdır", "30 dakika boyunca gelen tüm işleri otomatik bas", "1 saat otomatik yazdır" -> action: "start_autopilot", duration_minutes: 60 (veya dakika)
- "Otopilotu durdur", "Otomatik yazdırmayı kapat" -> action: "stop_autopilot"
- Belirli yazdırma ayarları ("2 kopya renkli arkalı önlü", vs.) -> action: "set_settings"
- Baskı yüzü (duplex) belirtilmemişse varsayılan olarak HER ZAMAN true (arkalı önlü) olmalıdır. Yalnızca kullanıcı açıkça "tek yüz", "tek taraflı", "tek yönlü", "simplex", "ön yüz" veya "arkalı önlü olmasın" dediğinde false yapılmalıdır.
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


def _turkish_lower(text: str) -> str:
    """Lowercase string preserving Turkish dotted/dotless I conventions."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def normalize_print_settings(
    raw: dict[str, Any] | None,
    fallback_prompt: str = "",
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
    """
    fallback = (
        parse_turkish_print_command_fallback(fallback_prompt)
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
        }
    )

    if not isinstance(raw, dict):
        return {
            "action": fallback["action"],
            "target": fallback["target"],
            "duration_minutes": fallback["duration_minutes"],
            "copies": fallback["copies"],
            "color": fallback["color"],
            "duplex": fallback["duplex"],
            "page_range": fallback["page_range"],
            "orientation": fallback["orientation"],
        }

    # 1. action
    raw_action = raw.get("action", fallback.get("action", "set_settings"))
    if isinstance(raw_action, str):
        act_low = _turkish_lower(raw_action.strip())
        if act_low in (
            "set_settings",
            "print_job",
            "start_autopilot",
            "stop_autopilot",
        ):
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

    # When fallback_prompt is provided and user did not specify simplex,
    # maintain default True (Arkalı Önlü) even if external LLM output was false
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
            # Normalize whitespace around commas and hyphens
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

    return {
        "action": action,
        "target": target,
        "duration_minutes": duration_minutes,
        "copies": copies,
        "color": color,
        "duplex": duplex,
        "page_range": page_range,
        "orientation": orientation,
    }


def parse_turkish_print_command_fallback(prompt: str) -> dict[str, Any]:
    """
    Deterministic rule-based Turkish NLP fallback parser for print commands and settings.

    Extracts:
    - action: "set_settings" | "print_job" | "start_autopilot" | "stop_autopilot"
    - target: "next" | "all" | job tag / id / index | None
    - duration_minutes: int | None (for autopilot)
    - copies: int (1..99, default 1)
    - color: bool (default False)
    - duplex: bool (default True)
    - page_range: str ("all", "odd", "even", "1-N", "A-B", "N", "1,3,5", default "all")
    - orientation: str ("portrait" or "landscape", default "portrait")
    - source: "fallback"
    """
    text = _turkish_lower(prompt or "").strip()

    action = "set_settings"
    target: str | None = None
    duration_minutes: int | None = None
    copies = 1
    color = False
    duplex = True
    page_range = "all"
    orientation = "portrait"

    if not text:
        return {
            "action": action,
            "target": target,
            "duration_minutes": duration_minutes,
            "copies": copies,
            "color": color,
            "duplex": duplex,
            "page_range": page_range,
            "orientation": orientation,
            "source": "fallback",
        }

    # --- A. DETECT STOP AUTOPILOT ---
    if re.search(
        r"\b(?:otopilot(?:u)?|otomatik\s+(?:yazdırma|yazdirma|baskı|baski)(?:yı|yi|ya|ye)?)\s*"
        r"(?:durdur|kapat|iptal|bitir|sonlandır|sonlandir|off)\b"
        r"|\b(?:durdur|kapat|iptal\s+et)\s+(?:otopilot(?:u)?|otomatik\s+(?:yazdırma|yazdirma|baskı|baski)(?:yı|yi|ya|ye)?)\b",
        text,
    ):
        action = "stop_autopilot"

    # --- B. DETECT START AUTOPILOT ---
    elif re.search(
        r"\b(?:otopilot(?:u)?\s*(?:başlat|baslat|aç|ac|devreye\s+al|etkinleştir|etkinlestir|aktif\s+et)"
        r"|otomatik\s+(?:yazdırma|yazdirma|baskı|baski)(?:yı|yi)?\s*(?:aç|ac|başlat|baslat|devreye\s+al|etkinleştir|etkinlestir|aktif\s+et))\b"
        r"|(?:(?:boyunca|kadar|süresince)\s+.*(?:otomatik\s*(?:yazdır|yazdir|bas)\b|kuyruğa\s+gelen|gelen\s+(?:tüm\s+)?işleri))"
        r"|(?:otomatik\s*(?:olarak\s*)?(?:yazdır|yazdir|bas|çıkar|cikar)\b)"
        r"|(?:(?:saat|dakika|dk)\s+boyunca\s+.*(?:yazdır|yazdir|bas)\b)",
        text,
    ):
        action = "start_autopilot"
        # Extract duration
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
        duration_minutes = max(1, min(720, duration))

    # --- C. DETECT QUEUE PRINT ACTIONS ---
    else:
        # 1. Print all queue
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
            action = "print_job"
            target = "all"
        else:
            # 2. Print next / first queue job (ensure not a page range like 'ilk 5 sayfa')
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
                action = "print_job"
                target = "next"
            else:
                # 3. Print specific job ID or index
                tag_match = re.search(
                    r"#([a-zA-Z0-9]+)\s*(?:nolu|numaralı|numarali)?\s*(?:işi|isi)?\s*(?:yazdır|yazdir|bas|çıkar|cikar)",
                    text,
                )
                if tag_match:
                    action = "print_job"
                    target = f"#{tag_match.group(1).upper()}"
                else:
                    index_match = re.search(
                        r"\b(\d+)\s*\.\s*(?:sıradaki\s+)?(?:işi|isi)\s*(?:yazdır|yazdir|bas|çıkar|cikar)",
                        text,
                    )
                    if index_match:
                        action = "print_job"
                        target = index_match.group(1)
                    else:
                        named_match = re.search(
                            r"\b([a-zA-Z0-9_-]{2,})\s+(?:nolu|numaralı|numarali)\s+işi\s*(?:yazdır|yazdir|bas|çıkar|cikar)",
                            text,
                        )
                        if named_match:
                            action = "print_job"
                            target = named_match.group(1).upper()

    # --- 1. COPIES ---
    # Check numeric before unit: "2 kopya", "3 adet", "5 tane", "2'şer kopya", "4 nüsha", "2 çıktı"
    num_copy_match = re.search(
        r"\b(\d+)\s*(?:['’]?(?:şer|ser|er|ar))?\s*(?:kopya|adet|tane|nüsha|nusha|sefer|defa|kez|çıktı|cikti)\b",
        text,
    )
    if not num_copy_match:
        # Check "kopya sayısı 3" / "kopya: 3" / "adet: 4"
        num_copy_match = re.search(
            r"\b(?:kopya|adet|nüsha|nusha)(?:\s+sayısı|\s+sayisi)?\s*[:=]?\s*(\d+)\b",
            text,
        )

    if num_copy_match:
        copies = max(1, min(99, int(num_copy_match.group(1))))
    else:
        # Check Turkish number words before kopya/adet/tane/nüsha/sefer/defa/kez/çıktı
        for word, val in sorted(_TURKISH_NUMBERS.items(), key=lambda x: -len(x[0])):
            pattern = (
                rf"\b{re.escape(word)}\s+"
                r"(?:kopya|adet|tane|nüsha|nusha|sefer|defa|kez|çıktı|cikti)\b"
            )
            if re.search(pattern, text):
                copies = max(1, min(99, val))
                break
        else:
            # Standalone distributive words like "ikişer", "üçer" without explicit "kopya"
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
                    break

    # --- 2. COLOR ---
    # Negations or explicit monochrome take precedence if mentioned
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
    elif has_bw:
        color = False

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
    elif has_duplex:
        duplex = True
    else:
        # Default is duplex (Arkalı Önlü) when print face is not specified
        duplex = True

    # --- 4. ORIENTATION ---
    if re.search(r"\b(?:yatay|yan(?:dan)?|landscape|enine)\b", text):
        orientation = "landscape"
    elif re.search(r"\b(?:dikey|dik(?:ine)?|portrait|boyuna)\b", text):
        orientation = "portrait"

    # --- 5. PAGE RANGE ---
    # 5a. Odd pages: "tek sayfalar", "tek sayılı sayfalar", "sadece tekler", "tek numaralı sayfalar"
    if re.search(
        r"\b(?:tek\s+(?:sayfalar\w*|sayılı\s+sayfalar\w*|numaralı\s+sayfalar\w*|olan\s+sayfalar\w*)"
        r"|sadece\s+tekler\w*|yalnızca\s+tekler\w*|tekleri|odd\s+pages|odd)\b",
        text,
    ):
        page_range = "odd"
    # 5b. Even pages: "çift sayfalar", "çift sayılı sayfalar", "sadece çiftler", "çift numaralı sayfalar"
    elif re.search(
        r"\b(?:(?:çift|cift)\s+(?:sayfalar\w*|sayılı\s+sayfalar\w*|numaralı\s+sayfalar\w*|olan\s+sayfalar\w*)"
        r"|sadece\s+(?:çiftler\w*|ciftler\w*)|yalnızca\s+(?:çiftler\w*|ciftler\w*)|çiftleri|ciftleri|even\s+pages|even)\b",
        text,
    ):
        page_range = "even"
    else:
        # 5c. "ilk N sayfa" / "baştan N sayfa"
        first_n_match = re.search(
            r"\b(?:ilk|baştan|bastan)\s+(\d+|bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|yedi|sekiz|dokuz|on|on\s+beş|yirmi)\s+sayfa\w*",
            text,
        )
        if first_n_match:
            token = first_n_match.group(1).strip()
            n_val = int(token) if token.isdigit() else _TURKISH_NUMBERS.get(token, 1)
            if n_val <= 1:
                page_range = "1"
            else:
                page_range = f"1-{n_val}"
        elif re.search(r"\b(?:ilk|birinci)\s+sayfa\w*\b", text):
            page_range = "1"
        else:
            # 5d. Comma-separated explicit list, e.g. "1, 3, 5. sayfalar" or "sayfa 1,3,5"
            comma_match = re.search(
                r"\b(\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)+)\b",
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

            if page_range == "all":
                # 5e. Turkish range patterns:
                # "2'den 6'ya kadar", "3 ile 8 arası", "1-5 sayfalar", "sayfa 2-5", "1 - 5"
                range_match = re.search(
                    r"\b(\d+)\s*(?:\.\s*sayfadan|\s*['’]?(?:den|dan|ten|tan))?\s*"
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

            if page_range == "all":
                # 5f. Single specific page: "sadece 3. sayfa", "5. sayfayı", "sayfa 4"
                single_dot_match = re.search(
                    r"\b(?:sadece\s+|yalnızca\s+|yalnız\s+)?(\d+)\s*\.\s*sayfa\w*",
                    text,
                )
                if single_dot_match:
                    p_num = int(single_dot_match.group(1))
                    if p_num >= 1:
                        page_range = str(p_num)
                else:
                    single_word_match = re.search(
                        r"\b(?:sadece\s+|yalnızca\s+)?sayfa\s+(\d+)\b",
                        text,
                    )
                    if single_word_match:
                        p_num = int(single_word_match.group(1))
                        if p_num >= 1:
                            page_range = str(p_num)

    return {
        "action": action,
        "target": target,
        "duration_minutes": duration_minutes,
        "copies": copies,
        "color": color,
        "duplex": duplex,
        "page_range": page_range,
        "orientation": orientation,
        "source": "fallback",
    }


def _extract_json_dict(raw_content: str) -> dict[str, Any]:
    """Extract and parse a JSON object from LLM text response."""
    content = (raw_content or "").strip()
    if not content:
        raise ValueError("Empty LLM response")

    # Strip optional markdown code fences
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

    # Fallback: locate first '{' and last '}'
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(content[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Response does not contain a valid JSON object")


def parse_print_command(
    user_text: str,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """
    Synchronous NLP print command parser using local Ollama with rule-based fallback.

    First attempts `ollama.chat` (if the `ollama` package is installed) or a local
    HTTP POST to `http://localhost:11434/api/chat`. If Ollama is unavailable or
    returns invalid output, falls back deterministically to `parse_turkish_print_command_fallback`.
    """
    clean_prompt = (user_text or "").strip()
    if not clean_prompt:
        return parse_turkish_print_command_fallback("")

    if os.environ.get("ZEROPRINT_NLP_OFFLINE", "").strip() in ("1", "true", "yes"):
        return parse_turkish_print_command_fallback(clean_prompt)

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

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": clean_prompt},
    ]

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
        normalized = normalize_print_settings(parsed_raw, fallback_prompt=clean_prompt)
        normalized["source"] = "ollama"
        return normalized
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
            normalized = normalize_print_settings(
                parsed_raw, fallback_prompt=clean_prompt
            )
            normalized["source"] = "ollama"
            return normalized
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Local Ollama unreachable or returned invalid response (%s); using deterministic fallback.",
            type(exc).__name__,
        )
        return parse_turkish_print_command_fallback(clean_prompt)


async def parse_print_command_async(
    user_text: str,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """
    Asynchronous NLP print command parser for FastAPI endpoints.

    Communicates exclusively with local `http://localhost:11434/api/chat` and
    seamlessly falls back to `parse_turkish_print_command_fallback` if offline.
    """
    clean_prompt = (user_text or "").strip()
    if not clean_prompt:
        return parse_turkish_print_command_fallback("")

    if os.environ.get("ZEROPRINT_NLP_OFFLINE", "").strip() in ("1", "true", "yes"):
        return parse_turkish_print_command_fallback(clean_prompt)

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

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": clean_prompt},
    ]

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
            normalized = normalize_print_settings(
                parsed_raw, fallback_prompt=clean_prompt
            )
            normalized["source"] = "ollama"
            return normalized
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Async local Ollama call failed (%s); falling back to Turkish rule-based NLP.",
            type(exc).__name__,
        )
        return parse_turkish_print_command_fallback(clean_prompt)
