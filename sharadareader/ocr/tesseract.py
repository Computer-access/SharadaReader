"""Tesseract OCR: engine discovery, language data download and recognition."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Optional

from .. import native
from ..config import data_dirs, portable_dir, tessdata_dir
from .base import USER_AGENT, OcrEngine, OcrError, ProgressFn, download, run_process
from .indic import (AUTO_PACK, INDIC, SCRIPT_DEFAULT_LANG, guess_devanagari_language,
                    script_model)

log = logging.getLogger(__name__)

from .base import bg_flags  # no window; priority of OCR settings, Performance

# code -> display name (Tesseract traineddata names); Indian languages first
LANGUAGES = {"auto": "Automatic - detect the script of each page"}
LANGUAGES.update({c: f"{l.english} ({l.native})" for c, l in INDIC.items()})
LANGUAGES.update({
    "eng": "English", "urd": "Urdu",
    "ara": "Arabic", "fra": "French", "deu": "German",
    "spa": "Spanish", "ita": "Italian", "por": "Portuguese", "nld": "Dutch",
    "rus": "Russian", "ukr": "Ukrainian", "pol": "Polish", "tur": "Turkish",
    "chi_sim": "Chinese (Simplified)", "chi_tra": "Chinese (Traditional)",
    "jpn": "Japanese", "kor": "Korean", "tha": "Thai", "vie": "Vietnamese",
    "ind": "Indonesian", "msa": "Malay", "heb": "Hebrew", "ell": "Greek",
    "swe": "Swedish", "nor": "Norwegian", "dan": "Danish", "fin": "Finnish",
    "ces": "Czech", "hun": "Hungarian", "ron": "Romanian", "bul": "Bulgarian",
    "fas": "Persian", "osd": "Orientation and script detection",
})

PSM_MODES = {
    1: "Automatic with orientation detection",
    3: "Fully automatic page segmentation (default)",
    4: "Single column of text",
    6: "Single uniform block of text",
    11: "Sparse text, any order",
    12: "Sparse text with orientation detection",
}

INSTALLER_RELEASES_API = "https://api.github.com/repos/UB-Mannheim/tesseract/releases/latest"
INSTALLER_WIKI = "https://github.com/UB-Mannheim/tesseract/wiki"
TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata_{quality}/raw/main/{code}.traineddata"


def portable_tesseract_dir() -> Path:
    return portable_dir() / "Tesseract-OCR"


def find_tesseract(configured: str = "") -> Optional[str]:
    cands = []
    if configured:
        cands.append(configured)
    for d in data_dirs():                         # downloaded by Sharada Reader (program or user folder)
        cands.append(str(d / "Tesseract-OCR" / "tesseract.exe"))
    found = shutil.which("tesseract")
    if found:
        cands.append(found)
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
                 os.environ.get("LOCALAPPDATA", "")):
        if base:
            cands.append(os.path.join(base, "Tesseract-OCR", "tesseract.exe"))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def system_tessdata(exe: Optional[str]) -> Optional[Path]:
    if not exe:
        return None
    env = os.environ.get("TESSDATA_PREFIX")
    for cand in ([Path(env), Path(env) / "tessdata"] if env else []) + [Path(exe).parent / "tessdata"]:
        if cand.is_dir():
            return cand
    return None


def languages_in(folder: Optional[Path]) -> set[str]:
    """Model names in a tessdata folder, including script/<Name> models."""
    if not folder or not folder.is_dir():
        return set()
    names = {p.stem for p in folder.glob("*.traineddata")}
    names |= {f"script/{p.stem}" for p in (folder / "script").glob("*.traineddata")}
    return names


def models_for(langs: list[str], use_scripts: bool = True) -> list[str]:
    """Tesseract models for the chosen languages: each Indian language is paired with
    its script model (measured: error rate on scans falls from 2-13 % to under 1 %)."""
    out: list[str] = []
    for l in langs:
        for m in (l, script_model(l) if use_scripts else None):
            if m and m not in out:
                out.append(m)
    return out


def download_list(langs: list[str], use_scripts: bool = True) -> list[str]:
    """Everything that must be downloaded for the chosen languages."""
    if "auto" in langs:
        langs = [l for l in langs if l != "auto"] + AUTO_PACK + ["eng"]
    return models_for(langs, use_scripts)


def other_tessdata(exe: Optional[str]) -> list[Path]:
    """Language folders besides the download folder: Tesseract's own and Sharada Reader's other
    data folder (program folder or user folder)."""
    user = tessdata_dir()
    out = [d / "tessdata" for d in data_dirs()]
    system = system_tessdata(exe)
    if system:
        out.insert(0, system)
    return [d for d in out if d.is_dir() and d != user]


def osd_rotation(exe: str, image) -> int:
    """Degrees (90, 180, 270) a sideways or upside-down image must be turned back, from
    Tesseract's orientation detection; 0 when upright or unsure."""
    folder = next((d for d in [tessdata_dir()] + other_tessdata(exe)
                   if (d / "osd.traineddata").exists()), None)
    if not folder:
        return 0
    fd, png = tempfile.mkstemp(suffix=".png", prefix="sharadareader_osd_")
    os.close(fd)
    try:
        img = image.convert("L")
        if max(img.size) > 2400:
            img.thumbnail((2400, 2400))
        img.save(png, "PNG")
        r = subprocess.run([exe, png, "-", "--psm", "0", "--tessdata-dir", str(folder)],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=bg_flags())
        out = r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return 0
    finally:
        try:
            os.remove(png)
        except OSError:
            pass
    rot = re.search(r"Rotate:\s*(\d+)", out)
    conf = re.search(r"Orientation confidence:\s*([\d.]+)", out)
    if rot and conf and float(conf.group(1)) >= 1.5:
        return int(rot.group(1)) % 360
    return 0


def installed_languages(exe: Optional[str]) -> set[str]:
    found = languages_in(tessdata_dir())
    for d in other_tessdata(exe):
        found |= languages_in(d)
    return found


def version(exe: str) -> str:
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, timeout=20,
                           stdin=subprocess.DEVNULL, creationflags=bg_flags())
        out = (r.stdout or r.stderr).decode("utf-8", "replace").splitlines()
        return out[0].strip() if out else "unknown"
    except Exception as exc:
        return f"error: {exc}"


def download_language(code: str, quality: str = "best", progress: Optional[ProgressFn] = None,
                      cancel: Optional[threading.Event] = None) -> Path:
    """Download <code>.traineddata; code may be a script model such as script/Kannada."""
    quality = quality if quality in ("fast", "best") else "best"
    url = TESSDATA_URL.format(quality=quality, code=code)
    dest = tessdata_dir() / f"{code}.traineddata"
    log.info("downloading %s", url)
    return download(url, dest, progress, cancel, timeout=120)


def latest_installer() -> tuple[str, str]:
    """(file name, download url) of the newest 64-bit UB Mannheim installer."""
    req = urllib.request.Request(INSTALLER_RELEASES_API, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for asset in data.get("assets", []):
        name = asset.get("name", "")
        if name.lower().endswith(".exe") and "w64" in name.lower():
            return name, asset["browser_download_url"]
    raise OcrError("No Windows installer found in the latest Tesseract release.")


def download_installer(progress: Optional[ProgressFn] = None,
                       cancel: Optional[threading.Event] = None) -> Path:
    name, url = latest_installer()
    dest = Path.home() / "Downloads" / name
    return download(url, dest, progress, cancel, timeout=120)


def find_7zip() -> Optional[str]:
    for c in (shutil.which("7z") or "",
              os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "7-Zip", "7z.exe"),
              os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "7-Zip",
                           "7z.exe")):
        if c and os.path.isfile(c):
            return c
    return None


def _run_installer_silent(installer: Path, dest: Path) -> bool:
    """Run the NSIS installer silently into dest (Windows asks for permission if needed)."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40                                   # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "open"
    info.lpFile = str(installer)
    info.lpParameters = f"/S /D={dest}"                 # /D must be last and unquoted
    info.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return False
    ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 15 * 60 * 1000)
    ctypes.windll.kernel32.CloseHandle(info.hProcess)
    return (dest / "tesseract.exe").exists()


def install_portable(progress: Optional[ProgressFn] = None,
                     cancel: Optional[threading.Event] = None) -> tuple[bool, Path]:
    """Download the official installer and install it into <program>\\data\\Tesseract-OCR:
    unpacked with 7-Zip when it is there, otherwise by a silent run of the installer.
    Returns (installed, installer path)."""
    installer = download_installer(progress, cancel)
    dest = portable_tesseract_dir()
    dest.mkdir(parents=True, exist_ok=True)
    seven = find_7zip()
    if seven:
        r = subprocess.run([seven, "x", str(installer), f"-o{dest}", "-y", "-x!$PLUGINSDIR"],
                           capture_output=True, timeout=600, stdin=subprocess.DEVNULL, creationflags=bg_flags())
        if r.returncode == 0 and (dest / "tesseract.exe").exists():
            return True, installer
        log.warning("7-Zip extraction failed: %s", r.stderr.decode("utf-8", "replace")[:300])
    try:
        return _run_installer_silent(installer, dest), installer
    except OSError:
        log.exception("silent Tesseract install failed")
        return False, installer


def remove_language(code: str) -> None:
    """Delete downloaded language data (only from Sharada Reader's own data folder). The script
    model goes too when no other language of that script is left."""
    folder = tessdata_dir()
    try:
        (folder / f"{code}.traineddata").unlink(missing_ok=True)
        lang = INDIC.get(code)
        if lang:
            others = [c for c, l in INDIC.items() if l.script == lang.script and c != code
                      and (folder / f"{c}.traineddata").exists()]
            if not others:
                (folder / "script" / f"{lang.script}.traineddata").unlink(missing_ok=True)
    except OSError:
        log.exception("could not remove %s", code)


class TesseractEngine(OcrEngine):
    key = "tesseract"
    title = "Tesseract OCR (offline)"

    def __init__(self, config):
        super().__init__(config)
        self.last_models: list[str] = []      # models used for the last page (for status)
        self.last_confidence: float = -1.0    # Tesseract's mean word confidence, 0-100

    def exe(self) -> Optional[str]:
        return find_tesseract(self.ocr.get("tesseract_path", ""))

    def choice(self) -> list[str]:
        langs = [l for l in self.ocr.get("languages") or [] if l and l != "osd"]
        return langs or ["auto"]

    def use_scripts(self) -> bool:
        return bool(self.ocr.get("use_script_models", True))

    def languages(self) -> list[str]:
        """Models passed to Tesseract (for 'auto' the models of the detection pass)."""
        langs = self.choice()
        if "auto" in langs:
            return self._auto_probe_models(installed_languages(self.exe()))
        return models_for(langs, self.use_scripts())

    def check(self) -> tuple[bool, str]:
        exe = self.exe()
        if not exe:
            return False, ("Tesseract is not installed. Open the OCR menu, OCR settings, Tesseract "
                           "and press Download Tesseract.")
        installed = installed_languages(exe)
        if "auto" in self.choice():
            if not self._auto_probe_models(installed):
                return False, ("Automatic needs language data. Open the OCR menu, OCR settings, "
                               "Languages and press Manage languages.")
            return True, f"{version(exe)} - automatic script detection"
        langs = self.languages()
        missing = [l for l in langs if l not in installed]
        if missing:
            return False, ("Language data missing: " + ", ".join(missing) + ". Open Tools, "
                           "OCR settings, Languages and press Download missing data.")
        return True, f"{version(exe)} - languages: {'+'.join(langs)}"

    # ------------------------------------------------------------------
    @staticmethod
    def _auto_probe_models(installed: set[str]) -> list[str]:
        scripts = [f"script/{s}" for s in SCRIPT_DEFAULT_LANG if f"script/{s}" in installed]
        if not scripts:   # no script models: fall back to the plain language models
            scripts = [c for c in SCRIPT_DEFAULT_LANG.values() if c in installed]
        return scripts + (["eng"] if "eng" in installed and scripts else [])

    # Automatic language. Detecting the script with all script models at once took ~70 s
    # on a real page, so: (1) remember the script of the previous page of the book and
    # verify it by the confidence of the result, (2) otherwise ask Tesseract's fast OSD
    # (1-2 s), (3) only if that fails, race the script models on a small copy of the page.
    _memory: dict = {}

    @classmethod
    def reset_memory(cls):
        cls._memory = {}

    def _models_for_script(self, script: Optional[str], installed: set[str],
                           lang: Optional[str] = None, with_eng: bool = False) -> list[str]:
        if script in SCRIPT_DEFAULT_LANG:
            if lang is None:
                lang = SCRIPT_DEFAULT_LANG[script]
                if script == "Devanagari":
                    pref = self.ocr.get("devanagari_language", "auto")
                    lang = "hin" if pref == "auto" else pref
            if lang not in installed and script == "Devanagari" and "hin" in installed:
                lang = "hin"
            models = [m for m in (lang, f"script/{script}") if m in installed]
            if with_eng and "eng" in installed:
                models.append("eng")
            if models:
                return models
        if "eng" in installed:
            return ["eng"]
        return self._auto_probe_models(installed) or ["eng"]

    def _osd_script(self, exe: str, image) -> Optional[str]:
        folder = next((d for d in [tessdata_dir()] + other_tessdata(exe)
                       if (d / "osd.traineddata").exists()), None)
        if not folder:
            return None
        fd, png = tempfile.mkstemp(suffix=".png", prefix="sharada_osd_")
        os.close(fd)
        try:
            image.save(png, "PNG")
            r = run_process([exe, png, "stdout", "--psm", "0", "-l", "osd",
                             "--tessdata-dir", str(folder)], self.cancel, 120)
            out = (r.stdout + r.stderr).decode("utf-8", "replace")
        except Exception:
            return None
        finally:
            try:
                os.remove(png)
            except OSError:
                pass
        for line in out.splitlines():
            if line.startswith("Script:"):
                name = line.split(":", 1)[1].strip()
                return "Latin" if name in ("Latin", "Fraktur") else name
        return None

    def _race_script(self, exe: str, image) -> Optional[str]:
        """Last resort: read a small copy with each script model, keep the most confident."""
        installed = installed_languages(exe)
        small = image.copy()
        small.thumbnail((1400, 1400))
        best, best_conf = None, -1.0
        for script in SCRIPT_DEFAULT_LANG:
            model = f"script/{script}" if f"script/{script}" in installed else \
                SCRIPT_DEFAULT_LANG[script]
            if model not in installed:
                continue
            conf = self._run_conf(exe, small, [model])[1]
            if conf > best_conf:
                best, best_conf = script, conf
        log.info("auto OCR: script race chose %s (confidence %.0f)", best, best_conf)
        return best

    # Tesseract word confidence with the right model: 58-95 (58 = a 1931 print); with a
    # model of another script: 9-47. Below this the language is detected again.
    GOOD_CONFIDENCE = 50

    def _recognize_auto(self, exe: str, image) -> str:
        installed = installed_languages(exe)
        mem = TesseractEngine._memory
        tried: list[tuple[float, str, list[str], Optional[str]]] = []

        def attempt(script, models):
            if any(t[2] == models for t in tried):
                return
            text, conf = self._run_conf(exe, image, models)
            tried.append((conf, text, models, script))

        def best():
            return max(tried, key=lambda t: t[0])

        # an old or poor print never reaches the usual confidence: after the script has been
        # confirmed for this book, its own level becomes the threshold (no re-detection
        # on every page, which cost ~50 s per page on a 1931 print)
        good = mem.get("floor", self.GOOD_CONFIDENCE)
        # 1. the language of the previous page of this book
        if mem.get("script"):
            attempt(mem["script"], self._models_for_script(
                mem["script"], installed, mem.get("lang"), mem.get("eng", False)))
            if best()[0] < 0:                       # blank page: nothing to learn
                return self._finish(best())
        # 2. fast script detection (OSD), 3. race of the script models
        if not tried or best()[0] < good:
            osd = self._osd_script(exe, image)
            confirmed = bool(osd) and osd == mem.get("script")    # just a poor-quality page
            if osd in SCRIPT_DEFAULT_LANG or osd == "Latin":
                attempt(osd, self._models_for_script(
                    osd, installed, mem.get("lang") if confirmed else None,
                    mem.get("eng", False) if confirmed else False))
            if not confirmed and (not tried or best()[0] < self.GOOD_CONFIDENCE):
                race = self._race_script(exe, image)
                if race:
                    attempt(race, self._models_for_script(race, installed))
            if not tried:
                attempt(None, self._models_for_script(None, installed))
        conf, text, models, script = best()
        if conf < 0:
            return self._finish(best())
        if len(tried) > 1 or (mem.get("script") == script and conf < good):
            # detection ran / confirmed the script: this is the level this book reaches
            mem["floor"] = max(30.0, min(self.GOOD_CONFIDENCE, conf - 10))
        # Devanagari: Sanskrit, Hindi or Marathi? A vote over the pages read so far
        # (the vocabulary decides: the Hindi and Sanskrit models are equally confident)
        if script == "Devanagari" and self.ocr.get("devanagari_language", "auto") == "auto" \
                and len(text.split()) >= 15:
            votes = mem.setdefault("votes", {})
            guess = guess_devanagari_language(text)
            votes[guess] = votes.get(guess, 0) + 1
            leader = guess if votes[guess] >= max(votes.values()) else max(votes, key=votes.get)
            if leader != models[0] and leader in installed and \
                    votes[leader] >= votes.get(models[0], 0):
                want = self._models_for_script(script, installed, leader)
                attempt(script, want)
                chosen = next((t for t in tried if t[2] == want), None)
                if chosen and chosen[0] >= conf - 10:
                    tried[:] = [chosen]
        result = best()
        found = native.lib().detect_script(result[1])
        latin = sum(n for s, n in found if s == "Latin")
        main = sum(n for s, n in found if s != "Latin")
        mem.update(script=result[3], lang=result[2][0], eng=bool(main) and latin * 4 > main)
        log.info("auto OCR: %s (confidence %.0f, %d attempt(s))", "+".join(result[2]),
                 result[0], len(tried))
        return self._finish(result)

    def _finish(self, result) -> str:
        self.last_confidence, text, self.last_models = result[0], result[1], result[2]
        return text

    def _tessdata_for(self, exe: str, langs: list[str]) -> Optional[Path]:
        user = tessdata_dir()
        system = system_tessdata(exe)
        if all((user / f"{l}.traineddata").exists() for l in langs):
            return user
        if system and all((system / f"{l}.traineddata").exists() for l in langs):
            return None
        others = other_tessdata(exe)
        for d in others:
            if all((d / f"{l}.traineddata").exists() for l in langs):
                return d
        # mixed: copy the others into the download folder so one folder has all
        for l in langs:
            dest = user / f"{l}.traineddata"
            if not dest.exists():
                src = next((d / f"{l}.traineddata" for d in others
                            if (d / f"{l}.traineddata").exists()), None)
                if src:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)
                else:
                    raise OcrError(f"Tesseract language data '{l}' is not installed.")
        return user

    def _run(self, exe: str, image, models: list[str]) -> str:
        return self._run_conf(exe, image, models)[0]

    def _run_conf(self, exe: str, image, models: list[str]) -> tuple[str, float]:
        """OCR and return (text, mean word confidence 0-100, -1 when no words)."""
        if self.ocr.get("use_trained_models", True):   # models taught by the user
            have = {p.stem for p in tessdata_dir().glob("*_trained.traineddata")}
            models = [f"{m}_trained" if f"{m}_trained" in have else m for m in models]
        tessdata = self._tessdata_for(exe, models)
        work = tempfile.mkdtemp(prefix="sharada_ocr_")
        png = os.path.join(work, "page.png")
        try:
            image.save(png, "PNG")
            cmd = [exe, png, os.path.join(work, "out"), "-l", "+".join(models), "--oem", "1",
                   "--psm", str(int(self.ocr.get("psm", 3))),
                   "--dpi", str(int(self.ocr.get("dpi", 300))),
                   "-c", "tessedit_create_txt=1", "-c", "tessedit_create_tsv=1"]
            env = dict(os.environ)
            if tessdata:
                cmd += ["--tessdata-dir", str(tessdata)]
                env.pop("TESSDATA_PREFIX", None)
            r = run_process(cmd, self.cancel, 600, env)
            if r.returncode != 0:
                err = r.stderr.decode("utf-8", "replace").strip()
                raise OcrError(f"Tesseract failed: {err or r.returncode}")
            with open(os.path.join(work, "out.txt"), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            return text, _mean_confidence(os.path.join(work, "out.tsv"))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def recognize(self, image) -> str:
        exe = self.exe()
        if not exe:
            raise OcrError("Tesseract OCR is not installed.")
        if "auto" in self.choice():
            return self._recognize_auto(exe, image)
        models = self.languages()
        self.last_models = models
        text, self.last_confidence = self._run_conf(exe, image, models)
        return text


def _mean_confidence(tsv_path: str) -> float:
    """Character-weighted mean of Tesseract's word confidences (TSV output)."""
    total = weight = 0.0
    try:
        with open(tsv_path, encoding="utf-8", errors="replace") as fh:
            next(fh, None)
            for line in fh:
                cols = line.rstrip("\n").split("\t")
                if len(cols) < 12 or not cols[11].strip():
                    continue
                conf = float(cols[10])
                if conf < 0:
                    continue
                n = len(cols[11].strip())
                total += conf * n
                weight += n
    except (OSError, ValueError):
        return -1.0
    return total / weight if weight else -1.0
