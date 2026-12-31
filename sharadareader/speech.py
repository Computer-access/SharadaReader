"""Speech output: screen reader announcements and built-in read aloud (SAPI)."""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)

SVSF_ASYNC = 1
SVSF_PURGE = 2
SVSF_IS_NOT_XML = 16


def running_nvda_folder() -> Path | None:
    """Folder of the running nvda.exe (installed or portable), or None."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class PE(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        snap = k32.CreateToolhelp32Snapshot(2, 0)            # TH32CS_SNAPPROCESS
        if not snap or snap == wintypes.HANDLE(-1).value:
            return None
        pids = []
        try:
            e = PE()
            e.dwSize = ctypes.sizeof(PE)
            ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(e))
            while ok:
                if e.szExeFile.lower() == "nvda.exe":
                    pids.append(e.th32ProcessID)
                ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(e))
        finally:
            k32.CloseHandle(wintypes.HANDLE(snap))
        for pid in pids:
            h = k32.OpenProcess(0x1000, False, pid)            # QUERY_LIMITED_INFORMATION
            if not h:
                continue
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(len(buf))
                if k32.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, buf, ctypes.byref(size)):
                    return Path(buf.value).parent
            finally:
                k32.CloseHandle(wintypes.HANDLE(h))
    except Exception as exc:  # noqa: BLE001 - never let this break announcements
        log.info("could not find the running NVDA: %s", exc)
    return None


class _Nvda:
    """NVDA controller client (lib\\nvdaControllerClient64.dll). Every call is guarded: a
    failing call (NVDA restarted, old client, RPC error) is logged, never shown as an error,
    and the client is loaded again on the next announcement."""

    NAME = "nvdaControllerClient64.dll" if ctypes.sizeof(ctypes.c_void_p) == 8 \
        else "nvdaControllerClient32.dll"

    def __init__(self):
        self.dll = None
        self.path: Path | None = None
        self.lock = threading.Lock()
        self._load()

    @classmethod
    def candidates(cls) -> list[Path]:
        """The running NVDA's own folder first (so an updated NVDA brings its own client),
        then the copy shipped in Sharada Reader's lib folder, then the usual NVDA folders."""
        if sys.platform != "win32":
            return []
        from .config import PROGRAM_DIR
        arch = "x64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "x86"
        folders: list[Path] = []
        running = running_nvda_folder()
        if running:
            folders.append(running)
            folders += sorted(running.glob(f"lib/*/{arch}"), reverse=True)  # newest first
        folders += [PROGRAM_DIR / "lib", PROGRAM_DIR,
                    Path(os.environ.get("ProgramFiles", "")) / "NVDA",
                    Path(os.environ.get("ProgramFiles(x86)", "")) / "NVDA"]
        out = []
        for folder in folders:
            for n in (cls.NAME, "nvdaControllerClient.dll"):
                if folder / n not in out:
                    out.append(folder / n)
        return out

    def _load(self):
        self.dll = None
        for p in self.candidates():
            if not p.is_file():
                continue
            try:
                dll = ctypes.WinDLL(str(p))
                dll.nvdaController_speakText.argtypes = [ctypes.c_wchar_p]
                for name in ("nvdaController_speakText", "nvdaController_cancelSpeech",
                             "nvdaController_testIfRunning"):
                    getattr(dll, name).restype = ctypes.c_ulong
                self.dll, self.path = dll, p
                return
            except (OSError, AttributeError) as exc:
                log.info("NVDA controller client %s not usable: %s", p, exc)

    def _call(self, name: str, *args) -> int:
        """Result code of the call (0 = success), -1 when it could not be made."""
        with self.lock:
            if self.dll is None:
                self._load()
                if self.dll is None:
                    return -1
            try:
                return int(getattr(self.dll, name)(*args))
            except Exception as exc:  # noqa: BLE001 - RPC errors arrive as OSError
                log.info("NVDA controller call %s failed: %s", name, exc)
                self.dll = None                     # load it again next time
                return -1

    def running(self) -> bool:
        return self._call("nvdaController_testIfRunning") == 0

    def speak(self, text: str, interrupt: bool) -> bool:
        if interrupt:
            self._call("nvdaController_cancelSpeech")
        return self._call("nvdaController_speakText", text) == 0

class _Jaws:
    def __init__(self):
        self.api = None
        try:
            import win32com.client  # type: ignore
            import win32gui  # type: ignore
            if win32gui.FindWindow("JFWUI2", None):
                self.api = win32com.client.Dispatch("FreedomSci.JawsApi")
        except Exception:
            self.api = None

    def speak(self, text: str, interrupt: bool):
        self.api.SayString(text, interrupt)


class Sapi:
    def __init__(self):
        self.voice = None
        self.default = None
        try:
            import win32com.client  # type: ignore
            self.voice = win32com.client.Dispatch("SAPI.SpVoice")
            self.default = self.voice.Voice            # the voice chosen in Windows
        except Exception:
            log.info("SAPI not available", exc_info=True)

    @property
    def ok(self) -> bool:
        return self.voice is not None

    def voices(self) -> list[str]:
        if not self.voice:
            return []
        toks = self.voice.GetVoices()
        return [toks.Item(i).GetDescription() for i in range(toks.Count)]

    def configure(self, voice: str, rate: int, volume: int):
        if not self.voice:
            return
        try:
            if voice:
                toks = self.voice.GetVoices()
                for i in range(toks.Count):
                    if toks.Item(i).GetDescription() == voice:
                        self.voice.Voice = toks.Item(i)
                        break
            elif self.default is not None:       # automatic: not the voice of the last page read
                self.voice.Voice = self.default
            self.voice.Rate = max(-10, min(10, int(rate)))
            self.voice.Volume = max(0, min(100, int(volume)))
        except Exception:
            log.warning("could not configure SAPI voice", exc_info=True)

    def use_language(self, lcid: int) -> bool:
        """Switch to an installed voice for the Windows language id (e.g. 0x44B Kannada)."""
        if not self.voice:
            return False
        try:
            toks = self.voice.GetVoices(f"Language={lcid:x}")
            if toks.Count:
                self.voice.Voice = toks.Item(0)
                return True
        except Exception:
            log.debug("voice lookup failed", exc_info=True)
        return False

    # SAPI raises COM errors when there is no sound output (no audio device, a removed headset,
    # a Remote Desktop session without sound); reading must not stop the program then.
    def _call(self, what: str, *args):
        if not self.voice:
            return
        try:
            getattr(self.voice, what)(*args)
        except Exception:
            log.warning("SAPI %s failed (no sound output?)", what, exc_info=True)

    def speak(self, text: str, interrupt: bool = True):
        flags = SVSF_ASYNC | SVSF_IS_NOT_XML | (SVSF_PURGE if interrupt else 0)
        self._call("Speak", text, flags)

    def stop(self):
        self._call("Speak", "", SVSF_ASYNC | SVSF_PURGE)

    def pause(self):
        self._call("Pause")

    def resume(self):
        self._call("Resume")

    def is_speaking(self) -> bool:
        if not self.voice:
            return False
        try:
            return self.voice.Status.RunningState == 2
        except Exception:
            return False


class Speaker:
    """Routes short announcements to the screen reader (or SAPI when self voicing)."""

    def __init__(self, config):
        self.config = config
        self._nvda = _Nvda()
        self._jaws = _Jaws()
        self.sapi = Sapi()
        self.apply_settings()

    def apply_settings(self):
        sp = self.config["speech"]
        self.sapi.configure(sp.get("voice", ""), sp.get("rate", 0), sp.get("volume", 100))

    def screen_reader(self) -> str:
        if self._nvda.running():
            return "NVDA"
        if self._jaws.api:
            return "JAWS"
        return ""

    def announce(self, text: str, interrupt: bool = True):
        if not text:
            return
        sp = self.config["speech"]
        if sp.get("use_screen_reader", True):
            if self._nvda.running() and self._nvda.speak(text, interrupt):
                return
            if self._jaws.api:
                try:
                    self._jaws.speak(text, interrupt)
                    return
                except Exception:  # noqa: BLE001 - JAWS closed
                    log.info("JAWS announcement failed", exc_info=True)
                    self._jaws.api = None
        if sp.get("self_voicing"):
            try:
                self.sapi.speak(text, interrupt)
            except Exception:  # noqa: BLE001
                log.info("SAPI announcement failed", exc_info=True)
