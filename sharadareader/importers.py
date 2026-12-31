"""Open PDF, Word, RTF, text, Markdown, HTML and image files as Documents."""
from __future__ import annotations

import html
import html.parser
import logging
import os
import re
import threading
from pathlib import Path
from typing import Callable, Optional

from . import native
from .ocr.indic import looks_garbled
from .document import blank_lines_to_gaps, list_starts, text_gaps  # noqa: E402  (blank lines of txt / rtf)
from .document import (BOLD, FS, GS, HEADING, ITALIC, LIST_ITEM, MAX_GAP, NUMBERED,
                       PAGE_BREAK, PARAGRAPH, TABLE, UNDERLINE, US, RS, Block, Document, Page,
                       clean, make_pages, make_runs, parse, roman)

log = logging.getLogger(__name__)

PDF_EXT = {".pdf"}
WORD_EXT = {".docx", ".docm", ".dotx"}
RTF_EXT = {".rtf"}
TEXT_EXT = {".txt", ".text", ".log", ".csv", ".ini", ".md", ".markdown"}
HTML_EXT = {".html", ".htm", ".xhtml"}
# every common image type Pillow can read (photos, scans, screenshots, icons, JPEG 2000...)
IMAGE_EXT = {".png", ".apng", ".jpg", ".jpeg", ".jpe", ".jfif", ".tif", ".tiff", ".bmp", ".dib",
             ".gif", ".webp", ".avif", ".avifs", ".jp2", ".j2k", ".j2c", ".jpc", ".jpf", ".jpx",
             ".pcx", ".dcx", ".tga", ".psd", ".ico", ".cur", ".icns", ".pbm", ".pgm", ".ppm",
             ".pnm", ".qoi", ".sgi", ".rgb", ".rgba", ".bw", ".ras", ".xbm", ".xpm", ".msp",
             ".dds", ".emf", ".wmf"}
ALL_EXT = PDF_EXT | WORD_EXT | RTF_EXT | TEXT_EXT | HTML_EXT | IMAGE_EXT

# File groups shown in Preferences, File types. The user chooses which of them Sharada Reader
# opens (config general.file_types; an empty list means all).
FILE_GROUPS = [
    ("pdf", "PDF documents", PDF_EXT),
    ("word", "Word documents", WORD_EXT),
    ("rtf", "Rich text (RTF)", RTF_EXT),
    ("text", "Text files", {".txt", ".text", ".log", ".csv", ".ini"}),
    ("markdown", "Markdown", {".md", ".markdown"}),
    ("html", "Web pages (HTML)", HTML_EXT),
    ("image", "Images (opened with OCR)", IMAGE_EXT),
]
_WILD = {"pdf": "PDF documents (*.pdf)", "word": "Word documents (*.docx)",
         "rtf": "Rich text (*.rtf)", "text": "Text files (*.txt)", "markdown": "Markdown (*.md)",
         "html": "Web pages (*.html)", "image": "Images for OCR"}


def enabled_groups(config=None) -> list[str]:
    keys = [k for k, _, _ in FILE_GROUPS]
    chosen = list(config["general"].get("file_types") or []) if config is not None else []
    chosen = [k for k in keys if k in chosen]
    return chosen or keys


def group_of(path: str) -> Optional[str]:
    ext = os.path.splitext(path)[1].lower()
    for key, _, exts in FILE_GROUPS:
        if ext in exts:
            return key
    return None


def group_label(key: str) -> str:
    return next((label for k, label, _ in FILE_GROUPS if k == key), key)


def allowed_extensions(config=None) -> set[str]:
    on = set(enabled_groups(config))
    return set().union(*(exts for k, _, exts in FILE_GROUPS if k in on))


def open_wildcard(config=None) -> str:
    on = enabled_groups(config)
    parts = ["All supported documents|" + ";".join("*" + e for e in sorted(allowed_extensions(config)))]
    for key, _, exts in FILE_GROUPS:
        if key in on and len(on) > 1:
            parts.append(_WILD[key] + "|" + ";".join("*" + e for e in sorted(exts)))
    return "|".join(parts)


OPEN_WILDCARD = open_wildcard()

class DocumentError(Exception):
    pass


class OpenCancelled(Exception):
    pass


class PasswordNeeded(DocumentError):
    """A protected PDF: open it again with its password (wrong: the one given did not fit)."""

    def __init__(self, wrong: bool = False):
        super().__init__("This PDF is protected.")
        self.wrong = wrong


# MuPDF must not be used by two threads at the same time, not even for two different files: every
# PDF has this one lock (Document.lock)
_PDF_LOCK = threading.RLock()


def _pymupdf():
    import pymupdf
    return pymupdf


def load_document(path: str, config, password_cb: Optional[Callable[[], Optional[str]]] = None,
                  progress: Optional[Callable[..., None]] = None,
                  cancel: Optional["threading.Event"] = None,
                  password: Optional[str] = None) -> Document:
    """Read a document. progress(done, total) and cancel (a threading.Event: OpenCancelled
    is raised once it is set) are used by the Word reader, the one that can take long; the
    other formats are read at once. A protected PDF needs password_cb (asked for the password)
    or password; without them PasswordNeeded is raised."""
    p = Path(path)
    if not p.exists():
        raise DocumentError(f"File not found: {path}")
    ext = p.suffix.lower()
    native.keep_lines = bool(config["general"].get("keep_line_breaks", True))
    page_chars = int(config["general"].get("page_chars", 4000))
    try:
        if ext in PDF_EXT:
            doc = _load_pdf(p, config, password_cb, password)
        elif ext in WORD_EXT:
            blocks, title, notes = _docx_blocks(p, progress, cancel)
            doc = _from_blocks(p, "docx", blocks, title, page_chars)
            doc.footnotes = notes
            doc.source = {"blank_lines": True}     # saving as Word keeps its empty paragraphs
        elif ext in RTF_EXT:
            blocks = blank_lines_to_gaps(parse(native.lib().import_rtf(p.read_bytes())))
            for b in blocks:                  # the level of a numbered item is its number here
                if b.kind == LIST_ITEM and b.flags & NUMBERED:
                    b.number, b.level = b.level, 0
            list_starts(blocks)
            doc = _from_blocks(p, "rtf", blocks, "", page_chars)
        elif ext in HTML_EXT:
            text = native.lib().decode_text(p.read_bytes())
            parser = _HTMLBlocks()
            parser.feed(text)
            parser.close()
            parser._flush()
            doc = _from_blocks(p, "html", parser.blocks, html.unescape(parser.title.strip()),
                               page_chars)
            doc.footnotes = parser.notes()
        elif ext in IMAGE_EXT:
            doc = _load_image(p, config)
        else:
            data = p.read_bytes()
            lib = native.lib()
            # a vertical tab or a Unicode line separator is a line break (never read aloud
            # as "vertical tab"); in a plain text file a form feed is a page break
            raw = lib.decode_text(data)
            notes: dict = {}
            if ext in (".md", ".markdown"):
                text = raw.translate(_LINE_BREAKS)
                blocks = markdown_to_blocks(text, notes)
            else:
                text = raw.translate(_TEXT_LINE_BREAKS)
                blocks = text_page_blocks(text)
            doc = _from_blocks(p, "md" if ext in (".md", ".markdown") else "txt", blocks, "",
                               page_chars)
            doc.footnotes = notes
            doc.source = {"encoding": lib.detect_encoding(data),
                          "newline": "\r\n" if "\r\n" in text or "\n" not in text else "\n"}
    except (DocumentError, OpenCancelled):
        raise
    except Exception as exc:
        log.exception("failed to open %s", path)
        raise DocumentError(f"Could not open {p.name}: {exc}") from exc
    doc.path = str(p)
    if not doc.title:
        doc.title = p.stem
    log.info("opened %s (%s, %d pages)", path, doc.kind, doc.page_count)
    return doc


_LINE_BREAKS = str.maketrans({"\v": "\n", "\f": "\n", "\u2028": "\n", "\u2029": "\n"})
_TEXT_LINE_BREAKS = str.maketrans({"\v": "\n", "\u2028": "\n", "\u2029": "\n"})


def _from_blocks(p: Path, kind: str, blocks: list[Block], title: str, page_chars: int) -> Document:
    pages = make_pages(blocks, page_chars, "text")
    return Document(path=str(p), kind=kind, title=title or p.stem, pages=pages)


def text_to_blocks(text: str) -> list[Block]:
    return parse(native.lib().analyze_text(text))


def text_page_blocks(text: str) -> list[Block]:
    """Blocks of a plain text whose form feeds (\\f) are page breaks."""
    blocks: list[Block] = []
    for part in text.split("\f"):
        if blocks and part.strip() and blocks[-1].kind != PAGE_BREAK:
            blocks.append(Block(PAGE_BREAK))
        if part.strip():
            blocks.extend(text_gaps(part, text_to_blocks(part)))
    return blocks


# ----------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------
def _load_pdf(p: Path, config, password_cb, password: Optional[str] = None) -> Document:
    with _PDF_LOCK:
        return _open_pdf(p, config, password_cb, password)


def _page_labels(rules, count: int) -> list[str]:
    """The printed number of every page ("iv", "12", "A-3") from the PDF's page label rules
    (pymupdf Document.get_page_labels()). Asking every page for its label loads the page and
    reads the rules again each time, which made a book of thousands of pages slow to open."""
    out = [""] * count
    rules = sorted((r for r in rules or [] if isinstance(r, dict)),
                   key=lambda r: int(r.get("startpage", 0)))
    for k, rule in enumerate(rules):
        start = max(0, int(rule.get("startpage", 0)))
        end = min(count, int(rules[k + 1].get("startpage", 0)) if k + 1 < len(rules) else count)
        prefix, style = str(rule.get("prefix") or ""), str(rule.get("style") or "")
        first = int(rule.get("firstpagenum") or 1)
        for i in range(start, end):
            n = first + i - start
            if style == "D":
                number = str(n)
            elif style in ("r", "R"):
                number = roman(n) if style == "r" else roman(n).upper()
            elif style in ("a", "A") and n > 0:            # a..z, then aa, bb, cc (PDF 12.4.2)
                number = chr(ord(style) + (n - 1) % 26) * ((n - 1) // 26 + 1)
            else:
                number = ""
            out[i] = prefix + number
    return out


def _open_pdf(p: Path, config, password_cb, password) -> Document:
    pymupdf = _pymupdf()
    pdf = pymupdf.open(str(p))
    if pdf.needs_pass and not (password is not None and pdf.authenticate(password)):
        while True:
            if password_cb is None:
                pdf.close()
                raise PasswordNeeded(wrong=password is not None)
            pw = password_cb()
            if pw is None:
                pdf.close()
                raise OpenCancelled()
            if pdf.authenticate(pw):
                break
    detect_tables = bool(config["general"].get("detect_pdf_tables", True))
    count = pdf.page_count
    try:
        labels = _page_labels(pdf.get_page_labels(), count)
    except Exception:  # noqa: BLE001 - a damaged label list: no labels
        log.debug("page labels not read", exc_info=True)
        labels = [""] * count
    pages = [Page(blocks=None, has_image=True, label=label) for label in labels]

    def loader(index: int) -> list[Block]:
        fonts: set[str] = set()
        notes: dict = {}
        blocks = pdf_page_blocks(pdf, index, detect_tables, fonts, notes)
        pages[index].notes = notes
        text = " ".join(b.plain() for b in blocks)
        if blocks and looks_garbled(text, fonts):
            log.info("page %d: unreadable text layer (fonts %s) - needs OCR", index + 1,
                     ", ".join(sorted(fonts))[:200])
            pages[index].garbled = True
            return []                     # treated like a scanned page -> OCR
        if blocks and _scan_with_little_text(pdf[index], text):
            log.info("page %d: scanned page with only %r as text - needs OCR", index + 1,
                     text[:40])
            return []                     # a page number or watermark on a scan
        return blocks

    def renderer(index: int, dpi: int):
        from PIL import Image
        page = pdf[index]
        longest = max(page.rect.width, page.rect.height) / 72.0       # inches
        if longest * dpi > 7000:              # posters, maps: keep the image below ~150 MB
            dpi = max(72, int(7000 / longest))
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    meta = {k: v for k, v in (pdf.metadata or {}).items() if v}
    meta["pages"] = pdf.page_count
    meta["encrypted"] = bool(pdf.is_encrypted)
    return Document(path=str(p), kind="pdf", title=meta.get("title", "") or p.stem, pages=pages,
                    metadata=meta, loader=loader, image_renderer=renderer, closer=pdf.close,
                    lock=_PDF_LOCK)


def _scan_with_little_text(page, text: str) -> bool:
    """A scanned page (an image covering most of it) whose text layer has only a few
    characters, such as a page number or a watermark: its real text is in the image."""
    if len("".join(text.split())) >= 40:
        return False
    try:
        area = abs(page.rect)
        covered = max((abs(page.rect & fitz_rect(info["bbox"])) for info in page.get_image_info()),
                      default=0)
        return area > 0 and covered / area >= 0.5
    except Exception:  # noqa: BLE001
        return False


def fitz_rect(bbox):
    return _pymupdf().Rect(bbox)


def _is_bold(span) -> bool:
    font = (span.get("font") or "").lower()
    return bool(span.get("flags", 0) & 16) or any(k in font for k in ("bold", "black", "heavy",
                                                                     "semibold"))


def _is_italic(span) -> bool:
    font = (span.get("font") or "").lower()
    return bool(span.get("flags", 0) & 2) or "italic" in font or "oblique" in font


_NOTE_LABEL = re.compile(r"[0-9]{1,3}|[*\u2020\u2021\u00a7\u00b6]{1,3}")


def _label_of(text: str) -> str:
    s = text.strip().strip("[]().")
    return s if _NOTE_LABEL.fullmatch(s) else ""


def _pdf_footnotes(recs, body: float, page_h: float):
    """Footnotes of a PDF page: references are small raised (superscript) numbers or symbols;
    the notes are small lines at the bottom of the page that start with such a label. Only
    notes whose label is referenced on the page are taken, so ordinary small text is never
    mistaken for a footnote. Returns ({rec: {span: label}}, {label: text}, note rec indexes)."""
    refs: dict[int, dict[int, str]] = {}
    for ri, (bid, line, spans, size) in enumerate(recs):
        for si, s in enumerate(spans):
            lab = _label_of(s["text"])
            if not lab:
                continue
            raised = bool(s.get("flags", 0) & 1) or (
                s.get("size", body) < 0.8 * body and
                s.get("origin", (0, 0))[1] < line["bbox"][3] - 0.25 * (line["bbox"][3] - line["bbox"][1]))
            if raised and (si > 0 or len(spans) == 1 or ri + 1 < len(recs)):
                refs.setdefault(ri, {})[si] = lab
    if not refs:
        return {}, {}, set()
    cand = [ri for ri, (bid, line, spans, size) in enumerate(recs)
            if size <= 0.92 * body and line["bbox"][1] > 0.5 * page_h]
    cand.sort(key=lambda ri: recs[ri][1]["bbox"][1])
    body_labels = {lab for ri, m in refs.items() for si, lab in m.items()
                   if ri not in cand or si > 0}
    notes: dict[str, list[str]] = {}
    note_recs: set[int] = set()
    current = None
    for ri in cand:
        bid, line, spans, size = recs[ri]
        text = "".join(s["text"] for s in spans).strip()
        first = _label_of(spans[0]["text"]) if spans else ""
        m = re.match(r"^([0-9]{1,3}|[*\u2020\u2021\u00a7\u00b6]{1,3})[.)]?\s+(.*)$", text)
        label, rest = "", ""
        if first and first in body_labels:
            label, rest = first, "".join(s["text"] for s in spans[1:]).strip()
        elif m and m.group(1) in body_labels:
            label, rest = m.group(1), m.group(2)
        if label and label not in notes:
            current = label
            notes[label] = [rest]
            note_recs.add(ri)
        elif current is not None and not re.fullmatch(r"\d{1,4}", text):
            notes[current].append(text)
            note_recs.add(ri)
        elif re.fullmatch(r"\d{1,4}", text) and current is not None:
            continue                                         # the page number below the notes
    out = {lab: re.sub(r"\s+", " ", " ".join(parts)).strip() for lab, parts in notes.items()}
    out = {k: v for k, v in out.items() if v}
    refs = {ri: m for ri, m in refs.items() if ri not in note_recs}
    refs = {ri: {si: lab for si, lab in m.items() if lab in out} for ri, m in refs.items()}
    return refs, out, note_recs


MANY_DRAWINGS = 400      # a page with more vector graphics than this: only what can be a table's lines
MANY_LINES = 600         # more lines than this that do not line up are a map or a chart


def _table_line(drawing: dict) -> bool:
    """Can this drawing be a line or a box of a table? Not a letter drawn as an outline, a dot, a
    slanted line or a curve of a picture."""
    r = drawing["rect"]
    if max(r.width, r.height) < 8:
        return False
    for item in drawing["items"]:
        if item[0] in ("re", "qu"):
            return True
        if item[0] == "l":
            dx, dy = abs(item[1].x - item[2].x), abs(item[1].y - item[2].y)
            if min(dx, dy) <= 1 and max(dx, dy) >= 8:
                return True
    return False


def _lined_up(drawings) -> bool:
    """The lines of a table share a few columns and rows; those of a map start anywhere."""
    if len(drawings) <= MANY_LINES:
        return True
    xs = {round(d["rect"].x0) for d in drawings}
    ys = {round(d["rect"].y0) for d in drawings}
    return min(len(xs), len(ys)) <= 100


def _page_tables(page) -> list:
    """The tables of a PDF page, found by their lines. MuPDF compares every drawing of the page
    with every other one, so a page with thousands of them (letters drawn as outlines, maps,
    charts) took it many seconds, and it reads all the letters of a page with no line at all."""
    drawings = page.get_drawings()
    if not drawings:
        return []
    if len(drawings) > MANY_DRAWINGS:
        drawings = [d for d in drawings if _table_line(d)]
        if len(drawings) < 2 or not _lined_up(drawings):
            log.debug("page %d: no table looked for (%d lines)", page.number + 1, len(drawings))
            return []
    if page.rotation:                    # MuPDF turns the page first: these would not fit any more
        found = page.find_tables()
    else:
        try:
            found = page.find_tables(paths=drawings)
        except TypeError:                # an older PyMuPDF
            found = page.find_tables()
    return found.tables if found else []


def pdf_page_blocks(pdf, index: int, detect_tables: bool = True,
                    fonts_out: Optional[set] = None,
                    notes_out: Optional[dict] = None) -> list[Block]:
    pymupdf = _pymupdf()
    page = pdf[index]
    tables = []
    if detect_tables and hasattr(page, "find_tables"):
        try:
            for t in _page_tables(page):
                rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in t.extract()]
                rows = [r for r in rows if any(r)]
                if len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                    tables.append([pymupdf.Rect(t.bbox), rows, False])
        except Exception:
            log.debug("table detection failed on page %d", index + 1, exc_info=True)

    flags = getattr(pymupdf, "TEXTFLAGS_TEXT", 0)
    data = page.get_text("dict", flags=flags, sort=False)
    entries = []

    def table_entry(t):
        rect, rows, _ = t
        t[2] = True
        text = GS.join(FS.join(clean(c) for c in r) for r in rows)
        return US.join(("-1", "0", "64", f"{rect.x0:.1f}", f"{rect.y0:.1f}",
                        f"{rect.x1:.1f}", f"{rect.y1:.1f}", text))

    recs = []
    for bid, block in enumerate(data.get("blocks", [])):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text")]
            if fonts_out is not None:
                fonts_out.update(s.get("font", "") for s in spans)
            if not "".join(s["text"] for s in spans).strip():
                continue
            weight = sum(len(s["text"].strip()) for s in spans) or 1
            size = sum(s.get("size", 0) * len(s["text"].strip()) for s in spans) / weight
            recs.append((bid, line, spans, size))
    refs, notes, note_recs = {}, {}, set()
    if notes_out is not None and recs:
        sizes = sorted(size for _, _, spans, size in recs
                       for _ in range(max(1, len("".join(s["text"] for s in spans).strip()))))
        body = sizes[len(sizes) // 2]
        try:
            refs, notes, note_recs = _pdf_footnotes(recs, body, page.rect.height)
        except Exception:  # noqa: BLE001 - footnotes are extra information
            log.debug("footnote detection failed on page %d", index + 1, exc_info=True)
        notes_out.update(notes)
    for ri, (bid, line, spans, size) in enumerate(recs):
        if ri in note_recs:
            continue
        if ri in refs:
            spans = [dict(s, text=f"[{refs[ri][si]}]") if si in refs[ri] else s
                     for si, s in enumerate(spans)]
        text = "".join(s["text"] for s in spans)
        x0, y0, x1, y1 = line["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        owner = next((t for t in tables if t[0].contains(pymupdf.Point(cx, cy))), None)
        if owner is not None:
            if not owner[2]:
                entries.append(table_entry(owner))
            continue
        vis = [s for s in spans if s["text"].strip()]
        fl = 0
        if vis and all(_is_bold(s) for s in vis):
            fl |= 1
        if vis and all(_is_italic(s) for s in vis):
            fl |= 2
        entries.append(US.join((str(bid), f"{size:.2f}", str(fl), f"{x0:.1f}", f"{y0:.1f}",
                                f"{x1:.1f}", f"{y1:.1f}", clean(text.strip()))))
    for t in tables:
        if not t[2]:
            entries.append(table_entry(t))
    if not entries:
        return []
    return parse(native.lib().structure_lines(RS.join(entries)))


# ----------------------------------------------------------------------
# Word (.docx)
# ----------------------------------------------------------------------
_ALIGN = {1: "c", 2: "r", 3: "j", 4: "j", 5: "c", 7: "j", 8: "j", 9: "j"}


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
# elements that only wrap the text of a paragraph or of the document; python-docx does not look
# inside them, so a table of contents, a filled-in form field or a tracked insertion was lost
_WRAPPERS = ("ins", "moveTo", "smartTag", "customXml", "fldSimple", "sdt")
_DELETED = ("del", "moveFrom")
_XPATHS: dict[str, object] = {}


def _xp(el, path: str) -> list:
    """el.xpath(path) with the XPath compiled once (python-docx compiles it on every call,
    which is most of the time a large Word file takes)."""
    fn = _XPATHS.get(path)
    if fn is None:
        from lxml import etree
        fn = _XPATHS[path] = etree.XPath(path, namespaces={"w": W_NS, "mc": MC_NS})
    return fn(el)


def _quick_docx_xpath():
    """python-docx's own lookups (the runs of a paragraph, the text of a run) compile their XPath
    on every call as well, which was a third of the time a Word file took: they keep it now."""
    from docx.oxml.ns import nsmap
    from docx.oxml.xmlchemy import BaseOxmlElement
    from lxml import etree
    if getattr(BaseOxmlElement.xpath, "kept", False):
        return
    kept: dict[str, object] = {}

    def xpath(self, xpath_str: str):
        fn = kept.get(xpath_str)
        if fn is None:
            fn = kept[xpath_str] = etree.XPath(xpath_str, namespaces=nsmap)
        return fn(self)

    xpath.kept = True
    BaseOxmlElement.xpath = xpath


def _docx_unwrap(body):
    """The text as Word shows it with all changes accepted: what is inside content controls,
    fields and tracked insertions takes the place of the element around it, and tracked deletions
    go. Only the copy in memory is changed, never the file."""
    for tag in _DELETED:
        for el in list(body.iter(f"{{{W_NS}}}{tag}")):
            parent = el.getparent()
            if parent is None:
                continue
            if parent.tag == f"{{{W_NS}}}trPr":              # a deleted table row
                row = parent.getparent()
                if row is not None and row.getparent() is not None:
                    row.getparent().remove(row)
            else:
                parent.remove(el)
    for tag in _WRAPPERS:
        for el in list(body.iter(f"{{{W_NS}}}{tag}")):
            parent = el.getparent()
            if parent is None:
                continue
            inner = el.find(f"{{{W_NS}}}sdtContent") if tag == "sdt" else el
            at = parent.index(el)
            for child in list(inner) if inner is not None else ():
                if child.tag.endswith(("}customXmlPr", "}smartTagPr")):
                    continue
                parent.insert(at, child)
                at += 1
            parent.remove(el)


def _docx_note_texts(d) -> dict[tuple[str, str], str]:
    """Footnote and endnote texts of a Word file: (kind, id) -> text."""
    from lxml import etree
    out = {}
    for rel in d.part.rels.values():
        kind = rel.reltype.rsplit("/", 1)[-1]
        if kind not in ("footnotes", "endnotes") or rel.is_external:
            continue
        try:
            root = etree.fromstring(rel.target_part.blob)
        except Exception:  # noqa: BLE001 - a damaged notes part: no notes
            log.debug("could not read %s", kind, exc_info=True)
            continue
        tag = kind[:-1]                                  # footnote / endnote
        for note in root.findall(f"{{{W_NS}}}{tag}"):
            if note.get(f"{{{W_NS}}}type") in ("separator", "continuationSeparator",
                                                "continuationNotice"):
                continue
            paras = []
            for par in note.iter(f"{{{W_NS}}}p"):
                s = "".join(t.text or "" for t in par.iter(f"{{{W_NS}}}t"))
                if s.strip():
                    paras.append(s.strip())
            out[(tag, note.get(f"{{{W_NS}}}id"))] = "\n".join(paras)
    return out


def _docx_pieces(para, labels: dict, note_texts: dict, notes_out: dict) -> list[list]:
    """Pieces [text, flags] of a paragraph in order, with "[label]" where a footnote or
    endnote is referenced (footnotes are numbered 1, 2, 3; endnotes i, ii, iii)."""
    pieces = []
    try:
        items = list(para.iter_inner_content())
    except AttributeError:
        items = list(para.runs)
    for it in items:
        for r in (getattr(it, "runs", None) or [it]):
            f = _run_flags(r)
            for el in r._r:
                tag = el.tag.rsplit("}", 1)[-1]
                if tag == "t":
                    pieces.append([el.text or "", f])
                elif tag == "tab":
                    pieces.append(["\t", f])
                elif tag in ("br", "cr"):
                    pieces.append(["\n", f])
                elif tag in ("footnoteReference", "endnoteReference"):
                    kind = tag[:-9]
                    key = (kind, el.get(f"{{{W_NS}}}id"))
                    if key not in labels:
                        n = sum(1 for k in labels if k[0] == kind) + 1
                        labels[key] = str(n) if kind == "footnote" else roman(n)
                    label = labels[key]
                    if key in note_texts:
                        notes_out[label] = note_texts[key]
                    pieces.append([f"[{label}]", 0])
    return pieces


def _strip_pieces(pieces) -> tuple[str, Optional[list[list]]]:
    full = "".join(p[0] for p in pieces).replace("\r", "")
    text = full.strip()
    start = len(full) - len(full.lstrip())
    out, pos, end = [], 0, start + len(text)
    for t, f in pieces:
        t = t.replace("\r", "")
        a, b = max(pos, start), min(pos + len(t), end)
        if a < b:
            seg = t[a - pos:b - pos]
            if out and out[-1][1] == f:
                out[-1][0] += seg
            else:
                out.append([seg, f])
        pos += len(t)
    if len({f for t, f in out if t.strip()}) <= 1:
        return text, None
    return text, out


class _DocxStyles:
    """Paragraph style names, alignments and list number formats of one Word file, looked up
    once. python-docx's para.style searches every style of the file each time it is read (for a
    paragraph in the default style it walks them all), which made a large file take minutes."""

    def __init__(self, d):
        from docx.enum.style import WD_STYLE_TYPE
        self.d = d
        self.by_id: dict[str, object] = {}
        self.default = None
        try:
            for st in d.styles:
                if st.type == WD_STYLE_TYPE.PARAGRAPH and st.style_id:
                    self.by_id[st.style_id] = st
            self.default = d.styles.default(WD_STYLE_TYPE.PARAGRAPH)
        except Exception:  # noqa: BLE001 - a damaged styles part: no style names
            log.debug("styles not read", exc_info=True)
        self._align: dict[str, object] = {}
        self._numbered: dict[tuple[str, str], bool] = {}
        self._starts: dict[tuple[str, int], tuple] = {}
        self._counts: dict[str, dict[int, int]] = {}         # abstract numbering -> level -> number
        self._used: set[tuple[str, int]] = set()

    def style(self, para):
        ids = _xp(para._p, "./w:pPr/w:pStyle/@w:val")
        return self.by_id.get(ids[0], self.default) if ids else self.default

    def name(self, para) -> str:
        st = self.style(para)
        return (getattr(st, "name", "") or "") if st is not None else ""

    def alignment(self, para):
        st = self.style(para)
        if st is None:
            return None
        key = st.style_id or ""
        if key not in self._align:
            try:
                self._align[key] = st.paragraph_format.alignment
            except Exception:  # noqa: BLE001
                self._align[key] = None
        return self._align[key]

    def numbered(self, num_id: str, ilvl: str) -> bool:
        key = (num_id, ilvl)
        if key not in self._numbered:
            ok = False
            try:
                numbering = self.d.part.numbering_part.element
                abstract = numbering.xpath(f'./w:num[@w:numId="{num_id}"]/w:abstractNumId/@w:val')
                if abstract:
                    fmt = numbering.xpath(f'./w:abstractNum[@w:abstractNumId="{abstract[0]}"]'
                                          f'/w:lvl[@w:ilvl="{ilvl}"]/w:numFmt/@w:val')
                    ok = bool(fmt) and fmt[0] not in ("bullet", "none")
            except Exception:  # noqa: BLE001 - numbering is optional information
                ok = False
            self._numbered[key] = ok
        return self._numbered[key]

    def list_of(self, para) -> tuple[str, int]:
        """(numbering id, level) of a list paragraph, from itself or its style."""
        num = _xp(para._p, "./w:pPr/w:numPr/w:numId/@w:val")
        ilvl = _xp(para._p, "./w:pPr/w:numPr/w:ilvl/@w:val")
        st, hops = self.style(para), 0
        while not num and st is not None and hops < 10:
            num = _xp(st.element, "./w:pPr/w:numPr/w:numId/@w:val")
            ilvl = ilvl or _xp(st.element, "./w:pPr/w:numPr/w:ilvl/@w:val")
            st, hops = getattr(st, "base_style", None), hops + 1
        return (num[0] if num else "0"), (int(ilvl[0]) if ilvl and ilvl[0].isdigit() else 0)

    def count(self, para) -> int:
        """The number Word shows for this item of a numbered list (0: not known). A list goes on
        over paragraphs and tables; it starts again where the file says so."""
        try:
            num_id, lvl = self.list_of(para)
            if num_id == "0":
                return 0
            key = (num_id, lvl)
            if key not in self._starts:
                numbering = self.d.part.numbering_part.element
                num = f'./w:num[@w:numId="{num_id}"]'
                again = numbering.xpath(f'{num}/w:lvlOverride[@w:ilvl="{lvl}"]/w:startOverride/@w:val')
                own = numbering.xpath(f'{num}/w:lvlOverride[@w:ilvl="{lvl}"]/w:lvl/w:start/@w:val')
                abstract = (numbering.xpath(f"{num}/w:abstractNumId/@w:val") or [num_id])[0]
                start = own or numbering.xpath(f'./w:abstractNum[@w:abstractNumId="{abstract}"]'
                                               f'/w:lvl[@w:ilvl="{lvl}"]/w:start/@w:val') or ["1"]
                self._starts[key] = (abstract, int(again[0]) if again else None, int(start[0]))
            abstract, again, start = self._starts[key]
            counts = self._counts.setdefault(abstract, {})
            for deeper in [k for k in counts if k > lvl]:
                del counts[deeper]
            if again is not None and key not in self._used:
                counts[lvl] = again
            else:
                counts[lvl] = counts[lvl] + 1 if lvl in counts else \
                    start if again is None else again
            self._used.add(key)
            return counts[lvl]
        except Exception:  # noqa: BLE001 - numbering is optional information
            log.debug("list number not read", exc_info=True)
            return 0


def _docx_blocks(p: Path, progress: Optional[Callable[..., None]] = None,
                 cancel: Optional["threading.Event"] = None) -> tuple[list[Block], str, dict]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    _quick_docx_xpath()
    d = docx.Document(str(p))
    styles = _DocxStyles(d)
    try:
        note_texts = _docx_note_texts(d)
    except Exception:  # noqa: BLE001
        log.debug("no footnotes read", exc_info=True)
        note_texts = {}
    labels: dict = {}
    notes: dict = {}
    blocks: list[Block] = []
    blank = 0                     # empty paragraphs (blank lines) before the next block
    section = False               # a section break came before the next block

    def add(b: Block):
        nonlocal blank, section
        if blocks and blocks[-1].kind != PAGE_BREAK:
            b.gap = min(MAX_GAP, blank)
        b.section = section and bool(blocks)
        blank = 0
        section = False
        blocks.append(b)

    def add_text_boxes(child):
        """The text of the text boxes anchored in a paragraph, after that paragraph."""
        for box in _xp(child, ".//w:txbxContent[not(ancestor::mc:Fallback)]"):
            for par in _xp(box, "./w:p"):
                boxed = Paragraph(par, d)
                t = boxed.text.replace("\r", "").translate(_LINE_BREAKS).strip()
                if t:
                    add(_docx_paragraph(boxed, t, d, styles))

    try:
        _docx_unwrap(d.element.body)
    except Exception:  # noqa: BLE001 - then the text is read as far as it can be
        log.warning("content controls and tracked changes not read", exc_info=True)
    children = list(d.element.body.iterchildren())
    sects = _xp(d.element.body, "./w:p/w:pPr/w:sectPr|./w:sectPr")   # in document order
    sect_no = 0
    for n, child in enumerate(children):
        if n % 200 == 0:
            if cancel is not None and cancel.is_set():
                raise OpenCancelled("opening stopped")
            if progress:
                progress(n, len(children))
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            t = Table(child, d)
            rows = []
            for row in t.rows:
                cells, prev = [], None
                for cell in row.cells:
                    if prev is not None and cell._tc is prev:   # merged cell repeats
                        continue
                    prev = cell._tc
                    cells.append(cell.text.strip())
                rows.append(cells)
            if rows:
                add(Block(TABLE, rows=rows))
            continue
        if tag != "p":
            continue
        para = Paragraph(child, d)
        rendered = _xp(child, ".//w:lastRenderedPageBreak")
        hard = _xp(child, './/w:br[@w:type="page"]')
        before = _xp(child, "./w:pPr/w:pageBreakBefore")
        if (before or rendered) and blocks and blocks[-1].kind != PAGE_BREAK:
            blocks.append(Block(PAGE_BREAK))
            blank = 0
        if _xp(child, ".//w:footnoteReference|.//w:endnoteReference"):
            text, runs = _strip_pieces(_docx_pieces(para, labels, note_texts, notes))
            if text:
                b = _docx_paragraph(para, text, d, styles)
                b.runs = runs
                add(b)
        else:
            text = para.text.replace("\r", "").translate(_LINE_BREAKS).strip()
            if text:
                add(_docx_paragraph(para, text, d, styles))
            elif not hard and not _xp(child, ".//w:drawing|.//w:pict|.//w:object"):
                blank += 1        # an empty paragraph: a blank line, as Word shows it
                if _xp(child, "./w:pPr/w:numPr|./w:pPr/w:pStyle") and _docx_numbered(para, d, styles):
                    styles.count(para)                    # an empty item has a number too
        add_text_boxes(child)
        if hard and blocks and blocks[-1].kind != PAGE_BREAK:
            blocks.append(Block(PAGE_BREAK))
            blank = 0
        # a section break ends this paragraph's section. How the next section starts is in
        # that section's own properties (the next w:sectPr): "next page" (Word's default),
        # "odd page" and "even page" start on a new page, "continuous" does not
        if _xp(child, "./w:pPr/w:sectPr"):
            section = True
            sect_no += 1
            kind = _xp(sects[sect_no], "./w:type/@w:val") if sect_no < len(sects) else []
            if (not kind or kind[0] in ("nextPage", "oddPage", "evenPage")) and blocks \
                    and blocks[-1].kind != PAGE_BREAK:
                blocks.append(Block(PAGE_BREAK))
                blank = 0
    title = d.core_properties.title or ""
    return list_starts(blocks), title, notes


def _run_flags(run) -> int:
    return ((BOLD if run.bold else 0) | (ITALIC if run.italic else 0) |
            (UNDERLINE if run.underline else 0))


def _docx_runs(para, text: str):
    """Inline formatting of a paragraph as runs matching `text` (the stripped paragraph
    text), or None when it is all alike or the runs do not match the text."""
    pieces = []
    try:
        items = list(para.iter_inner_content())       # runs and hyperlinks, in order
    except AttributeError:
        items = list(para.runs)
    for it in items:
        for r in (getattr(it, "runs", None) or [it]):
            t = (r.text or "").replace("\r", "")
            if t:
                pieces.append([t, _run_flags(r)])
    full = "".join(p[0] for p in pieces)
    start = len(full) - len(full.lstrip())
    if full.strip() != text:
        return None
    out, pos, end = [], 0, start + len(text)
    for t, f in pieces:
        a, b = max(pos, start), min(pos + len(t), end)
        if a < b:
            seg = t[a - pos:b - pos]
            if out and out[-1][1] == f:
                out[-1][0] += seg
            else:
                out.append([seg, f])
        pos += len(t)
    if len({f for t, f in out if t.strip()}) <= 1:
        return None
    return out


def _docx_numbered(para, d, styles: "_DocxStyles | None" = None) -> bool:
    """A numbered list (1. 2. 3.) rather than bullets: the list's number format."""
    if styles is not None:
        if "number" in styles.name(para).lower():
            return True
        num_id = _xp(para._p, "./w:pPr/w:numPr/w:numId/@w:val")
        ilvl = _xp(para._p, "./w:pPr/w:numPr/w:ilvl/@w:val")
        return bool(num_id) and styles.numbered(num_id[0], ilvl[0] if ilvl else "0")
    style = (para.style.name if para.style is not None else "") or ""
    if "number" in style.lower():
        return True
    try:
        num_id = _xp(para._p, "./w:pPr/w:numPr/w:numId/@w:val")
        ilvl = _xp(para._p, "./w:pPr/w:numPr/w:ilvl/@w:val")
        if not num_id:
            return False
        numbering = d.part.numbering_part.element
        abstract = numbering.xpath(f'./w:num[@w:numId="{num_id[0]}"]/w:abstractNumId/@w:val')
        if not abstract:
            return False
        fmt = numbering.xpath(f'./w:abstractNum[@w:abstractNumId="{abstract[0]}"]'
                              f'/w:lvl[@w:ilvl="{ilvl[0] if ilvl else 0}"]/w:numFmt/@w:val')
        return bool(fmt) and fmt[0] not in ("bullet", "none")
    except Exception:  # noqa: BLE001 - numbering is optional information
        return False


def _docx_paragraph(para, text: str, d=None, styles: "_DocxStyles | None" = None) -> Block:
    if styles is None and d is not None:
        styles = _DocxStyles(d)
    if styles is not None:
        style = styles.name(para)
    else:
        style = (para.style.name if para.style is not None else "") or ""
    sl = style.lower()
    align_val = para.alignment
    if align_val is None:
        try:
            align_val = (styles.alignment(para) if styles is not None else
                         para.style.paragraph_format.alignment if para.style is not None else None)
        except Exception:
            align_val = None
    align = _ALIGN.get(int(align_val), "l") if align_val is not None else "l"
    # outline level 9 is Word's "body text": not a heading
    outline = [v for v in _xp(para._p, "./w:pPr/w:outlineLvl/@w:val") if v in "012345678"]
    if sl.startswith("heading") or sl == "title" or sl == "subtitle" or outline:
        digits = re.findall(r"\d+", style)
        if digits:
            level = int(digits[0])
        elif outline:
            level = int(outline[0]) + 1
        else:
            level = 1 if sl == "title" else 2
        b = Block(HEADING, text, max(1, min(6, level)), align)
        b.runs = _docx_runs(para, text)
        return b
    runs = [r for r in para.runs if r.text.strip()]
    flags = 0
    if runs and all(r.bold for r in runs):
        flags |= BOLD
    if runs and all(r.italic for r in runs):
        flags |= ITALIC
    if runs and all(r.underline for r in runs):
        flags |= UNDERLINE
    num_id = _xp(para._p, "./w:pPr/w:numPr/w:numId/@w:val")
    numbered = _xp(para._p, "./w:pPr/w:numPr") and num_id != ["0"]
    # list number 0 takes a paragraph out of its list; "List Paragraph" is only an indent
    if numbered or ("list" in sl and sl != "list paragraph" and num_id != ["0"]):
        if d is not None and _docx_numbered(para, d, styles):
            flags |= NUMBERED
        ilvl = _xp(para._p, "./w:pPr/w:numPr/w:ilvl/@w:val")
        deep = int(ilvl[0]) if ilvl and ilvl[0].isdigit() else \
            int(sl[-1]) - 1 if sl[-2:] in (" 2", " 3", " 4", " 5") else 0
        b = Block(LIST_ITEM, text, min(8, deep), align, flags)
        if flags & NUMBERED and styles is not None:
            b.number = styles.count(para)
    else:
        b = Block(PARAGRAPH, text, 0, align, flags)
    b.runs = _docx_runs(para, text)
    return b


# ----------------------------------------------------------------------
# Markdown and HTML
# ----------------------------------------------------------------------
_MD_INLINE = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1|(?<![\*\w])\*(?=\S)([^*]+?)(?<=\S)\*(?!\*)",
                        re.S)
_MD_ITEM = re.compile(r"([ \t]*)(?:([-*+\u2022])|(\d{1,9})[.)])[ \t]+(?=\S)")


def _markdown_text(lines: list[str]) -> list[Block]:
    """Paragraphs and lists of Markdown between its headings, tables and program text. Not the
    reader of plain text: that one takes a short line or one in capitals for a heading, and
    saving the file then wrote "##" before it."""
    out: list[Block] = []
    indents: list[int] = []                      # of the items the present one is in
    item = None                                  # the item that the next line can continue
    para: list[str] = []

    def flush():
        if para:
            out.append(Block(PARAGRAPH, "\n".join(para) if native.keep_lines else " ".join(para)))
            para.clear()

    for line in lines:
        text = line.strip()
        if not text:
            flush()
            item = None
            continue
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        m = _MD_ITEM.match(line)
        if m and not (para and m.group(3) not in (None, "1")):    # "1986. A year" inside a text
            flush()
            while indents and indent < indents[-1] + 2:
                indents.pop()
            item = Block(LIST_ITEM, line[m.end():].strip(), min(8, len(indents)),
                         flags=NUMBERED if m.group(3) else 0, number=int(m.group(3) or 0))
            indents.append(indent)
            out.append(item)
        elif item is not None and indent >= 2:
            item.text += " " + text
        else:
            item = None
            if indent < 2:
                indents.clear()
            para.append(text)
    flush()
    return list_starts(out, first_only=True)


def _markdown_inline(b: Block):
    """**bold**, __bold__ and *italic* become inline formatting (the markers are removed)."""
    pieces, pos = [], 0
    for m in _MD_INLINE.finditer(b.text):
        if m.start() > pos:
            pieces.append([b.text[pos:m.start()], 0])
        if m.group(2) is not None:
            pieces.append([m.group(2), BOLD])
        else:
            pieces.append([m.group(3), ITALIC])
        pos = m.end()
    if not pieces:
        return
    if pos < len(b.text):
        pieces.append([b.text[pos:], 0])
    text = "".join(p[0] for p in pieces)
    kinds = {f for t, f in pieces if t.strip()}
    b.text = text
    if len(kinds) == 1:
        b.flags |= kinds.pop()
        b.runs = None
    else:
        b.runs = pieces


_MD_NOTE_DEF = re.compile(r"^\[\^([^\]\s]+)\]:\s?(.*)$")
_MD_NOTE_REF = re.compile(r"\[\^([^\]\s]+)\]")


def _markdown_notes(text: str, notes: dict) -> str:
    """Markdown footnotes: definitions "[^x]: text" (indented lines continue them) go into
    notes; references "[^x]" become "[label]"."""
    lines, out, current = text.splitlines(), [], None
    defs: dict[str, str] = {}
    for line in lines:
        m = _MD_NOTE_DEF.match(line)
        if m:
            current = m.group(1)
            defs[current] = m.group(2).strip()
            continue
        if current is not None and line.startswith(("    ", "\t")) and line.strip():
            defs[current] += " " + line.strip()
            continue
        current = None
        out.append(line)
    if not defs:
        return text
    labels: dict[str, str] = {}

    def label_for(key: str) -> str:
        if key not in labels:
            good = re.fullmatch(r"[0-9]{1,3}|[ivxlc]{1,6}|[a-z]|[*]{1,3}", key)
            labels[key] = key if good and key not in labels.values() else str(len(labels) + 1)
        return labels[key]

    body = "\n".join(out)
    body = _MD_NOTE_REF.sub(lambda m: f"[{label_for(m.group(1))}]" if m.group(1) in defs
                            else m.group(0), body)
    for key, value in defs.items():
        notes[label_for(key)] = value
    return body


def markdown_to_blocks(text: str, notes: dict | None = None) -> list[Block]:
    if notes is not None:
        text = _markdown_notes(text, notes)
    blocks: list[Block] = []
    pending: list[str] = []
    table: list[list[str]] = []

    def flush():
        nonlocal pending, table
        if table:
            blocks.append(Block(TABLE, rows=table))
            table = []
        if pending:
            for b in _markdown_text(pending):
                if b.kind in (PARAGRAPH, LIST_ITEM, HEADING):
                    _markdown_inline(b)
                blocks.append(b)
            pending = []

    source = text.splitlines()
    if source and source[0].rstrip() == "---":          # the facts about the file at its top
        end = next((i for i, l in enumerate(source[1:], 1) if l.rstrip() in ("---", "...")), 0)
        if end:
            blocks.append(Block(PARAGRAPH, "\n".join(source[:end + 1])))
            source = source[end + 1:]
    lines = iter(source)
    for line in lines:
        s = line.strip()
        fence = re.match(r"(`{3,}|~{3,})[^`]*$", s)
        if fence:                             # program text: its lines are kept as they are
            flush()
            code = [line]
            for line in lines:
                code.append(line)
                if re.fullmatch(re.escape(fence.group(1)[0]) + "{%d,}" % len(fence.group(1)),
                                line.strip()):
                    break
            blocks.append(Block(PARAGRAPH, "\n".join(code)))
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*$", s)
        if m:
            flush()
            blocks.append(Block(HEADING, m.group(2), len(m.group(1))))
        elif s.startswith("|") and s.endswith("|"):
            if pending:
                flush()
            cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s[1:-1])]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            table.append(cells)
        elif re.fullmatch(r"=+|-+", s) and pending and pending[-1].strip() and \
                (len(pending) < 2 or not pending[-2].strip()) and not _MD_ITEM.match(pending[-1]):
            title = pending.pop().strip()                    # a heading underlined with === or ---
            flush()
            blocks.append(Block(HEADING, title, 1 if s[0] == "=" else 2))
        elif re.fullmatch(r"(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,}", s):
            flush()
            blocks.append(Block(PARAGRAPH, s))               # a line across the page
        else:
            if table:
                blocks.append(Block(TABLE, rows=table))
                table = []
            pending.append(line)
    flush()
    return blocks


class _HTMLBlocks(html.parser.HTMLParser):
    SKIP = {"script", "style", "head", "noscript", "template", "svg"}
    BLOCK = {"p", "div", "section", "article", "main", "header", "footer", "blockquote",
             "pre", "address", "figcaption", "dd", "dt", "nav", "aside"}

    INLINE = {"b": BOLD, "strong": BOLD, "i": ITALIC, "em": ITALIC, "u": UNDERLINE,
              "ins": UNDERLINE}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        # footnotes: references are links like <sup><a href="#fn1">1</a></sup>; the notes are
        # elements with an id inside a footnotes section (or role doc-footnote / doc-endnote)
        self.ref: Optional[dict] = None          # the <a> being read: {"id", "text", "sup"}
        self.refs: dict[str, str] = {}           # target id -> label
        self.note_box: list[str] = []            # open elements of a footnotes section
        self.note_id: Optional[tuple[str, str, int]] = None   # (id, tag, depth) being captured
        self.note_raw: dict[str, list[str]] = {}
        self.sup = 0
        self.buf: list[tuple[str, int]] = []     # (text, inline flags)
        self.inline: list[tuple[str, int]] = []  # open inline elements: (tag, flags)
        self.lists: list[bool] = []              # open lists: True = numbered (<ol>)
        self.counts: list[int] = []              # the number of the last item of each open list
        self.new_item = False                    # an <li> whose text has not come yet
        self.kind, self.level = PARAGRAPH, 0
        self.skip = 0
        self.title, self.in_title = "", False
        self.table: Optional[list[list[str]]] = None
        self.row: Optional[list[str]] = None
        self.cell: Optional[list[str]] = None
        self.outer: list[tuple] = []             # tables around a table inside a cell
        self.caption: Optional[list[str]] = None
        self.pre = 0                             # inside <pre>: line breaks are the text's own
        self.align = "l"

    def _flags(self) -> int:
        f = 0
        for _, fl in self.inline:
            f |= fl
        return f

    NOTE_WORDS = ("footnote", "endnote", "fnref", "noteref", "note-ref", "fn-ref")

    def _is_note_box(self, tag, a) -> bool:
        role = (a.get("role") or "").lower()
        etype = (a.get("epub:type") or "").lower()
        cls = (a.get("class") or "").lower()
        return (role in ("doc-endnotes", "doc-footnotes") or etype in ("footnotes", "endnotes",
                "rearnotes") or (tag in ("section", "div", "aside", "ol", "footer") and
                ("footnotes" in cls or "endnotes" in cls)))

    def _is_note(self, a) -> bool:
        role = (a.get("role") or "").lower()
        etype = (a.get("epub:type") or "").lower()
        return role in ("doc-footnote", "doc-endnote") or etype in ("footnote", "endnote",
                                                                     "rearnote")

    def notes(self) -> dict:
        out = {}
        for target, label in self.refs.items():
            parts = self.note_raw.get(target)
            if parts:
                text = re.sub(r"\s+", " ", "".join(parts)).strip()
                text = re.sub(r"^\[?" + re.escape(label) + r"\]?[.)]?\s+", "", text)
                out[label] = re.sub(r"\s*[\u21a9\u21aa\u2191\u2934]\ufe0e?\s*$", "", text)
        return out

    # ---- tables: </td> and </tr> may be left out, a cell may hold another table
    def _end_cell(self):
        if self.cell is not None and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
        self.cell = None

    def _end_row(self):
        self._end_cell()
        if self.row and self.table is not None:
            self.table.append(self.row)
        self.row = None

    def _end_caption(self):
        if self.caption is not None:
            text = re.sub(r"\s+", " ", "".join(self.caption)).strip()
            if re.fullmatch(r"Table \d+", text):  # Sharada Reader writes these itself
                text = ""
            if text and self.outer:
                self.outer[-1][2].append(f" {text} ")
            elif text:
                self.blocks.append(Block(PARAGRAPH, text))
            self.caption = None

    def _end_table(self):
        self._end_caption()
        self._end_row()
        rows, self.table = self.table, None
        if self.outer:                           # its text goes into the cell it stands in
            self.table, self.row, self.cell = self.outer.pop()
            self.cell.append(" " + " ".join(c for r in rows or [] for c in r if c) + " ")
        elif rows:
            self.blocks.append(Block(TABLE, rows=rows))

    def _drop_ref(self):
        """A link that a new paragraph ends (its </a> is missing or comes later) is text."""
        if self.ref is not None:
            ref, self.ref = self.ref, None
            self.buf.append(("".join(ref["text"]), self._flags()))

    def close(self):
        super().close()
        while self.table is not None:
            self._end_table()

    def _flush(self):
        self._drop_ref()
        text, runs, whole = make_runs(self.buf)
        if text:
            flags = whole if self.kind != HEADING else whole & ~BOLD
            level, number = self.level, 0
            if self.kind == LIST_ITEM and self.lists:
                level = min(8, len(self.lists) - 1)
                if self.lists[-1]:
                    flags |= NUMBERED
                    number = max(0, self.counts[-1])
            b = Block(self.kind, text, level, self.align, flags, number=number)
            b.runs = runs
            self.new_item = False
            self.blocks.append(b)
        self.buf = []
        self.kind, self.level, self.align = PARAGRAPH, 0, "l"

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        # ---- footnotes: the notes themselves are kept apart from the text
        if self.note_box or self.note_id:
            if self.note_box and tag not in ("br", "hr", "img", "meta", "input", "wbr"):
                self.note_box.append(tag)
            if self.note_id is None and a.get("id"):
                self.note_id = (a["id"], tag, len(self.note_box))
                self.note_raw.setdefault(a["id"], [])
            elif tag == "br" and self.note_id:
                self.note_raw[self.note_id[0]].append(" ")
            return
        if self._is_note_box(tag, a):
            self._flush()
            self.note_box = [tag]
            if a.get("id") and self._is_note(a):
                self.note_id = (a["id"], tag, 1)
                self.note_raw.setdefault(a["id"], [])
            return
        if self._is_note(a) and a.get("id"):
            self._flush()
            self.note_box = [tag]
            self.note_id = (a["id"], tag, 1)
            self.note_raw.setdefault(a["id"], [])
            return
        if tag == "sup":
            self.sup += 1
        if tag == "a" and (a.get("href") or "").startswith("#") and self.cell is None:
            link = " ".join((a.get("class") or "", a.get("role") or "", a.get("epub:type") or "",
                             a.get("href") or "", a.get("id") or "")).lower()
            self._drop_ref()
            self.ref = {"id": a["href"][1:], "text": [], "sup": self.sup > 0,
                        "noteish": any(w in link for w in self.NOTE_WORDS) or "#fn" in link}
            return
        if tag in self.SKIP:
            self.skip += 1
            if tag == "head":
                self.skip -= 1
            return
        if tag == "title":
            self.in_title = True
        if self.cell is not None:
            if tag == "table":
                self.outer.append((self.table, self.row, self.cell))
                self.table, self.row, self.cell = [], None, None
                return
            if tag not in ("td", "th", "tr"):
                if tag in ("br", "li", "hr") or tag in self.BLOCK:
                    self.cell.append(" ")
                return
        style = (a.get("style") or "").replace(" ", "").lower()
        if tag in self.INLINE or tag == "span":
            f = self.INLINE.get(tag, 0)
            if "font-weight:bold" in style or re.search(r"font-weight:[6-9]00", style):
                f |= BOLD
            if "font-style:italic" in style:
                f |= ITALIC
            if "text-decoration:underline" in style or "text-decoration-line:underline" in style:
                f |= UNDERLINE
            self.inline.append((tag, f))
            return
        if tag in ("ul", "ol"):
            self._flush()
            self.new_item = False
            self.lists.append(tag == "ol")
            start = a.get("start") or ""
            self.counts.append(int(start) - 1 if re.fullmatch(r"\d{1,9}", start) else 0)
            return
        align = a.get("align", "")
        al = "l"
        if "text-align:center" in style or align == "center":
            al = "c"
        elif "text-align:right" in style or align == "right":
            al = "r"
        elif "text-align:justify" in style or align == "justify":
            al = "j"
        if re.fullmatch(r"h[1-6]", tag):
            self._flush()
            self.kind, self.level, self.align = HEADING, int(tag[1]), al
        elif tag == "li":
            self._flush()
            self.kind, self.new_item = LIST_ITEM, True
            self.align = al
            if self.lists:
                value = a.get("value") or ""
                self.counts[-1] = int(value) if re.fullmatch(r"\d{1,9}", value) else self.counts[-1] + 1
        elif tag in self.BLOCK:
            self._flush()
            if self.new_item and self.lists:     # <li><p>words</p></li>: a list item all the same
                self.kind = LIST_ITEM
            self.align = al
            self.pre += tag == "pre"
        elif tag == "br":
            self.buf.append(("\n", self._flags()))
        elif tag == "hr" and "page-break" in (a.get("class") or ""):
            self._flush()
            self.blocks.append(Block(PAGE_BREAK))
        elif tag == "table":
            self._flush()
            if self.table is not None:           # the </table> of the one before is missing
                self._end_table()
            self.table = []
        elif tag == "caption" and self.table is not None:
            self._end_caption()
            self.caption = []
        elif tag == "tr" and self.table is not None:
            self._end_caption()
            self._end_row()
            self.row = []
        elif tag in ("td", "th") and self.table is not None:
            self._end_cell()
            if self.row is None:
                self.row = []
            self.cell = []

    def handle_endtag(self, tag):
        if self.note_box:
            if self.note_id and tag == self.note_id[1] and len(self.note_box) <= self.note_id[2]:
                self.note_id = None
            if self.note_box and self.note_box[-1] == tag:
                self.note_box.pop()
            elif tag in self.note_box:
                while self.note_box and self.note_box.pop() != tag:
                    pass
            if not self.note_box:
                self.note_id = None
            return
        if tag == "sup":
            self.sup = max(0, self.sup - 1)
        if tag == "a" and self.ref is not None:
            ref, self.ref = self.ref, None
            raw = "".join(ref["text"]).strip()
            label = raw.strip("[]() .")
            is_note = (len(label) <= 4 and label and (ref["sup"] or ref["noteish"]) and
                       re.fullmatch(r"[0-9]{1,3}|[ivxlc]{1,6}|[a-z]|[*\u2020\u2021\u00a7\u00b6#]{1,3}",
                                    label))
            if is_note:
                used = set(self.refs.values())
                if self.refs.get(ref["id"]) not in (None, label) or (label in used and
                                                                    self.refs.get(ref["id"]) != label):
                    label = str(len(self.refs) + 1)
                self.refs[ref["id"]] = label
                self.buf.append((f"[{label}]", self._flags()))
            else:
                self.buf.append(("".join(ref["text"]), self._flags()))
            return
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag == "title":
            self.in_title = False
        if tag in self.INLINE or tag == "span":
            for k in range(len(self.inline) - 1, -1, -1):     # close the matching element
                if self.inline[k][0] == tag:
                    del self.inline[k]
                    break
            return
        if tag in ("ul", "ol"):
            self._flush()
            if self.lists:
                self.lists.pop()
                self.counts.pop()
            return
        if tag in ("td", "th"):
            self._end_cell()
        elif tag == "caption":
            self._end_caption()
        elif tag == "tr":
            self._end_row()
        elif tag == "table":
            if self.table is not None:
                self._end_table()
        elif self.cell is not None:
            if tag == "li" or tag in self.BLOCK:
                self.cell.append(" ")
        elif re.fullmatch(r"h[1-6]", tag) or tag == "li" or tag in self.BLOCK:
            self._flush()
            if tag == "li":
                self.new_item = False
            elif self.new_item and self.lists:
                self.kind = LIST_ITEM
            if tag == "pre":
                self.pre = max(0, self.pre - 1)

    def handle_data(self, data):
        if self.in_title:
            self.title += data
            return
        if self.skip:
            return
        if self.note_box or self.note_id:
            if self.note_id:
                self.note_raw[self.note_id[0]].append(data)
            return
        if self.ref is not None:
            self.ref["text"].append(data)
            return
        if self.cell is not None:
            self.cell.append(data)
        elif self.caption is not None:
            self.caption.append(data)
        elif self.table is not None:
            if data.strip():                     # between the cells: browsers show it above the table
                self.caption = [data]
                self._end_caption()
        else:
            if not self.pre:                     # where the line of the file ends is not the text's
                data = re.sub(r"[ \t\r\n\f]+", " ", data)
            self.buf.append((data, self._flags()))


def html_to_blocks(text: str) -> tuple[list[Block], str]:
    p = _HTMLBlocks()
    p.feed(text)
    p.close()
    p._flush()
    return list_starts(p.blocks), html.unescape(p.title.strip())


# ----------------------------------------------------------------------
# images
# ----------------------------------------------------------------------
def prepare_photo(img, opts: dict):
    """An image ready for OCR: camera orientation, transparency on white, small images
    (screenshots, phone crops) enlarged so the letters are big enough for OCR."""
    from PIL import Image, ImageOps
    if opts.get("exif_rotate", True):
        try:
            img = ImageOps.exif_transpose(img)
        except Exception:
            pass
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        img = Image.alpha_composite(white, rgba)
    img = img.convert("RGB")
    longest = max(img.size)
    if opts.get("enlarge", True) and 0 < longest < 1800:
        f = min(3.0, 2400 / longest)
        img = img.resize((round(img.width * f), round(img.height * f)), Image.LANCZOS)
    return img


def _load_image(p: Path, config=None) -> Document:
    from PIL import Image
    img = Image.open(str(p))
    frames = getattr(img, "n_frames", 1) or 1
    if img.format in ("PNG", "WEBP", "AVIF", "GIF") and frames > 1:
        frames = 1                     # animations: the first picture only
    pages = [Page(blocks=None, has_image=True) for _ in range(frames)]

    def renderer(index: int, dpi: int):
        img.seek(index)
        opts = config["images"] if config is not None else {}
        return prepare_photo(img.copy(), opts)

    return Document(path=str(p), kind="image", title=p.stem, pages=pages,
                    loader=lambda i: [], image_renderer=renderer, closer=img.close,
                    metadata={"size": f"{img.width} x {img.height}", "frames": frames})


def is_supported(path: str, config=None) -> bool:
    """A known document type that is turned on in Preferences, File types."""
    return os.path.splitext(path)[1].lower() in allowed_extensions(config)
