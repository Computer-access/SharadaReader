"""Converting text files from one format to another with Pandoc (https://pandoc.org).

Pandoc is a separate program. Sharada Reader uses the copy installed on the computer: the one
chosen in Preferences, else the one Windows finds on the PATH, else the usual install folders.

    convert(Path("notes.docx"), "txt")  -> Path("notes.txt")

Plain text has no Pandoc reader, so a .txt file is first turned into simple HTML (paragraphs at
blank lines, line breaks kept), which every Pandoc version reads.
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# extension -> (Pandoc reader, name shown to people)
READERS = {
    ".txt": ("txt", "Plain text"), ".text": ("txt", "Plain text"),
    ".docx": ("docx", "Word document"), ".odt": ("odt", "OpenDocument text"),
    ".rtf": ("rtf", "Rich Text Format"),
    ".md": ("markdown", "Markdown"), ".markdown": ("markdown", "Markdown"),
    ".html": ("html", "Web page"), ".htm": ("html", "Web page"), ".xhtml": ("html", "Web page"),
    ".tex": ("latex", "LaTeX"), ".latex": ("latex", "LaTeX"),
    ".epub": ("epub", "EPUB book"), ".rst": ("rst", "reStructuredText"),
    ".org": ("org", "Org mode"), ".textile": ("textile", "Textile"),
    ".fb2": ("fb2", "FictionBook"), ".ipynb": ("ipynb", "Jupyter notebook"),
    ".typ": ("typst", "Typst"), ".csv": ("csv", "CSV table"),
}
# target key -> (Pandoc writer, extension, name, needs a whole document (-s))
WRITERS = {
    "txt": ("plain", ".txt", "Plain text (.txt)", False),
    "docx": ("docx", ".docx", "Word document (.docx)", False),
    "rtf": ("rtf", ".rtf", "Rich Text Format (.rtf)", True),
    "odt": ("odt", ".odt", "OpenDocument text (.odt)", False),
    "html": ("html5", ".html", "Web page (.html)", True),
    "md": ("markdown", ".md", "Markdown (.md)", False),
    "tex": ("latex", ".tex", "LaTeX (.tex)", True),
    "epub": ("epub3", ".epub", "EPUB book (.epub)", False),
    "rst": ("rst", ".rst", "reStructuredText (.rst)", False),
}
TARGET_ORDER = ["txt", "docx", "rtf", "odt", "html", "md", "tex", "epub", "rst"]
# readers that came later than Pandoc 2.0: (reader, first version that has it)
_NEWER_READERS = {"rtf": (3, 1, 7), "typst": (3, 1, 2), "csv": (2, 9, 2)}


STOPPED = "The conversion was stopped."


class ConvertError(Exception):
    pass


def input_extensions() -> list[str]:
    return sorted(READERS)


def targets_for(path: str | Path) -> list[str]:
    """The targets offered for a file: every target except its own format."""
    ext = Path(path).suffix.lower()
    own = READERS.get(ext, ("", ""))[0]
    same = {"txt": "txt", "docx": "docx", "rtf": "rtf", "odt": "odt", "html": "html",
            "markdown": "md", "latex": "tex", "epub": "epub", "rst": "rst"}.get(own)
    return [t for t in TARGET_ORDER if t != same]


def can_read(path: str | Path) -> bool:
    return Path(path).suffix.lower() in READERS


def _candidates() -> list[Path]:
    out = []
    found = shutil.which("pandoc")
    if found:
        out.append(Path(found))
    for env in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env)
        if root:
            out.append(Path(root) / "Pandoc" / "pandoc.exe")
    scoop = Path.home() / "scoop" / "shims" / "pandoc.exe"
    choco = Path(os.environ.get("ChocolateyInstall", r"C:\ProgramData\chocolatey")) / "bin" / "pandoc.exe"
    out += [scoop, choco]
    return out


def find_pandoc(configured: str = "") -> Path | None:
    """The Pandoc program: the configured one if it exists, else the first one found."""
    if configured:
        p = Path(configured)
        if p.is_file():
            return p
    for p in _candidates():
        if p.is_file():
            return p
    return None


def pandoc_version(pandoc: Path) -> tuple[int, ...] | None:
    try:
        r = subprocess.run([str(pandoc), "--version"], capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    first = r.stdout.decode("utf-8", "replace").splitlines()[:1]
    if r.returncode != 0 or not first:
        return None
    word = first[0].split()[-1]
    nums = []
    for part in word.split("."):
        if not part.isdigit():
            break
        nums.append(int(part))
    return tuple(nums) or None


def output_path(src: Path, target: str, folder: Path | None = None) -> Path:
    """Same name with the new extension; never the source file itself, never an existing file
    (a number is added: "notes (2).docx")."""
    ext = WRITERS[target][1]
    folder = folder or src.parent
    out = folder / (src.stem + ext)
    n = 2
    while out.exists() or out.resolve() == src.resolve():
        out = folder / f"{src.stem} ({n}){ext}"
        n += 1
    return out


def text_to_html(text: str, title: str = "") -> str:
    """Plain text as simple HTML: a paragraph at every blank line, line breaks kept."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    paras = []
    for block in text.split("\n\n"):
        lines = [html.escape(line) for line in block.strip("\n").split("\n")]
        if any(line.strip() for line in lines):
            paras.append("<p>" + "<br/>\n".join(lines) + "</p>")
    head = f"<title>{html.escape(title)}</title>" if title else ""
    return (f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"/>{head}</head>\n<body>\n'
            + "\n".join(paras) + "\n</body></html>\n")


def read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("cp1252", "replace")


def command(pandoc: Path, src: Path, reader: str, target: str, out: Path) -> list[str]:
    writer, _, _, standalone = WRITERS[target]
    cmd = [str(pandoc), str(src), "-f", reader, "-t", writer, "-o", str(out),
           "--resource-path", str(src.parent)]
    if standalone:
        cmd.append("-s")
    if writer == "plain":
        cmd.append("--wrap=none")
    if writer == "latex":
        # the plain "pdflatex" default cannot set Indian scripts; XeLaTeX with fontspec can
        cmd += ["-V", "mainfont=Nirmala UI"]
    if reader in ("docx", "odt", "epub") and target in ("html", "md", "tex", "rst"):
        # text formats point to the pictures, so they are saved in a folder beside the file
        cmd += ["--extract-media", str(out.parent / (out.stem + "_media"))]
    return cmd


def convert(src: str | Path, target: str, out: str | Path | None = None, pandoc: Path | None = None,
            timeout: int = 600, cancel=None) -> Path:
    """Convert src to the target format; returns the new file. Raises ConvertError."""
    src = Path(src)
    if target not in WRITERS:
        raise ConvertError(f"Unknown target format: {target}")
    ext = src.suffix.lower()
    if ext not in READERS:
        raise ConvertError(f"Pandoc cannot read {ext or 'files without an extension'} files.")
    if not src.is_file():
        raise ConvertError(f"The file was not found: {src}")
    pandoc = pandoc or find_pandoc()
    if pandoc is None:
        raise ConvertError("Pandoc was not found on this computer.")
    reader = READERS[ext][0]
    need = _NEWER_READERS.get(reader)
    if need:
        have = pandoc_version(pandoc)
        if have and have < need:
            raise ConvertError(
                f"This Pandoc ({'.'.join(map(str, have))}) cannot read {READERS[ext][1]} files; "
                f"version {'.'.join(map(str, need))} or newer can.")
    out = Path(out) if out else output_path(src, target)
    tmp_dir = None
    run_src = src
    try:
        if reader == "txt":
            tmp_dir = tempfile.mkdtemp(prefix="sharada-convert-")
            run_src = Path(tmp_dir) / (src.stem + ".html")
            run_src.write_text(text_to_html(read_text_file(src), src.stem), encoding="utf-8")
            reader = "html"
        cmd = command(pandoc, run_src, reader, target, out)
        if reader == "html" and run_src is not src:
            cmd[cmd.index("--resource-path") + 1] = str(src.parent)
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, cwd=str(src.parent),
                                    creationflags=NO_WINDOW)
        except OSError as exc:
            raise ConvertError(f"Pandoc could not be started: {exc}") from exc
        waited = 0.0
        while True:
            try:
                _, err = proc.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                waited += 0.25
                if (cancel is not None and cancel.is_set()) or waited > timeout:
                    proc.kill()
                    proc.communicate()
                    _remove(out)
                    if cancel is not None and cancel.is_set():
                        raise ConvertError(STOPPED)
                    raise ConvertError("Pandoc took too long and was stopped.")
        if proc.returncode != 0:
            _remove(out)
            msg = err.decode("utf-8", "replace").strip() or f"exit code {proc.returncode}"
            raise ConvertError(f"Pandoc could not convert the file:\n{msg[:1500]}")
        if not out.is_file():
            raise ConvertError("Pandoc finished but wrote no file.")
        if target == "rtf":
            _rtf_indic_font(out)
        return out
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


_RTF_UNICODE = re.compile(rb"\\u(\d+)")


def _rtf_indic_font(path: Path):
    """Pandoc's RTF names only Helvetica; text in an Indian script then shows in whatever font
    Word picks. Name Nirmala UI (it has Latin and every Indian script) when there is such text."""
    try:
        data = path.read_bytes()
    except OSError:
        return
    if not any(0x0900 <= int(m.group(1)) <= 0x0D7F for m in _RTF_UNICODE.finditer(data)):
        return
    fixed = data.replace(rb"{\f0 \fswiss Helvetica;}", rb"{\f0 \fswiss Nirmala UI;}", 1)
    if fixed != data:
        try:
            path.write_bytes(fixed)
        except OSError:
            pass


def _remove(path: Path):
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass
