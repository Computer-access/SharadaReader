"""Text to speech into files: audio (WAV or MP3) and DAISY 2.02 talking books (full text and full audio).

Every paragraph is spoken on its own into a small WAV file; the pieces are joined with Python's
wave module. So the start and end of every paragraph in the audio are known exactly, which is what a
DAISY book needs to show the text that is being read. MP3 files are made from the joined WAV with
LAME (the lameenc package).

Synthesizers (SYNTHS): Windows voices (SAPI 5), Windows OneCore voices (the voices of Narrator, used
through onecore_tts.ps1) and eSpeak NG (when espeak-ng.exe is installed).

DAISY 2.02 book layout (one folder):
    ncc.html        navigation: headings (sections) and the print pages
    content.html    the whole text, every paragraph with an id
    s001.smil ...   one per section: for every paragraph, its text id and its clip in the audio
    s001.wav ...    the audio of every section (s001.mp3 ... with MP3)
How the book is cut into sections (SPLITS): by chapters, by headings, by headings of every level, or
page by page.
"""
from __future__ import annotations

import array
import datetime
import html
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .document import HEADING, LIST_ITEM, PAGE_BREAK, TABLE, Block

log = logging.getLogger(__name__)

SAFT22kHz16BitMono = 22          # SAPI audio format: good speech quality, about 2.6 MB a minute
SSFMCreateForWrite = 3
SVSF_IS_NOT_XML = 16

ProgressFn = Callable[..., None]

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
ONECORE_SCRIPT = Path(__file__).with_name("onecore_tts.ps1")

# the synthesizers that can speak into files (key: shown name)
SYNTHS = {
    "sapi": "Windows voices (SAPI 5)",
    "onecore": "Windows OneCore voices (Narrator)",
    "espeak": "eSpeak NG",
}
AUDIO_FORMATS = {"wav": "WAV (best quality, large files)", "mp3": "MP3 (small files)"}
MP3_BITRATES = [32, 48, 64, 96, 128]            # kbit/s; 64 is clear speech at about 0.5 MB a minute
# how a DAISY book is cut into sections (each section: an entry in the player's navigation and its
# own audio file)
SPLITS = {
    "chapters": "By chapters (main headings only)",
    "headings": "By headings (chapters, sections and subsections)",
    "all_headings": "By headings of every level",
    "pages": "Page by page (every print page its own section)",
}


class AudioError(RuntimeError):
    pass


class Cancelled(AudioError):
    pass


# ----------------------------------------------------------------------
# speech into WAV files
# ----------------------------------------------------------------------
def spoken_text(b: Block) -> str:
    """What is read aloud for a block (tables row by row)."""
    if b.kind == TABLE and b.rows:
        return ".\n".join(", ".join(c for c in r if c) for r in b.rows)
    return (b.text or "").strip()


class SapiSynth:
    """Speaks text into WAV files with a SAPI voice. Create it in the thread that uses it."""

    def __init__(self, speech_cfg: dict):
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore
        except ImportError as exc:
            raise AudioError("Speech to a file needs Windows (SAPI).") from exc
        pythoncom.CoInitialize()
        self._client = win32com.client
        self.voice = win32com.client.Dispatch("SAPI.SpVoice")
        self.cfg = speech_cfg
        self.fixed = (speech_cfg.get("voice") or "").strip()
        self._pick(self.fixed)
        self.base = self.voice.Voice              # the voice for text that is not in an Indian script
        try:
            self.voice.Rate = max(-10, min(10, int(speech_cfg.get("rate", 0))))
            self.voice.Volume = max(0, min(100, int(speech_cfg.get("volume", 100))))
        except Exception:  # noqa: BLE001
            log.debug("could not set rate/volume", exc_info=True)
        self.missing: set[str] = set()       # languages without a voice (said once to the user)

    def _pick(self, description: str) -> bool:
        if not description:
            return False
        toks = self.voice.GetVoices()
        for i in range(toks.Count):
            if toks.Item(i).GetDescription() == description:
                self.voice.Voice = toks.Item(i)
                return True
        return False

    @property
    def name(self) -> str:
        try:
            return self.voice.Voice.GetDescription()
        except Exception:  # noqa: BLE001
            return "Windows voice"

    def for_text(self, text: str):
        """With the voice on automatic, a voice of the text's script (as reading aloud does)."""
        if self.fixed:
            return
        from .ocr.indic import INDIC, SCRIPT_DEFAULT_LANG, dominant_script
        script = dominant_script(text)
        if script in SCRIPT_DEFAULT_LANG:
            lang = INDIC[SCRIPT_DEFAULT_LANG[script]]
            toks = self.voice.GetVoices(f"Language={lang.lcid:x}")
            if toks.Count:
                self.voice.Voice = toks.Item(0)
            else:
                self.missing.add(lang.english)
        else:
            try:
                self.voice.Voice = self.base
            except Exception:  # noqa: BLE001
                pass

    def to_wav(self, text: str, path: Path):
        stream = self._client.Dispatch("SAPI.SpFileStream")
        fmt = self._client.Dispatch("SAPI.SpAudioFormat")
        fmt.Type = SAFT22kHz16BitMono
        stream.Format = fmt
        stream.Open(str(path), SSFMCreateForWrite, False)
        try:
            self.voice.AudioOutputStream = stream
            self.voice.Speak(text, SVSF_IS_NOT_XML)            # synchronous
        finally:
            stream.Close()
            try:
                # back to the speakers; a computer without a sound device (a build server) refuses this, and
                # the audiobook only ever writes files with this voice, so that is harmless
                self.voice.AudioOutputStream = None
            except Exception:
                pass

    def close(self):
        pass


def _rate_wpm(rate: int) -> int:
    """Speech rate -10..10 (as in Preferences) as eSpeak words a minute (175 is normal)."""
    rate = max(-10, min(10, int(rate)))
    return 175 + rate * (20 if rate > 0 else 9)


def _rate_factor(rate: int) -> float:
    """Speech rate -10..10 as a OneCore speaking rate (1.0 is normal, 0.5 to 3.0 here)."""
    rate = max(-10, min(10, int(rate)))
    return 1.0 + rate * (0.2 if rate > 0 else 0.05)


def _auto_lang(text: str) -> tuple[str, str]:
    """(language tag, English name) of the text's script: ("kn", "Kannada"); ("en", "English")
    for text that is not in an Indian script."""
    from .ocr.indic import INDIC, SCRIPT_DEFAULT_LANG, dominant_script
    script = dominant_script(text)
    if script in SCRIPT_DEFAULT_LANG:
        lang = INDIC[SCRIPT_DEFAULT_LANG[script]]
        return lang.bcp47, lang.english
    return "en", "English"


@dataclass
class Voice:
    id: str           # what the synthesizer is given
    name: str         # shown to the user
    lang: str = ""    # language tag (hi-IN, kn, en-US ...)


class OneCoreSynth:
    """Speaks with the Windows OneCore voices (the voices of Narrator; Windows 10 and later) through
    one PowerShell process (onecore_tts.ps1) that stays open for the whole book."""

    def __init__(self, speech_cfg: dict):
        if sys.platform != "win32":
            raise AudioError("OneCore voices need Windows 10 or later.")
        self.voices = onecore_voices()
        if not self.voices:
            raise AudioError("No Windows OneCore voice was found. Add voices in Windows Settings, "
                             "Time and language, Speech.")
        self.fixed = (speech_cfg.get("voice") or "").strip()
        if self.fixed and not any(v.id == self.fixed for v in self.voices):
            self.fixed = ""
        self.base = self.fixed or self.voices[0].id
        self.current = self.base
        self.missing: set[str] = set()
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(ONECORE_SCRIPT), "-Rate", f"{_rate_factor(speech_cfg.get('rate', 0)):.2f}",
               "-Volume", f"{max(0, min(100, int(speech_cfg.get('volume', 100)))) / 100:.2f}"]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        except OSError as exc:
            raise AudioError(f"Windows PowerShell could not be started: {exc}") from exc
        if self._answer() != "ready":
            raise AudioError("The OneCore voices could not be started: " + self._stderr())

    def _answer(self) -> str:
        line = self.proc.stdout.readline()
        return line.decode("utf-8", "replace").lstrip("\ufeff").strip()

    def _stderr(self) -> str:
        try:
            self.proc.kill()
            return self.proc.communicate(timeout=5)[1].decode("utf-8", "replace")[:400]
        except Exception:  # noqa: BLE001
            return ""

    @property
    def name(self) -> str:
        return next((v.name for v in self.voices if v.id == self.base), "Windows OneCore voice")

    def for_text(self, text: str):
        if self.fixed:
            return
        tag, english = _auto_lang(text)
        if tag == "en":
            self.current = self.base
            return
        match = next((v for v in self.voices if v.lang.lower().split("-")[0] == tag), None)
        if match:
            self.current = match.id
        else:
            self.missing.add(english)
            self.current = self.base

    def to_wav(self, text: str, path: Path):
        job = json.dumps({"text": text, "path": str(path), "voice": self.current}, ensure_ascii=True)
        try:
            self.proc.stdin.write(job.encode("ascii") + b"\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise AudioError("The OneCore voice stopped: " + self._stderr()) from exc
        answer = self._answer()
        if answer != "ok":
            raise AudioError("The OneCore voice could not read the text: "
                             + (answer[6:] if answer.startswith("error ") else self._stderr()))

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass
        for pipe in (self.proc.stdout, self.proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except Exception:  # noqa: BLE001
                pass


def espeak_exe(path: str = "") -> Optional[Path]:
    """espeak-ng.exe: the path in the settings, the PATH, or the eSpeak NG program folder."""
    found = []
    if path:
        found.append(Path(path))
    for name in ("espeak-ng", "espeak"):
        w = shutil.which(name)
        if w:
            found.append(Path(w))
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            found.append(Path(base) / "eSpeak NG" / "espeak-ng.exe")
    return next((p for p in found if p.is_file()), None)


class EspeakSynth:
    """Speaks with eSpeak NG (espeak-ng.exe, installed from github.com/espeak-ng/espeak-ng).
    It has voices for Kannada, Hindi, Tamil, Telugu and many more languages."""

    def __init__(self, speech_cfg: dict):
        exe = espeak_exe(speech_cfg.get("espeak_path", ""))
        if exe is None:
            raise AudioError("eSpeak NG is not installed (espeak-ng.exe was not found).")
        self.exe = exe
        self.voices = espeak_voices(str(exe))
        langs = {v.id for v in self.voices}
        self.fixed = (speech_cfg.get("voice") or "").strip()
        self.base = self.fixed or ("en" if "en" in langs or not langs else self.voices[0].id)
        self.current = self.base
        self.rate = _rate_wpm(speech_cfg.get("rate", 0))
        self.volume = max(0, min(200, int(speech_cfg.get("volume", 100))))
        self.missing: set[str] = set()
        self._langs = langs

    @property
    def name(self) -> str:
        v = next((v for v in self.voices if v.id == self.base), None)
        return f"eSpeak NG {v.name}" if v else "eSpeak NG"

    def for_text(self, text: str):
        if self.fixed:
            return
        tag, english = _auto_lang(text)
        if tag == "en" or tag in self._langs:
            self.current = self.base if tag == "en" else tag
        else:
            self.missing.add(english)
            self.current = self.base

    def to_wav(self, text: str, path: Path):
        txt = path.with_suffix(".txt")
        txt.write_text(text, "utf-8")
        cmd = [str(self.exe), "-b", "1", "-v", self.current, "-s", str(self.rate),
               "-a", str(self.volume), "-w", str(path), "-f", str(txt)]
        try:
            r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=600,
                               creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AudioError(f"eSpeak NG could not read the text: {exc}") from exc
        finally:
            txt.unlink(missing_ok=True)
        if r.returncode != 0 or not path.exists():
            raise AudioError("eSpeak NG could not read the text: "
                             + r.stderr.decode("utf-8", "replace")[:300])

    def close(self):
        pass


_voice_cache: dict[str, list[Voice]] = {}


def onecore_voices() -> list[Voice]:
    """The installed OneCore voices (asked once; Windows 10 and later)."""
    if "onecore" in _voice_cache:
        return _voice_cache["onecore"]
    out: list[Voice] = []
    if sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(ONECORE_SCRIPT), "-ListVoices"]
        try:
            r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=60,
                               creationflags=NO_WINDOW)
            for line in r.stdout.decode("utf-8", "replace").lstrip("\ufeff").splitlines():
                parts = line.strip("\r").split("\t")
                if len(parts) == 3 and parts[0]:
                    out.append(Voice(parts[0], f"{parts[2]} ({parts[1]})", parts[1]))
        except (OSError, subprocess.TimeoutExpired):
            log.info("OneCore voices could not be listed", exc_info=True)
    _voice_cache["onecore"] = out
    return out


def espeak_voices(exe: str = "") -> list[Voice]:
    """eSpeak NG's languages (espeak-ng --voices): one entry a language, its name shown."""
    key = "espeak:" + exe
    if key in _voice_cache:
        return _voice_cache[key]
    out: list[Voice] = []
    path = Path(exe) if exe else espeak_exe()
    if path:
        try:
            r = subprocess.run([str(path), "--voices"], capture_output=True, stdin=subprocess.DEVNULL,
                               timeout=30, creationflags=NO_WINDOW)
            seen = set()
            for line in r.stdout.decode("utf-8", "replace").splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 4 and cols[1] not in seen:
                    seen.add(cols[1])
                    out.append(Voice(cols[1], f"{cols[3].replace('_', ' ')} ({cols[1]})", cols[1]))
        except (OSError, subprocess.TimeoutExpired):
            log.info("eSpeak NG voices could not be listed", exc_info=True)
    _voice_cache[key] = out
    return out


def sapi_voices() -> list[Voice]:
    try:
        import win32com.client  # type: ignore
        toks = win32com.client.Dispatch("SAPI.SpVoice").GetVoices()
        names = [toks.Item(i).GetDescription() for i in range(toks.Count)]
    except Exception:  # noqa: BLE001 - not Windows, or SAPI broken
        return []
    return [Voice(n, n) for n in names]


def list_voices(synth: str, speech_cfg: Optional[dict] = None) -> list[Voice]:
    """The voices of a synthesizer (an empty list when it is not there)."""
    if synth == "onecore":
        return onecore_voices()
    if synth == "espeak":
        exe = espeak_exe((speech_cfg or {}).get("espeak_path", ""))
        return espeak_voices(str(exe)) if exe else []
    return sapi_voices()


def available_synths(speech_cfg: Optional[dict] = None) -> list[str]:
    """The synthesizers this computer has, in the order of SYNTHS. OneCore is offered on every
    Windows (its voices are asked for only when it is chosen)."""
    out = []
    if sys.platform == "win32":
        out += ["sapi", "onecore"]
    if espeak_exe((speech_cfg or {}).get("espeak_path", "")):
        out.append("espeak")
    return out


def make_synth(speech_cfg: dict):
    """The synthesizer named by speech_cfg["synth"] (sapi when it is not set)."""
    kind = speech_cfg.get("synth") or "sapi"
    if kind == "onecore":
        return OneCoreSynth(speech_cfg)
    if kind == "espeak":
        return EspeakSynth(speech_cfg)
    return SapiSynth(speech_cfg)


# ----------------------------------------------------------------------
# MP3
# ----------------------------------------------------------------------
def mp3_available() -> bool:
    try:
        import lameenc  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def wav_to_mp3(wav: Path, mp3: Path, bitrate: int = 64):
    """Encodes a 16-bit WAV file as MP3 (constant bit rate, kbit/s)."""
    try:
        import lameenc  # type: ignore
    except ImportError as exc:
        raise AudioError("MP3 needs the lameenc package (pip install lameenc).") from exc
    with wave.open(str(wav), "rb") as r:
        if r.getsampwidth() != 2:
            raise AudioError("MP3: only 16-bit audio can be encoded.")
        enc = lameenc.Encoder()
        enc.set_bit_rate(int(bitrate))
        enc.set_in_sample_rate(r.getframerate())
        enc.set_channels(r.getnchannels())
        enc.set_quality(5)                       # 2 = best, 7 = fast; 5 is clear for speech and quick
        tmp = mp3.with_name(mp3.name + ".part")
        with open(tmp, "wb") as fh:
            while True:
                frames = r.readframes(65536)
                if not frames:
                    break
                fh.write(enc.encode(frames))
            fh.write(enc.flush())
    os.replace(tmp, mp3)


def _convert(frames: bytes, rate: int, width: int, channels: int,
             to_rate: int, to_width: int, to_channels: int) -> bytes:
    """PCM from one format to another (8, 16 or 32 bit; mono or stereo; any sample rate):
    for pieces whose voice speaks in another format than the first piece of the file."""
    if (rate, width, channels) == (to_rate, to_width, to_channels):
        return frames
    if width == 1:
        samples = [(b - 128) << 8 for b in frames]
    elif width == 2:
        samples = array.array("h", frames).tolist()
    elif width == 4:
        samples = [v >> 16 for v in array.array("i", frames)]
    else:
        raise AudioError(f"Audio with {width * 8}-bit samples cannot be joined.")
    if channels > 1:
        samples = [sum(samples[i:i + channels]) // channels for i in range(0, len(samples), channels)]
    if rate != to_rate and samples:
        n = max(1, int(len(samples) * to_rate / rate))
        step = rate / to_rate
        last = len(samples) - 1
        out = []
        for i in range(n):
            pos = i * step
            j = int(pos)
            if j >= last:
                out.append(samples[last])
            else:
                f = pos - j
                out.append(int(samples[j] + (samples[j + 1] - samples[j]) * f))
        samples = out
    if to_channels > 1:
        samples = [v for v in samples for _ in range(to_channels)]
    if to_width == 2:
        return array.array("h", [max(-32768, min(32767, v)) for v in samples]).tobytes()
    if to_width == 1:
        return bytes(max(0, min(255, (v >> 8) + 128)) for v in samples)
    return array.array("i", [v << 16 for v in samples]).tobytes()


def read_wav(path: Path) -> tuple[tuple[int, int, int], bytes]:
    """((sample rate, bytes a sample, channels), PCM frames) of a WAV file. Besides what the wave
    module reads, this takes the WAVE_FORMAT_EXTENSIBLE header some voices (OneCore) write."""
    try:
        with wave.open(str(path), "rb") as r:
            return (r.getframerate(), r.getsampwidth(), r.getnchannels()), r.readframes(r.getnframes())
    except (wave.Error, EOFError):
        pass
    import struct
    data = Path(path).read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioError(f"{Path(path).name} is not a WAV file.")
    pos, fmt, frames = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b"fmt " and len(body) >= 16:
            tag, ch, rate, _bps, _align, bits = struct.unpack("<HHIIHH", body[:16])
            if tag == 0xFFFE and len(body) >= 26:          # extensible: the real tag is in the sub-format
                tag = struct.unpack("<H", body[24:26])[0]
            if tag != 1:
                raise AudioError(f"{Path(path).name}: only PCM audio can be joined (format {tag}).")
            fmt = (rate, bits // 8, ch)
        elif cid == b"data":
            frames = body
        pos += 8 + size + (size & 1)
    if fmt is None or frames is None:
        raise AudioError(f"{Path(path).name} has no audio.")
    return fmt, frames[: len(frames) - len(frames) % (fmt[1] * fmt[2])]


@dataclass
class Clip:
    block: int        # index of the block in the joined list
    begin: float      # seconds in the section's audio
    end: float


@dataclass
class Joined:
    path: Path
    seconds: float = 0.0
    clips: list[Clip] = field(default_factory=list)


class WavJoiner:
    """Appends WAV pieces into one file and remembers where each piece starts and ends."""

    def __init__(self, path: Path, pause: float = 0.35):
        self.out = Joined(path)
        self.pause = pause
        self.w: Optional[wave.Wave_write] = None

    def add(self, piece: Path, block: int):
        fmt, frames = read_wav(piece)
        if self.w is None:
            self.w = wave.open(str(self.out.path), "wb")
            self.rate, _width, self.channels = fmt
            self.width = 2                              # always 16-bit (what MP3 encoding takes)
            self.w.setnchannels(self.channels)
            self.w.setsampwidth(self.width)
            self.w.setframerate(self.rate)
        if fmt != (self.rate, self.width, self.channels):
            frames = _convert(frames, *fmt, self.rate, self.width, self.channels)
        n = len(frames) // (self.width * self.channels)
        start = self.out.seconds
        self.w.writeframes(frames)
        silence = int(self.rate * self.pause)
        self.w.writeframes(b"\0" * silence * self.width * self.channels)
        self.out.seconds += (n + silence) / self.rate
        self.out.clips.append(Clip(block, start, start + n / self.rate))

    def close(self) -> Joined:
        if self.w is not None:
            self.w.close()
        return self.out


def _speak_blocks(synth, blocks: list[tuple[int, Block]], out: Path, work: Path,
                  tick: Callable[[], None], cancel: Optional[threading.Event]) -> Joined:
    joiner = WavJoiner(out)
    try:
        for idx, b in blocks:
            if cancel is not None and cancel.is_set():
                raise Cancelled("stopped")
            text = spoken_text(b)
            if not text:
                continue
            piece = work / f"p{idx}.wav"
            synth.for_text(text)
            synth.to_wav(text, piece)
            joiner.add(piece, idx)
            piece.unlink(missing_ok=True)
            tick()
    finally:
        result = joiner.close()
    return result


def flat_blocks(pages: list[list[Block]]) -> list[tuple[int, Block]]:
    """(page index, block) of every block that has something to say."""
    return [(pi, b) for pi, page in enumerate(pages) for b in page
            if b.kind != PAGE_BREAK and spoken_text(b)]


AUDIO_SPLITS = {
    "whole": "The whole document, one audio file",
    "pages": "The whole document, one file per page",
    "headings": "The whole document, one file per chapter or section (by headings)",
}


def _safe_name(text: str, n: int = 40) -> str:
    """A heading as part of a file name (no characters Windows refuses)."""
    bad = '<>:"/\\|?*'
    text = "".join("_" if c in bad or ord(c) < 32 else c for c in " ".join(text.split()))
    return _short(text, n).rstrip(". ").replace("...", "") or "part"


def save_audio(pages: list[list[Block]], path: str, speech_cfg: dict, per_page: bool = False,
               progress: Optional[ProgressFn] = None, cancel: Optional[threading.Event] = None,
               synth_factory=make_synth, report: Optional[dict] = None, split: str = "",
               bitrate: int = 64) -> list[Path]:
    """The pages read aloud into audio files, WAV or MP3 (by the path's extension).
    split: "whole" (one file), "pages" ("<name> - page 001.mp3") or "headings" (one file for every
    chapter or section: "<name> - 001 <heading>.mp3"). per_page=True is split="pages".
    report["missing"]: the languages that had no voice of their own."""
    split = split or ("pages" if per_page else "whole")
    items = flat_blocks(pages)
    if not items:
        raise AudioError("There is no text to read.")
    out = Path(path)
    mp3 = out.suffix.lower() == ".mp3"
    if mp3 and not mp3_available():
        raise AudioError("MP3 needs the lameenc package (pip install lameenc).")
    if split == "headings":
        groups = []
        for n, sec in enumerate(sections(pages, "headings"), 1):
            groups.append((f"{out.stem} - {n:03d} {_safe_name(sec.title)}", [(bid, b) for bid, _pi, b in sec.items]))
    elif split == "pages":
        groups = [(f"{out.stem} - page {pi + 1:03d}", [(i, b) for i, (p, b) in enumerate(items) if p == pi])
                  for pi in range(len(pages))]
    else:
        groups = [(out.stem, list(enumerate(b for _, b in items)))]
    total = sum(len(g) for _, g in groups)
    synth = synth_factory(speech_cfg)
    done = [0]

    def tick():
        done[0] += 1
        if progress:
            progress(done[0], total)

    files: list[Path] = []
    try:
        with tempfile.TemporaryDirectory(prefix="sharada_audio_") as tmp:
            for stem, group in groups:
                if not group:
                    continue
                target = out.with_name(stem + out.suffix)
                wav = Path(tmp) / "joined.wav" if mp3 else target
                _speak_blocks(synth, group, wav, Path(tmp), tick, cancel)
                if mp3:
                    wav_to_mp3(wav, target, bitrate)
                    wav.unlink(missing_ok=True)
                files.append(target)
    finally:
        _close(synth)
    _say_missing(synth, report)
    return files


def _close(synth):
    close = getattr(synth, "close", None)
    if close:
        try:
            close()
        except Exception:  # noqa: BLE001
            log.debug("closing the voice failed", exc_info=True)


def _say_missing(synth, report: Optional[dict]):
    missing = set(getattr(synth, "missing", ()) or ())
    if missing:
        log.warning("no voice for %s", ", ".join(sorted(missing)))
    if report is not None:
        report["missing"] = missing


# ----------------------------------------------------------------------
# DAISY 2.02 (full text, full audio)
# ----------------------------------------------------------------------
@dataclass
class Section:
    title: str
    level: int
    items: list[tuple[int, int, Block]]      # (block id, page index, block)
    page: bool = False                       # a page that does not start with a heading (split by pages)


SPLIT_LEVELS = {"chapters": 1, "headings": 3, "all_headings": 6, "pages": 3}


def sections(pages: list[list[Block]], max_level=3, page_labels: Optional[list[str]] = None) -> list[Section]:
    """How the book is cut into sections (each: an entry in the player's navigation and its own audio
    file). max_level: a heading level (1-6) or a key of SPLITS.
    By headings: a section starts at every heading up to that level (levels 1-3 by default: chapter,
    section, subsection; deeper headings stay in the text without making hundreds of small files);
    text before the first heading is its own section. A book without such headings gets one section
    per page ("Page 3").
    "pages": a section starts at every print page and at every heading up to level 3, so every page
    is its own audio file and the headings stay in the navigation; a page that does not start with a
    heading is called "Page 3" and sits under the heading before it."""
    by_page = max_level == "pages"
    if isinstance(max_level, str):
        max_level = SPLIT_LEVELS.get(max_level, 3)
    labels = page_labels or []

    def page_name(pi):
        return f"Page {labels[pi] if pi < len(labels) and labels[pi] else pi + 1}"

    flat = [(pi, b) for pi, page in enumerate(pages) for b in page if b.kind != PAGE_BREAK and spoken_text(b)]
    has_headings = any(b.kind == HEADING and (b.level or 1) <= max_level for _, b in flat)
    out: list[Section] = []
    last_heading = 0
    for bid, (pi, b) in enumerate(flat):
        is_heading = b.kind == HEADING and (b.level or 1) <= max_level
        new_page = not out or out[-1].items[-1][1] != pi
        if by_page:
            starts = is_heading or new_page
        else:
            starts = is_heading if has_headings else new_page
        if starts or not out:
            if b.kind == HEADING and (is_heading or not by_page):
                lv = max(1, min(6, b.level or 1))
                out.append(Section(b.text.strip(), lv, []))
                last_heading = lv
            elif by_page:
                out.append(Section(page_name(pi), min(6, last_heading + 1), [], page=True))
            elif has_headings:
                out.append(Section(_short(spoken_text(b)), 1, []))
            else:
                out.append(Section(page_name(pi) if labels else f"Page {pi + 1}", 1, []))
        out[-1].items.append((bid, pi, b))
    _fix_levels(out)
    return out


def _fix_levels(secs: list[Section]):
    """DAISY wants the first section at level 1 and no level skipped (h1 then h3 is not allowed).
    A page section sits one level under the heading before it."""
    prev = 0
    for s in secs:
        if s.page:
            s.level = min(6, prev + 1)
            continue
        s.level = max(1, min(s.level, prev + 1))
        prev = s.level


def _short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "..."


def npt(seconds: float) -> str:
    return f"npt={seconds:.3f}s"


def clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _x(text: str) -> str:
    return html.escape(text or "", quote=True)


def _content_html(title: str, lang: str, secs: list[Section]) -> str:
    body = []
    for si, s in enumerate(secs, 1):
        for bid, _pi, b in s.items:
            if b.kind == HEADING:
                lv = s.level if bid == s.items[0][0] else max(1, min(6, b.level or 1))
                body.append(f'<h{lv} id="t{bid}">{_x(b.text.strip())}</h{lv}>')
            elif b.kind == LIST_ITEM:
                body.append(f'<p id="t{bid}">&#8226; {_x(b.text)}</p>')
            else:
                text = _x(spoken_text(b)).replace("\n", "<br />")
                body.append(f'<p id="t{bid}">{text}</p>')
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" '
            '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" lang="{_x(lang)}" xml:lang="{_x(lang)}">\n'
            f'<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8" />\n'
            f'<title>{_x(title)}</title></head>\n<body>\n' + "\n".join(body) + "\n</body>\n</html>\n")


def _smil(si: int, joined: Joined, elapsed: float, generator: str) -> str:
    pars = []
    for c in joined.clips:
        pars.append(f'<par endsync="last" id="par{c.block}">\n'
                    f'  <text src="content.html#t{c.block}" id="tx{c.block}" />\n'
                    f'  <seq><audio src="{joined.path.name}" clip-begin="{npt(c.begin)}" '
                    f'clip-end="{npt(c.end)}" id="au{c.block}" /></seq>\n</par>')
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE smil PUBLIC "-//W3C//DTD SMIL 1.0//EN" "http://www.w3.org/TR/REC-smil/SMIL10.dtd">\n'
            '<smil>\n<head>\n'
            '<meta name="dc:format" content="Daisy 2.02" />\n'
            f'<meta name="ncc:generator" content="{_x(generator)}" />\n'
            f'<meta name="ncc:totalElapsedTime" content="{clock(elapsed)}" />\n'
            f'<meta name="ncc:timeInThisSmil" content="{clock(joined.seconds)}" />\n'
            '<layout><region id="txtView" /></layout>\n</head>\n<body>\n'
            f'<seq dur="{joined.seconds:.3f}s">\n' + "\n".join(pars) + "\n</seq>\n</body>\n</smil>\n")


def _ncc(title: str, lang: str, secs: list[Section], smil_of: dict, total: float, files: list[str],
         narrator: str, generator: str, page_labels: list[str], page_first: dict) -> str:
    """The navigation file: every section heading and every print page, linked to its SMIL."""
    entries = []
    for si, s in enumerate(secs, 1):
        first = s.items[0][0]
        cls = ' class="title"' if si == 1 else ""
        entries.append(f'<h{s.level} id="h{si}"{cls}><a href="{smil_of[first]}#par{first}">'
                       f'{_x(s.title)}</a></h{s.level}>')
        for bid, pi, _b in s.items:
            if page_first.get(pi) == bid:
                lab = page_labels[pi] if pi < len(page_labels) else str(pi + 1)
                entries.append(f'<span class="page-normal" id="pg{pi + 1}"><a href="{smil_of[bid]}#par{bid}">'
                               f'{_x(lab)}</a></span>')
    depth = max(s.level for s in secs)
    meta = {
        "dc:title": title, "dc:creator": "Unknown", "dc:date": datetime.date.today().isoformat(),
        "dc:format": "Daisy 2.02", "dc:identifier": "sharada-" + uuid.uuid4().hex[:16],
        "dc:language": lang, "dc:publisher": "Sharada Reader", "ncc:charset": "utf-8",
        "ncc:generator": generator, "ncc:multimediaType": "audioFullText", "ncc:narrator": narrator,
        "ncc:totalTime": clock(total), "ncc:tocItems": str(len(entries)), "ncc:depth": str(depth),
        "ncc:pageNormal": str(len(page_first)), "ncc:maxPageNormal": str(len(page_labels)),
        "ncc:pageFront": "0", "ncc:pageSpecial": "0", "ncc:footnotes": "0", "ncc:prodNotes": "0",
        "ncc:sidebars": "0", "ncc:setInfo": "1 of 1", "ncc:files": str(len(files) + 1),
    }
    metas = "\n".join(f'<meta name="{k}" content="{_x(v)}" />' for k, v in meta.items())
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" '
            '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" lang="{_x(lang)}" xml:lang="{_x(lang)}">\n'
            f'<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8" />\n'
            f'<title>{_x(title)}</title>\n{metas}\n</head>\n<body>\n' + "\n".join(entries) +
            "\n</body>\n</html>\n")


def export_daisy(pages: list[list[Block]], folder: str, title: str, speech_cfg: dict, lang: str = "en",
                 page_labels: Optional[list[str]] = None, progress: Optional[ProgressFn] = None,
                 cancel: Optional[threading.Event] = None, synth_factory=make_synth,
                 generator: str = "Sharada Reader", report: Optional[dict] = None,
                 split: str = "headings", audio_format: str = "wav", bitrate: int = 64) -> Path:
    """Writes a DAISY 2.02 book (text and audio) into folder (made empty first). Returns the
    folder. Open ncc.html in a DAISY player (for example AMIS, Victor Reader, Dolphin EasyReader).
    split: a key of SPLITS (how the book is cut into sections); audio_format: "wav" or "mp3"."""
    secs = sections(pages, split if split in SPLITS else "headings", page_labels)
    if not secs:
        raise AudioError("There is no text to read.")
    mp3 = audio_format == "mp3"
    if mp3 and not mp3_available():
        raise AudioError("MP3 needs the lameenc package (pip install lameenc).")
    out = Path(folder)
    if out.exists() and any(out.iterdir()):
        raise AudioError(f"The folder {out} is not empty. Choose a new or empty folder for the book.")
    created = not out.exists()
    out.mkdir(parents=True, exist_ok=True)
    labels = page_labels or [str(i + 1) for i in range(len(pages))]
    total_items = sum(len(s.items) for s in secs)
    synth = synth_factory(speech_cfg)
    done = [0]

    def tick():
        done[0] += 1
        if progress:
            progress(done[0], total_items)

    smil_of: dict[int, str] = {}
    page_first: dict[int, int] = {}
    files: list[str] = ["content.html"]
    elapsed = 0.0
    try:
        with tempfile.TemporaryDirectory(prefix="sharada_daisy_") as tmp:
            for si, s in enumerate(secs, 1):
                wav = (Path(tmp) / "joined.wav") if mp3 else out / f"s{si:03d}.wav"
                smil = f"s{si:03d}.smil"
                joined = _speak_blocks(synth, [(bid, b) for bid, _pi, b in s.items], wav, Path(tmp), tick, cancel)
                if mp3 and joined.clips:
                    audio = out / f"s{si:03d}.mp3"
                    wav_to_mp3(wav, audio, bitrate)
                    wav.unlink(missing_ok=True)
                    joined.path = audio
                elif mp3:
                    wav.unlink(missing_ok=True)
                spoken = {c.block for c in joined.clips}
                s.items = [it for it in s.items if it[0] in spoken]
                for bid, pi, _b in s.items:
                    smil_of[bid] = smil
                    page_first.setdefault(pi, bid)
                (out / smil).write_text(_smil(si, joined, elapsed, generator), "utf-8")
                elapsed += joined.seconds
                files += [smil, joined.path.name]
        secs = [s for s in secs if s.items]
        (out / "content.html").write_text(_content_html(title, lang, secs), "utf-8")
        (out / "ncc.html").write_text(_ncc(title, lang, secs, smil_of, elapsed, files,
                                           getattr(synth, "name", "Windows voice"), generator,
                                           labels, page_first), "utf-8")
    except BaseException:
        for p in out.iterdir():                          # never leave half a book
            p.unlink(missing_ok=True)
        if created:
            out.rmdir()
        raise
    finally:
        _close(synth)
    _say_missing(synth, report)
    log.info("DAISY book %s: %d sections, %s", out, len(secs), clock(elapsed))
    return out
