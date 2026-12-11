"""Transliteration between the Indian scripts and Roman (ISO 15919, IAST, Harvard-Kyoto, ITRANS).

The nine Brahmi-derived scripts of Unicode (Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil,
Telugu, Kannada, Malayalam) share one layout: the same letter sits at the same place in every
block. Text is first read into these places ("offsets", 0x00-0x7F, the Devanagari numbering), then
written out in the chosen script or Roman scheme. A letter a script does not have is written with
its nearest letter (Tamil has no kha, so kha becomes ka; Gurmukhi has no short e, so e).
Characters that are not Indian letters (English, punctuation, numbers in other scripts) are kept
as they are when the source is an Indian script.

    transliterate("ಕನ್ನಡ", "kannada", "devanagari") -> "कन्नड"
    transliterate("ಕನ್ನಡ", "auto", "iso")          -> "kannaḍa"
    transliterate("saṃskṛtam", "iast", "kannada")    -> "ಸಂಸ್ಕೃತಮ್"
"""
from __future__ import annotations

import unicodedata

# ---------------------------------------------------------------- scripts
SCRIPTS = {                       # key: (first code point of the Unicode block, name)
    "devanagari": (0x0900, "Devanagari (Hindi, Marathi, Sanskrit)"),
    "bengali": (0x0980, "Bengali (Bangla, Assamese)"),
    "gurmukhi": (0x0A00, "Gurmukhi (Punjabi)"),
    "gujarati": (0x0A80, "Gujarati"),
    "oriya": (0x0B00, "Odia"),
    "tamil": (0x0B80, "Tamil"),
    "telugu": (0x0C00, "Telugu"),
    "kannada": (0x0C80, "Kannada"),
    "malayalam": (0x0D00, "Malayalam"),
}
ROMAN = {
    "iso": "Roman, ISO 15919",
    "iast": "Roman, IAST",
    "hk": "Roman, Harvard-Kyoto (plain letters)",
    "itrans": "Roman, ITRANS (plain letters)",
}
AUTO = "auto"
_BASE_TO_SCRIPT = {base: key for key, (base, _) in SCRIPTS.items()}
FIRST, LAST = 0x0900, 0x0D7F

# offsets (Devanagari numbering)
CANDRABINDU, ANUSVARA, VISARGA = 0x01, 0x02, 0x03
NUKTA, AVAGRAHA, VIRAMA, OM = 0x3C, 0x3D, 0x4D, 0x50
DANDA, DOUBLE_DANDA = 0x64, 0x65
VOWELS = set(range(0x05, 0x15)) | {0x60, 0x61}
CONSONANTS = set(range(0x15, 0x3A))
SIGNS = set(range(0x3E, 0x4D)) | {0x62, 0x63}
DIGITS = range(0x66, 0x70)
SIGN_OF = {v: v + 0x38 for v in range(0x06, 0x15)}
SIGN_OF.update({0x0C: 0x62, 0x60: 0x44, 0x61: 0x63})
VOWEL_OF_SIGN = {s: v for v, s in SIGN_OF.items()}

# consonant + nukta written as one letter: offset pair -> the letter's own offset, when it has one
_NUKTA_LETTER = {0x28: 0x29, 0x30: 0x31, 0x33: 0x34}

# letters of one script that have no place of their own in the shared layout
_SPECIAL_IN = {
    0x09CE: (0x24, VIRAMA),            # Bengali khanda ta
    0x09F0: (0x30,), 0x09F1: (0x35,),  # Assamese ra, wa
    0x0A70: (ANUSVARA,),               # Gurmukhi tippi
    0x0B71: (0x35,),                   # Odia wa
    0x0BD0: (OM,),                     # Tamil om
    0x0CDE: (0x34,),                   # Kannada llla (named FA in Unicode)
    0x0CF1: (VISARGA,), 0x0CF2: (VISARGA,),
    0x0D7A: (0x23, VIRAMA), 0x0D7B: (0x28, VIRAMA), 0x0D7C: (0x30, VIRAMA),
    0x0D7D: (0x32, VIRAMA), 0x0D7E: (0x33, VIRAMA), 0x0D7F: (0x15, VIRAMA),
    0x0D54: (0x2E, VIRAMA), 0x0D55: (0x2F, VIRAMA), 0x0D56: (0x34, VIRAMA),
    0x0D4E: (0x30, VIRAMA),            # Malayalam dot reph
}
_GEMINATE = 0x0A71                     # Gurmukhi addak: the next consonant is doubled
_SPECIAL_OUT = {"kannada": {0x34: "ೞ"}, "bengali": {0x35: "ব"}}

# the nearest letter when a script lacks one (tried in order, each again with its own fallback)
_FALLBACK = {
    CANDRABINDU: (ANUSVARA,), 0x0D: (0x0F,), 0x0E: (0x0F,), 0x11: (0x13,), 0x12: (0x13,),
    0x45: (0x47,), 0x46: (0x47,), 0x49: (0x4B,), 0x4A: (0x4B,),
    0x0B: (0x30, 0x3F), 0x60: (0x30, 0x40), 0x0C: (0x32, 0x3F), 0x61: (0x32, 0x40),
    0x43: (VIRAMA, 0x30, 0x3F), 0x44: (VIRAMA, 0x30, 0x40),
    0x62: (VIRAMA, 0x32, 0x3F), 0x63: (VIRAMA, 0x32, 0x40),
    0x16: (0x15,), 0x17: (0x15,), 0x18: (0x15,), 0x1B: (0x1A,), 0x1D: (0x1C,), 0x1C: (0x1A,),
    0x20: (0x1F,), 0x21: (0x1F,), 0x22: (0x1F,), 0x25: (0x24,), 0x26: (0x24,), 0x27: (0x24,),
    0x2B: (0x2A,), 0x2C: (0x2A,), 0x2D: (0x2A,), 0x29: (0x28,), 0x31: (0x30,),
    0x34: (0x33,), 0x33: (0x32,), 0x35: (0x2C,), 0x36: (0x38,), 0x37: (0x36,),
    OM: (0x13, ANUSVARA), NUKTA: (), AVAGRAHA: None, DANDA: None, DOUBLE_DANDA: None,
}

# ---------------------------------------------------------------- Roman schemes
_CONS = [0x15, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23,
         0x24, 0x25, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32,
         0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39]
_VOW = [0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x60, 0x0C, 0x61, 0x0D, 0x0E, 0x0F, 0x10, 0x11,
        0x12, 0x13, 0x14]
_NUK = [0x15, 0x16, 0x17, 0x1C, 0x21, 0x22, 0x2B, 0x2F]     # consonants with a nukta form


def _scheme(cons: str, vowels: str, nukta: str, marks: dict) -> dict:
    """cons/vowels/nukta: space separated, in the order of _CONS/_VOW/_NUK; the first spelling is
    written, every spelling (also after "/") is read."""
    c = [w.split("/") for w in cons.split()]
    v = [w.split("/") for w in vowels.split()]
    n = [w.split("/") for w in nukta.split()]
    assert len(c) == len(_CONS) and len(v) == len(_VOW) and len(n) == len(_NUK)
    return {"cons": dict(zip(_CONS, c)), "vowels": dict(zip(_VOW, v)),
            "nukta": dict(zip(_NUK, n)),
            "marks": {k: (m.split("/") if isinstance(m, str) else m) for k, m in marks.items()}}


_ISO_CONS = "k kh g gh ṅ c ch j jh ñ ṭ ṭh ḍ ḍh ṇ t th d dh n ṉ p ph b bh m y r ṟ l ḷ ḻ v ś ṣ s h"
SCHEMES = {
    "iso": _scheme(
        _ISO_CONS,
        "a ā i ī u ū r̥ r̥̄ l̥ l̥̄ ê e ē ai ô o ō au",
        "q k͟h ġ z ṛ ṛh f ẏ",
        {CANDRABINDU: "m̐", ANUSVARA: "ṁ/ṃ", VISARGA: "ḥ", AVAGRAHA: "'", OM: "ōṁ",
         DANDA: "|", DOUBLE_DANDA: "||"}),
    "iast": _scheme(
        _ISO_CONS,
        "a ā i ī u ū ṛ ṝ l̥ l̥̄ ê ĕ e ai ô ŏ o au",       # ḷ is the consonant ळ ಳ
        "q k͟h ġ z ṛ ṛh f ẏ",
        {CANDRABINDU: "m̐", ANUSVARA: "ṃ/ṁ", VISARGA: "ḥ", AVAGRAHA: "'", OM: "oṃ",
         DANDA: "|", DOUBLE_DANDA: "||"}),
    "hk": _scheme(
        "k kh g gh G c ch j jh J T Th D Dh N t th d dh n ^n p ph b bh m y r ^r l L zh v z S s h",
        "a A/aa i I/ii u U/uu R RR lR lRR ^E ^e e ai ^O ^o o au",
        "q K Gh/.g Z/.j .D .Dh f Y",
        {CANDRABINDU: "~", ANUSVARA: "M", VISARGA: "H", AVAGRAHA: "'", OM: "OM",
         DANDA: "|", DOUBLE_DANDA: "||"}),
    "itrans": _scheme(
        "k kh g gh ~N ch Ch/chh j jh ~n T Th D Dh N t th d dh n ^n p ph b bh m y r ^r l L zh v/w "
        "sh Sh/shh s h",
        "a aa/A i ii/I u uu/U RRi/R^i RRI/R^I LLi/L^i LLI/L^I .e ^e e ai .o ^o o au",
        "q K G z .D .Dh f Y",
        {CANDRABINDU: ".N", ANUSVARA: "M/.n", VISARGA: "H", AVAGRAHA: ".a", OM: "OM",
         DANDA: "|", DOUBLE_DANDA: "||"}),
}
_CASELESS = {"iso", "iast"}          # Roman schemes where capitals mean the same letter


def choices() -> list[tuple[str, str]]:
    """(key, name) of every target: the scripts, then the Roman schemes."""
    return [(k, n) for k, (_, n) in SCRIPTS.items()] + list(ROMAN.items())


def source_choices() -> list[tuple[str, str]]:
    return [(AUTO, "Any Indian script (detected letter by letter)")] + choices()


def name_of(key: str) -> str:
    return SCRIPTS[key][1] if key in SCRIPTS else ROMAN.get(key, key)


# ---------------------------------------------------------------- reading
def _read_script(text: str, source: str) -> list:
    """Text -> list of offsets (int) and pieces of text kept as they are (str)."""
    only = SCRIPTS[source][0] if source in SCRIPTS else None
    out: list = []
    geminate = False
    for ch in unicodedata.normalize("NFC", text):
        cp = ord(ch)
        base = cp & ~0x7F
        if not (FIRST <= cp <= LAST) or (only is not None and base != only
                                          and cp not in (0x0964, 0x0965)):
            out.append(ch)
            geminate = False
            continue
        if cp == _GEMINATE:
            geminate = True
            continue
        offs = _SPECIAL_IN.get(cp, (cp - base,))
        if geminate and offs[0] in CONSONANTS:
            out.extend((offs[0], VIRAMA))
        geminate = False
        for off in offs:
            if off == NUKTA and out and isinstance(out[-1], int):
                prev = out[-1]
                if prev in _NUKTA_LETTER:
                    out[-1] = _NUKTA_LETTER[prev]
                    continue
                if base == 0x0A00 and prev in (0x32, 0x38):   # Gurmukhi lla, sha
                    out[-1] = 0x33 if prev == 0x32 else 0x36
                    continue
            if off == 0x0A70 - 0x0A00:
                off = ANUSVARA
            out.append(off)
    return out


def _read_roman(text: str, scheme: str) -> list:
    sch = SCHEMES[scheme]
    table: dict[str, tuple[str, tuple]] = {}
    for off, spellings in sch["cons"].items():
        for s in spellings:
            table[s] = ("C", (off,))
    for off, spellings in sch["nukta"].items():
        for s in spellings:
            table.setdefault(s, ("C", (off, NUKTA)))
    for off, spellings in sch["vowels"].items():
        for s in spellings:
            table[s] = ("V", (off,))
    for off, spellings in sch["marks"].items():
        if off == OM:                      # written only: "ōṁ" also reads as ō + ṁ
            continue
        for s in spellings:
            table[s] = ("M", (off,))
    caseless = scheme in _CASELESS
    src = unicodedata.normalize("NFC", text)
    look = src.lower() if caseless else src
    table_n = {unicodedata.normalize("NFC", k): v for k, v in table.items()}
    keys = sorted(table_n, key=len, reverse=True)
    longest = max(len(k) for k in keys)
    out: list = []
    pending = False                        # a consonant still without its vowel
    i = 0
    while i < len(look):
        hit = None
        for n in range(min(longest, len(look) - i), 0, -1):
            piece = look[i:i + n]
            if piece in table_n:
                hit = (piece, table_n[piece])
                break
        if hit is None:
            ch = src[i]
            if (scheme == "iso" and ch == ":" and not pending and out and isinstance(out[-1], int)
                    and i + 1 < len(look) and look[i + 1] in "iu"):
                i += 1                       # ISO "a:i" keeps a and i apart
                continue
            if pending:
                out.append(VIRAMA)
                pending = False
            out.append(ch)
            i += 1
            continue
        piece, (kind, offs) = hit
        if kind == "C":
            if pending:
                out.append(VIRAMA)
            out.extend(offs)
            pending = True
        elif kind == "V":
            off = offs[0]
            if pending:
                if off != 0x05:
                    out.append(SIGN_OF[off])
                pending = False
            else:
                out.append(off)
        else:
            if pending:
                out.append(VIRAMA)
            pending = False
            out.append(offs[0])
        i += len(piece)
    if pending:
        out.append(VIRAMA)
    return out


# ---------------------------------------------------------------- writing
def _has(base: int, off: int) -> bool:
    return unicodedata.name(chr(base + off), None) is not None


def _letter(script: str, off: int, depth: int = 0) -> str:
    base = SCRIPTS[script][0]
    special = _SPECIAL_OUT.get(script, {}).get(off)
    if special:
        return special
    if off in DIGITS or off in (DANDA, DOUBLE_DANDA):
        if _has(base, off):
            return chr(base + off)
        return chr(0x0900 + off)            # Unicode: every script uses the Devanagari danda
    if _has(base, off):
        return chr(base + off)
    fb = _FALLBACK.get(off, None)
    if fb is None or depth > 3:
        return chr(0x0900 + off) if off != NUKTA else ""
    return "".join(_letter(script, o, depth + 1) for o in fb)


def _write_script(items: list, script: str, western_digits: bool) -> str:
    out = []
    for it in items:
        if isinstance(it, str):
            out.append(it)
        elif western_digits and it in DIGITS:
            out.append(str(it - 0x66))
        else:
            out.append(_letter(script, it))
    return unicodedata.normalize("NFC", "".join(out))


def _write_roman(items: list, scheme: str) -> str:
    sch = SCHEMES[scheme]
    out: list[str] = []
    n = len(items)
    i = 0
    inherent = False                      # the last thing written is a consonant's own "a"
    while i < n:
        it = items[i]
        if isinstance(it, str):
            out.append(it)
            inherent = False
            i += 1
            continue
        if it in CONSONANTS:
            nxt = items[i + 1] if i + 1 < n else None
            if nxt == NUKTA and it in sch["nukta"]:
                out.append(sch["nukta"][it][0])
                i += 1
                nxt = items[i + 1] if i + 1 < n else None
            else:
                out.append(sch["cons"][it][0])
                if nxt == NUKTA:
                    i += 1
                    nxt = items[i + 1] if i + 1 < n else None
            if nxt == VIRAMA:
                i += 2
                inherent = False
            elif nxt in SIGNS:
                out.append(sch["vowels"][VOWEL_OF_SIGN[nxt]][0])
                i += 2
                inherent = False
            else:
                out.append(sch["vowels"][0x05][0])
                i += 1
                inherent = True
            continue
        if it in VOWELS:
            word = sch["vowels"][it][0]
            if inherent and scheme == "iso" and word[:1] in ("i", "u"):
                out.append(":")
            out.append(word)
        elif it in SIGNS:                 # a vowel sign with no consonant before it
            out.append(sch["vowels"][VOWEL_OF_SIGN[it]][0])
        elif it in DIGITS:
            out.append(str(it - 0x66))
        elif it in sch["marks"]:
            out.append(sch["marks"][it][0])
        elif it in (VIRAMA, NUKTA):
            pass
        else:
            out.append(chr(0x0900 + it))
        inherent = False
        i += 1
    return unicodedata.normalize("NFC", "".join(out))


# ---------------------------------------------------------------- public
def transliterate(text: str, source: str, target: str, western_digits: bool = False) -> str:
    """source: AUTO, a script key or a Roman scheme key; target: a script key or a Roman key."""
    if target not in SCRIPTS and target not in SCHEMES:
        raise ValueError(f"unknown target {target!r}")
    if source in SCHEMES:
        items = _read_roman(text, source)
    elif source == AUTO or source in SCRIPTS:
        items = _read_script(text, source)
    else:
        raise ValueError(f"unknown source {source!r}")
    if target in SCRIPTS:
        return _write_script(items, target, western_digits)
    return _write_roman(items, target)


def detect_script(text: str) -> str | None:
    """The Indian script with the most letters in the text, or None."""
    counts: dict[int, int] = {}
    for ch in text:
        cp = ord(ch)
        if FIRST <= cp <= LAST:
            base = cp & ~0x7F
            counts[base] = counts.get(base, 0) + 1
    if not counts:
        return None
    return _BASE_TO_SCRIPT.get(max(counts, key=counts.get))
