"""The page image beside the text (View, Page image beside the text, Ctrl+Alt+I).

A sighted user who corrects what OCR read sees the page of the PDF or the image on one side
and the text on the other, and the picture follows the page turns. The pane is only for the
eye: the screen reader stays in the text, and the pane can be hidden and shown again at any
time (the choice is remembered).

The picture is made in the background, so a page turn never waits for it, and the last few
pages are kept so that going back and forth is quick.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict

import wx

from . import ctxmenu

log = logging.getLogger(__name__)

RENDER_DPI = 150          # sharp enough at the width of half a window, quick to make
KEEP_PAGES = 4            # pictures kept for going back and forth
MIN_SCALE, MAX_SCALE = 0.1, 4.0
STEP = 1.25               # + and - change the size by a quarter
SCROLL_UNIT = 20

HELP = "+ and - change the size, 0 fits the width, arrows scroll, Escape goes back to the text"


def fit_scale(image_width: int, room: int) -> float:
    """The scale at which a picture `image_width` pixels wide fills `room` pixels."""
    if image_width <= 0:
        return 1.0
    return max(MIN_SCALE, min(MAX_SCALE, max(1, room) / image_width))


def zoom_step(scale: float, bigger: bool) -> float:
    scale = scale * STEP if bigger else scale / STEP
    return max(MIN_SCALE, min(MAX_SCALE, scale))


class PageImagePane(wx.ScrolledWindow):
    """Shows one page of a document as a picture. show_page(doc, index) asks for a page;
    zoom 0 means "fit the width of the pane", any other number is the scale."""

    def __init__(self, parent: wx.Window, back_to_text=None):
        super().__init__(parent, style=wx.HSCROLL | wx.VSCROLL | wx.WANTS_CHARS,
                         name="Page image")
        self.SetScrollRate(SCROLL_UNIT, SCROLL_UNIT)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetToolTip(HELP)
        self.back_to_text = back_to_text   # called on Escape
        self.zoom = 0.0                    # 0: fit the width
        self.image = None                  # PIL image of the page shown
        self.bitmap: wx.Bitmap | None = None
        self.message = ""
        self.doc = None
        self.index = -1
        self._cache: OrderedDict = OrderedDict()   # page index -> PIL image (of self.doc)
        self._generation = 0
        self._loading = False
        self._resize_call = None
        self._followed = None              # the caret line the picture last scrolled to
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.Bind(wx.EVT_MOUSEWHEEL, self._on_wheel)
        self.Bind(wx.EVT_LEFT_DOWN, lambda e: (self.SetFocus(), e.Skip()))
        ctxmenu.bind(self, self._menu)

    # ------------------------------------------------------------------
    # which page
    # ------------------------------------------------------------------
    def show_page(self, doc, index: int):
        """Show page `index` of `doc` (None: nothing). Asking for the page already shown
        does nothing, so this can be called on every move of the caret."""
        if doc is not self.doc:
            self._generation += 1
            self._cache.clear()
            self.doc, self.index = doc, -1
            self.zoom = 0.0
            self._loading = False
        if doc is None:
            self._set(None, "")
            return
        if index == self.index:
            return
        self.index = index
        self._followed = None
        if not getattr(doc, "image_renderer", None):
            self._set(None, "This document has no page images. Only PDF files and images "
                            "have them.")
            return
        if index in self._cache:
            self._cache.move_to_end(index)
            self._set(self._cache[index], "", top=True)
            return
        self._generation += 1
        self._loading = True
        self._set(None, f"Making the image of page {index + 1}...")
        threading.Thread(target=self._render, args=(doc, index, self._generation),
                         name="page-image", daemon=True).start()

    def forget(self):
        """Drop the pictures (the document was closed or changed)."""
        self.show_page(None, -1)

    def _render(self, doc, index: int, generation: int):
        image, error = None, ""
        try:
            image = doc.render_image(index, RENDER_DPI)
            if image is not None:
                image = image.convert("RGB")
        except Exception as exc:  # noqa: BLE001 - the text is still there to work on
            log.debug("page image %d not made", index + 1, exc_info=True)
            error = str(exc) or exc.__class__.__name__
        wx.CallAfter(self._rendered, doc, index, generation, image, error)

    def _rendered(self, doc, index: int, generation: int, image, error: str):
        if not self or doc is not self.doc:
            return
        if image is not None:
            self._cache[index] = image
            self._cache.move_to_end(index)
            while len(self._cache) > KEEP_PAGES:
                self._cache.popitem(last=False)
        if generation != self._generation or index != self.index:
            return                                 # the user has turned the page since
        self._loading = False
        if image is None:
            self._set(None, f"The image of page {index + 1} could not be made"
                            + (f": {error}" if error else "."))
        else:
            self._set(image, "", top=True)

    def follow(self, line: int, lines: int):
        """The caret is on `line` of the `lines` lines of the text (from 0): scroll the picture
        so the same part of the page is in sight, a third of the way down. Only when the line
        changes, so the picture can still be scrolled by hand while one line is corrected."""
        if self.image is None or lines <= 1 or line == self._followed:
            return
        self._followed = line
        vh = self.GetVirtualSize().height
        ch = self.GetClientSize().height
        if vh <= ch:
            return
        y = line / (lines - 1) * vh - ch / 3
        self.Scroll(self.GetViewStart()[0], max(0, int(y)) // SCROLL_UNIT)

    @property
    def loading(self) -> bool:
        return self._loading

    # ------------------------------------------------------------------
    # size
    # ------------------------------------------------------------------
    def _margin(self) -> int:
        return self.FromDIP(8)

    def scale(self) -> float:
        if self.image is None:
            return 1.0
        if self.zoom:
            return self.zoom
        room = self.GetClientSize().width - 2 * self._margin()
        return fit_scale(self.image.width, room)

    def set_zoom(self, zoom: float):
        """0 fits the width; keeps the middle of what is seen in the middle."""
        if self.image is None:
            return
        cw, ch = self.GetClientSize()
        x, y = self.CalcUnscrolledPosition(cw // 2, ch // 2)
        old = self.scale()
        self.zoom = zoom
        new = self.scale()
        self._rebuild()
        if old > 0:
            nx, ny = int(x * new / old) - cw // 2, int(y * new / old) - ch // 2
            self.Scroll(max(0, nx // SCROLL_UNIT), max(0, ny // SCROLL_UNIT))
        self.SetToolTip(f"{int(round(new * 100 * 96 / RENDER_DPI))}%. {HELP}")

    def _set(self, image, message: str, top: bool = False):
        self.image = image
        self.message = message
        self._rebuild()
        if top:
            self.Scroll(0, 0)

    def _rebuild(self):
        m = self._margin()
        if self.image is None:
            self.bitmap = None
            self.SetVirtualSize((1, 1))
            self.Refresh()
            return
        s = self.scale()
        w = max(1, int(self.image.width * s))
        h = max(1, int(self.image.height * s))
        from PIL import Image
        img = self.image if (w, h) == self.image.size else self.image.resize(
            (w, h), Image.LANCZOS if s < 1 else Image.BICUBIC)
        wximg = wx.Image(w, h)
        wximg.SetData(img.tobytes())
        self.bitmap = wx.Bitmap(wximg)
        self.SetVirtualSize((w + 2 * m, h + 2 * m))
        self.Refresh()

    def _on_size(self, evt):
        evt.Skip()
        if self.image is None or self.zoom:
            self.Refresh()
            return
        if self._resize_call:                      # fit the width once the size settles
            self._resize_call.Stop()
        self._resize_call = wx.CallLater(120, self._rebuild_if_alive)

    def _rebuild_if_alive(self):
        self._resize_call = None
        if self:
            self._rebuild()

    # ------------------------------------------------------------------
    # drawing
    # ------------------------------------------------------------------
    def _colours(self):
        bg = self.GetParent().GetBackgroundColour()
        fg = wx.Colour(40, 40, 40) if bg.GetLuminance() > 0.5 else wx.Colour(230, 230, 230)
        return bg, fg

    def _on_paint(self, evt):
        dc = wx.AutoBufferedPaintDC(self)
        bg, fg = self._colours()
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        m = self._margin()
        if self.bitmap is None:
            if self.message:
                dc.SetTextForeground(fg)
                dc.SetFont(self.GetFont())
                width = max(50, self.GetClientSize().width - 2 * m)
                dc.DrawLabel(_wrap(dc, self.message, width),
                             wx.Rect(m, m, width, self.GetClientSize().height - 2 * m),
                             wx.ALIGN_LEFT | wx.ALIGN_TOP)
            return
        self.DoPrepareDC(dc)
        bw, bh = self.bitmap.GetWidth(), self.bitmap.GetHeight()
        x = max(m, (self.GetClientSize().width - bw) // 2)
        dc.SetPen(wx.Pen(fg.ChangeLightness(160 if bg.GetLuminance() > 0.5 else 60)))
        dc.SetBrush(wx.TRANSPARENT_BRUSH)
        dc.DrawRectangle(x - 1, m - 1, bw + 2, bh + 2)       # the edge of the sheet
        dc.DrawBitmap(self.bitmap, x, m)

    # ------------------------------------------------------------------
    # keys and mouse
    # ------------------------------------------------------------------
    def _menu(self) -> list:
        """The menu of the Applications key: the keys of the picture."""
        seen = self.image is not None
        return [("Zoom &in\t+", lambda: self.set_zoom(zoom_step(self.scale(), True)), seen),
                ("Zoom &out\t-", lambda: self.set_zoom(zoom_step(self.scale(), False)), seen),
                ("&Fit width\t0", lambda: self.set_zoom(0.0), seen), None,
                ("&Back to the text\tEsc", self.back_to_text, self.back_to_text is not None)]

    def _on_key(self, evt):
        k = evt.GetKeyCode()
        mods = evt.GetModifiers()
        if mods not in (wx.MOD_NONE, wx.MOD_SHIFT):
            evt.Skip()                              # menu shortcuts and page turns
            return
        if k in (ord("+"), ord("="), wx.WXK_NUMPAD_ADD):
            self.set_zoom(zoom_step(self.scale(), True))
        elif k in (ord("-"), wx.WXK_NUMPAD_SUBTRACT):
            self.set_zoom(zoom_step(self.scale(), False))
        elif k in (ord("0"), wx.WXK_NUMPAD0):
            self.set_zoom(0.0)
        elif k == wx.WXK_ESCAPE and self.back_to_text:
            self.back_to_text()
        elif not self._scroll_key(k):
            evt.Skip()

    def _scroll_key(self, k: int) -> bool:
        x, y = self.GetViewStart()
        page = max(1, self.GetClientSize().height // SCROLL_UNIT - 2)
        moves = {wx.WXK_UP: (0, -2), wx.WXK_DOWN: (0, 2), wx.WXK_LEFT: (-2, 0),
                 wx.WXK_RIGHT: (2, 0), wx.WXK_PAGEUP: (0, -page), wx.WXK_PAGEDOWN: (0, page),
                 wx.WXK_SPACE: (0, page)}
        if k == wx.WXK_HOME:
            self.Scroll(0, 0)
        elif k == wx.WXK_END:
            self.Scroll(0, self.GetVirtualSize().height // SCROLL_UNIT)
        elif k in moves:
            dx, dy = moves[k]
            self.Scroll(max(0, x + dx), max(0, y + dy))
        else:
            return False
        return True

    def _on_wheel(self, evt):
        if evt.ControlDown() and self.image is not None:
            self.set_zoom(zoom_step(self.scale(), evt.GetWheelRotation() > 0))
            return
        evt.Skip()


def _wrap(dc, text: str, width: int) -> str:
    """Breaks `text` into lines no wider than `width` on `dc`."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and dc.GetTextExtent(trial)[0] > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return "\n".join(lines)
