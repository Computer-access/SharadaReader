"""ctypes bindings for the C core (build/sharada_native.dll)."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FIND_MATCH_CASE = 1
FIND_WHOLE_WORD = 2
FIND_WILDCARD = 4
FIND_NO_DIACRITIC = 8

AT_DEFAULT = 31
AT_KEEP_LINES = 32

# Preference "Keep the line breaks of the document": when True, the lines of a paragraph
# are shown one below the other exactly as in the file instead of being joined.
keep_lines = True


def text_flags() -> int:
    return AT_DEFAULT | (AT_KEEP_LINES if keep_lines else 0)
CLEAN_DEFAULT = 11

IMG_CONTRAST = 2
IMG_BINARIZE = 4
IMG_DENOISE = 8
IMG_AUTOINVERT = 16
IMG_SHARPEN = 32

ENCODINGS = {0: "utf-8", 1: "utf-8-sig", 2: "utf-16-le", 3: "utf-16-be", 4: "cp1252"}


class NativeError(RuntimeError):
    pass


def _candidate_paths():
    env = os.environ.get("SHARADA_NATIVE_PATH")
    if env:
        yield Path(env)
    name = "sharada_native.dll" if sys.platform == "win32" else "libsharada_native.so"
    yield ROOT / "build" / name
    yield Path(sys.executable).parent / name
    yield Path(__file__).resolve().parent / name


def _u8(text: str) -> bytes:
    return (text or "").replace("\x00", " ").encode("utf-8", "surrogatepass")


class NativeLib:
    def __init__(self, path: Path | None = None):
        tried = []
        lib = None
        for cand in ([path] if path else _candidate_paths()):
            tried.append(str(cand))
            if cand and cand.exists():
                lib = ctypes.CDLL(str(cand))
                self.path = cand
                break
        if lib is None:
            raise NativeError(
                "Native library sharada_native.dll not found. Run build.cmd first.\nTried: "
                + "; ".join(tried))
        self._lib = lib
        S, I, V = ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p
        sz = ctypes.c_size_t
        sig = {
            "sharada_version": ([], S),
            "sharada_free": ([V], None),
            "sharada_export_rtf": ([S, S, S, I], V),
            "sharada_export_html": ([S, S, S, S, I], V),
            "sharada_export_text": ([S, I], V),
            "sharada_export_markdown": ([S], V),
            "sharada_import_rtf": ([S, sz], V),
            "sharada_analyze_text": ([S, I], V),
            "sharada_clean_ocr_text": ([S, I], V),
            "sharada_structure_lines": ([S], V),
            "sharada_structure_lines_ex": ([S, I], V),
            "sharada_detect_encoding": ([S, sz], I),
            "sharada_clean_indic": ([S], V),
            "sharada_detect_script": ([S], V),
            "sharada_text_garbage_score": ([S], I),
            "sharada_strip_page_furniture": ([S, I, S], V),
            "sharada_find_all": ([S, S, I, I], V),
            "sharada_text_stats": ([S], V),
            "sharada_split_sentences": ([S], V),
            "sharada_preprocess_image": ([S, I, I, I, V, I], I),
            "sharada_estimate_skew": ([S, I, I], ctypes.c_double),
            "sharada_base64_encode": ([S, sz], V),
            "sharada_protect_string": ([S], V),
            "sharada_unprotect_string": ([S], V),
            "sharada_braille_load": ([S, S], I),
            "sharada_braille_version": ([], S),
            "sharada_braille_error": ([], S),
            "sharada_braille_translate": ([S, S], V),
            "sharada_export_brf": ([S, S], V),
        }
        for name, (args, res) in sig.items():
            fn = getattr(lib, name)
            fn.argtypes = args
            fn.restype = res

    # ------------------------------------------------------------------
    def _take(self, ptr) -> str:
        if not ptr:
            raise NativeError("native call failed")
        try:
            return ctypes.string_at(ptr).decode("utf-8", "replace")
        finally:
            self._lib.sharada_free(ptr)

    @property
    def version(self) -> str:
        return self._lib.sharada_version().decode()

    # exporters ---------------------------------------------------------
    def export_rtf(self, blocks: str, title: str, font: str, size: int) -> str:
        return self._take(self._lib.sharada_export_rtf(_u8(blocks), _u8(title), _u8(font), size))

    def export_html(self, blocks: str, title: str, lang: str, font: str, size: int) -> str:
        return self._take(self._lib.sharada_export_html(_u8(blocks), _u8(title), _u8(lang),
                                                    _u8(font), size))

    def export_text(self, blocks: str, width: int = 0) -> str:
        return self._take(self._lib.sharada_export_text(_u8(blocks), width))

    def export_markdown(self, blocks: str) -> str:
        return self._take(self._lib.sharada_export_markdown(_u8(blocks)))

    # braille (liblouis loaded by the C core) --------------------------
    def braille_load(self, dll: str, tables: str) -> bool:
        return bool(self._lib.sharada_braille_load(_u8(dll), _u8(tables)))

    def braille_version(self) -> str:
        v = self._lib.sharada_braille_version()
        return v.decode("utf-8", "replace") if v else ""

    def braille_error(self) -> str:
        e = self._lib.sharada_braille_error()
        return e.decode("utf-8", "replace") if e else ""

    def braille_translate(self, text: str, options: str) -> str:
        return self._take(self._lib.sharada_braille_translate(_u8(text), _u8(options)))

    def export_brf(self, blocks: str, options: str) -> str:
        return self._take(self._lib.sharada_export_brf(_u8(blocks), _u8(options)))

    # importers / analysis ---------------------------------------------
    def import_rtf(self, data: bytes) -> str:
        data = data.replace(b"\x00", b" ")
        return self._take(self._lib.sharada_import_rtf(data, len(data)))

    def analyze_text(self, text: str, flags: int | None = None) -> str:
        if flags is None:
            flags = text_flags()
        return self._take(self._lib.sharada_analyze_text(_u8(text), flags))

    def clean_ocr_text(self, text: str, flags: int = CLEAN_DEFAULT) -> str:
        return self._take(self._lib.sharada_clean_ocr_text(_u8(text), flags))

    def structure_lines(self, lines: str, keep: bool | None = None) -> str:
        if keep is None:
            keep = keep_lines
        return self._take(self._lib.sharada_structure_lines_ex(
            _u8(lines), AT_KEEP_LINES if keep else 0))

    def detect_encoding(self, data: bytes) -> str:
        return ENCODINGS.get(self._lib.sharada_detect_encoding(data, len(data)), "utf-8")

    def decode_text(self, data: bytes) -> str:
        enc = self.detect_encoding(data)
        if enc == "utf-16-le" and data[:2] == b"\xff\xfe":
            data = data[2:]
        elif enc == "utf-16-be" and data[:2] == b"\xfe\xff":
            data = data[2:]
        return data.decode(enc, "replace")

    # Indian scripts ----------------------------------------------------
    def clean_indic(self, text: str) -> str:
        return self._take(self._lib.sharada_clean_indic(_u8(text)))

    FURN_NUMBERS, FURN_HEADERS = 1, 2

    def strip_page_furniture(self, text: str, flags: int, known: list[str] = ()) -> str:
        """Remove page numbers (flag 1) and running headers/footers (flag 2) from an OCR page.
        `known` = header/footer lines seen on other pages of the same book."""
        return self._take(self._lib.sharada_strip_page_furniture(
            _u8(text), int(flags), _u8("\n".join(known))))

    def garbage_score(self, text: str) -> int:
        """% of words that look like old non-Unicode font output; -1 = too little text."""
        return int(self._lib.sharada_text_garbage_score(_u8(text)))

    def detect_script(self, text: str) -> list[tuple[str, int]]:
        """[(script name, letter count)] most frequent first."""
        out = []
        for part in self._take(self._lib.sharada_detect_script(_u8(text))).split(";"):
            if part:
                name, count = part.split(":")
                out.append((name, int(count)))
        return out

    # search ------------------------------------------------------------
    @staticmethod
    def _pairs(s: str) -> list[tuple[int, int]]:
        out = []
        for part in s.split(";"):
            if part:
                a, b = part.split(",")
                out.append((int(a), int(b)))
        return out

    def find_all(self, text: str, needle: str, flags: int = 0, max_results: int = 0):
        """Return [(start, length)] in Python str indices."""
        if not needle:
            return []
        return self._pairs(self._take(self._lib.sharada_find_all(_u8(text), _u8(needle), flags,
                                                             max_results)))

    def split_sentences(self, text: str):
        return self._pairs(self._take(self._lib.sharada_split_sentences(_u8(text))))

    def text_stats(self, text: str) -> dict:
        out = {}
        for line in self._take(self._lib.sharada_text_stats(_u8(text))).splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = float(v) if "." in v else int(v)
        return out

    # images ------------------------------------------------------------
    def preprocess_image(self, data: bytes, width: int, height: int, channels: int,
                         flags: int) -> tuple[bytes, int]:
        dst = ctypes.create_string_buffer(width * height)
        thr = self._lib.sharada_preprocess_image(data, width, height, channels, dst, flags)
        if thr < 0:
            raise NativeError("image preprocessing failed")
        return dst.raw, thr

    def estimate_skew(self, gray: bytes, width: int, height: int) -> float:
        return float(self._lib.sharada_estimate_skew(gray, width, height))

    # secrets -----------------------------------------------------------
    def protect(self, plain: str) -> str:
        return self._take(self._lib.sharada_protect_string(_u8(plain)))

    def unprotect(self, stored: str) -> str:
        if not stored:
            return ""
        ptr = self._lib.sharada_unprotect_string(_u8(stored))
        if not ptr:
            return ""
        return self._take(ptr)

    def base64(self, data: bytes) -> str:
        return self._take(self._lib.sharada_base64_encode(data, len(data)))


_instance: NativeLib | None = None


def lib() -> NativeLib:
    global _instance
    if _instance is None:
        _instance = NativeLib()
    return _instance
