"""The page view: a native Windows rich edit control that screen readers support.

Blocks are rendered one per paragraph. Headings get larger bold fonts, list
items a bullet, tables one tab separated line per row. Reading the control
back (to_blocks) recovers the structure from those styles, so whatever the
user edits is what gets exported.
"""
from __future__ import annotations

import re

import wx

from .document import (BOLD, HEADING, ITALIC, LIST_ITEM, MAX_GAP, PARAGRAPH, TABLE, UNDERLINE,
                       Block)

BULLET = "• "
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


def soft_breaks(text: str) -> str:
    """Vertical tabs, Unicode line and paragraph separators -> plain line breaks."""
    return text.translate(SOFT_BREAKS)


def block_display_text(b: Block, plain_lines: bool = False) -> str:
    """The text of a block as shown: line breaks inside a paragraph are real lines (screen
    readers read them as lines; a \\v would be read as "vertical tab"). plain_lines is kept
    for callers; the text is the same either way."""
    if b.kind == TABLE:
        return "\n".join("\t".join(soft_breaks(c).replace("\t", " ").replace("\n", " ")
                                     for c in r) for r in (b.rows or []))
    text = soft_breaks(b.text)
    return BULLET + text if b.kind == LIST_ITEM else text


def page_display_text(blocks: list[Block]) -> str:
    return "\n".join(block_display_text(b) for b in blocks)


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
        self.ctrl.SetBackgroundColour(bg)
        self.ctrl.SetForegroundColour(fg)
        self.ctrl.SetDefaultStyle(self._attr(Block()))
        if self.ctrl.GetLastPosition() > 0:
            self.ctrl.SetStyle(0, self.ctrl.GetLastPosition(), wx.TextAttr(fg, bg))
        self.ctrl.Refresh()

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
        return max(self.base_size + 1, round(self.base_size * HEADING_PCT.get(level, 106) / 100))

    def _attr(self, b: Block) -> wx.TextAttr:
        fg, bg = self.colours()
        if b.kind == HEADING:
            font = self._font(self.heading_size(b.level or 1), bold=True)
        else:
            font = self._font(self.base_size, bool(b.flags & BOLD), bool(b.flags & ITALIC),
                              bool(b.flags & UNDERLINE))
        attr = wx.TextAttr(fg, bg, font)
        attr.SetRightIndent(0)              # not a continuation line (see CONTINUATION_INDENT)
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
            for i, b in enumerate(self.blocks):
                text = block_display_text(b, self.plain_lines)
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
                if i < len(self.blocks) - 1:
                    text += "\n"
                c.SetDefaultStyle(self._attr(b))
                c.AppendText(text)
                end = pos + len(text.rstrip("\n"))
                self.spans.append((pos, end, i))
                pos += len(text)
            c.SetDefaultStyle(self._attr(Block()))
            if continued:
                mark = wx.TextAttr()
                mark.SetRightIndent(CONTINUATION_INDENT)
                value = c.GetValue()
                for s0, e0 in continued:
                    c.SetStyle(self.to_ctrl(s0, value), self.to_ctrl(e0, value), mark)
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
                prev.text += "\n" + line.rstrip()
                prev.runs = None
                s0, _e, bi = spans[-1]
                spans[-1] = (s0, start + len(line), bi)
                continue
            if "\t" in line and not line.startswith(BULLET):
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
            if line.startswith(BULLET) or line.startswith("•"):
                blocks.append(Block(LIST_ITEM, text.lstrip("•").lstrip(), 0, align))
            elif size > self.base_size and bold:
                blocks.append(Block(HEADING, text.strip(), self._level_for(size), align))
            else:
                flags = (BOLD if bold else 0) | (ITALIC if italic else 0) | (UNDERLINE if under else 0)
                blocks.append(Block(PARAGRAPH, text, 0, align, flags))
            blocks[-1].gap = gap
            spans.append((start, start + len(line), len(blocks) - 1))
        flush_table(len(value))
        return blocks, spans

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
                self.ctrl.SetDefaultStyle(self._attr(Block()))
                self.dirty = True
                return "List ended"
            if a > s + 1:
                self.ctrl.WriteText("\n" + BULLET)
                self.dirty = True
                return "bullet"
            return None
        if a == e and e > s and self._is_heading_at(s):
            self.ctrl.WriteText("\n")
            normal = self._attr(Block())
            self.ctrl.SetDefaultStyle(normal)
            pos = self.ctrl.GetInsertionPoint()
            self.ctrl.SetStyle(pos, pos, normal)
            self.dirty = True
            return "Normal text"
        return None

    def toggle_bullet(self) -> bool:
        s, e = self._selected_line_range()
        value = self.value()
        lines = value[s:e].split("\n")
        add = not all(l.startswith(BULLET) for l in lines if l)
        out = []
        for l in lines:
            if add and l and not l.startswith(BULLET):
                l = BULLET + l
            elif not add and l.startswith(BULLET):
                l = l[len(BULLET):]
            out.append(l)
        self.ctrl.Replace(self.to_ctrl(s, value), self.to_ctrl(e, value), "\n".join(out))
        self.dirty = True
        return add
