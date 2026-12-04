"""Indian language support: language tables, script detection and text purification."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .. import native


@dataclass(frozen=True)
class IndicLanguage:
    code: str        # Tesseract language code
    english: str
    native: str
    script: str      # Tesseract script model name (tessdata_best/script/<script>)
    bcp47: str       # language tag (Google hints, HTML lang, Word language)
    lcid: int        # Windows language id (SAPI voices)


INDIC = {l.code: l for l in [
    IndicLanguage("san", "Sanskrit", "संस्कृतम्", "Devanagari", "sa", 0x44F),
    IndicLanguage("hin", "Hindi", "हिन्दी", "Devanagari", "hi", 0x439),
    IndicLanguage("mar", "Marathi", "मराठी", "Devanagari", "mr", 0x44E),
    IndicLanguage("nep", "Nepali", "नेपाली", "Devanagari", "ne", 0x461),
    IndicLanguage("kan", "Kannada", "ಕನ್ನಡ", "Kannada", "kn", 0x44B),
    IndicLanguage("tel", "Telugu", "తెలుగు", "Telugu", "te", 0x44A),
    IndicLanguage("tam", "Tamil", "தமிழ்", "Tamil", "ta", 0x449),
    IndicLanguage("mal", "Malayalam", "മലയാളം", "Malayalam", "ml", 0x44C),
    IndicLanguage("ben", "Bengali", "বাংলা", "Bengali", "bn", 0x445),
    IndicLanguage("asm", "Assamese", "অসমীয়া", "Bengali", "as", 0x44D),
    IndicLanguage("guj", "Gujarati", "ગુજરાતી", "Gujarati", "gu", 0x447),
    IndicLanguage("pan", "Punjabi", "ਪੰਜਾਬੀ", "Gurmukhi", "pa", 0x446),
    IndicLanguage("ori", "Odia", "ଓଡ଼ିଆ", "Oriya", "or", 0x448),
    IndicLanguage("sin", "Sinhala", "සිංහල", "Sinhala", "si", 0x45B),
]}

# the language used for a script when it is detected automatically
SCRIPT_DEFAULT_LANG = {"Devanagari": "hin", "Kannada": "kan", "Telugu": "tel", "Tamil": "tam",
                       "Malayalam": "mal", "Bengali": "ben", "Gujarati": "guj",
                       "Gurmukhi": "pan", "Oriya": "ori", "Sinhala": "sin"}
SCRIPT_TAG = {s: INDIC[c].bcp47 for s, c in SCRIPT_DEFAULT_LANG.items()}
SCRIPT_TAG["Latin"] = "en"

# what "Automatic" downloads: the six main languages with their script models
AUTO_PACK = ["san", "hin", "kan", "tel", "tam", "mal"]

PRESETS = [
    ("Automatic: detect the script of each page", ["auto"]),
    ("Kannada  ಕನ್ನಡ", ["kan"]),
    ("Kannada + English", ["kan", "eng"]),
    ("Sanskrit  संस्कृतम्", ["san"]),
    ("Hindi  हिन्दी", ["hin"]),
    ("Hindi + English", ["hin", "eng"]),
    ("Marathi  मराठी", ["mar"]),
    ("Telugu  తెలుగు", ["tel"]),
    ("Tamil  தமிழ்", ["tam"]),
    ("Malayalam  മലയാളം", ["mal"]),
    ("Bengali  বাংলা", ["ben"]),
    ("Gujarati  ગુજરાતી", ["guj"]),
    ("Punjabi  ਪੰਜਾਬੀ", ["pan"]),
    ("Odia  ଓଡ଼ିଆ", ["ori"]),
    ("English", ["eng"]),
]


def script_model(code: str) -> str | None:
    lang = INDIC.get(code)
    return f"script/{lang.script}" if lang else None


def is_indic(code: str) -> bool:
    return code in INDIC


def clean_indic(text: str) -> str:
    """Unicode-normalise OCR output and repair common Indic OCR errors (C core)."""
    text = unicodedata.normalize("NFC", text)
    return native.lib().clean_indic(text)


def dominant_script(text: str) -> str | None:
    found = native.lib().detect_script(text)
    return found[0][0] if found else None


def language_tag(text: str, default: str = "en") -> str:
    """BCP-47 tag of the dominant script of text (for HTML lang / Word language)."""
    return SCRIPT_TAG.get(dominant_script(text) or "", default)


_HINDI_WORDS = {"है", "हैं", "के", "की", "में", "और", "से", "का", "को", "पर", "यह", "नहीं", "था",
                "थे", "थी", "भी", "लिए", "होती", "होता", "जाती", "जाता", "एक", "हम", "आप"}
_MARATHI_WORDS = {"आहे", "आहेत", "आणि", "नाही", "होते", "होता", "आपण", "त्यांनी", "मध्ये",
                  "करण्यासाठी", "म्हणून", "हे", "ही", "व"}
_SANSKRIT_WORDS = {"च", "इति", "अस्ति", "तत्", "सः", "न", "एव", "हि", "अपि", "तु", "यत्",
                   "तस्य", "भवति", "सह", "वा", "इव"}


def guess_devanagari_language(text: str) -> str:
    """Tell Sanskrit, Hindi and Marathi apart from common words and Sanskrit features."""
    words = [w.strip("।॥,.;:!?\"'()") for w in text.split()]
    words = [w for w in words if w]
    if not words:
        return "hin"
    hindi = sum(w in _HINDI_WORDS for w in words)
    marathi = sum(w in _MARATHI_WORDS for w in words) * 1.2
    sanskrit = sum(w in _SANSKRIT_WORDS for w in words)
    sanskrit += sum(w.endswith("ः") or w.endswith("म्") or w.endswith("त्") for w in words) * 0.6
    best = max((hindi, "hin"), (marathi, "mar"), (sanskrit, "san"))
    return best[1] if best[0] > 0 else "hin"


LEGACY_FONT = re.compile(
    r"nudi|baraha|\bbrh|kedage|mallige|kruti|devlys|chanakya|walkman|shusha|akruti|"
    r"sanskrit ?99|shree[-_ ]|amrit|dv-?tt|ml-?tt|\bfml|tscu|vanavil|eenadu|preeti|"
    r"kantipur|srilipi|sulekha", re.I)


def legacy_fonts(fonts) -> list[str]:
    """Old non-Unicode Indian fonts among PDF font names (Unicode 'Uni' variants excluded)."""
    return sorted({f for f in fonts if LEGACY_FONT.search(f or "") and "uni" not in f.lower()})


def looks_garbled(text: str, fonts=()) -> bool:
    """True when the text layer was typed with an old non-Unicode font (Nudi, Kruti Dev...)
    and therefore must be read with OCR instead."""
    legacy = bool(legacy_fonts(fonts))
    score = native.lib().garbage_score(text)
    if score < 0:                                   # very little text on the page
        return legacy and not any("ऀ" <= ch <= "෿" for ch in text)
    return score >= 35 or (legacy and score >= 15)


def google_hints(codes: list[str]) -> list[str]:
    out = []
    for c in codes:
        tag = INDIC[c].bcp47 if c in INDIC else ("en" if c == "eng" else "")
        if tag and tag not in out:
            out.append(tag)
    return out
