"""Blocks -> semantic HTML: real headings, paragraphs, bulleted and numbered lists, tables with
a header row, and inline bold / italic / underline. Used by the document view (what NVDA reads
like a Word document) and for saving HTML when a document has inline formatting or numbered
lists, which the C exporter does not know."""
from __future__ import annotations

import html
import re

from .document import (BOLD, HEADING, ITALIC, LIST_ITEM, NUMBERED, PAGE_BREAK, TABLE,
                       UNDERLINE, Block, clean, list_numbers)

ALIGN_CSS = {"c": "center", "r": "right", "j": "justify"}
_BREAKS = str.maketrans({"\v": "\n", "\u2028": "\n", "\u2029": "\n", "\r": None})


def _soft_breaks(text: str) -> str:
    """A vertical tab or a Unicode line separator is a line break (<br>), never a character a
    screen reader reads aloud as "vertical tab"."""
    return clean(text.translate(_BREAKS))


def _inline(text: str, flags: int) -> str:
    s = html.escape(_soft_breaks(text), quote=False).replace("\n", "<br>")
    if flags & UNDERLINE:
        s = f"<u>{s}</u>"
    if flags & ITALIC:
        s = f"<i>{s}</i>"
    if flags & BOLD:
        s = f"<b>{s}</b>"
    return s


def _mark_refs(s: str, notes: dict | None, mode: str) -> str:
    """Footnote references "[label]" (already escaped HTML) -> superscript references."""
    if not notes:
        return s

    def ref(m):
        label = html.unescape(m.group(1))
        if label not in notes:
            return m.group(0)
        key = re.sub(r"\W", lambda c: f"_{ord(c.group(0)):x}", label)
        if mode == "view":
            return (f'<sup class="fn" contenteditable="false" data-fn="{html.escape(label)}">'
                    f"{m.group(0)}</sup>")
        return (f'<sup><a href="#fn-{key}" id="fnref-{key}" role="doc-noteref">{m.group(0)}</a>'
                "</sup>")
    return re.sub(r"\[([^\[\]<>]{1,8})\]", ref, s)


def notes_html(notes: dict, mode: str = "file") -> str:
    """The footnotes after the document: a section a screen reader can find ("Footnotes"
    heading, one paragraph per note, links back to the reference in files)."""
    if not notes:
        return ""
    items = []
    for label, text in notes.items():
        key = re.sub(r"\W", lambda c: f"_{ord(c.group(0)):x}", label)
        body = html.escape(text, quote=False).replace("\n", "<br>")
        if mode == "view":
            items.append(f'<p id="fn-{key}">[{html.escape(label)}] {body}</p>')
        else:
            items.append(f'<li id="fn-{key}" role="doc-footnote"><p>[{html.escape(label)}] {body} '
                         f'<a href="#fnref-{key}" role="doc-backlink" aria-label="Back">\u21a9</a>'
                         "</p></li>")
    if mode == "view":
        return ('<aside id="notes" aria-label="Footnotes"><h2>Footnotes</h2>' + "".join(items) +
                "</aside>")
    return ('<section class="footnotes" role="doc-endnotes"><h2>Footnotes</h2>'
            '<ol style="list-style:none;padding-left:0">\n' + "\n".join(items) + "\n</ol></section>")


def block_inner(b: Block, notes: dict | None = None, mode: str = "file") -> str:
    """The inline content of a heading, paragraph or list item."""
    return _mark_refs(_block_inner(b), notes, mode)


def _block_inner(b: Block) -> str:
    runs = b.valid_runs()
    base = b.flags & (BOLD | ITALIC | UNDERLINE)
    if b.kind == HEADING:
        base &= ~BOLD                       # headings are bold already
    if runs:
        strip = BOLD if b.kind == HEADING else 0
        return "".join(_inline(t, (int(f) | base) & ~strip) for t, f in runs)
    return _inline(b.text, base)


def _attrs(b: Block) -> str:
    css = ALIGN_CSS.get(b.align or "l")
    return f' style="text-align:{css}"' if css else ""


def blocks_to_html(blocks: list[Block], sep: str = "", notes: dict | None = None,
                   mode: str = "file", page_starts: dict | None = None) -> str:
    """The body content (no <html> or <body>). sep goes between block elements only: none for
    the document view (its editing must never meet stray text nodes), a line break for files."""
    out: list[str] = []
    lists: list[str] = []                    # the open lists: "ul" / "ol", one inside the other
    counts: list[int] = []                   # the number of the last item of each

    def close_lists(depth: int = 0):
        while len(lists) > depth:
            # an inner list stands inside the item before it
            out[-1] += f"</li></{lists.pop()}>"
            counts.pop()

    numbers = list_numbers(blocks, gaps=mode == "view")
    starts = page_starts or {}
    marks = mode == "view" and len(starts) > 1
    for bi, b in enumerate(blocks):
        # the document view marks where each page of the document starts (go to page)
        pg = f' data-page="{starts[bi]}"' if bi in starts else ""
        if marks and bi in starts:
            # a visible "Page N" line, page by page as in the page view; not part of the text
            # (not editable, left out when the view is read back)
            from .i18n import tr
            close_lists()
            label = html.escape(tr(f"Page {starts[bi]}"), quote=False)
            out.append(f'<p class="page-mark" contenteditable="false"{pg}>{label}</p>')
        if mode == "view" and bi and b.gap > 0 and b.kind != PAGE_BREAK:
            # the document's blank lines as empty paragraphs (read as "blank"); reading the
            # view back turns them into the gap again
            close_lists()
            out.append('<p class="blank"><br></p>' * min(b.gap, 50))
        if b.kind == LIST_ITEM:
            tag = "ol" if b.flags & NUMBERED else "ul"
            depth = min(b.level, len(lists)) + 1         # the list this item is in
            close_lists(depth)
            if len(lists) == depth and lists[-1] != tag:
                close_lists(depth - 1)
            n = numbers[bi]
            if len(lists) < depth:
                first = f' start="{n}"' if tag == "ol" and n != 1 else ""
                if lists:
                    out[-1] += f"<{tag}{first}>"
                else:
                    out.append(f"<{tag}{first}>")
                lists.append(tag)
                counts.append(n - 1)
            else:
                out[-1] += "</li>"
            value = f' value="{n}"' if tag == "ol" and n != counts[-1] + 1 else ""
            counts[-1] = n
            out.append(f"<li{value}{_attrs(b)}{pg}>{block_inner(b, notes, mode)}")
            continue
        close_lists()
        if b.kind == HEADING:
            lv = max(1, min(6, b.level or 1))
            out.append(f"<h{lv}{_attrs(b)}{pg}>{block_inner(b, notes, mode)}</h{lv}>")
        elif b.kind == TABLE and b.rows:
            ncols = max(len(r) for r in b.rows)
            rows = []
            for ri, r in enumerate(b.rows):
                cell = "th" if ri == 0 and len(b.rows) > 1 else "td"
                cells = "".join(f"<{cell}>{html.escape(r[ci] if ci < len(r) else '', quote=False)}"
                                f"</{cell}>" for ci in range(ncols))
                rows.append(f"<tr>{cells}</tr>")
            out.append(f"<table{pg}><tbody>" + "".join(rows) + "</tbody></table>")
        elif b.kind == PAGE_BREAK:
            out.append('<hr class="page-break">')
        else:
            out.append(f"<p{_attrs(b)}{pg}>{block_inner(b, notes, mode)}</p>")
    close_lists()
    return sep.join(out)


def html_document(blocks: list[Block], title: str, lang: str, font: str, size: int,
                  notes: dict | None = None) -> str:
    """A complete, accessible HTML file."""
    body = (blocks_to_html(blocks, "\n", notes) + "\n" + notes_html(notes or {})).replace("<hr class=\"page-break\">",
                                          '<hr class="page-break" style="page-break-after:always">')
    return ("<!DOCTYPE html>\n"
            f'<html lang="{html.escape(lang or "en")}">\n<head>\n<meta charset="utf-8">\n'
            f"<title>{html.escape(title or '')}</title>\n"
            "<style>\n"
            f"body {{ font-family: '{font}', 'Nirmala UI', sans-serif; font-size: {int(size)}pt;"
            " line-height: 1.5; max-width: 50em; margin: 2em auto; padding: 0 1em; }\n"
            "table { border-collapse: collapse; margin: 1em 0; }\n"
            "th, td { border: 1px solid #888; padding: 0.3em 0.6em; text-align: left; }\n"
            "</style>\n</head>\n<body>\n" + body + "\n</body>\n</html>\n")


def has_rich_content(blocks) -> bool:
    """Inline formatting or numbered lists, which only the Python writers keep."""
    for b in blocks:
        if b.valid_runs() or (b.kind == LIST_ITEM and (b.flags & NUMBERED or b.level)):
            return True
    return False
