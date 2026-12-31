"""Convert documents from one format into another with pandoc (File, Convert file; and the
"Convert with Sharada Reader" entry of the Windows right-click menu).

Pandoc (pandoc.org, GPL) is a separate program. Sharada Reader uses the copy that came with it
(<program>\\pandoc), one it downloaded before (<data>\\pandoc), the one the user chose in the
dialog, or one installed on the computer (the PATH, %LOCALAPPDATA%\\Pandoc, Program Files).
When none is found, it offers to download the official Windows build from pandoc's releases on
GitHub; the file is checked against the SHA-256 GitHub publishes for it.

Plain text and PDF are read by Sharada Reader itself (pandoc reads neither) and handed to pandoc
as HTML. Text can be transliterated into another script on the way (translit.py): pandoc writes
the document as its JSON tree, the words are transliterated, and pandoc writes the result.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .config import APP_VERSION, PROGRAM_DIR, portable_dir

log = logging.getLogger(__name__)

PANDOC_API = "https://api.github.com/repos/jgm/pandoc/releases/latest"
PANDOC_PAGE = "https://pandoc.org/installing.html"
USER_AGENT = f"SharadaReader/{APP_VERSION} (pandoc download)"
EXE = "pandoc.exe" if sys.platform == "win32" else "pandoc"
TIMEOUT = 600                       # seconds one conversion may take


class ConvertError(Exception):
    pass


class ConvertCancelled(ConvertError):
    pass


# Formats Sharada Reader can write with pandoc: key, description, extension, pandoc writer,
# extra arguments. The order is the order of the list in the dialog and the right-click menu.
OUTPUTS = [
    ("docx", "Word document (*.docx)", ".docx", "docx", []),
    ("txt", "Plain text (*.txt)", ".txt", "plain", ["--wrap=none"]),
    ("rtf", "Rich Text Format (*.rtf)", ".rtf", "rtf", ["-s"]),
    ("odt", "OpenDocument text (*.odt)", ".odt", "odt", []),
    ("html", "Web page (*.html)", ".html", "html5", ["-s", "@embed"]),
    ("md", "Markdown (*.md)", ".md", "markdown", ["--wrap=none", "@media"]),
    ("tex", "LaTeX (*.tex)", ".tex", "latex", ["-s", "@media"]),
    ("epub", "EPUB e-book (*.epub)", ".epub", "epub3", []),
    ("rst", "reStructuredText (*.rst)", ".rst", "rst", ["--wrap=none", "@media"]),
    ("org", "Org mode (*.org)", ".org", "org", ["--wrap=none", "@media"]),
    ("adoc", "AsciiDoc (*.adoc)", ".adoc", "asciidoc", ["--wrap=none", "@media"]),
    ("typ", "Typst (*.typ)", ".typ", "typst", ["--wrap=none", "@media"]),
    ("xml", "DocBook (*.xml)", ".xml", "docbook5", ["-s"]),
    ("wiki", "MediaWiki (*.wiki)", ".wiki", "mediawiki", ["--wrap=none"]),
]
OUTPUT_KEYS = [o[0] for o in OUTPUTS]
# the formats on the right-click menu (the rest are in the dialog)
MENU_FORMATS = ["docx", "txt", "rtf", "html", "md", "odt", "tex", "epub"]

# Files pandoc reads, by extension; "text" and "pdf" are read by Sharada Reader.
INPUTS = {
    ".docx": "docx", ".docm": "docx", ".dotx": "docx",
    ".odt": "odt", ".rtf": "rtf", ".epub": "epub",
    ".html": "html", ".htm": "html", ".xhtml": "html",
    ".md": "markdown", ".markdown": "markdown",
    ".tex": "latex", ".latex": "latex", ".ltx": "latex",
    ".rst": "rst", ".org": "org", ".typ": "typst", ".textile": "textile",
    ".wiki": "mediawiki", ".mediawiki": "mediawiki", ".ipynb": "ipynb",
    ".csv": "csv", ".tsv": "tsv", ".fb2": "fb2", ".dbk": "docbook", ".xml": "docbook",
    ".opml": "opml", ".muse": "muse", ".t2t": "t2t",
    ".txt": "text", ".text": "text", ".log": "text",
    ".pdf": "pdf",
}
# pandoc version that added each reader (an older pandoc on the computer may lack some)
_READER_SINCE = {"typst": (3, 1, 2), "csv": (2, 9, 2), "tsv": (3, 0), "rtf": (2, 14)}


def input_extensions() -> list[str]:
    return sorted(INPUTS)


def can_convert(path: str) -> bool:
    return Path(path).suffix.lower() in INPUTS


def output(key: str):
    for o in OUTPUTS:
        if o[0] == key:
            return o
    raise ConvertError(f"Unknown format: {key}")


def open_wildcard() -> str:
    pattern = ";".join("*" + e for e in input_extensions())
    return f"Documents ({pattern})|{pattern}|All files (*.*)|*.*"


# ---------------------------------------------------------------- finding and getting pandoc

def downloaded_dir() -> Path:
    return portable_dir() / "pandoc"


def candidates(configured: str = "") -> list[Path]:
    """Where pandoc may be, in the order they are tried."""
    out: list[Path] = []
    if configured:
        p = Path(configured)
        out.append(p / EXE if p.is_dir() else p)
    env = os.environ.get("SHARADA_PANDOC")              # the tests' pandoc
    if env:
        out.append(Path(env))
    out.append(PROGRAM_DIR / "pandoc" / EXE)               # bundled by the installer
    out.append(PROGRAM_DIR / "data" / "pandoc" / EXE)
    out.append(downloaded_dir() / EXE)                     # downloaded by Sharada Reader
    found = shutil.which("pandoc")
    if found:
        out.append(Path(found))
    for var, sub in (("LOCALAPPDATA", "Pandoc"), ("ProgramFiles", "Pandoc"),
                     ("ProgramFiles(x86)", "Pandoc")):
        base = os.environ.get(var)
        if base:
            out.append(Path(base) / sub / EXE)
    seen, unique = set(), []
    for p in out:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def find_pandoc(configured: str = "") -> Optional[Path]:
    for p in candidates(configured):
        if p.is_file():
            return p
    return None


def _no_window() -> int:
    return 0x08000000 if sys.platform == "win32" else 0         # CREATE_NO_WINDOW


_versions: dict[str, tuple[int, ...]] = {}


def pandoc_version(exe: Path) -> tuple[int, ...]:
    """(3, 1, 3) for pandoc 3.1.3; () when it does not run."""
    key = str(exe)
    if key not in _versions:
        try:
            out = subprocess.run([str(exe), "--version"], capture_output=True, timeout=30,
                                 stdin=subprocess.DEVNULL,
                                 creationflags=_no_window()).stdout.decode("utf-8", "replace")
            m = re.search(r"pandoc(?:\.exe)?\s+(\d+(?:\.\d+)*)", out)
            _versions[key] = tuple(int(x) for x in m.group(1).split(".")) if m else ()
        except (OSError, subprocess.SubprocessError):
            _versions[key] = ()
    return _versions[key]


@dataclass
class PandocRelease:
    version: str
    name: str
    url: str
    size: int = 0
    sha256: str = ""


def _asset_pattern() -> str:
    return r"pandoc-[\d.]+-windows-x86_64\.zip"


def parse_pandoc_release(data: dict) -> PandocRelease:
    tag = str(data.get("tag_name") or "")
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if re.fullmatch(_asset_pattern(), name) and url.startswith("https://github.com/"):
            digest = str(asset.get("digest") or "")
            return PandocRelease(tag, name, url, int(asset.get("size") or 0),
                                 digest[7:].lower() if digest.lower().startswith("sha256:")
                                 else "")
    raise ConvertError(f"Pandoc {tag} has no Windows download on GitHub.")


def latest_pandoc(timeout: int = 20) -> PandocRelease:
    req = urllib.request.Request(PANDOC_API, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except OSError as exc:
        raise ConvertError(f"GitHub could not be reached: {exc}") from exc
    except ValueError as exc:
        raise ConvertError("GitHub sent an answer that could not be read.") from exc
    return parse_pandoc_release(data)


def download_pandoc(progress: Optional[Callable[[int, int], None]] = None,
                    cancel: Optional[threading.Event] = None, timeout: int = 60) -> Path:
    """Download the official Windows pandoc into <data>\\pandoc and return pandoc.exe."""
    if sys.platform != "win32":
        raise ConvertError("Install pandoc with your system's package manager.")
    rel = latest_pandoc()
    if not rel.sha256:
        raise ConvertError("GitHub gave no checksum for the pandoc download, so it was not "
                           "downloaded. Install pandoc from pandoc.org instead.")
    buf = io.BytesIO()
    sha = hashlib.sha256()
    req = urllib.request.Request(rel.url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or rel.size or 0)
            while True:
                if cancel is not None and cancel.is_set():
                    raise ConvertCancelled("The download was stopped.")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                buf.write(chunk)
                sha.update(chunk)
                if progress:
                    progress(buf.tell(), total)
    except OSError as exc:
        raise ConvertError(f"The download failed: {exc}") from exc
    if sha.hexdigest() != rel.sha256:
        raise ConvertError("The downloaded file is not the one on GitHub (its SHA-256 differs).")
    dest = downloaded_dir()
    tmp = dest.with_name("pandoc.part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(buf) as z:
            for info in z.infolist():
                name = Path(info.filename).name        # pandoc-3.x/pandoc.exe -> pandoc.exe
                if info.is_dir() or not name or name.startswith("."):
                    continue
                with z.open(info) as src, open(tmp / name, "wb") as out:
                    shutil.copyfileobj(src, out)
        if not (tmp / EXE).is_file():
            raise ConvertError("The pandoc download holds no pandoc.exe.")
        shutil.rmtree(dest, ignore_errors=True)
        tmp.replace(dest)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ConvertError(f"The pandoc download could not be unpacked: {exc}") from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _versions.pop(str(dest / EXE), None)
    log.info("downloaded %s (%s) into %s", rel.name, rel.version, dest)
    return dest / EXE


# ---------------------------------------------------------------- conversion

def output_path(src: str, fmt: str, folder: str = "") -> Path:
    """<folder or the source's folder>\\<name>.<ext>; "name (2).ext" when that exists."""
    ext = output(fmt)[2]
    p = Path(src)
    base = Path(folder) if folder else p.parent
    dest = base / (p.stem + ext)
    n = 2
    while dest.exists() or dest.resolve() == p.resolve():
        dest = base / f"{p.stem} ({n}){ext}"
        n += 1
    return dest


def _text_to_html(text: str, title: str) -> str:
    """Plain text as HTML: an empty line ends a paragraph, a line break stays a line break."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").translate(
        str.maketrans({"\v": "\n", "\f": "\n\n", " ": "\n", " ": "\n\n"}))
    paras = [p for p in re.split(r"\n[ \t]*\n+", text) if p.strip()]
    body = "\n".join("<p>" + "<br>\n".join(html.escape(line) for line in p.strip("\n").split("\n"))
                     + "</p>" for p in paras)
    # no <title>: pandoc would make it the document's title, a heading at the top of the result
    return f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"></head>\n<body>\n{body}\n</body></html>\n'


def _decode(data: bytes) -> str:
    try:
        from . import native
        return native.lib().decode_text(data)
    except Exception:                                     # noqa: BLE001 - library missing
        for enc in ("utf-8-sig", "utf-16"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                pass
        return data.decode("cp1252", "replace")


def _pdf_to_html(src: Path, dest: Path, config) -> int:
    """A PDF's text as HTML (read by Sharada Reader). Returns how many pages have no text
    (scans that need OCR first)."""
    from . import exporters, importers
    doc = importers.load_document(str(src), config)
    try:
        pages, empty = [], 0
        for i in range(doc.page_count):
            page = doc.ensure_page(i)
            if page.needs_ocr or not page.text().strip():
                empty += 1
            pages.append(list(page.blocks or []))
        notes = dict(doc.footnotes)
        for p in doc.pages:
            notes.update(p.notes)
        exporters.export(pages, str(dest), "html", doc.title, config, notes=notes)
    finally:
        doc.close()
    page = dest.read_text("utf-8")                # pandoc would put the <title> on top
    dest.write_text(re.sub(r"<title>.*?</title>", "", page, count=1, flags=re.S), "utf-8")
    return empty


_INDIC_U = re.compile(r"\\u(?:2[3-9]\d\d|3[0-5]\d\d)\b")      # U+0900-U+0DFF in RTF


def _rtf_indic_font(path: Path, font: str):
    """Pandoc's RTF names only Helvetica, which has no Indian letters: Word then shows boxes or
    a font of its own choice. With Indian-script text the main font is the one for Indian
    scripts of Tools, Preferences, Saving (Nirmala UI)."""
    data = path.read_text("latin-1")
    if not _INDIC_U.search(data):
        return
    head, sep, rest = data.partition("{\\fonttbl")
    if sep:
        rest = re.sub(r"\\f0 ([^;{}]*?)Helvetica;", lambda m: f"\\f0 {m.group(1)}{font};",
                      rest, count=1)
        path.write_text(head + sep + rest, "latin-1")


# fontspec's name of each script (it picks the font's rules for joining the letters)
_FONTSPEC = {"devanagari": "Devanagari", "kannada": "Kannada", "telugu": "Telugu",
             "tamil": "Tamil", "malayalam": "Malayalam", "bengali": "Bengali",
             "gujarati": "Gujarati", "gurmukhi": "Gurmukhi", "oriya": "Oriya"}


def _tex_font_args(tex: str, font: str) -> list[str]:
    """Arguments that give a LaTeX file with Indian-script text a font that has the letters:
    LaTeX's own font has none, so XeLaTeX made pages with the Indian words missing. [] when
    the text needs none."""
    from .translit import detect
    script = _FONTSPEC.get(detect(tex) or "")
    if not script:
        return []
    return ["-V", f"mainfont={font}", "-V", f"mainfontoptions=Script={script}"]


def _transliterate_tree(node, target: str, source: str, digits: bool):
    """Transliterate the words of a pandoc JSON tree in place (code and raw text stay)."""
    from .translit import transliterate
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            t = n.get("t")
            if t == "Str" and isinstance(n.get("c"), str):
                n["c"] = transliterate(n["c"], target, source, digits)
            elif t in ("Code", "CodeBlock", "RawInline", "RawBlock", "Math"):
                continue
            else:
                stack.extend(n.values())
        elif isinstance(n, list):
            stack.extend(n)


class _Runner:
    def __init__(self, exe: Path, cancel: Optional[threading.Event], cwd: str):
        self.exe, self.cancel, self.cwd = exe, cancel, cwd

    def run(self, args: list[str], data: bytes | None = None) -> bytes:
        cmd = [str(self.exe), *args]
        log.info("pandoc %s", " ".join(args))
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if data is not None else
                                    subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, cwd=self.cwd,
                                    creationflags=_no_window())
        except OSError as exc:
            raise ConvertError(f"Pandoc could not be started: {exc}") from exc
        result: dict = {}

        def talk():
            try:
                result["out"], result["err"] = proc.communicate(data)
            except Exception as exc:                       # noqa: BLE001
                result["exc"] = exc

        t = threading.Thread(target=talk, daemon=True)
        t.start()
        start = time.monotonic()
        while t.is_alive():
            t.join(0.1)
            if self.cancel is not None and self.cancel.is_set():
                proc.kill()
                t.join()
                raise ConvertCancelled("The conversion was stopped.")
            if time.monotonic() - start > TIMEOUT:
                proc.kill()
                t.join()
                raise ConvertError("Pandoc took too long and was stopped.")
        if "exc" in result:
            raise ConvertError(f"Pandoc failed: {result['exc']}")
        err = result.get("err", b"").decode("utf-8", "replace").strip()
        if proc.returncode:
            raise ConvertError(_explain(err) or f"Pandoc stopped with error {proc.returncode}.")
        if err:
            log.info("pandoc said: %s", err[:2000])
        return result.get("out", b"")


def _explain(err: str) -> str:
    """Pandoc's message, without the lines meant for programmers."""
    lines = [ln for ln in err.splitlines() if ln.strip() and not ln.startswith("CallStack")
             and "HasCallStack" not in ln]
    return "\n".join(lines[:8])


def convert(src: str, fmt: str, dest: str | None = None, config=None, pandoc: str | Path = "",
            translit_to: str = "", translit_from: str = "auto", translit_digits: bool = False,
            progress: Optional[Callable[..., None]] = None,
            cancel: Optional[threading.Event] = None) -> tuple[Path, list[str]]:
    """Convert src into fmt (a key of OUTPUTS). Returns the file written and notes for the user
    (such as pages that had no text). dest defaults to output_path(src, fmt)."""
    srcp = Path(src)
    if not srcp.is_file():
        raise ConvertError(f"File not found: {src}")
    reader = INPUTS.get(srcp.suffix.lower())
    if reader is None:
        raise ConvertError(f"Files of the type {srcp.suffix or '(none)'} cannot be converted.")
    key, _, ext, writer, extra = output(fmt)
    exe = Path(pandoc) if pandoc else find_pandoc()
    if exe is None or not Path(exe).is_file():
        raise ConvertError("Pandoc was not found.")
    version = pandoc_version(Path(exe))
    since = _READER_SINCE.get(reader)
    if since and version and version < since:
        raise ConvertError(f"This pandoc ({'.'.join(map(str, version))}) cannot read "
                           f"{srcp.suffix} files. A newer pandoc can.")
    destp = Path(dest) if dest else output_path(src, fmt)
    notes: list[str] = []
    run = _Runner(Path(exe), cancel, str(srcp.parent))

    def step(msg):
        if progress:
            progress(0, 0, msg)

    with tempfile.TemporaryDirectory(prefix="sharada-convert-") as tmp:
        inp, read_as = str(srcp), reader
        if reader == "text":
            step("Reading the text")
            page = Path(tmp) / "text.html"
            page.write_text(_text_to_html(_decode(srcp.read_bytes()), srcp.stem), "utf-8")
            inp, read_as = str(page), "html"
        elif reader == "pdf":
            if config is None:
                raise ConvertError("PDF files need Sharada Reader's settings.")
            step("Reading the PDF")
            page = Path(tmp) / "pdf.html"
            empty = _pdf_to_html(srcp, page, config)
            if empty:
                notes.append(f"Pages with no text: {empty}. If they are scanned pages, open "
                             "the PDF in Sharada Reader, recognise their text and save it to "
                             "keep that text.")
            inp, read_as = str(page), "html"
        if cancel is not None and cancel.is_set():
            raise ConvertCancelled("The conversion was stopped.")
        args = []
        for a in extra:
            if a == "@embed":
                args.append("--embed-resources" if version >= (2, 19) else "--self-contained")
            elif a == "@media":
                if read_as in ("docx", "odt", "epub"):
                    args.append(f"--extract-media={destp.stem} files")
            else:
                args.append(a)
        if key in ("html", "epub", "xml") or (key == "tex"):
            args.append(f"--metadata=pagetitle:{srcp.stem}")
        args += [f"--resource-path={srcp.parent}"]
        tmp_out = destp.with_name(destp.name + ".sharadareader-tmp")
        try:
            if translit_to:
                step("Reading the document")
                tree = json.loads(run.run(["-f", read_as, "-t", "json", inp]).decode("utf-8"))
                step("Transliterating")
                _transliterate_tree(tree, translit_to, translit_from or "auto", translit_digits)
                data = json.dumps(tree, ensure_ascii=False).encode("utf-8")
                source = ["-f", "json"]
            else:
                data, source = None, ["-f", read_as, inp]
            step("Writing " + destp.name)

            def write(*more):
                run.run([*source, "-t", writer, *args, *more, "-o", str(tmp_out)], data)
                if not tmp_out.is_file():
                    raise ConvertError("Pandoc wrote no file.")

            write()
            font = ((config or {}).get("export", {}) if hasattr(config, "get") else {}
                    ).get("complex_script_font") or "Nirmala UI"
            if key == "txt":                        # Windows line ends, like Save as text
                text = tmp_out.read_bytes().decode("utf-8", "replace")
                tmp_out.write_bytes(text.replace("\r\n", "\n").replace("\n", "\r\n")
                                    .encode("utf-8"))
            if key == "rtf":
                _rtf_indic_font(tmp_out, font)
            if key == "tex":
                more = _tex_font_args(tmp_out.read_text("utf-8", "replace"), font)
                if more:
                    write(*more)
            os.replace(tmp_out, destp)
        finally:
            if tmp_out.exists():
                try:
                    tmp_out.unlink()
                except OSError:
                    pass
    log.info("converted %s into %s", src, destp)
    return destp, notes
