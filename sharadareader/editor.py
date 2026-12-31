"""The page view: a native Windows rich edit control that screen readers support.

Blocks are rendered one per paragraph. Headings get larger bold fonts, list
items a bullet, tables one tab separated line per row. Reading the control
back (to_blocks) recovers the structure from those styles, so whatever the
user edits is what gets exported.
"""
from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

import wx

from .document import (BOLD, HEADING, ITALIC, LIST_ITEM, MAX_GAP, NUMBERED, PARAGRAPH, TABLE,
                       UNDERLINE, Block, list_numbers, list_starts)

BULLET = "• "
# list items are indented (tenths of a millimetre); a numbered item is told from a paragraph that
# only starts with "1." by this indent
LIST_INDENT = 60
NUMBER_PREFIX = re.compile(r"(\d{1,4})[.)] ")
# line spacing in tenths of a line: 12 = 1.2 lines, easier to read than single spacing
LINE_SPACING = 12
HEADING_PCT = {1: 180, 2: 155, 3: 135, 4: 120, 5: 112, 6: 106}

THEMES = {
    # key: (label, foreground, background)
    "system": ("System colours", None, None),
    "light": ("Black on white", "#000000", "#FFFFFF"),
    "dark": ("Light on dark grey", "#F0F0F0", "#1E1E1E"),
    "yellow_on_black": ("High contrast: yellow on black", "#FFFF00", "#000000"),
    "white_on_black": ("High contrast: white on black", "#FFFFFF", "#000000"),
    "black_on_cream": ("Black on cream (easy reading)", "#000000", "#FFF8DC"),
    "white_on_blue": ("White on dark blue", "#FFFFFF", "#00205B"),
    "green_on_black": ("Green on black", "#7CFC00", "#000000"),
}
ALIGN_TO_WX = {"l": wx.TEXT_ALIGNMENT_LEFT, "c": wx.TEXT_ALIGNMENT_CENTRE,
               "r": wx.TEXT_ALIGNMENT_RIGHT, "j": wx.TEXT_ALIGNMENT_JUSTIFIED}
WX_TO_ALIGN = {v: k for k, v in ALIGN_TO_WX.items()}

_ASTRAL = re.compile("[\U00010000-\U0010FFFF]")

# A line break inside a paragraph (a soft break: Shift+Enter in Word, \\line in RTF, the lines
# of a PDF paragraph) is shown as a real line. It is never a vertical tab character (\\v), which
# screen readers read aloud as "vertical tab". The lines that continue a paragraph carry this
# tiny right indent (tenths of a millimetre, too small to see and not announced by default),
# so reading the control back keeps them in their paragraph.
CONTINUATION_INDENT = 5
SOFT_BREAKS = str.maketrans({"\v": "\n", "\u2028": "\n", "\u2029": "\n", "\r": None})


# Reading the formatting of a stretch of text in one step (Windows rich edit): EM_GETCHARFORMAT
# on a selection says whether bold, italic and underline are the same all through it.
EM_EXGETSEL, EM_EXSETSEL, EM_GETCHARFORMAT = 0x0434, 0x0437, 0x043A
SCF_SELECTION = 1
CFM_BOLD, CFM_ITALIC, CFM_UNDERLINE = 1, 2, 4
CFE_FLAGS = ((CFM_BOLD, BOLD), (CFM_ITALIC, ITALIC), (CFM_UNDERLINE, UNDERLINE))


class _CHARRANGE(ctypes.Structure):
    _fields_ = [("cpMin", wintypes.LONG), ("cpMax", wintypes.LONG)]


class _CHARFORMAT2W(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwMask", wintypes.DWORD),
                ("dwEffects", wintypes.DWORD), ("yHeight", wintypes.LONG),
                ("yOffset", wintypes.LONG), ("crTextColor", wintypes.DWORD),
                ("bCharSet", wintypes.BYTE), ("bPitchAndFamily", wintypes.BYTE),
                ("szFaceName", wintypes.WCHAR * 32), ("wWeight", wintypes.WORD),
                ("sSpacing", ctypes.c_short), ("crBackColor", wintypes.DWORD),
                ("lcid", wintypes.DWORD), ("dwCookie", wintypes.DWORD),
                ("sStyle", ctypes.c_short), ("wKerning", wintypes.WORD),
                ("bUnderlineType", wintypes.BYTE), ("bAnimation", wintypes.BYTE),
                ("bRevAuthor", wintypes.BYTE), ("bUnderlineColor", wintypes.BYTE)]


_send = ctypes.windll.user32.SendMessageW
_send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_send.restype = ctypes.c_ssize_t


def _merge_runs(runs: list[list]) -> list[list]:
    out: list[list] = []
    for text, flags in runs:
        if not text:
            continue
        if out and out[-1][1] == flags:
            out[-1][0] += text
        else:
            out.append([text, flags])
    return out


def soft_breaks(text: str) -> str:
    """Vertical tabs, Unicode line and paragraph separators -> plain line breaks."""
    return text.translate(SOFT_BREAKS)


def block_display_text(b: Block, plain_lines: bool = False, number: int = 1) -> str:
    """The text of a block as shown: line breaks inside a paragraph are real lines (screen
    readers read them as lines; a \\v would be read as "vertical tab"). plain_lines is kept
    for callers; the text is the same either way. number: the number of a numbered list item."""
    if b.kind == TABLE:
        return "\n".join("\t".join(soft_breaks(c).replace("\t", " ").replace("\n", " ")
                                     for c in r) for r in (b.rows or []))
    text = soft_breaks(b.text)
    if b.kind == LIST_ITEM:
        return (f"{number}. " if b.flags & NUMBERED else BULLET) + text
    return text


def display_texts(blocks: list[Block]) -> list[str]:
    """What PageView.render writes for every block, with the blank lines before it: a place found
    in this text (a match, a heading, a footnote) is the same place in the text control."""
    return ["\n" * (b.gap if i and b.gap > 0 else 0) + block_display_text(b, number=n)
            for i, (b, n) in enumerate(zip(blocks, list_numbers(blocks)))]


def page_display_text(blocks: list[Block]) -> str:
    return "\n".join(display_texts(blocks))


def display_offsets(blocks: list[Block]) -> list[int]:
    """Where every block starts in page_display_text(blocks)."""
    out, pos = [], 0
    for i, (b, text) in enumerate(zip(blocks, display_texts(blocks))):
        out.append(pos + (b.gap if i and b.gap > 0 else 0))
        pos += len(text) + 1
    return out


class PageView:
    def __init__(self, parent: wx.Window, config):
        self.parent = parent
        self.config = config
        self.ctrl: wx.TextCtrl = None  # type: ignore
        self.spans: list[tuple[int, int, int]] = []   # (start, end, block index) str indices
        self.blocks: list[Block] = []
        self.placeholder = False
        self.dirty = False
        # text and RTF files: every line until a blank line belongs to one paragraph (the file
        # has no other paragraph marks); other documents mark the lines that continue one
        self.plain_lines = False
        self.on_created = None          # callback(ctrl) after the control is recreated
        self._create()

    # ------------------------------------------------------------------
    def _create(self, value_blocks: list[Block] | None = None):
        style = wx.TE_MULTILINE | wx.TE_RICH2 | wx.TE_PROCESS_TAB | wx.TE_NOHIDESEL
        if not self.config["view"].get("word_wrap", True):
            style |= wx.HSCROLL | wx.TE_DONTWRAP
        old = self.ctrl
        self.ctrl = wx.TextCtrl(self.parent, style=style, name="Document text")
        self.ctrl.SetHelpText("Extracted text of the current page")
        try:
            self.ctrl.SetMargins(14, 6)               # some room between the text and the edges
        except Exception:
            pass
        if old is not None:
            sizer = old.GetContainingSizer()
            if sizer:
                sizer.Replace(old, self.ctrl)
            old.Destroy()
            self.parent.Layout()
        self.apply_theme()

    def recreate(self):
        """Needed when word wrap changes (a Windows edit control cannot switch)."""
        placeholder = self.placeholder
        message = self.value() if placeholder else ""
        dirty = self.is_modified() and not placeholder
        blocks = self.to_blocks()[0] if dirty else self.blocks
        caret = self.caret()
        self._create()
        if placeholder:
            self.show_message(message)
        else:
            self.render(blocks)
            self.dirty = dirty
        self.set_caret(caret)
        if self.on_created:
            self.on_created(self.ctrl)

    # ------------------------------------------------------------------
    @property
    def base_size(self) -> int:
        return max(6, min(96, int(self.config["view"].get("font_size", 14))))

    def colours(self):
        _, fg, bg = THEMES.get(self.config["view"].get("theme", "system"), THEMES["system"])
        fgc = wx.Colour(fg) if fg else wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT)
        bgc = wx.Colour(bg) if bg else wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW)
        return fgc, bgc

    def apply_theme(self):
        fg, bg = self.colours()
        changed = self.ctrl.IsModified()
        self.ctrl.SetBackgroundColour(bg)
        self.ctrl.SetForegroundColour(fg)
        # the desk around the sheet: a little darker (on a light sheet) or lighter (on a dark one)
        light = bg.GetLuminance() > 0.5
        desk = bg.ChangeLightness(92 if light else 125)
        self.parent.SetBackgroundColour(desk)
        for child in self.parent.GetChildren():
            if isinstance(child, wx.StaticText):
                child.SetBackgroundColour(desk)
                child.SetForegroundColour(fg.ChangeLightness(140 if light else 75))
        self.parent.Refresh()
        self._plain_typing()
        if self.ctrl.GetLastPosition() > 0:
            self.ctrl.SetStyle(0, self.ctrl.GetLastPosition(), wx.TextAttr(fg, bg))
        if not changed:                          # new colours are no change of the text to save
            self.ctrl.DiscardEdits()
        self.ctrl.Refresh()

    def _plain_typing(self):
        """Text put in from now on is ordinary text. Only its letters: wx gives the default
        style to the last paragraph of the control as well, and with an indent and an alignment
        in it the last list item of every page became a paragraph ("4. text") and a centred last
        line went to the left once the page was changed."""
        fg, bg = self.colours()
        self.ctrl.SetDefaultStyle(wx.TextAttr())         # forgets the block written last
        self.ctrl.SetDefaultStyle(wx.TextAttr(fg, bg, self._font(self.base_size)))

    def _font(self, size: int, bold=False, italic=False, underline=False) -> wx.Font:
        info = wx.FontInfo(size).FaceName(self.config["view"].get("font_face", "Segoe UI"))
        if bold:
            info = info.Bold()
        if italic:
            info = info.Italic()
        if underline:
            info = info.Underlined()
        return wx.Font(info)

    def heading_size(self, level: int) -> int:
        """Every level has a size of its own, also with small text: the size tells the level when a
        changed page is read back (at 8 points levels 5 and 6 were the same)."""
        size = self.base_size
        for lv in range(6, max(1, min(6, level)) - 1, -1):
            size = max(size + 1, round(self.base_size * HEADING_PCT[lv] / 100))
        return size

    def _attr(self, b: Block) -> wx.TextAttr:
        fg, bg = self.colours()
        if b.kind == HEADING:
            font = self._font(self.heading_size(b.level or 1), bold=True)
        else:
            font = self._font(self.base_size, bool(b.flags & BOLD), bool(b.flags & ITALIC),
                              bool(b.flags & UNDERLINE))
        attr = wx.TextAttr(fg, bg, font)
        attr.SetRightIndent(0)              # not a continuation line (see CONTINUATION_INDENT)
        attr.SetLeftIndent(LIST_INDENT * (1 + b.level) if b.kind == LIST_ITEM else 0)
        attr.SetLineSpacing(LINE_SPACING)
        attr.SetAlignment(ALIGN_TO_WX.get(b.align if b.kind != TABLE else "l",
                                          wx.TEXT_ALIGNMENT_LEFT))
        if b.kind == TABLE and b.rows:
            # tab stops (tenths of a millimetre) so table columns line up visually
            ncols = max(len(r) for r in b.rows)
            char_w = self.base_size * 0.62 * 3.528
            pos, tabs = 0.0, []
            for c in range(ncols - 1):
                width = max((len(r[c]) for r in b.rows if c < len(r)), default=4)
                pos += (min(width, 40) + 3) * char_w
                tabs.append(int(pos))
            if tabs:
                attr.SetTabs(tabs)
        return attr

    # ------------------------------------------------------------------
    def render(self, blocks: list[Block]):
        c = self.ctrl
        self.blocks = list(blocks)
        self.spans = []
        self.placeholder = False
        c.Freeze()
        try:
            c.SetValue("")
            pos = 0
            continued: list[tuple[int, int]] = []     # lines that continue a paragraph
            inline: list[tuple[int, int, int]] = []    # (start, end, flags) of bold... words
            tables: list[tuple[int, int]] = []         # first rows of tables below another table
            numbers = list_numbers(self.blocks)
            for i, b in enumerate(self.blocks):
                text = block_display_text(b, self.plain_lines, numbers[i])
                if i and b.gap > 0:             # the document's blank lines, as empty lines
                    lead = "\n" * b.gap
                    c.SetDefaultStyle(self._attr(Block()))
                    c.AppendText(lead)
                    pos += len(lead)
                if not self.plain_lines and b.kind in (PARAGRAPH, LIST_ITEM) and "\n" in text:
                    at = pos
                    for k, line in enumerate(text.split("\n")):
                        if k and line.strip():
                            continued.append((at, at + len(line)))
                        at += len(line) + 1
                runs = b.valid_runs() if b.kind in (PARAGRAPH, LIST_ITEM) else None
                if runs:
                    at = pos + len(text) - len(soft_breaks(b.text))   # after a bullet or number
                    for run_text, flags in runs:
                        n = len(soft_breaks(run_text))
                        if flags != (b.flags & (BOLD | ITALIC | UNDERLINE)):
                            inline.append((at, at + n, flags))
                        at += n
                if b.kind == TABLE and i and not b.gap and self.blocks[i - 1].kind == TABLE:
                    tables.append((pos, pos + len(text.split("\n", 1)[0])))
                if i < len(self.blocks) - 1:
                    text += "\n"
                c.SetDefaultStyle(self._attr(b))
                c.AppendText(text)
                end = pos + len(text.rstrip("\n"))
                self.spans.append((pos, end, i))
                pos += len(text)
            self._plain_typing()
            value = c.GetValue() if continued or inline or tables else ""
            if tables:                       # a table right below another one is not its next row
                mark = wx.TextAttr()
                mark.SetRightIndent(CONTINUATION_INDENT)
                for s0, e0 in tables:
                    c.SetStyle(self.to_ctrl(s0, value), self.to_ctrl(e0, value), mark)
            if continued:
                mark = wx.TextAttr()
                mark.SetRightIndent(CONTINUATION_INDENT)
                for s0, e0 in continued:
                    c.SetStyle(self.to_ctrl(s0, value), self.to_ctrl(e0, value), mark)
            for s0, e0, flags in inline:
                style = wx.TextAttr()
                style.SetFontWeight(wx.FONTWEIGHT_BOLD if flags & BOLD else wx.FONTWEIGHT_NORMAL)
                style.SetFontStyle(wx.FONTSTYLE_ITALIC if flags & ITALIC else wx.FONTSTYLE_NORMAL)
                style.SetFontUnderlined(bool(flags & UNDERLINE))
                c.SetStyle(self.to_ctrl(s0, value), self.to_ctrl(e0, value), style)
        finally:
            c.Thaw()
        c.SetInsertionPoint(0)
        self.mark_clean()

    def show_message(self, message: str):
        """Show an informational text (e.g. 'no text on this page')."""
        self.render([Block(PARAGRAPH, message)])
        self.blocks = []
        self.spans = []
        self.placeholder = True

    def mark_clean(self):
        self.ctrl.DiscardEdits()
        if hasattr(self.ctrl, "EmptyUndoBuffer"):
            try:
                self.ctrl.EmptyUndoBuffer()
            except Exception:
                pass
        self.dirty = False

    def is_modified(self) -> bool:
        return self.dirty or self.ctrl.IsModified()

    # ------------------------------------------------------------------
    # positions: Python str index <-> control position (UTF-16 units)
    def value(self) -> str:
        return self.ctrl.GetValue()

    def to_ctrl(self, index: int, value: str | None = None) -> int:
        value = self.value() if value is None else value
        if not _ASTRAL.search(value):
            return index
        return index + len(_ASTRAL.findall(value[:index]))

    def from_ctrl(self, pos: int, value: str | None = None) -> int:
        value = self.value() if value is None else value
        if not _ASTRAL.search(value):
            return pos
        i = units = 0
        while i < len(value) and units < pos:
            units += 2 if ord(value[i]) > 0xFFFF else 1
            i += 1
        return i

    def caret(self) -> int:
        return self.from_ctrl(self.ctrl.GetInsertionPoint())

    def set_caret(self, index: int):
        value = self.value()
        index = max(0, min(index, len(value)))
        p = self.to_ctrl(index, value)
        self.ctrl.SetInsertionPoint(p)
        self.ctrl.ShowPosition(p)

    def select(self, start: int, end: int):
        value = self.value()
        a, b = self.to_ctrl(start, value), self.to_ctrl(end, value)
        self.ctrl.SetSelection(a, b)
        self.ctrl.ShowPosition(a)

    def selection(self) -> tuple[int, int]:
        a, b = self.ctrl.GetSelection()
        value = self.value()
        return self.from_ctrl(a, value), self.from_ctrl(b, value)

    def line_bounds(self, index: int | None = None) -> tuple[int, int]:
        value = self.value()
        index = self.caret() if index is None else index
        start = value.rfind("\n", 0, index) + 1
        end = value.find("\n", index)
        return start, (len(value) if end < 0 else end)

    def line_number(self, index: int | None = None) -> tuple[int, int]:
        value = self.value()
        index = self.caret() if index is None else index
        line = value.count("\n", 0, index) + 1
        col = index - (value.rfind("\n", 0, index) + 1) + 1
        return line, col

    # ------------------------------------------------------------------
    def to_blocks(self) -> tuple[list[Block], list[tuple[int, int, int]]]:
        """Rebuild blocks and spans from the edited control."""
        if self.placeholder and not self.ctrl.IsModified():
            return [], []
        value = self.value()
        blocks: list[Block] = []
        spans: list[tuple[int, int, int]] = []
        rows: list[list[str]] = []
        row_start = 0
        table_gap = 0                  # blank lines before the table (plain_lines mode)
        pos = 0

        def flush_table(end_pos):
            nonlocal rows
            if rows:
                if len(rows) == 1 and len(rows[0]) <= 1:
                    blocks.append(Block(PARAGRAPH, rows[0][0] if rows[0] else ""))
                else:
                    blocks.append(Block(TABLE, rows=rows))
                blocks[-1].gap = table_gap
                spans.append((row_start, end_pos, len(blocks) - 1))
                rows = []

        blank = 0                      # empty lines just before this line

        for line in value.split("\n"):
            start, pos = pos, pos + len(line) + 1
            if not line.strip():
                flush_table(start - 1)
                blank += 1
                continue
            gap, blank = (min(MAX_GAP, blank) if blocks else 0), 0
            attr = wx.TextAttr()
            self.ctrl.GetStyle(self.to_ctrl(start, value), attr)
            if self.plain_lines:
                # text files: every line of a paragraph until a blank line
                joins = (blocks and blocks[-1].kind == PARAGRAPH and not line.startswith(BULLET)
                         and not self._is_heading_at(start))
            else:
                # other documents: the lines marked as continuing their paragraph
                joins = (blocks and blocks[-1].kind in (PARAGRAPH, LIST_ITEM) and
                         attr.HasRightIndent() and attr.GetRightIndent() > 0)
            if joins and not gap and "\t" not in line and not rows:
                prev = blocks[-1]                 # a line of the same paragraph
                more = line.rstrip()
                before = prev.runs or [[prev.text, prev.flags & (BOLD | ITALIC | UNDERLINE)]]
                runs = _merge_runs([list(r) for r in before] +
                                   [["\n", before[-1][1]]] + self._runs(start, more, value))
                prev.text += "\n" + more
                self._set_runs(prev, runs)
                s0, _e, bi = spans[-1]
                spans[-1] = (s0, start + len(line), bi)
                continue
            if "\t" in line and not line.startswith(BULLET):
                if rows and attr.HasRightIndent() and attr.GetRightIndent() > 0:
                    flush_table(start - 1)           # the first row of another table
                if not rows:
                    row_start, table_gap = start, gap
                rows.append(line.split("\t"))
                continue
            flush_table(start - 1)
            font = attr.GetFont() if attr.HasFont() else self._font(self.base_size)
            size = font.GetPointSize() if font.IsOk() else self.base_size
            bold = font.IsOk() and font.GetWeight() >= wx.FONTWEIGHT_BOLD
            italic = font.IsOk() and font.GetStyle() == wx.FONTSTYLE_ITALIC
            under = font.IsOk() and font.GetUnderlined()
            align = WX_TO_ALIGN.get(attr.GetAlignment(), "l") if attr.HasAlignment() else "l"
            text = soft_breaks(line).rstrip()
            number = NUMBER_PREFIX.match(text)
            if line.startswith(BULLET) or line.startswith("•"):
                item = text.lstrip("•").lstrip()
                blocks.append(Block(LIST_ITEM, item, self._list_level(attr), align))
                self._set_runs(blocks[-1], self._runs(start + len(text) - len(item), item, value))
            elif number and attr.HasLeftIndent() and attr.GetLeftIndent() > 0:
                item = text[number.end():]
                blocks.append(Block(LIST_ITEM, item, self._list_level(attr), align, NUMBERED,
                                    number=int(number.group(1))))
                self._set_runs(blocks[-1], self._runs(start + number.end(), item, value))
            elif size > self.base_size and bold:
                blocks.append(Block(HEADING, text.strip(), self._level_for(size), align))
            else:
                flags = (BOLD if bold else 0) | (ITALIC if italic else 0) | (UNDERLINE if under else 0)
                blocks.append(Block(PARAGRAPH, text, 0, align, flags))
                if text:
                    self._set_runs(blocks[-1], self._runs(start, text, value))
            blocks[-1].gap = gap
            spans.append((start, start + len(line), len(blocks) - 1))
        flush_table(len(value))
        self._keep_starts(blocks)
        return blocks, spans

    def _keep_starts(self, blocks: list[Block]):
        """Block.number of the numbered items read back from the text (it holds the number that
        stands there now): kept where a list starts with that number, not where items were put in
        or taken out; those are counted again."""
        def numbered(b):
            return b.kind == LIST_ITEM and b.flags & NUMBERED

        old = [b for b in self.blocks if numbered(b)]
        was = {(b.text, b.level): k for k, b in reversed(list(enumerate(old)))}
        counts = list_numbers(self.blocks)
        shown = [n for b, n in zip(self.blocks, counts) if numbered(b)]
        first = [k == 0 or shown[k] != shown[k - 1] + 1 for k in range(len(old))]
        texts: set[tuple[str, int]] = set()
        before = None
        for i, b in enumerate(blocks):
            if b.kind != LIST_ITEM or (i and b.gap):
                before = None                            # the list ends here
            if not numbered(b):
                continue
            k = was.get((b.text, b.level))
            if before is not None and b.level in before:
                # inside a list only a number that the document gave stays
                if k is None or old[k].number <= 0 or old[k].number != b.number:
                    b.number = 0
            elif k is not None and not first[k] and (old[k - 1].text, old[k - 1].level) not in texts:
                while k > 0 and not first[k]:            # the item above was taken out
                    k -= 1
                b.number = shown[k]
            before = {lv for lv in before or () if lv <= b.level} | {b.level}
            texts.add((b.text, b.level))
        list_starts(blocks)

    @staticmethod
    def _list_level(attr: wx.TextAttr) -> int:
        """How deep a list item is inside other items, from its indent."""
        indent = attr.GetLeftIndent() if attr.HasLeftIndent() else 0
        return max(0, min(8, round(indent / LIST_INDENT) - 1))

    @staticmethod
    def _set_runs(block: Block, runs: list[list]):
        """Inline formatting read back: one run is the block's own formatting."""
        keep = block.flags & NUMBERED
        runs = _merge_runs(runs)
        if len(runs) <= 1:
            block.runs = None
            block.flags = keep | (runs[0][1] if runs else block.flags & ~NUMBERED)
        else:
            block.runs = runs
            block.flags = keep

    def _runs(self, start: int, text: str, value: str) -> list[list]:
        """[[text, flags], ...] of text, which starts at the str index start of the control:
        bold, italic and underline asked for whole stretches at once, halved only where they
        change, so a line in one style costs one question."""
        if not text:
            return []
        hwnd = self.ctrl.GetHandle()
        old = _CHARRANGE()
        _send(hwnd, EM_EXGETSEL, 0, ctypes.addressof(old))
        fmt = _CHARFORMAT2W()
        fmt.cbSize = ctypes.sizeof(_CHARFORMAT2W)
        sel = _CHARRANGE()
        out: list[list] = []

        def ask(a: int, b: int):                 # str indices into text, a < b
            sel.cpMin, sel.cpMax = self.to_ctrl(start + a, value), self.to_ctrl(start + b, value)
            _send(hwnd, EM_EXSETSEL, 0, ctypes.addressof(sel))
            fmt.dwMask = CFM_BOLD | CFM_ITALIC | CFM_UNDERLINE
            _send(hwnd, EM_GETCHARFORMAT, SCF_SELECTION, ctypes.addressof(fmt))
            same = (fmt.dwMask & 7) == 7
            flags = sum(f for cfm, f in CFE_FLAGS if fmt.dwEffects & cfm)
            if same or b - a == 1:
                out.append([text[a:b], flags])
            else:
                mid = (a + b) // 2
                ask(a, mid)
                ask(mid, b)

        try:
            ask(0, len(text))
        finally:
            _send(hwnd, EM_EXSETSEL, 0, ctypes.addressof(old))
        return _merge_runs(out)

    def _level_for(self, size: int) -> int:
        best, diff = 1, 1e9
        for lv in range(1, 7):
            d = abs(self.heading_size(lv) - size)
            if d < diff:
                best, diff = lv, d
        return best

    def refresh_structure(self):
        """Recompute blocks/spans after edits without re-rendering."""
        if self.is_modified():
            self.blocks, self.spans = self.to_blocks()

    # ------------------------------------------------------------------
    # formatting commands (work on the selected lines)
    def _selected_line_range(self) -> tuple[int, int]:
        a, b = self.selection()
        s, _ = self.line_bounds(a)
        _, e = self.line_bounds(max(a, b - 1) if b > a else a)
        return s, e

    def _apply(self, start: int, end: int, attr: wx.TextAttr):
        value = self.value()
        self.ctrl.SetStyle(self.to_ctrl(start, value), self.to_ctrl(end, value), attr)
        self.dirty = True

    def toggle_char_style(self, which: str):
        a, b = self.selection()
        if a == b:
            a, b = self._selected_line_range()
        if a == b:
            return False
        attr = wx.TextAttr()
        self.ctrl.GetStyle(self.to_ctrl(a), attr)
        font = attr.GetFont() if attr.HasFont() else self._font(self.base_size)
        new = wx.TextAttr()
        if which == "bold":
            on = font.GetWeight() < wx.FONTWEIGHT_BOLD
            new.SetFontWeight(wx.FONTWEIGHT_BOLD if on else wx.FONTWEIGHT_NORMAL)
        elif which == "italic":
            on = font.GetStyle() != wx.FONTSTYLE_ITALIC
            new.SetFontStyle(wx.FONTSTYLE_ITALIC if on else wx.FONTSTYLE_NORMAL)
        else:
            on = not font.GetUnderlined()
            new.SetFontUnderlined(on)
        self._apply(a, b, new)
        return on

    def set_heading(self, level: int):
        s, e = self._selected_line_range()
        fg, bg = self.colours()
        if level:
            font = self._font(self.heading_size(level), bold=True)
        else:
            font = self._font(self.base_size)
        self._apply(s, e, wx.TextAttr(fg, bg, font))

    def set_alignment(self, align: str):
        s, e = self._selected_line_range()
        attr = wx.TextAttr()
        attr.SetAlignment(ALIGN_TO_WX[align])
        self._apply(s, e, attr)

    def _is_heading_at(self, index: int) -> bool:
        attr = wx.TextAttr()
        self.ctrl.GetStyle(self.to_ctrl(index), attr)
        font = attr.GetFont() if attr.HasFont() else None
        return bool(font and font.IsOk() and font.GetPointSize() > self.base_size
                    and font.GetWeight() >= wx.FONTWEIGHT_BOLD)

    def handle_enter(self) -> str | None:
        """Enter like a word processor. Returns what happened (for an announcement), or None
        when the control should insert the line break itself.
        - in a list item: the new line is a list item too; Enter on an empty item ends the list
        - at the end of a heading: the new line is normal text, not another heading"""
        if self.placeholder:
            return None
        a, b = self.selection()
        if a != b:
            return None
        s, e = self.line_bounds(a)
        value = self.value()
        line = value[s:e]
        if line.startswith("•"):
            if not line.lstrip("•").strip():              # empty item: end the list
                self.ctrl.Replace(self.to_ctrl(s, value), self.to_ctrl(e, value), "")
                self._apply(s, s, self._list_attr(False))
                return "List ended"
            if a > s + 1:
                self.ctrl.WriteText("\n" + BULLET)
                self.dirty = True
                return "bullet"
            return None
        number = NUMBER_PREFIX.match(line)
        if number and self._is_list_at(s):
            if not line[number.end():].strip():           # empty item: end the list
                self.ctrl.Replace(self.to_ctrl(s, value), self.to_ctrl(e, value), "")
                self._apply(s, s, self._list_attr(False))
                return "List ended"
            if a >= s + number.end():
                self.ctrl.WriteText(f"\n{int(number.group(1)) + 1}. ")
                self.dirty = True
                return "bullet"
            return None
        if a == e and e > s and self._is_heading_at(s):
            self.ctrl.WriteText("\n")
            normal = self._attr(Block())
            pos = self.ctrl.GetInsertionPoint()
            self.ctrl.SetStyle(pos, pos, normal)
            self.dirty = True
            return "Normal text"
        return None

    def _is_list_at(self, index: int) -> bool:
        attr = wx.TextAttr()
        self.ctrl.GetStyle(self.to_ctrl(index), attr)
        return attr.HasLeftIndent() and attr.GetLeftIndent() > 0

    @staticmethod
    def _list_attr(on: bool) -> wx.TextAttr:
        attr = wx.TextAttr()
        attr.SetLeftIndent(LIST_INDENT if on else 0)
        return attr

    def _strip_list(self, line: str, start: int) -> str:
        if line.startswith(BULLET):
            return line[len(BULLET):]
        number = NUMBER_PREFIX.match(line)
        return line[number.end():] if number and self._is_list_at(start) else line

    def toggle_bullet(self) -> bool:
        return self._toggle_list(numbered=False)

    def toggle_numbered(self) -> bool:
        return self._toggle_list(numbered=True)

    def _toggle_list(self, numbered: bool) -> bool:
        """Bullets or numbers on the selected lines, or off when they all have them already.
        Returns True when the list was added."""
        s, e = self._selected_line_range()
        value = self.value()
        lines, starts, at = value[s:e].split("\n"), [], s
        for l in lines:
            starts.append(at)
            at += len(l) + 1
        if numbered:
            has = [bool(NUMBER_PREFIX.match(l)) and self._is_list_at(st)
                   for l, st in zip(lines, starts)]
        else:
            has = [l.startswith(BULLET) for l in lines]
        add = not all(h for h, l in zip(has, lines) if l)
        numbers, n = [], 0
        for l in lines:
            n += bool(l)
            numbers.append(n)
        # only the bullets and numbers are taken away or put in (from the last line up, so the
        # lines above keep their places): the words keep their bold, italic and underline
        length = e - s
        for l, st, num in reversed(list(zip(lines, starts, numbers))):
            old = len(l) - len(self._strip_list(l, st))
            if old:
                self.ctrl.Replace(self.to_ctrl(st), self.to_ctrl(st + old), "")
                length -= old
            if add and l:
                prefix = f"{num}. " if numbered else BULLET
                self.ctrl.SetInsertionPoint(self.to_ctrl(st))
                self.ctrl.WriteText(prefix)
                length += len(prefix)
        self._apply(s, s + length, self._list_attr(add))
        self.set_caret(s)
        return add

    # ------------------------------------------------------------------
    # tables: one line per row, cells split by tabs
    def table_cell(self, index: int | None = None):
        """(block index, row, column, row count, column count) of the table cell at the caret,
        or None outside a table."""
        index = self.caret() if index is None else index
        value = self.value()
        for s, e, i in self.spans:
            if s <= index <= e and i < len(self.blocks) and self.blocks[i].kind == TABLE:
                rows = value[s:e].split("\n")
                row = value.count("\n", s, index)
                line_start = value.rfind("\n", 0, index) + 1
                col = value.count("\t", line_start, index)
                cols = max(len(r.split("\t")) for r in rows)
                return i, row, col, len(rows), cols
        return None

    def cell_text(self, block: int, row: int, col: int) -> str:
        span = next((s, e) for s, e, i in self.spans if i == block)
        rows = self.value()[span[0]:span[1]].split("\n")
        cells = rows[row].split("\t") if row < len(rows) else []
        return cells[col].strip() if col < len(cells) else ""

    def go_to_cell(self, block: int, row: int, col: int) -> bool:
        """Put the caret at the start of a cell; False when there is no such cell."""
        s, e = next((s, e) for s, e, i in self.spans if i == block)
        rows = self.value()[s:e].split("\n")
        if not 0 <= row < len(rows):
            return False
        cells = rows[row].split("\t")
        if not 0 <= col < len(cells):
            return False
        at = s + sum(len(r) + 1 for r in rows[:row]) + sum(len(c) + 1 for c in cells[:col])
        self.set_caret(at)
        return True
