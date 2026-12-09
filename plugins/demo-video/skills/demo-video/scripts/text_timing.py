"""Text helpers shared across recording, rendering and narration: spoken normalization, reading time,
caption wrapping and missing-glyph detection."""
from dataclasses import dataclass
import re

PAUSES = ",.;:!?，。；：！？、"
NO_BREAK_BEFORE = ",.;:!?)，。、；：！？”’）》」…"
NO_BREAK_AFTER = "(“‘（《「"

SMALL_NUMS = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
)
TENS_WORDS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
ORDINAL_IRREGULAR = {
    "one": "first", "two": "second", "three": "third", "five": "fifth",
    "eight": "eighth", "nine": "ninth", "twelve": "twelfth",
}
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
CURRENCY_UNITS = {"$": "dollar", "€": "euro", "£": "pound", "¥": "yen"}
SYMBOL_WORDS = (("&", "and"), ("+", "plus"), ("=", "equals"), ("@", "at"))


@dataclass(frozen=True)
class LanguageSpec:
    """Timing and UI defaults for one supported caption/narration language."""
    code: str
    name: str
    locale: str
    reading_rate: float
    speech_rate: float
    fast_label: str
    narrated_suffix: str


LANGUAGES: dict[str, LanguageSpec] = {
    "en": LanguageSpec("en", "English", "en-US", 3.8, 4.0, "Fast forward", "narrated"),
    "fr": LanguageSpec("fr", "French", "fr-FR", 4.5, 4.8, "Accéléré", "narrated"),
    "de": LanguageSpec("de", "German", "de-DE", 4.0, 4.2, "Zeitraffer", "narrated"),
    "es": LanguageSpec("es", "Spanish", "es-ES", 4.9, 5.2, "Avance rápido", "narrated"),
    "it": LanguageSpec("it", "Italian", "it-IT", 4.9, 5.2, "Avanti veloce", "narrated"),
    "pt": LanguageSpec("pt", "Portuguese", "pt-BR", 4.7, 5.0, "Avanço rápido", "narrated"),
    "zh": LanguageSpec("zh", "Chinese", "zh-CN", 5.5, 4.3, "快进", "narrated"),
    "ja": LanguageSpec("ja", "Japanese", "ja-JP", 6.6, 7.0, "早送り", "narrated"),
    "ko": LanguageSpec("ko", "Korean", "ko-KR", 4.7, 5.0, "빨리 감기", "narrated"),
    "ru": LanguageSpec("ru", "Russian", "ru-RU", 4.5, 4.8, "Ускорено", "narrated"),
}


def resolve_language(name: str | None) -> str:
    """Resolve a language code, locale ('en-US') or English name ('French') to a supported code."""
    if not name:
        return "en"
    key = str(name).strip().lower()
    for code, spec in LANGUAGES.items():
        if key in (code, spec.name.lower(), spec.locale.lower()):
            return code
    prefix = key.split("-")[0].split("_")[0]
    if prefix in LANGUAGES:
        return prefix
    supported = ", ".join(sorted(LANGUAGES))
    raise ValueError(f"Unsupported language '{name}'. Supported: {supported}")


def is_cjk_dominant(text: str) -> bool:
    """True when half or more non-space characters are CJK ideographs or full-width punctuation."""
    compact = text.replace(" ", "")
    if not compact:
        return False
    wide = sum(1 for ch in compact if 0x2E80 <= ord(ch) <= 0x9FFF or 0xF900 <= ord(ch) <= 0xFAFF)
    return 2 * wide >= len(compact)


def _number_en(n: int) -> str:
    if n < 20:
        return SMALL_NUMS[n]
    if n < 100:
        rem = n % 10
        return TENS_WORDS[n // 10] + (f" {SMALL_NUMS[rem]}" if rem else "")
    if n < 1000:
        rem = n % 100
        return f"{SMALL_NUMS[n // 100]} hundred" + (f" {_number_en(rem)}" if rem else "")
    for power, label in ((9, "billion"), (6, "million"), (3, "thousand")):
        if n >= 10 ** power:
            head, rest = divmod(n, 10 ** power)
            return f"{_number_en(head)} {label}" + (f" {_number_en(rest)}" if rest else "")
    return str(n)


def _digits_en(digits: str) -> str:
    return " ".join(SMALL_NUMS[int(ch)] for ch in digits)


def _amount_en(raw: str) -> str:
    whole, _, rest = raw.partition(".")
    if (whole.startswith("0") and len(whole) > 1) or len(whole) > 12:
        said = _digits_en(whole)
    else:
        said = _number_en(int(whole))
    if not rest:
        return said
    parts = [f" point {_digits_en(part)}" for part in rest.split(".") if part]
    return said + "".join(parts)


def _ordinal_en(n: int) -> str:
    words = _number_en(n).split()
    last = words[-1]
    if last in ORDINAL_IRREGULAR:
        words[-1] = ORDINAL_IRREGULAR[last]
    elif last.endswith("y"):
        words[-1] = last[:-1] + "ieth"
    else:
        words[-1] = last + "th"
    return " ".join(words)


def _year_en(n: int) -> str:
    head, rest = divmod(n, 100)
    if rest == 0:
        return _number_en(n) if head % 10 == 0 else f"{_number_en(head)} hundred"
    if head == 20 and rest < 10:
        return f"two thousand {SMALL_NUMS[rest]}"
    tail = f"oh {SMALL_NUMS[rest]}" if rest < 10 else _number_en(rest)
    return f"{_number_en(head)} {tail}"


def _replace_money_en(match: re.Match) -> str:
    unit = CURRENCY_UNITS[match.group(1)]
    whole, _, cents = match.group(2).partition(".")
    plural = "" if whole == "1" or unit == "yen" else "s"
    said = f"{_amount_en(whole)} {unit}{plural}"
    if not cents or not int(cents):
        return said
    if len(cents) == 2 and unit != "yen":
        c_val = int(cents)
        return f"{said} and {_number_en(c_val)} cent{'' if c_val == 1 else 's'}"
    return f"{said} point {_digits_en(cents)}"


def _replace_date_en(match: re.Match) -> str:
    yr, mo, dy = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if 1 <= mo <= 12 and 1 <= dy <= 31:
        return f"{MONTHS[mo - 1]} {_ordinal_en(dy)}, {_year_en(yr)}"
    return match.group(0)


def _replace_time_en(match: re.Match) -> str:
    hr, mn = int(match.group(1)), match.group(2)
    if mn == "00":
        return f"{_number_en(hr)} o'clock"
    if mn.startswith("0"):
        return f"{_number_en(hr)} oh {SMALL_NUMS[int(mn)]}"
    return f"{_number_en(hr)} {_number_en(int(mn))}"


def _normalize_en(text: str) -> str:
    text = re.sub(r"(?<![A-Za-z0-9])v(\d+(?:\.\d+)*)\b", r"version \1", text, flags=re.IGNORECASE)
    text = re.sub(r"#(\d+)", r"number \1", text)
    text = re.sub(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?)(?!\d)", lambda m: _amount_en(m.group(1).replace(",", "")), text)
    text = re.sub(r"([$€£¥])\s?(\d+(?:\.\d+)?)", _replace_money_en, text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s?[%％]", lambda m: f"{_amount_en(m.group(1))} percent", text)
    text = re.sub(r"(?<![\d.])(\d{4})-(\d{1,2})-(\d{1,2})(?!\d|\.\d)", _replace_date_en, text)
    text = re.sub(r"(?<![\d.:])(\d{1,2}):(\d{2})(?![\d:])", _replace_time_en, text)
    text = re.sub(r"(?<![\d.])(\d+)(?:st|nd|rd|th)\b", lambda m: _ordinal_en(int(m.group(1))), text)
    text = re.sub(r"(?<![\d.-])(\d{1,4})\s?[-~–—]\s?(\d{1,4})(?![\d.-])", lambda m: f"{m.group(1)} to {m.group(2)}", text)
    text = re.sub(r"\d+(?:\.\d+)+", lambda m: _amount_en(m.group(0)), text)
    text = re.sub(r"(?<![\d.])(1[1-9]\d\d|20\d\d)(?!\d|\.\d)", lambda m: _year_en(int(m.group(1))), text)
    text = re.sub(r"\d+", lambda m: _amount_en(m.group(0)), text)
    text = re.sub(r"(?<![A-Za-z])[A-Z]{2,5}(?![A-Za-z])", lambda m: " ".join(m.group(0)), text)
    for sign, word in SYMBOL_WORDS:
        text = text.replace(sign, f" {word} ")
    return text


def spoken_text(text: str, language: str = "en", pronunciations: dict[str, str] | None = None) -> str:
    """Normalize a caption into the text read aloud by a TTS engine or timed for reading."""
    lang = resolve_language(language)
    for key, value in sorted((pronunciations or {}).items(), key=lambda item: -len(item[0])):
        pattern = r"\s*".join(re.escape(part) for part in key.split())
        text = re.sub(pattern, lambda _m, v=value: v, text, flags=re.IGNORECASE)
    if lang == "en":
        text = _normalize_en(text)
    return re.sub(r"\s{2,}", " ", text).strip()


def _syllables_en(word: str) -> int:
    if len(word) == 1 and word.isupper():
        return 3 if word == "W" else 1
    clean = word.lower().strip("'")
    groups = len(re.findall(r"[aeiouy]+", clean))
    if groups > 1 and re.search(r"[^aeiouy]es$|[^aeiouytd]ed$", clean) and not re.search(r"(?:[sxzcg]|ch|sh)es$", clean):
        groups -= 1
    elif groups > 1 and clean.endswith("e") and not re.search(r"[^aeiouy]le$", clean):
        groups -= 1
    return max(1, groups)


def speech_units(text: str, language: str = "en") -> int:
    """Approximate spoken syllables/characters for pacing captions and checking tight TTS windows."""
    lang = resolve_language(language)
    if lang == "en":
        words = re.findall(r"[A-Za-z][A-Za-z']*", text)
        return sum(_syllables_en(w) for w in words) + 2 * len(re.findall(r"\d", text))
    han = len(re.findall(r"[\u4E00-\u9FFF]", text))
    kana = len(re.findall(r"[\u3041-\u30FF]", text))
    hangul = len(re.findall(r"[\uAC00-\uD7A3]", text))
    latin = sum(max(1, len(re.findall(r"[aeiouyàâäáãåæèéêëìíîïòóôöõœøùúûüýÿ]+", w.lower()))) for w in re.findall(r"[A-Za-zÀ-ÿ]+", text))
    cyrillic = len(re.findall(r"[аеёиоуыэюяіїє]", text.lower()))
    return han + kana + hangul + latin + cyrillic + 2 * len(re.findall(r"\d", text))


def estimate_reading_time(
    text: str,
    language: str = "en",
    rate: float | None = None,
    pronunciations: dict[str, str] | None = None,
) -> float:
    """Seconds a caption should stay on screen so a viewer can read (or hear) it comfortably."""
    lang = resolve_language(language)
    speed = rate or LANGUAGES[lang].reading_rate
    said = spoken_text(text, lang, pronunciations)
    pauses = sum(said.count(mark) for mark in PAUSES)
    units = speech_units(said, lang)
    if lang == "zh":
        return 1.2 + max(len(text), units + pauses) / speed
    return 1.2 + (units + pauses) / speed


def _candidate_splits(text: str, word_spaced: bool):
    splits = []
    for idx in range(2, len(text) - 1):
        before, after = text[idx - 1], text[idx]
        if word_spaced:
            if after == " " and before != " ":
                splits.append((text[:idx], text[idx + 1:]))
        elif after not in NO_BREAK_BEFORE and before not in NO_BREAK_AFTER and " " not in (before, after):
            if not (before.isascii() and after.isascii()):
                splits.append((text[:idx], text[idx:]))
    return splits


def wrap_caption(text: str, font, max_width: float) -> list[str]:
    """Wrap `text` into 1 or 2 balanced lines for `font` within `max_width`; raises ValueError if it overflows."""
    if font.getlength(text) <= max_width:
        return [text]
    word_spaced = not is_cjk_dominant(text)
    fitting = []
    for left_part, right_part in _candidate_splits(text, word_spaced):
        lw, rw = font.getlength(left_part), font.getlength(right_part)
        if lw <= max_width and rw <= max_width:
            after_pause = 0 if left_part[-1] in PAUSES else 1
            fitting.append((after_pause, abs(lw - rw), [left_part, right_part]))
    if not fitting:
        raise ValueError(f"Caption does not fit in 2 lines within {int(max_width)} px: {text}")
    fitting.sort(key=lambda item: (item[0], item[1]))
    return fitting[0][2]


def missing_glyphs(text: str, font) -> list[str]:
    """Characters in `text` that render identically to an unassigned Private Use sentinel (tofu boxes)."""
    sentinel = bytes(font.getmask(chr(0xF0000)))
    missing = set()
    for ch in text:
        if not ch.isspace() and bytes(font.getmask(ch)) == sentinel:
            missing.add(ch)
    return sorted(missing)
