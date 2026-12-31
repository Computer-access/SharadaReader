"""Dialogs. Every input control is created right after its label so Windows
screen readers (NVDA, JAWS, Narrator) announce the label with the control."""
from __future__ import annotations

import logging
import os
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable

import wx

from . import ctxmenu
from . import ocr as ocr_pkg
from pathlib import Path

from .config import (APP_NAME, data_dirs, explorer_path, is_packaged, open_file, open_url,
                     tessdata_dir)
from .editor import THEMES
from .i18n import tr
from .ocr import chrome_ocr, google_vision, tesseract
from .ocr.indic import INDIC
from .ocr.tesseract import TesseractEngine

log = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def add_field(parent, sizer, label: str, make: Callable[[], wx.Window], expand=True):
    st = wx.StaticText(parent, label=label)
    ctrl = make()
    sizer.Add(st, 0, wx.LEFT | wx.RIGHT | wx.TOP, 6)
    sizer.Add(ctrl, 0, (wx.EXPAND if expand else 0) | wx.ALL, 6)
    return ctrl


class ProgressWindow(wx.Dialog):
    """Progress that screen readers can follow without being flooded: the text changes at
    most every 2 seconds (and only when it says something new), the bar moves in steps of
    5 %, and the focus is on a Stop button (Escape also stops).
    on_stop() is called once when the user stops."""

    QUIET_SECONDS = 2.0

    def __init__(self, parent, title: str, message: str, on_stop=None,
                 stop_label: str = "&Stop", on_background=None):
        super().__init__(parent, title=title,
                         style=wx.DEFAULT_DIALOG_STYLE & ~wx.CLOSE_BOX | wx.CAPTION)
        self.on_stop = on_stop
        self.on_background = on_background
        self.stopped = False
        self._last_text = message
        self._last_time = 0.0
        self._last_pct = -100
        s = wx.BoxSizer(wx.VERTICAL)
        self.text = wx.StaticText(self, label=message, size=(460, -1))
        s.Add(self.text, 0, wx.EXPAND | wx.ALL, 10)
        self.gauge = wx.Gauge(self, range=100, size=(460, -1))
        self.gauge.SetName("Progress")
        s.Add(self.gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        if on_background:
            bg = wx.Button(self, label="Continue in the &background")
            bg.SetToolTip("Close this window and keep reading while the pages are recognised")
            bg.Bind(wx.EVT_BUTTON, lambda e: self.on_background())
            row.Add(bg, 0, wx.RIGHT, 8)
        self.stop = wx.Button(self, wx.ID_CANCEL, stop_label)
        self.stop.Bind(wx.EVT_BUTTON, self._on_stop)
        row.Add(self.stop, 0)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(s)
        self.SetEscapeId(wx.ID_CANCEL)
        self.Bind(wx.EVT_CLOSE, self._on_stop)
        self.CentreOnParent()
        self.stop.SetFocus()

    def _on_stop(self, evt=None):
        if self.stopped:
            return
        self.stopped = True
        self.stop.Disable()
        self.text.SetLabel("Stopping, please wait...")
        if self.on_stop:
            self.on_stop()

    def update(self, done: int, total: int, message: str | None = None):
        """Show progress; cheap to call often."""
        import time
        if self.stopped:
            return
        pct = int(done * 100 / total) if total else 0
        if total and abs(pct - self._last_pct) >= 5:
            self.gauge.SetValue(max(0, min(100, pct)))
            self._last_pct = pct
        elif not total:
            self.gauge.Pulse()
        now = time.monotonic()
        if message and message != self._last_text and now - self._last_time >= self.QUIET_SECONDS:
            self._last_text, self._last_time = message, now
            self.text.SetLabel(message)


def get_chrome_ocr(parent, ask: bool = True) -> bool:
    """Downloads Chrome's OCR library straight from Google's update server (as Chrome does),
    with a progress window. Returns True when Chrome OCR is ready afterwards."""
    from .ocr import screenai_download
    from .ocr.base import OcrCancelled
    if chrome_ocr.find_library():
        wx.MessageBox("Chrome OCR is already on this computer.", "Chrome OCR", wx.ICON_INFORMATION, parent)
        return True
    try:
        comp = run_with_progress(parent, "Chrome OCR", "Asking Google for Chrome OCR...",
                                 lambda prog, cancel: screenai_download.check_latest())
    except OcrCancelled:
        return False
    except Exception as exc:  # noqa: BLE001 - shown to the user
        wx.MessageBox(f"Google's update server could not be reached: {exc}\n\nCheck the internet "
                      "connection and try again.", "Chrome OCR", wx.ICON_ERROR, parent)
        return False
    size = comp.size // 1048576 or 120
    if ask and wx.MessageBox(
            f"Download Chrome OCR {comp.version} ({size} MB) from Google now?\n\nIt is the OCR that "
            "Google Chrome uses: offline, fast and very accurate, also for Indian scripts. Chrome does "
            "not need to be open or installed. The file is checked before it is used.",
            "Get Chrome OCR", wx.YES_NO | wx.ICON_QUESTION, parent) != wx.YES:
        return False
    try:
        folder = run_with_progress(parent, "Chrome OCR", f"Downloading Chrome OCR {comp.version}",
                                   lambda prog, cancel: screenai_download.install(prog, cancel, comp))
    except OcrCancelled:
        wx.MessageBox("The download was stopped. Nothing was installed.", "Chrome OCR",
                      wx.ICON_INFORMATION, parent)
        return False
    except Exception as exc:  # noqa: BLE001 - shown to the user
        log.exception("Chrome OCR download failed")
        wx.MessageBox(f"Chrome OCR could not be installed: {exc}", "Chrome OCR", wx.ICON_ERROR, parent)
        return False
    log.info("Chrome OCR ready in %s", folder)
    top = wx.GetTopLevelParent(parent)
    if hasattr(top, "announce"):
        top.announce("Chrome OCR is ready.")
    wx.MessageBox("Chrome OCR is ready. It is used for OCR from now on when the OCR engine is Chrome OCR "
                  "(OCR menu, OCR engine).", "Chrome OCR", wx.ICON_INFORMATION, parent)
    return True


def run_with_progress(parent, title: str, message: str, work, stop_label: str = "&Stop",
                      delay: float = 0.0, percent: bool = False):
    """Run work(progress, cancel) in a thread while a ProgressWindow is shown; the user can
    stop it. Raises what work raised (OcrCancelled when stopped).
    delay: the window is shown only when the work takes longer than this many seconds (quick
    work then needs no window for the screen reader to announce).
    percent: progress is shown as "(40 %)" instead of "(40 of 100)"."""
    cancel = threading.Event()
    state = {"done": 0, "total": 0, "result": None, "error": None, "msg": message}

    def progress(done, total, msg=None):
        state["done"], state["total"] = done, total
        if msg:
            state["msg"] = msg

    def runner():
        try:
            state["result"] = work(progress, cancel)
        except BaseException as exc:  # noqa: BLE001 - reported to the user
            state["error"] = exc

    t = threading.Thread(target=runner, daemon=True)
    if delay > 0:
        t.start()
        t.join(delay)
        if not t.is_alive():
            if state["error"]:
                raise state["error"]
            return state["result"]
    dlg = ProgressWindow(parent, title, message, cancel.set, stop_label)
    timer = wx.Timer(dlg)

    def tick(evt):
        if not t.is_alive():
            timer.Stop()
            dlg.EndModal(wx.ID_OK)
            return
        msg = state["msg"]
        if percent and state["total"]:
            msg += f" ({state['done'] * 100 // state['total']} %)"
        elif state["total"] > 10000:
            msg += f" ({state['done'] // 1048576} of {state['total'] // 1048576} MB)"
        elif state["total"]:
            msg += f" ({state['done']} of {state['total']})"
        dlg.update(state["done"], state["total"], msg)

    dlg.Bind(wx.EVT_TIMER, tick, timer)
    if t.ident is None:                 # not started yet (no delay)
        t.start()
    timer.Start(250)
    try:
        dlg.ShowModal()                 # ends when the work has finished (or was stopped)
    finally:
        timer.Stop()
        dlg.Destroy()
    t.join()
    if state["error"]:
        raise state["error"]                    # OcrCancelled when the work noticed the stop
    return state["result"]

def std_buttons(dlg, sizer, flags=wx.OK | wx.CANCEL):
    sizer.Add(dlg.CreateSeparatedButtonSizer(flags), 0, wx.EXPAND | wx.ALL, 8)


class TextInfoDialog(wx.Dialog):
    """Read-only, focusable text so screen reader users can review it line by line."""

    def __init__(self, parent, title: str, text: str, size=(620, 460)):
        super().__init__(parent, title=title, size=size,
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        s = wx.BoxSizer(wx.VERTICAL)
        self.text = add_field(self, s, title + ":", lambda: wx.TextCtrl(
            self, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2))
        s.GetItem(self.text).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        copy = wx.Button(self, label="&Copy to clipboard")
        close = wx.Button(self, wx.ID_CLOSE, "&Close")
        row.Add(copy, 0, wx.ALL, 4)
        row.Add(close, 0, wx.ALL, 4)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizer(s)
        copy.Bind(wx.EVT_BUTTON, lambda e: to_clipboard(text))
        close.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE))
        ctxmenu.forText(self.text, to_clipboard,
                        [("Close\tEsc", lambda: self.EndModal(wx.ID_CLOSE))])
        self.SetEscapeId(wx.ID_CLOSE)
        self.text.SetFocus()
        self.CentreOnParent()


class UpdateDialog(wx.Dialog):
    """A newer Sharada Reader: the versions and what's new in a read-only text that has the
    focus (so the screen reader reads it), then Download and install, Open the release page,
    Skip this version and Close. self.choice is "install", "page", "skip" or ""."""

    def __init__(self, parent, rel, current: str):
        super().__init__(parent, title="Sharada Reader update", size=(620, 460),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.choice = ""
        text = (tr(f"Sharada Reader {rel.version} is available. You have version {current}.")
                + "\n\n" + (rel.notes or rel.name))
        s = wx.BoxSizer(wx.VERTICAL)
        self.text = add_field(self, s, "What's new:", lambda: wx.TextCtrl(
            self, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2))
        s.GetItem(self.text).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        buttons = []
        if rel.setup_url:
            size = f" ({rel.setup_size // 1048576} MB)" if rel.setup_size >= 1048576 else ""
            buttons.append(("install", f"&Download and install{size}"))
        buttons += [("page", "Open the release &page"), ("skip", "&Skip this version")]
        for choice, label in buttons:
            b = wx.Button(self, label=label)
            b.Bind(wx.EVT_BUTTON, lambda e, c=choice: self._end(c))
            row.Add(b, 0, wx.ALL, 4)
        close = wx.Button(self, wx.ID_CLOSE, "&Close")
        close.Bind(wx.EVT_BUTTON, lambda e: self._end(""))
        row.Add(close, 0, wx.ALL, 4)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizer(s)
        ctxmenu.forText(self.text, to_clipboard, [(label, lambda c=choice: self._end(c))
                                                  for choice, label in buttons])
        self.SetEscapeId(wx.ID_CLOSE)
        self.text.SetFocus()
        self.CentreOnParent()

    def _end(self, choice: str):
        self.choice = choice
        self.EndModal(wx.ID_OK)


def to_clipboard(text: str) -> bool:
    if wx.TheClipboard.Open():
        try:
            wx.TheClipboard.SetData(wx.TextDataObject(text))
            return True
        finally:
            wx.TheClipboard.Close()
    return False


# ----------------------------------------------------------------------
# find / replace
# ----------------------------------------------------------------------
@dataclass
class FindState:
    text: str = ""
    replace: str = ""
    history: list = field(default_factory=list)
    match_case: bool = False
    whole_word: bool = False
    wildcard: bool = False
    regex: bool = False
    no_diacritics: bool = False
    all_pages: bool = True
    backward: bool = False


FIND_NEXT, FIND_ALL, REPLACE, REPLACE_ALL = 1001, 1002, 1003, 1004


class FindDialog(wx.Dialog):
    def __init__(self, parent, state: FindState, replace_mode=False):
        super().__init__(parent, title="Replace" if replace_mode else "Find")
        self.state = state
        s = wx.BoxSizer(wx.VERTICAL)
        self.find = add_field(self, s, "Fi&nd what:", lambda: wx.ComboBox(
            self, value=state.text, choices=state.history, size=(380, -1)))
        self.repl = None
        if replace_mode:
            self.repl = add_field(self, s, "Re&place with:", lambda: wx.TextCtrl(
                self, value=state.replace))
        opts = wx.StaticBoxSizer(wx.VERTICAL, self, "Options")
        box = opts.GetStaticBox()
        self.case = wx.CheckBox(box, label="Match &case")
        self.word = wx.CheckBox(box, label="&Whole words only")
        self.wild = wx.CheckBox(box, label="Use wil&dcards (* any text, ? one character)")
        self.regex = wx.CheckBox(box, label="Regular e&xpression")
        self.diac = wx.CheckBox(box, label="&Ignore accents (cafe finds café)")
        self.allp = wx.CheckBox(box, label="Search &all pages")
        self.back = wx.CheckBox(box, label="Search &backward")
        for cb, val in ((self.case, state.match_case), (self.word, state.whole_word),
                        (self.wild, state.wildcard), (self.regex, state.regex),
                        (self.diac, state.no_diacritics), (self.allp, state.all_pages),
                        (self.back, state.backward)):
            cb.SetValue(val)
            opts.Add(cb, 0, wx.ALL, 3)
        s.Add(opts, 0, wx.EXPAND | wx.ALL, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        buttons = [(FIND_NEXT, "&Find next"), (FIND_ALL, "Find a&ll")]
        if replace_mode:
            buttons += [(REPLACE, "&Replace"), (REPLACE_ALL, "R&eplace all")]
        for bid, label in buttons:
            b = wx.Button(self, bid, label)
            row.Add(b, 0, wx.ALL, 3)
            b.Bind(wx.EVT_BUTTON, self._done)
        cancel = wx.Button(self, wx.ID_CANCEL, "Close")
        row.Add(cancel, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizerAndFit(s)
        self.FindWindowById(FIND_NEXT).SetDefault()
        self.find.SetFocus()
        self.find.SelectAll()
        self.CentreOnParent()

    def _done(self, evt):
        st = self.state
        st.text = self.find.GetValue()
        if not st.text:
            wx.Bell()
            self.find.SetFocus()
            return
        if st.text in st.history:
            st.history.remove(st.text)
        st.history.insert(0, st.text)
        del st.history[20:]
        if self.repl is not None:
            st.replace = self.repl.GetValue()
        st.match_case, st.whole_word = self.case.GetValue(), self.word.GetValue()
        st.wildcard, st.regex = self.wild.GetValue(), self.regex.GetValue()
        st.no_diacritics, st.all_pages = self.diac.GetValue(), self.allp.GetValue()
        st.backward = self.back.GetValue()
        self.EndModal(evt.GetId())


def _line_menu(dlg, box, on_delete=None) -> list:
    """The menu of a list whose Enter goes to the place of the line."""
    chosen = box.GetSelection() != wx.NOT_FOUND
    menu = [("&Go to\tEnter", lambda: dlg.EndModal(wx.ID_OK), chosen)]
    if on_delete:
        menu.append(("&Delete", on_delete, chosen))
    return menu + [None,
                   ("Copy this &line", lambda: to_clipboard(box.GetStringSelection()), chosen),
                   ("Copy &all the lines", lambda: to_clipboard("\n".join(box.GetStrings())),
                    box.GetCount() > 0)]


class ChoiceListDialog(wx.Dialog):
    """A list of items (find results, bookmarks...) - Enter opens the item."""

    def __init__(self, parent, title: str, label: str, items: list[str], delete_cb=None):
        super().__init__(parent, title=title, size=(640, 440),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        s = wx.BoxSizer(wx.VERTICAL)
        self.items = items
        self.list = add_field(self, s, label, lambda: wx.ListBox(self, choices=items))
        s.GetItem(self.list).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        go = wx.Button(self, wx.ID_OK, "&Go to")
        row.Add(go, 0, wx.ALL, 3)
        on_delete = None
        if delete_cb:
            dl = wx.Button(self, label="&Delete")
            row.Add(dl, 0, wx.ALL, 3)

            def on_delete(e=None):
                i = self.list.GetSelection()
                if i != wx.NOT_FOUND:
                    delete_cb(i)
                    self.list.Delete(i)
                    if self.list.GetCount():
                        self.list.SetSelection(min(i, self.list.GetCount() - 1))
            dl.Bind(wx.EVT_BUTTON, on_delete)
        row.Add(wx.Button(self, wx.ID_CANCEL, "Close"), 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizer(s)
        go.SetDefault()
        if items:
            self.list.SetSelection(0)
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.EndModal(wx.ID_OK))
        ctxmenu.bind(self.list, lambda: _line_menu(self, self.list, on_delete))
        self.list.SetFocus()
        self.CentreOnParent()

    @property
    def selection(self) -> int:
        return self.list.GetSelection()


# ----------------------------------------------------------------------
# elements list (headings, tables, lists, paragraphs, bookmarks)
# ----------------------------------------------------------------------
ELEMENT_TYPES = [("H", "&Headings"), ("T", "&Tables"), ("L", "&List items"),
                 ("P", "&Paragraphs"), ("K", "&Bookmarks")]


class ElementsDialog(wx.Dialog):
    """provider(kind, whole_document) -> list[(label, target)]"""

    def __init__(self, parent, provider, kind="H"):
        super().__init__(parent, title="Elements list", size=(680, 520),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.provider = provider
        self.entries: list = []
        self.shown: list = []
        s = wx.BoxSizer(wx.VERTICAL)
        self.kind = wx.RadioBox(self, label="Type", choices=[l for _, l in ELEMENT_TYPES],
                                majorDimension=5, style=wx.RA_SPECIFY_COLS)
        self.kind.SetSelection(next((i for i, (k, _) in enumerate(ELEMENT_TYPES) if k == kind), 0))
        s.Add(self.kind, 0, wx.EXPAND | wx.ALL, 6)
        self.whole = wx.CheckBox(self, label="Whole &document (all pages)")
        self.whole.SetValue(True)
        s.Add(self.whole, 0, wx.ALL, 6)
        self.filter = add_field(self, s, "&Filter by:", lambda: wx.TextCtrl(self))
        self.list = add_field(self, s, "&Elements:", lambda: wx.ListBox(self))
        s.GetItem(self.list).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        go = wx.Button(self, wx.ID_OK, "&Go to")
        row.Add(go, 0, wx.ALL, 3)
        row.Add(wx.Button(self, wx.ID_CANCEL, "Close"), 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizer(s)
        go.SetDefault()
        self.kind.Bind(wx.EVT_RADIOBOX, lambda e: self.reload())
        self.whole.Bind(wx.EVT_CHECKBOX, lambda e: self.reload())
        self.filter.Bind(wx.EVT_TEXT, lambda e: self.apply_filter())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.EndModal(wx.ID_OK))
        ctxmenu.bind(self.list, lambda: _line_menu(self, self.list) if self.shown else [])
        self.reload()
        self.list.SetFocus()
        self.CentreOnParent()

    def reload(self):
        k = ELEMENT_TYPES[self.kind.GetSelection()][0]
        with wx.BusyCursor():
            self.entries = self.provider(k, self.whole.GetValue())
        self.apply_filter()

    def apply_filter(self):
        f = self.filter.GetValue().strip().lower()
        self.shown = [e for e in self.entries if f in e[0].lower()]
        self.list.Set([e[0] for e in self.shown] or ["(none found)"])
        if self.shown:
            self.list.SetSelection(0)

    @property
    def target(self):
        i = self.list.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.shown):
            return None
        return self.shown[i][1]


# ----------------------------------------------------------------------
# OCR page selection
# ----------------------------------------------------------------------
class OcrPagesDialog(wx.Dialog):
    def __init__(self, parent, page_count: int, current: int, engine_title: str,
                 background: bool = True):
        super().__init__(parent, title="Recognise text (OCR)")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(wx.StaticText(self, label=f"Engine: {engine_title}"), 0, wx.ALL, 8)
        self.mode = wx.RadioBox(self, label="Pages to recognise", majorDimension=1, choices=[
            "Pages &without readable text only (scanned or old-font pages)", "&All pages", "&Current page", "Page &range"])
        s.Add(self.mode, 0, wx.EXPAND | wx.ALL, 6)
        # From / To appear only for "Page range"
        self.range_row = row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label="&From page:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        self.start = wx.SpinCtrl(self, min=1, max=page_count, initial=current + 1)
        row.Add(self.start, 0, wx.ALL, 4)
        row.Add(wx.StaticText(self, label="&To page:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        self.end = wx.SpinCtrl(self, min=1, max=page_count, initial=page_count)
        row.Add(self.end, 0, wx.ALL, 4)
        s.Add(row, 0, wx.ALL, 4)
        self.replace = wx.CheckBox(self, label="Also recognise pages that have their own e&xisting "
                                               "text (replace it)")
        s.Add(self.replace, 0, wx.ALL, 6)
        self.background = wx.CheckBox(self, label="Recognise in the &background (keep reading)")
        self.background.SetValue(background)
        s.Add(self.background, 0, wx.ALL, 6)
        std_buttons(self, s)
        self.SetSizer(s)
        self.mode.Bind(wx.EVT_RADIOBOX, lambda e: self._show_fields())
        self._show_fields()
        self.mode.SetFocus()
        self.CentreOnParent()

    def _show_fields(self):
        mode = self.mode.GetSelection()
        self.GetSizer().Show(self.range_row, mode == 3, recursive=True)
        self.replace.Show(mode in (1, 3))
        self.background.Show(mode != 2)
        self.GetSizer().Layout()
        self.Fit()


# ----------------------------------------------------------------------
# OCR configuration
# ----------------------------------------------------------------------
class OcrConfigDialog(wx.Dialog):
    def __init__(self, parent, config):
        super().__init__(parent, title="OCR settings", size=(680, 600),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config = config
        self.o = dict(config["ocr"])
        s = wx.BoxSizer(wx.VERTICAL)
        self.nb = wx.Notebook(self)
        # simple settings first: General, the offline engines (no key), Performance, then the online services
        self.nb.AddPage(self._general(self.nb), "General")
        self.nb.AddPage(self._chrome(self.nb), "Chrome")
        self.nb.AddPage(self._tesseract(self.nb), "Tesseract")     # with its languages
        self.nb.AddPage(self._performance(self.nb), "Performance")
        self.nb.AddPage(self._gemini(self.nb), "Gemini")
        self.nb.AddPage(self._sarvam(self.nb), "Sarvam AI")
        self.nb.AddPage(self._claude(self.nb), "Claude")
        self.nb.AddPage(self._google(self.nb), "Google Vision")
        self.nb.AddPage(self._azure(self.nb), "Azure")
        self._t_refresh()
        s.Add(self.nb, 1, wx.EXPAND | wx.ALL, 6)
        std_buttons(self, s)
        self.SetSizer(s)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.CentreOnParent()

    # ---- general ------------------------------------------------------
    def _general(self, nb):
        p = wx.ScrolledWindow(nb, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
        p.SetScrollRate(0, 20)
        s = wx.BoxSizer(wx.VERTICAL)
        keys = list(ocr_pkg.ENGINE_TITLES)
        self.engine = wx.RadioBox(p, label="Default OCR &engine", majorDimension=1,
                                  choices=[ocr_pkg.ENGINE_TITLES[k] for k in keys])
        self.engine.SetSelection(keys.index(self.o.get("engine", "tesseract"))
                                 if self.o.get("engine") in keys else 0)
        self._engine_keys = keys
        s.Add(self.engine, 0, wx.EXPAND | wx.ALL, 6)
        self._accuracies = ["recommended", "fast", "custom"]
        self.accuracy = add_field(p, s, "OCR accurac&y:", lambda: wx.Choice(p, choices=[
            "Recommended: best accuracy (pages that read badly are read a second time)",
            "Fast: quicker, a little less accurate",
            "Custom: the settings below"]))
        a = self.o.get("accuracy", "recommended")
        self.accuracy.SetSelection(self._accuracies.index(a) if a in self._accuracies else 0)
        self.accuracy.Bind(wx.EVT_CHOICE, lambda e: self._a_update())
        self.auto = wx.CheckBox(p, label="Recognise PDF pages without text &automatically")
        self.auto.SetValue(bool(self.config["general"].get("auto_ocr_empty_pages", True)))
        s.Add(self.auto, 0, wx.ALL, 6)
        self.ahead = wx.CheckBox(p, label="Recognise the ne&xt page in advance while you read")
        self.ahead.SetValue(bool(self.o.get("ocr_next_page", True)))
        s.Add(self.ahead, 0, wx.ALL, 6)
        self.on_scroll = wx.CheckBox(p, label="Recognise pages reached by &mouse scrolling")
        self.on_scroll.SetValue(bool(self.o.get("ocr_on_scroll", True)))
        s.Add(self.on_scroll, 0, wx.ALL, 6)
        self.clean = wx.CheckBox(p, label="C&lean up recognised text")
        self.clean.SetValue(bool(self.config["general"].get("clean_ocr_text", True)))
        s.Add(self.clean, 0, wx.ALL, 6)
        self.no_numbers = wx.CheckBox(p, label="Leave out &page numbers")
        self.no_numbers.SetValue(bool(self.o.get("remove_page_numbers", True)))
        s.Add(self.no_numbers, 0, wx.ALL, 6)
        self.no_headers = wx.CheckBox(p, label="Leave out running &headers and footers")
        self.no_headers.SetValue(bool(self.o.get("remove_page_headers", True)))
        s.Add(self.no_headers, 0, wx.ALL, 6)
        # advanced: used only when OCR accuracy is Custom
        self.dpi = add_field(p, s, "Page image &resolution (DPI, 300 is best):",
                             lambda: wx.SpinCtrl(p, min=100, max=600,
                                                 initial=int(self.o.get("dpi", 300))), False)
        box = wx.StaticBoxSizer(wx.VERTICAL, p, "Image preparation")
        sb = box.GetStaticBox()
        self.pre = {}
        for key, label in (("contrast", "Improve &contrast"),
                           ("auto_invert", "Light text on dark &background"),
                           ("deskew", "Straighten tilted pages (&deskew)"),
                           ("denoise", "Remove &noise"),
                           ("sharpen", "Sharpen blurry &text"),
                           ("binarize", "Black and &white")):
            cb = wx.CheckBox(sb, label=label)
            cb.SetValue(bool(self.o.get(key)))
            box.Add(cb, 0, wx.ALL, 3)
            self.pre[key] = cb
        s.Add(box, 0, wx.EXPAND | wx.ALL, 6)
        st = wx.Button(p, label="Engine &status")
        st.Bind(wx.EVT_BUTTON, lambda e: show_engine_status(self, self._apply_to_copy()))
        s.Add(st, 0, wx.ALL, 6)
        p.SetSizer(s)
        self._a_update()
        return p

    def _a_update(self):
        custom = self.accuracy.GetSelection() == 2      # presets decide the image settings
        self.dpi.Enable(custom)
        for cb in self.pre.values():
            cb.Enable(custom)

    # ---- performance ------------------------------------------------------
    PRIORITIES = ["auto", "low", "below_normal", "normal"]

    def _performance(self, nb):
        from .ocr import base as B
        p = wx.Panel(nb)
        s = wx.BoxSizer(wx.VERTICAL)
        cores, gb = B.computer()
        rec_p, rec_t = B.recommended()
        info = (f"This computer has {cores} processor cores" +
                (f" and {gb:.0f} GB of memory" if gb else "") +
                f". Recommended: {B.PRIORITY_NAMES[rec_p].lower()} priority and {rec_t} "
                f"core{'s' if rec_t != 1 else ''} for OCR and training, so the screen reader "
                "stays smooth.")
        st = wx.TextCtrl(p, value=info, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.BORDER_NONE,
                         size=(-1, 60))
        st.SetName("Recommendation")
        s.Add(st, 0, wx.EXPAND | wx.ALL, 6)
        labels = {"auto": "Automatic (always the recommended settings)",
                  "low": "Low: slowest OCR, the screen reader is always smooth",
                  "below_normal": "Below normal: good balance",
                  "normal": "Normal: fastest OCR, the screen reader may slow down"}
        names = [labels[k] + (" - recommended" if k == rec_p else "") for k in self.PRIORITIES]
        self.p_priority = add_field(p, s, "OCR and training &priority:", lambda: wx.Choice(
            p, choices=names))
        pr = self.o.get("priority", "auto")
        self.p_priority.SetSelection(self.PRIORITIES.index(pr) if pr in self.PRIORITIES else 0)
        self.p_threads = add_field(
            p, s, f"Processor &cores to use (0 = recommended, {rec_t}; this computer has {cores}):",
            lambda: wx.SpinCtrl(p, min=0, max=cores, initial=int(self.o.get("threads", 0) or 0)),
            False)
        rec = wx.Button(p, label="Use &recommended settings")
        rec.Bind(wx.EVT_BUTTON, self._p_recommended)
        s.Add(rec, 0, wx.ALL, 6)
        p.SetSizer(s)
        return p

    def _p_recommended(self, evt):
        self.p_priority.SetSelection(0)
        self.p_threads.SetValue(0)
        parent = self.GetParent()
        if hasattr(parent, "announce"):
            parent.announce("Recommended settings chosen")

    # ---- languages (part of the Tesseract page) -------------------------
    AUTO, CHOSEN = 0, 1                       # first two entries of the language list

    def _languages(self, p, s):
        self._lang_codes = [c for c in tesseract.LANGUAGES if c not in ("auto", "osd")]
        names = ["Auto detected (the script of every page is detected)",
                 "User selected languages (recommended for Indian languages)"] + \
            [tesseract.LANGUAGES[c] for c in self._lang_codes]
        self.l_main = add_field(p, s, "Document &language:", lambda: wx.Choice(p, choices=names))
        self._deva = ["auto", "hin", "san", "mar", "nep"]
        self.l_deva_label = wx.StaticText(p, label="&Devanagari pages are in:")
        self.l_deva = wx.Choice(p, choices=["Sanskrit, Hindi or Marathi (detect)"] +
                                [f"{INDIC[c].english} ({INDIC[c].native})" for c in self._deva[1:]])
        s.Add(self.l_deva_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 6)
        s.Add(self.l_deva, 0, wx.ALL, 6)
        dv = self.o.get("devanagari_language", "auto")
        self.l_deva.SetSelection(self._deva.index(dv) if dv in self._deva else 0)
        self.l_several_label = wx.StaticText(p, label="Languages to &use (tick one or more):")
        self.l_several = wx.CheckListBox(p, size=(-1, 150),
                                         choices=[tesseract.LANGUAGES[c] for c in self._lang_codes])
        s.Add(self.l_several_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 6)
        s.Add(self.l_several, 0, wx.EXPAND | wx.ALL, 6)
        ctxmenu.forTicks(self.l_several)
        self.l_status = wx.TextCtrl(p, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.BORDER_NONE,
                                    size=(-1, 46))
        self.l_status.SetName("Language data")
        s.Add(self.l_status, 0, wx.EXPAND | wx.ALL, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.l_get = wx.Button(p, label="Download missin&g data")
        self.l_get.Bind(wx.EVT_BUTTON, self._l_download_missing)
        manage = wx.Button(p, label="&Manage languages...")
        manage.Bind(wx.EVT_BUTTON, self._l_manage)
        row.Add(self.l_get, 0, wx.ALL, 3)
        row.Add(manage, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALL, 3)
        for ctrl, ev in ((self.l_main, wx.EVT_CHOICE), (self.l_several, wx.EVT_CHECKLISTBOX)):
            ctrl.Bind(ev, lambda e: self._l_update())

    def _l_show(self, langs: list[str]):
        langs = [l for l in langs if l != "osd"] or ["auto"]
        if langs == ["auto"]:
            self.l_main.SetSelection(self.AUTO)
        elif len(langs) == 1 and langs[0] in self._lang_codes:
            self.l_main.SetSelection(2 + self._lang_codes.index(langs[0]))
        else:
            self.l_main.SetSelection(self.CHOSEN)
        self.l_several.SetCheckedItems([self._lang_codes.index(c) for c in langs
                                        if c in self._lang_codes])
        self._l_update()

    def _chosen_langs(self) -> list[str]:
        i = self.l_main.GetSelection()
        if i == self.AUTO or i < 0:
            return ["auto"]
        if i == self.CHOSEN:
            picked = [self._lang_codes[k] for k in self.l_several.GetCheckedItems()]
            return picked or ["auto"]
        return [self._lang_codes[i - 2]]

    def _missing(self, langs=None) -> list[str]:
        exe = self._t_exe()
        installed = tesseract.installed_languages(exe)
        langs = langs or self._chosen_langs()
        if "auto" in langs:
            if TesseractEngine._auto_probe_models(installed):
                return []
            return tesseract.download_list(["auto"], self.t_scripts.GetValue())
        return [m for m in tesseract.models_for(langs, self.t_scripts.GetValue())
                if m not in installed]

    def _l_update(self):
        i = self.l_main.GetSelection()
        for ctrl, shown in ((self.l_deva_label, i == self.AUTO), (self.l_deva, i == self.AUTO),
                            (self.l_several_label, i == self.CHOSEN),
                            (self.l_several, i == self.CHOSEN)):
            ctrl.Show(shown)                    # only what belongs to this choice is there
        self._t_panel.Layout()
        self._t_panel.FitInside()
        missing = self._missing()
        if not self._t_exe():
            msg = "The Tesseract engine is not installed yet (see below)."
        elif missing:
            msg = "Missing language data: " + ", ".join(self._model_names(missing)) + "."
        else:
            msg = "Ready: the language data is installed."
        self.l_status.SetValue(msg)
        self.l_get.Enable(bool(missing))

    @staticmethod
    def _model_names(models) -> list[str]:
        out = []
        for m in models:
            name = (m.replace("script/", "") + " script" if m.startswith("script/")
                    else tesseract.LANGUAGES.get(m, m).split(" (")[0])
            if name not in out:
                out.append(name)
        return out

    def _quality(self) -> str:
        return "best" if self.t_quality.GetSelection() == 1 else "fast"

    def _download(self, todo: list[str]) -> bool:
        quality = self._quality()

        def work(progress, cancel):
            for i, code in enumerate(todo):
                progress(i, len(todo), f"Downloading {self._model_names([code])[0]}")
                tesseract.download_language(code, quality, None, cancel)
            progress(len(todo), len(todo))
            return True

        try:
            run_with_progress(self, "Download languages", "Downloading", work, "&Stop download")
            return True
        except ocr_pkg.OcrCancelled:
            return False
        except Exception as exc:
            log.exception("language download failed")
            wx.MessageBox(f"Download failed: {exc}", "Languages", wx.ICON_ERROR, self)
            return False
        finally:
            self._t_refresh()

    def _l_download_missing(self, evt):
        todo = self._missing()
        if todo and self._download(todo):
            wx.MessageBox("Downloaded: " + ", ".join(self._model_names(todo)), "Languages",
                          wx.ICON_INFORMATION, self)

    def _l_manage(self, evt):
        dlg = LanguagesDialog(self, self._t_exe(), self.t_scripts.GetValue())
        if dlg.ShowModal() == wx.ID_OK:
            if dlg.remove:
                for code in dlg.remove:
                    tesseract.remove_language(code)
            if dlg.add:
                self._download(dlg.add)
            self._t_refresh()
        dlg.Destroy()

    # ---- tesseract ------------------------------------------------------
    def _tesseract(self, nb):
        p = wx.ScrolledWindow(nb, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
        p.SetScrollRate(0, 20)
        self._t_panel = p
        s = wx.BoxSizer(wx.VERTICAL)
        self._languages(p, s)
        s.Add(wx.StaticLine(p), 0, wx.EXPAND | wx.ALL, 6)
        self.t_status = wx.TextCtrl(p, style=wx.TE_READONLY | wx.BORDER_NONE)
        self.t_status.SetName("Tesseract")
        s.Add(self.t_status, 0, wx.EXPAND | wx.ALL, 6)
        self.t_path = add_field(p, s, "Tesseract &program (empty = find automatically):",
                                lambda: wx.TextCtrl(p, value=self.o.get("tesseract_path", "")))
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, fn in (("&Browse...", self._t_browse), ("&Find", self._t_detect),
                          ("Download &Tesseract...", self._t_download_engine)):
            b = wx.Button(p, label=label)
            b.Bind(wx.EVT_BUTTON, fn)
            row.Add(b, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALL, 3)
        self.t_quality = add_field(p, s, "Language data &quality:", lambda: wx.Choice(
            p, choices=["Fast (small download)",
                        "Best (more accurate, recommended for Indian languages)"]), False)
        self.t_quality.SetSelection(0 if self.o.get("tessdata_quality") == "fast" else 1)
        self.t_scripts = wx.CheckBox(p, label="Use &script models for Indian languages "
                                              "(more accurate)")
        self.t_scripts.SetValue(bool(self.o.get("use_script_models", True)))
        s.Add(self.t_scripts, 0, wx.ALL, 6)
        psm_keys = list(tesseract.PSM_MODES)
        self._psm_keys = psm_keys
        self.t_psm = add_field(p, s, "Page la&yout:", lambda: wx.Choice(
            p, choices=[tesseract.PSM_MODES[k] for k in psm_keys]), False)
        psm = int(self.o.get("psm", 3))
        self.t_psm.SetSelection(psm_keys.index(psm) if psm in psm_keys else 1)
        folder = wx.Button(p, label="Open language data f&older")
        folder.Bind(wx.EVT_BUTTON, lambda e: open_file(str(explorer_path(tessdata_dir()))))
        s.Add(folder, 0, wx.ALL, 6)
        p.SetSizer(s)
        self.t_scripts.Bind(wx.EVT_CHECKBOX, lambda e: self._t_refresh())
        self._l_show(self.o.get("languages") or ["auto"])
        return p

    def _t_exe(self):
        return tesseract.find_tesseract(self.t_path.GetValue().strip())

    def _t_refresh(self):
        exe = self._t_exe()
        self.t_status.SetValue(f"Ready: {tesseract.version(exe)} ({exe})" if exe else
                               "Tesseract is not installed. Press Download Tesseract.")
        if hasattr(self, "l_status"):
            self._l_update()

    def _t_browse(self, evt):
        with wx.FileDialog(self, "Select tesseract.exe", wildcard="tesseract.exe|tesseract.exe|"
                           "Programs (*.exe)|*.exe", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self.t_path.SetValue(d.GetPath())
                self._t_refresh()

    def _t_detect(self, evt):
        exe = tesseract.find_tesseract("")
        if exe:
            own = any(Path(exe).parent == d / "Tesseract-OCR" for d in data_dirs())
            self.t_path.SetValue("" if own else exe)      # Sharada Reader's own copy: found anyway
            self._t_refresh()
            wx.MessageBox(f"Tesseract found:\n{exe}", "Tesseract", wx.ICON_INFORMATION, self)
        else:
            wx.MessageBox("Tesseract was not found on this computer.", "Tesseract",
                          wx.ICON_WARNING, self)

    def _t_download_engine(self, evt):
        if not download_tesseract(self):
            return
        self.t_path.SetValue("")
        self._t_refresh()
        if self._missing():
            if wx.MessageBox("Tesseract is ready. Download the language data for your document "
                             "language now?", "Tesseract", wx.YES_NO | wx.ICON_QUESTION,
                             self) == wx.YES:
                self._l_download_missing(None)
        else:
            wx.MessageBox("Tesseract is ready.", "Tesseract", wx.ICON_INFORMATION, self)

    # ---- Gemini and Sarvam AI -----------------------------------------
    def _key_page(self, nb, info, key_name, test, links):
        from .ocr import cloud
        p = wx.Panel(nb)
        s = wx.BoxSizer(wx.VERTICAL)
        t = wx.StaticText(p, label=info)
        t.Wrap(620)
        s.Add(t, 0, wx.ALL, 6)
        key = add_field(p, s, "&API key:", lambda: wx.TextCtrl(
            p, value=cloud.get_key(self.config, key_name), style=wx.TE_PASSWORD))
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, fn in [("&Test key", test)] + links:
            b = wx.Button(p, label=label)
            b.Bind(wx.EVT_BUTTON, fn)
            row.Add(b, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALL, 3)
        return p, s, key

    def _gemini(self, nb):
        from .ocr import cloud
        p, s, self.gm_key = self._key_page(
            nb, "Google Gemini reads the page image with an AI model: very accurate for printed "
                "and handwritten text in Indian languages. Needs a Gemini API key from Google AI "
                "Studio (free to start); page images are sent to Google. The key is stored "
                "encrypted.", "gemini_api_key",
            lambda e: self._cloud_test("gemini", self.gm_key, "Gemini"),
            [("&Get a key (browser)", lambda e: open_url(cloud.GEMINI_KEY_URL))])
        self.gm_model = add_field(p, s, "&Model (empty = automatic: the newest Flash model):",
                                  lambda: wx.TextCtrl(p, value=self.o.get("gemini_model", "")))
        b = wx.Button(p, label="&Choose a model...")
        b.Bind(wx.EVT_BUTTON, self._gemini_choose)
        s.Add(b, 0, wx.ALL, 6)
        p.SetSizer(s)
        return p

    def _gemini_choose(self, evt):
        from .ocr import cloud
        key = self.gm_key.GetValue().strip()
        if not key:
            wx.MessageBox("Enter an API key first.", "Gemini", wx.ICON_WARNING, self)
            return
        try:
            with wx.BusyCursor():
                models = cloud.gemini_models(key)
        except Exception as exc:  # noqa: BLE001
            wx.MessageBox(str(exc), "Gemini", wx.ICON_ERROR, self)
            return
        if not models:
            wx.MessageBox("This key may not use any Gemini model.", "Gemini", wx.ICON_WARNING, self)
            return
        choices = ["Automatic (now " + cloud.best_gemini_model(models) + ")"] + models
        with wx.SingleChoiceDialog(self, "Gemini models this key may use, best first:",
                                   "Choose a model", choices) as d:
            cur = self.gm_model.GetValue().strip()
            d.SetSelection(choices.index(cur) if cur in choices else 0)
            ctxmenu.forChoices(d, to_clipboard)
            if d.ShowModal() == wx.ID_OK:
                i = d.GetSelection()
                self.gm_model.SetValue("" if i == 0 else choices[i])

    def _sarvam(self, nb):
        from .ocr import cloud
        p, s, self.sv_key = self._key_page(
            nb, "Sarvam AI (India) reads 22 Indian languages and English with its Sarvam Vision "
                "model. Needs a Sarvam AI API key; page images are sent to Sarvam AI. The "
                "document language is taken from the Tesseract page (Document language). The key "
                "is stored encrypted.", "sarvam_api_key",
            lambda e: self._cloud_test("sarvam", self.sv_key, "Sarvam AI"),
            [("&Get a key (browser)", lambda e: open_url(cloud.SARVAM_KEY_URL))])
        p.SetSizer(s)
        return p

    def _claude(self, nb):
        from .ocr import cloud
        p, s, self.cl_key = self._key_page(
            nb, "Claude (Anthropic) reads the page image with an AI model: accurate for printed and "
                "handwritten text, also in Indian languages. Needs an Anthropic API key (paid per "
                "page); page images are sent to Anthropic. The key is stored encrypted.",
            "claude_api_key", lambda e: self._cloud_test("claude", self.cl_key, "Claude"),
            [("&Get a key (browser)", lambda e: open_url(cloud.CLAUDE_KEY_URL))])
        self.cl_model = add_field(p, s, f"&Model (empty = {cloud.CLAUDE_DEFAULT_MODEL}):",
                                  lambda: wx.TextCtrl(p, value=self.o.get("claude_model", "")))
        p.SetSizer(s)
        return p

    def _azure(self, nb):
        from .ocr import cloud
        p, s, self.az_key = self._key_page(
            nb, "Microsoft Azure AI Vision (Read) recognises printed and handwritten text in many "
                "languages, among them Hindi, Marathi and Nepali. Needs an Azure AI services (Foundry) "
                "or Computer Vision resource; page images are sent to Microsoft. After the resource is "
                "made, open it in the Azure portal: Resource Management, Keys and Endpoint lists KEY 1 "
                "and the Endpoint. Paste both here. The key is stored encrypted.",
            "azure_api_key", lambda e: self._cloud_test("azure", self.az_key, "Azure"),
            [("&Create a resource (browser)", lambda e: open_url(cloud.AZURE_KEY_URL))])
        self.az_endpoint = add_field(p, s, "&Endpoint (https://<name>.cognitiveservices.azure.com):",
                                     lambda: wx.TextCtrl(p, value=self.o.get("azure_endpoint", "")))
        p.SetSizer(s)
        return p

    def _cloud_test(self, engine_key, field, name):
        key = field.GetValue().strip()
        if not key:
            wx.MessageBox("Enter an API key first.", name, wx.ICON_WARNING, self)
            return
        engine = ocr_pkg.ENGINES[engine_key](self._apply_to_copy())
        img = _sample_image("Sharada Reader test 123")
        try:
            text = run_with_progress(self, name, "Testing the API key",
                                     lambda prog, cancel: engine.recognize(img, api_key=key))
            wx.MessageBox(f"The key works. Recognised text:\n{text.strip()}", name,
                          wx.ICON_INFORMATION, self)
        except Exception as exc:
            wx.MessageBox(str(exc), f"{name} test failed", wx.ICON_ERROR, self)

    # ---- google ------------------------------------------------------
    def _google(self, nb):
        p = wx.Panel(nb)
        s = wx.BoxSizer(wx.VERTICAL)
        info = ("Very accurate online OCR, also for Indian languages. Needs your own API key; "
                "page images are sent to Google. The key is stored encrypted.")
        t = wx.StaticText(p, label=info)
        t.Wrap(620)
        s.Add(t, 0, wx.ALL, 6)
        key = google_vision.get_api_key(self.config)
        self.g_key = add_field(p, s, "&API key:", lambda: wx.TextCtrl(
            p, value=key, style=wx.TE_PASSWORD))
        self.g_show = wx.CheckBox(p, label="&Show key")
        s.Add(self.g_show, 0, wx.ALL, 6)
        self.g_show.Bind(wx.EVT_CHECKBOX, self._g_toggle)
        self.g_hints = add_field(p, s, "Language &hints (kn, sa, hi...; empty = from Languages):",
                                 lambda: wx.TextCtrl(p, value=self.o.get("google_language_hints", "")))
        self.g_feature = add_field(p, s, "Recognition &mode:", lambda: wx.Choice(
            p, choices=["Documents and dense text (DOCUMENT_TEXT_DETECTION)",
                        "Photos and signs (TEXT_DETECTION)"]), False)
        self.g_feature.SetSelection(1 if self.o.get("google_feature") == "TEXT_DETECTION" else 0)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, fn in (("&Test key", self._g_test),
                          ("&Enable Vision API (browser)", lambda e: open_url(google_vision.CONSOLE_URL)),
                          ("Create API &key (browser)", lambda e: open_url(google_vision.CREDENTIALS_URL))):
            b = wx.Button(p, label=label)
            b.Bind(wx.EVT_BUTTON, fn)
            row.Add(b, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALL, 3)
        p.SetSizer(s)
        self._g_panel = p
        return p

    def _g_toggle(self, evt):
        val = self.g_key.GetValue()
        style = 0 if self.g_show.GetValue() else wx.TE_PASSWORD
        sizer = self.g_key.GetContainingSizer()
        new = wx.TextCtrl(self._g_panel, value=val, style=style)
        sizer.Replace(self.g_key, new)
        self.g_key.Destroy()
        self.g_key = new
        self._g_panel.Layout()
        new.MoveBeforeInTabOrder(self.g_show)      # keep the key field before the checkbox
        self.g_show.SetFocus()

    def _g_test(self, evt):
        key = self.g_key.GetValue().strip()
        if not key:
            wx.MessageBox("Enter an API key first.", "Google Vision", wx.ICON_WARNING, self)
            return
        cfg = self._apply_to_copy()
        engine = google_vision.GoogleVisionEngine(cfg)
        img = _sample_image("Sharada Reader test 123")
        try:
            text = run_with_progress(self, "Google Vision", "Testing API key",
                                     lambda prog, cancel: engine.recognize(img, api_key=key))
            wx.MessageBox(f"The key works. Recognised text:\n{text.strip()}", "Google Vision",
                          wx.ICON_INFORMATION, self)
        except Exception as exc:
            wx.MessageBox(str(exc), "Google Vision test failed", wx.ICON_ERROR, self)

    # ---- chrome ------------------------------------------------------
    def _chrome(self, nb):
        p = wx.Panel(nb)
        s = wx.BoxSizer(wx.VERTICAL)
        self.c_status = wx.TextCtrl(p, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.BORDER_NONE,
                                    size=(-1, 70))
        self.c_status.SetName("Chrome OCR")
        s.Add(self.c_status, 0, wx.EXPAND | wx.ALL, 6)
        get = wx.Button(p, label="&Get Chrome OCR...")
        get.Bind(wx.EVT_BUTTON, self._c_get)
        s.Add(get, 0, wx.ALL, 6)
        self._c_show()
        self.c_path = add_field(p, s, "Chrome or Edge &program (empty = find automatically):",
                                lambda: wx.TextCtrl(p, value=self.o.get("chrome_path", "")))
        self.c_timeout = add_field(p, s, "&Timeout per page (seconds):", lambda: wx.SpinCtrl(
            p, min=10, max=600, initial=int(self.o.get("chrome_timeout", 60))), False)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, fn in (("&Browse...", self._c_browse), ("&Find", self._c_detect),
                          ("Te&st", self._c_test), ("Windows OCR &languages", self._c_langs)):
            b = wx.Button(p, label=label)
            b.Bind(wx.EVT_BUTTON, fn)
            row.Add(b, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALL, 3)
        p.SetSizer(s)
        return p

    def _c_show(self):
        lib = chrome_ocr.find_library()
        self.c_status.SetValue(
            "Uses the OCR of Google Chrome (the one its PDF viewer uses): offline, fast and very "
            "accurate, also for Indian scripts. " +
            (f"Ready: Chrome OCR library {lib.name}." if lib else
             "Not on this computer yet: press Get Chrome OCR. Sharada Reader downloads it from Google "
             "(about 120 MB); Chrome does not need to be open or installed."))

    def _c_get(self, evt):
        get_chrome_ocr(self)
        self._c_show()

    def _c_browse(self, evt):
        with wx.FileDialog(self, "Select chrome.exe or msedge.exe", wildcard="Programs (*.exe)|*.exe",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self.c_path.SetValue(d.GetPath())

    def _c_detect(self, evt):
        path = chrome_ocr.find_chrome("")
        if path:
            self.c_path.SetValue(path)
        wx.MessageBox(path or "Chrome or Edge was not found.", "Chrome OCR",
                      wx.ICON_INFORMATION if path else wx.ICON_WARNING, self)

    def _c_test(self, evt):
        engine = chrome_ocr.ChromeOcrEngine(self._apply_to_copy())
        img = _sample_image("Sharada Reader test 123")
        try:
            text = run_with_progress(self, "Chrome OCR", "Recognising a test image",
                                     lambda prog, cancel: engine.recognize(img))
            how = ("Chrome's own OCR" if chrome_ocr.ScreenAi.available() else
                   "Chrome text detector" if chrome_ocr.ChromeOcrEngine._detector_supported
                   else "Windows OCR engine")
            wx.MessageBox(f"Works ({how}). Recognised text:\n{text.strip()}", "Chrome OCR",
                          wx.ICON_INFORMATION, self)
        except Exception as exc:
            wx.MessageBox(str(exc), "Chrome OCR test failed", wx.ICON_ERROR, self)

    def _c_langs(self, evt):
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                str(chrome_ocr.WINOCR_SCRIPT), "-ListLanguages"],
                               capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                               creationflags=chrome_ocr.bg_flags())
            text = r.stdout.decode("utf-8", "replace").strip() or "No Windows OCR languages."
        except Exception as exc:
            text = str(exc)
        text += ("\n\nAdd more in Windows Settings > Time & language > Language & region > "
                 "Add a language (include the optical character recognition feature).")
        TextInfoDialog(self, "Windows OCR languages", text).ShowModal()

    # ---- apply ------------------------------------------------------
    def _collect(self, o: dict):
        o["engine"] = self._engine_keys[self.engine.GetSelection()]
        o["dpi"] = self.dpi.GetValue()
        for k, cb in self.pre.items():
            o[k] = cb.GetValue()
        o["tesseract_path"] = self.t_path.GetValue().strip()
        o["languages"] = self._chosen_langs()
        o["tessdata_quality"] = self._quality()
        o["use_script_models"] = self.t_scripts.GetValue()
        o["devanagari_language"] = self._deva[self.l_deva.GetSelection()]
        o["remove_page_numbers"] = self.no_numbers.GetValue()
        o["remove_page_headers"] = self.no_headers.GetValue()
        o["ocr_next_page"] = self.ahead.GetValue()
        o["ocr_on_scroll"] = self.on_scroll.GetValue()
        o["accuracy"] = self._accuracies[max(0, self.accuracy.GetSelection())]
        o["gemini_model"] = self.gm_model.GetValue().strip()
        o["claude_model"] = self.cl_model.GetValue().strip()
        o["azure_endpoint"] = self.az_endpoint.GetValue().strip()
        o["priority"] = self.PRIORITIES[max(0, self.p_priority.GetSelection())]
        o["threads"] = self.p_threads.GetValue()
        o["psm"] = self._psm_keys[self.t_psm.GetSelection()]
        o["google_language_hints"] = self.g_hints.GetValue().strip()
        o["google_feature"] = ("TEXT_DETECTION" if self.g_feature.GetSelection() == 1
                               else "DOCUMENT_TEXT_DETECTION")
        o["chrome_path"] = self.c_path.GetValue().strip()
        o["chrome_timeout"] = self.c_timeout.GetValue()

    def _apply_to_copy(self):
        import copy

        class _Cfg:
            def __init__(self, data):
                self.data = data

            def __getitem__(self, k):
                return self.data[k]

        data = copy.deepcopy(self.config.data)
        self._collect(data["ocr"])
        google_vision.set_api_key(_Cfg(data), self.g_key.GetValue())
        from .ocr import cloud
        cloud.set_key(_Cfg(data), "gemini_api_key", self.gm_key.GetValue())
        cloud.set_key(_Cfg(data), "sarvam_api_key", self.sv_key.GetValue())
        cloud.set_key(_Cfg(data), "claude_api_key", self.cl_key.GetValue())
        cloud.set_key(_Cfg(data), "azure_api_key", self.az_key.GetValue())
        return _Cfg(data)

    def on_ok(self, evt):
        self._collect(self.config["ocr"])
        google_vision.set_api_key(self.config, self.g_key.GetValue())
        from .ocr import cloud
        cloud.set_key(self.config, "gemini_api_key", self.gm_key.GetValue())
        cloud.set_key(self.config, "sarvam_api_key", self.sv_key.GetValue())
        cloud.set_key(self.config, "claude_api_key", self.cl_key.GetValue())
        cloud.set_key(self.config, "azure_api_key", self.az_key.GetValue())
        self.config["general"]["auto_ocr_empty_pages"] = self.auto.GetValue()
        self.config["general"]["clean_ocr_text"] = self.clean.GetValue()
        self.config.save()
        self.EndModal(wx.ID_OK)


class LanguagesDialog(wx.Dialog):
    """Tick the OCR languages to keep on this computer; unticked ones are removed.
    After OK: .add = models to download, .remove = language codes to delete."""

    def __init__(self, parent, exe, use_scripts: bool):
        super().__init__(parent, title="Manage OCR languages", size=(520, 560),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.use_scripts = use_scripts
        self.add: list[str] = []
        self.remove: list[str] = []
        self.installed = tesseract.installed_languages(exe)
        self.removable = tesseract.languages_in(tessdata_dir())
        self.codes = [c for c in tesseract.LANGUAGES if c not in ("auto", "osd")]
        labels = [tesseract.LANGUAGES[c] + (" - installed" if self._have(c) else "")
                  for c in self.codes]
        s = wx.BoxSizer(wx.VERTICAL)
        self.list = add_field(self, s, "&Languages on this computer (tick to download, untick "
                                       "to remove):",
                              lambda: wx.CheckListBox(self, choices=labels, size=(-1, 380)))
        self.list.SetCheckedItems([i for i, c in enumerate(self.codes) if self._have(c)])
        ctxmenu.forTicks(self.list)
        std_buttons(self, s)
        self.SetSizer(s)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.list.SetFocus()
        if self.codes:
            self.list.SetSelection(0)
        self.CentreOnParent()

    def _have(self, code: str) -> bool:
        return code in self.installed

    def on_ok(self, evt):
        checked = {self.codes[i] for i in self.list.GetCheckedItems()}
        want = [c for c in self.codes if c in checked]
        self.add = [m for m in tesseract.models_for(want, self.use_scripts)
                    if m not in self.installed]
        self.remove = [c for c in self.codes if c not in checked and c in self.removable]
        if self.remove:
            names = ", ".join(tesseract.LANGUAGES[c].split(" (")[0] for c in self.remove)
            if wx.MessageBox(f"Remove the language data for {names}?", "Manage OCR languages",
                             wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
        self.EndModal(wx.ID_OK)


class TrainingLinesDialog(wx.Dialog):
    """Correct what OCR read, one line at a time; every saved line teaches Tesseract.
    The line text is in a normal edit field, so a screen reader reads and edits it; the
    picture of the line is shown for sighted helpers."""

    def __init__(self, parent, lines, lang_name: str, save, announce):
        super().__init__(parent, title=f"OCR training - {lang_name}", size=(760, 330),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.lines, self.save, self.announce = lines, save, announce
        self.index, self.saved = 0, 0
        self.paths: dict = {}
        s = wx.BoxSizer(wx.VERTICAL)
        self.label = wx.StaticText(self, label="")
        s.Add(self.label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.text = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.text.SetFont(wx.Font(wx.FontInfo(16).FaceName("Nirmala UI")))
        s.Add(self.text, 0, wx.EXPAND | wx.ALL, 8)
        self.picture = wx.StaticBitmap(self, size=(720, 90))
        s.Add(self.picture, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, fn, ident in (("&Save and next", self.on_save, wx.ID_OK),
                                 ("S&kip line", self.on_skip, wx.ID_ANY),
                                 ("&Previous line", self.on_back, wx.ID_ANY),
                                 ("S&top correcting", lambda e: self.EndModal(wx.ID_CLOSE),
                                  wx.ID_CLOSE)):
            b = wx.Button(self, ident, label)
            b.Bind(wx.EVT_BUTTON, fn)
            row.Add(b, 0, wx.ALL, 4)
        s.Add(row, 0, wx.ALL, 4)
        self.SetSizer(s)
        self.SetEscapeId(wx.ID_CLOSE)
        self.text.Bind(wx.EVT_TEXT_ENTER, self.on_save)
        self._show()
        self.CentreOnParent()

    def _show(self):
        n = len(self.lines)
        image, text = self.lines[self.index]
        self.label.SetLabel(f"&Line {self.index + 1} of {n}. Correct the text, then press Enter:")
        self.text.SetValue(text)
        self.text.SetFocus()
        self.text.SetInsertionPointEnd()
        try:
            img = image.convert("RGB")
            img.thumbnail((720, 90))
            bmp = wx.Bitmap.FromBuffer(img.width, img.height, img.tobytes())
            self.picture.SetBitmap(bmp)
        except Exception:
            pass
        self.Layout()

    def _next(self, msg: str):
        if self.index + 1 >= len(self.lines):
            self.announce(f"{msg} That was the last line.")
            self.EndModal(wx.ID_CLOSE)
            return
        self.index += 1
        self._show()
        self.announce(f"{msg} Line {self.index + 1}.", False)

    def on_save(self, evt):
        text = self.text.GetValue().strip()
        if not text:
            wx.Bell()
            return
        old = self.paths.pop(self.index, None)          # saved before: replace it
        if old:
            for p in (old, old.with_name(old.stem + ".gt.txt")):
                p.unlink(missing_ok=True)
        else:
            self.saved += 1
        self.paths[self.index] = self.save(self.lines[self.index][0], text)
        self._next("Saved.")

    def on_skip(self, evt):
        self._next("Skipped.")

    def on_back(self, evt):
        if self.index > 0:
            self.index -= 1
            self._show()


def download_tesseract(parent) -> bool:
    """Download and install the Tesseract OCR engine (asks first). True when it is ready."""
    msg = (f"{APP_NAME} will download the Tesseract OCR engine (about 50 MB, 64-bit build by "
           "UB Mannheim, from GitHub) and install it in its own data folder.\n\nContinue?")
    if wx.MessageBox(msg, "Download Tesseract", wx.YES_NO | wx.ICON_QUESTION, parent) != wx.YES:
        return False
    try:
        done, path = run_with_progress(parent, "Download Tesseract", "Downloading Tesseract",
                                       lambda prog, cancel: tesseract.install_portable(prog, cancel),
                                       "&Stop download")
    except ocr_pkg.OcrCancelled:
        return False
    except Exception as exc:
        log.exception("Tesseract download failed")
        if wx.MessageBox(f"Download failed: {exc}\n\nOpen the download page in your browser?",
                         "Download Tesseract", wx.YES_NO | wx.ICON_ERROR, parent) == wx.YES:
            open_url(tesseract.INSTALLER_WIKI)
        return False
    if not done:
        wx.MessageBox(f"Tesseract was downloaded to\n{path}\nbut could not be installed. Run that "
                      "file, then press Find in OCR settings, Tesseract.", "Download Tesseract",
                      wx.ICON_WARNING, parent)
    return bool(done)


def _sample_image(text: str):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (900, 160), "white")
    try:
        font = ImageFont.truetype("arial.ttf", 56)
    except OSError:
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((30, 40), text, fill="black", font=font)
    return img


def engine_status_text(config) -> str:
    lines = []
    for key, cls in ocr_pkg.ENGINES.items():
        try:
            ok, msg = cls(config).check()
        except Exception as exc:
            ok, msg = False, str(exc)
        mark = "Ready" if ok else "Not ready"
        default = " (default)" if config["ocr"].get("engine") == key else ""
        lines.append(f"{cls.title}{default}: {mark}\n    {msg}")
    return "\n\n".join(lines)


def show_engine_status(parent, config):
    with wx.BusyCursor():
        text = engine_status_text(config)
    TextInfoDialog(parent, "OCR engine status", text).ShowModal()


# ----------------------------------------------------------------------
# web search configuration
# ----------------------------------------------------------------------
SEARCH_ENGINES = {
    "Google": "https://www.google.com/search?q={query}",
    "Bing": "https://www.bing.com/search?q={query}",
    "DuckDuckGo": "https://duckduckgo.com/?q={query}",
    "Wikipedia (English)": "https://en.wikipedia.org/w/index.php?search={query}",
    "Wikipedia (Kannada)": "https://kn.wikipedia.org/w/index.php?search={query}",
    "Wiktionary (dictionary)": "https://en.wiktionary.org/w/index.php?search={query}",
    "YouTube": "https://www.youtube.com/results?search_query={query}",
    "Custom": "",
}
DICTIONARY_URL = "https://en.wiktionary.org/w/index.php?search={query}"
TRANSLATE_URL = "https://translate.google.com/?sl=auto&tl={lang}&text={query}&op=translate"


class WebSearchDialog(wx.Dialog):
    def __init__(self, parent, config):
        super().__init__(parent, title="Search settings")
        self.config = config
        ws = config["web_search"]
        s = wx.BoxSizer(wx.VERTICAL)
        names = list(SEARCH_ENGINES)
        self.engine = add_field(self, s, "Search &engine:", lambda: wx.Choice(self, choices=names))
        self.engine.SetSelection(names.index(ws.get("engine")) if ws.get("engine") in names else 0)
        self.custom = add_field(self, s, "&Custom address ({query} is replaced by the text):",
                                lambda: wx.TextCtrl(self, value=ws.get("custom_template", ""),
                                                    size=(460, -1)))
        self.lang = add_field(self, s, "&Translate into language code (e.g. kn, en, hi):",
                              lambda: wx.TextCtrl(self, value=ws.get("translate_to", "en")))
        std_buttons(self, s)
        self.SetSizerAndFit(s)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.engine.SetFocus()
        self.CentreOnParent()

    def on_ok(self, evt):
        name = self.engine.GetStringSelection()
        custom = self.custom.GetValue().strip()
        if name == "Custom" and "{query}" not in custom:
            wx.MessageBox("The custom address must contain {query}.", "Web search",
                          wx.ICON_WARNING, self)
            return
        ws = self.config["web_search"]
        ws["engine"], ws["custom_template"] = name, custom
        ws["translate_to"] = self.lang.GetValue().strip() or "en"
        self.config.save()
        self.EndModal(wx.ID_OK)


def search_url(config, query: str, kind: str = "search") -> str:
    from urllib.parse import quote_plus
    q = quote_plus(query.strip()[:500])
    ws = config["web_search"]
    if kind == "define":
        return DICTIONARY_URL.format(query=q)
    if kind == "translate":
        return TRANSLATE_URL.format(query=q, lang=quote_plus(ws.get("translate_to", "en")))
    tpl = SEARCH_ENGINES.get(ws.get("engine", "Google")) or ws.get("custom_template") or \
        SEARCH_ENGINES["Google"]
    return tpl.replace("{query}", q)


# ----------------------------------------------------------------------
# preferences
# ----------------------------------------------------------------------
def importers_enabled(config) -> list[str]:
    from . import importers
    return importers.enabled_groups(config)


class PreferencesDialog(wx.Dialog):
    def __init__(self, parent, config, voices: list[str]):
        super().__init__(parent, title="Preferences", size=(600, 560),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config = config
        s = wx.BoxSizer(wx.VERTICAL)
        nb = wx.Notebook(self)
        g, v, sp, ex = (config["general"], config["view"], config["speech"], config["export"])

        # general
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        from . import i18n
        self._ui_langs = list(i18n.LANGUAGES)
        self.ui_lang = add_field(p, ps, "Interface &language (after a restart):", lambda: wx.Choice(
            p, choices=[i18n.LANGUAGES[k] for k in self._ui_langs]), False)
        cur = g.get("ui_language", "en")
        self.ui_lang.SetSelection(self._ui_langs.index(cur) if cur in self._ui_langs else 0)
        self.restore = self._check(p, ps, "&Reopen documents at the last read page", g["restore_position"])
        self.keep_lines = self._check(p, ps, "Keep the line &breaks of the document (show its "
                                      "lines one below the other)", g.get("keep_line_breaks", True))
        self.tables = self._check(p, ps, "Detect &tables in PDF pages (slower)", g["detect_pdf_tables"])
        self.announce = self._check(p, ps, "&Announce page changes", v["announce_page_changes"])
        self.arrow_turn = self._check(p, ps, "Arrow &keys turn pages at the end of a page",
                                      g.get("arrow_page_turn", True))
        self.wheel_turn = self._check(p, ps, "Mouse &wheel continues to the next page",
                                      v.get("wheel_turns_pages", True))
        self.page_chars = add_field(p, ps, "&Page size for Word, RTF and text files (characters):",
                                    lambda: wx.SpinCtrl(p, min=500, max=100000,
                                                        initial=int(g["page_chars"])), False)
        self.recent = add_field(p, ps, "Number of recent &documents:", lambda: wx.SpinCtrl(
            p, min=1, max=9, initial=int(g["recent_max"])), False)
        self.updates = self._check(p, ps, "Check for &updates when Sharada Reader starts (once a day)",
                                   g.get("check_updates", False))
        if is_packaged():
            self.updates.Disable()          # the Microsoft Store updates the Store package
        p.SetSizer(ps)
        nb.AddPage(p, "General")

        # view
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        faces = sorted(wx.FontEnumerator.GetFacenames())
        self.face = add_field(p, ps, "&Font:", lambda: wx.Choice(p, choices=faces))
        if v["font_face"] in faces:
            self.face.SetStringSelection(v["font_face"])
        self.size = add_field(p, ps, "Font &size (points):", lambda: wx.SpinCtrl(
            p, min=8, max=72, initial=int(v["font_size"])), False)
        self._themes = list(THEMES)
        self.theme = add_field(p, ps, "Colour &theme:", lambda: wx.Choice(
            p, choices=[THEMES[k][0] for k in self._themes]))
        self.theme.SetSelection(self._themes.index(v["theme"]) if v["theme"] in self._themes else 0)
        self.wrap = self._check(p, ps, "&Wrap long lines", v["word_wrap"])
        p.SetSizer(ps)
        nb.AddPage(p, "View")

        # speech
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self.use_sr = self._check(p, ps, "Send announcements to my &screen reader (NVDA, JAWS)",
                                  sp["use_screen_reader"])
        self.self_voice = self._check(p, ps, "Speak announcements with the &built-in voice",
                                      sp["self_voicing"])
        self._voices = [""] + list(voices)              # "": automatic
        if sp.get("voice") and sp["voice"] not in voices:
            self._voices.append(sp["voice"])            # not installed now; the choice is kept
        self.voice = add_field(p, ps, "&Voice:", lambda: wx.Choice(p, choices=[
            "Automatic (a voice for the language of the page)"] + self._voices[1:]))
        self.voice.SetSelection(self._voices.index(sp.get("voice") or ""))
        self.rate = add_field(p, ps, "Speech &rate (-10 to 10):", lambda: wx.Slider(
            p, value=int(sp["rate"]), minValue=-10, maxValue=10, style=wx.SL_LABELS))
        self.volume = add_field(p, ps, "Vo&lume:", lambda: wx.Slider(
            p, value=int(sp["volume"]), minValue=0, maxValue=100, style=wx.SL_LABELS))
        self.highlight = self._check(p, ps, "&Highlight the sentence being read aloud",
                                     sp["highlight_reading"])
        p.SetSizer(ps)
        nb.AddPage(p, "Speech")

        # export
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self.breaks = self._check(p, ps, "Keep &page breaks when saving", ex["include_page_breaks"])
        self.docx_font = add_field(p, ps, "Document &font for Word, RTF and HTML:",
                                   lambda: wx.TextCtrl(p, value=ex["docx_font"]))
        self.docx_size = add_field(p, ps, "Document font si&ze:", lambda: wx.SpinCtrl(
            p, min=6, max=72, initial=int(ex["docx_font_size"])), False)
        self.cs_font = add_field(p, ps, "Font for &Indian scripts (Word):",
                                 lambda: wx.TextCtrl(p, value=ex["complex_script_font"]))
        self.html_lang = add_field(p, ps, "Document &language for HTML and Word (auto, en, kn, sa...):",
                                   lambda: wx.TextCtrl(p, value=ex["html_lang"]))
        self.width = add_field(p, ps, "Plain text line &width (0 = do not wrap):",
                               lambda: wx.SpinCtrl(p, min=0, max=500,
                                                   initial=int(ex["text_line_width"])), False)
        self._encodings = ["utf-8", "utf-8-sig", "utf-16", "cp1252"]
        self.enc = add_field(p, ps, "Plain text &encoding:", lambda: wx.Choice(
            p, choices=["UTF-8", "UTF-8 with BOM", "UTF-16", "Windows-1252"]), False)
        self.enc.SetSelection(self._encodings.index(ex["text_encoding"])
                              if ex["text_encoding"] in self._encodings else 0)
        p.SetSizer(ps)
        nb.AddPage(p, "Saving")

        # images
        im = config["images"]
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self.img_auto = self._check(p, ps, "&Recognise the text when an image is opened",
                                    im.get("auto_ocr", True))
        self._img_engines = ["default"] + list(ocr_pkg.ENGINE_TITLES)
        self.img_engine = add_field(p, ps, "OCR &engine for images:", lambda: wx.Choice(
            p, choices=["Same as the OCR menu"] +
            [ocr_pkg.ENGINE_TITLES[k] for k in self._img_engines[1:]]))
        e = im.get("engine", "default")
        self.img_engine.SetSelection(self._img_engines.index(e) if e in self._img_engines else 0)
        self._img_kinds = ["auto", "document", "photo"]
        self.img_kind = add_field(p, ps, "&Kind of images:", lambda: wx.Choice(p, choices=[
            "Automatic", "Documents and scanned pages", "Photos and screenshots"]))
        k = im.get("kind", "auto")
        self.img_kind.SetSelection(self._img_kinds.index(k) if k in self._img_kinds else 0)
        self.img_enlarge = self._check(p, ps, "E&nlarge small images (screenshots) before OCR",
                                       im.get("enlarge", True))
        self.img_exif = self._check(p, ps, "Turn photos the way the &camera was held",
                                    im.get("exif_rotate", True))
        self.img_rotate = self._check(p, ps, "Turn &sideways or upside-down images",
                                      im.get("detect_rotation", True))
        # File, Scan with camera
        # (id, name, shown label); the list of connected cameras fills in the background
        self._cameras = [("", "", "")]
        saved_id, saved_name = im.get("camera_id", ""), im.get("camera_name", "")
        if saved_id:
            self._cameras.append((saved_id, saved_name or saved_id, saved_name or saved_id))
        self.camera = add_field(p, ps, "Ca&mera for scanning pages:", lambda: wx.Choice(p, choices=[
            "Automatic (the back camera, or the first one)"] + [s for _, _, s in self._cameras[1:]]))
        self.camera.SetSelection(1 if saved_id else 0)
        self._turns = ["auto", "0", "180", "90", "270"]
        self.camera_turn = add_field(p, ps, "&Turn camera photos:", lambda: wx.Choice(p, choices=[
            "Automatic (found with the first photo of each camera)", "Do not turn",
            "Upside down", "A quarter to the right", "A quarter to the left"]))
        t = str(im.get("camera_turn", "auto"))
        self.camera_turn.SetSelection(self._turns.index(t) if t in self._turns else 0)
        self.camera_delay = add_field(p, ps, "&Wait before each photo (seconds):", lambda: wx.SpinCtrl(
            p, min=0, max=10, initial=int(im.get("camera_delay", 2))), False)
        from . import camera as camera_mod
        self.camera_folder = add_field(p, ps, "Keep camera scans in this &folder:", lambda: wx.TextCtrl(
            p, value=str(camera_mod.scans_folder(config))))
        b = wx.Button(p, label="C&hoose folder...")
        b.Bind(wx.EVT_BUTTON, self.on_camera_folder)
        ps.Add(b, 0, wx.ALL, 6)
        p.SetSizer(ps)
        nb.AddPage(p, "Images")
        threading.Thread(target=self._list_cameras, daemon=True).start()

        # file types
        from . import associations, importers
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._groups = [k for k, _, _ in importers.FILE_GROUPS]
        self.types = add_field(p, ps, "&Open these file types in Sharada Reader:",
                               lambda: wx.CheckListBox(p, choices=[
                                   label for _, label, _ in importers.FILE_GROUPS]))
        on = importers.enabled_groups(config)
        for i, k in enumerate(self._groups):
            self.types.Check(i, k in on)
        ps.Add(wx.StaticText(p, label=(
            "Other file types are not opened: not from the Open dialog, recent documents, "
            "drag and drop or Windows. Sharada Reader appears in the Windows \"Open with\" "
            "menu only for the chosen types.")), 0, wx.ALL | wx.EXPAND, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        b = wx.Button(p, label="&All types")

        def all_types(e=None):
            for i in range(len(self._groups)):
                self.types.Check(i, True)
        b.Bind(wx.EVT_BUTTON, all_types)
        ctxmenu.forTicks(self.types, [("&All types", all_types)])
        row.Add(b, 0, wx.RIGHT, 6)
        b = wx.Button(p, label="Windows &default apps...")
        b.SetToolTip("Choose the program that opens a file type when it is double-clicked")
        b.Bind(wx.EVT_BUTTON, lambda e: associations.open_default_apps())
        row.Add(b, 0)
        ps.Add(row, 0, wx.ALL, 6)
        p.SetSizer(ps)
        nb.AddPage(p, "File types")

        s.Add(nb, 1, wx.EXPAND | wx.ALL, 6)
        std_buttons(self, s)
        self.SetSizer(s)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.CentreOnParent()

    @staticmethod
    def _check(parent, sizer, label, value):
        cb = wx.CheckBox(parent, label=label)
        cb.SetValue(bool(value))
        sizer.Add(cb, 0, wx.ALL, 6)
        return cb

    def _list_cameras(self):
        from . import camera as camera_mod
        try:
            cams = camera_mod.list_cameras()
        except camera_mod.CameraError:
            cams = []
        wx.CallAfter(self._cameras_listed, cams)

    def _cameras_listed(self, cams):
        """The connected cameras; a chosen camera that is not connected now stays in the list."""
        if not self or not self.camera:
            return
        current = self._cameras[self.camera.GetSelection()][0] if self.camera.GetSelection() >= 0 else ""
        items = [("", "", "")] + [(c.id, c.label, c.label) for c in cams]
        if current and current not in [i for i, _, _ in items]:
            name = next((n for i, n, _ in self._cameras if i == current), current)
            items.append((current, name, tr("{name} (not connected)").format(name=name)))
        self._cameras = items
        self.camera.Set([tr("Automatic (the back camera, or the first one)")] + [s for _, _, s in items[1:]])
        self.camera.SetSelection(next((k for k, (i, _, _) in enumerate(items) if i == current), 0))

    def on_camera_folder(self, evt):
        with wx.DirDialog(self, "Keep camera scans in this folder", self.camera_folder.GetValue()) as d:
            if d.ShowModal() == wx.ID_OK:
                self.camera_folder.SetValue(d.GetPath())

    def on_ok(self, evt):
        g, v, sp, ex = (self.config["general"], self.config["view"], self.config["speech"],
                        self.config["export"])
        g["restore_position"] = self.restore.GetValue()
        lang = self._ui_langs[max(0, self.ui_lang.GetSelection())]
        if lang != g.get("ui_language", "en"):
            g["ui_language"] = lang
            wx.MessageBox("The new interface language is used after Sharada Reader is "
                          "restarted.", "Preferences", wx.ICON_INFORMATION, self)
        types = [k for i, k in enumerate(self._groups) if self.types.IsChecked(i)]
        if not types:
            wx.MessageBox("Choose at least one file type for Sharada Reader to open.",
                          "Preferences", wx.ICON_WARNING, self)
            return
        if types != importers_enabled(self.config):
            g["file_types"] = [] if len(types) == len(self._groups) else types
            from . import associations
            associations.sync(types)
        g["keep_line_breaks"] = self.keep_lines.GetValue()
        g["detect_pdf_tables"] = self.tables.GetValue()
        g["page_chars"] = self.page_chars.GetValue()
        g["recent_max"] = self.recent.GetValue()
        g["check_updates"] = self.updates.GetValue()
        v["announce_page_changes"] = self.announce.GetValue()
        g["arrow_page_turn"] = self.arrow_turn.GetValue()
        v["wheel_turns_pages"] = self.wheel_turn.GetValue()
        if self.face.GetSelection() != wx.NOT_FOUND:
            v["font_face"] = self.face.GetStringSelection()
        v["font_size"] = self.size.GetValue()
        v["theme"] = self._themes[self.theme.GetSelection()]
        v["word_wrap"] = self.wrap.GetValue()
        sp["use_screen_reader"] = self.use_sr.GetValue()
        sp["self_voicing"] = self.self_voice.GetValue()
        sp["voice"] = self._voices[max(0, self.voice.GetSelection())]
        sp["rate"], sp["volume"] = self.rate.GetValue(), self.volume.GetValue()
        sp["highlight_reading"] = self.highlight.GetValue()
        ex["include_page_breaks"] = self.breaks.GetValue()
        ex["docx_font"] = self.docx_font.GetValue().strip() or "Calibri"
        ex["docx_font_size"] = self.docx_size.GetValue()
        ex["complex_script_font"] = self.cs_font.GetValue().strip() or "Nirmala UI"
        ex["html_lang"] = self.html_lang.GetValue().strip() or "auto"
        ex["text_line_width"] = self.width.GetValue()
        ex["text_encoding"] = self._encodings[self.enc.GetSelection()]
        im = self.config["images"]
        im["auto_ocr"] = self.img_auto.GetValue()
        im["engine"] = self._img_engines[self.img_engine.GetSelection()]
        im["kind"] = self._img_kinds[self.img_kind.GetSelection()]
        im["enlarge"] = self.img_enlarge.GetValue()
        im["exif_rotate"] = self.img_exif.GetValue()
        im["detect_rotation"] = self.img_rotate.GetValue()
        cam_id, cam_name, _shown = self._cameras[max(0, self.camera.GetSelection())]
        im["camera_id"] = cam_id
        im["camera_name"] = cam_name if cam_id else ""
        im["camera_delay"] = self.camera_delay.GetValue()
        turn = self._turns[max(0, self.camera_turn.GetSelection())]
        if turn == "auto" and im.get("camera_turn", "auto") != "auto":
            im["camera_turns"] = {}                 # back to Automatic: find the turn again
        im["camera_turn"] = turn
        from . import camera as camera_mod
        folder = self.camera_folder.GetValue().strip()
        im["camera_folder"] = "" if not folder or folder == str(camera_mod.scans_folder(None)) else folder
        self.config.save()
        self.EndModal(wx.ID_OK)


# ----------------------------------------------------------------------
# audio and DAISY book options
# ----------------------------------------------------------------------
class SpeechFileDialog(wx.Dialog):
    """Save text to audio, and Save as DAISY book: a dialog with tabs.
    Save text to audio: 1. "Text and splitting" (what is read: the whole document, this page, some
    pages or the selected text; how it is split into files: headings, pages, every few pages or
    paragraphs, minutes, megabytes or a marker text; pauses), 2. "Voice" (synthesizer, voice,
    variant, rate, pitch, volume, a sample to listen to), 3. "Files" (format, folder, book name,
    the file name pattern with a preview, numbering, playlist, MP3 tags).
    DAISY book: 1. "Book" (title, author, publisher, language, ISBN, sections, page numbers,
    folder, ZIP), 2. "Voice", 3. "Audio" (format, pauses).
    After OK: the choices are kept in config["audio_export"]; .options() is what audiobook needs."""

    def __init__(self, parent, config, daisy: bool, page_number: int = 0, pages=None, labels=None,
                 selection: str = "", book: str = "", folder: str = "", title: str = "", lang: str = ""):
        super().__init__(parent, title="DAISY book" if daisy else "Save text to audio",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        from . import audiobook as ab
        self.ab = ab
        self.config = config
        self.daisy = daisy
        self.pages = pages if pages is not None else []
        self.labels = list(labels or [str(i + 1) for i in range(len(self.pages))])
        self.page_index = max(0, page_number - 1)
        self.selection = selection or ""
        a, sp = config["audio_export"], config["speech"]
        self.voices_of = dict(a.get("voices") or {})
        self.voices_of.setdefault("sapi", sp.get("voice", ""))
        self._voice_ids: list[str] = []
        self._variant_ids: list[str] = [""]
        self._ready = False
        s = wx.BoxSizer(wx.VERTICAL)
        nb = self.notebook = wx.Notebook(self)
        if daisy:
            self._book_tab(nb, a, title, folder, book, lang)
        else:
            self._text_tab(nb, a, page_number)
        self._voice_tab(nb, a, sp)
        if daisy:
            self._audio_tab(nb, a)
        else:
            self._files_tab(nb, a, folder, book)
        s.Add(nb, 1, wx.EXPAND | wx.ALL, 6)
        std_buttons(self, s)
        self.SetSizer(s)
        self.SetMinSize((620, -1))
        self.Fit()
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self._fill_voices()
        self._ready = True
        self._update()
        self.CentreOnParent()
        self.first.SetFocus()

    # ---------------------------------------------------------------- tabs
    def _spin(self, parent, sizer, label, value, lo, hi):
        return add_field(parent, sizer, label, lambda: wx.SpinCtrl(
            parent, min=lo, max=hi, initial=max(lo, min(hi, int(value or lo)))), False)

    def _seconds(self, parent, sizer, label, value):
        ctrl = add_field(parent, sizer, label, lambda: wx.SpinCtrlDouble(
            parent, min=0.0, max=5.0, inc=0.05, initial=float(value)), False)
        ctrl.SetDigits(2)
        return ctrl

    def _check(self, parent, sizer, label, value):
        c = wx.CheckBox(parent, label=label)
        c.SetValue(bool(value))
        sizer.Add(c, 0, wx.ALL, 6)
        return c

    def _folder_row(self, parent, sizer, value):
        self.folder = add_field(parent, sizer, "Save in &folder:", lambda: wx.TextCtrl(parent, value=value))
        browse = wx.Button(parent, label="B&rowse...")
        sizer.Add(browse, 0, wx.LEFT | wx.BOTTOM, 6)
        browse.Bind(wx.EVT_BUTTON, self._browse)

    def _text_tab(self, nb, a, page_number):
        ab = self.ab
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        n = len(self.pages)
        self.scope = wx.RadioBox(p, label="Read into audio", choices=[
            "The &whole document", f"Only this &page ({page_number})" if page_number else "Only this &page",
            "Pa&ges from and to", "The selected te&xt"], majorDimension=1)
        self.scope.EnableItem(3, bool(self.selection.strip()))
        self.scope.EnableItem(1, n > 0)
        self.scope.EnableItem(2, n > 1)
        scopes = ab.AUDIO_SCOPES
        want = a.get("scope", "all")
        if want == "selection" and not self.selection.strip():
            want = "all"
        self.scope.SetSelection(scopes.index(want) if want in scopes and self.scope.IsItemEnabled(
            scopes.index(want)) else 0)
        ps.Add(self.scope, 0, wx.EXPAND | wx.ALL, 6)
        self.first = self.scope
        row = wx.BoxSizer(wx.HORIZONTAL)
        col1, col2 = wx.BoxSizer(wx.VERTICAL), wx.BoxSizer(wx.VERTICAL)
        self.from_page = self._spin(p, col1, "Fro&m page:", 1, 1, max(1, n))
        self.to_page = self._spin(p, col2, "T&o page:", max(1, n), 1, max(1, n))
        row.Add(col1)
        row.Add(col2)
        ps.Add(row)
        self._splits = list(ab.AUDIO_SPLITS)
        self.split = add_field(p, ps, "&Split into files:", lambda: wx.Choice(
            p, choices=[ab.AUDIO_SPLITS[k] for k in self._splits]))
        self._select(self.split, self._splits, a.get("audio_split", "whole"))
        grid = wx.FlexGridSizer(0, 3, 0, 12)
        cells = [wx.BoxSizer(wx.VERTICAL) for _ in range(6)]
        self.level = self._spin(p, cells[0], "Heading &level (1 to 6):", a.get("split_level", 3), 1, 6)
        self.every_pages = self._spin(p, cells[1], "Pages in a f&ile:", a.get("every_pages", 10), 1, 9999)
        self.every_paras = self._spin(p, cells[2], "P&aragraphs in a file:", a.get("every_paragraphs", 50), 1, 99999)
        self.minutes = self._spin(p, cells[3], "Min&utes in a file:", a.get("minutes", 30), 1, 1440)
        self.size_mb = self._spin(p, cells[4], "Megab&ytes in a file:", a.get("size_mb", 50), 1, 4000)
        self.marker = add_field(p, cells[5], "A file starts at a paragraph that starts &with:",
                                lambda: wx.TextCtrl(p, value=a.get("marker", "")))
        for c in cells:
            grid.Add(c)
        ps.Add(grid)
        row = wx.BoxSizer(wx.HORIZONTAL)
        col1, col2 = wx.BoxSizer(wx.VERTICAL), wx.BoxSizer(wx.VERTICAL)
        self.pause = self._seconds(p, col1, "Pause after a paragrap&h (seconds):", a.get("pause", 0.35))
        self.heading_pause = self._seconds(p, col2, "Pause after a h&eading (seconds):",
                                           a.get("heading_pause", 0.8))
        row.Add(col1)
        row.Add(col2)
        ps.Add(row)
        self.say_pages = self._check(p, ps, "Sa&y the page number where every page starts",
                                     a.get("say_pages", False))
        p.SetSizer(ps)
        nb.AddPage(p, "Text and splitting")
        for c in (self.from_page, self.to_page, self.level, self.every_pages, self.every_paras,
                  self.minutes, self.size_mb):
            c.Bind(wx.EVT_SPINCTRL, lambda e: self._update())
            c.Bind(wx.EVT_TEXT, lambda e: self._update())
        self.scope.Bind(wx.EVT_RADIOBOX, lambda e: self._update())
        self.split.Bind(wx.EVT_CHOICE, lambda e: self._update())
        self.marker.Bind(wx.EVT_TEXT, lambda e: self._update())
        self.say_pages.Bind(wx.EVT_CHECKBOX, lambda e: self._update())

    def _book_tab(self, nb, a, title, folder, book, lang):
        ab = self.ab
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self.title = add_field(p, ps, "&Title:", lambda: wx.TextCtrl(p, value=title))
        self.first = self.title
        self.author = add_field(p, ps, "&Author:", lambda: wx.TextCtrl(p, value=a.get("author", "")))
        self.publisher = add_field(p, ps, "&Publisher:", lambda: wx.TextCtrl(
            p, value=a.get("daisy_publisher", "")))
        self._langs = [""] + list(ab.DAISY_LANGUAGES)
        found = ab.DAISY_LANGUAGES.get(lang.split("-")[0], lang) if lang else ""
        self.lang = add_field(p, ps, "&Language of the book:", lambda: wx.Choice(p, choices=[
            tr("Found from the text") + (f" ({found})" if found else "")] +
            [f"{name} ({k})" for k, name in ab.DAISY_LANGUAGES.items()]))
        self.lang.SetSelection(0)
        self._lang_auto = lang
        self.identifier = add_field(p, ps, "&ISBN or other identifier (empty: one is made up):",
                                    lambda: wx.TextCtrl(p))
        self._splits = list(ab.SPLITS)
        self.split = add_field(p, ps, "&Split the book into sections:", lambda: wx.Choice(
            p, choices=[ab.SPLITS[k] for k in self._splits]))
        split = a.get("daisy_split", "headings")
        self._select(self.split, self._splits, "headings" if split == "all_headings" else split)
        self.level = self._spin(p, ps, "Heading &level (1 to 6):",
                                6 if split == "all_headings" else a.get("daisy_level", 3), 1, 6)
        self.page_numbers = self._check(p, ps, "Include the print page &numbers (go to page in a player)",
                                        a.get("daisy_pages", True))
        self._folder_row(p, ps, folder)
        self.book_folder = add_field(p, ps, "Name of the book's f&older:", lambda: wx.TextCtrl(
            p, value=book))
        self.zip = self._check(p, ps, "Also make a &ZIP file of the book", a.get("daisy_zip", False))
        p.SetSizer(ps)
        nb.AddPage(p, "Book")
        self.split.Bind(wx.EVT_CHOICE, lambda e: self._update())

    def _voice_tab(self, nb, a, sp):
        ab = self.ab
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._synths = ab.available_synths(a) or ["sapi"]
        self.synth = add_field(p, ps, "S&ynthesizer:", lambda: wx.Choice(
            p, choices=[self._synth_title(k) for k in self._synths]))
        self._select(self.synth, self._synths, a.get("synth", "sapi"), "sapi")
        # the button comes right after the list: one Tab from a service without a key
        self.configure = wx.Button(p, label="Configure API &key...")
        ps.Add(self.configure, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        self.configure.Bind(wx.EVT_BUTTON, self._configure)
        self.about = add_field(p, ps, "A&bout this synthesizer:", lambda: wx.TextCtrl(
            p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 70)))
        self.voice = add_field(p, ps, "&Voice:", lambda: wx.Choice(p, choices=[]))
        self.variant = add_field(p, ps, "Voice varia&nt (eSpeak NG):", lambda: wx.Choice(p, choices=[]))
        rate = a.get("rate")
        self.rate = add_field(p, ps, "Speech &rate (-10 to 10):", lambda: wx.Slider(
            p, value=int(sp.get("rate", 0) if rate is None else rate), minValue=-10, maxValue=10,
            style=wx.SL_LABELS))
        self.pitch = add_field(p, ps, "&Pitch (-10 to 10):", lambda: wx.Slider(
            p, value=max(-10, min(10, int(a.get("pitch") or 0))), minValue=-10, maxValue=10,
            style=wx.SL_LABELS))
        volume = a.get("volume")
        self.volume = add_field(p, ps, "Vo&lume:", lambda: wx.Slider(
            p, value=int(sp.get("volume", 100) if volume is None else volume), minValue=0,
            maxValue=100, style=wx.SL_LABELS))
        self.sample = wx.Button(p, label="Listen to a sa&mple")
        ps.Add(self.sample, 0, wx.ALL, 6)
        p.SetSizer(ps)
        nb.AddPage(p, "Voice")
        self.synth.Bind(wx.EVT_CHOICE, lambda e: self._fill_voices())
        self.voice.Bind(wx.EVT_CHOICE, lambda e: self._keep_voice())
        self.rate.Bind(wx.EVT_SLIDER, lambda e: self._update())
        self.sample.Bind(wx.EVT_BUTTON, self._listen)

    def _synth_title(self, key: str) -> str:
        """The name in the Synthesizer list. A service that is not ready says so in its own name, so
        every screen reader reads it as soon as the focus or an arrow key comes to it."""
        from . import online_tts
        missing = online_tts.missing_setup(self.config, key)
        return tr(self.ab.SYNTHS[key]) + (f", {tr(missing)}" if missing else "")

    def _provider(self):
        from . import online_tts
        return online_tts.PROVIDERS.get(self._synth_key())

    def _show_synth(self):
        """What the chosen synthesizer is; the Configure button for the online services."""
        p = self._provider()
        self.about.ChangeValue(tr(p.info) if p else tr(
            "This synthesizer works on this computer; no text is sent anywhere."))
        self.configure.Enable(bool(p))

    def _configure(self, evt=None) -> bool:
        """The window with the API key (and region, model) of the chosen service. What is set up there
        is saved at once, also when this dialog is cancelled later. True when the service is ready."""
        from . import online_tts
        p = self._provider()
        if not p:
            return False
        with VoiceServiceDialog(self, self.config, p.key) as d:
            done = d.ShowModal() == wx.ID_OK
        for i, k in enumerate(self._synths):            # one key can serve two (Gemini OCR and voices)
            title = self._synth_title(k)
            if self.synth.GetString(i) != title:
                chosen = self.synth.GetSelection()
                self.synth.SetString(i, title)
                self.synth.SetSelection(chosen)
        ready = not online_tts.missing_setup(self.config, p.key)
        if done:
            self._fill_voices()
        (self.voice if done and ready else self.configure).SetFocus()
        return ready

    def _ask_configure(self) -> bool:
        """The chosen service has no key (or no region) yet: offers to add it now. True when it is
        ready."""
        from . import online_tts
        p = self._provider()
        missing = tr(online_tts.missing_setup(self.config, p.key))
        self._show_page_of(self.configure)
        if wx.MessageBox(tr("{service}: {missing}. Configure it now?").format(
                service=p.service, missing=missing), APP_NAME, wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            self.configure.SetFocus()
            return False
        return self._configure()

    def _format_fields(self, p, ps, a):
        ab = self.ab
        self._formats = list(ab.AUDIO_FORMATS)
        self.format = add_field(p, ps, "Audio forma&t:", lambda: wx.Choice(
            p, choices=[ab.AUDIO_FORMATS[k] for k in self._formats]))
        self._select(self.format, self._formats, a.get("format", "mp3"))
        self._bitrates = list(ab.MP3_BITRATES)
        self.bitrate = add_field(p, ps, "MP3 &bit rate:", lambda: wx.Choice(
            p, choices=[f"{k} kbit/s" for k in self._bitrates]), False)
        self._select(self.bitrate, self._bitrates, int(a.get("bitrate", 64)))
        self.format.Bind(wx.EVT_CHOICE, lambda e: self._update())
        self.bitrate.Bind(wx.EVT_CHOICE, lambda e: self._update())

    def _audio_tab(self, nb, a):
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._format_fields(p, ps, a)
        self.pause = self._seconds(p, ps, "Pause after a paragrap&h (seconds):", a.get("pause", 0.35))
        self.heading_pause = self._seconds(p, ps, "Pause after a h&eading (seconds):",
                                           a.get("heading_pause", 0.8))
        p.SetSizer(ps)
        nb.AddPage(p, "Audio")

    def _files_tab(self, nb, a, folder, book):
        ab = self.ab
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._format_fields(p, ps, a)
        last = a.get("folder") or ""
        self._folder_row(p, ps, last if last and os.path.isdir(last) else folder)
        self.book = add_field(p, ps, "Boo&k name (used in the file names):", lambda: wx.TextCtrl(
            p, value=book))
        self.own_folder = self._check(p, ps, "Put the files in a new fol&der named after the book "
                                      "(when there is more than one)", a.get("own_folder", True))
        patterns = list(ab.NAME_PATTERNS)
        self.pattern = add_field(p, ps, "File &names (choose or type a pattern):", lambda: wx.ComboBox(
            p, value=a.get("pattern") or patterns[0], choices=patterns, style=wx.CB_DROPDOWN))
        help_text = tr("A pattern can use:") + " " + "; ".join(f"{k} {tr(v)}" for k, v in ab.NAME_TOKENS) + "."
        # a label before it: screen readers take the name of a field from there
        add_field(p, ps, "What a pattern can use:", lambda: wx.TextCtrl(
            p, value=help_text, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 40)))
        row = wx.BoxSizer(wx.HORIZONTAL)
        col1, col2 = wx.BoxSizer(wx.VERTICAL), wx.BoxSizer(wx.VERTICAL)
        self._digits = [0, 1, 2, 3, 4]
        self.digits = add_field(p, col1, "Di&gits of the number:", lambda: wx.Choice(p, choices=[
            tr("Automatic"), "1 (1)", "2 (01)", "3 (001)", "4 (0001)"]), False)
        self._select(self.digits, self._digits, int(a.get("digits") or 0))
        self.start = self._spin(p, col2, "F&irst number:", a.get("start", 1), 0, 9999)
        row.Add(col1)
        row.Add(col2)
        ps.Add(row)
        self._exists = list(ab.EXISTS)
        self.exists = add_field(p, ps, "When a file of that name already e&xists:", lambda: wx.Choice(
            p, choices=[ab.EXISTS[k] for k in self._exists]))
        self._select(self.exists, self._exists, a.get("exists", "number"))
        self.playlist = self._check(p, ps, "Make a &playlist of the files (M3U8)", a.get("playlist", True))
        self.tags = self._check(p, ps, "Write MP3 ta&gs (title, book, author, track number)", a.get("tags", True))
        self.author = add_field(p, ps, "&Author (for the MP3 tags):", lambda: wx.TextCtrl(
            p, value=a.get("author", "")))
        self.preview = add_field(p, ps, "The files that will be made:", lambda: wx.TextCtrl(
            p, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP, size=(-1, 110)))
        self.preview.SetName(tr("The files that will be made"))
        p.SetSizer(ps)
        nb.AddPage(p, "Files")
        for c in (self.book, self.pattern):
            c.Bind(wx.EVT_TEXT, lambda e: self._update())
        self.pattern.Bind(wx.EVT_COMBOBOX, lambda e: self._update())
        self.digits.Bind(wx.EVT_CHOICE, lambda e: self._update())
        self.start.Bind(wx.EVT_SPINCTRL, lambda e: self._update())
        self.start.Bind(wx.EVT_TEXT, lambda e: self._update())
        self.own_folder.Bind(wx.EVT_CHECKBOX, lambda e: self._update())

    # ---------------------------------------------------------------- behaviour
    @staticmethod
    def _select(choice, keys, value, other=None):
        value = value if value in keys else other
        choice.SetSelection(keys.index(value) if value in keys else 0)

    def _synth_key(self) -> str:
        return self._synths[max(0, self.synth.GetSelection())]

    def _fill_voices(self):
        """The voices of the chosen synthesizer (OneCore voices are asked from Windows: a second)."""
        from . import online_tts
        self._show_synth()
        key = self._synth_key()
        cfg = self.config["audio_export"]
        want = self.voices_of.get(key, "")
        if online_tts.is_online(key):
            voices = online_tts.known_voices(key)
            if want and not any(v.id == want for v in voices):      # chosen before; not loaded yet
                voices.insert(0, online_tts.OnlineVoice(want, tr("The chosen voice") + f" ({want})"))
            variants = []
        else:
            with wx.BusyCursor():
                voices = self.ab.list_voices(key, cfg)
                variants = []
                if key == "espeak":
                    exe = self.ab.espeak_exe(cfg.get("espeak_path", ""))
                    variants = self.ab.espeak_variants(str(exe)) if exe else []
        auto = (tr("Automatic (the first voice of the account)") if key == "elevenlabs" else
                tr("Automatic (a voice for the language of each paragraph)"))
        self._voice_ids = [""] + [v.id for v in voices]
        self.voice.Set([auto] + [v.name for v in voices])
        self.voice.SetSelection(self._voice_ids.index(want) if want in self._voice_ids else 0)
        self._variant_ids = [""] + [v.id for v in variants]
        self.variant.Set([tr("None (the voice as it is)")] + [v.name for v in variants])
        want = cfg.get("variant", "")
        self.variant.SetSelection(self._variant_ids.index(want) if want in self._variant_ids else 0)
        self.variant.Enable(len(self._variant_ids) > 1)

    def _keep_voice(self):
        i = self.voice.GetSelection()
        if 0 <= i < len(self._voice_ids):
            self.voices_of[self._synth_key()] = self._voice_ids[i]

    def _fmt(self) -> str:
        return self._formats[max(0, self.format.GetSelection())]

    def _split_key(self) -> str:
        return self._splits[max(0, self.split.GetSelection())]

    def _update(self):
        """Turns on the fields the choices need; the preview of the file names."""
        if not self._ready:
            return
        self.bitrate.Enable(self._fmt() == "mp3")
        split = self._split_key()
        if self.daisy:
            self.level.Enable(split != "chapters")
            return
        scope = self.ab.AUDIO_SCOPES[max(0, self.scope.GetSelection())]
        self.from_page.Enable(scope == "range")
        self.to_page.Enable(scope == "range")
        for ctrl, key in ((self.level, "headings"), (self.every_pages, "every_pages"),
                          (self.every_paras, "paragraphs"), (self.minutes, "minutes"),
                          (self.size_mb, "size"), (self.marker, "marker")):
            ctrl.Enable(split == key)
        self.tags.Enable(self._fmt() == "mp3")
        self.author.Enable(self._fmt() == "mp3")
        o: dict = {}
        try:
            o = self._collect()
            pages, labels = self._chosen(o)
            names, note = self.ab.preview_names(pages, labels, o, o["book"] or "Audio",
                                                rate=self.rate.GetValue())
        except Exception as exc:  # noqa: BLE001 - only a preview
            log.debug("preview failed", exc_info=True)
            names, note = [], str(exc)
        where = self.folder.GetValue().strip()
        if o.get("own_folder") and (len(names) > 1 or o["split"] in ("minutes", "size")) and where:
            where = os.path.join(where, self.ab._clean_name(o["book"] or "Audio", 100))
        text = tr(note) + "\n" + (tr("Folder:") + " " + where + "\n" if where else "") + "\n".join(names)
        if self.preview.GetValue() != text:
            self.preview.ChangeValue(text)

    def _chosen(self, o: dict):
        return self.ab.choose_pages(self.pages, self.labels, o["scope"], self.page_index, o["first"],
                                    o["last"], self.selection)

    def _speech(self) -> dict:
        key = self._synth_key()
        self._keep_voice()
        vi = self.variant.GetSelection()
        out = {"synth": key, "voice": self.voices_of.get(key, ""), "rate": self.rate.GetValue(),
               "volume": self.volume.GetValue(), "pitch": self.pitch.GetValue(),
               "variant": self._variant_ids[vi] if key == "espeak" and 0 <= vi < len(self._variant_ids) else "",
               "espeak_path": self.config["audio_export"].get("espeak_path", "")}
        if self._provider():
            from . import online_tts
            out.update(online_tts.speech_settings(self.config, key))         # the key stays encrypted
        return out

    def _collect(self) -> dict:
        """The options as the controls show them (nothing is stored)."""
        o = {"speech": self._speech(), "format": self._fmt(),
             "bitrate": self._bitrates[max(0, self.bitrate.GetSelection())],
             "pause": round(self.pause.GetValue(), 2), "heading_pause": round(self.heading_pause.GetValue(), 2),
             "split": self._split_key(), "level": self.level.GetValue(), "folder": self.folder.GetValue().strip()}
        if self.daisy:
            li = self.lang.GetSelection()
            o.update({"title": self.title.GetValue().strip(), "author": self.author.GetValue().strip(),
                      "publisher": self.publisher.GetValue().strip(),
                      "lang": self._langs[li] if li > 0 else self._lang_auto,
                      "identifier": self.identifier.GetValue().strip(),
                      "page_numbers": self.page_numbers.GetValue(), "zip": self.zip.GetValue(),
                      "book_folder": self.ab._clean_name(self.book_folder.GetValue().strip() or "DAISY book", 120)})
            return o
        o.update({"scope": self.ab.AUDIO_SCOPES[max(0, self.scope.GetSelection())],
                  "first": self.from_page.GetValue(), "last": self.to_page.GetValue(),
                  "every_pages": self.every_pages.GetValue(), "every_paragraphs": self.every_paras.GetValue(),
                  "minutes": self.minutes.GetValue(), "size_mb": self.size_mb.GetValue(),
                  "marker": self.marker.GetValue().strip(), "say_pages": self.say_pages.GetValue(),
                  "book": self.book.GetValue().strip(), "own_folder": self.own_folder.GetValue(),
                  "pattern": self.pattern.GetValue().strip() or self.ab.NAME_PATTERNS[0],
                  "digits": self._digits[max(0, self.digits.GetSelection())], "start": self.start.GetValue(),
                  "exists": self._exists[max(0, self.exists.GetSelection())],
                  "playlist": self.playlist.GetValue(), "tags": self.tags.GetValue(),
                  "author": self.author.GetValue().strip()})
        return o

    def _browse(self, evt):
        with wx.DirDialog(self, tr("Save in this folder"), self.folder.GetValue()) as d:
            if d.ShowModal() == wx.ID_OK:
                self.folder.SetValue(d.GetPath())
        self.folder.SetFocus()

    def _listen(self, evt):
        """A sentence of the text spoken with the chosen voice, played at once."""
        try:
            import winsound
        except ImportError:
            wx.MessageBox(tr("A sample can be played only on Windows."), APP_NAME, wx.ICON_INFORMATION, self)
            return
        import tempfile
        from . import online_tts
        from .ocr.base import OcrCancelled
        if online_tts.missing_setup(self.config, self._synth_key()) and not self._ask_configure():
            return
        speech = self._speech()
        if self.daisy:
            pages = self.pages
        else:
            pages = self._chosen(self._collect())[0]
        text = self.ab.sample_text(pages)
        path = Path(tempfile.gettempdir()) / "sharada_voice_sample.wav"

        def work(progress, cancel):
            synth = self.ab.make_synth(speech)
            try:
                if hasattr(synth, "cancel"):
                    synth.cancel = cancel
                synth.for_text(text)
                synth.to_wav(text, path)
                if cancel.is_set():
                    raise self.ab.Cancelled("stopped")
            finally:
                self.ab._close(synth)

        try:
            winsound.PlaySound(None, 0)
            # in the background: an online voice can take a minute, and the window stays usable
            run_with_progress(self, tr("Listen to a sample"), tr("Asking for the voice"), work, delay=1.0)
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except (self.ab.Cancelled, OcrCancelled):
            pass
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.warning("voice sample failed", exc_info=True)
            wx.MessageBox(f"{tr('The voice could not be tried')}: {exc}", APP_NAME, wx.ICON_WARNING, self)
        self.sample.SetFocus()

    def _refuse(self, message: str, ctrl) -> bool:
        wx.MessageBox(tr(message), APP_NAME, wx.ICON_WARNING, self)
        self._show_page_of(ctrl)
        ctrl.SetFocus()
        return False

    def _show_page_of(self, ctrl):
        page = ctrl.GetParent()
        for i in range(self.notebook.GetPageCount()):
            if self.notebook.GetPage(i) is page and self.notebook.GetSelection() != i:
                self.notebook.SetSelection(i)

    def _valid(self, o: dict) -> bool:
        from . import online_tts
        if online_tts.missing_setup(self.config, self._synth_key()):
            if not self._ask_configure():
                return False
            o["speech"] = self._speech()                    # with the key just added
        if o["format"] == "mp3" and not self.ab.mp3_available():
            return self._refuse("MP3 files cannot be made: the lameenc package is missing. Run build.cmd "
                                "again, or choose WAV.", self.format)
        if not o["folder"]:
            return self._refuse("Choose the folder to save in.", self.folder)
        if self.daisy:
            if not o["title"]:
                return self._refuse("Type the title of the book.", self.title)
            target = Path(o["folder"]) / o["book_folder"]
            if target.exists() and any(target.iterdir()):
                return self._refuse(tr("The folder {name} is not empty. Type another name for the book's "
                                       "folder.").format(name=target), self.book_folder)
            return True
        if not o["book"]:
            return self._refuse("Type the book name.", self.book)
        if o["split"] == "marker" and not o["marker"]:
            return self._refuse("Type the text that starts a new file.", self.marker)
        if o["scope"] == "range" and o["first"] > o["last"]:
            return self._refuse("The first page comes after the last page.", self.from_page)
        return True

    def on_ok(self, evt):
        o = self._collect()
        if not self._valid(o):
            return
        a = self.config["audio_export"]
        sp = o["speech"]
        a["synth"], a["voices"] = sp["synth"], self.voices_of
        a["rate"], a["volume"], a["pitch"] = sp["rate"], sp["volume"], sp["pitch"]
        if sp["synth"] == "espeak":
            a["variant"] = sp["variant"]
        a["format"], a["bitrate"] = o["format"], o["bitrate"]
        a["pause"], a["heading_pause"] = o["pause"], o["heading_pause"]
        if self.daisy:
            a["daisy_split"], a["daisy_level"] = o["split"], o["level"]
            a["daisy_pages"], a["daisy_zip"] = o["page_numbers"], o["zip"]
            a["author"], a["daisy_publisher"] = o["author"], o["publisher"]
        else:
            a["scope"] = o["scope"] if o["scope"] != "selection" else a.get("scope", "all")
            a["audio_split"], a["split_level"] = o["split"], o["level"]
            for k in ("every_pages", "every_paragraphs", "minutes", "size_mb", "marker", "say_pages",
                      "own_folder", "pattern", "digits", "start", "exists", "playlist", "tags", "author"):
                a[k] = o[k]
            a["folder"] = o["folder"]
        self.config.save()
        self._options = o
        self.EndModal(wx.ID_OK)

    def options(self) -> dict:
        """speech: what the synthesizer is made from; the rest: what is read, the splitting, the
        file options (save_text_audio's opts), or the DAISY book's details."""
        return getattr(self, "_options", None) or self._collect()

    def chosen_pages(self):
        """(pages, labels) that are read (Save text to audio)."""
        return self._chosen(self.options())


class VoiceServiceDialog(wx.Dialog):
    """Configure API key: the key, region and model of one online voice service, in a window of its
    own. The fields come first, so typing or pasting can start at once; Enter (OK) tests the key,
    loads the voices it may use and saves it encrypted."""

    def __init__(self, parent, config, provider: str):
        from . import online_tts
        self.config = config
        self.p = p = online_tts.PROVIDERS[provider]
        super().__init__(parent, title=tr("Configure {service}").format(service=p.service),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        a = config["audio_export"]
        self._tested = None                     # (key, region, model) the service said yes to
        s = wx.BoxSizer(wx.VERTICAL)
        self._stored = online_tts.get_key(config, provider)
        self.api_key = add_field(self, s, "API &key (empty: no key):", lambda: wx.TextCtrl(
            self, value=self._stored, style=wx.TE_PASSWORD))
        self.region = self.model = None
        if p.has_region:
            self.region = add_field(self, s, p.region_label, lambda: wx.TextCtrl(
                self, value=online_tts.get_region(config, provider)))
        if p.has_model:
            self.model = add_field(self, s, "&Model (empty = the recommended model):", lambda: wx.TextCtrl(
                self, value=(a.get("online_models") or {}).get(provider, "")))
            self.model.SetHint(p.default_model)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.test = wx.Button(self, label="&Test the key and load its voices")
        self.get_key = wx.Button(self, label="Get a key in the &browser")
        row.Add(self.test, 0, wx.ALL, 3)
        row.Add(self.get_key, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALL, 3)
        self.about = add_field(self, s, "&About this service:", lambda: wx.TextCtrl(
            self, value=tr(p.info), style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 110)))
        std_buttons(self, s)
        self.SetSizer(s)
        self.SetMinSize((560, -1))
        self.Fit()
        self.test.Bind(wx.EVT_BUTTON, self.on_test)
        self.get_key.Bind(wx.EVT_BUTTON, lambda e: open_url(p.key_url))
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.CentreOnParent()
        self.api_key.SetFocus()

    def _typed(self) -> tuple[str, str, str]:
        return (self.api_key.GetValue().strip(), self.region.GetValue().strip() if self.region else "",
                self.model.GetValue().strip() if self.model else "")

    def _refuse(self, message: str, ctrl) -> bool:
        wx.MessageBox(message, self.GetTitle(), wx.ICON_WARNING, self)
        ctrl.SetFocus()
        return False

    def _complete(self) -> bool:
        key, region, _model = self._typed()
        if not key:
            return self._refuse(tr("Type the {service} API key first.").format(service=self.p.service),
                                self.api_key)
        if self.region and not region:
            return self._refuse(tr(self.p.region_missing), self.region)
        return True

    def _check(self) -> int:
        """Asks the service; returns the number of voices. Raises what went wrong."""
        from . import online_tts
        key, region, model = typed = self._typed()
        voices = run_with_progress(self, self.p.service, tr("Testing the API key"),
                                   lambda prog, cancel: online_tts.check_key(self.p.key, key, region, model,
                                                                             cancel), delay=0.5)
        if not self.p.static_voices:
            online_tts.remember_voices(self.p.key, voices)
        self._tested = typed
        return len(voices)

    def on_test(self, evt):
        from .audiobook import Cancelled
        if not self._complete():
            return
        try:
            n = self._check()
        except Cancelled:
            self.test.SetFocus()
            return
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.info("the key of %s did not pass: %s", self.p.key, exc)
            self._refuse(f"{tr('The key could not be tested')}: {exc}", self.api_key)
            return
        wx.MessageBox(tr("The key works. {n} voices can be used; choose one in the Voice list after OK.").format(
            n=n), self.GetTitle(), wx.ICON_INFORMATION, self)
        self.test.SetFocus()

    def on_ok(self, evt):
        from .audiobook import Cancelled
        key, _region, _model = self._typed()
        if key:
            if not self._complete():
                return
            if self._tested != self._typed():
                try:
                    self._check()
                except Cancelled:
                    self.api_key.SetFocus()
                    return
                except Exception as exc:  # noqa: BLE001 - shown to the user
                    log.info("the key of %s did not pass: %s", self.p.key, exc)
                    if wx.MessageBox(f"{tr('The key could not be tested')}: {exc}\n\n{tr('Save it anyway?')}",
                                     self.GetTitle(), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                                     self) != wx.YES:
                        self.api_key.SetFocus()
                        return
        self._save()
        self.EndModal(wx.ID_OK)

    def _save(self):
        from . import online_tts
        key, region, model = self._typed()
        a = self.config["audio_export"]
        ocr_key = online_tts.OCR_KEYS.get(self.p.key)
        if key and ocr_key and key == online_tts.unprotect(self.config["ocr"].get(ocr_key, "")):
            key = ""                                        # the OCR key; kept in the OCR settings only
        online_tts.set_key(self.config, self.p.key, key)
        if self.region:
            online_tts.set_region(self.config, self.p.key, region)
        if self.model:
            models = {k: v for k, v in (a.get("online_models") or {}).items() if v and k != self.p.key}
            a["online_models"] = {**models, **({self.p.key: model} if model else {})}
        self.config.save()


# ----------------------------------------------------------------------
# braille (BRF) options
# ----------------------------------------------------------------------
class BrailleDialog(wx.Dialog):
    """Braille options. Tab 1 holds what most people change (table, cells, lines); layout,
    page numbers and the tables used by Automatic are on the other tabs.
    After OK: .scope is "all" or "page"; the options are stored in config["braille"]."""

    def __init__(self, parent, config, page_number: int = 0):
        super().__init__(parent, title="Braille options", size=(620, 560),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        from . import braille
        self.braille = braille
        self.config = config
        self.scope = "all"
        b = config["braille"]
        try:
            braille.load()
            self.tables = braille.list_tables()
            status = braille.status()
        except braille.BrailleError as exc:
            self.tables = []
            status = str(exc)
        files = [f for f, _ in self.tables]

        s = wx.BoxSizer(wx.VERTICAL)
        nb = wx.Notebook(self)

        # ---- 1. braille: the main options
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._mains = braille.main_choices()
        self.main = add_field(p, ps, "Braille &table:", lambda: wx.Choice(
            p, choices=[t for _, t in self._mains]))
        keys = [k for k, _ in self._mains]
        main = braille.main_table(b)
        self.main.SetSelection(keys.index(main) if main in keys else 0)
        row = wx.FlexGridSizer(2, 2, 4, 8)
        row.Add(wx.StaticText(p, label="&Cells per line:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.width = wx.SpinCtrl(p, min=10, max=100, initial=int(b.get("width", 40)))
        row.Add(self.width)
        row.Add(wx.StaticText(p, label="&Lines per page (0 = no pages):"), 0,
                wx.ALIGN_CENTER_VERTICAL)
        self.height = wx.SpinCtrl(p, min=0, max=100, initial=int(b.get("height", 25)))
        row.Add(self.height)
        ps.Add(row, 0, wx.ALL, 6)
        self._outputs = [k for k, _ in braille.OUTPUT_CHOICES]
        self.output = add_field(p, ps, "&Output:", lambda: wx.Choice(
            p, choices=[t for _, t in braille.OUTPUT_CHOICES]))
        self._select(self.output, self._outputs, b.get("output", "brf"))
        self.which = wx.RadioBox(p, label="Convert", choices=[
            "&Whole document", f"Only the c&urrent page ({page_number})" if page_number
            else "Only the c&urrent page"], majorDimension=1)
        self.which.EnableItem(1, page_number > 0)
        ps.Add(self.which, 0, wx.EXPAND | wx.ALL, 6)
        st = wx.TextCtrl(p, value=status, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.BORDER_NONE,
                         size=(-1, 44))
        st.SetName("Braille translator")
        ps.Add(st, 0, wx.EXPAND | wx.ALL, 6)
        p.SetSizer(ps)
        nb.AddPage(p, "Braille")

        # ---- 2. layout
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._headings = [k for k, _ in braille.HEADING_CHOICES]
        self.headings = add_field(p, ps, "&Headings:", lambda: wx.Choice(
            p, choices=[t for _, t in braille.HEADING_CHOICES]))
        self._select(self.headings, self._headings, b.get("headings", "bana"))
        self.para_cell = add_field(p, ps, "&Paragraphs start in cell:", lambda: wx.SpinCtrl(
            p, min=1, max=11, initial=int(b.get("para_cell", 3))), False)
        self.runover_cell = add_field(p, ps, "&Runover lines start in cell:", lambda: wx.SpinCtrl(
            p, min=1, max=11, initial=int(b.get("runover_cell", 1))), False)
        self._tables = [k for k, _ in braille.TABLE_CHOICES]
        self.tables_layout = add_field(p, ps, "&Tables:", lambda: wx.Choice(
            p, choices=[t for _, t in braille.TABLE_CHOICES]))
        self._select(self.tables_layout, self._tables, b.get("tables_layout", "columns"))
        self.blank = self._check(p, ps, "&Blank line between paragraphs",
                                 b.get("blank_paragraphs", False))
        self.verse = self._check(p, ps, "Keep line brea&ks of verses and poems",
                                 b.get("line_breaks", True))
        self.danda = self._check(p, ps, "No space before a &danda (। and ॥)",
                                 b.get("no_space_before_danda", True))
        self.emphasis = self._check(p, ps, "Show &emphasis (bold, italic, underline)",
                                    b.get("emphasis", False))
        p.SetSizer(ps)
        nb.AddPage(p, "Layout")

        # ---- 3. page numbers
        p = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self._numbers = [k for k, _ in braille.BRAILLE_NUMBER_CHOICES]
        self.numbers = add_field(p, ps, "Braille page &number:", lambda: wx.Choice(
            p, choices=[t for _, t in braille.BRAILLE_NUMBER_CHOICES]))
        self._select(self.numbers, self._numbers, b.get("page_numbers", "bottom"))
        self.first = add_field(p, ps, "&First braille page number:", lambda: wx.SpinCtrl(
            p, min=1, max=9999, initial=int(b.get("first_page", 1))), False)
        self._prints = [k for k, _ in braille.PRINT_PAGE_CHOICES]
        self.prints = add_field(p, ps, "&Print page numbers:", lambda: wx.Choice(
            p, choices=[t for _, t in braille.PRINT_PAGE_CHOICES]))
        self._select(self.prints, self._prints, b.get("print_pages", "both"))
        self.formfeed = self._check(p, ps, "Form f&eed after every page (for Duxbury and "
                                           "embossers)", b.get("formfeed", True))
        self.lower = self._check(p, ps, "&Lower-case letters in the BRF file",
                                 b.get("lower_case", False))
        p.SetSizer(ps)
        nb.AddPage(p, "Page numbers")

        # ---- 4. advanced: the table of every script for Automatic
        p = wx.ScrolledWindow(nb, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
        p.SetScrollRate(0, 20)
        ps = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(p, label="Automatic uses these tables, one for each script:")
        ps.Add(note, 0, wx.ALL, 6)
        self.script_choices = {}
        per = b.get("tables", {}) or {}
        for key, name, default in braille.SCRIPTS:
            want = per.get(key) or default
            own = braille.tables_for_script(key)          # only this language's tables
            if want != "auto" and want not in [f for f, _ in own] and want in files:
                own.append((want, dict(self.tables)[want]))
            keys = (["auto"] if key == "Devanagari" else []) + [f for f, _ in own]
            texts = (["Sanskrit, Hindi or Marathi (detect from the text)"]
                     if key == "Devanagari" else []) + [f"{n} ({f})" for f, n in own]
            ch = add_field(p, ps, f"{name}:", lambda texts=texts: wx.Choice(p, choices=texts))
            self._select(ch, keys, want)
            self.script_choices[key] = (ch, keys)
        p.SetSizer(ps)
        nb.AddPage(p, "Automatic braille tables")

        s.Add(nb, 1, wx.EXPAND | wx.ALL, 6)
        std_buttons(self, s)
        ok = self.FindWindow(wx.ID_OK)
        if ok:
            ok.SetLabel("&Save braille...")
            ok.Enable(bool(self.tables))
        self.SetSizer(s)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.CentreOnParent()
        self.main.SetFocus()

    @staticmethod
    def _select(choice, keys, value):
        choice.SetSelection(keys.index(value) if value in keys else 0)

    _check = staticmethod(PreferencesDialog._check)

    def on_ok(self, evt):
        b = self.config["braille"]
        b["main"] = self._mains[max(0, self.main.GetSelection())][0]
        b["output"] = self._outputs[self.output.GetSelection()]
        per = {}
        for key, (ch, keys) in self.script_choices.items():
            i = ch.GetSelection()
            if 0 <= i < len(keys):
                per[key] = keys[i]
        b["tables"] = per
        b["width"], b["height"] = self.width.GetValue(), self.height.GetValue()
        b["headings"] = self._headings[self.headings.GetSelection()]
        b["para_cell"], b["runover_cell"] = self.para_cell.GetValue(), self.runover_cell.GetValue()
        b["tables_layout"] = self._tables[self.tables_layout.GetSelection()]
        b["blank_paragraphs"] = self.blank.GetValue()
        b["line_breaks"] = self.verse.GetValue()
        b["no_space_before_danda"] = self.danda.GetValue()
        b["emphasis"] = self.emphasis.GetValue()
        b["page_numbers"] = self._numbers[self.numbers.GetSelection()]
        b["first_page"] = self.first.GetValue()
        b["print_pages"] = self._prints[self.prints.GetSelection()]
        b["formfeed"] = self.formfeed.GetValue()
        b["lower_case"] = self.lower.GetValue()
        self.scope = "page" if self.which.GetSelection() == 1 else "all"
        self.config.save()
        self.EndModal(wx.ID_OK)


# ----------------------------------------------------------------------
# feedback
# ----------------------------------------------------------------------
class FeedbackDialog(wx.Dialog):
    def __init__(self, parent, config, log_path):
        super().__init__(parent, title="Send feedback", size=(560, 520),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config, self.log_path = config, log_path
        s = wx.BoxSizer(wx.VERTICAL)
        self.kind = add_field(self, s, "Feedback &type:", lambda: wx.Choice(self, choices=[
            "Problem / bug", "Accessibility issue", "Suggestion", "OCR quality", "Other"]), False)
        self.kind.SetSelection(0)
        self.subject = add_field(self, s, "&Subject:", lambda: wx.TextCtrl(self))
        self.body = add_field(self, s, "&Message:", lambda: wx.TextCtrl(
            self, style=wx.TE_MULTILINE, size=(-1, 160)))
        s.GetItem(self.body).SetProportion(1)
        self.with_log = wx.CheckBox(self, label="Include the application &log (no document text)")
        self.with_log.SetValue(True)
        s.Add(self.with_log, 0, wx.ALL, 6)
        self.to = add_field(self, s, "Send to e-mail &address (optional):", lambda: wx.TextCtrl(
            self, value=config["feedback"].get("email", "")))
        row = wx.BoxSizer(wx.HORIZONTAL)
        save = wx.Button(self, label="Save feedback to &file...")
        mail = wx.Button(self, label="Open in &e-mail program")
        row.Add(save, 0, wx.ALL, 3)
        row.Add(mail, 0, wx.ALL, 3)
        row.Add(wx.Button(self, wx.ID_CANCEL, "Close"), 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizer(s)
        save.Bind(wx.EVT_BUTTON, self.on_save)
        mail.Bind(wx.EVT_BUTTON, self.on_mail)
        self.kind.SetFocus()
        self.CentreOnParent()

    def _report(self) -> str:
        import platform
        from .config import APP_VERSION
        text = (f"{APP_NAME} {APP_VERSION} feedback\nType: {self.kind.GetStringSelection()}\n"
                f"Subject: {self.subject.GetValue()}\nSystem: {platform.platform()}, Python "
                f"{platform.python_version()}, wx {wx.version()}\n\n{self.body.GetValue()}\n")
        if self.with_log.GetValue() and os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-200:]
            text += "\n--- application log (last 200 lines) ---\n" + "".join(tail)
        return text

    def on_save(self, evt):
        with wx.FileDialog(self, "Save feedback", defaultFile="sharadareader-feedback.txt",
                           wildcard="Text files (*.txt)|*.txt",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            if d.ShowModal() == wx.ID_OK:
                with open(d.GetPath(), "w", encoding="utf-8") as fh:
                    fh.write(self._report())
                wx.MessageBox("Feedback saved. You can attach it to an e-mail.", "Feedback",
                              wx.ICON_INFORMATION, self)

    def on_mail(self, evt):
        from urllib.parse import quote
        to = self.to.GetValue().strip()
        self.config["feedback"]["email"] = to
        self.config.save()
        body = self._report()[:1800]   # mailto links have a practical length limit
        url = f"mailto:{quote(to)}?subject={quote('Sharada Reader: ' + self.subject.GetValue())}" \
              f"&body={quote(body)}"
        open_url(url)


# ----------------------------------------------------------------------
# page image viewer (for low-vision and sighted users)
# ----------------------------------------------------------------------
class PageImageFrame(wx.Frame):
    def __init__(self, parent, image, title: str):
        super().__init__(parent, title=title, size=(900, 1000))
        self.image = image
        self.zoom = 1.0
        self.win = wx.ScrolledWindow(self, style=wx.HSCROLL | wx.VSCROLL)
        self.win.SetScrollRate(20, 20)
        self.bmp = wx.StaticBitmap(self.win)
        self.CreateStatusBar()
        self.SetStatusText("+ / - zoom, 0 fit width, arrows scroll, Escape closes")
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        ctxmenu.bind(self, lambda: [
            ("Zoom &in\t+", lambda: self.zoom_by(1.25)),
            ("Zoom &out\t-", lambda: self.zoom_by(1 / 1.25)),
            ("&Fit width\t0", self.fit_width), None,
            ("&Close\tEsc", self.Close)])
        wx.CallAfter(self.fit_width)

    def fit_width(self):
        w = max(200, self.win.GetClientSize().width - 20)
        self.zoom = w / self.image.width
        self.update()

    def zoom_by(self, factor: float):
        self.zoom = max(0.1, min(6.0, self.zoom * factor))
        self.update()

    def update(self):
        w = max(50, int(self.image.width * self.zoom))
        h = max(50, int(self.image.height * self.zoom))
        img = self.image.convert("RGB").resize((w, h))
        wximg = wx.Image(w, h)
        wximg.SetData(img.tobytes())
        self.bmp.SetBitmap(wx.Bitmap(wximg))
        self.win.SetVirtualSize((w, h))
        self.SetStatusText(f"Zoom {int(self.zoom * 100)}%  (+ / - zoom, 0 fit width, Escape closes)")

    def on_key(self, evt):
        k = evt.GetKeyCode()
        if k in (ord("+"), ord("="), wx.WXK_NUMPAD_ADD):
            self.zoom_by(1.25)
        elif k in (ord("-"), wx.WXK_NUMPAD_SUBTRACT):
            self.zoom_by(1 / 1.25)
        elif k == ord("0"):
            self.fit_width()
        elif k == wx.WXK_ESCAPE:
            self.Close()
        else:
            evt.Skip()


# ----------------------------------------------------------------------
# scanning with a camera
# ----------------------------------------------------------------------
class CameraScanDialog(wx.Dialog):
    """Scan pages with a camera. Put a page under the camera and press Enter (Capture page);
    repeat for every page; Finish and read keeps the pages in one file and opens it, so the text
    is recognised like any image. After OK, .result is the path of the saved scan."""

    def __init__(self, parent, config, announce: Callable[[str], None]):
        super().__init__(parent, title="Scan with camera", size=(560, 300),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        import tempfile
        from . import camera
        self.camera_mod = camera
        self.config = config
        self.announce = announce
        self.photos: list[str] = []
        self.result = ""
        self.device_id = ""
        self.camera_label = ""
        self.busy = False
        self.work = Path(tempfile.mkdtemp(prefix="sharada_camera_"))
        s = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self, label="Looking for the camera...")
        s.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        s.Add(wx.StaticText(self, label=(
            "Put a page under the camera, keep it still, and press Capture page (Enter). Turn to the "
            "next page and press it again. When all pages are taken, press Finish and read. "
            "Check the page (F5) says whether the whole page is in the picture; Guide me keeps "
            "telling you until it is.")),
            0, wx.ALL | wx.EXPAND, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.capture_btn = wx.Button(self, label="&Capture page")
        self.check_btn = wx.Button(self, label="Chec&k the page (F5)")
        self.guide_btn = wx.Button(self, label="&Guide me")
        self.remove_btn = wx.Button(self, label="&Remove last page")
        self.finish_btn = wx.Button(self, wx.ID_OK, label="&Finish and read")
        cancel = wx.Button(self, wx.ID_CANCEL, label="Cancel")
        for b in (self.capture_btn, self.check_btn, self.guide_btn, self.remove_btn, self.finish_btn, cancel):
            row.Add(b, 0, wx.RIGHT, 6)
        s.Add(row, 0, wx.ALL, 8)
        self.auto_capture = wx.CheckBox(self, label="Capture by &itself when Guide me finds the page in place")
        self.auto_capture.SetValue(bool(config["images"].get("camera_auto_capture", True)))
        s.Add(self.auto_capture, 0, wx.ALL, 8)
        self.SetSizer(s)
        self.capture_btn.SetDefault()
        self.capture_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_capture())
        self.check_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_check())
        self.guide_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_guide())
        self.remove_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_remove())
        self.finish_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_finish())
        self.Bind(wx.EVT_BUTTON, lambda e: self.on_cancel(), id=wx.ID_CANCEL)
        self.Bind(wx.EVT_CLOSE, lambda e: self.on_cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.guiding = False
        self._pending = ""                   # capture | cancel, once guiding has let go of the camera
        self.auto_capture.Bind(wx.EVT_CHECKBOX, self._remember_auto)
        self._last_said = ""
        self._same_count = 0
        self._ok_count = 0
        self._enable(False)
        self.CentreOnParent()
        threading.Thread(target=self._find_camera, daemon=True).start()

    # ----- the camera -----
    def _find_camera(self):
        try:
            cams = self.camera_mod.list_cameras()
            error = ""
        except self.camera_mod.CameraError as exc:
            cams, error = [], str(exc)
        wx.CallAfter(self._camera_found, cams, error)

    def _camera_found(self, cams, error):
        if not self:
            return
        if error or not cams:
            wx.MessageBox(error or self.camera_mod._message(self.camera_mod.NO_CAMERA, []),
                          "Scan with camera", wx.ICON_WARNING, self)
            self._discard()
            self.EndModal(wx.ID_CANCEL)
            return
        im = self.config["images"]
        chosen = next((c for c in cams if c.id == im.get("camera_id")), None)
        note = ""
        if chosen is None:
            if im.get("camera_id"):
                note = " " + tr("The chosen camera {name} is not connected.").format(
                    name=im.get("camera_name") or "")
            chosen = next((c for c in cams if c.panel == "back"), cams[0])   # a tablet: the back camera
        self.device_id = chosen.id
        self.camera_label = chosen.label
        text = self._status_text()
        self.status.SetLabel(text)
        self._enable(True)
        self.capture_btn.SetFocus()
        self.announce(text + note + " " + tr("Press Enter to capture a page."))

    def _enable(self, on: bool):
        self.capture_btn.Enable(on)
        self.check_btn.Enable(on)
        self.guide_btn.Enable(on or self.guiding)
        self.remove_btn.Enable(on and bool(self.photos))
        self.finish_btn.Enable(on and bool(self.photos))

    def _remember_auto(self, evt):
        self.config["images"]["camera_auto_capture"] = self.auto_capture.GetValue()
        self.config.save()
        evt.Skip()

    def _on_key(self, evt):
        if evt.GetKeyCode() == wx.WXK_F5 and not evt.HasAnyModifiers():
            self.on_check()
            return
        evt.Skip()

    # ----- is the page in the picture? -----
    def _known_turn(self):
        """Degrees to turn this camera's photos: the Preferences choice, or what Automatic found for
        this camera; None when Automatic has not found it yet."""
        im = self.config["images"]
        setting = str(im.get("camera_turn", "auto"))
        if setting != "auto":
            return int(setting)
        known = (im.get("camera_turns") or {}).get(self.device_id)
        return int(known) if known is not None else None

    def _test_photo(self) -> "object":
        """A quick, smaller photo and its check (in a worker thread). It is turned the way the
        camera's photos are, so left and right are those of the page in front of the reader."""
        from PIL import Image
        path = str(self.work / "test.jpg")
        self.camera_mod.capture(path, self.device_id, settle_ms=300, max_width=self.camera_mod.TEST_WIDTH)
        with Image.open(path) as img:
            return self.camera_mod.check_page(self.camera_mod.turn_image(img.convert("RGB"), self._known_turn() or 0))

    def on_check(self):
        if self.busy or self.guiding or not self.check_btn.IsEnabled():
            return
        self.busy = True
        self._enable(False)
        self.announce("Checking the page...")

        def work():
            try:
                result, error = self._test_photo(), ""
            except self.camera_mod.CameraError as exc:
                result, error = None, str(exc)
            wx.CallAfter(self._checked, result, error)
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, result, error):
        if not self:
            return
        self.busy = False
        self._enable(True)
        self.check_btn.SetFocus()
        if error:
            wx.MessageBox(error, "Scan with camera", wx.ICON_WARNING, self)
            return
        if result.ok:
            self._tone(True)
        self.announce(result.message(tr))

    @staticmethod
    def _tone(good: bool):
        try:
            import winsound
            winsound.Beep(1046 if good else 440, 120)
        except Exception:  # noqa: BLE001
            pass

    def on_guide(self):
        """Guide me: check again and again and say what changes; when the page has been in place twice
        in a row, a tone sounds and (if chosen) the page is captured by itself."""
        if self.guiding:
            self.guiding = False                       # the loop ends after its current photo
            self.announce("Guiding stopped.")
            return
        if self.busy:
            return
        self.guiding = True
        self.busy = True
        self._last_said, self._same_count, self._ok_count = "", 0, 0
        self._enable(False)
        self.guide_btn.Enable(True)
        self.guide_btn.SetLabel("Stop &guiding")
        self.guide_btn.SetFocus()
        self.announce("Guiding. Move the page slowly; I will tell you when it is in place.")
        threading.Thread(target=self._guide_loop, daemon=True).start()

    def _guide_loop(self):
        import time
        while self.guiding:
            try:
                result, error = self._test_photo(), ""
            except self.camera_mod.CameraError as exc:
                result, error = None, str(exc)
            except RuntimeError:            # the window closed
                return
            done = threading.Event()
            wx.CallAfter(self._guided, result, error, done)
            done.wait(5)
            time.sleep(0.3)
        wx.CallAfter(self._guide_ended)

    def _guide_ended(self):
        """The guiding loop has stopped and the camera is free: do what was asked meanwhile."""
        if not self:
            return
        self.busy = False
        self.guide_btn.SetLabel("&Guide me")
        self._enable(True)
        pending, self._pending = getattr(self, "_pending", ""), ""
        if pending == "capture":
            self.on_capture()
        elif pending == "cancel":
            self.on_cancel()

    def _guided(self, result, error, done):
        try:
            if not self or not self.guiding:
                return
            if error:
                self.guiding = False
                wx.MessageBox(error, "Scan with camera", wx.ICON_WARNING, self)
                return
            message = result.message(tr)
            self._ok_count = self._ok_count + 1 if result.ok else 0
            if self._ok_count >= 2:                     # in place twice in a row: steady
                self.guiding = False
                self._tone(True)
                if self.auto_capture.GetValue():
                    self.announce("The page is in place. Capturing.")
                    self._pending = "capture"           # when the loop has let go of the camera
                else:
                    self.announce("The page is in place. Press Enter to capture.")
                    self.capture_btn.SetFocus()
                return
            if message != self._last_said or self._same_count >= 4:
                self._last_said, self._same_count = message, 0
                self.announce(message if not result.ok else tr("Almost. Keep it still."))
            else:
                self._same_count += 1
        finally:
            done.set()


    def _count_text(self) -> str:
        return tr("Pages captured: {n}.").format(n=len(self.photos))

    def _status_text(self) -> str:
        return tr("Camera: {name}.").format(name=self.camera_label) + " " + self._count_text()

    # ----- buttons -----
    def on_capture(self):
        if self.guiding:                     # Enter while guiding: capture as soon as the camera is free
            self.guiding = False
            self._pending = "capture"
            return
        if self.busy or not self.capture_btn.IsEnabled():
            return
        self.busy = True
        self._enable(False)
        n = len(self.photos) + 1
        delay = int(self.config["images"].get("camera_delay", 2))
        self.announce(tr("Capturing page {n}. Keep it still.").format(n=n))
        path = str(self.work / f"page-{n:03d}.jpg")
        threading.Thread(target=self._capture, args=(path, delay), daemon=True).start()

    def _capture(self, path: str, delay: int):
        check, found = None, None
        try:
            self.camera_mod.capture(path, self.device_id, settle_ms=max(300, delay * 1000))
            error, code = "", 0
            turn = self._known_turn()
            if turn is None:                              # Automatic, first photo of this camera
                wx.CallAfter(self.announce, "Finding which way up the camera sees the page...")
                try:
                    found = self.camera_mod.detect_turn(path, self.config)
                except Exception:  # noqa: BLE001
                    log.debug("turn detection failed", exc_info=True)
                turn = found or 0
            try:
                self.camera_mod.turn_file(path, turn)
            except OSError:
                log.debug("could not turn the photo", exc_info=True)
            try:
                check = self.camera_mod.check_page(path)      # was the whole page in the photo?
            except Exception:  # noqa: BLE001
                log.debug("page check failed", exc_info=True)
        except self.camera_mod.CameraError as exc:
            error, code = str(exc), exc.code
        wx.CallAfter(self._captured, path, error, code, check, found)

    def _remember_turn(self, degrees: int):
        im = self.config["images"]
        turns = dict(im.get("camera_turns") or {})
        turns[self.device_id] = int(degrees)
        im["camera_turns"] = turns
        self.config.save()

    def _captured(self, path: str, error: str, code: int, check=None, found=None):
        if not self:
            return
        self.busy = False
        if error:
            self._enable(True)
            if code == self.camera_mod.NOT_ALLOWED:
                if wx.MessageBox(error + "\n\n" + tr("Open the camera settings of Windows now?"),
                                 "Scan with camera", wx.YES_NO | wx.ICON_WARNING, self) == wx.YES:
                    open_file(self.camera_mod.CAMERA_PRIVACY_PAGE)
            else:
                wx.MessageBox(error, "Scan with camera", wx.ICON_WARNING, self)
            self.capture_btn.SetFocus()
            return
        self.photos.append(path)
        self._enable(True)
        self.status.SetLabel(self._status_text())
        self.capture_btn.SetFocus()
        said = tr("Page {n} captured.").format(n=len(self.photos))
        if found is not None:
            self._remember_turn(found)
            said += " " + {0: tr("This camera gives upright photos."),
                           180: tr("This camera gives upside-down photos; they are turned."),
                           90: tr("This camera gives sideways photos; they are turned."),
                           270: tr("This camera gives sideways photos; they are turned.")}[found]
        if check is not None and not check.ok:
            self._tone(False)
            said += " " + tr("But:") + " " + check.message(tr) + " " + tr(
                "To take it again, press Remove last page (Alt+R), then Capture page.")
        self.announce(said)

    def on_remove(self):
        if self.busy or not self.photos:
            return
        path = self.photos.pop()
        try:
            os.remove(path)
        except OSError:
            pass
        self._enable(True)
        self.status.SetLabel(self._status_text())
        self.announce(tr("Last page removed.") + " " + self._count_text())

    def on_finish(self):
        if self.busy or not self.photos:
            return
        folder = self.camera_mod.scans_folder(self.config)
        target = str(folder / (self.camera_mod.new_scan_name() + ".tif"))
        try:
            with wx.BusyCursor():
                self.result = self.camera_mod.save_pages(self.photos, target)
        except (OSError, self.camera_mod.CameraError) as exc:
            wx.MessageBox(tr("The pages could not be saved: {err}").format(err=exc),
                          "Scan with camera", wx.ICON_ERROR, self)
            return
        self._discard()
        self.EndModal(wx.ID_OK)

    def on_cancel(self):
        if self.guiding:                     # stop guiding first; close when the camera is free
            self.guiding = False
            self._pending = "cancel"
            return
        if self.busy:
            self.announce("Please wait until the photo is taken.")
            return
        if self.photos and wx.MessageBox(
                tr("Discard the {n} captured pages?").format(n=len(self.photos)), "Scan with camera",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        self._discard()
        self.EndModal(wx.ID_CANCEL)

    def _discard(self):
        import shutil
        shutil.rmtree(self.work, ignore_errors=True)
