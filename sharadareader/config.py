"""Settings (JSON in %APPDATA%\\SharadaReader), paths and logging."""

from __future__ import annotations

import copy
import json
import logging
import logging.handlers
import os
import sys
from pathlib import Path

APP_NAME = "Sharada Reader"           # shown to the user
APP_ID = "SharadaReader"              # folders, files, registry
APP_VERSION = "5.2.0"                 # raise with every change: new feature = minor, fix = patch; a release tag must be v + this
APP_TAGLINE = "Accessible document reader"
# settings folders of the earlier names: Pathaka (1.1-1.2) and Odu Reader (1.0)
OLD_APP_FOLDERS = ("Pathaka", "OduReader")
OLD_APP_FOLDER = OLD_APP_FOLDERS[-1]


def app_dir() -> Path:
    base = os.environ.get("SHARADA_HOME") or os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / APP_ID
    if not d.exists():
        for name in OLD_APP_FOLDERS:                  # keep settings and bookmarks
            old = Path(base) / name
            if (old / "config.json").is_file():
                try:
                    import shutil
                    shutil.copytree(old, d, ignore=shutil.ignore_patterns("logs"))
                except OSError:
                    pass
                break
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_dir() -> Path:
    d = app_dir() / "logs"
    d.mkdir(exist_ok=True)
    return d


_family: str | None = None


def package_family_name() -> str:
    """The MSIX package family name when Sharada Reader runs from the Microsoft Store package,
    else "" (installed with the setup program, or run from the project folder)."""
    global _family
    if _family is None:
        _family = ""
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                n = wintypes.UINT(0)
                k32 = ctypes.windll.kernel32
                if k32.GetCurrentPackageFamilyName(ctypes.byref(n), None) == 122:   # buffer too small
                    buf = ctypes.create_unicode_buffer(n.value)
                    if k32.GetCurrentPackageFamilyName(ctypes.byref(n), buf) == 0:
                        _family = buf.value
            except (AttributeError, OSError):
                pass
    return _family


def is_packaged() -> bool:
    return bool(package_family_name())


def explorer_path(p: Path) -> Path:
    """The folder as File Explorer sees it. In the Store package, Windows keeps what the program
    writes under AppData in the package's own folder (...\\Packages\\<family>\\LocalCache\\...);
    Explorer, outside the package, finds it only there."""
    family = package_family_name()
    local = os.environ.get("LOCALAPPDATA", "")
    if not family or not local:
        return p
    cache = Path(local) / "Packages" / family / "LocalCache"
    for env, sub in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
        base = os.environ.get(env, "")
        try:
            rel = Path(p).resolve().relative_to(Path(base).resolve()) if base else None
        except ValueError:
            rel = None
        if rel is not None:
            mapped = cache / sub / rel
            return mapped if mapped.exists() else p
    return p


def allow_foreground():
    """Let the program Sharada Reader is about to open (a browser, Explorer, the manual, a saved
    file) come to the front. Windows otherwise may open it behind Sharada Reader's window, where
    a keyboard user does not find it."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)      # ASFW_ANY
        except Exception:  # noqa: BLE001
            pass


def open_file(target) -> None:
    """Open a file or folder with its program (os.startfile), in front."""
    allow_foreground()
    os.startfile(str(target))


def open_url(url: str) -> bool:
    """Open a web page in the browser, in front."""
    import webbrowser
    allow_foreground()
    return webbrowser.open(url)


FROZEN = bool(getattr(sys, "frozen", False))      # installed build (PyInstaller)
# folder that holds docs\, data\ and lib\: the project folder, or the folder of SharadaReader.exe
PROGRAM_DIR = Path(sys.executable).resolve().parent if FROZEN \
    else Path(__file__).resolve().parent.parent


def program_data_dir() -> Path:
    """<program>\\data: liblouis, and the OCR engine and languages shared by all users."""
    return PROGRAM_DIR / "data"


def local_data_dir() -> Path:
    """%LOCALAPPDATA%\\SharadaReader\\data: for downloads when the program folder is read-only
    (for example C:\\Program Files without write permission)."""
    base = os.environ.get("SHARADA_LOCAL_DATA") or os.environ.get("LOCALAPPDATA") or str(app_dir())
    return Path(base) / APP_ID / "data"


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        test = d / ".write-test"
        test.write_text("ok")
        test.unlink()
        return True
    except OSError:
        return False


_data_dir: Path | None = None


def portable_dir() -> Path:
    """Where the OCR engine and languages are downloaded: the program's data folder when it
    can be written to (so every user and every way of starting Sharada Reader shares them),
    otherwise the user's local data folder."""
    global _data_dir
    if _data_dir is None:
        prog = program_data_dir()
        _data_dir = prog if _writable(prog) else local_data_dir()
    return _data_dir


def data_dirs() -> list[Path]:
    """All folders that may hold OCR data: the download folder first."""
    out = [portable_dir()]
    base = os.environ.get("SHARADA_LOCAL_DATA") or os.environ.get("LOCALAPPDATA") or ""
    old = [Path(base) / name / "data" for name in OLD_APP_FOLDERS] if base else []
    for d in (program_data_dir(), local_data_dir(), *old):     # also data of the old names
        if d not in out:
            out.append(d)
    return out


def tessdata_dir() -> Path:
    env = os.environ.get("SHARADA_TESSDATA")
    d = Path(env) if env else portable_dir() / "tessdata"
    d.mkdir(parents=True, exist_ok=True)
    return d


LOG_FILE_NAME = "sharadareader.log"

CONFIG_VERSION = 4

DEFAULTS: dict = {
    "version": CONFIG_VERSION,
    "general": {
        "recent_files": [],
        "recent_max": 9,
        "restore_position": True,
        "positions": {},            # path -> [page, caret]
        "bookmarks": {},            # path -> [[page, caret, name], ...]
        "page_chars": 4000,         # virtual page size for Word/RTF/TXT files
        "detect_pdf_tables": True,
        "auto_ocr_empty_pages": True,
        "arrow_page_turn": True,    # Down on the last line / Up on the first line turns the page
        "clean_ocr_text": True,
        "language": "en",
        "ui_language": "en",        # interface: en | kn (Kannada) | hi (Hindi); needs a restart
        "keep_line_breaks": True,   # show the lines of a document as they are in the file
        "file_types": [],           # file groups Sharada Reader opens; [] = all (see importers.FILE_GROUPS)
        "check_updates": False,     # ask GitHub for a newer release at start, at most once a day
        "last_update_check": 0,     # time.time() of the last automatic check
        "skip_update_version": "",  # a version the user chose to skip (the automatic check is quiet about it)
    },
    "view": {
        "font_face": "Nirmala UI",     # Latin + all Indian scripts
        "font_size": 14,
        "theme": "system",
        "word_wrap": True,
        "show_status_bar": True,
        "show_toolbar": True,
        "wheel_turns_pages": True,  # the mouse wheel goes on to the next / previous page
        "announce_page_changes": True,
        "page_image_beside_text": False,  # the page of a PDF or image shown next to its text
    },
    "speech": {
        "self_voicing": False,      # speak announcements with SAPI
        "use_screen_reader": True,  # NVDA controller client / JAWS API when present
        "voice": "",
        "rate": 0,
        "volume": 100,
        "highlight_reading": True,
    },
    "ocr": {
        "engine": "chrome",         # chrome (most accurate; Tesseract when its library is missing) | tesseract | gemini | sarvam | google
        "languages": ["auto"],      # "auto" = detect the script of every page
        "use_script_models": True,  # pair Indian languages with their script model
        "devanagari_language": "auto",  # when auto finds Devanagari: auto/hin/san/mar/nep
        "remove_page_numbers": True,    # leave page numbers out of recognised text
        "remove_page_headers": True,    # leave running headers / footers out
        "use_trained_models": True,     # use <lang>_trained models taught by the user
        "ocr_next_page": True,          # recognise the next page in advance while reading
        "remember_pages": True,         # keep recognised pages on disk: stop and continue later
        "priority": "auto",             # OCR / training programs: auto | low | below_normal | normal
        "threads": 0,                   # processor cores for OCR / training, 0 = recommended
        "tesseract_path": "",
        "tessdata_quality": "best", # fast | best  (best is far better for Indic scans)
        "psm": 3,
        "dpi": 300,
        "contrast": True,
        "binarize": False,
        "denoise": True,            # 3x3 median: big gain on noisy Indic scans
        "auto_invert": True,
        "sharpen": False,
        "deskew": True,
        "flatten_light": True,      # even out shadows and light falling off to one side
        "normalize_size": True,     # enlarge small text to the size OCR reads best
        "pad": True,                # white margin around the page
        "google_api_key": "",       # stored protected (DPAPI)
        "gemini_api_key": "",       # stored protected (DPAPI)
        "gemini_model": "",         # empty = automatic (newest Flash model of the key)
        "sarvam_api_key": "",       # stored protected (DPAPI)
        "claude_api_key": "",       # stored protected (DPAPI)
        "claude_model": "",         # empty = cloud.CLAUDE_DEFAULT_MODEL
        "azure_api_key": "",        # stored protected (DPAPI)
        "azure_endpoint": "",       # https://<resource>.cognitiveservices.azure.com
        "accuracy": "recommended",  # recommended (best) | fast | custom (the settings below)
        "ocr_on_scroll": True,      # recognise a page reached with the mouse wheel
        "google_language_hints": "",   # empty = taken from the OCR languages
        "google_feature": "DOCUMENT_TEXT_DETECTION",
        "chrome_path": "",
        "chrome_timeout": 60,
    },
    "web_search": {
        "engine": "Google",
        "custom_template": "",
    },
    "export": {
        "include_page_breaks": True,
        "docx_font": "Calibri",
        "docx_font_size": 11,
        "complex_script_font": "Nirmala UI",
        "html_lang": "auto",        # auto = from the dominant script (kn, hi, ta...)
        "text_line_width": 0,
        "text_encoding": "utf-8",
        "last_format": "docx",
    },
    "images": {
        "auto_ocr": True,           # recognise the text as soon as an image is opened
        "engine": "default",        # default (the OCR engine) | tesseract | chrome | google
        "kind": "auto",             # auto | document (scans, pages) | photo (photos, screenshots)
        "enlarge": True,            # enlarge small images (screenshots) before OCR
        "exif_rotate": True,        # turn photos the way the camera recorded
        "detect_rotation": True,    # turn sideways / upside-down images (Tesseract OSD)
        "camera_id": "",            # camera for File, Scan with camera; "" = automatic
        "camera_name": "",          # its name, to say which one is missing
        "camera_delay": 2,          # seconds before each photo (steady the page, let it focus)
        "camera_auto_capture": True,  # Guide me takes the photo by itself when the page is in place
        "camera_turn": "auto",      # turn camera photos: auto | 0 | 90 | 180 | 270 (degrees clockwise)
        "camera_turns": {},         # what Automatic found for each camera: id -> degrees
        "camera_folder": "",        # where camera scans are kept; "" = Documents\Sharada Reader\Camera scans
    },
    "audio_export": {               # Save as audio and Save as DAISY book
        "synth": "sapi",            # onecore | sapi | espeak | online: ibm_tts | gemini_tts | google_tts | azure_tts | sarvam_tts | elevenlabs
        "voices": {},               # synthesizer -> voice; "" = a voice for each paragraph's language
        "rate": None,               # -10..10; None = the speech rate of Preferences, Speech
        "volume": None,             # 0..100; None = the volume of Preferences, Speech
        "format": "mp3",            # mp3 | wav
        "bitrate": 64,              # MP3 kbit/s: 32 48 64 96 128
        "pitch": 0,                 # -10..10 (0 = the voice's own pitch)
        "variant": "",              # eSpeak NG voice variant ("" = none)
        "pause": 0.35,              # seconds of silence after a paragraph
        "heading_pause": 0.8,       # seconds of silence after a heading
        "espeak_path": "",          # espeak-ng.exe when it is not in the usual folder
        "online_keys": {},          # online voice service -> API key, stored protected (DPAPI)
        "online_models": {},        # online voice service -> model ("" = online_tts default)
        "azure_tts_region": "",     # Azure Speech: region (centralindia) or https:// resource endpoint
        "online_regions": {},       # the same for other services: IBM Watson's service URL or region
        # Save text to audio
        "scope": "all",             # all | page | range | selection
        "audio_split": "whole",     # a key of audiobook.AUDIO_SPLITS
        "split_level": 3,           # headings up to this level start a file
        "every_pages": 10,          # pages in a file
        "every_paragraphs": 50,     # paragraphs in a file
        "minutes": 30,              # minutes of speech in a file
        "size_mb": 50,              # megabytes in a file
        "marker": "",               # a file starts at a paragraph that starts with this text
        "say_pages": False,         # say "Page 5" where a page starts
        "folder": "",               # where the files go; "" = the document's folder
        "own_folder": True,         # a new folder named after the book (when there are many files)
        "pattern": "{book} - {n} - {title}",
        "digits": 0,                # 0 = automatic (at least 2, enough for the last number)
        "start": 1,                 # the first file's number
        "exists": "number",         # number (keep the old file) | replace
        "playlist": True,           # an M3U8 playlist of the files
        "tags": True,               # MP3 tags: title, book, author, track number
        "author": "",
        # DAISY book
        "daisy_split": "headings",  # chapters | headings | pages
        "daisy_level": 3,           # headings up to this level are sections
        "daisy_pages": True,        # the print page numbers in the navigation
        "daisy_zip": False,         # also a ZIP file of the book
        "daisy_publisher": "",
    },
    "braille": {
        "output": "brf",            # brf (Braille ASCII) | unicode (Unicode braille text)
        "mode": "auto",             # auto = a table for every script | single = one table
        "single_table": "en-ueb-g2.ctb",
        "tables": {},               # script -> table file; empty = braille.SCRIPTS default
        "width": 40,                # cells per line
        "height": 25,               # lines per page (0 = no braille pages)
        "page_numbers": "bottom",   # braille page number: bottom | top | none
        "first_page": 1,
        "print_pages": "both",      # both | page | line | top | none
        "headings": "bana",         # bana | centred | source
        "para_cell": 3,             # paragraphs start in cell 3
        "runover_cell": 1,
        "blank_paragraphs": False,
        "line_breaks": True,        # keep verse lines (cell 1, runover cell 3)
        "no_space_before_danda": True,  # "रामः ।" -> "रामः।" in braille
        "tables_layout": "columns", # columns | linear
        "emphasis": False,          # bold / italic / underline indicators
        "lower_case": False,        # BRF letters: upper case (usual) or lower case
        "formfeed": True,           # form feed after every braille page
    },
    "feedback": {
        "email": "",
    },
    "convert": {                    # File, Convert file (pandoc)
        "format": "docx",           # a key of convert.OUTPUTS
        "folder": "",               # where converted files go; "" = next to the file
        "pandoc": "",               # pandoc.exe chosen by the user; "" = found by itself
        "translit": "",             # transliterate into this script on the way; "" = no
        "open_after": False,        # open the converted file with its program
    },
    "translit": {                   # Tools, Transliterate
        "scope": "selection",       # selection | page | document | typed
        "source": "auto",           # auto or a key of translit.SCRIPTS / translit.ROMAN
        "target": "devanagari",
        "digits": False,            # also 0-9 as the script's own digits
    },
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else (app_dir() / "config.json")
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self):
        try:
            if self.path.exists():
                stored = json.loads(self.path.read_text("utf-8"))
                self.data = _merge(DEFAULTS, stored)
                if int(stored.get("version", 1)) < CONFIG_VERSION:
                    self._migrate(int(stored.get("version", 1)))
        except Exception:
            logging.getLogger(__name__).exception("config load failed; using defaults")
            self.data = copy.deepcopy(DEFAULTS)

    def _migrate(self, old: int):
        """Move settings written by older versions to the Indian-language defaults."""
        if old < 2:
            o, v, e = self.data["ocr"], self.data["view"], self.data["export"]
            if o.get("languages") in (["eng"], []):
                o["languages"] = ["auto"]
            o["tessdata_quality"] = "best"
            o["denoise"] = True
            if o.get("google_language_hints") == "en":
                o["google_language_hints"] = ""
            if v.get("font_face") == "Segoe UI":
                v["font_face"] = "Nirmala UI"
            if e.get("html_lang") == "en":
                e["html_lang"] = "auto"
        if old < 3:
            # Chrome / Windows OCR cannot read Indian scripts; Tesseract is now bundled
            if self.data["ocr"].get("engine") == "chrome":
                self.data["ocr"]["engine"] = "tesseract"
        if old < 4:
            # accurate by default: Chrome's own OCR library (downloaded by Sharada Reader itself now,
            # Tesseract when it is missing) and the recommended accuracy settings
            o = self.data["ocr"]
            if o.get("engine") == "tesseract":
                o["engine"] = "chrome"
            o["accuracy"] = "recommended"
            o["tessdata_quality"] = "best"
        self.data["version"] = CONFIG_VERSION

    def save(self):
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), "utf-8")
            os.replace(tmp, self.path)
        except Exception:
            logging.getLogger(__name__).exception("config save failed")

    def __getitem__(self, section: str) -> dict:
        return self.data.setdefault(section, copy.deepcopy(DEFAULTS.get(section, {})))

    def add_recent(self, path: str):
        g = self["general"]
        rec = [p for p in g["recent_files"] if os.path.normcase(p) != os.path.normcase(path)]
        rec.insert(0, path)
        g["recent_files"] = rec[: int(g.get("recent_max", 9))]


def setup_logging(level=logging.INFO) -> Path:
    path = log_dir() / LOG_FILE_NAME
    root = logging.getLogger()
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        return path
    root.setLevel(level)
    fh = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3,
                                              encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    root.addHandler(fh)
    if sys.stderr and not getattr(sys, "frozen", False):
        sh = logging.StreamHandler()
        sh.setLevel(logging.WARNING)
        root.addHandler(sh)
    return path
