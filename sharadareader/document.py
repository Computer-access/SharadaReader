"""Document model: a document is a list of pages, a page is a list of blocks."""
from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass, field, replace
from itertools import groupby
from operator import itemgetter
from typing import Callable, Optional

RS, US, GS, FS = "\x1e", "\x1f", "\x1d", "\x1c"
# control characters are no text, and a Word file or a DAISY book must not hold any (PDF files often
# have one where a hyphen or a space was); tab, line break, \v and \f have a meaning and stay
_NO_TEXT = {chr(c): None for c in range(32) if chr(c) not in "\t\n\v\f\r"}
_NO_TEXT.update({"\ufffe": None, "\uffff": None})
_CTRL = str.maketrans({**_NO_TEXT, RS: " ", US: " ", GS: " ", FS: " ", "\x00": " "})
_XML = str.maketrans({**_NO_TEXT, RS: " ", US: " ", GS: " ", FS: " ", "\x00": " ",
                      "\v": "\n", "\f": " ", "\r": None})
_SURROGATE = re.compile("[\ud800-\udfff]")

HEADING, PARAGRAPH, LIST_ITEM, TABLE, PAGE_BREAK = "H", "P", "L", "T", "B"
EMPTY_LINE = "E"        # from the RTF reader only: an empty paragraph (see blank_lines_to_gaps)
MAX_GAP = 9             # more blank lines in a row than this are shown as this many
KIND_NAMES = {HEADING: "Heading", PARAGRAPH: "Paragraph", LIST_ITEM: "List item",
              TABLE: "Table"}

BOLD, ITALIC, UNDERLINE = 1, 2, 4
NUMBERED = 8            # list items: a numbered list (1. 2. 3.) instead of bullets
RUN_FLAGS = BOLD | ITALIC | UNDERLINE


def clean(text: str) -> str:
    return (text or "").translate(_CTRL)


def xml_text(text: str) -> str:
    """The text without the characters an XML file (Word, DAISY) may not hold."""
    return _SURROGATE.sub("", (text or "").translate(_XML))


@dataclass
class Block:
    kind: str = PARAGRAPH
    text: str = ""
    level: int = 0
    align: str = "l"
    flags: int = 0
    rows: Optional[list[list[str]]] = None   # tables only
    # Inline formatting (a few bold or italic words): [[text, flags], ...] whose texts joined
    # are exactly `text`. None = the whole block has `flags`. Kept only while it matches the
    # text; anything that changes the text without updating runs must call set_text().
    runs: Optional[list[list]] = None
    # Blank lines before this block in a plain text or RTF file, shown as real empty lines.
    gap: int = 0
    # A new section of the document starts with this block (a Word section break); braille
    # shows it with a blank line. Kept in memory only.
    section: bool = False
    # A part of one long paragraph or list item cut to keep the pages small (split_block): what
    # stood between it and the part before it, so that saving puts them together again.
    join: Optional[str] = None
    # Numbered lists count by themselves. More than 0: a list starts here with this number.
    # Less than 0: the list goes on from the page before, where this item was number -n.
    number: int = 0

    def set_text(self, text: str):
        if text != self.text:
            self.text = text
            self.runs = None

    def valid_runs(self) -> Optional[list[list]]:
        """The runs when they still describe the text, else None."""
        if not self.runs or self.kind == TABLE:
            return None
        if "".join(r[0] for r in self.runs) != self.text:
            return None
        return self.runs

    def plain(self) -> str:
        if self.kind == TABLE and self.rows:
            return "\n".join("\t".join(r) for r in self.rows)
        return self.text

    def describe(self) -> str:
        if self.kind == HEADING:
            return f"Heading level {self.level}"
        if self.kind == TABLE and self.rows:
            cols = max((len(r) for r in self.rows), default=0)
            return f"Table with {len(self.rows)} rows and {cols} columns"
        return KIND_NAMES.get(self.kind, "Text")


@dataclass
class Page:
    blocks: Optional[list[Block]] = None      # None = not loaded yet
    source: str = "text"                      # text | ocr | empty | edited
    needs_ocr: bool = False
    has_image: bool = False
    label: str = ""
    garbled: bool = False                     # text layer in an old non-Unicode font
    notes: dict = field(default_factory=dict)  # footnotes of this page (PDF): label -> text
    # A part of a long text cut only to keep pages small (paginate): it continues the page before
    # it, so no print page break is between them (braille has no page change line there).
    cont: bool = False
    # The text was read with OCR (also when corrected since): corrections are kept on disk with
    # the recognised pages (ocrstore), so correcting can stop and go on later.
    recognised: bool = False

    def text(self) -> str:
        return "\n".join(b.plain() for b in (self.blocks or []))


@dataclass
class Document:
    path: str = ""
    kind: str = "txt"
    title: str = ""
    pages: list[Page] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    loader: Optional[Callable[[int], list[Block]]] = None
    image_renderer: Optional[Callable[[int, int], object]] = None   # (page, dpi) -> PIL
    closer: Optional[Callable[[], None]] = None
    modified: bool = False
    save_path: str = ""
    save_format: str = ""
    source: dict = field(default_factory=dict)  # text files: {"encoding", "newline"} of the file
    lock: threading.RLock = field(default_factory=threading.RLock)
    # Footnotes and endnotes of the whole document (Word, HTML, Markdown): label -> text.
    # In the text a reference is written "[label]", e.g. "[1]", "[*]", "[iv]".
    footnotes: dict = field(default_factory=dict)
    closed: bool = False                   # close() was called

    def notes_for(self, index: int) -> dict:
        """Notes that a reference on page `index` can point to."""
        page = self.pages[index] if 0 <= index < len(self.pages) else None
        if page is not None and page.notes:
            return {**self.footnotes, **page.notes}
        return self.footnotes

    def has_notes(self) -> bool:
        return bool(self.footnotes) or any(p.notes for p in self.pages)

    def all_notes(self) -> list[tuple[int, int, str, str]]:
        """(page, offset of the reference in the page text, label, text) in reading order;
        a note whose reference is not found is listed at the end (page -1)."""
        out, seen = [], set()
        for i, page in enumerate(self.pages):
            known = self.notes_for(i)
            if not known or page.blocks is None:
                continue
            from .editor import page_display_text
            text = page_display_text(page.blocks)
            for s, e, label in note_refs(text, known):
                key = (i if label in page.notes else None, label)
                if key in seen:
                    continue
                seen.add(key)
                out.append((i, s, label, known[label]))
        for label, text in self.footnotes.items():
            if (None, label) not in seen:
                out.append((-1, 0, label, text))
        return out

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def ensure_page(self, index: int) -> Page:
        page = self.pages[index]
        if page.blocks is None:
            with self.lock:
                if page.blocks is None and not self.closed:
                    page.blocks = self.loader(index) if self.loader else []
                    if not page.blocks and page.has_image:
                        page.needs_ocr = True
                        page.source = "empty"
        return page

    def render_image(self, index: int, dpi: int = 300):
        if not self.image_renderer:
            return None
        with self.lock:
            if self.closed:                  # a picture asked for in the background, too late
                return None
            return self.image_renderer(index, dpi)

    def close(self):
        with self.lock:                      # waits for a page image being made in the background
            self.closed = True
            if self.closer:
                try:
                    self.closer()
                except Exception:
                    pass
                self.closer = None


# ----------------------------------------------------------------------
# serialization to / from the C block stream
# ----------------------------------------------------------------------
NOTE_REF = re.compile(r"\[([0-9]{1,3}|[ivxlc]{1,6}|[a-z]|[*†‡§¶#]{1,3})\]")


def note_refs(text: str, known) -> list[tuple[int, int, str]]:
    """Footnote references "[label]" in a text whose label is a known note."""
    return [(m.start(), m.end(), m.group(1)) for m in NOTE_REF.finditer(text or "")
            if m.group(1) in known]


def roman(n: int) -> str:
    out = ""
    for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
                 (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out += s
            n -= v
    return out


def group_runs(chars) -> tuple[str, list[list]]:
    """(character, flags) pairs -> (the text, [[text, flags], ...])."""
    runs = [["".join(c for c, _ in part), f] for f, part in groupby(chars, key=itemgetter(1))]
    return "".join(t for t, _ in runs), runs


def make_runs(pieces) -> tuple[str, Optional[list[list]], int]:
    """(text, flags) pieces -> (text, runs, whole_flags). Whitespace is tidied like HTML does
    it (runs of spaces become one space, no spaces around line breaks, none at the ends).
    When all the text has the same formatting, runs is None and whole_flags is that
    formatting (for Block.flags)."""
    chars: list[tuple[str, int]] = []
    last = "\n"                                  # the start drops spaces like a line break does
    for text, flags in pieces:
        f = int(flags) & RUN_FLAGS
        for ch in text:
            if ch in "\t\r\f\v ":
                if last in " \n":
                    continue                     # one space; none after a line break
                ch = " "
            elif ch == "\n":
                if last == " ":
                    chars.pop()                  # no space before a line break
                if not chars:
                    continue                     # no line break at the start
            chars.append((ch, f))
            last = ch
    while chars and chars[-1][0] in " \n":
        chars.pop()
    text, runs = group_runs(chars)
    kinds = {f for _, f in runs}
    if len(kinds) <= 1:
        return text, None, (kinds.pop() if kinds else 0)
    return text, runs, 0


def uniform_flags(runs: Optional[list[list]]) -> int:
    """Flags every run shares (for exporters that know only whole-block formatting)."""
    if not runs:
        return 0
    f = RUN_FLAGS
    for text, rf in runs:
        if text.strip():
            f &= int(rf)
    return f


def serialize(blocks: list[Block]) -> str:
    out = []
    for b in blocks:
        if b.kind == TABLE:
            rows = b.rows or [[c] for c in b.text.split("\n")]
            text = GS.join(FS.join(clean(c).replace("\n", " ") for c in r) for r in rows)
        else:
            text = clean(b.text)
        out.append(US.join((b.kind, str(int(b.level)), b.align or "l", str(int(b.flags)), text)))
    return RS.join(out)


def serialize_pages(pages: list[list[Block]], page_breaks: bool = True) -> str:
    blocks: list[Block] = []
    for i, page in enumerate(pages):
        if i and page_breaks:
            blocks.append(Block(PAGE_BREAK))
        blocks.extend(page)
    return serialize(blocks)


def parse(stream: str) -> list[Block]:
    blocks = []
    if not stream:
        return blocks
    for rec in stream.split(RS):
        parts = rec.split(US, 4)
        if len(parts) < 5:
            if rec.strip():
                blocks.append(Block(PARAGRAPH, rec))
            continue
        kind, level, align, flags, text = parts
        try:
            level_i, flags_i = int(level or 0), int(flags or 0)
        except ValueError:
            level_i, flags_i = 0, 0
        b = Block(kind or PARAGRAPH, text, level_i, align or "l", flags_i)
        if b.kind == TABLE:
            b.rows = [r.split(FS) for r in text.split(GS)]
            b.text = ""
        blocks.append(b)
    return blocks


def blank_lines_to_gaps(blocks: list[Block]) -> list[Block]:
    """Empty-line markers (EMPTY_LINE) become the gap of the block after them."""
    out: list[Block] = []
    pending = 0
    for b in blocks:
        if b.kind == EMPTY_LINE:
            pending += 1
            continue
        if out and b.kind != PAGE_BREAK:            # none before the first block
            b.gap = min(MAX_GAP, pending)
        pending = 0 if b.kind != PAGE_BREAK else pending
        out.append(b)
    return out


def _key(s: str) -> str:
    return re.sub(r"\W+", "", s)[:24]


def text_gaps(text: str, blocks: list[Block]) -> list[Block]:
    """Sets every block's gap to the blank lines that come before it in the plain text it was
    made from (the paragraph reader joins lines and drops the blank lines between them)."""
    lines = text.splitlines()
    i = 0
    for n, b in enumerate(blocks):
        first = b.plain().split("\n", 1)[0]
        key = _key(first)
        if not key:
            continue
        def same(line: str) -> bool:                  # the block starts on this source line
            k = _key(line)
            return bool(k) and (k[:12] == key[:12] or key.startswith(k) or k.startswith(key))

        j = i
        while j < len(lines) and not same(lines[j]):
            j += 1
        if j >= len(lines):
            continue                                  # not found: leave the gap as it is
        blank, k = 0, j - 1
        while k >= i and not lines[k].strip():
            blank += 1
            k -= 1
        if n:
            b.gap = min(MAX_GAP, blank)
        i = j + max(1, b.plain().count("\n") + 1)
    return blocks


def split_pages(blocks: list[Block]) -> list[list[Block]]:
    pages: list[list[Block]] = [[]]
    for b in blocks:
        if b.kind == PAGE_BREAK:
            pages.append([])
        else:
            pages[-1].append(b)
    if len(pages) > 1 and not pages[-1]:
        pages.pop()
    return pages


def list_numbers(blocks: list[Block], gaps: bool = True) -> list[int]:
    """The number of every block in its numbered list (1 for the others): a list goes on while
    items follow each other without a blank line (gaps False: blank lines do not end it). Items
    inside an item (level 1, 2...) have numbers of their own. Block.number says where a list
    starts with another number than 1, or starts again."""
    out: list[int] = []
    counts: dict[int, int] = {}
    for i, b in enumerate(blocks):
        if b.kind != LIST_ITEM or (gaps and i and b.gap):
            counts.clear()
        n = 1
        if b.kind == LIST_ITEM:
            numbered = bool(b.flags & NUMBERED)
            for lv in [k for k in counts if k > b.level or (k == b.level and not numbered)]:
                del counts[lv]
            if numbered:
                if b.number > 0:
                    n = b.number
                elif b.level in counts:
                    n = counts[b.level] + 1
                else:
                    n = -b.number or 1
                counts[b.level] = n
        out.append(n)
    return out


def list_starts(blocks: list[Block], first_only: bool = False) -> list[Block]:
    """The numbers a file gives its list items (Block.number of every one) are kept only where a
    list starts with another number or starts again; the others count by themselves, so a list
    stays in order when it is edited. A list that goes on after a paragraph ("1. 2. text 3.")
    keeps its number. first_only: only the first number of a list counts (Markdown)."""
    counts: dict[int, int] = {}
    for i, b in enumerate(blocks):
        gap = bool(i and b.gap)
        if b.kind != LIST_ITEM or gap:
            counts.clear()
        if b.kind != LIST_ITEM:
            continue
        numbered = bool(b.flags & NUMBERED)
        for lv in [k for k in counts if k > b.level or (k == b.level and not numbered)]:
            del counts[lv]
        if not numbered:
            b.number = 0
            continue
        usual = counts.get(b.level, 0) + 1
        if first_only and usual > 1:
            b.number = 0
        counts[b.level] = b.number if b.number > 0 else usual
        if b.number == usual and not (gap and not first_only):
            b.number = 0
    return blocks


def renumber(old: list[Block], new: list[Block]) -> list[Block]:
    """`new` are the blocks of a page read back after it was changed, with the numbers that stand
    in the text as Block.number. A list keeps the number it starts with ("3." after a paragraph);
    where items were put in or taken out, they are counted again."""
    items: list[tuple[Block, int, int]] = []     # numbered items of old: block, number, its list's first
    firsts: dict[int, int] = {}                  # level -> index in items of the first of its list
    for i, (b, n) in enumerate(zip(old, list_numbers(old))):
        if b.kind != LIST_ITEM or (i and b.gap):
            firsts.clear()
        if b.kind != LIST_ITEM:
            continue
        numbered = bool(b.flags & NUMBERED)
        for lv in [k for k in firsts if k > b.level or (k == b.level and not numbered)]:
            del firsts[lv]
        if numbered:
            if b.number > 0 or b.level not in firsts:
                firsts[b.level] = len(items)
            items.append((b, n, firsts[b.level]))
    where = {(b.text, b.level): k for k, (b, _n, _f) in reversed(list(enumerate(items)))}
    kept = {(b.text, b.level) for b in new if b.kind == LIST_ITEM}
    levels: set[int] = set()                     # the levels with a list that goes on
    for i, b in enumerate(new):
        if b.kind != LIST_ITEM or (i and b.gap):
            levels.clear()
        if b.kind != LIST_ITEM:
            continue
        numbered = bool(b.flags & NUMBERED)
        levels = {lv for lv in levels if lv < b.level or (lv == b.level and numbered)}
        if not numbered:
            continue
        k = where.get((b.text, b.level))
        if b.level in levels:                    # inside a list only a number the document gave stays
            if k is None or items[k][0].number <= 0 or items[k][0].number != b.number:
                b.number = 0
        elif k is not None and items[k][2] != k:
            first = items[k][2]
            if not any((o.text, o.level) in kept for o, _n, _f in items[first:k]):
                b.number = items[first][1]       # all items above it were taken out
        levels.add(b.level)
    return list_starts(new)


def with_numbers(blocks: list[Block]) -> list[Block]:
    """The blocks with the numbers of numbered lists in their text ("3. words"), for braille,
    speech and plain text, which write the text alone."""
    out = []
    for b, n in zip(blocks, list_numbers(blocks)):
        if b.kind == LIST_ITEM and b.flags & NUMBERED and b.text and b.join is None:
            runs = b.valid_runs()
            b = replace(b, text=f"{n}. {b.text}", flags=b.flags & ~NUMBERED, number=0)
            b.runs = [[f"{n}. ", 0], *runs] if runs else None
        out.append(b)
    return out


CUT_FACTOR = 3          # a paragraph, or a list, longer than this many pages' text is cut


def _cut_at(text: str, start: int, size: int) -> tuple[int, int]:
    """Where a part of `text` that starts at `start` ends, and where the next one starts: at a
    line break, else after a sentence, else at a space, in the second half of the part."""
    end, middle = start + size, start + size // 2
    at = text.rfind("\n", middle, end)
    if at >= 0:
        return at, at + 1
    ends = [m.start() + 1 for m in _SENTENCE_END.finditer(text, middle, end)]
    if ends:
        return ends[-1], ends[-1] + 1
    at = text.rfind(" ", middle, end)
    if at >= 0:
        return at, at + 1
    while end > middle and (unicodedata.category(text[end])[0] == "M" or text[end] in "\u200c\u200d"
                            or text[end - 1] == "\u200d"
                            or unicodedata.combining(text[end - 1]) == 9):
        end -= 1                               # never inside a letter with its vowel sign or virama
    return end, end


_SENTENCE_END = re.compile(r"[.!?\u0964\u0965] ")


def split_block(b: Block, size: int) -> list[Block]:
    """A very long paragraph as parts of about `size` characters (a text file without a blank
    line, a web page with only line breaks): shown whole, it takes the text control minutes."""
    if b.kind not in (PARAGRAPH, LIST_ITEM) or size <= 0 or len(b.text) <= CUT_FACTOR * size:
        return [b]
    text, runs = b.text, b.valid_runs()
    cuts, start = [], 0                          # (start, end) of the parts
    while len(text) - start > size * 3 // 2:
        end, nxt = _cut_at(text, start, size)
        cuts.append((start, end))
        start = nxt
    cuts.append((start, len(text)))
    out, ri, rpos = [], 0, 0                     # the run at the start of the part, where it starts
    for k, (s, e) in enumerate(cuts):
        part = replace(b, text=text[s:e], runs=None)
        if k:
            part.gap, part.section, part.join = 0, False, text[cuts[k - 1][1]:s]
        if runs:
            own = []
            while ri < len(runs):
                rtext, flags = runs[ri]
                piece = rtext[max(0, s - rpos):max(0, e - rpos)]
                if piece:
                    own.append([piece, flags])
                if rpos + len(rtext) > e:
                    break
                rpos += len(rtext)
                ri += 1
            part.runs = own
        out.append(part)
    return out


def rejoin(blocks) -> list[Block]:
    """The parts made by split_block put together again (new blocks; the parts stay)."""
    out: list[Block] = []
    group: list[Block] = []

    def flush():
        if len(group) == 1:
            out.append(group[0])
        elif group:
            first = group[0]
            styles = {p.flags & RUN_FLAGS for p in group}
            whole = replace(first, text=first.text + "".join((p.join or "") + p.text for p in group[1:]),
                            runs=None)
            if len(styles) > 1 or any(p.valid_runs() for p in group):
                whole.flags &= ~RUN_FLAGS
                whole.runs = []
                for k, p in enumerate(group):
                    base = p.flags & RUN_FLAGS
                    if k and p.join:
                        whole.runs.append([p.join, 0])
                    whole.runs += [[t, int(f) | base] for t, f in p.valid_runs() or [[p.text, 0]]]
            out.append(whole)
        group.clear()

    for b in blocks:
        if b.join is None or not group or group[-1].kind != b.kind:
            flush()
        group.append(b)
    flush()
    return out


def rejoin_pages(pages: list[list[Block]], keep: bool = False) -> list[list[Block]]:
    """rejoin() over page ends: the parts go to the page on which the paragraph starts. keep: a
    page left with nothing stays, empty, so the numbers of the pages stay the same."""
    out: list[list[Block]] = []
    start: list[Block] = []                      # the page on which the paragraph starts
    for page in pages:
        page = list(page)
        n = 0
        while start and n < len(page) and page[n].join is not None:
            n += 1
        start.extend(page[:n])
        page = page[n:]
        if page:
            start = page
        if page or keep or not n:
            out.append(page)
    return [rejoin(page) for page in out]


def paginate_marked(blocks: list[Block], max_chars: int = 4000) -> list[tuple[list[Block], bool]]:
    """paginate(), with each page marked True when it only continues the page before it (a
    virtual page: no page break of the document is between them)."""
    result: list[tuple[list[Block], bool]] = []
    for page in split_pages(blocks):
        cur: list[Block] = []
        cont = False
        size = 0
        for whole, number in zip(page, list_numbers(page)):
            for b in split_block(whole, max_chars):
                n = len(b.plain())
                # a list stays on one page unless it is far longer than a page
                limit = max_chars if b.kind != LIST_ITEM or b.join is not None \
                    else max_chars * CUT_FACTOR
                if cur and max_chars > 0 and size + n > limit:
                    result.append((cur, cont))
                    cur, size, cont = [], 0, True
                    if number > 1 and b.number <= 0:
                        b.number = -number
                cur.append(b)
                size += n
        result.append((cur, cont))
    return result or [([], False)]


def paginate(blocks: list[Block], max_chars: int = 4000) -> list[list[Block]]:
    """Split explicit page breaks first, then long runs into virtual pages."""
    return [page for page, _ in paginate_marked(blocks, max_chars)]


def make_pages(blocks: list[Block], max_chars: int, source: str) -> list["Page"]:
    """Pages of a text without page images: real pages at the page breaks, long ones cut."""
    return [Page(blocks=b, source=source, cont=cont) for b, cont in paginate_marked(blocks, max_chars)]
