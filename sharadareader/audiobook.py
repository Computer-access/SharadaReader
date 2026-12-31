"""Text to speech into files: audio (WAV or MP3) and DAISY 2.02 talking books (full text and full audio).

Every paragraph is spoken on its own into a small WAV file; the pieces are joined with Python's
wave module. So the start and end of every paragraph in the audio are known exactly, which is what a
DAISY book needs to show the text that is being read. MP3 files are made from the joined WAV with
LAME (the lameenc package).

Synthesizers (SYNTHS): Windows voices (SAPI 5), Windows OneCore voices (the voices of Narrator, used
through onecore_tts.ps1) and eSpeak NG (when espeak-ng.exe is installed); and the online services
of online_tts.py (IBM Watson, Google Gemini, Google Cloud, Microsoft Azure, Sarvam AI, ElevenLabs), each with the user's own key.

DAISY 2.02 book layout (one folder):
    ncc.html        navigation: headings (sections) and the print pages
    content.html    the whole text, every paragraph with an id
    s001.smil ...   one per section: for every paragraph, its text id and its clip in the audio
    s001.wav ...    the audio of every section (s001.mp3 ... with MP3)
How the book is cut into sections (SPLITS): by chapters, by headings up to a level, or page by page.

Save text to audio (save_text_audio): the text into WAV or MP3 files, split as AUDIO_SPLITS says (by
chapters, headings, pages, every few pages or paragraphs, minutes, megabytes or a marker text), named
from a pattern (file_stems), with an M3U8 playlist and ID3 tags.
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

from .document import HEADING, LIST_ITEM, PAGE_BREAK, PARAGRAPH, TABLE, Block, with_numbers, xml_text

log = logging.getLogger(__name__)

SAFT22kHz16BitMono = 22          # SAPI audio format: good speech quality, about 2.6 MB a minute
SSFMCreateForWrite = 3
SVSF_IS_NOT_XML = 16
SVSF_IS_XML = 8

ProgressFn = Callable[..., None]

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
ONECORE_SCRIPT = Path(__file__).with_name("onecore_tts.ps1")

# the synthesizers that can speak into files (key: shown name), in the order of the Synthesizer list:
# first those that cost nothing and need no API key, then the online services (those with a free
# allowance first)
SYNTHS = {
    "onecore": "Microsoft Windows voices, OneCore (free, no API key)",
    "sapi": "Microsoft Windows voices, SAPI 5 (free, no API key)",
    "espeak": "eSpeak NG (free, no API key)",
    # online services (online_tts.PROVIDERS): the text is sent with the user's own API key
    "ibm_tts": "IBM Watson Text to Speech (online, free plan, no Indian languages)",
    "gemini_tts": "Google Gemini voices, AI Studio (online, free tier)",
    "google_tts": "Google Cloud Text-to-Speech (online)",
    "azure_tts": "Microsoft Azure Speech (online)",
    "sarvam_tts": "Sarvam AI Bulbul (online, Indian languages)",
    "elevenlabs": "ElevenLabs (online)",
}
ONLINE_SYNTHS = ("ibm_tts", "gemini_tts", "google_tts", "azure_tts", "sarvam_tts", "elevenlabs")
AUDIO_FORMATS = {"wav": "WAV (best quality, large files)", "mp3": "MP3 (small files)"}
MP3_BITRATES = [32, 48, 64, 96, 128]            # kbit/s; 64 is clear speech at about 0.5 MB a minute
# how a DAISY book is cut into sections (each section: an entry in the player's navigation and its
# own audio file)
SPLITS = {
    "chapters": "By chapters (the main headings only)",
    "headings": "By headings, up to a level you choose",
    "pages": "Page by page (every print page its own section)",
}
# languages a DAISY book can be marked with (tag: name); "" = found from the text
DAISY_LANGUAGES = {"en": "English", "kn": "Kannada", "hi": "Hindi", "sa": "Sanskrit", "mr": "Marathi",
                   "te": "Telugu", "ta": "Tamil", "ml": "Malayalam", "bn": "Bengali", "gu": "Gujarati",
                   "pa": "Punjabi", "or": "Odia", "ne": "Nepali", "as": "Assamese", "si": "Sinhala",
                   "ur": "Urdu"}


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
        self.pitch = _pitch(speech_cfg)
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
            if self.pitch:                                     # SAPI's pitch is -10..10, as ours
                self.voice.Speak(f'<pitch absmiddle="{self.pitch}">{html.escape(xml_text(text), quote=False)}</pitch>',
                                 SVSF_IS_XML)
            else:
                self.voice.Speak(text, SVSF_IS_NOT_XML)        # synchronous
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


def _pitch(speech_cfg: dict) -> int:
    """The pitch of the settings, -10..10 (0 = the voice's own)."""
    try:
        return max(-10, min(10, int(speech_cfg.get("pitch") or 0)))
    except (TypeError, ValueError):
        return 0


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
               "-Volume", f"{max(0, min(100, int(speech_cfg.get('volume', 100)))) / 100:.2f}",
               "-Pitch", f"{1.0 + _pitch(speech_cfg) * 0.1:.2f}"]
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
        self.pitch = max(0, min(99, 50 + _pitch(speech_cfg) * 5))
        self.variant = (speech_cfg.get("variant") or "").strip()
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
        voice = self.current + (f"+{self.variant}" if self.variant else "")
        cmd = [str(self.exe), "-b", "1", "-v", voice, "-s", str(self.rate), "-p", str(self.pitch),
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


def espeak_variants(exe: str = "") -> list[Voice]:
    """eSpeak NG's voice variants (espeak-ng --voices=variant): other speakers for every language,
    used as "kn+Alex". The id is the variant's file name."""
    key = "variant:" + exe
    if key in _voice_cache:
        return _voice_cache[key]
    out: list[Voice] = []
    path = Path(exe) if exe else espeak_exe()
    if path:
        try:
            r = subprocess.run([str(path), "--voices=variant"], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=30, creationflags=NO_WINDOW)
            out = parse_variants(r.stdout.decode("utf-8", "replace"))
        except (OSError, subprocess.TimeoutExpired):
            log.info("eSpeak NG variants could not be listed", exc_info=True)
    _voice_cache[key] = out
    return out


def parse_variants(listing: str) -> list[Voice]:
    """The variants of an `espeak-ng --voices=variant` listing (columns: Pty Language Age/Gender
    VoiceName File ...; the file is "!v/<id>")."""
    out, seen = [], set()
    for line in listing.splitlines()[1:]:
        cols = line.split()
        if len(cols) < 5:
            continue
        file = next((c for c in cols if c.startswith("!v")), "")
        vid = file.replace("\\", "/").split("/")[-1] if file else ""
        if vid and vid not in seen:
            seen.add(vid)
            gender = {"M": "male", "F": "female"}.get(cols[2].split("/")[-1], "")
            name = cols[3].replace("_", " ")
            out.append(Voice(vid, f"{name} ({gender})" if gender else name))
    return sorted(out, key=lambda v: v.name.lower())


def sapi_voices() -> list[Voice]:
    try:
        import win32com.client  # type: ignore
        toks = win32com.client.Dispatch("SAPI.SpVoice").GetVoices()
        names = [toks.Item(i).GetDescription() for i in range(toks.Count)]
    except Exception:  # noqa: BLE001 - not Windows, or SAPI broken
        return []
    return [Voice(n, n) for n in names]


def list_voices(synth: str, speech_cfg: Optional[dict] = None) -> list[Voice]:
    """The voices of a synthesizer (an empty list when it is not there). The voices of an online
    service are asked with its key (online_tts.list_voices), not here."""
    if synth in ONLINE_SYNTHS:
        return []
    if synth == "onecore":
        return onecore_voices()
    if synth == "espeak":
        exe = espeak_exe((speech_cfg or {}).get("espeak_path", ""))
        return espeak_voices(str(exe)) if exe else []
    return sapi_voices()


def available_synths(speech_cfg: Optional[dict] = None) -> list[str]:
    """The synthesizers this computer has, in the order of SYNTHS. OneCore is offered on every
    Windows (its voices are asked for only when it is chosen); the online services always (they
    need a key, which the Configure API key button of the Voice tab asks for)."""
    out = []
    if sys.platform == "win32":
        out += ["onecore", "sapi"]
    if espeak_exe((speech_cfg or {}).get("espeak_path", "")):
        out.append("espeak")
    return out + list(ONLINE_SYNTHS)


def _start(synth, cancel: Optional[threading.Event]):
    """Gets a synthesizer ready for a whole book. Online voices: Stop also ends a wait for a busy
    service, and what is read is kept until the book is finished (online_tts._OnlineSynth.keep)."""
    if hasattr(synth, "cancel"):
        synth.cancel = cancel
    if hasattr(synth, "keep"):
        synth.keep = True
    return synth


def make_synth(speech_cfg: dict):
    """The synthesizer named by speech_cfg["synth"] (sapi when it is not set)."""
    kind = speech_cfg.get("synth") or "sapi"
    if kind in ONLINE_SYNTHS:
        from . import online_tts
        return online_tts.make_synth(speech_cfg)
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

    def add(self, piece: Path, block: int, pause: Optional[float] = None):
        fmt, frames = read_wav(piece)
        self.add_frames(fmt, frames, block, pause)

    def add_frames(self, fmt: tuple[int, int, int], frames: bytes, block: int, pause: Optional[float] = None):
        """A piece already read (read_wav), then `pause` seconds of silence (the joiner's own when None)."""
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
        silence = int(self.rate * (self.pause if pause is None else max(0.0, pause)))
        self.w.writeframes(b"\0" * silence * self.width * self.channels)
        self.out.seconds += (n + silence) / self.rate
        self.out.clips.append(Clip(block, start, start + n / self.rate))

    @property
    def bytes_per_second(self) -> int:
        return self.rate * self.width * self.channels if self.w is not None else 0

    def close(self) -> Joined:
        if self.w is not None:
            self.w.close()
        return self.out


def _speak_blocks(synth, blocks: list[tuple[int, Block]], out: Path, work: Path,
                  tick: Callable[[], None], cancel: Optional[threading.Event],
                  pause: float = 0.35, heading_pause: Optional[float] = None) -> Joined:
    joiner = WavJoiner(out, pause)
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
            joiner.add(piece, idx, heading_pause if b.kind == HEADING and heading_pause is not None else None)
            piece.unlink(missing_ok=True)
            tick()
    finally:
        result = joiner.close()
    return result


def flat_blocks(pages: list[list[Block]]) -> list[tuple[int, Block]]:
    """(page index, block) of every block that has something to say."""
    return [(pi, b) for pi, page in enumerate(pages) for b in page
            if b.kind != PAGE_BREAK and spoken_text(b)]


# ----------------------------------------------------------------------
# Save text to audio: what is read, how it is split into files and how the files are named
# ----------------------------------------------------------------------
AUDIO_SPLITS = {
    "whole": "Do not split: one audio file",
    "chapters": "At every chapter (the main headings)",
    "headings": "At headings, up to a level you choose",
    "pages": "At every page",
    "every_pages": "Every few pages (a number you choose)",
    "paragraphs": "Every few paragraphs (a number you choose)",
    "minutes": "Every few minutes of speech (a length you choose)",
    "size": "By file size (megabytes you choose)",
    "marker": "Where a paragraph starts with a text you choose",
}
# what is read into audio
AUDIO_SCOPES = ["all", "page", "range", "selection"]
# ready-made file name patterns; {book} {n} {total} {title} {page} {date} are filled in
NAME_PATTERNS = ["{book} - {n} - {title}", "{book} - {n}", "{n} - {title}", "{book} - part {n} of {total}",
                 "{title}", "{n} {book} - {title} (page {page})"]
NAME_TOKENS = [("{book}", "the book name"), ("{n}", "the number of the file"),
               ("{total}", "how many files there are"), ("{title}", "the heading, or the first words, of the file"),
               ("{page}", "the page the file starts on"), ("{date}", "today's date")]
EXISTS = {"number": "Keep the old file; give the new one a number", "replace": "Replace it"}
# the options of save_text_audio, with their defaults
AUDIO_OPTIONS = {
    "split": "whole", "level": 3, "every_pages": 10, "every_paragraphs": 50, "minutes": 30, "size_mb": 50,
    "marker": "", "say_pages": False, "pause": 0.35, "heading_pause": 0.8, "format": "mp3", "bitrate": 64,
    "own_folder": True, "pattern": NAME_PATTERNS[0], "digits": 0, "start": 1, "exists": "number",
    "playlist": True, "tags": True, "author": "",
}
CHUNK = 500                       # with a split by time or size, long paragraphs are read in pieces of this many characters
MB = 1024 * 1024                  # a megabyte as Windows shows file sizes


@dataclass
class Unit:
    """One piece that is spoken: a paragraph (or a piece of a long one), a heading or "Page 5."."""
    page: int                     # page index in the pages that are read
    text: str
    level: int = 0                # heading level (0 = not a heading)
    cont: bool = False            # the rest of the paragraph before (a short pause between)
    say_page: bool = False        # the page announcement


@dataclass
class Part:
    """One audio file."""
    title: str
    units: list[Unit] = field(default_factory=list)


@dataclass
class AudioFile:
    path: Path
    title: str
    seconds: float
    first_page: str = ""


def choose_pages(pages: list[list[Block]], labels: Optional[list[str]], scope: str = "all", current: int = 0,
                 first: int = 1, last: int = 0, selection: str = "") -> tuple[list[list[Block]], list[str]]:
    """The pages that are read (and their print page labels): all, the current page (index), pages
    first..last (counted from 1) or the selected text (its lines are paragraphs)."""
    labels = list(labels or [str(i + 1) for i in range(len(pages))])
    labels += [str(i + 1) for i in range(len(labels), len(pages))]
    current = max(0, min(current, len(pages) - 1)) if pages else 0
    if scope == "page" and pages:
        return [pages[current]], [labels[current]]
    if scope == "range" and pages:
        a = max(1, min(int(first or 1), len(pages)))
        b = max(a, min(int(last or len(pages)), len(pages)))
        return pages[a - 1:b], labels[a - 1:b]
    if scope == "selection":
        paras = [Block(PARAGRAPH, line.strip()) for line in (selection or "").replace("\v", "\n").splitlines()
                 if line.strip()]
        return [paras], [labels[current] if labels else "1"]
    return pages, labels


def _sentences(text: str, n: int = CHUNK) -> list[str]:
    """A long text in pieces of at most about n characters, cut after a sentence where possible."""
    if len(text) <= n:
        return [text]
    import re
    sents = re.split(r"(?<=[.!?।॥;:])\s+", text)
    out, cur = [], ""
    for sent in sents:
        while len(sent) > n:                              # a "sentence" without a full stop
            cut = sent.rfind(" ", 0, n)
            cut = cut if cut > n // 3 else n
            if cur:
                out.append(cur)
                cur = ""
            out.append(sent[:cut].strip())
            sent = sent[cut:].strip()
        if cur and len(cur) + 1 + len(sent) > n:
            out.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        out.append(cur)
    return [t for t in out if t]


def audio_units(pages: list[list[Block]], labels: list[str], opts: dict) -> list[Unit]:
    """Everything that is spoken, in order."""
    o = {**AUDIO_OPTIONS, **(opts or {})}
    chunked = o["split"] in ("minutes", "size")
    out: list[Unit] = []
    for pi, page in enumerate(pages):
        said = False
        for b in with_numbers(page):
            if b.kind == PAGE_BREAK:
                continue
            text = spoken_text(b)
            if not text:
                continue
            if o["say_pages"] and not said:
                lab = labels[pi] if pi < len(labels) else str(pi + 1)
                out.append(Unit(pi, f"Page {lab}.", say_page=True))
            said = True
            if b.kind == HEADING:
                out.append(Unit(pi, text, max(1, min(6, b.level or 1))))
                continue
            for k, piece in enumerate(_sentences(text) if chunked else [text]):
                out.append(Unit(pi, piece, cont=k > 0))
    return out


def _first_words(units: list[Unit]) -> str:
    u = next((u for u in units if not u.say_page), units[0] if units else None)
    return _short(u.text, 40) if u else ""


def plan_parts(pages: list[list[Block]], labels: list[str], opts: dict, book: str = "") -> list[Part]:
    """How the text is cut into files (a split by minutes or size is cut while it is read: here
    it is one part). The title of a part is its heading, "Page 5", "Pages 1 to 10" or its first words."""
    o = {**AUDIO_OPTIONS, **(opts or {})}
    units = audio_units(pages, labels, o)
    if not units:
        return []
    split = o["split"] if o["split"] in AUDIO_SPLITS else "whole"

    def lab(pi):
        return labels[pi] if pi < len(labels) else str(pi + 1)

    if split in ("whole", "minutes", "size"):
        head = next((u.text for u in units if u.level), "")
        return [Part(book or _short(head, 60) or _first_words(units), units)]

    levels = [u.level for u in units if u.level]
    if split == "chapters":
        level = min(levels) if levels else 0
    else:
        level = max(1, min(6, int(o["level"] or 3)))
    by_heading = split in ("chapters", "headings") and any(lv and lv <= level for lv in levels)
    if split in ("chapters", "headings") and not by_heading:
        split = "pages"                                   # no headings: a file per page
    every = max(1, int(o["every_pages"] or 1))
    per = max(1, int(o["every_paragraphs"] or 1))
    marker = (o["marker"] or "").strip().lower()
    parts: list[Part] = []
    heading = ""                                         # the heading in effect
    paras = 0
    page_no = -1                                          # pages started so far (for "every_pages")
    last_page = None
    for u in units:
        new_page = u.page != last_page
        if new_page:
            page_no += 1
            last_page = u.page
        if u.level:
            heading = u.text
        title = None
        if split in ("chapters", "headings"):
            if u.level and u.level <= level:
                title = u.text
        elif split == "pages":
            if new_page:
                title = f"Page {lab(u.page)}"
        elif split == "every_pages":
            if new_page and page_no % every == 0:
                title = f"Pages {lab(u.page)}"
        elif split == "paragraphs":
            if not u.cont and not u.say_page:
                if paras % per == 0:
                    title = _short(u.text, 40) if u.level else (heading and _short(heading, 40)) or ""
                paras += 1
        elif split == "marker":
            if marker and not u.say_page and u.text.strip().lower().startswith(marker):
                title = _short(u.text, 40)
        if not parts or title is not None:
            if parts and not parts[-1].units:
                parts.pop()
            # a page announcement before a heading that starts a file goes into that file
            carry = []
            if title is not None and parts and parts[-1].units and parts[-1].units[-1].say_page \
                    and parts[-1].units[-1].page == u.page:
                carry = [parts[-1].units.pop()]
            parts.append(Part(title or "", carry))
        parts[-1].units.append(u)
    parts = [p for p in parts if p.units]
    for p in parts:
        if split == "every_pages":
            first, last = lab(p.units[0].page), lab(p.units[-1].page)
            p.title = f"Page {first}" if first == last else f"Pages {first} to {last}"
        if not p.title:
            p.title = _first_words(p.units)
    return parts


def _clean_name(text: str, n: int = 150) -> str:
    bad = '<>:"/\\|?*'
    text = "".join("_" if c in bad or ord(c) < 32 else c for c in " ".join(str(text).split()))
    text = text[:n].strip().rstrip(". ")
    return text or "part"


def file_stems(titles: list[str], book: str, pattern: str = "", digits: int = 0, start: int = 1,
               first_pages: Optional[list[str]] = None, date: str = "", total: int = 0) -> list[str]:
    """The file names (without extension) of the parts. pattern: tokens {book} {n} {total} {title}
    {page} {date}; digits: how many digits {n} has (0 = enough for the last number, at least 2).
    One part is named after the book. Names that come out the same get " (2)", " (3)" ...
    total: how many parts there are when not all of them are named (stopped early)."""
    import re
    total = max(total or 0, len(titles))
    book = _clean_name(book or "Audio", 100)
    if total == 1 and pattern in ("", NAME_PATTERNS[0], NAME_PATTERNS[1]):
        return [book]
    pattern = pattern.strip() or NAME_PATTERNS[0]
    start = int(start if start is not None else 1)
    width = int(digits) if digits else max(2, len(str(start + total - 1)))
    date = date or datetime.date.today().isoformat()
    pages = first_pages or [""] * total
    out, seen = [], {}
    for i, title in enumerate(titles):
        vals = {"book": book, "n": str(start + i).zfill(width), "total": str(total),
                "title": _safe_name(title or "", 60), "page": pages[i] if i < len(pages) else "",
                "date": date}
        name = re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1).lower(), m.group(0)), pattern)
        name = _clean_name(name)
        k = seen.get(name.lower(), 0) + 1
        seen[name.lower()] = k
        out.append(name if k == 1 else f"{name} ({k})")
    return out


def _limit_seconds(o: dict, bytes_per_second: int) -> float:
    """How many seconds go into one file (a split by minutes or by size)."""
    if o["split"] == "minutes":
        return max(1.0, float(o["minutes"] or 1)) * 60
    if o["format"] == "mp3":
        bytes_per_second = int(o["bitrate"] or 64) * 125
    return max(1.0, float(o["size_mb"] or 1) * MB * 0.98 / max(1, bytes_per_second))


def estimate_seconds(units: list[Unit], rate: int = 0, pause: float = 0.35) -> float:
    """About how long the units take to say (a guess: 14 characters a second at the normal rate)."""
    cps = 14.0 * _rate_wpm(rate or 0) / 175
    return sum(len(u.text) / cps + pause for u in units)


def preview_names(pages: list[list[Block]], labels: list[str], opts: dict, book: str,
                  rate: int = 0, limit: int = 300) -> tuple[list[str], str]:
    """(file names, a note) as the dialog shows them before anything is read."""
    o = {**AUDIO_OPTIONS, **(opts or {})}
    ext = "." + (o["format"] if o["format"] in AUDIO_FORMATS else "mp3")
    if o["split"] in ("minutes", "size"):
        units = audio_units(pages, labels, o)
        if not units:
            return [], "There is no text to read."
        bps = 22050 * 2 if o["format"] == "wav" else 0
        n = max(1, int(estimate_seconds(units, rate, float(o["pause"])) // _limit_seconds(o, bps)) + 1)
        stems = file_stems(["[title]"] * n, book, o["pattern"] if n > 1 else "", o["digits"], o["start"])
        note = (f"About {n} files (a guess: the exact number is known after reading)." if n > 1 else
                "Probably one file.")
        return [s + ext for s in stems[:limit]], note
    parts = plan_parts(pages, labels, o, book)
    if not parts:
        return [], "There is no text to read."
    stems = file_stems([p.title for p in parts], book, o["pattern"] if len(parts) > 1 else "", o["digits"],
                       o["start"], [labels[p.units[0].page] if p.units[0].page < len(labels) else "" for p in parts])
    more = f" (the first {limit} are shown)" if len(stems) > limit else ""
    return [s + ext for s in stems[:limit]], f"{len(stems)} file(s){more}."


def sample_text(pages: list[list[Block]], n: int = 160) -> str:
    """The first words of the text, to try a voice with."""
    for page in pages:
        for b in page:
            text = spoken_text(b) if b.kind != PAGE_BREAK else ""
            if len(text) > 3:
                return _sentences(text, n)[0]
    return "This is how the voice sounds."


def id3_tag(frames: dict) -> bytes:
    """An ID3v2.3 tag of text frames (TIT2 title, TALB album, TPE1 artist, TRCK track, TCON genre,
    TYER year), in UTF-16, which every player reads."""
    body = b""
    for fid, text in frames.items():
        if not text:
            continue
        data = b"\x01" + str(text).encode("utf-16")
        body += fid.encode("ascii") + len(data).to_bytes(4, "big") + b"\0\0" + data
    size = len(body)
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    return b"ID3\x03\x00\x00" + syncsafe + body


def add_id3(path: Path, frames: dict):
    data = Path(path).read_bytes()
    tmp = Path(path).with_name(Path(path).name + ".part")
    tmp.write_bytes(id3_tag(frames) + data)
    os.replace(tmp, path)


def _free_name(path: Path) -> Path:
    """path, or "name (2).mp3" ... when it exists."""
    if not path.exists():
        return path
    k = 2
    while True:
        p = path.with_name(f"{path.stem} ({k}){path.suffix}")
        if not p.exists():
            return p
        k += 1


def _place(src: Path, target: Path, exists: str) -> Path:
    if exists != "replace":
        target = _free_name(target)
    os.replace(src, target)
    return target


def save_text_audio(pages: list[list[Block]], labels: Optional[list[str]], folder: str, book: str,
                    speech_cfg: dict, opts: Optional[dict] = None, progress: Optional[ProgressFn] = None,
                    cancel: Optional[threading.Event] = None, synth_factory=make_synth,
                    report: Optional[dict] = None) -> list[Path]:
    """Save text to audio: the pages read aloud into WAV or MP3 files in folder, split and named as
    opts says (AUDIO_OPTIONS). With opts["own_folder"] and more than one file, the files go into a
    new folder named after the book. Returns the files. report: "missing" (languages without a
    voice of their own), "folder" (where the files are), "playlist".
    When stopped, the files finished so far are kept (Cancelled.files) and the one being read is
    thrown away."""
    o = {**AUDIO_OPTIONS, **(opts or {})}
    report = report if report is not None else {}
    labels = list(labels or [str(i + 1) for i in range(len(pages))])
    mp3 = o["format"] == "mp3"
    if mp3 and not mp3_available():
        raise AudioError("MP3 needs the lameenc package (pip install lameenc).")
    dynamic = o["split"] in ("minutes", "size")
    parts = plan_parts(pages, labels, o, book)
    if not parts:
        raise AudioError("There is no text to read.")
    book = _clean_name(book or "Audio", 100)
    dest = Path(folder)
    if o["own_folder"] and (dynamic or len(parts) > 1):
        dest = dest / book
    # the voice first: when it cannot be used (no key, no internet) no folder is left behind
    synth = _start(synth_factory(speech_cfg), cancel)
    try:
        dest.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=".sharada-audio-", dir=dest))
    except OSError:
        _close(synth)
        raise
    report["folder"] = dest
    ext = ".mp3" if mp3 else ".wav"
    total = sum(len(p.units) for p in parts)
    pause, hpause = float(o["pause"]), float(o["heading_pause"])
    done_units = [0]
    finished: list[AudioFile] = []

    def tick():
        done_units[0] += 1
        if progress:
            progress(done_units[0], total)

    def finish(joiner: WavJoiner, title: str, first_page: int):
        joined = joiner.close()
        if not joined.clips:
            joined.path.unlink(missing_ok=True)
            return
        path = joined.path
        if mp3:
            path = joined.path.with_suffix(".mp3")
            wav_to_mp3(joined.path, path, int(o["bitrate"]))
            joined.path.unlink(missing_ok=True)
        finished.append(AudioFile(path, title, joined.seconds,
                                  labels[first_page] if first_page < len(labels) else ""))

    def place_all() -> list[Path]:
        planned = len(finished) if dynamic else max(len(parts), len(finished))
        stems = file_stems([f.title for f in finished], book, o["pattern"] if planned > 1 else "",
                           o["digits"], o["start"], [f.first_page for f in finished], total=planned)
        out = []
        n0 = int(o["start"] or 1)
        for i, (f, stem) in enumerate(zip(finished, stems)):
            target = _place(f.path, dest / (stem + ext), o["exists"])
            if mp3 and o["tags"]:
                add_id3(target, {"TIT2": f.title if len(finished) > 1 else book, "TALB": book,
                                 "TPE1": o["author"], "TRCK": f"{n0 + i}/{n0 + planned - 1}",
                                 "TCON": "Speech", "TYER": str(datetime.date.today().year)})
            out.append(target)
        if o["playlist"] and len(out) > 1:
            lines = ["#EXTM3U"] + [f"#EXTINF:{int(round(f.seconds))},{f.title}\n{p.name}"
                                   for f, p in zip(finished, out)]
            pl = dest / f"{book}.m3u8"
            tmp = dest / f"{book}.m3u8.part"
            tmp.write_text("\n".join(lines) + "\n", "utf-8")
            report["playlist"] = _place(tmp, pl, o["exists"])
        return out

    try:
        heading = ""
        for part in parts:
            joiner: Optional[WavJoiner] = None
            title, first_page = part.title, part.units[0].page
            for i, u in enumerate(part.units):
                if cancel is not None and cancel.is_set():
                    raise Cancelled("stopped")
                if u.level:
                    heading = u.text
                piece = work / "piece.wav"
                synth.for_text(u.text)
                synth.to_wav(u.text, piece)
                fmt, frames = read_wav(piece)
                piece.unlink(missing_ok=True)
                seconds = len(frames) / max(1, fmt[1] * fmt[2]) / max(1, fmt[0])
                if dynamic and joiner is not None and joiner.out.clips and \
                        joiner.out.seconds + seconds > _limit_seconds(o, joiner.bytes_per_second):
                    finish(joiner, title, first_page)
                    joiner = None
                if joiner is None:
                    joiner = WavJoiner(work / f"part{len(finished) + 1:05d}.wav", pause)
                    if dynamic:
                        title = _short(heading, 40) if heading else _first_words(part.units[i:])
                        first_page = u.page
                nxt = part.units[i + 1] if i + 1 < len(part.units) else None
                gap = hpause if u.level else (0.15 if nxt is not None and nxt.cont else pause)
                joiner.add_frames(fmt, frames, i, gap)
                tick()
            if joiner is not None:
                finish(joiner, title, first_page)
    except BaseException as exc:
        # stopped, or the voice failed: the files finished so far are kept
        try:
            exc.files = place_all() if finished else []   # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            log.exception("keeping the finished files failed")
        _say_kept(synth, exc)
        raise
    else:
        out = place_all()
        _forget(synth)
        return out
    finally:
        _close(synth)
        _say_missing(synth, report)
        shutil.rmtree(work, ignore_errors=True)


def _safe_name(text: str, n: int = 40) -> str:
    """A heading as part of a file name (no characters Windows refuses)."""
    bad = '<>:"/\\|?*'
    text = "".join("_" if c in bad or ord(c) < 32 else c for c in " ".join(text.split()))
    return _short(text, n).rstrip(". ").replace("...", "") or "part"


def save_audio(pages: list[list[Block]], path: str, speech_cfg: dict, per_page: bool = False,
               progress: Optional[ProgressFn] = None, cancel: Optional[threading.Event] = None,
               synth_factory=make_synth, report: Optional[dict] = None, split: str = "",
               bitrate: int = 64) -> list[Path]:
    """The pages read aloud into audio files named after path (WAV or MP3 by its extension), in
    path's folder: split "whole" (one file), "pages" ("<name> - page 001.mp3") or "headings"
    ("<name> - 001 <heading>.mp3"). per_page=True is split="pages". (save_text_audio has more.)"""
    split = split or ("pages" if per_page else "whole")
    out = Path(path)
    pattern = {"pages": "{book} - page {n}", "headings": "{book} - {n} {title}"}.get(split, "{book}")
    opts = {"split": split if split in ("pages", "headings") else "whole", "level": 3,
            "format": "mp3" if out.suffix.lower() == ".mp3" else "wav", "bitrate": bitrate,
            "own_folder": False, "pattern": pattern, "digits": 3, "exists": "replace",
            "playlist": False, "tags": False}
    return save_text_audio(pages, None, str(out.parent), out.stem, speech_cfg, opts, progress, cancel,
                           synth_factory, report)


def _close(synth):
    close = getattr(synth, "close", None)
    if close:
        try:
            close()
        except Exception:  # noqa: BLE001
            log.debug("closing the voice failed", exc_info=True)


def _forget(synth):
    """The book is finished: the pieces an online voice kept for it are not needed any more."""
    forget = getattr(synth, "forget", None)
    if forget:
        forget()


def _say_kept(synth, exc: BaseException):
    """exc.pieces: how many pieces an online voice has read and kept for the next try."""
    try:
        exc.pieces = len(getattr(synth, "used", ()) or ())   # type: ignore[attr-defined]
    except AttributeError:
        pass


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


def sections(pages: list[list[Block]], max_level=3, page_labels: Optional[list[str]] = None,
             level: Optional[int] = None) -> list[Section]:
    """How the book is cut into sections (each: an entry in the player's navigation and its own audio
    file). max_level: a heading level (1-6) or a key of SPLITS.
    By headings: a section starts at every heading up to that level (levels 1-3 by default: chapter,
    section, subsection; deeper headings stay in the text without making hundreds of small files);
    text before the first heading is its own section. A book without such headings gets one section
    per page ("Page 3").
    "pages": a section starts at every print page and at every heading up to level 3, so every page
    is its own audio file and the headings stay in the navigation; a page that does not start with a
    heading is called "Page 3" and sits under the heading before it.
    "chapters": the highest level of heading the book has (level 1, or 2 when it has no level 1).
    level: the heading level of "headings" and "pages" (instead of 3)."""
    by_page = max_level == "pages"
    labels = page_labels or []
    if max_level == "chapters":
        found = [b.level or 1 for page in pages for b in page if b.kind == HEADING and spoken_text(b)]
        max_level = min(found) if found else 1
    elif isinstance(max_level, str):
        max_level = level or SPLIT_LEVELS.get(max_level, 3)

    def page_name(pi):
        return f"Page {labels[pi] if pi < len(labels) and labels[pi] else pi + 1}"

    flat = [(pi, b) for pi, page in enumerate(pages) for b in with_numbers(page)
            if b.kind != PAGE_BREAK and spoken_text(b)]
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
    return html.escape(xml_text(text), quote=True)


def _content_html(title: str, lang: str, secs: list[Section]) -> str:
    body = []
    for si, s in enumerate(secs, 1):
        for bid, _pi, b in s.items:
            if b.kind == HEADING:
                lv = s.level if bid == s.items[0][0] else max(1, min(6, b.level or 1))
                body.append(f'<h{lv} id="t{bid}">{_x(b.text.strip())}</h{lv}>')
            elif b.kind == LIST_ITEM:
                bullet = "" if re.match(r"\s*\d+[.)]\s", b.text) else "&#8226; "
                body.append(f'<p id="t{bid}">{bullet}{_x(b.text)}</p>')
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
         narrator: str, generator: str, page_labels: list[str], page_first: dict,
         meta_extra: Optional[dict] = None) -> str:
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
    extra = {k: v for k, v in (meta_extra or {}).items() if v}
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
    meta.update(extra)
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
                 split: str = "headings", audio_format: str = "wav", bitrate: int = 64,
                 level: int = 3, author: str = "", publisher: str = "", identifier: str = "",
                 page_numbers: bool = True, pause: float = 0.35, heading_pause: Optional[float] = None,
                 make_zip: bool = False) -> Path:
    """Writes a DAISY 2.02 book (text and audio) into folder (made empty first). Returns the
    folder. Open ncc.html in a DAISY player (for example AMIS, Victor Reader, Dolphin EasyReader).
    split: a key of SPLITS (how the book is cut into sections), level: the heading level of
    "headings" and "pages"; audio_format: "wav" or "mp3"; author, publisher, identifier (an ISBN, or
    "" for a made-up one): the book's details; page_numbers: the print pages in the navigation;
    pause / heading_pause: seconds of silence after a paragraph / a heading; make_zip: also
    "<folder>.zip" (report["zip"])."""
    if split == "all_headings":                          # the older choice
        split, level = "headings", 6
    secs = sections(pages, split if split in SPLITS else "headings", page_labels, level=level)
    if not secs:
        raise AudioError("There is no text to read.")
    mp3 = audio_format == "mp3"
    if mp3 and not mp3_available():
        raise AudioError("MP3 needs the lameenc package (pip install lameenc).")
    out = Path(folder)
    if out.exists() and any(out.iterdir()):
        raise AudioError(f"The folder {out} is not empty. Choose a new or empty folder for the book.")
    labels = page_labels or [str(i + 1) for i in range(len(pages))]
    total_items = sum(len(s.items) for s in secs)
    # the voice first: when it cannot be used (no key, no internet) no folder is left behind
    synth = _start(synth_factory(speech_cfg), cancel)
    created = not out.exists()
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        _close(synth)
        raise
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
                joined = _speak_blocks(synth, [(bid, b) for bid, _pi, b in s.items], wav, Path(tmp), tick, cancel,
                                       pause, heading_pause)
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
                    if page_numbers:
                        page_first.setdefault(pi, bid)
                (out / smil).write_text(_smil(si, joined, elapsed, generator), "utf-8")
                elapsed += joined.seconds
                files += [smil, joined.path.name]
        secs = [s for s in secs if s.items]
        (out / "content.html").write_text(_content_html(title, lang, secs), "utf-8")
        meta = {"dc:creator": author.strip(), "dc:publisher": publisher.strip(),
                "dc:identifier": identifier.strip()}
        if not page_numbers:
            meta["ncc:maxPageNormal"] = "0"
        (out / "ncc.html").write_text(_ncc(title, lang, secs, smil_of, elapsed, files,
                                           getattr(synth, "name", "Windows voice"), generator,
                                           labels, page_first, meta), "utf-8")
    except BaseException as exc:
        for p in out.iterdir():                          # never leave half a book
            p.unlink(missing_ok=True)
        if created:
            out.rmdir()
        _say_kept(synth, exc)
        raise
    else:
        _forget(synth)
    finally:
        _close(synth)
    _say_missing(synth, report)
    log.info("DAISY book %s: %d sections, %s", out, len(secs), clock(elapsed))
    if make_zip:
        z = zip_folder(out)
        if report is not None:
            report["zip"] = z
    return out


def zip_folder(folder: Path) -> Path:
    """<folder>.zip next to the folder (another name when that exists), with the folder in it."""
    import zipfile
    folder = Path(folder)
    target = _free_name(folder.with_name(folder.name + ".zip"))
    tmp = target.with_name(target.name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.iterdir()):
            if p.is_file():
                # audio is already compressed (MP3) or compresses little: store it
                kind = zipfile.ZIP_STORED if p.suffix.lower() in (".mp3", ".wav") else zipfile.ZIP_DEFLATED
                z.write(p, f"{folder.name}/{p.name}", compress_type=kind)
    os.replace(tmp, target)
    return target
