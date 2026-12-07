"""Text to speech into files: audio (WAV) and DAISY 2.02 talking books (full text and full audio).

Every paragraph is spoken on its own into a small WAV file with a Windows (SAPI) voice; the pieces
are joined with Python's wave module. So the start and end of every paragraph in the audio are
known exactly, which is what a DAISY book needs to show the text that is being read.

DAISY 2.02 book layout (one folder):
    ncc.html        navigation: headings (sections) and the print pages
    content.html    the whole text, every paragraph with an id
    s001.smil ...   one per section: for every paragraph, its text id and its clip in the audio
    s001.wav ...    the audio of every section
"""
from __future__ import annotations

import datetime
import html
import logging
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
        with wave.open(str(piece), "rb") as r:
            if self.w is None:
                self.w = wave.open(str(self.out.path), "wb")
                self.w.setparams(r.getparams())
                self.rate, self.width, self.channels = r.getframerate(), r.getsampwidth(), r.getnchannels()
            frames = r.readframes(r.getnframes())
            n = r.getnframes()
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


def save_audio(pages: list[list[Block]], path: str, speech_cfg: dict, per_page: bool = False,
               progress: Optional[ProgressFn] = None, cancel: Optional[threading.Event] = None,
               synth_factory=SapiSynth, report: Optional[dict] = None) -> list[Path]:
    """The pages read aloud into WAV: one file, or one per page ("<name> - page 001.wav").
    report["missing"]: the languages that had no voice of their own."""
    items = flat_blocks(pages)
    if not items:
        raise AudioError("There is no text to read.")
    out = Path(path)
    synth = synth_factory(speech_cfg)
    done = [0]

    def tick():
        done[0] += 1
        if progress:
            progress(done[0], len(items))

    files: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="sharada_audio_") as tmp:
        groups = ([(pi, [(i, b) for i, (p, b) in enumerate(items) if p == pi]) for pi in range(len(pages))]
                  if per_page else [(None, list(enumerate(b for _, b in items)))])
        for pi, group in groups:
            if not group:
                continue
            target = out if pi is None else out.with_name(f"{out.stem} - page {pi + 1:03d}{out.suffix}")
            _speak_blocks(synth, group, target, Path(tmp), tick, cancel)
            files.append(target)
    _say_missing(synth, report)
    return files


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


def sections(pages: list[list[Block]], max_level: int = 3) -> list[Section]:
    """A section starts at every heading up to max_level; text before the first heading is its own
    section. A book without headings gets one section per page ("Page 3")."""
    # Levels 1-3 (chapter, section, subsection): each becomes an entry in the player's navigation and
    # its own audio file; deeper headings stay in the text without making hundreds of small files.
    flat = [(pi, b) for pi, page in enumerate(pages) for b in page if b.kind != PAGE_BREAK and spoken_text(b)]
    has_headings = any(b.kind == HEADING and (b.level or 1) <= max_level for _, b in flat)
    out: list[Section] = []
    for bid, (pi, b) in enumerate(flat):
        starts = (b.kind == HEADING and (b.level or 1) <= max_level) if has_headings else \
            (not out or out[-1].items[-1][1] != pi)
        if starts or not out:
            if b.kind == HEADING:
                out.append(Section(b.text.strip(), max(1, min(6, b.level or 1)), []))
            elif has_headings:
                out.append(Section(_short(spoken_text(b)), 1, []))
            else:
                out.append(Section(f"Page {pi + 1}", 1, []))
        out[-1].items.append((bid, pi, b))
    _fix_levels(out)
    return out


def _fix_levels(secs: list[Section]):
    """DAISY wants the first section at level 1 and no level skipped (h1 then h3 is not allowed)."""
    prev = 0
    for s in secs:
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
                 cancel: Optional[threading.Event] = None, synth_factory=SapiSynth,
                 generator: str = "Sharada Reader", report: Optional[dict] = None) -> Path:
    """Writes a DAISY 2.02 book (text and audio) into folder (made empty first). Returns the
    folder. Open ncc.html in a DAISY player (for example AMIS, Victor Reader, Dolphin EasyReader)."""
    secs = sections(pages)
    if not secs:
        raise AudioError("There is no text to read.")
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
                wav = out / f"s{si:03d}.wav"
                smil = f"s{si:03d}.smil"
                joined = _speak_blocks(synth, [(bid, b) for bid, _pi, b in s.items], wav, Path(tmp), tick, cancel)
                spoken = {c.block for c in joined.clips}
                s.items = [it for it in s.items if it[0] in spoken]
                for bid, pi, _b in s.items:
                    smil_of[bid] = smil
                    page_first.setdefault(pi, bid)
                (out / smil).write_text(_smil(si, joined, elapsed, generator), "utf-8")
                elapsed += joined.seconds
                files += [smil, wav.name]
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
    _say_missing(synth, report)
    log.info("DAISY book %s: %d sections, %s", out, len(secs), clock(elapsed))
    return out
