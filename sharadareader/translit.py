"""Transliteration between Indian scripts and the Latin (Roman) schemes.

    transliterate("ಕನ್ನಡ", "devanagari")          -> "कन्नड"
    transliterate("rāmāyaṇa", "kannada", "iast") -> "ರಾಮಾಯಣ"
    transliterate("संस्कृतम्", "iast")             -> "saṃskṛtam"

The nine Indian scripts of Unicode share one layout (from ISCII): a letter has the same place
in each script's block, e.g. KA is U+0915 in Devanagari and U+0C95 in Kannada. A letter is
turned into its place (an "offset" from the block's start) and back into the other script.
When the other script has no such letter (Tamil has no GHA, Bengali no short E, Gurmukhi no
vocalic R), the nearest one is written (see _FALLBACK). The Latin schemes are read and
written through the same offsets.

Only text in the source script(s) changes: English words, digits and punctuation stay.
Pure Python, no wx: used by the Transliterate dialog, the file converter (each text of a
document, keeping its formatting) and the tests.
"""
from __future__ import annotations

import unicodedata
from typing import Optional

# ---------------------------------------------------------------------------
# scripts
# ---------------------------------------------------------------------------
# key: (name in Unicode, block start, label, sample word)
SCRIPTS: dict[str, tuple[str, int, str, str]] = {
    "devanagari": ("DEVANAGARI", 0x0900, "Devanagari (Sanskrit, Hindi, Marathi)", "देवनागरी"),
    "kannada": ("KANNADA", 0x0C80, "Kannada", "ಕನ್ನಡ"),
    "telugu": ("TELUGU", 0x0C00, "Telugu", "తెలుగు"),
    "tamil": ("TAMIL", 0x0B80, "Tamil", "தமிழ்"),
    "malayalam": ("MALAYALAM", 0x0D00, "Malayalam", "മലയാളം"),
    "bengali": ("BENGALI", 0x0980, "Bengali (Bangla, Assamese)", "বাংলা"),
    "gujarati": ("GUJARATI", 0x0A80, "Gujarati", "ગુજરાતી"),
    "gurmukhi": ("GURMUKHI", 0x0A00, "Gurmukhi (Punjabi)", "ਗੁਰਮੁਖੀ"),
    "oriya": ("ORIYA", 0x0B00, "Odia", "ଓଡ଼ିଆ"),
}
_BLOCK_OF = {base: key for key, (_, base, _, _) in SCRIPTS.items()}

# Latin schemes: key -> label
ROMAN: dict[str, str] = {
    "iast": "IAST (saṃskṛtam)",
    "iso": "ISO 15919 (short and long e, o)",
    "hk": "Harvard-Kyoto (saMskRtam)",
    "itrans": "ITRANS (sa.nskRRitam)",
    "slp1": "SLP1 (saMskftam)",
}
AUTO = "auto"


def targets() -> list[tuple[str, str]]:
    """(key, label) of every script and scheme text can be written in."""
    return ([(k, f"{v[2]}  {v[3]}") for k, v in SCRIPTS.items()] +
            [(k, v) for k, v in ROMAN.items()])


def sources() -> list[tuple[str, str]]:
    return [(AUTO, "Any Indian script (found by itself)")] + targets()


def label(key: str) -> str:
    if key == AUTO:
        return "Any Indian script"
    if key in SCRIPTS:
        return SCRIPTS[key][2].split(" (")[0]
    return ROMAN.get(key, key).split(" (")[0]


# offsets (from the block start) of the letters and signs
CANDRABINDU, ANUSVARA, VISARGA = 0x01, 0x02, 0x03
NUKTA, AVAGRAHA, VIRAMA, OM = 0x3C, 0x3D, 0x4D, 0x50
V_A, V_AA, V_I, V_II, V_U, V_UU, V_R, V_L = 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C
V_CE, V_SE, V_E, V_AI, V_CO, V_SO, V_O, V_AU, V_RR, V_LL = (
    0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x14, 0x60, 0x61)
# independent vowel -> its sign after a consonant (None: "a" has no sign)
SIGN = {V_A: None, V_AA: 0x3E, V_I: 0x3F, V_II: 0x40, V_U: 0x41, V_UU: 0x42, V_R: 0x43,
        V_RR: 0x44, V_CE: 0x45, V_SE: 0x46, V_E: 0x47, V_AI: 0x48, V_CO: 0x49, V_SO: 0x4A,
        V_O: 0x4B, V_AU: 0x4C, V_L: 0x62, V_LL: 0x63}
VOWEL_OF_SIGN = {s: v for v, s in SIGN.items() if s is not None}
CONSONANTS = set(range(0x15, 0x3A))
DIGITS = range(0x66, 0x70)
# precomposed letters with a nukta: base letter + nukta
NUKTA_FORMS = {0x58: 0x15, 0x59: 0x16, 0x5A: 0x17, 0x5B: 0x1C, 0x5C: 0x21, 0x5D: 0x22,
               0x5E: 0x2B, 0x5F: 0x2F}

ZWJ, ZWNJ = "‍", "‌"


def _same_letter(off: int, script: str, base: int) -> bool:
    """Is the letter at `off` of this script the same as Devanagari's at `off`?"""
    dev = unicodedata.name(chr(0x0900 + off), "")
    oth = unicodedata.name(chr(base + off), "")
    if not dev or not oth:
        return False
    dev, oth = dev.replace("DEVANAGARI ", "", 1), oth.replace(script + " ", "", 1)
    if dev == oth:
        return True
    aliases = {"LETTER SHORT E": "LETTER E", "LETTER E": "LETTER EE",
               "LETTER SHORT O": "LETTER O", "LETTER O": "LETTER OO",
               "VOWEL SIGN SHORT E": "VOWEL SIGN E", "VOWEL SIGN E": "VOWEL SIGN EE",
               "VOWEL SIGN SHORT O": "VOWEL SIGN O", "VOWEL SIGN O": "VOWEL SIGN OO",
               "SIGN ANUSVARA": "SIGN BINDI", "SIGN CANDRABINDU": "SIGN ADAK BINDI",
               "LETTER CANDRA E": "VOWEL CANDRA E", "LETTER CANDRA O": "VOWEL CANDRA O",
               "LETTER DDDHA": "LETTER RRA"}
    return aliases.get(dev) == oth


def _offsets(key: str) -> frozenset[int]:
    script, base = SCRIPTS[key][0], SCRIPTS[key][1]
    wanted = list(range(0x01, 0x4E)) + [OM] + list(range(0x58, 0x64)) + list(DIGITS)
    have = {o for o in wanted if _same_letter(o, script, base)}
    if key in ("bengali", "gurmukhi", "oriya"):
        have.discard(0x5C)          # their RRA (ড়) is not Devanagari's DDDHA as one letter
    if key == "kannada":
        have.discard(0x5E)          # U+0CDE is named FA but is the letter LLLA (ೞ)
    return frozenset(have)


HAVE: dict[str, frozenset[int]] = {k: _offsets(k) for k in SCRIPTS}

# What to write when the script has no such letter: a list of offsets, tried in turn.
_FALLBACK: dict[int, list[int]] = {
    V_CE: [V_E], 0x45: [0x47], V_CO: [V_O], 0x49: [0x4B],
    V_SE: [V_E], 0x46: [0x47], V_SO: [V_O], 0x4A: [0x4B],
    V_R: [0x30, 0x3F], 0x43: [VIRAMA, 0x30, 0x3F],             # ऋ -> रि, कृ -> क्रि
    V_RR: [0x30, 0x40], 0x44: [VIRAMA, 0x30, 0x40],
    V_L: [0x32, 0x3F], 0x62: [VIRAMA, 0x32, 0x3F],
    V_LL: [0x32, 0x40], 0x63: [VIRAMA, 0x32, 0x40],
    0x29: [0x28], 0x31: [0x30], 0x34: [0x33], 0x33: [0x32],   # ऩ ऱ ऴ ळ
    0x35: [0x2C],                                              # व -> Bengali ব
    0x37: [0x36], 0x36: [0x38],                                # ष -> श -> स
    0x16: [0x15], 0x17: [0x15], 0x18: [0x15], 0x1B: [0x1A], 0x1D: [0x1C],   # Tamil
    0x20: [0x1F], 0x21: [0x1F], 0x22: [0x1F], 0x25: [0x24], 0x26: [0x24], 0x27: [0x24],
    0x2B: [0x2A], 0x2C: [0x2A], 0x2D: [0x2A], 0x1C: [0x1A],
    CANDRABINDU: [ANUSVARA], OM: [V_O, ANUSVARA], NUKTA: [],
}
# Tamil writes Sanskrit's anusvara as ம் and its vocalic R as ரு
_TAMIL = {ANUSVARA: [0x2E, VIRAMA], CANDRABINDU: [0x2E, VIRAMA], V_R: [0x30, 0x41],
          0x43: [VIRAMA, 0x30, 0x41], V_RR: [0x30, 0x42], 0x44: [VIRAMA, 0x30, 0x42]}


def _encode_offset(off: int, key: str, depth: int = 0) -> str:
    """The text of one offset in script `key` (with the fallbacks)."""
    base = SCRIPTS[key][1]
    if key == "kannada" and off == 0x34:
        return "\u0CDE"
    if key == "tamil" and off in _TAMIL:
        return "".join(chr(base + o) for o in _TAMIL[off])
    if off in HAVE[key]:
        return chr(base + off)
    if off in NUKTA_FORMS:
        return _encode_offset(NUKTA_FORMS[off], key) + _encode_offset(NUKTA, key)
    if off == AVAGRAHA:
        return "'"
    if depth < 3 and off in _FALLBACK:
        return "".join(_encode_offset(o, key, depth + 1) for o in _FALLBACK[off])
    return ""


# ---------------------------------------------------------------------------
# reading Indian script text: characters -> (offset or text) items
# ---------------------------------------------------------------------------
def script_of(ch: str) -> Optional[str]:
    cp = ord(ch)
    if 0x0900 <= cp < 0x0D80:
        return _BLOCK_OF.get(cp & ~0x7F)
    return None


# letters that are not at Devanagari's place: their offsets
_SPECIAL_IN: dict[str, list[int]] = {
    "ৎ": [0x24, VIRAMA],                     # Bengali khanda ta
    "ৰ": [0x30], "ৱ": [0x35],           # Assamese ra, wa
    "ୱ": [0x35],                             # Odia wa
    "ੰ": [ANUSVARA],                         # Gurmukhi tippi
    "ੜ": [0x21, NUKTA],                      # Gurmukhi rra
    "ড়": [0x21, NUKTA], "ঢ়": [0x22, NUKTA], "য়": [0x2F, NUKTA],
    "ଡ଼": [0x21, NUKTA], "ଢ଼": [0x22, NUKTA],
    "ൺ": [0x23, VIRAMA], "ൻ": [0x28, VIRAMA], "ർ": [0x30, VIRAMA],
    "ൽ": [0x32, VIRAMA], "ൾ": [0x33, VIRAMA], "ൿ": [0x15, VIRAMA],
    "ൔ": [0x2E, VIRAMA], "ൕ": [0x2F, VIRAMA], "ൖ": [0x34, VIRAMA],
    "\u0D4E": [0x30, VIRAMA],                 # Malayalam dot reph
    "\u0904": ["\u0904"], "\u093A": ["\u093A"], "\u093B": ["\u093B"],   # no other script has them: kept
    "\u0CDE": [0x34],                        # Kannada ೞ (Unicode calls it FA)
    "\u0CF1": [VISARGA], "\u0CF2": [VISARGA],  # Kannada jihvamuliya, upadhmaniya
    "ಀ": [],                                 # Kannada sign spacing candrabindu: dropped
}
_DANDA = {"।", "॥"}


def _items(text: str, source: str, keep: Optional[str] = None) -> list:
    """The text as a list of ints (offsets of letters of the source scripts) and strs (the
    rest, unchanged). source: a script key or AUTO; letters of the script `keep` stay as
    they are."""
    text = unicodedata.normalize("NFC", text)
    out: list = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        sc = script_of(ch)
        if sc is None or (source != AUTO and sc != source) or sc == keep:
            out.append(ch)
            i += 1
            continue
        if ch in _SPECIAL_IN:
            out.extend(_SPECIAL_IN[ch])
        elif ch in _DANDA:
            out.append(ch)
        elif ch == "ੱ" and i + 1 < n and script_of(text[i + 1]) == "gurmukhi":
            # Gurmukhi addak doubles the next consonant
            nxt = ord(text[i + 1]) - 0x0A00
            if nxt in CONSONANTS:
                out.extend([nxt, VIRAMA])
        else:
            off = ord(ch) - SCRIPTS[sc][1]
            if off in HAVE[sc] or off == AVAGRAHA:
                out.append(off)
            else:
                out.append(ch)                    # a sign of this script alone (kept)
        i += 1
    # Malayalam writes old chillus as consonant + virama + ZWJ: the ZWJ only shapes the letter
    return [x for k, x in enumerate(out)
            if not (x == ZWJ and k and out[k - 1] == VIRAMA)]


# ---------------------------------------------------------------------------
# Latin schemes
# ---------------------------------------------------------------------------
_V = "v"     # vowel
_C = "c"     # consonant
_M = "m"     # mark after a vowel: anusvara, visarga, candrabindu
_X = "x"     # stands alone: avagraha, om, danda, digits

# offset -> spelling, per scheme (the first spelling is written; all are read)
_BASE_VOWELS = {V_A: "a", V_AA: "ā", V_I: "i", V_II: "ī", V_U: "u", V_UU: "ū",
                V_AI: "ai", V_AU: "au"}
_SCHEMES: dict[str, dict] = {
    "iast": {
        "vowels": {**_BASE_VOWELS, V_R: "ṛ", V_RR: "ṝ", V_L: "ḷ", V_LL: "ḹ", V_E: "e",
                   V_SE: "e", V_O: "o", V_SO: "o", V_CE: "e", V_CO: "o"},
        "cons": {0x15: "k", 0x16: "kh", 0x17: "g", 0x18: "gh", 0x19: "ṅ", 0x1A: "c",
                 0x1B: "ch", 0x1C: "j", 0x1D: "jh", 0x1E: "ñ", 0x1F: "ṭ", 0x20: "ṭh",
                 0x21: "ḍ", 0x22: "ḍh", 0x23: "ṇ", 0x24: "t", 0x25: "th", 0x26: "d",
                 0x27: "dh", 0x28: "n", 0x29: "ṉ", 0x2A: "p", 0x2B: "ph", 0x2C: "b",
                 0x2D: "bh", 0x2E: "m", 0x2F: "y", 0x30: "r", 0x31: "ṟ", 0x32: "l",
                 0x33: "ḷ", 0x34: "ḻ", 0x35: "v", 0x36: "ś", 0x37: "ṣ", 0x38: "s", 0x39: "h"},
        "nukta": {0x15: "q", 0x16: "ḵh", 0x17: "ġ", 0x1C: "z", 0x21: "ṛ", 0x22: "ṛh",
                  0x2B: "f", 0x2F: "ẏ"},
        "marks": {ANUSVARA: "ṃ", VISARGA: "ḥ", CANDRABINDU: "m̐"},
        "alone": {AVAGRAHA: "'", OM: "oṃ"},
        "read": {"ṁ": [(_M, ANUSVARA)], "w": [(_C, 0x35)], "ē": [(_V, V_E)],
                 "ō": [(_V, V_O)], "ĕ": [(_V, V_SE)], "ŏ": [(_V, V_SO)]},
        "case": False,
    },
    "iso": {
        "vowels": {**_BASE_VOWELS, V_R: "r̥", V_RR: "r̥̄", V_L: "l̥", V_LL: "l̥̄", V_E: "ē",
                   V_SE: "e", V_O: "ō", V_SO: "o", V_CE: "ê", V_CO: "ô"},
        "cons": None,       # as IAST
        "nukta": {0x15: "q", 0x16: "k͟h", 0x17: "ġ", 0x1C: "z", 0x21: "ṛ", 0x22: "ṛh",
                  0x2B: "f", 0x2F: "ẏ"},
        "marks": {ANUSVARA: "ṁ", VISARGA: "ḥ", CANDRABINDU: "m̐"},
        "alone": {AVAGRAHA: "'", OM: "ōṁ"},
        "read": {"ṃ": [(_M, ANUSVARA)], "w": [(_C, 0x35)]},
        "case": False,
    },
    "hk": {
        "vowels": {V_A: "a", V_AA: "A", V_I: "i", V_II: "I", V_U: "u", V_UU: "U",
                   V_R: "R", V_RR: "RR", V_L: "lR", V_LL: "lRR", V_E: "e", V_SE: "e",
                   V_AI: "ai", V_O: "o", V_SO: "o", V_AU: "au", V_CE: "e", V_CO: "o"},
        "cons": {0x15: "k", 0x16: "kh", 0x17: "g", 0x18: "gh", 0x19: "G", 0x1A: "c",
                 0x1B: "ch", 0x1C: "j", 0x1D: "jh", 0x1E: "J", 0x1F: "T", 0x20: "Th",
                 0x21: "D", 0x22: "Dh", 0x23: "N", 0x24: "t", 0x25: "th", 0x26: "d",
                 0x27: "dh", 0x28: "n", 0x29: "n", 0x2A: "p", 0x2B: "ph", 0x2C: "b",
                 0x2D: "bh", 0x2E: "m", 0x2F: "y", 0x30: "r", 0x31: "r", 0x32: "l",
                 0x33: "L", 0x34: "L", 0x35: "v", 0x36: "z", 0x37: "S", 0x38: "s", 0x39: "h"},
        "nukta": {},
        "marks": {ANUSVARA: "M", VISARGA: "H", CANDRABINDU: "~"},
        "alone": {AVAGRAHA: "'", OM: "OM"},
        "read": {},
        "case": True,
    },
    "itrans": {
        "vowels": {V_A: "a", V_AA: "A", V_I: "i", V_II: "I", V_U: "u", V_UU: "U",
                   V_R: "RRi", V_RR: "RRI", V_L: "LLi", V_LL: "LLI", V_E: "e", V_SE: "e",
                   V_AI: "ai", V_O: "o", V_SO: "o", V_AU: "au", V_CE: "e", V_CO: "o"},
        "cons": {0x15: "k", 0x16: "kh", 0x17: "g", 0x18: "gh", 0x19: "~N", 0x1A: "ch",
                 0x1B: "Ch", 0x1C: "j", 0x1D: "jh", 0x1E: "~n", 0x1F: "T", 0x20: "Th",
                 0x21: "D", 0x22: "Dh", 0x23: "N", 0x24: "t", 0x25: "th", 0x26: "d",
                 0x27: "dh", 0x28: "n", 0x29: "n", 0x2A: "p", 0x2B: "ph", 0x2C: "b",
                 0x2D: "bh", 0x2E: "m", 0x2F: "y", 0x30: "r", 0x31: "r", 0x32: "l",
                 0x33: "L", 0x34: "L", 0x35: "v", 0x36: "sh", 0x37: "Sh", 0x38: "s", 0x39: "h"},
        "nukta": {0x15: "q", 0x16: "K", 0x17: "G", 0x1C: "z", 0x21: ".D", 0x22: ".Dh",
                  0x2B: "f", 0x2F: "Y"},
        "marks": {ANUSVARA: "M", VISARGA: "H", CANDRABINDU: ".N"},
        "alone": {AVAGRAHA: ".a", OM: "OM"},
        "read": {"aa": [(_V, V_AA)], "ii": [(_V, V_II)], "uu": [(_V, V_UU)],
                 "R^i": [(_V, V_R)], "R^I": [(_V, V_RR)], "L^i": [(_V, V_L)],
                 "L^I": [(_V, V_LL)], "ee": [(_V, V_II)], "oo": [(_V, V_UU)],
                 ".n": [(_M, ANUSVARA)], ".m": [(_M, ANUSVARA)], ".h": [(_X, VIRAMA)],
                 "N^": [(_C, 0x19)], "JN": [(_C, 0x1E)], "c": [(_C, 0x1A)],
                 "chh": [(_C, 0x1B)], "w": [(_C, 0x35)], "S": [(_C, 0x37)],
                 "shh": [(_C, 0x37)], "x": [(_C, 0x15), (_C, 0x37)],
                 "kSh": [(_C, 0x15), (_C, 0x37)], "GY": [(_C, 0x1C), (_C, 0x1E)],
                 "dny": [(_C, 0x1C), (_C, 0x1E)], "j~n": [(_C, 0x1C), (_C, 0x1E)],
                 "AUM": [(_X, OM)], "Rx": [(_C, 0x30)]},
        "case": True,
    },
    "slp1": {
        "vowels": {V_A: "a", V_AA: "A", V_I: "i", V_II: "I", V_U: "u", V_UU: "U",
                   V_R: "f", V_RR: "F", V_L: "x", V_LL: "X", V_E: "e", V_SE: "e",
                   V_AI: "E", V_O: "o", V_SO: "o", V_AU: "O", V_CE: "e", V_CO: "o"},
        "cons": {0x15: "k", 0x16: "K", 0x17: "g", 0x18: "G", 0x19: "N", 0x1A: "c",
                 0x1B: "C", 0x1C: "j", 0x1D: "J", 0x1E: "Y", 0x1F: "w", 0x20: "W",
                 0x21: "q", 0x22: "Q", 0x23: "R", 0x24: "t", 0x25: "T", 0x26: "d",
                 0x27: "D", 0x28: "n", 0x29: "n", 0x2A: "p", 0x2B: "P", 0x2C: "b",
                 0x2D: "B", 0x2E: "m", 0x2F: "y", 0x30: "r", 0x31: "r", 0x32: "l",
                 0x33: "L", 0x34: "L", 0x35: "v", 0x36: "S", 0x37: "z", 0x38: "s", 0x39: "h"},
        "nukta": {},
        "marks": {ANUSVARA: "M", VISARGA: "H", CANDRABINDU: "~"},
        "alone": {AVAGRAHA: "'", OM: "oM"},
        "read": {},
        "case": True,
    },
}
_SCHEMES["iso"]["cons"] = _SCHEMES["iast"]["cons"]
_DANDA_ROMAN = {"।": "|", "॥": "||"}


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _reader(key: str) -> dict[str, list[tuple[str, int]]]:
    """spelling -> what it means, for reading Latin text in scheme `key`."""
    sc = _SCHEMES[key]
    table: dict[str, list[tuple[str, int]]] = {}

    def add(spelling, value):
        spelling = _nfc(spelling)
        if not sc["case"]:
            spelling = spelling.lower()
        table.setdefault(spelling, value)

    # the read-only spellings first: they decide when two spellings are the same
    for sp, val in sc["read"].items():
        add(sp, val)
    for off, sp in sc["cons"].items():
        if off in (0x29, 0x31, 0x34) and sp in ("n", "r", "L"):
            continue                      # never read back as the Dravidian letters
        add(sp, [(_C, off)])
    preferred = {V_E: True, V_O: True, V_SE: key == "iso", V_SO: key == "iso",
                 V_CE: key == "iso", V_CO: key == "iso"}
    for off, sp in sc["vowels"].items():
        if off in preferred and not preferred[off]:
            continue
        add(sp, [(_V, off)])
    for base, sp in sc["nukta"].items():       # after the vowels: IAST ṛ is the vowel
        add(sp, [(_C, base), (_X, NUKTA)])
    for off, sp in sc["marks"].items():
        add(sp, [(_M, off)])
    for off, sp in sc["alone"].items():
        add(sp, [(_X, off)])
    add("||", [(_X, -2)])
    add("|", [(_X, -1)])
    return table


_READERS: dict[str, tuple[dict, int]] = {}


def _reader_for(key: str):
    if key not in _READERS:
        table = _reader(key)
        _READERS[key] = (table, max(len(k) for k in table))
    return _READERS[key]


def _roman_to_items(text: str, scheme: str) -> list:
    """Latin text in `scheme` -> items (offsets and unchanged text)."""
    table, longest = _reader_for(scheme)
    case = _SCHEMES[scheme]["case"]
    text = _nfc(text)
    low = text if case else text.lower()
    out: list = []
    consonant = False                   # the last item was a consonant without its vowel
    i, n = 0, len(text)
    while i < n:
        hit = None
        for size in range(min(longest, n - i), 0, -1):
            val = table.get(low[i:i + size])
            if (scheme == "itrans" and low[i:i + size] in ("LLi", "LLI") and not consonant
                    and i and low[i - 1].isalpha()):
                val = None                      # "haLLi" is ಹಳ್ಳಿ; vocalic L is in "kLLipta"
            if val is not None:
                hit = (size, val)
                break
        if hit is None:
            if (scheme == "iso" and low[i] == ":" and low[i + 1:i + 2] in ("i", "u")
                    and i and low[i - 1] == "a" and not consonant):
                i += 1                          # ISO "a:i": the two vowels stay apart
                continue
            if consonant:
                out.append(VIRAMA)
                consonant = False
            out.append(text[i])
            i += 1
            continue
        size, val = hit
        if (scheme == "iast" and val == [(_C, 0x33)]
                and not (i + size < n and low[i + size] in "aāiīuūeoṛṝ")
                and (out[-1] != 0x33 if consonant else
                     not (i and (low[i - 1].isalpha() or unicodedata.combining(low[i - 1]))))):
            # IAST writes vocalic L and the consonant ಳ alike. It is the vowel after another
            # consonant (kḷpta) and at the start of a word (ḷkāra), not in haḷḷi or bāḷ
            val = [(_V, V_L)]
        for kind, off in val:
            if kind == _C:
                if consonant:
                    out.append(VIRAMA)
                out.append(off)
                consonant = True
            elif kind == _V:
                if consonant:
                    if SIGN[off] is not None:
                        out.append(SIGN[off])
                else:
                    out.append(off)
                consonant = False
            elif kind == _M:
                if consonant:
                    out.append(VIRAMA)
                out.append(off)
                consonant = False
            elif off == NUKTA:          # after its consonant, which still waits for a vowel
                out.append(NUKTA)
            elif off == VIRAMA:
                out.append(VIRAMA)
                consonant = False
            else:
                if consonant:
                    out.append(VIRAMA)
                    consonant = False
                out.append("।" if off == -1 else "॥" if off == -2 else off)
        i += size
    if consonant:
        out.append(VIRAMA)
    return out


def _items_to_roman(items: list, scheme: str) -> str:
    sc = _SCHEMES[scheme]
    vowels, cons, nukta = sc["vowels"], sc["cons"], sc["nukta"]
    out: list[str] = []
    pending = False                     # a consonant waits: "a" unless a sign or virama follows
    n = len(items)
    k = 0
    while k < n:
        x = items[k]
        if x in (ZWJ, ZWNJ):
            k += 1
            continue
        if isinstance(x, str):
            if pending:
                out.append("a")
                pending = False
            out.append(_DANDA_ROMAN.get(x, x))
        elif x in CONSONANTS:
            if pending:
                out.append("a")
            if k + 1 < n and items[k + 1] == NUKTA:
                out.append(nukta.get(x) or cons.get(x, ""))
                k += 1
            else:
                out.append(cons.get(x, ""))
            pending = True
        elif x in NUKTA_FORMS:
            if pending:
                out.append("a")
            base = NUKTA_FORMS[x]
            out.append(nukta.get(base) or cons.get(base, ""))
            pending = True
        elif x in VOWEL_OF_SIGN:
            out.append(vowels.get(VOWEL_OF_SIGN[x], ""))
            pending = False
        elif x == VIRAMA:
            pending = False
        elif x == NUKTA:
            pass
        else:
            inherent = pending
            if pending:
                out.append("a")
                pending = False
            if x in vowels:
                if inherent and scheme == "iso" and x in (V_I, V_U):
                    out.append(":")     # ISO 15919: "a:i" is ಅಇ (प्रउग pra:uga), "ai" is ಐ
                out.append(vowels[x])
            elif x in sc["marks"]:
                out.append(sc["marks"][x])
            elif x in sc["alone"]:
                out.append(sc["alone"][x])
            elif x in DIGITS:
                out.append(str(x - 0x66))
        k += 1
    if pending:
        out.append("a")
    return "".join(out)


def _items_to_script(items: list, key: str, digits: bool) -> str:
    out: list[str] = []
    for x in items:
        if isinstance(x, str):
            if digits and "0" <= x <= "9":
                out.append(_encode_offset(0x66 + ord(x) - 48, key))
            else:
                out.append(x)
        else:
            out.append(_encode_offset(x, key))
    return "".join(out)


# ---------------------------------------------------------------------------
def transliterate(text: str, target: str, source: str = AUTO, digits: bool = False) -> str:
    """Write `text` in `target` (a script key or a Latin scheme).
    source: AUTO (every Indian script in the text), a script key or a Latin scheme.
    digits: also write European digits 0-9 as the target script's digits."""
    if not text:
        return text
    if target not in SCRIPTS and target not in _SCHEMES:
        raise ValueError(f"unknown script: {target}")
    if source == target:
        return text
    if source in _SCHEMES:
        items = _roman_to_items(text, source)
    elif source == AUTO or source in SCRIPTS:
        # text already in the target script is copied as it is
        items = _items(text, source, keep=target if target in SCRIPTS else None)
    else:
        raise ValueError(f"unknown script: {source}")
    if target in SCRIPTS:
        return _items_to_script(items, target, digits)
    return _items_to_roman(items, target)


def detect(text: str) -> Optional[str]:
    """The Indian script most letters of `text` are in (None: none)."""
    counts: dict[str, int] = {}
    for ch in text[:20000]:
        sc = script_of(ch)
        if sc:
            counts[sc] = counts.get(sc, 0) + 1
    return max(counts, key=counts.get) if counts else None


# ---------------------------------------------------------------- documents

def transliterate_blocks(blocks, target: str, source: str = AUTO, digits: bool = False) -> list:
    """Copies of document blocks (document.Block) with their text transliterated. Bold and
    italic words keep their formatting; table cells are transliterated one by one."""
    import copy
    out = []
    for b in blocks:
        nb = copy.copy(b)
        if b.rows is not None:
            nb.rows = [[transliterate(c, target, source, digits) for c in row] for row in b.rows]
        runs = b.valid_runs()
        if runs and len(runs) > 1 and not _run_splits_word(runs):
            nb.runs = [[transliterate(t, target, source, digits), f] for t, f in runs]
            nb.text = "".join(r[0] for r in nb.runs)
        else:
            nb.text = transliterate(b.text, target, source, digits)
            nb.runs = ([[nb.text, runs[0][1]]] if runs and len(runs) == 1 else None)
        out.append(nb)
    return out


def _run_splits_word(runs) -> bool:
    """Does a change of formatting fall inside a word? (Such runs are transliterated as one
    text, so the word is written right, and lose their formatting.)"""
    for (a, _), (b, _) in zip(runs, runs[1:]):
        if a and b and not a[-1].isspace() and not b[0].isspace() and \
                (script_of(a[-1]) or script_of(b[0]) or a[-1].isalpha() and b[0].isalpha()):
            return True
    return False


def transliterate_notes(notes: dict, target: str, source: str = AUTO,
                        digits: bool = False) -> dict:
    return {k: transliterate(v, target, source, digits) for k, v in (notes or {}).items()}
