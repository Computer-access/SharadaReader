"""Common OCR engine interface and HTTP download helper."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

USER_AGENT = "SharadaReader/2.0 (accessible document reader)"

# Programs started for OCR and training run without a console window and with the priority
# and number of processor cores of OCR settings, Performance, so the screen reader always
# gets the processor first and never stalls.
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PRIORITY_FLAGS = {"low": 0x00000040, "below_normal": 0x00004000, "normal": 0x00000020}
PRIORITY_NAMES = {"low": "Low", "below_normal": "Below normal", "normal": "Normal"}
_perf = {"priority": "below_normal", "threads": 1}


def computer() -> tuple[int, float]:
    """(processor cores, memory in GB) of this computer."""
    cores = os.cpu_count() or 2
    gb = 0.0
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                gb = st.ullTotalPhys / 1024 ** 3
        except OSError:
            pass
    return cores, gb


def recommended() -> tuple[str, int]:
    """(priority, cores) that keep the screen reader smooth on this computer: a small or
    old computer gets low priority and one core; others keep one or two cores free."""
    cores, gb = computer()
    if cores <= 2 or (gb and gb < 4):
        return "low", 1
    if cores <= 4:
        return "below_normal", cores - 1
    return "below_normal", cores - 2


def apply_performance(ocr: dict) -> tuple[str, int]:
    """Use the Performance settings (ocr["priority"], ocr["threads"]; "auto" / 0 =
    recommended) for every OCR and training program started from now on."""
    rec_p, rec_t = recommended()
    pr = ocr.get("priority", "auto")
    pr = pr if pr in PRIORITY_FLAGS else rec_p
    cores = os.cpu_count() or 2
    th = int(ocr.get("threads", 0) or 0)
    th = max(1, min(cores, th)) if th > 0 else rec_t
    _perf.update(priority=pr, threads=th)
    os.environ["OMP_THREAD_LIMIT"] = str(th)          # Tesseract and lstmtraining (OpenMP)
    return pr, th


def bg_flags() -> int:
    """creationflags for programs started for OCR and training."""
    return NO_WINDOW | (PRIORITY_FLAGS[_perf["priority"]] if sys.platform == "win32" else 0)


apply_performance({})                                  # recommended until settings are read


class OcrError(RuntimeError):
    pass


class OcrCancelled(OcrError):
    pass


class OcrEngine:
    key = "base"
    title = "OCR engine"

    def __init__(self, config):
        self.config = config
        self.cancel: Optional[threading.Event] = None    # set by the reader's Stop

    @property
    def ocr(self) -> dict:
        return self.config["ocr"]

    def check(self) -> tuple[bool, str]:
        """Return (available, human readable status)."""
        return False, "not implemented"

    def recognize(self, image) -> str:
        raise NotImplementedError

    def wants_preprocessing(self) -> bool:
        return True


ProgressFn = Callable[[int, int], None]


def run_process(cmd: list[str], cancel: Optional[threading.Event] = None, timeout: float = 600,
                env: Optional[dict] = None, cwd=None) -> subprocess.CompletedProcess:
    """Run a program in the background (low priority, no window, no inherited stdin); kill
    it as soon as `cancel` is set (raises OcrCancelled) or after `timeout` seconds."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, creationflags=bg_flags(), env=env, cwd=cwd)
    end = time.monotonic() + timeout
    while True:
        try:
            out, err = proc.communicate(timeout=0.25)
            return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            stop = cancel is not None and cancel.is_set()
            if stop or time.monotonic() > end:
                proc.kill()
                proc.communicate()
                if stop:
                    raise OcrCancelled("stopped")
                raise OcrError(f"{Path(cmd[0]).stem} took too long")

def download(url: str, dest: Path, progress: Optional[ProgressFn] = None,
             cancel: Optional[threading.Event] = None, timeout: int = 60) -> Path:
    """Download url to dest (atomically), reporting (done, total) bytes."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel is not None and cancel.is_set():
                fh.close()
                tmp.unlink(missing_ok=True)
                raise OcrCancelled("download cancelled")
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    tmp.replace(dest)
    return dest
