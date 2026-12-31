"""Save extracted text as Word, RTF, HTML, plain text or Markdown."""
from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from pathlib import Path

from . import native
from .ocr.indic import language_tag
from .document import (BOLD, EMPTY_LINE, HEADING, ITALIC, LIST_ITEM, NUMBERED, PAGE_BREAK,
                       PARAGRAPH, TABLE, UNDERLINE, Block, list_numbers, rejoin_pages,
                       serialize_pages, with_numbers, xml_text)

log = logging.getLogger(__name__)

FORMATS = [
    # key, description, extension
    ("docx", "Word document (*.docx)", ".docx"),
    ("rtf", "Rich Text Format (*.rtf)", ".rtf"),
    ("html", "Web page (*.html)", ".html"),
    ("txt", "Plain text (*.txt)", ".txt"),
    ("md", "Markdown (*.md)", ".md"),
    ("brf", "Braille Ready File (*.brf)", ".brf"),
]
EXT_TO_FORMAT = {ext: key for key, _, ext in FORMATS}
EXT_TO_FORMAT.update({".htm": "html", ".markdown": "md", ".text": "txt"})


def save_wildcard() -> str:
    return "|".join(f"{desc}|*{ext}" for _, desc, ext in FORMATS)


def format_for_path(path: str, default: str = "txt") -> str:
    return EXT_TO_FORMAT.get(Path(path).suffix.lower(), default)


# Saving a text, Markdown or RTF file back into itself (Ctrl+S on an opened file):
# the text is written in the file's own format, without page markers or virtual pages.
SOURCE_FORMATS = {"txt": "src-txt", "md": "src-md", "rtf": "src-rtf"}


def _md_inline(b: Block) -> str:
    """Markdown text of a block with **bold** and *italic* (underline has no Markdown)."""
    runs = b.valid_runs() or [[b.text, b.flags if b.kind != HEADING else 0]]
    out = []
    for text, f in runs:
        core = text.strip()
        if not core or not int(f) & (BOLD | ITALIC):
            out.append(text)
            continue
        lead, trail = text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]
        mark = ("**" if int(f) & BOLD else "") + ("*" if int(f) & ITALIC else "")
        out.append(f"{lead}{mark}{core}{mark[::-1]}{trail}")
    return "".join(out)


def _expand_gaps(pages: list[list[Block]]) -> list[list[Block]]:
    """The blank lines of an RTF file (Block.gap) as empty paragraphs again."""
    return [[e for b in page for e in [Block(EMPTY_LINE)] * b.gap + [b]] for page in pages]


def source_text(pages: list[list[Block]], markdown: bool = False, keep_gaps: bool = False) -> str:
    """Blocks -> plain text or Markdown as a person would type it. keep_gaps: the blank lines
    the text file had (Block.gap), instead of one blank line between paragraphs."""
    out: list[str] = []
    prev = None
    flat = [b for page in pages for b in page]
    for b, number in zip(flat, list_numbers(flat, gaps=False)):
        if b.kind == PAGE_BREAK:
            continue
        if b.kind == TABLE and b.rows:
            if markdown:
                rows = [["" if c is None else c.replace("|", "\\|") for c in r] for r in b.rows]
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
                lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                text = "\n".join(lines)
            else:
                text = "\n".join("\t".join(r) for r in b.rows)
        elif b.kind == HEADING:
            text = ("#" * max(1, min(6, b.level or 1)) + " " if markdown else "") + \
                (_md_inline(b) if markdown else b.text).replace("\n", " ")
        elif b.kind == LIST_ITEM:
            body = _md_inline(b) if markdown else b.text
            numbered = re.match(r"^\s*(\d+|[a-zA-Z]|[ivxIVX]+)[.)]\s", b.text)
            if numbered:
                text = body
            elif b.flags & NUMBERED:
                text = f"{number}. {body}"
            else:
                text = "- " + body
            text = "    " * b.level + text              # an item inside another item
        else:
            text = _md_inline(b) if markdown else b.text
        if out and keep_gaps:
            out.append("\n" * (1 + b.gap))
        elif out:
            out.append("\n" if prev == LIST_ITEM and b.kind == LIST_ITEM else "\n\n")
        out.append(text)
        prev = b.kind
    return "".join(out) + "\n"


def encode_text(text: str, encoding: str, newline: str) -> bytes:
    """Encode in the file's own encoding; UTF-8 when the text no longer fits in it."""
    text = text.replace("\r\n", "\n").replace("\n", newline)
    enc = (encoding or "utf-8").lower()
    if enc in ("utf-16-le", "utf-16-be", "utf-16"):
        return text.encode("utf-16")                 # with BOM, like the original
    try:
        return text.encode(enc)
    except (UnicodeEncodeError, LookupError):
        return text.encode("utf-8-sig")


def _with_notes_section(pages: list[list[Block]], notes: dict | None) -> list[list[Block]]:
    """Formats without footnotes of their own: the notes as a last "Footnotes" section."""
    if not notes:
        return pages
    section = [Block(HEADING, "Footnotes", 2)] + [Block(PARAGRAPH, f"[{k}] {v}")
                                                  for k, v in notes.items()]
    return [list(p) for p in pages[:-1]] + [list(pages[-1] if pages else []) + section]


def _markdown_notes(text: str, notes: dict | None) -> str:
    """Markdown footnotes: "[1]" -> "[^1]" and the definitions at the end."""
    if not notes:
        return text
    for label in notes:
        text = text.replace(f"[{label}]", f"[^{label}]")
    defs = "\n".join(f"[^{k}]: {v.replace(chr(10), ' ')}" for k, v in notes.items())
    return text.rstrip("\n") + "\n\n" + defs + "\n"


def export(pages: list[list[Block]], path: str, fmt: str, title: str, config,
           labels: list[str] | None = None, braille_cfg: dict | None = None,
           source: dict | None = None, notes: dict | None = None) -> None:
    """labels = print page numbers of the pages (braille print page indicators);
    braille_cfg = braille settings to use instead of the saved ones;
    source = {"encoding", "newline"} of the opened file for the src-* formats."""
    ex = config["export"]
    breaks = bool(ex.get("include_page_breaks", True))
    if fmt.startswith("src-") or (not breaks and fmt not in ("brf", "ubrl")):
        pages = rejoin_pages(pages)            # a long paragraph shown as several parts is one again
    sample = " ".join(b.plain() for page in pages for b in page)[:20000]
    lang = ex.get("html_lang", "auto")
    if not lang or lang == "auto":
        lang = language_tag(sample)            # kn, hi, ta... so screen readers switch voice
    tmp = path + ".sharadareader-tmp"
    source = source or {}
    try:
        if fmt == "docx":
            _export_docx(pages, tmp, title, ex, breaks, lang, notes,
                         keep_gaps=bool(source.get("blank_lines")))
        elif fmt in ("brf", "ubrl"):
            from . import braille
            cfg = dict(braille_cfg or config["braille"])
            cfg["output"] = "unicode" if fmt == "ubrl" else "brf"
            with open(tmp, "wb") as fh:
                fh.write(braille.convert(_with_notes_section(pages, notes), cfg, labels))
        elif fmt in ("src-txt", "src-md"):
            if fmt == "src-md":
                text = _markdown_notes(source_text(pages, markdown=True), notes)
            else:
                text = source_text(_with_notes_section(pages, notes), keep_gaps=True)
            with open(tmp, "wb") as fh:
                fh.write(encode_text(text, source.get("encoding", "utf-8"),
                                     source.get("newline", "\r\n")))
        elif fmt == "src-rtf":
            stream = serialize_pages(_rtf_numbers(_expand_gaps(_with_notes_section(pages, notes))),
                                     False)
            data = native.lib().export_rtf(stream, title, ex.get("docx_font", "Calibri"),
                                           int(ex.get("docx_font_size", 11)))
            with open(tmp, "wb") as fh:
                fh.write(data.encode("ascii", "replace"))
        else:
            from .richhtml import has_rich_content
            rich = has_rich_content(b for page in pages for b in page) or bool(notes)
            plain_pages = _with_notes_section(pages, notes)
            stream = serialize_pages(_rtf_numbers(plain_pages) if fmt == "rtf" else
                                     [with_numbers(page) for page in plain_pages], breaks)
            lib = native.lib()
            if fmt == "rtf":
                data = lib.export_rtf(stream, title, ex.get("docx_font", "Calibri"),
                                      int(ex.get("docx_font_size", 11))).encode("ascii", "replace")
            elif fmt == "html" and rich:
                from .richhtml import html_document
                blocks = [b for i, page in enumerate(pages)
                          for b in ([Block(PAGE_BREAK)] if i and breaks else []) + list(page)]
                data = html_document(blocks, title, lang, ex.get("docx_font", "Calibri"),
                                     int(ex.get("docx_font_size", 11)), notes).encode("utf-8")
            elif fmt == "html":
                data = lib.export_html(stream, title, lang,
                                       ex.get("docx_font", "Calibri"),
                                       int(ex.get("docx_font_size", 11))).encode("utf-8")
            elif fmt == "md" and rich:
                data = _markdown_notes(source_text(pages, markdown=True), notes).encode("utf-8")
            elif fmt == "md":
                data = lib.export_markdown(stream).encode("utf-8")
            else:
                text = lib.export_text(stream, int(ex.get("text_line_width", 0)))
                # an encoding without the letters of the text would write "?" for each of them
                data = encode_text(text, ex.get("text_encoding", "utf-8"), "\r\n")
            with open(tmp, "wb") as fh:
                fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    log.info("exported %d pages to %s (%s)", len(pages), path, fmt)


def _set_complex_font(run_or_style, latin: str, complex_font: str, lang: str = "en"):
    """Make Indic / complex scripts (e.g. Kannada) render with a suitable font and
    mark their language so Word's proofing and screen readers handle them."""
    from docx.oxml.ns import qn
    rpr = run_or_style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    fonts.set(qn("w:ascii"), latin)
    fonts.set(qn("w:hAnsi"), latin)
    fonts.set(qn("w:cs"), complex_font)
    lng = rpr.find(qn("w:lang"))
    if lng is None:
        lng = rpr.makeelement(qn("w:lang"), {})
        rpr.append(lng)
    lng.set(qn("w:val"), "en-US" if lang == "en" else f"{lang}-IN")
    if lang != "en":
        lng.set(qn("w:bidi"), f"{lang}-IN")       # Word keeps complex-script language here


_REF = re.compile(r"\[([^\[\]]{1,8})\]")
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


class _DocxNotes:
    """Footnote references written as real Word footnotes (labels i, ii, iii as endnotes);
    Word numbers them itself. The notes parts are added to the file after saving."""

    def __init__(self, notes: dict | None):
        self.notes = dict(notes or {})
        self.ids: dict[str, tuple[str, int]] = {}

    def ref(self, label: str) -> tuple[str, int]:
        if label not in self.ids:
            kind = "endnote" if re.fullmatch(r"[ivxlc]+", label) else "footnote"
            n = sum(1 for k, _ in self.ids.values() if k == kind) + 1
            self.ids[label] = (kind, n)
        return self.ids[label]

    def unused(self) -> dict:
        return {k: v for k, v in self.notes.items() if k not in self.ids}

    def add_parts(self, path: str):
        """Write footnotes.xml / endnotes.xml with their relationships into the saved file."""
        if not self.ids:
            return
        import html as _h
        import shutil
        import zipfile
        parts = {}
        for kind in ("footnote", "endnote"):
            items = [(n, label) for label, (k, n) in self.ids.items() if k == kind]
            if not items:
                continue
            body = (f'<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p>'
                    f'</w:{kind}><w:{kind} w:type="continuationSeparator" w:id="0"><w:p><w:r>'
                    f'<w:continuationSeparator/></w:r></w:p></w:{kind}>')
            for n, label in sorted(items):
                paras = xml_text(self.notes.get(label, "")).split("\n") or [""]
                ps = []
                for i, text in enumerate(paras):
                    mark = (f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:{kind}Ref/>'
                            f'</w:r><w:r><w:t xml:space="preserve"> </w:t></w:r>' if i == 0 else "")
                    ps.append(f'<w:p>{mark}<w:r><w:t xml:space="preserve">{_h.escape(text, quote=False)}'
                              "</w:t></w:r></w:p>")
                body += f'<w:{kind} w:id="{n}">{"".join(ps)}</w:{kind}>'
            parts[kind] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                           f'<w:{kind}s xmlns:w="{_W}">{body}</w:{kind}s>')
        tmp = path + ".notes"
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "word/_rels/document.xml.rels":
                    rels = "".join(
                        f'<Relationship Id="rIdSharada{kind}" Type="http://schemas.openxmlformats.'
                        f'org/officeDocument/2006/relationships/{kind}s" Target="{kind}s.xml"/>'
                        for kind in parts)
                    data = data.decode("utf-8").replace("</Relationships>",
                                                        rels + "</Relationships>").encode("utf-8")
                elif item.filename == "[Content_Types].xml":
                    types = "".join(
                        f'<Override PartName="/word/{kind}s.xml" ContentType="application/vnd.'
                        f'openxmlformats-officedocument.wordprocessingml.{kind}s+xml"/>'
                        for kind in parts)
                    data = data.decode("utf-8").replace("</Types>", types + "</Types>").encode("utf-8")
                zout.writestr(item, data)
            for kind, xml in parts.items():
                zout.writestr(f"word/{kind}s.xml", xml.encode("utf-8"))
        shutil.move(tmp, path)


def _rtf_numbers(pages: list[list[Block]]) -> list[list[Block]]:
    """The RTF writer gets the number of a numbered list item as its level."""
    return [[replace(b, level=n) if b.kind == LIST_ITEM and b.flags & NUMBERED else b
             for b, n in zip(page, list_numbers(page))] for page in pages]


def _new_numbering(d, style: str, first: int = 1):
    """The id of a new numbered list that starts at `first`. With only the style every numbered list of
    the file is one list: the second one went on with 4, 5, 6."""
    try:
        numbering = d.part.numbering_part.element
        used = d.styles[style].element.pPr.numPr.numId.val
        num = numbering.add_num(numbering.num_having_numId(used).abstractNumId.val)
        num.add_lvlOverride(ilvl=0).add_startOverride(first)
        return num.numId
    except (AttributeError, KeyError, ValueError):
        log.debug("no numbering of its own for a list", exc_info=True)
        return None


def _export_docx(pages, path, title, ex, breaks, lang="en", notes=None, keep_gaps=False):
    """keep_gaps: the empty paragraphs (Block.gap) of an opened Word document, saved again."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    align_map = {"l": WD_ALIGN_PARAGRAPH.LEFT, "c": WD_ALIGN_PARAGRAPH.CENTER,
                 "r": WD_ALIGN_PARAGRAPH.RIGHT, "j": WD_ALIGN_PARAGRAPH.JUSTIFY}
    d = docx.Document()
    d.core_properties.title = xml_text(title)[:255]          # Word allows no longer title
    d.core_properties.comments = "Created with Sharada Reader"
    font = ex.get("docx_font", "Calibri")
    cs_font = ex.get("complex_script_font", "Nirmala UI")
    normal = d.styles["Normal"]
    normal.font.name = font
    normal.font.size = Pt(int(ex.get("docx_font_size", 11)))
    _set_complex_font(normal, font, cs_font, lang)
    for name in ("Heading 1", "Heading 2", "Heading 3", "Heading 4", "Heading 5", "Heading 6",
                 "Title"):
        try:
            _set_complex_font(d.styles[name], font, cs_font, lang)
        except KeyError:
            pass
    d.core_properties.language = lang
    fn = _DocxNotes(notes)

    numbers = iter(list_numbers([b for page in pages for b in page], gaps=False))
    lists: dict[int, tuple] = {}                      # level -> its numbering and last number
    for pi, page in enumerate(pages):
        if pi and breaks:
            d.add_page_break()
        for bi, b in enumerate(page):
            if keep_gaps and b.gap > 0 and b.kind != PAGE_BREAK and (bi or pi):
                for _ in range(b.gap):
                    d.add_paragraph()             # the document's blank lines
            number = next(numbers)
            if b.kind == PAGE_BREAK:
                d.add_page_break()
            elif b.kind == HEADING:
                if b.valid_runs() or (fn.notes and _REF.search(b.text)):
                    p = d.add_heading("", level=max(1, min(9, b.level or 1)))
                    _add_runs(p, b, fn)
                else:
                    p = d.add_heading(xml_text(b.text), level=max(1, min(9, b.level or 1)))
                p.alignment = align_map.get(b.align, WD_ALIGN_PARAGRAPH.LEFT)
            elif b.kind == LIST_ITEM:
                deep = f" {min(3, b.level + 1)}" if b.level else ""       # Word has three depths
                name = ("List Number" if b.flags & NUMBERED else "List Bullet") + deep
                p = d.add_paragraph(style=name)
                if b.flags & NUMBERED:
                    num_id, last = lists.get(b.level, (None, -1))
                    if number != last + 1:
                        num_id = _new_numbering(d, name, number)
                    lists[b.level] = num_id, number
                    if num_id is not None:
                        p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = num_id
                _add_runs(p, b, fn)
                if b.align in ("c", "r", "j"):
                    p.alignment = align_map[b.align]
            elif b.kind == TABLE and b.rows:
                ncols = max(len(r) for r in b.rows)
                t = d.add_table(rows=len(b.rows), cols=ncols)
                t.style = "Table Grid"
                for ri, row in enumerate(b.rows):
                    for ci in range(ncols):
                        t.cell(ri, ci).text = xml_text(row[ci]) if ci < len(row) else ""
                # first row is a header row that repeats on each page (screen readers
                # announce it as column headers)
                trpr = t.rows[0]._tr.get_or_add_trPr()
                hdr = OxmlElement("w:tblHeader")
                hdr.set(qn("w:val"), "true")
                trpr.append(hdr)
                for cell in t.rows[0].cells:
                    for par in cell.paragraphs:
                        for run in par.runs:
                            run.bold = True
            else:
                p = d.add_paragraph()
                _add_runs(p, b, fn)
                p.alignment = align_map.get(b.align, WD_ALIGN_PARAGRAPH.LEFT)
    rest = fn.unused()                       # notes without a reference: listed at the end
    if rest:
        d.add_heading("Footnotes", level=2)
        for label, text in rest.items():
            d.add_paragraph(xml_text(f"[{label}] {text}"))
    d.save(path)
    fn.add_parts(path)


def _add_runs(p, b: Block, fn: "_DocxNotes | None" = None):
    """The text of a block as Word runs: inline bold / italic / underline, line breaks, and
    footnote references as real Word footnotes."""
    whole = b.flags if b.kind != HEADING else 0
    for text, f in (b.valid_runs() or [[b.text, 0]]):
        f = int(f) | (whole & (BOLD | ITALIC | UNDERLINE))
        if fn is not None and fn.notes:
            pos = 0
            for m in _REF.finditer(text):
                if m.group(1) not in fn.notes:
                    continue
                if m.start() > pos:
                    _add_text(p, text[pos:m.start()], f)
                kind, n = fn.ref(m.group(1))
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn
                run = p.add_run()
                rpr = run._r.get_or_add_rPr()
                va = OxmlElement("w:vertAlign")
                va.set(qn("w:val"), "superscript")
                rpr.append(va)
                ref = OxmlElement(f"w:{kind}Reference")
                ref.set(qn("w:id"), str(n))
                run._r.append(ref)
                pos = m.end()
            text = text[pos:]
        _add_text(p, text, f)


def _add_text(p, text: str, f: int):
    if not text:
        return
    lines = xml_text(text).split("\n")
    for li, line in enumerate(lines):
        run = p.add_run(line)
        run.bold = bool(f & BOLD) or None
        run.italic = bool(f & ITALIC) or None
        run.underline = bool(f & UNDERLINE) or None
        if li < len(lines) - 1:
            run.add_break()
