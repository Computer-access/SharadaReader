"""Braille: liblouis translation and BRF (Braille Ready Format) files.

liblouis (https://liblouis.io, LGPL) does the translation; the C core loads it at run
time and lays the braille out on pages. A BRF file is North American Braille ASCII,
40 cells x 25 lines, CR LF line ends and a form feed after every page: the format that
Duxbury DBT opens ("Braille Ready Format"), embossers print and notetakers read.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from . import native
from .config import PROGRAM_DIR
from .document import PAGE_BREAK, Block, serialize

log = logging.getLogger(__name__)


class BrailleError(RuntimeError):
    pass


# scripts handled with their own table (keys used by the C core) and the default tables
SCRIPTS = [
    # key, name shown to the user, default table
    ("Latin", "English and other Latin-script text", "en-ueb-g2.ctb"),
    ("Devanagari", "Devanagari (Sanskrit, Hindi, Marathi)", "auto"),
    ("Kannada", "Kannada  ಕನ್ನಡ", "kn.tbl"),
    ("Telugu", "Telugu  తెలుగు", "te.tbl"),
    ("Tamil", "Tamil  தமிழ்", "ta-ta-g1.ctb"),
    ("Malayalam", "Malayalam  മലയാളം", "ml.tbl"),
    ("Bengali", "Bengali  বাংলা", "bn.tbl"),
    ("Gujarati", "Gujarati  ગુજરાતી", "gu.tbl"),
    ("Gurmukhi", "Punjabi (Gurmukhi)  ਪੰਜਾਬੀ", "pa.tbl"),
    ("Oriya", "Odia  ଓଡ଼ିଆ", "or.tbl"),
]
DEVANAGARI_AUTO = {"san": "sa.tbl", "hin": "hi.tbl", "mar": "mr.tbl", "nep": "np-in-g1.utb"}

# extra names for tables without "#-display-name" metadata
KNOWN_NAMES = {
    "ka-in-g1.utb": "Kannada Bharati braille (with English grade 1)",
    "sa-in-g1.utb": "Sanskrit Bharati braille (with English grade 1)",
    "hi-in-g1.utb": "Hindi Bharati braille (with English grade 1)",
    "mr-in-g1.utb": "Marathi Bharati braille (with English grade 1)",
    "te-in-g1.utb": "Telugu Bharati braille (with English grade 1)",
    "ml-in-g1.utb": "Malayalam Bharati braille (with English grade 1)",
    "gu-in-g1.utb": "Gujarati Bharati braille (with English grade 1)",
    "pu-in-g1.utb": "Punjabi Bharati braille (with English grade 1)",
    "or-in-g1.utb": "Odia Bharati braille (with English grade 1)",
    "be-in-g1.utb": "Bengali Bharati braille (with English grade 1)",
    "np-in-g1.utb": "Nepali Bharati braille (with English grade 1)",
    "en-in-g1.ctb": "English grade 1 (India)",
    "en-us-g1.ctb": "English (US, EBAE) uncontracted braille",
    "en-us-g2.ctb": "English (US, EBAE) contracted braille",
}

# Quick braille: main language of the document -> changes to the last braille settings
QUICK_CHOICES = [
    ("auto", "Last settings (a table for each script)", {}),
    ("san", "Sanskrit  संस्कृतम्", {"Devanagari": "sa.tbl"}),
    ("hin", "Hindi  हिन्दी", {"Devanagari": "hi.tbl"}),
    ("mar", "Marathi  मराठी", {"Devanagari": "mr.tbl"}),
    ("kan", "Kannada  ಕನ್ನಡ", {"Kannada": "kn.tbl"}),
    ("tel", "Telugu  తెలుగు", {"Telugu": "te.tbl"}),
    ("tam", "Tamil  தமிழ்", {"Tamil": "ta-ta-g1.ctb"}),
    ("mal", "Malayalam  മലയാളം", {"Malayalam": "ml.tbl"}),
    ("ben", "Bengali  বাংলা", {"Bengali": "bn.tbl"}),
    ("guj", "Gujarati  ગુજરાતી", {"Gujarati": "gu.tbl"}),
    ("pan", "Punjabi  ਪੰਜਾਬੀ", {"Gurmukhi": "pa.tbl"}),
    ("ori", "Odia  ଓଡ଼ିଆ", {"Oriya": "or.tbl"}),
    ("eng1", "English, uncontracted (UEB grade 1)", {"Latin": "en-ueb-g1.ctb"}),
    ("eng2", "English, contracted (UEB grade 2)", {"Latin": "en-ueb-g2.ctb"}),
]


QUICK_KEYS = [k for k, _, _ in QUICK_CHOICES]


def quick_config(cfg: dict, key: str) -> dict:
    """The braille settings for a Quick braille choice (the saved settings stay as they are)."""
    out = dict(cfg)
    changes = next((c for k, _, c in QUICK_CHOICES if k == key), {})
    if changes:
        out["mode"] = "auto"
        out["tables"] = dict(cfg.get("tables") or {}, **changes)
    return out


def main_table(cfg: dict) -> str:
    """The "Braille table" setting: a QUICK_CHOICES key or a liblouis table file."""
    main = cfg.get("main")
    if not main:                                   # settings of version 1.1
        main = cfg.get("single_table") if cfg.get("mode") == "single" else "auto"
    return main or "auto"


def effective_config(cfg: dict) -> dict:
    """Settings ready for conversion: the main table turned into mode + tables."""
    main = main_table(cfg)
    if main in QUICK_KEYS:
        out = quick_config(cfg, main)
        out["mode"] = "auto"
        return out
    return dict(cfg, mode="single", single_table=main)


# table file name prefixes of every script (language codes of liblouis table names)
SCRIPT_PREFIXES = {
    "Latin": ("en",),
    "Devanagari": ("hi", "sa", "mr", "np", "ne", "kok"),
    "Kannada": ("kn", "ka-in"),
    "Telugu": ("te",),
    "Tamil": ("ta",),
    "Malayalam": ("ml",),
    "Bengali": ("bn", "be-in", "as-in"),
    "Gujarati": ("gu",),
    "Gurmukhi": ("pa", "pu-in"),
    "Oriya": ("or",),
}


def tables_for_script(key: str) -> list[tuple[str, str]]:
    """[(file, name)] of the tables for one script, e.g. only Kannada tables for Kannada."""
    prefixes = SCRIPT_PREFIXES.get(key, ())

    def fits(name: str) -> bool:
        n = name.lower()
        return any(n.startswith(p + sep) for p in prefixes for sep in ("-", ".", "_")) or \
            any(p.endswith("-in") and n.startswith(p) for p in prefixes)

    try:
        return [(f, name) for f, name in list_tables() if fits(f)]
    except BrailleError:
        return []


def main_choices() -> list[tuple[str, str]]:
    """[(key, label)] for the one "Braille table" list: Automatic, the languages, then every
    other liblouis table by name."""
    out = [(k, t) for k, t, _ in QUICK_CHOICES]
    out[0] = ("auto", "Automatic (detects the language of the text)")
    try:
        out += [(f, f"{name} ({f})") for f, name in list_tables()]
    except BrailleError:
        pass
    return out


PRINT_PAGE_CHOICES = [
    ("both", "Change line and number at the top right (BANA)"),
    ("line", "Change line only"),
    ("top", "Number at the top right only"),
    ("none", "None"),
]
BRAILLE_NUMBER_CHOICES = [("bottom", "Bottom right"), ("top", "Top right"), ("none", "None")]
HEADING_CHOICES = [
    ("bana", "Braille standard (centred, cell 5, cell 7)"),
    ("centred", "All headings centred"),
    ("source", "As in the document"),
]
TABLE_CHOICES = [("columns", "Columns when they fit, else linear"),
                 ("linear", "Always linear")]
OUTPUT_CHOICES = [("brf", "BRF file (Duxbury DBT, embossers, notetakers)"),
                  ("unicode", "Unicode braille text (.txt)")]

_lock = threading.Lock()
_loaded: str | None = None
_tables_dir: Path | None = None
_tables_cache: dict[str, list[tuple[str, str]]] = {}


# ----------------------------------------------------------------------
# finding and loading liblouis
# ----------------------------------------------------------------------
def candidates() -> list[tuple[Path, Path]]:
    """(liblouis.dll, tables folder) in the order they are tried."""
    out = []
    env = os.environ.get("SHARADA_LIBLOUIS")
    if env:
        dll = Path(env)
        out.append((dll, Path(os.environ.get("SHARADA_LIBLOUIS_TABLES") or dll.parent / "tables")))
    out.append((PROGRAM_DIR / "data" / "liblouis" / "liblouis.dll",
                PROGRAM_DIR / "data" / "liblouis" / "tables"))
    for base in {os.environ.get("ProgramW6432", ""), os.environ.get("ProgramFiles", ""),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")}:
        if base:
            nvda = Path(base) / "NVDA"
            out.append((nvda / "liblouis.dll", nvda / "louis" / "tables"))
    return out


def load() -> str:
    """Load liblouis once; returns its version or raises BrailleError."""
    global _loaded, _tables_dir
    with _lock:
        if _loaded:
            return _loaded
        lib = native.lib()
        errors = []
        for dll, tables in candidates():
            if dll.is_file() and tables.is_dir():
                if lib.braille_load(str(dll), str(tables)):
                    _loaded = lib.braille_version() or "?"
                    _tables_dir = tables
                    log.info("liblouis %s from %s", _loaded, dll)
                    return _loaded
                errors.append(f"{dll}: {lib.braille_error()}")
        raise BrailleError(
            "liblouis, the braille translator, was not found. Install Sharada Reader again with "
            "its installer, or put liblouis.dll and its tables folder into "
            f"{PROGRAM_DIR / 'data' / 'liblouis'}."
            + ("\n" + "\n".join(errors) if errors else ""))


def tables_dir() -> Path:
    load()
    return _tables_dir


def status() -> str:
    try:
        ver = load()
        return f"liblouis {ver}, {len(list_tables())} braille tables ({tables_dir()})"
    except BrailleError as exc:
        return str(exc).split("\n")[0]


def list_tables() -> list[tuple[str, str]]:
    """[(file name, readable name)] of the translation tables, sorted by name."""
    folder = str(tables_dir())
    if folder in _tables_cache:
        return _tables_cache[folder]
    found = []
    for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
        if not entry.is_file() or not entry.name.lower().endswith((".ctb", ".utb", ".tbl")):
            continue
        name = KNOWN_NAMES.get(entry.name)
        kind = ""
        if not name:
            try:
                with open(entry.path, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh):
                        if i > 80:
                            break
                        if line.startswith("#-display-name:"):
                            name = line.split(":", 1)[1].strip()
                        elif line.startswith("#+type:"):
                            kind = line.split(":", 1)[1].strip()
            except OSError:
                continue
        if (name and kind != "computer") or entry.name in KNOWN_NAMES:
            found.append((entry.name, name))
    found.sort(key=lambda t: t[1].lower())
    _tables_cache[folder] = found
    return found


def table_label(name: str) -> str:
    for file, label in list_tables():
        if file == name:
            return f"{label} ({file})"
    return name


# ----------------------------------------------------------------------
# options and conversion
# ----------------------------------------------------------------------
def resolve_tables(cfg: dict, sample: str = "") -> dict[str, str]:
    """table option values: {"table": main table, "table.<Script>": ...}."""
    from .ocr.indic import guess_devanagari_language
    out = {}
    per = cfg.get("tables", {}) or {}
    for key, _, default in SCRIPTS:
        t = per.get(key) or default
        if key == "Devanagari" and t == "auto":
            t = DEVANAGARI_AUTO.get(guess_devanagari_language(sample), "hi.tbl")
        out[f"table.{key}"] = t
    if cfg.get("mode") == "single":
        main = cfg.get("single_table") or per.get("Latin") or "en-ueb-g2.ctb"
        return {"table": main}
    out["table"] = out["table.Latin"]
    return out


def options(cfg: dict, sample: str = "", first_label: str = "1") -> str:
    o = resolve_tables(cfg, sample)
    o.update({
        "width": int(cfg.get("width", 40)),
        "height": int(cfg.get("height", 25)),
        "page_numbers": cfg.get("page_numbers", "bottom"),
        "print_pages": cfg.get("print_pages", "both"),
        "print_first": first_label or "1",
        "first_page": int(cfg.get("first_page", 1)),
        "headings": cfg.get("headings", "bana"),
        "para_indent": max(0, int(cfg.get("para_cell", 3)) - 1),
        "runover": max(0, int(cfg.get("runover_cell", 1)) - 1),
        "blank_paragraphs": int(bool(cfg.get("blank_paragraphs", False))),
        "line_breaks": int(bool(cfg.get("line_breaks", True))),
        "tables": cfg.get("tables_layout", "columns"),
        "emphasis": int(bool(cfg.get("emphasis", False))),
        "output": cfg.get("output", "brf"),
        "case": "lower" if cfg.get("lower_case") else "upper",
        "formfeed": int(bool(cfg.get("formfeed", True))),
    })
    return "\n".join(f"{k}={str(v).replace(chr(10), ' ')}" for k, v in o.items())


def _stream(pages: list[list[Block]], labels: list[str]) -> str:
    blocks: list[Block] = []
    for i, page in enumerate(pages):
        if i:
            blocks.append(Block(PAGE_BREAK, labels[i] if i < len(labels) else str(i + 1)))
        blocks.extend(b for b in page if b.kind != PAGE_BREAK)
    return serialize(blocks)


def convert(pages: list[list[Block]], cfg: dict, labels: list[str] | None = None) -> bytes:
    """Pages of blocks -> the bytes of a .brf file (or UTF-8 Unicode braille)."""
    load()
    labels = labels or [str(i + 1) for i in range(len(pages))]
    sample = " ".join(b.plain() for page in pages for b in page)[:20000]
    opts = options(effective_config(cfg), sample, labels[0] if labels else "1")
    lib = native.lib()
    with _lock:
        try:
            out = lib.export_brf(_stream(pages, labels), opts)
        except native.NativeError:
            raise BrailleError("Braille translation failed: " + (lib.braille_error() or
                                                                  "unknown error")) from None
    if cfg.get("output") == "unicode":
        return out.encode("utf-8")
    return out.encode("ascii", "replace")


def translate(text: str, cfg: dict) -> str:
    """Text -> Unicode braille (for a preview)."""
    load()
    lib = native.lib()
    with _lock:
        try:
            return lib.braille_translate(text, options(effective_config(cfg), text))
        except native.NativeError:
            raise BrailleError(lib.braille_error() or "Braille translation failed") from None


def extension(cfg: dict) -> str:
    return ".txt" if cfg.get("output") == "unicode" else ".brf"
