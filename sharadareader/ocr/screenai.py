"""Chrome's own OCR: the Screen AI library (chrome_screen_ai.dll) that Google Chrome
downloads for its PDF OCR and accessibility features. Offline, very accurate, with
models for Latin, Devanagari, Kannada, Telugu, Tamil, Malayalam, Bengali, Gujarati,
Gurmukhi and more.

The library is called from a helper process ("SharadaReader.exe --screenai-worker", or
"python -m sharadareader --screenai-worker"): if a future Chrome update changes the library,
only the helper fails, never Sharada Reader. Protocol: one JSON request per line on stdin
({"png": path}), one JSON reply per line on stdout ({"ok": true, "lines": [...]}).
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)
from .base import bg_flags  # no window; priority of OCR settings, Performance
MAX_DIM = 2048                     # the library's limit (GetMaxImageDimension)


# ----------------------------------------------------------------------
# finding the library
# ----------------------------------------------------------------------
def _version_key(name: str):
    return [int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", name)]


def find_library() -> Optional[Path]:
    """Folder of the newest chrome_screen_ai.dll of Chrome (stable, beta, dev, canary) or
    Chromium."""
    env = os.environ.get("SHARADA_SCREENAI")
    if env:
        p = Path(env)
        return p if (p / "chrome_screen_ai.dll").is_file() else None
    local = os.environ.get("LOCALAPPDATA", "")
    found = []
    roots = [Path(local) / sub / "User Data" / "screen_ai" for sub in
             (r"Google\Chrome", r"Google\Chrome Beta", r"Google\Chrome Dev", r"Google\Chrome SxS", "Chromium")]
    try:                                    # the copy Sharada Reader downloads itself (screenai_download)
        from .screenai_download import library_root
        roots.append(library_root())
    except Exception:                       # noqa: BLE001 - finding must never fail
        pass
    for root in roots:
        if root.is_dir():
            for d in root.iterdir():
                if (d / "chrome_screen_ai.dll").is_file() and (d / "files_list_ocr.txt").is_file():
                    found.append(d)
    if not found:
        return None
    return max(found, key=lambda d: _version_key(d.name))


# ----------------------------------------------------------------------
# protobuf reading (VisualAnnotation -> lines), no protobuf package needed
# ----------------------------------------------------------------------
def _varint(b: bytes, i: int):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


def _fields(b: bytes):
    i = 0
    while i < len(b):
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 1:
            v, i = b[i:i + 8], i + 8
        elif wt == 5:
            v, i = b[i:i + 4], i + 4
        elif wt == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        else:
            raise ValueError("unsupported protobuf wire type")
        yield f, wt, v


def parse_annotation(data: bytes) -> list[dict]:
    """VisualAnnotation: field 2 = lines; a line: 2 = box (x, y, width, height),
    3 = text, 4 = language, 10 = confidence (float)."""
    import struct
    lines = []
    for f, wt, v in _fields(data):
        if f != 2 or wt != 2:
            continue
        line = {"text": "", "x": 0, "y": 0, "w": 0, "h": 0, "lang": "", "conf": -1.0}
        for g, wt2, w in _fields(v):
            if g == 3 and wt2 == 2:
                line["text"] = w.decode("utf-8", "replace")
            elif g == 4 and wt2 == 2:
                line["lang"] = w.decode("utf-8", "replace")
            elif g == 10 and wt2 == 5:
                line["conf"] = struct.unpack("<f", w)[0]
            elif g == 2 and wt2 == 2:
                for k, wt3, n in _fields(w):
                    if wt3 == 0 and k in (1, 2, 3, 4):
                        n = n - (1 << 64) if n >= 1 << 63 else n
                        line["xywh"[k - 1]] = n
        if line["text"].strip():
            lines.append(line)
    return lines


def lines_to_text(lines: list[dict]) -> str:
    """Lines in reading order -> text; a blank line between paragraphs (larger gaps)."""
    if not lines:
        return ""
    heights = sorted(l["h"] for l in lines if l["h"] > 0) or [20]
    median = heights[len(heights) // 2]
    out = [lines[0]["text"]]
    for prev, cur in zip(lines, lines[1:]):
        gap = cur["y"] - (prev["y"] + prev["h"])
        new_para = gap > 0.8 * median or cur["y"] < prev["y"] - median   # gap or new column
        out.append(("\n\n" if new_para else "\n") + cur["text"])
    return "".join(out)


# ----------------------------------------------------------------------
# the library itself (used inside the helper process)
# ----------------------------------------------------------------------
class _Library:
    def __init__(self, folder: Path):
        self.folder = folder
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(folder))
        self.lib = ctypes.CDLL(str(folder / "chrome_screen_ai.dll"))
        size_fn = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_char_p)
        content_fn = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_void_p)
        log_fn = ctypes.CFUNCTYPE(None, ctypes.c_int32, ctypes.c_char_p)

        def path(rel: bytes) -> Path:
            return folder / rel.decode("utf-8").lstrip("/\\").replace("/", os.sep)

        def get_size(rel):
            try:
                return path(rel).stat().st_size
            except OSError:
                return 0

        def get_content(rel, size, buf):
            try:
                data = path(rel).read_bytes()[:size]
                ctypes.memmove(buf, data, len(data))
            except OSError:
                pass

        self._callbacks = (size_fn(get_size), content_fn(get_content), log_fn(lambda s, m: None))
        self.lib.SetLogger(self._callbacks[2])
        self.lib.SetFileContentFunctions(self._callbacks[0], self._callbacks[1])
        self.lib.InitOCRUsingCallback.restype = ctypes.c_bool
        if not self.lib.InitOCRUsingCallback():
            raise RuntimeError("Chrome OCR library could not start")
        self.lib.PerformOCR.restype = ctypes.c_void_p
        self.lib.FreeLibraryAllocatedCharArray.argtypes = [ctypes.c_void_p]

    def ocr(self, png: str) -> list[dict]:
        from PIL import Image

        class ColorInfo(ctypes.Structure):
            _fields_ = [("space", ctypes.c_void_p), ("color", ctypes.c_int32),
                        ("alpha", ctypes.c_int32)]

        class ImageInfo(ctypes.Structure):
            _fields_ = [("color", ColorInfo), ("w", ctypes.c_int32), ("h", ctypes.c_int32)]

        class Pixmap(ctypes.Structure):
            _fields_ = [("pixels", ctypes.c_void_p), ("row_bytes", ctypes.c_size_t),
                        ("info", ImageInfo)]

        class Bitmap(ctypes.Structure):            # layout of Skia's SkBitmap
            _fields_ = [("pixel_ref", ctypes.c_void_p), ("pixmap", Pixmap),
                        ("mips", ctypes.c_void_p), ("spare", ctypes.c_void_p * 8)]

        img = Image.open(png).convert("RGBA")
        if max(img.size) > MAX_DIM:
            img.thumbnail((MAX_DIM, MAX_DIM))
        w, h = img.size
        raw = img.tobytes("raw", "RGBA")
        buf = ctypes.create_string_buffer(raw, len(raw))
        bm = Bitmap()
        bm.pixmap.pixels = ctypes.cast(buf, ctypes.c_void_p)
        bm.pixmap.row_bytes = w * 4
        bm.pixmap.info.color.color = 4          # kRGBA_8888_SkColorType
        bm.pixmap.info.color.alpha = 1          # kOpaque_SkAlphaType
        bm.pixmap.info.w, bm.pixmap.info.h = w, h
        n = ctypes.c_uint32()
        p = self.lib.PerformOCR(ctypes.byref(bm), ctypes.byref(n))
        if not p:
            raise RuntimeError("Chrome OCR returned no result")
        try:
            data = ctypes.string_at(p, n.value)
        finally:
            self.lib.FreeLibraryAllocatedCharArray(p)
        return parse_annotation(data)


def worker_main() -> int:
    """Helper process loop (started by ScreenAi below)."""
    out = open(1, "w", encoding="utf-8", closefd=False)
    inp = open(0, "r", encoding="utf-8", closefd=False)
    folder = find_library()
    try:
        lib = _Library(folder) if folder else None
        out.write(json.dumps({"ok": bool(lib), "ready": True,
                              "error": "" if lib else "not installed"}) + "\n")
    except Exception as exc:  # noqa: BLE001 - reported to the parent
        lib = None
        out.write(json.dumps({"ok": False, "ready": True, "error": str(exc)}) + "\n")
    out.flush()
    for line in inp:
        try:
            req = json.loads(line)
            if not lib:
                raise RuntimeError("Chrome OCR library is not available")
            reply = {"ok": True, "lines": lib.ocr(req["png"])}
        except Exception as exc:  # noqa: BLE001
            reply = {"ok": False, "error": str(exc)}
        out.write(json.dumps(reply, ensure_ascii=False) + "\n")
        out.flush()
    return 0


# ----------------------------------------------------------------------
# client used by the OCR engine
# ----------------------------------------------------------------------
class ScreenAi:
    _proc: Optional[subprocess.Popen] = None
    _lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        return sys.platform == "win32" and find_library() is not None

    @classmethod
    def _command(cls) -> list[str]:
        from ..config import FROZEN
        if FROZEN:
            return [sys.executable, "--screenai-worker"]
        return [sys.executable, "-m", "sharadareader", "--screenai-worker"]

    @classmethod
    def _start(cls):
        root = Path(__file__).resolve().parent.parent.parent
        cls._proc = subprocess.Popen(cls._command(), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     cwd=str(root), creationflags=bg_flags())
        hello = cls._readline(120)
        if not hello.get("ok"):
            cls.stop()
            raise RuntimeError(hello.get("error") or "Chrome OCR could not start")

    @classmethod
    def _readline(cls, timeout: float) -> dict:
        result: dict = {}

        def read():
            try:
                line = cls._proc.stdout.readline()
                result.update(json.loads(line.decode("utf-8")) if line else
                              {"ok": False, "error": "Chrome OCR stopped unexpectedly"})
            except Exception as exc:  # noqa: BLE001
                result.update(ok=False, error=str(exc))

        t = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            cls.stop()
            return {"ok": False, "error": "Chrome OCR did not answer in time"}
        return result

    @classmethod
    def recognize_lines(cls, image, timeout: float = 180) -> list[dict]:
        with cls._lock:
            if cls._proc is None or cls._proc.poll() is not None:
                cls._start()
            fd, png = tempfile.mkstemp(suffix=".png", prefix="sharadareader_cocr_")
            os.close(fd)
            try:
                img = image.convert("RGB")
                if max(img.size) > MAX_DIM:
                    img.thumbnail((MAX_DIM, MAX_DIM))
                img.save(png, "PNG")
                cls._proc.stdin.write((json.dumps({"png": png}) + "\n").encode("utf-8"))
                cls._proc.stdin.flush()
                reply = cls._readline(timeout)
            except OSError as exc:
                cls.stop()
                raise RuntimeError(f"Chrome OCR stopped: {exc}") from exc
            finally:
                try:
                    os.remove(png)
                except OSError:
                    pass
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error") or "Chrome OCR failed")
        return reply.get("lines", [])

    @classmethod
    def stop(cls):
        proc, cls._proc = cls._proc, None
        if proc:
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            try:
                proc.kill()
                proc.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                pass
