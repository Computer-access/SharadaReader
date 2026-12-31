"""Main window of Sharada Reader."""
from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import threading
import time
from pathlib import Path

import wx

from . import ctxmenu, exporters, native, updates, winfocus
from .config import (APP_NAME, APP_TAGLINE, APP_VERSION, LOG_FILE_NAME, PROGRAM_DIR, explorer_path,
                     is_packaged, log_dir, open_file, open_url)
from .dialogs import (FIND_ALL, FIND_NEXT, REPLACE, REPLACE_ALL, BrailleDialog, ChoiceListDialog,
                      ProgressWindow, TrainingLinesDialog,
                      ElementsDialog, FeedbackDialog, FindDialog, FindState, OcrConfigDialog,
                      OcrPagesDialog, PageImageFrame, PreferencesDialog, SpeechFileDialog, TextInfoDialog,
                      UpdateDialog,
                      WebSearchDialog, run_with_progress, search_url, show_engine_status,
                      to_clipboard)
from .document import (HEADING, LIST_ITEM, PARAGRAPH, TABLE, Block, make_pages, note_refs,
                       rejoin_pages)
from .docview import NATIVE_KEYS, DocView, canonical_key, theme_css
from .editor import THEMES, PageView, display_offsets, page_display_text
from .importers import (DocumentError, OpenCancelled, PasswordNeeded, group_label,
                        group_of, is_supported, load_document, open_wildcard)
from .ocr import (ENGINE_TITLES, OcrCancelled, create_engine, job_config, recognize_page,
                  reset_book_memory)
from .ocr.indic import INDIC, SCRIPT_DEFAULT_LANG, dominant_script
from .i18n import tr
from .pageimage import PageImagePane
from .speech import Speaker
from .watchdog import FreezeWatch

log = logging.getLogger(__name__)
MANUAL = PROGRAM_DIR / "docs" / "user_manual.html"


class _Drop(wx.FileDropTarget):
    def __init__(self, frame):
        super().__init__()
        self.frame = frame

    def OnDropFiles(self, x, y, filenames):
        if filenames:
            wx.CallAfter(self.frame.open_path, filenames[0])
        return True


class ReadAloud:
    """Sentence by sentence reading with the built-in voice (SAPI)."""

    def __init__(self, frame: "MainFrame"):
        self.f = frame
        self.timer = wx.Timer(frame)
        frame.Bind(wx.EVT_TIMER, self._tick, self.timer)
        self.active = self.paused = self.turning = False
        self.queue: list[tuple[int, int]] = []
        self.started = 0.0
        self.waiting = False            # the page reached is still being recognised (OCR)

    @property
    def sapi(self):
        return self.f.speaker.sapi

    def toggle(self):
        if self.f.doc_mode and not self.active:
            self.start()
            return
        if self.active:
            self.paused = not self.paused
            (self.sapi.pause if self.paused else self.sapi.resume)()
            self.f.set_message("Reading paused" if self.paused else "Reading resumed")
            return
        self.start()

    def start(self, from_index: int | None = None):
        view = self.f.view
        if self.f.doc_mode:
            self.f.announce("In the document view, read with your screen reader (NVDA: say all, "
                            "NVDA+Down arrow), or press Ctrl+Shift+E for the page view.")
            return
        if view.placeholder or not self.f.doc:
            self.f.announce("Nothing to read on this page.")
            return
        if not self.sapi.ok:
            wx.MessageBox("The Windows speech engine (SAPI) is not available.", APP_NAME,
                          wx.ICON_WARNING, self.f)
            return
        caret = view.caret() if from_index is None else from_index
        value = view.value()
        self._choose_voice(value)
        self.queue = [(s, l) for s, l in native.lib().split_sentences(value) if s + l > caret]
        self.active, self.paused, self.waiting = True, False, False
        self.f.set_message("Reading aloud. F5 pauses, Escape stops.")
        self._next()

    def _choose_voice(self, text: str):
        """With the voice setting on automatic, use a voice of the page's script."""
        sp = self.f.config["speech"]
        if sp.get("voice"):
            return
        script = dominant_script(text)
        if script in SCRIPT_DEFAULT_LANG:
            code = SCRIPT_DEFAULT_LANG[script]
            if not self.sapi.use_language(INDIC[code].lcid):
                self.f.set_message(f"No Windows voice for {INDIC[code].english} is installed; "
                                   "add one in Windows Settings, Time and language, Speech.")
        else:
            self.f.speaker.apply_settings()

    def _next(self):
        view, doc = self.f.view, self.f.doc
        while not self.queue:                    # the next page that has something to read
            if self.waiting:                     # it was reached before: its text has come, or never will
                self.waiting = False
            elif doc and self.f.page_index < doc.page_count - 1:
                self.turning = True
                try:
                    self.f.go_to_page(self.f.page_index + 1, announce=False)
                finally:
                    self.turning = False
                if self._recognising():          # do not run past a scanned page: wait for its text
                    self.waiting = True
                    self.started = time.monotonic()
                    self.f.set_message("Reading waits until the text of this page is recognised")
                    self.timer.Start(300)
                    return
            else:
                self.stop()
                self.f.set_message("End of document")
                return
            if not view.placeholder:
                value = view.value()
                self._choose_voice(value)        # the page can be in another script
                self.queue = native.lib().split_sentences(value)
        s, l = self.queue.pop(0)
        text = view.value()[s:s + l]
        sp = self.f.config["speech"]
        if sp.get("highlight_reading", True) and not self.f.speaker.screen_reader():
            view.select(s, s + l)
        else:
            view.set_caret(s)
        self.sapi.speak(text, interrupt=False)
        self.started = time.monotonic()
        self.timer.Start(120)

    def _recognising(self) -> bool:
        """The page shown has no text yet and gets it by itself (a scanned page)."""
        f = self.f
        page = f.doc.pages[f.page_index]
        return bool(page.needs_ocr and page.has_image and
                    (f._auto_ocr_on() or f._ocr_working_on == f.page_index or
                     f.page_index in f._ocr_queue))

    def _tick(self, evt):
        if not self.active or self.paused:
            return
        if self.waiting:
            busy = self.f.ocr_thread and self.f.ocr_thread.is_alive()
            if self._recognising() and (busy or time.monotonic() - self.started < 5):
                if busy:
                    self.started = time.monotonic()
                return
            self.timer.Stop()
            self._next()
            return
        if time.monotonic() - self.started < 0.25:
            return
        if not self.sapi.is_speaking():
            self.timer.Stop()
            self._next()

    def stop(self):
        if self.active:
            self.timer.Stop()
            self.sapi.stop()
            self.active = self.paused = self.waiting = False
            self.f.set_message("Reading stopped")


class MainFrame(wx.Frame):
    def __init__(self, config, files=()):
        super().__init__(None, title=APP_NAME, size=(1100, 780))
        self.config = config
        self._on_return: list = []       # work that waits until the user is back in the program
        self.lib = native.lib()
        native.keep_lines = bool(config["general"].get("keep_line_breaks", True))
        self.speaker = Speaker(config)
        self.doc = None
        self.page_index = 0
        self.find_state = FindState()
        self.shortcuts: list[tuple[str, str, str]] = []
        self.ocr_thread: threading.Thread | None = None
        self.ocr_cancel: threading.Event | None = None
        self.ocr_progress: wx.ProgressDialog | None = None
        self._auto_ocr_warned = False
        self._ocr_quiet = False          # the running OCR job is a page in advance
        self._ocr_pending = None         # OCR asked for while a page in advance was running
        self._ocr_working_on = None      # page the OCR thread is recognising
        self._reading_ahead = None       # (document, page) read in the background just now
        self._ocr_queue: list[int] = []  # pages still to recognise (the worker takes the first)
        self._ocr_lock = threading.Lock()
        self._ocr_background = False     # the running job goes on while the user reads
        self._ocr_total = 0
        self._ocr_done = 0
        self._ocr_done_pages: set[int] = set()   # pages the running job has finished
        self._ocr_store = None           # ocrstore.BookStore: recognised pages kept on disk
        self._wheel_edge = None          # (down, time, ticks) at the end of a page
        self._image_frames: list = []
        self.correcting = False          # correcting the OCR text beside the page image
        self._checked: set[int] = set()  # pages marked as corrected (kept in the OCR store too)
        self._correct_at = None          # page where correcting stopped (no OCR store: this run)
        self._apply_performance()

        # the page: a sheet of text in the middle of a "desk", with the page and the document's
        # name above it (only for the eye: the screen reader hears these in the title and status)
        self.desk = wx.Panel(self, name="Page")
        self.page_header = wx.StaticText(self.desk, style=wx.ALIGN_CENTRE_HORIZONTAL |
                                         wx.ST_NO_AUTORESIZE | wx.ST_ELLIPSIZE_END)
        self.view = PageView(self.desk, config)
        self.view.on_created = self._bind_editor
        # the page of the PDF or image beside the text, to check and correct what OCR read
        # (View, Page image beside the text); hidden until asked for
        self.page_image = PageImagePane(self.desk, back_to_text=lambda: self.view.ctrl.SetFocus())
        desk_sizer = wx.BoxSizer(wx.VERTICAL)
        desk_sizer.Add(self.page_header, 0, wx.EXPAND | wx.TOP | wx.BOTTOM, self.FromDIP(6))
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.page_image, 1, wx.EXPAND | wx.LEFT | wx.BOTTOM, self.FromDIP(12))
        row.Add(self.view.ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, self.FromDIP(12))
        row.Show(self.page_image, False)
        desk_sizer.Add(row, 1, wx.EXPAND)
        self.desk.SetSizer(desk_sizer)
        self.desk.Bind(wx.EVT_SIZE, self._on_desk_size)
        self.view.apply_theme()
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.desk, 1, wx.EXPAND)
        self.SetSizer(sizer)

        self.doc_mode = False            # the document view (like Word) is shown
        self.docview = DocView(self, self._on_doc_message)
        self._accels: dict[str, int] = {}  # shortcut key -> menu command (for the document view)
        self.history = wx.FileHistory(9)
        self._build_menus()
        self._build_toolbar()
        self.status = self.CreateStatusBar(4)
        self.status.SetStatusWidths([-4, -2, -2, -3])
        self.status.Show(bool(config["view"].get("show_status_bar", True)))
        self._bind_editor(self.view.ctrl)
        self.reader = ReadAloud(self)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ACTIVATE, self._on_activate)
        app = wx.GetApp()
        if app:
            app.Bind(wx.EVT_ACTIVATE_APP, self._on_activate_app)
        # a note in the log when the window stops answering, with where it is stuck
        self._freeze_watch = FreezeWatch()
        self._beat = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self._freeze_watch.beat(), self._beat)
        self._beat.Start(1000)
        self._freeze_watch.start()
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        self.Bind(wx.EVT_ICONIZE, self._on_iconize)
        self.SetDropTarget(_Drop(self))
        self.show_welcome()
        if files:
            wx.CallAfter(self.open_path, files[0])
        if not is_packaged() and updates.is_due(config["general"]):
            wx.CallLater(4000, self._check_updates_quietly)

    # ==================================================================
    # menus
    # ==================================================================
    def _menu(self, title: str, items) -> wx.Menu:
        m = wx.Menu()
        for it in items:
            if it is None:
                m.AppendSeparator()
                continue
            if isinstance(it[1], wx.Menu):
                m.AppendSubMenu(it[1], it[0])
                continue
            label, handler, helptext = it[0], it[1], it[2]
            kind = it[3] if len(it) > 3 else wx.ITEM_NORMAL
            item = m.Append(wx.ID_ANY, label, helptext, kind)
            self.Bind(wx.EVT_MENU, handler, item)
            if "\t" in label:
                name, accel = label.split("\t", 1)
                self.shortcuts.append((title.replace("&", ""), name.replace("&", ""), accel))
                self._accels[canonical_key(accel)] = item.GetId()
            if it[-1] == "keep":
                self._items[label.split("\t")[0].replace("&", "")] = item
        return m

    def _build_menus(self):
        self._items: dict[str, wx.MenuItem] = {}
        mb = wx.MenuBar()

        self.recent_menu = wx.Menu()
        clear = self.recent_menu.Append(wx.ID_ANY, "&Clear recent documents")
        self.Bind(wx.EVT_MENU, self.on_clear_recent, clear)
        self.recent_menu.AppendSeparator()
        self.history.UseMenu(self.recent_menu)
        for p in reversed(self.config["general"].get("recent_files", [])):
            self.history.AddFileToHistory(p)
        self.Bind(wx.EVT_MENU_RANGE, self.on_recent, id=wx.ID_FILE1, id2=wx.ID_FILE9)

        braille_menu = self._menu("File", [
            ("&Quick braille\tCtrl+Alt+B", self.on_quick_braille,
             "Save as BRF with your last braille settings"),
            ("Braille &options and save...\tCtrl+Shift+B", self.on_save_braille,
             "Choose tables, layout and page numbers, then save"),
        ])
        mb.Append(self._menu("&File", [
            ("&Open...\tCtrl+O", self.on_open, "Open a PDF, Word, RTF, text, HTML or image file"),
            ("&Recent documents", self.recent_menu),
            ("Scan with ca&mera...\tCtrl+Shift+K", self.on_camera_scan,
             "Take photos of pages with a camera and read them"),
            ("&Close\tCtrl+W", lambda e: self.close_document(), "Close the document"),
            None,
            ("&Save\tCtrl+S", self.on_save, "Save changes"),
            ("Save &as...\tCtrl+Shift+S", lambda e: self.save_as(), "Save as Word, RTF, HTML, text or Markdown"),
            ("Save &page as...", lambda e: self.save_as(current_only=True), "Save only this page"),
            ("&Braille (BRF)", braille_menu),
            ("Save text to a&udio (MP3, WAV)...", self.on_save_audio,
             "Read the document, some pages or the selected text aloud into MP3 or WAV files: split by "
             "headings, pages, minutes or file size, named as you choose, with the voice you choose"),
            ("Save as &DAISY book...", self.on_save_daisy,
             "Make a DAISY 2.02 talking book: the text with its audio in MP3 or WAV, split by headings or "
             "pages, with its title, author and language"),
            None,
            ("Con&vert files (pandoc)...\tCtrl+Shift+M", self.on_convert,
             "Convert Word, text, RTF, LaTeX, HTML, Markdown, EPUB and other files into another "
             "format with pandoc, also writing their text in another script"),
            None,
            ("Proper&ties\tAlt+Enter", self.on_properties, "Information about the document"),
            None,
            ("E&xit", lambda e: self.Close(), "Close Sharada Reader"),
        ]), "&File")
        mb.Append(self._menu("&Edit", [
            ("&Undo\tCtrl+Z", lambda e: self._edit("undo"), "Undo the last change"),
            ("&Redo\tCtrl+Y", lambda e: self._edit("redo"), "Redo"),
            None,
            ("Cu&t\tCtrl+X", lambda e: self._edit("cut"), "Cut"),
            ("&Copy\tCtrl+C", lambda e: self._edit("copy"), "Copy"),
            ("&Paste\tCtrl+V", self.on_paste, "Paste as plain text"),
            ("Select &all\tCtrl+A", lambda e: self._edit("selectall"), "Select all text on this page"),
            None,
            ("Copy page te&xt\tCtrl+Shift+C", self.on_copy_page, "Copy the text of this page"),
            ("Copy &document text", self.on_copy_document, "Copy the text of all pages"),
            None,
            ("&Find...\tCtrl+F", lambda e: self.on_find(False), "Find text"),
            ("Find &next\tF3", lambda e: self.find_next(False), "Find the next match"),
            ("Find pre&vious\tShift+F3", lambda e: self.find_next(True), "Find the previous match"),
            ("R&eplace...\tCtrl+H", lambda e: self.on_find(True), "Find and replace"),
            None,
            ("&Go to line...\tCtrl+G", self.on_goto_line, "Go to a line on this page"),
        ]), "&Edit")

        mb.Append(self._menu("F&ormat", [
            ("&Bold\tCtrl+B", lambda e: self._char_style("bold"), "Bold"),
            ("&Italic\tCtrl+I", lambda e: self._char_style("italic"), "Italic"),
            ("&Underline\tCtrl+U", lambda e: self._char_style("underline"), "Underline"),
            None,
            ("Heading &1\tCtrl+1", lambda e: self._heading(1), "Level 1 heading"),
            ("Heading &2\tCtrl+2", lambda e: self._heading(2), "Level 2 heading"),
            ("Heading &3\tCtrl+3", lambda e: self._heading(3), "Level 3 heading"),
            ("Heading &4\tCtrl+4", lambda e: self._heading(4), "Level 4 heading"),
            ("Heading &5\tCtrl+5", lambda e: self._heading(5), "Level 5 heading"),
            ("Heading &6\tCtrl+6", lambda e: self._heading(6), "Level 6 heading"),
            ("&Normal text\tCtrl+0", lambda e: self._heading(0), "Remove heading style"),
            ("Bulleted li&st\tCtrl+Shift+L", self.on_bullet, "Add or remove bullets"),
            ("Nu&mbered list\tCtrl+Alt+N", self.on_numbered,
             "Add or remove numbering"),
            None,
            ("Align &left\tCtrl+L", lambda e: self._align("l"), "Align left"),
            ("Align &centre\tCtrl+E", lambda e: self._align("c"), "Centre"),
            ("Align &right\tCtrl+R", lambda e: self._align("r"), "Align right"),
            ("&Justify\tCtrl+J", lambda e: self._align("j"), "Justify"),
        ]), "F&ormat")

        theme_menu = wx.Menu()
        self._theme_items = {}
        for key, (label, _, _) in THEMES.items():
            it = theme_menu.AppendRadioItem(wx.ID_ANY, label)
            self.Bind(wx.EVT_MENU, lambda e, k=key: self.set_theme(k), it)
            self._theme_items[key] = it
        cur = self.config["view"].get("theme", "system")
        if cur in self._theme_items:
            self._theme_items[cur].Check()
        mb.Append(self._menu("&View", [
            ("Zoom &in\tCtrl+=", lambda e: self.zoom(2), "Larger text"),
            ("Zoom &out\tCtrl+-", lambda e: self.zoom(-2), "Smaller text"),
            ("&Reset zoom", lambda e: self.zoom(0), "Default text size"),
            ("&Font...", self.on_font, "Choose the reading font"),
            ("Colour &theme", theme_menu),
            ("Next colour t&heme\tCtrl+Shift+T", self.on_next_theme, "Cycle colour themes"),
            None,
            ("&Wrap long lines", self.on_wrap, "Wrap lines at the window edge", wx.ITEM_CHECK, "keep"),
            ("Tool&bar", self.on_toolbar, "Show or hide the toolbar", wx.ITEM_CHECK, "keep"),
            ("&Status bar", self.on_statusbar, "Show or hide the status bar", wx.ITEM_CHECK, "keep"),
            ("F&ull screen\tF11", lambda e: self.ShowFullScreen(
                not self.IsFullScreen(), wx.FULLSCREEN_NOBORDER | wx.FULLSCREEN_NOCAPTION),
             "Full screen"),
            None,
            ("Page ima&ge\tCtrl+Shift+I", self.on_page_image, "Show the original page image"),
            ("Page image &beside the text\tCtrl+Alt+I", self.on_page_image_pane,
             "Show the page of the PDF or image next to the text, to check and correct it",
             wx.ITEM_CHECK, "keep"),
        ]), "&View")
        self._items["Page image beside the text"].Check(
            bool(self.config["view"].get("page_image_beside_text", False)))
        self._items["Wrap long lines"].Check(bool(self.config["view"].get("word_wrap", True)))
        self._items["Status bar"].Check(bool(self.config["view"].get("show_status_bar", True)))
        self._items["Toolbar"].Check(bool(self.config["view"].get("show_toolbar", True)))

        mb.Append(self._menu("&Navigate", [
            ("&Next page\tCtrl+PgDn", lambda e: self.go_to_page(self.page_index + 1), "Next page"),
            ("&Previous page\tCtrl+PgUp", lambda e: self.go_to_page(self.page_index - 1), "Previous page"),
            ("&First page\tAlt+Home", lambda e: self.go_to_page(0), "First page"),
            ("&Last page\tAlt+End", lambda e: self.go_to_page(10 ** 9), "Last page"),
            ("&Go to page...\tCtrl+Shift+G", self.on_goto_page, "Go to a page number"),
            None,
            ("Next &heading\tCtrl+Alt+H", lambda e: self.next_element(HEADING), "Next heading"),
            ("Previous heading\tCtrl+Alt+Shift+H", lambda e: self.next_element(HEADING, True), "Previous heading"),
            ("Next heading level &1\tCtrl+Alt+1", lambda e: self.next_element(HEADING, level=1), ""),
            ("Next heading level &2\tCtrl+Alt+2", lambda e: self.next_element(HEADING, level=2), ""),
            ("Next heading level &3\tCtrl+Alt+3", lambda e: self.next_element(HEADING, level=3), ""),
            ("Next &table\tCtrl+Alt+T", lambda e: self.next_element(TABLE), "Next table"),
            ("Previous table\tCtrl+Alt+Shift+T", lambda e: self.next_element(TABLE, True), ""),
            ("Next cell in the row\tCtrl+Alt+Right", lambda e: self.table_move(0, 1),
             "In a table: the cell to the right"),
            ("Previous cell in the row\tCtrl+Alt+Left", lambda e: self.table_move(0, -1),
             "In a table: the cell to the left"),
            ("Cell below\tCtrl+Alt+Down", lambda e: self.table_move(1, 0),
             "In a table: the cell in the next row"),
            ("Cell above\tCtrl+Alt+Up", lambda e: self.table_move(-1, 0),
             "In a table: the cell in the row before"),
            ("Next l&ist\tCtrl+Alt+L", lambda e: self.next_element(LIST_ITEM, list_start=True), "Next list"),
            ("Previous list\tCtrl+Alt+Shift+L", lambda e: self.next_element(LIST_ITEM, True, list_start=True), ""),
            ("Next p&aragraph\tCtrl+Alt+P", lambda e: self.next_element(PARAGRAPH), "Next paragraph"),
            ("Previous paragraph\tCtrl+Alt+Shift+P", lambda e: self.next_element(PARAGRAPH, True), ""),
            ("&Elements list...\tF7", self.on_elements, "Headings, tables, lists and bookmarks"),
            None,
            ("Ne&xt footnote\tCtrl+Alt+F", lambda e: self.next_note(False),
             "Go to the next footnote reference and read the footnote"),
            ("Previous footnote\tCtrl+Alt+Shift+F", lambda e: self.next_note(True), ""),
            ("&Read footnote\tF8", self.on_read_note,
             "Read the footnote of the reference at the cursor"),
            ("List &of footnotes...\tCtrl+F8", self.on_notes_list,
             "All footnotes of the document; go to one"),
            None,
            ("Toggle &bookmark\tCtrl+F2", self.on_toggle_bookmark, "Add or remove a bookmark here"),
            ("Next boo&kmark\tF2", lambda e: self.next_bookmark(False), "Next bookmark"),
            ("Previous bookmark\tShift+F2", lambda e: self.next_bookmark(True), "Previous bookmark"),
            ("Bookmarks li&st...", self.on_bookmarks, "All bookmarks"),
            None,
            ("&Where am I\tCtrl+Shift+W", self.on_where_am_i, "Page, line and heading"),
        ]), "&Navigate")

        engine_menu = wx.Menu()
        self._engine_items = {}
        for key, title in ENGINE_TITLES.items():
            it = engine_menu.AppendRadioItem(wx.ID_ANY, title)
            self.Bind(wx.EVT_MENU, lambda e, k=key: self.set_engine(k), it)
            self._engine_items[key] = it
        eng = self.config["ocr"].get("engine", "tesseract")
        if eng in self._engine_items:
            self._engine_items[eng].Check()
        web_menu = self._menu("Tools", [
            ("Search the &web\tCtrl+Shift+F", lambda e: self.web_search("search"), "Search the web for the selection"),
            ("&Dictionary\tCtrl+Shift+D", lambda e: self.web_search("define"), "Look up the word"),
            ("&Translate\tCtrl+Shift+R", lambda e: self.web_search("translate"), "Translate the selection"),
            None,
            ("Search &settings...", self.on_web_config, "Search engine and translation language"),
        ])
        mb.Append(self._menu("O&CR", [
            ("&Recognise page\tCtrl+Shift+O", lambda e: self.ocr_pages([self.page_index]),
             "Read this page with OCR"),
            ("Recognise &pages...\tCtrl+Alt+O", self.on_ocr_pages, "Read several pages with OCR"),
            None,
            ("OCR &engine", engine_menu),
            ("OCR &settings...", self.on_ocr_config, "Languages, engines and image preparation"),
            ("OCR s&tatus", lambda e: show_engine_status(self, self.config),
             "Which OCR engines are ready"),
            ("St&op recognition (Escape)", lambda e: self.stop_ocr(),
             "Stop the OCR that is running; the pages left can be recognised later"),
            ("Co&ntinue recognition\tCtrl+Alt+Shift+O", lambda e: self.continue_ocr(),
             "Recognise the pages left when recognition was stopped, also after the book was "
             "closed and opened again"),
            None,
            ("Co&rrect beside the page (start or stop)\tCtrl+Alt+K", self.on_correct,
             "Correct the recognised text with the printed page beside it; stop when you like "
             "and go on later from the same page", wx.ITEM_CHECK, "keep"),
            ("Page corrected, next page\tCtrl+Alt+Enter", lambda e: self.page_corrected(),
             "Mark this page as corrected and go to the next page"),
            None,
            ("&Correct lines for training...", self.on_training_lines,
             "Correct what OCR read on this page, line by line, to teach Tesseract"),
            ("Tr&ain OCR...", self.on_train, "Teach Tesseract from your corrected lines"),
            ("&Use trained models", self.on_use_trained, "Read pages with the models you trained",
             wx.ITEM_CHECK, "keep"),
            ("&Delete training data...", self.on_delete_training,
             "Delete corrected lines and trained models"),
        ]), "O&CR")

        mb.Append(self._menu("&Tools", [
            ("&Web", web_menu),
            None,
            ("Read &aloud / pause\tF5", lambda e: self.reader.toggle(), "Read from the cursor"),
            ("St&op reading\tShift+F5", lambda e: self.reader.stop(), "Stop reading aloud"),
            None,
            ("Trans&literate...\tCtrl+Shift+Y", self.on_transliterate,
             "Write the selected text, this page, the whole document or text you type in another "
             "script: Kannada, Devanagari, Telugu, Tamil, Malayalam and more, or Roman letters"),
            None,
            ("Statist&ics\tCtrl+Shift+Q", self.on_statistics, "Words, sentences and reading time"),
            ("&Preferences...\tCtrl+,", self.on_preferences,
             "General, view, speech, saving and image settings"),
        ]), "&Tools")
        mb.Append(self._menu("&Help", [
            ("&User manual\tF1", self.on_manual, "Open the user manual"),
            ("&Keyboard shortcuts\tCtrl+F1", self.on_shortcuts, "List all shortcut keys"),
            None,
            ("Send &feedback...", self.on_feedback, "Report a problem or an idea"),
            ("Save &log...", self.on_save_log, "Save the log file for support"),
            ("&Open log folder", lambda e: open_file(str(explorer_path(log_dir()))), "Folder with the log files"),
            None,
            ("Check for &updates...", self.on_check_updates, "Look for a newer version on GitHub"),
            ("&About Sharada Reader", self.on_about, "Version information"),
        ]), "&Help")
        self.SetMenuBar(mb)
        self._guard_menus()
        self._items["Use trained models"].Check(bool(self.config["ocr"].get("use_trained_models", True)))

    # ==================================================================
    # editor events, status, announcements
    # ==================================================================
    # ==================================================================
    # toolbar (for mouse users; every button is also in the menus)
    # ==================================================================
    def _build_toolbar(self):
        tb = self.CreateToolBar(wx.TB_HORIZONTAL | wx.TB_FLAT | wx.TB_TEXT)
        size = (24, 24)

        def art(name):
            return wx.ArtProvider.GetBitmap(name, wx.ART_TOOLBAR, size)

        tools = [
            ("Open", wx.ART_FILE_OPEN, "Open a document (Ctrl+O)", self.on_open),
            ("Save", wx.ART_FILE_SAVE, "Save (Ctrl+S)", self.on_save),
            None,
            ("Previous", wx.ART_GO_BACK, "Previous page (Ctrl+Page Up)",
             lambda e: self.go_to_page(self.page_index - 1)),
            ("Next", wx.ART_GO_FORWARD, "Next page (Ctrl+Page Down)",
             lambda e: self.go_to_page(self.page_index + 1)),
            ("Go to page", wx.ART_GOTO_LAST, "Go to page (Ctrl+Shift+G)", self.on_goto_page),
            None,
            ("OCR page", wx.ART_FIND, "Recognise this page (Ctrl+Shift+O)",
             lambda e: self.ocr_pages([self.page_index])),
            ("OCR all", wx.ART_FIND_AND_REPLACE, "Recognise all pages without text",
             self.on_ocr_all),
            ("Stop", wx.ART_CROSS_MARK, "Stop recognition (Escape)", lambda e: self.stop_ocr()),
            ("Continue", wx.ART_REDO, "Continue recognition (Ctrl+Alt+Shift+O)",
             lambda e: self.continue_ocr()),
            ("Page image", wx.ART_REPORT_VIEW, "Page image beside the text, on or off (Ctrl+Alt+I)",
             lambda e: self.show_page_image_pane(
                 not self.config["view"].get("page_image_beside_text", False))),
            None,
            ("Braille", wx.ART_PRINT, "Quick braille (Ctrl+Alt+B)", self.on_quick_braille),
            ("Read aloud", wx.ART_TIP, "Read aloud or pause (F5)", lambda e: self.reader.toggle()),
            ("Bigger", wx.ART_PLUS, "Zoom in (Ctrl+=)", lambda e: self.zoom(2)),
            ("Smaller", wx.ART_MINUS, "Zoom out (Ctrl+-)", lambda e: self.zoom(-2)),
            None,
            ("OCR settings", wx.ART_EXECUTABLE_FILE, "OCR settings", self.on_ocr_config),
            ("Help", wx.ART_HELP, "User manual (F1)", self.on_manual),
        ]
        for tool in tools:
            if tool is None:
                tb.AddSeparator()
                continue
            label, icon, tip, handler = tool
            item = tb.AddTool(wx.ID_ANY, label, art(icon), shortHelp=tip)
            self.Bind(wx.EVT_TOOL, handler, item)
        tb.Realize()
        tb.Show(bool(self.config["view"].get("show_toolbar", True)))
        self.toolbar = tb

    def on_toolbar(self, evt):
        show = self._items["Toolbar"].IsChecked()
        self.config["view"]["show_toolbar"] = show
        self.config.save()
        self.toolbar.Show(show)
        self.SendSizeEvent()

    def on_ocr_all(self, evt):
        """Recognise every page that has no text yet."""
        if not self.doc:
            self.announce("No document open")
            return
        if not self.doc.image_renderer:
            wx.MessageBox("OCR works on PDF files and images. This document already contains "
                          "text.", APP_NAME, wx.ICON_INFORMATION, self)
            return
        if not self.load_all_pages():
            return
        pages = [i for i, p in enumerate(self.doc.pages) if self._needs_ocr(p)]
        if not pages:
            self.announce("Every page already has text")
            return
        self.ocr_pages(pages, background=len(pages) > 1 and
                       bool(self.config["ocr"].get("background", True)))

    @staticmethod
    def _needs_ocr(page) -> bool:
        """No readable text of its own: no text layer, old-font text, or a scan whose text
        layer is only a page number or a watermark (the importer leaves those pages empty).
        A page OCR already read, even with no text found, is not read again."""
        return bool(page.needs_ocr or (not page.blocks and page.source != "ocr"))

    # ------------------------------------------------------------------
    # mouse wheel: keep scrolling past the end of a page to read the next one
    # ------------------------------------------------------------------
    def _scroll_at_edge(self, down: bool) -> bool:
        if not hasattr(wx, "Platform") or not wx.Platform.startswith("__WXMSW"):
            return False
        import ctypes

        class SCROLLINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("fMask", ctypes.c_uint),
                        ("nMin", ctypes.c_int), ("nMax", ctypes.c_int), ("nPage", ctypes.c_uint),
                        ("nPos", ctypes.c_int), ("nTrackPos", ctypes.c_int)]

        si = SCROLLINFO()
        si.cbSize = ctypes.sizeof(si)
        si.fMask = 0x17                                   # SIF_ALL
        hwnd = self.view.ctrl.GetHandle()
        if not ctypes.windll.user32.GetScrollInfo(hwnd, 1, ctypes.byref(si)):   # SB_VERT
            return True                                   # no scroll bar: the page fits
        if si.nMax - si.nMin + 1 <= int(si.nPage):
            return True
        if down:
            return si.nPos + int(si.nPage) >= si.nMax
        return si.nPos <= si.nMin

    def _on_wheel(self, evt):
        evt.Skip()                                        # normal, smooth scrolling first
        if not self.doc or not self.config["view"].get("wheel_turns_pages", True):
            return
        down = evt.GetWheelRotation() < 0
        now = time.monotonic()
        if not self._scroll_at_edge(down):
            self._wheel_edge = None
            return
        last = self._wheel_edge
        if last and last[0] == down and now - last[1] < 1.5 and last[2] >= 1:
            self._wheel_edge = None                       # second turn of the wheel at the edge
            if down and self.page_index < self.doc.page_count - 1:
                wx.CallAfter(self.go_to_page, self.page_index + 1, 0, True, True)
            elif not down and self.page_index > 0:
                wx.CallAfter(self._previous_page_at_end)
            return
        self._wheel_edge = (down, now, (last[2] + 1) if last and last[0] == down else 1)

    def _previous_page_at_end(self):
        self.go_to_page(self.page_index - 1, 10 ** 9, True, True)
        ctrl = self.view.ctrl
        ctrl.ShowPosition(ctrl.GetLastPosition())

    def _bind_editor(self, ctrl: wx.TextCtrl):
        ctrl.Bind(wx.EVT_KEY_UP, lambda e: (self.update_status(), e.Skip()))
        ctrl.Bind(wx.EVT_KEY_DOWN, self._on_editor_key)
        ctrl.Bind(wx.EVT_MOUSEWHEEL, self._on_wheel)
        ctrl.Bind(wx.EVT_LEFT_UP, lambda e: (wx.CallAfter(self.update_status), e.Skip()))
        ctxmenu.bind(ctrl, self.context_menu, run=self._when_view_free)
        ctrl.SetEditable(self.doc is not None and not self.view.placeholder)
        ctrl.SetFocus()

    def _on_editor_key(self, evt):
        if evt.GetKeyCode() == wx.WXK_ESCAPE:          # Escape: stop reading, else stop OCR
            if self.reader.active:
                self.reader.stop()
                return
            if self.ocr_thread and self.ocr_thread.is_alive() and not self._ocr_quiet:
                self.stop_ocr()
                return
        if self.reader.active and evt.GetKeyCode() not in (wx.WXK_SHIFT, wx.WXK_CONTROL,
                                                            wx.WXK_ALT, wx.WXK_F5):
            self.reader.stop()
        if self._arrow_page_turn(evt):
            return
        if (evt.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not evt.HasAnyModifiers()
                and self.doc and self.view.ctrl.IsEditable()):
            done = self.view.handle_enter()
            if done:
                if done != "bullet":
                    self.announce(done)
                self.update_status()
                return
        evt.Skip()

    def _arrow_page_turn(self, evt) -> bool:
        """Continuous reading: Down on the last line opens the next page, Up on the first
        line opens the previous page (at its last line). Optional (Preferences, General)."""
        key = evt.GetKeyCode()
        if (not self.doc or evt.HasAnyModifiers() or
                not self.config["general"].get("arrow_page_turn", True) or
                key not in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_NUMPAD_DOWN, wx.WXK_NUMPAD_UP)):
            return False
        ctrl = self.view.ctrl
        res = ctrl.PositionToXY(ctrl.GetInsertionPoint())
        y = res[-1] if isinstance(res, tuple) else 0          # visual (wrapped) line
        last = max(0, ctrl.GetNumberOfLines() - 1)
        down = key in (wx.WXK_DOWN, wx.WXK_NUMPAD_DOWN)
        if down and y >= last and self.page_index < self.doc.page_count - 1:
            self.go_to_page(self.page_index + 1, 0, read_line="first")
            return True
        if not down and y <= 0 and self.page_index > 0:
            self.go_to_page(self.page_index - 1, 10 ** 9, read_line="last")
            return True
        return False

    def _caret_line_text(self) -> str:
        """Text of the (visual) line the caret is on, as the screen reader would read it."""
        ctrl = self.view.ctrl
        res = ctrl.PositionToXY(ctrl.GetInsertionPoint())
        y = res[-1] if isinstance(res, tuple) else 0
        try:
            text = ctrl.GetLineText(max(0, y))
        except Exception:  # noqa: BLE001
            text = ""
        return text.strip()

    def _caret_to_last_line(self):
        ctrl = self.view.ctrl
        start = ctrl.XYToPosition(0, max(0, ctrl.GetNumberOfLines() - 1))
        if start >= 0:
            ctrl.SetInsertionPoint(start)
            ctrl.ShowPosition(start)

    def set_message(self, msg: str):
        self.SetStatusText(msg, 0)

    def announce(self, msg: str, interrupt: bool = True):
        if not wx.IsMainThread():                  # called from a worker thread
            wx.CallAfter(self.announce, msg, interrupt)
            return
        msg = tr(msg)
        log.debug("announce: %s", msg)
        self.set_message(msg)
        self.speaker.announce(msg, interrupt)

    def _on_desk_size(self, evt):
        """The sheet is as wide as about 90 characters of the text, in the middle of the
        window; in a narrow window it fills the width."""
        evt.Skip()
        sizer = self.view.ctrl.GetContainingSizer()
        item = sizer.GetItem(self.view.ctrl) if sizer else None
        if not item:
            return
        if self.page_image.IsShown():              # the page image and the text side by side
            item.SetBorder(self.FromDIP(12))
            return
        width = self.desk.GetClientSize().width
        sheet = int(self.FromDIP(640) * self.view.base_size / 14)
        item.SetBorder(max(self.FromDIP(12), (width - sheet) // 2))

    def _update_page_header(self):
        self._sync_page_image()
        if not self.doc:
            text = APP_NAME
        elif self.doc_mode:
            text = self.doc.title
        else:
            text = f"{self.doc.title}  ·  {self.page_name()}"
            if self.correcting:
                text += "  ·  " + tr("Corrected" if self.page_index in self._checked
                                     else "Not corrected yet")
        if self.page_header.GetLabel() != text:
            self.page_header.SetLabel(text.replace("&", "&&"))

    def update_title(self):
        self._update_page_header()
        if not self.doc:
            self.SetTitle(APP_NAME)
            return
        changed = self.docview.is_modified() if self.doc_mode else self.view.is_modified()
        mod = " *" if (self.doc.modified or changed) else ""
        if self.doc_mode:
            self.SetTitle(f"{self.doc.title}{mod} - {tr('Document view')} - {APP_NAME}")
            return
        self.SetTitle(f"{self.doc.title}{mod} - page {self.page_index + 1} of "
                      f"{self.doc.page_count} - {APP_NAME}")

    def page_name(self, i: int | None = None) -> str:
        i = self.page_index if i is None else i
        label = self.doc.pages[i].label if self.doc else ""
        base = f"Page {i + 1} of {self.doc.page_count}" if self.doc else ""
        return f"{base} (printed {label})" if label and label != str(i + 1) else base

    def update_status(self):
        if not self.doc:
            for i in (1, 2, 3):
                self.SetStatusText("", i)
            return
        if self.doc_mode:
            self.page_index = min(max(0, self.docview.page - 1), self.doc.page_count - 1)
            self.SetStatusText(tr("Document view") + ", " +
                               tr(f"Page {self.docview.page} of {self.docview.pages}"), 1)
            self.SetStatusText("", 2)
            self.SetStatusText(tr(self.docview.caret_info), 3)
            self.update_title()
            return
        self.SetStatusText(self.page_name(), 1)
        line, col = self.view.line_number()
        self.SetStatusText(f"Line {line}, column {col}", 2)
        blk = self.block_at_caret()
        extra = blk.describe() if blk else ""
        if self.ocr_thread and self.ocr_thread.is_alive():
            extra = "OCR running... " + extra
        elif self.doc.pages[self.page_index].source == "ocr":
            extra += " (OCR text)"
        if self.correcting:
            extra = (tr(f"Correcting: {len(self._checked)} of {self.doc.page_count} pages "
                        "corrected") + ". " + extra)
        self.SetStatusText(extra, 3)
        self.update_title()

    def block_at_caret(self) -> Block | None:
        if self.doc_mode:
            return None
        caret = self.view.caret()
        for s, e, i in self.view.spans:
            if s <= caret <= e and i < len(self.view.blocks):
                return self.view.blocks[i]
        return None

    def show_welcome(self):
        self.view.show_message(
            f"Welcome to {APP_NAME}.\nPress Ctrl+O to open a document, F1 for the user manual "
            "or Ctrl+F1 for keyboard shortcuts.")
        self.view.ctrl.SetEditable(False)
        self.update_title()
        self.update_status()

    # ==================================================================
    # document view (like Word)
    # ==================================================================
    DOC_VIEW_KINDS = ("docx", "rtf", "html", "md")

    def _doc_css(self) -> str:
        v = self.config["view"]
        fg, bg = self.view.colours()
        return theme_css(v.get("font_face", "Nirmala UI"), int(v.get("font_size", 14)),
                         fg.GetAsString(wx.C2S_HTML_SYNTAX), bg.GetAsString(wx.C2S_HTML_SYNTAX))

    def _doc_keys(self) -> list[str]:
        return sorted(k for k in self._accels if k and k not in NATIVE_KEYS)

    def on_doc_view(self, evt):
        item = self._items["Document view (like Word)"]
        if self.doc_mode:
            self.leave_doc_mode()
            self.announce(f"Page view. {self.page_name()}")
        elif self.enter_doc_mode():
            pass
        item.Check(self.doc_mode)

    def enter_doc_mode(self, announce: bool = True) -> bool:
        item = self._items.get("Document view (like Word)")
        if not self.doc:
            self.announce("No document open")
            item and item.Check(False)
            return False
        if self.doc.image_renderer:
            self.announce("The document view is for Word, RTF, HTML, Markdown and text files. "
                          "PDF files and images are read page by page.")
            item and item.Check(False)
            return False
        if not DocView.available():
            wx.MessageBox("The document view needs Microsoft Edge WebView2, which is part of "
                          "Windows 10 and 11. Install the WebView2 Runtime from Microsoft to use "
                          "it.", APP_NAME, wx.ICON_WARNING, self)
            item and item.Check(False)
            return False
        self.reader.stop()
        self.sync_page()
        if not self.load_all_pages():
            item and item.Check(False)
            return False
        blocks, starts = [], {}
        for pi, p in enumerate(rejoin_pages([p.blocks or [] for p in self.doc.pages], keep=True)):
            if p:
                starts.setdefault(len(blocks), pi + 1)
            blocks.extend(p)
        sample = " ".join(b.plain() for b in blocks)[:20000]
        from .ocr.indic import language_tag
        lang = self.config["export"].get("html_lang", "auto")
        if not lang or lang == "auto":
            lang = language_tag(sample)
        size = sum(len(b.plain()) for b in blocks)
        if size > 500_000:
            self.announce("Preparing the document view, please wait")
        try:
            with wx.BusyCursor():
                self.docview.load(blocks, lang, self._doc_keys(), self._doc_css(),
                                  self.doc.footnotes, starts)
                # a large document takes Edge longer: about 10 more seconds a megabyte
                ready = self.docview.wait_ready(timeout=min(180.0, 15.0 + size / 100_000))
        except Exception as exc:  # noqa: BLE001
            log.exception("document view failed")
            ready = False
            err = str(exc)
        else:
            err = "the document did not load in time"
        if not ready:
            self._when_back(wx.MessageBox,
                            f"The document view could not be shown ({err}). The page view is used.",
                            APP_NAME, wx.ICON_WARNING, self)
            self.docview.show(False)
            item and item.Check(False)
            return False
        self.doc_mode = True
        self.view.ctrl.Hide()
        self.docview.show(True)
        self.Layout()
        page = self.page_index                   # where the page view was
        self.docview.focus(start=page == 0)
        if page > 0:
            try:
                self._doc_go_page(page, announce=False)
            except RuntimeError:
                log.debug("document view: page %d not reached", page + 1, exc_info=True)
        item and item.Check(True)
        self.update_status()
        if announce:
            self.announce("Document view")
        return True

    def _on_activate(self, evt):
        """Back from another program (Alt+Tab, the taskbar): give the keyboard back to the
        document. The Edge control of the document view does not take it back by itself, so
        the window looked locked: keys went nowhere and the screen reader said nothing."""
        evt.Skip()
        if evt.GetActive():
            wx.CallAfter(self._back_in_program)

    def _on_activate_app(self, evt):
        evt.Skip()
        if evt.GetActive() and self:
            wx.CallAfter(self._back_in_program)

    def _back_in_program(self):
        """The user is back in Sharada Reader. A dialog that opened while another program was in
        front never got the focus, yet it blocks the main window: the window then took no keys
        and could not even be closed. Bring that dialog to the front; otherwise run what waited
        for the user (see _when_back) and give the keyboard back to the document."""
        if not self:
            return
        if winfocus.bring_forward_blocking_window(self.GetHandle()):
            return
        if self._on_return and self.IsActive():
            jobs, self._on_return = self._on_return, []
            for fn, args in jobs:
                wx.CallLater(400, fn, *args)
        self._restore_focus()

    def _when_back(self, fn, *args, attention: bool = True):
        """Run fn now when the user is in this window, otherwise when they come back to it.
        A dialog opened while another program is in front cannot take the focus and locks the
        main window, so messages the program shows by itself wait for the user."""
        app = wx.GetApp()
        if self.IsActive() and (app is None or app.IsActive()):
            fn(*args)
            return
        self._on_return.append((fn, args))
        if attention:
            try:
                self.RequestUserAttention()            # the taskbar button flashes
            except Exception:  # noqa: BLE001
                pass

    def _when_view_free(self, fn, *args, tries: int = 0):
        """Run fn once no call to the document view is waiting for its answer."""
        if not self:
            return
        if self.docview.busy and tries < 1200:
            wx.CallLater(50, self._when_view_free, fn, *args, tries=tries + 1)
            return
        fn(*args)

    def _guard_menus(self):
        """Bound last, so it is asked first (wx asks the latest binding first)."""
        self.Unbind(wx.EVT_MENU, handler=self._menu_guard)
        self.Bind(wx.EVT_MENU, self._menu_guard)

    def _menu_guard(self, evt):
        """A command that arrives while a call to the document view waits for its answer runs
        right after that answer. Run at once, its own call to the page could never be answered
        and the window froze for good."""
        if self.docview.busy:
            again = wx.CommandEvent(evt.GetEventType(), evt.GetId())
            again.SetInt(evt.GetInt())
            again.SetEventObject(self)
            wx.CallLater(50, self._when_view_free, wx.PostEvent, self.GetEventHandler(), again)
            return
        evt.Skip()

    def _on_destroy(self, evt):
        evt.Skip()
        if evt.GetEventObject() is self:
            self._freeze_watch.stop()
            if self._beat.IsRunning():
                self._beat.Stop()

    def _on_iconize(self, evt):
        """Restored from the taskbar: lay the window out again, redraw the document view (Edge
        may have stopped drawing it while the window was minimised) and give back the focus."""
        evt.Skip()
        if not evt.IsIconized():
            wx.CallAfter(self._after_restore)

    def _after_restore(self):
        if not self or self.IsIconized():
            return
        self.Layout()
        if self.doc_mode and self.docview.wv:
            self.docview.wv.Refresh()
        self._restore_focus()

    def _restore_focus(self):
        if not self or not self.IsActive() or wx.GetActiveWindow() not in (None, self):
            return                       # closed, or one of our dialogs has the focus
        if self.doc_mode and self.docview.shown:
            if self.docview.busy:
                # a script call is waiting for the page: calling the page again from inside
                # that wait never returns, so try again in a moment
                wx.CallLater(200, self._restore_focus)
                return
            # only the control gets the focus back: Edge puts it on the text where it was, with
            # the caret unchanged. No script call here: one made from this event can wait for
            # the page forever (the window then really was locked)
            self.docview.wv.SetFocus()
            return
        focus = wx.Window.FindFocus()
        if focus is None or focus is self or not self.IsDescendant(focus):
            self.view.ctrl.SetFocus()

    def leave_doc_mode(self, render: bool = True):
        if not self.doc_mode:
            return
        if render:
            self.sync_page()
        self.doc_mode = False
        self.docview.show(False)
        self.view.ctrl.Show()
        self.Layout()
        item = self._items.get("Document view (like Word)")
        if item:
            item.Check(False)
        if render and self.doc:
            # the page view opens at the page the caret was on in the document view
            page = max(0, min(self.docview.page - 1, self.doc.page_count - 1))
            self.page_index = page
            self.go_to_page(page, announce=False)
        self.view.ctrl.SetFocus()
        self.update_status()

    def _doc_go_page(self, index: int, announce: bool = True):
        """Pages in the document view: the marks where the document's pages start."""
        n = self.docview.pages
        index = max(0, min(index, n - 1))
        got = self.docview.call("goPage", index + 1) or 1
        self.docview.page = got
        self.page_index = min(got - 1, self.doc.page_count - 1)
        self.update_status()
        if announce:
            line = self.docview.call("firstLine") or ""
            self.announce(f"Page {got} of {n}" + (f". {line}" if line else ""))

    def _text_view_only(self, why: str = "") -> bool:
        """In the document view, commands that work on pages say how to get to them."""
        if not self.doc_mode:
            return False
        self.announce((tr(why) + " " if why else "") +
                      tr("This works in the page view: press Ctrl+Shift+E."))
        return True

    def _edit(self, cmd: str):
        if self.doc_mode:
            self.docview.call("edit", cmd)
            self.update_title()
            return
        ctrl = self.view.ctrl
        {"undo": ctrl.Undo, "redo": ctrl.Redo, "cut": ctrl.Cut, "copy": ctrl.Copy,
         "selectall": ctrl.SelectAll}[cmd]()

    def _on_doc_message(self, msg: dict):
        t = msg.get("t")
        if t == "key":
            k = msg.get("k", "")
            if k == "Esc":
                if self.ocr_thread and self.ocr_thread.is_alive() and not self._ocr_quiet:
                    self.stop_ocr()
                return
            cmd = self._accels.get(k)
            if cmd:
                evt = wx.CommandEvent(wx.wxEVT_MENU, cmd)
                evt.SetEventObject(self)
                wx.PostEvent(self.GetEventHandler(), evt)
        elif t == "menu":
            wx.CallAfter(self._open_menu, msg.get("k", ""))
        elif t == "ctx":
            wx.CallAfter(self._when_view_free, self._open_doc_menu)
        elif t == "say":
            self.announce(msg.get("text", ""))
        elif t == "caret":
            if self.doc_mode:
                self.update_status()
        elif t == "dirty":
            self.update_title()
        elif t == "open":
            wx.CallAfter(self._when_view_free, self.open_path, msg.get("path", ""))

    def _open_menu(self, key: str):
        """Alt, F10 or Alt+letter pressed in the document view: open the menu bar (the Edge
        control keeps these keys from Windows)."""
        try:
            import ctypes
            self.SetFocus()
            ctypes.windll.user32.PostMessageW(self.GetHandle(), 0x0112, 0xF100,   # SC_KEYMENU
                                              ord(key.lower()) if key else 0)
        except Exception:  # noqa: BLE001
            log.debug("could not open the menu", exc_info=True)

    # ==================================================================
    # opening and closing
    # ==================================================================
    def on_open(self, evt):
        start = os.path.dirname(self.config["general"]["recent_files"][0]) \
            if self.config["general"]["recent_files"] else ""
        with wx.FileDialog(self, "Open document", defaultDir=start, wildcard=open_wildcard(self.config),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self.open_path(d.GetPath())

    def on_camera_scan(self, evt=None):
        """File, Scan with camera: photos of pages become one image file that is opened and read."""
        from .dialogs import CameraScanDialog
        dlg = CameraScanDialog(self, self.config, self.announce)
        try:
            ok = dlg.ShowModal() == wx.ID_OK and dlg.result
            path = dlg.result
        finally:
            dlg.Destroy()
        if ok:
            self.open_path(path, check_type=False)     # also when images are off in File types

    def on_recent(self, evt):
        path = self.history.GetHistoryFile(evt.GetId() - wx.ID_FILE1)
        if not os.path.exists(path):
            wx.MessageBox(f"The file no longer exists:\n{path}", APP_NAME, wx.ICON_WARNING, self)
            self.history.RemoveFileFromHistory(evt.GetId() - wx.ID_FILE1)
            self._store_history()
            return
        self.open_path(path)

    def on_clear_recent(self, evt):
        while self.history.GetCount():
            self.history.RemoveFileFromHistory(0)
        self._store_history()

    def _store_history(self):
        self.config["general"]["recent_files"] = [self.history.GetHistoryFile(i)
                                                  for i in range(self.history.GetCount())]
        self.config.save()

    def _password(self, wrong: bool = False):
        ask = tr("This PDF is protected. Enter the password:")
        if wrong:
            ask = tr("That password does not open this PDF.") + " " + ask
        with wx.PasswordEntryDialog(self, ask, tr("Password required")) as d:
            return d.GetValue() if d.ShowModal() == wx.ID_OK else None

    def _remembered_place(self, doc) -> tuple[int, int]:
        """(page, caret) where this document was closed, or its start."""
        if self.config["general"].get("restore_position", True):
            pos = self.config["general"]["positions"].get(doc.path)
            if pos and 0 <= pos[0] < doc.page_count:
                return pos[0], pos[1]
        return 0, 0

    def _read_document(self, path: str, password, progress, cancel):
        """All that takes time when a document is opened, in a thread of its own: the file, the
        page that is shown first and the pages OCR has read before. -> (doc, its saved OCR)."""
        doc = load_document(path, self.config, None, progress, cancel, password)
        try:
            saved = self._saved_ocr(doc)
            page = self._remembered_place(doc)[0]
            if page < doc.page_count and page not in saved[1]:
                try:
                    doc.ensure_page(page)
                except Exception:  # noqa: BLE001 - go_to_page tells it
                    log.debug("page %d not read", page + 1, exc_info=True)
            if cancel.is_set():
                raise OpenCancelled("opening stopped")
        except BaseException:
            doc.close()
            raise
        return doc, saved

    def open_path(self, path: str, check_type: bool = True):
        if check_type and not is_supported(path, self.config):
            group = group_of(path)
            if group is not None or not is_supported("x.txt", self.config):
                what = tr(group_label(group) if group else "Other files")
                wx.MessageBox(os.path.basename(path) + "\n\n" + what + ": " + tr(
                    "Sharada Reader does not open this file type. You can turn it on in Tools, "
                    "Preferences, File types."), APP_NAME, wx.ICON_INFORMATION, self)
                return
            if wx.MessageBox(f"{os.path.basename(path)} is not a known document type. Try to open "
                             "it as text?", APP_NAME, wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
        if self.doc and not self.close_document():
            return
        name = os.path.basename(path)
        password = None
        try:
            self.set_message(f"Opening {name}...")
            while True:
                # every document is read in the background: a large file keeps the window
                # answering (Windows would call it "not responding" and a screen reader would
                # lose it), and after a second a window shows how far it has got, with a Stop
                # button
                try:
                    doc, saved = run_with_progress(
                        self, "Opening document", f"Opening {name}...",
                        lambda progress, cancel: self._read_document(path, password, progress, cancel),
                        delay=1.0, percent=True)
                    break
                except PasswordNeeded as exc:
                    password = self._password(exc.wrong)
                    if password is None:
                        raise OpenCancelled() from None
        except OpenCancelled:
            self.set_message("Opening cancelled")
            return
        except DocumentError as exc:
            wx.MessageBox(str(exc), "Cannot open document", wx.ICON_ERROR, self)
            self.set_message("")
            return
        self.doc = doc
        self.correcting, self._checked, self._correct_at = False, set(), None
        self._check_correct_item()
        remembered, left = self._open_ocr_store(doc, saved)
        correct_at = None
        if self._ocr_store:
            self._checked = self._ocr_store.checked()
            correct_at = self._ocr_store.correcting_at()
        if doc.kind in exporters.SOURCE_FORMATS:      # Ctrl+S saves into the file itself
            doc.save_path, doc.save_format = doc.path, exporters.SOURCE_FORMATS[doc.kind]
        self._auto_ocr_warned = False
        reset_book_memory()                   # new book: detect its language and headers afresh
        self.config.add_recent(doc.path)
        self.history.AddFileToHistory(doc.path)
        self.config.save()
        page, caret = self._remembered_place(doc)
        n = len(doc.footnotes)
        notes = (f" {n} footnote{'s' if n != 1 else ''}: F8 reads the one at the cursor, "
                 "Ctrl+F8 lists them." if n else "")
        self.page_index = page
        self.go_to_page(page, caret, announce=False)
        p = doc.pages[self.page_index]
        msg = f"Opened {doc.title}. {doc.page_count} page{'s' if doc.page_count != 1 else ''}."
        if page:
            msg += f" Continuing at page {page + 1}."
        if p.needs_ocr:
            msg += " This page has no text."
        self.announce(msg + notes)
        if left:
            self.announce(f"Recognition of {left} page(s) was stopped earlier. Press "
                          "Ctrl+Alt+Shift+O to continue it.", interrupt=False)
        elif remembered:
            self.announce(f"{remembered} page(s) recognised earlier are ready.", interrupt=False)
        if correct_at is not None:
            self.announce(f"Correcting was stopped at page {correct_at + 1}, {len(self._checked)} "
                          f"of {doc.page_count} pages corrected. Press Ctrl+Alt+K to go on.",
                          interrupt=False)

    def _saved_ocr(self, doc) -> tuple:
        """(the store of a book's recognised pages or None, {page index: blocks})."""
        if not (doc.image_renderer and doc.path and doc.page_count and
                self.config["ocr"].get("remember_pages", True)):
            return None, {}
        from . import ocrstore
        try:
            store = ocrstore.BookStore(doc.path, doc.page_count)
            return store, store.pages()
        except Exception:  # noqa: BLE001 - the book opens without its saved OCR
            log.debug("saved OCR not read", exc_info=True)
            return None, {}

    def _open_ocr_store(self, doc, found) -> tuple[int, int]:
        """A scanned book opened again: the pages OCR read before (kept on disk) are there at
        once. Returns (pages remembered, pages a stopped recognition still has to read)."""
        store, saved = found
        self._ocr_store = store
        if store is None:
            return 0, 0
        if not getattr(self, "_ocr_tidied", False):   # once a session: forget very old books
            self._ocr_tidied = True
            from . import ocrstore
            threading.Thread(target=ocrstore.tidy, name="ocr-tidy", daemon=True).start()
        for i, blocks in saved.items():
            page = doc.pages[i]
            page.blocks, page.source, page.needs_ocr, page.garbled = blocks, "ocr", False, False
            page.recognised = True
        store.touch()
        left = [i for i in store.paused() if i not in saved]
        return len(saved), len(left)

    def continue_ocr(self):
        """Recognise the pages left when recognition was stopped (also in an earlier session);
        with none left: every page that still has no text."""
        if not self.doc:
            self.announce("No document open")
            return
        if self.ocr_thread and self.ocr_thread.is_alive() and not self._ocr_quiet:
            self.announce("Recognition is already running")
            return
        left = []
        if self._ocr_store:
            left = [i for i in self._ocr_store.paused()
                    if i < self.doc.page_count and self.doc.pages[i].source != "ocr"]
        if not left:
            self.on_ocr_all(None)
            return
        self.ocr_pages(left, background=len(left) > 1 and
                       bool(self.config["ocr"].get("background", True)))

    def close_document(self) -> bool:
        if not self.doc:
            return True
        self.reader.stop()
        if self.ocr_thread and self.ocr_thread.is_alive():
            if not self._ocr_quiet and wx.MessageBox(
                    "OCR is still running. Stop it and close the document? The pages left can "
                    "be recognised when you open it again (OCR, Continue recognition).", APP_NAME,
                    wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return False
            if not self._ocr_quiet:
                self._remember_ocr_left()
            self._ocr_pending = None
            self.ocr_cancel.set()
            self.ocr_thread.join(0.2)          # a page half read is finished by itself, see below
        try:
            self.sync_page()
        except RuntimeError:
            log.warning("closing: the document view did not give its text", exc_info=True)
            if wx.MessageBox("The document view does not answer, so its latest changes cannot be "
                             "read. Close the document anyway?", APP_NAME,
                             wx.YES_NO | wx.ICON_WARNING, self) != wx.YES:
                return False
        if self.doc.modified:
            ocr = any(p.source == "ocr" for p in self.doc.pages)
            what = "the recognised text of" if ocr else "the changes to"
            ans = wx.MessageBox(f"Save {what} '{self.doc.title}'?", APP_NAME,
                                wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION, self)
            if ans == wx.CANCEL:
                return False
            if ans == wx.YES and not self.save():
                return False
        if self.correcting:                    # the corrections are kept: go on later there
            self._remember_correcting_place()
            self.correcting = False
            self._check_correct_item()
        if not self.doc_mode:
            self.config["general"]["positions"][self.doc.path] = [self.page_index,
                                                                  self.view.caret()]
        elif self.doc.page_count:              # the document view: the page of the caret
            self.config["general"]["positions"][self.doc.path] = [
                max(0, min(self.docview.page - 1, self.doc.page_count - 1)), 0]
        self.config.save()
        self._leave_ocr()
        doc, self.doc = self.doc, None
        # the picture of a page may still be made for OCR: the window does not wait for that
        closing = threading.Thread(target=doc.close, name="close-document", daemon=True)
        closing.start()
        closing.join(0.5)
        self.page_index = 0
        self._checked, self._correct_at = set(), None
        if self.doc_mode:
            self.leave_doc_mode(render=False)
        self.docview.close()
        self.show_welcome()
        self.set_message("Document closed")
        return True

    def _leave_ocr(self):
        """The document closes while a page is still being recognised (Chrome's OCR and the
        online services cannot be stopped in the middle of one): the window used to wait for
        it, up to half a minute. The page is finished in the background and its text dropped."""
        if self.ocr_progress:
            self.ocr_progress.Destroy()
            self.ocr_progress = None
        self.ocr_thread = self._ocr_working_on = self._ocr_pending = None
        self.ocr_cancel = None
        self._ocr_quiet = self._ocr_background = False
        with self._ocr_lock:
            self._ocr_queue = []

    def on_close(self, evt):
        if self.docview.busy and evt.CanVeto():
            # a call to the document view waits for its answer (at most a minute, and the
            # window keeps working meanwhile): close as soon as it has it
            evt.Veto()
            wx.CallLater(150, self._when_view_free, self.Close)
            return
        if not self.close_document() and evt.CanVeto():
            evt.Veto()
            return
        self.reader.stop()
        self.config.save()
        from .ocr.screenai import ScreenAi
        ScreenAi.stop()                            # helper process of Chrome's OCR
        self.docview.shutdown()
        for f in self._image_frames:
            if f:
                f.Destroy()
        self.Destroy()

    # ==================================================================
    # pages
    # ==================================================================
    def sync_page(self):
        """Store the editor's changes into the document."""
        if self.doc and self.doc_mode:
            if self.docview.is_modified():
                blocks = self.docview.blocks()
                size = int(self.config["general"].get("page_chars", 4000))
                self.doc.pages = make_pages(blocks, size, "edited")
                self.page_index = 0
                self.doc.modified = True
                self.docview.mark_clean()
            return
        if not self.doc or self.view.placeholder:
            return
        if self.view.is_modified():
            blocks, spans = self.view.to_blocks()
            page = self.doc.pages[self.page_index]
            if blocks and page.blocks and blocks[0].kind == page.blocks[0].kind:
                # what is before the first line of the page is not in the text control: the blank
                # lines there, a section break, the paragraph or list the page goes on with
                was = page.blocks[0]
                blocks[0].gap, blocks[0].section = was.gap, was.section
                blocks[0].join = was.join
                if was.number < 0:                 # a numbered list that goes on from that page
                    blocks[0].number = -abs(blocks[0].number or was.number)
            page.blocks = blocks
            page.source = "edited"
            self.view.blocks, self.view.spans = blocks, spans
            self.doc.modified = True
            self.view.mark_clean()
            if page.recognised and self._ocr_store:
                # a corrected OCR page is kept with the recognised pages: correcting can stop
                # here and go on after the book is closed, even when it is not saved as a file
                self._ocr_store.save_page(self.page_index, blocks)

    def render_current(self, caret: int = 0):
        page = self.doc.ensure_page(self.page_index)
        # every document shows its line breaks as lines and its blank lines as empty lines;
        # in a text file every line up to a blank line is one paragraph
        self.view.plain_lines = self.doc.kind == "txt"
        if page.blocks:
            self.view.render(page.blocks)
            self.view.ctrl.SetEditable(True)
        else:
            if page.garbled:
                msg = ("The text of this page is typed in an old non-Unicode font (for example "
                       "Nudi, Baraha or Kruti Dev) and cannot be read directly. Press Ctrl+Shift+O "
                       "to recognise it with OCR.")
            else:
                msg = "This page has no text."
                if page.has_image:
                    msg += (" It is probably a scanned image. Press Ctrl+Shift+O to recognise "
                            "the text (OCR).")
            self.view.show_message(msg)
            self.view.ctrl.SetEditable(False)
        self.view.set_caret(caret)

    def go_to_page(self, index: int, caret: int = 0, announce: bool = True,
                   by_wheel: bool = False, read_line: str | None = None):
        """read_line "first" / "last": the page was reached with the arrow keys; the caret goes
        to that line and the line is spoken after the page number. The key press was used for
        the page turn, so the screen reader itself does not read the new line."""
        if not self.doc:
            return
        if self.doc_mode:
            return self._doc_go_page(index, announce)
        wanted, old = index, self.page_index
        index = max(0, min(index, self.doc.page_count - 1))
        if self.reader.active and not self.reader.turning:
            self.reader.stop()
        self.sync_page()
        moved = index != old
        self.page_index = index
        try:
            with wx.BusyCursor():
                self.render_current(caret)
        except Exception as exc:
            log.exception("could not load page %d", index + 1)
            self.view.show_message(f"Page {index + 1} could not be read: {exc}")
        page = self.doc.pages[index]
        if read_line == "last":
            self._caret_to_last_line()
        self.update_status()
        line = ""
        if read_line and not self.view.placeholder:
            line = self._caret_line_text() or tr("blank")
        if line and not self.config["view"].get("announce_page_changes", True):
            self.speaker.announce(line, True)
        next_up = bool(page.needs_ocr and self._ocr_background and self._ocr_first(index))
        if announce and self.config["view"].get("announce_page_changes", True):
            msg = self.page_name()                     # just the result: "Page 5 of 20"
            if not moved and wanted > index:
                msg += ", last page"
            elif not moved and wanted < index:
                msg += ", first page"
            if page.needs_ocr and self._ocr_working_on == index:
                msg += ". Recognising the text, please wait"
            elif next_up:
                msg += ". Recognising this page next, please wait"
            elif page.needs_ocr:
                msg += ". No text on this page"
            n = self._notes_on_page()
            if n:
                msg += f", {n} footnote{'s' if n != 1 else ''}"
            self.announce(msg)
            if line:                                   # then the line, as NVDA would read it
                self.speaker.announce(line, False)
        wheel_ocr = by_wheel and self.config["ocr"].get("ocr_on_scroll", True)
        if page.needs_ocr and page.has_image and (self._auto_ocr_on() or wheel_ocr or
                                                  self.correcting):
            if not (self.ocr_thread and self.ocr_thread.is_alive()):
                wx.CallAfter(self.ocr_pages, [index], True)
        elif not page.needs_ocr:
            wx.CallAfter(self._ocr_next_page)

    def _auto_ocr_on(self) -> bool:
        """Recognise pages without text by themselves? (images: Preferences, Images)"""
        if self.doc and self.doc.kind == "image":
            return bool(self.config["images"].get("auto_ocr", True))
        return bool(self.config["general"].get("auto_ocr_empty_pages"))

    def on_goto_page(self, evt):
        if not self.doc:
            return
        n = self.docview.pages if self.doc_mode else self.doc.page_count
        with wx.TextEntryDialog(self, f"Page number (1 to {n}):", "Go to page",
                                str(self.page_index + 1)) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            val = d.GetValue().strip()
        target = None
        if val.isdigit():
            target = int(val) - 1
        else:   # printed page label, e.g. "iv"
            target = next((i for i, p in enumerate(self.doc.pages) if p.label == val), None)
        if self.doc_mode and target is None and val.isdigit():
            target = int(val) - 1
        if target is None or not 0 <= target < n:
            wx.MessageBox(f"Enter a page number between 1 and {n}.", "Go to page", wx.ICON_WARNING, self)
            return
        self.go_to_page(target)

    def on_goto_line(self, evt):
        if self._text_view_only():
            return
        value = self.view.value()
        total = value.count("\n") + 1
        cur, _ = self.view.line_number()
        with wx.TextEntryDialog(self, f"Line number (1 to {total}):", "Go to line", str(cur)) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            val = d.GetValue().strip()
        if not val.isdigit() or not 1 <= int(val) <= total:
            wx.MessageBox(f"Enter a line number between 1 and {total}.", "Go to line",
                          wx.ICON_WARNING, self)
            return
        pos = 0
        for _ in range(int(val) - 1):
            pos = value.find("\n", pos) + 1
        self.view.set_caret(pos)
        self.update_status()
        s, e = self.view.line_bounds(pos)
        self.announce(f"Line {val}. {value[s:e][:200]}")

    # ==================================================================
    # structural navigation
    # ==================================================================
    def _describe(self, b: Block) -> str:
        if b.kind == TABLE:
            first = " | ".join(b.rows[0]) if b.rows else ""
            return f"{b.describe()}. {first}"
        if b.kind == HEADING:
            return f"Heading level {b.level}. {b.text}"
        if b.kind == LIST_ITEM:
            return f"List item. {b.text[:300]}"
        return b.text[:300]

    def next_element(self, kind: str, backward: bool = False, level: int | None = None,
                     list_start: bool = False):
        if not self.doc:
            return
        if self.doc_mode:
            sel = {HEADING: f"h{level}" if level else "h1,h2,h3,h4,h5,h6", TABLE: "table",
                   LIST_ITEM: "ul,ol", PARAGRAPH: "p:not(.blank)"}.get(kind, "p:not(.blank)")
            found = self.docview.call("next", sel, backward)
            if found:
                self.announce(found)
                self.update_status()
                return
            names = {HEADING: "heading", TABLE: "table", LIST_ITEM: "list", PARAGRAPH: "paragraph"}
            what = names.get(kind, "element") + (f" at level {level}" if level else "")
            self.announce(f"No {'previous' if backward else 'next'} {what}")
            wx.Bell()
            return
        self.view.refresh_structure()

        def matches(blocks, i):
            b = blocks[i]
            if b.kind != kind or (level is not None and b.level != level):
                return False
            if list_start and i > 0 and blocks[i - 1].kind == LIST_ITEM:
                return False
            return True

        caret = self.view.caret()
        spans, blocks = self.view.spans, self.view.blocks
        if not backward:
            for s, e, i in spans:
                if s > caret and matches(blocks, i):
                    return self._land(self.page_index, s, blocks[i])
            pages = range(self.page_index + 1, self.doc.page_count)
        else:
            cur = next((s for s, e, i in spans if s <= caret <= e), caret)
            for s, e, i in reversed(spans):
                if s < cur and matches(blocks, i):
                    return self._land(self.page_index, s, blocks[i])
            pages = range(self.page_index - 1, -1, -1)
        with wx.BusyCursor():
            for p in pages:
                pb = self.doc.ensure_page(p).blocks or []
                offs = display_offsets(pb)
                order = range(len(pb)) if not backward else range(len(pb) - 1, -1, -1)
                for i in order:
                    if matches(pb, i):
                        self.go_to_page(p, offs[i], announce=False)
                        return self._land(p, offs[i], pb[i], new_page=True)
        names = {HEADING: "heading", TABLE: "table", LIST_ITEM: "list", PARAGRAPH: "paragraph"}
        what = names.get(kind, "element") + (f" at level {level}" if level else "")
        self.announce(f"No {'previous' if backward else 'next'} {what}")
        wx.Bell()

    def table_move(self, rows: int, cols: int):
        """Ctrl+Alt+arrows in a table: go to the next cell and say it, with the column's header
        (the first row) when moving along a row."""
        if not self.doc or self.doc_mode:
            return
        self.view.refresh_structure()
        cell = self.view.table_cell()
        if not cell:
            self.announce("Not in a table")
            return
        block, row, col, _rows, _cols = cell
        row, col = row + rows, col + cols
        if not self.view.go_to_cell(block, row, col):
            self.announce("Edge of the table")
            wx.Bell()
            return
        text = self.view.cell_text(block, row, col) or "blank"
        if cols:
            header = self.view.cell_text(block, 0, col) if row else ""
            self.announce(f"{header}, column {col + 1}: {text}" if header
                          else f"Column {col + 1}: {text}")
        else:
            self.announce(f"Row {row + 1}: {text}")
        self.update_status()

    def _land(self, page: int, offset: int, block: Block, new_page: bool = False):
        self.view.set_caret(offset)
        self.update_status()
        prefix = f"Page {page + 1}. " if new_page else ""
        self.announce(prefix + self._describe(block))

    def element_entries(self, kind: str, whole: bool):
        if not self.doc:
            return []
        self.sync_page()
        if kind == "K":
            return [(f"{name} (page {p + 1})", (p, off)) for p, off, name in self._bookmarks()]
        pages = range(self.doc.page_count) if whole else [self.page_index]
        if whole and not self.load_all_pages():
            pages = [self.page_index]
        out = []
        for p in pages:
            blocks = self.doc.pages[p].blocks or []
            offs = display_offsets(blocks)
            for i, b in enumerate(blocks):
                if b.kind != kind:
                    continue
                if kind == LIST_ITEM and i > 0 and blocks[i - 1].kind == LIST_ITEM:
                    continue
                if kind == HEADING:
                    label = f"{'  ' * (b.level - 1)}Level {b.level}: {b.text[:100]}"
                elif kind == TABLE:
                    first = ", ".join(b.rows[0])[:80] if b.rows else ""
                    label = f"Table, {len(b.rows or [])} rows: {first}"
                else:
                    label = b.text[:100]
                if whole:
                    label += f"  (page {p + 1})"
                out.append((label, (p, offs[i])))
        return out

    def on_elements(self, evt, kind="H"):
        if not self.doc or self._text_view_only(
                "In the document view, use NVDA's elements list: NVDA+F7."):
            return
        dlg = ElementsDialog(self, self.element_entries, kind)
        if dlg.ShowModal() == wx.ID_OK and dlg.target:
            p, off = dlg.target
            dlg.Destroy()
            self.go_to_page(p, off, announce=False)
            blk = self.block_at_caret()
            self.announce(f"Page {p + 1}. " + (self._describe(blk) if blk else ""))
        else:
            dlg.Destroy()

    def load_all_pages(self) -> bool:
        missing = [i for i, p in enumerate(self.doc.pages) if p.blocks is None]
        if not missing:
            return True
        if len(missing) <= 15:
            with wx.BusyCursor():
                for i in missing:
                    self.doc.ensure_page(i)
            return True
        doc = self.doc

        def work(progress, cancel):
            for k, i in enumerate(missing):
                if cancel.is_set():
                    return False
                progress(k, len(missing), "Reading pages")
                doc.ensure_page(i)
            return True

        try:
            return bool(run_with_progress(self, "Reading document", "Reading pages", work))
        except Exception as exc:
            wx.MessageBox(str(exc), APP_NAME, wx.ICON_ERROR, self)
            return False

    def on_where_am_i(self, evt):
        if not self.doc:
            self.announce("No document open")
            return
        if self.doc_mode:
            w = self.docview.call("where") or {}
            page = self.docview.call("pageAt") or 1
            msg = (f"{self.doc.title}. {tr('Document view')}, "
                   f"{tr(f'Page {page} of {self.docview.pages}')}.")
            if w.get("d"):
                msg += f" {tr(w['d'])}."
            if w.get("heading"):
                msg += f" Under heading: {w['heading']}."
            self.announce(msg)
            return
        self.view.refresh_structure()
        line, col = self.view.line_number()
        caret = self.view.caret()
        blk = self.block_at_caret()
        heading = None
        for s, e, i in self.view.spans:
            if s <= caret and self.view.blocks[i].kind == HEADING:
                heading = self.view.blocks[i]
        msg = f"{self.doc.title}. {self.page_name()}. Line {line}, column {col}."
        if blk:
            msg += f" In {blk.describe().lower()}."
        if heading:
            msg += f" Under heading: {heading.text[:120]}."
        if self.doc.pages[self.page_index].source == "ocr":
            msg += " Text from OCR."
        if self.ocr_progress_text():
            msg += " " + self.ocr_progress_text()
        self.announce(msg)
        if not self.speaker.screen_reader() and not self.config["speech"].get("self_voicing"):
            wx.MessageBox(msg, "Where am I", wx.ICON_INFORMATION, self)

    # ==================================================================
    # footnotes: a reference is "[label]" in the text, the notes are kept with the document
    # ==================================================================
    def _notes_on_page(self) -> int:
        if not self.doc or self.doc_mode or self.view.placeholder:
            return 0
        known = self.doc.notes_for(self.page_index)
        return len({lab for _, _, lab in note_refs(self.view.value(), known)}) if known else 0

    def _say_note(self, label: str, known: dict, prefix: str = ""):
        text = known.get(label, "")
        msg = f"{prefix}{tr('Footnote')} {label}: {text}"
        self.announce(msg)
        if not self.speaker.screen_reader() and not self.config["speech"].get("self_voicing"):
            TextInfoDialog(self, f"{tr('Footnote')} {label}", text).ShowModal()

    def _no_notes(self) -> bool:
        if self.doc and (self.doc.has_notes() or not self.load_all_pages() or
                         self.doc.has_notes()):
            return False
        self.announce("This document has no footnotes")
        return True

    def next_note(self, backward: bool):
        if not self.doc or (not self.doc.has_notes() and self.doc.image_renderer is None
                            and self._no_notes()):
            return
        if self.doc_mode:
            found = self.docview.call("next", "sup.fn", backward)
            if found:
                label = found.strip("[]")
                self._say_note(label, self.doc.footnotes)
                return
        else:
            value, caret = self.view.value(), self.view.caret()
            known = self.doc.notes_for(self.page_index)
            refs = note_refs(value, known)
            hit = ([r for r in refs if r[0] > caret][:1] if not backward else
                   [r for r in refs if r[0] < caret][-1:])
            if hit:
                self.view.set_caret(hit[0][0])
                self.update_status()
                return self._say_note(hit[0][2], known)
            pages = (range(self.page_index + 1, self.doc.page_count) if not backward else
                     range(self.page_index - 1, -1, -1))
            with wx.BusyCursor():
                for p in pages:
                    blocks = self.doc.ensure_page(p).blocks or []
                    known = self.doc.notes_for(p)
                    refs = note_refs(page_display_text(blocks), known) if known else []
                    if refs:
                        s, _, label = refs[0] if not backward else refs[-1]
                        self.go_to_page(p, s, announce=False)
                        return self._say_note(label, known, f"{self.page_name()}. ")
        self.announce(f"No {'previous' if backward else 'next'} footnote")
        wx.Bell()

    def on_read_note(self, evt):
        if not self.doc:
            return
        if self.doc_mode:
            label = self.docview.call("noteAt") or ""
            if label and label in self.doc.footnotes:
                return self._say_note(label, self.doc.footnotes)
        else:
            known = self.doc.notes_for(self.page_index)
            value, caret = self.view.value(), self.view.caret()
            s, e = self.view.line_bounds(caret)
            refs = [r for r in note_refs(value[s:e], known)] if known else []
            if refs:
                before = [r for r in refs if r[0] + s <= caret]
                return self._say_note((before[-1] if before else refs[0])[2], known)
        self.announce("No footnote reference here. Ctrl+Alt+F goes to the next one.")

    def on_notes_list(self, evt):
        if not self.doc:
            return
        self.sync_page()
        if not self.load_all_pages():
            return
        notes = self.doc.all_notes()
        if not notes:
            self.announce("This document has no footnotes")
            wx.MessageBox(tr("This document has no footnotes"), APP_NAME, wx.ICON_INFORMATION, self)
            return
        labels = []
        for p, _, label, text in notes:
            where = "" if self.doc_mode or p < 0 else f"  ({tr('page')} {p + 1})"
            labels.append(f"[{label}] {text[:160]}{where}")
        dlg = ChoiceListDialog(self, tr("Footnotes"), tr("&Footnotes:"), labels)
        ok = dlg.ShowModal() == wx.ID_OK and 0 <= dlg.selection < len(notes)
        sel = dlg.selection
        dlg.Destroy()
        if not ok:
            return
        p, offset, label, text = notes[sel]
        if self.doc_mode:
            self.docview.call("goNote", label)
            self.docview.focus()
            self._say_note(label, self.doc.footnotes)
        elif p >= 0:
            self.go_to_page(p, offset, announce=False)
            self._say_note(label, self.doc.notes_for(p), f"{self.page_name()}. ")
        else:
            self._say_note(label, self.doc.footnotes)

    # ==================================================================
    # bookmarks
    # ==================================================================
    def _bookmarks(self) -> list:
        if not self.doc:
            return []
        bm = self.config["general"]["bookmarks"].setdefault(self.doc.path, [])
        bm.sort(key=lambda b: (b[0], b[1]))
        return bm

    def on_toggle_bookmark(self, evt):
        if not self.doc or self._text_view_only():
            return
        caret = self.view.caret()
        s, e = self.view.line_bounds(caret)
        bms = self._bookmarks()
        for b in bms:
            if b[0] == self.page_index and s <= b[1] <= e:
                bms.remove(b)
                self.config.save()
                self.announce("Bookmark removed")
                return
        name = self.view.value()[s:e].strip()[:60] or f"Page {self.page_index + 1}"
        bms.append([self.page_index, s, name])
        self.config.save()
        self.announce(f"Bookmark added: {name}")

    def next_bookmark(self, backward: bool):
        if not self.doc or self._text_view_only():
            return
        bms = self._bookmarks()
        if not bms:
            self.announce("No bookmarks. Press Ctrl+F2 to add one.")
            return
        here = (self.page_index, self.view.caret())
        if backward:
            cands = [b for b in bms if (b[0], b[1]) < (here[0], self.view.line_bounds()[0])]
            target = cands[-1] if cands else bms[-1]
        else:
            cands = [b for b in bms if (b[0], b[1]) > here]
            target = cands[0] if cands else bms[0]
        if target[0] != self.page_index:
            self.go_to_page(target[0], target[1], announce=False)
        else:
            self.view.set_caret(target[1])
        self.update_status()
        self.announce(f"Bookmark: {target[2]}, page {target[0] + 1}")

    def on_bookmarks(self, evt):
        if not self.doc or self._text_view_only():
            return
        bms = self._bookmarks()
        labels = [f"{b[2]} (page {b[0] + 1})" for b in bms]

        def delete(i):
            del bms[i]
            self.config.save()

        dlg = ChoiceListDialog(self, "Bookmarks", "&Bookmarks:", labels, delete)
        if dlg.ShowModal() == wx.ID_OK and 0 <= dlg.selection < len(bms):
            b = bms[dlg.selection]
            self.go_to_page(b[0], b[1], announce=False)
            self.announce(f"Bookmark: {b[2]}, page {b[0] + 1}")
        dlg.Destroy()

    # ==================================================================
    # find and replace
    # ==================================================================
    def _find_flags(self) -> int:
        st = self.find_state
        f = 0
        if st.match_case:
            f |= native.FIND_MATCH_CASE
        if st.whole_word:
            f |= native.FIND_WHOLE_WORD
        if st.wildcard:
            f |= native.FIND_WILDCARD
        if st.no_diacritics:
            f |= native.FIND_NO_DIACRITIC
        return f

    def _regex(self):
        st = self.find_state
        try:
            return re.compile(st.text if not st.whole_word else rf"\b(?:{st.text})\b",
                              0 if st.match_case else re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression: {exc}") from exc

    def _matches(self, text: str):
        st = self.find_state
        if st.regex:
            rx = self._regex()
            return [(m.start(), m.end() - m.start()) for m in rx.finditer(text) if m.end() > m.start()]
        return self.lib.find_all(text, st.text, self._find_flags())

    def _context(self, text: str, start: int) -> str:
        s = text.rfind("\n", 0, start) + 1
        e = text.find("\n", start)
        line = text[s:(len(text) if e < 0 else e)].replace("\v", " ").replace("\t", " ")
        return line[:200]

    def on_find(self, replace_mode: bool):
        if not self.doc:
            return
        if self.doc_mode:
            a, b = self.docview.call("selection")
            sel = self.docview.call("query") if a != b else ""
        else:
            a, b = self.view.selection()
            sel = self.view.value()[a:b]
        if sel and "\n" not in sel and len(sel) < 100:
            self.find_state.text = sel
        dlg = FindDialog(self, self.find_state, replace_mode)
        action = dlg.ShowModal()
        dlg.Destroy()
        if action == FIND_NEXT:
            self.find_next(None)
        elif action == FIND_ALL:
            self.find_all()
        elif action == REPLACE:
            self.replace_one()
        elif action == REPLACE_ALL:
            self.replace_all()

    def find_next(self, backward):
        if not self.doc:
            return
        st = self.find_state
        if not st.text:
            return self.on_find(False)
        backward = st.backward if backward is None else backward
        if self.doc_mode:
            return self._doc_find(backward)
        value = self.view.value()
        a, b = self.view.selection()
        try:
            ms = self._matches(value)
        except ValueError as exc:
            wx.MessageBox(str(exc), "Find", wx.ICON_ERROR, self)
            return
        cand = [m for m in ms if m[0] >= b] if not backward else [m for m in ms if m[0] + m[1] <= a and m[0] < a]
        if cand:
            m = cand[0] if not backward else cand[-1]
            return self._select_match(m, value)
        if st.all_pages and self.doc.page_count > 1:
            n = self.doc.page_count
            step = -1 if backward else 1
            with wx.BusyCursor():
                for k in range(1, n + 1):
                    p = (self.page_index + step * k) % n
                    if p == self.page_index:             # the text shown can hold new changes
                        if ms:
                            self.announce("Search wrapped.")
                            return self._select_match(ms[0] if not backward else ms[-1], value)
                        continue
                    text = page_display_text(self.doc.ensure_page(p).blocks or [])
                    pm = self._matches(text)
                    if pm:
                        self.go_to_page(p, announce=False)
                        m = pm[0] if not backward else pm[-1]
                        return self._select_match(m, self.view.value(), f"Page {p + 1}. ")
        elif ms:
            m = ms[0] if not backward else ms[-1]
            return self._select_match(m, value, "Search wrapped. ")
        self.announce(f"Not found: {st.text}")
        wx.MessageBox(f"'{st.text}' was not found.", "Find", wx.ICON_INFORMATION, self)

    def _doc_find(self, backward: bool):
        """Find in the document view: the same matching as the page view (case, whole word,
        wildcards, regular expressions, without diacritics) on the document's text."""
        st = self.find_state
        text = self.docview.call("flat")
        a, b = self.docview.call("selection")
        try:
            ms = self._matches(text)
        except ValueError as exc:
            wx.MessageBox(str(exc), "Find", wx.ICON_ERROR, self)
            return
        cand = [m for m in ms if m[0] >= b] if not backward else \
            [m for m in ms if m[0] + m[1] <= a and m[0] < a]
        prefix = ""
        if not cand and ms:
            cand, prefix = ms, "Search wrapped. "
        if not cand:
            self.announce(f"Not found: {st.text}")
            wx.MessageBox(f"'{st.text}' was not found.", "Find", wx.ICON_INFORMATION, self)
            return
        m = cand[0] if not backward else cand[-1]
        self.docview.call("select", m[0], m[1])
        self.update_status()
        self.announce(prefix + self._context(text, m[0]))

    def _doc_find_all(self):
        st = self.find_state
        text = self.docview.call("flat")
        try:
            ms = self._matches(text)[:5000]
        except ValueError as exc:
            wx.MessageBox(str(exc), "Find", wx.ICON_ERROR, self)
            return
        if not ms:
            wx.MessageBox(f"'{st.text}' was not found.", "Find all", wx.ICON_INFORMATION, self)
            return
        labels = [f"Line {text.count(chr(10), 0, s) + 1}: {self._context(text, s)}" for s, _ in ms]
        dlg = ChoiceListDialog(self, f"{len(ms)} matches for '{st.text}'", "&Matches:", labels)
        if dlg.ShowModal() == wx.ID_OK and dlg.selection >= 0:
            s, l = ms[dlg.selection]
            self.docview.call("select", s, l)
            self.docview.focus()
            self.update_status()
            self.announce(labels[dlg.selection])
        dlg.Destroy()

    def _select_match(self, m, value, prefix=""):
        self.view.select(m[0], m[0] + m[1])
        self.update_status()
        self.announce(prefix + self._context(value, m[0]))

    def find_all(self):
        st = self.find_state
        if self.doc_mode:
            return self._doc_find_all()
        self.sync_page()
        pages = range(self.doc.page_count) if st.all_pages else [self.page_index]
        if st.all_pages and not self.load_all_pages():
            return
        results = []
        try:
            for p in pages:
                text = page_display_text(self.doc.pages[p].blocks or [])
                for s, l in self._matches(text):
                    line = text.count("\n", 0, s) + 1
                    results.append((p, s, l, f"Page {p + 1}, line {line}: {self._context(text, s)}"))
                    if len(results) >= 5000:
                        break
        except ValueError as exc:
            wx.MessageBox(str(exc), "Find", wx.ICON_ERROR, self)
            return
        if not results:
            wx.MessageBox(f"'{st.text}' was not found.", "Find all", wx.ICON_INFORMATION, self)
            return
        dlg = ChoiceListDialog(self, f"{len(results)} matches for '{st.text}'", "&Matches:",
                               [r[3] for r in results])
        if dlg.ShowModal() == wx.ID_OK and dlg.selection >= 0:
            p, s, l, _ = results[dlg.selection]
            self.go_to_page(p, s, announce=False)
            self.view.select(s, s + l)
            self.update_status()
            self.announce(results[dlg.selection][3])
        dlg.Destroy()

    def _replacement(self, text: str, start: int, length: int) -> str:
        st = self.find_state
        if st.regex:
            m = self._regex().match(text, start)
            if m:
                try:
                    return m.expand(st.replace)
                except (re.error, IndexError) as exc:        # "\\2" with one group in the pattern
                    raise ValueError(f"Invalid replacement: {exc}") from exc
        return st.replace

    def replace_one(self):
        if self.doc_mode:
            text = self.docview.call("flat")
            a, b = self.docview.call("selection")
            try:
                found = a != b and (a, b - a) in self._matches(text)
                rep = self._replacement(text, a, b - a) if found else ""
            except ValueError as exc:
                wx.MessageBox(str(exc), "Replace", wx.ICON_ERROR, self)
                return
            if found:
                self.docview.call("replace", [[a, b - a, rep]])
                self.update_title()
            self.find_next(False)
            return
        value = self.view.value()
        a, b = self.view.selection()
        if self.view.placeholder:
            return
        try:
            found = a != b and (a, b - a) in self._matches(value)
            rep = self._replacement(value, a, b - a) if found else ""
        except ValueError as exc:
            wx.MessageBox(str(exc), "Replace", wx.ICON_ERROR, self)
            return
        if found:
            self.view.ctrl.Replace(self.view.to_ctrl(a, value), self.view.to_ctrl(b, value), rep)
            self.view.dirty = True
            self.view.set_caret(a + len(rep))
        self.find_next(False)

    def _replace_in_text(self, text: str) -> tuple[str, int]:
        ms, before = self._matches(text), text
        for s, l in reversed(ms):
            text = text[:s] + self._replacement(before, s, l) + text[s + l:]
        return text, len(ms)

    def replace_all(self):
        st = self.find_state
        total = 0
        if self.doc_mode:
            try:
                text = self.docview.call("flat")
                todo = [[s, l, self._replacement(text, s, l)] for s, l in self._matches(text)]
            except ValueError as exc:
                wx.MessageBox(str(exc), "Replace", wx.ICON_ERROR, self)
                return
            total = self.docview.call("replace", todo) if todo else 0
            self.update_title()
            self.announce(f"{total} replacement{'s' if total != 1 else ''} made")
            wx.MessageBox(f"{total} replacement(s) made.", "Replace all", wx.ICON_INFORMATION, self)
            return
        try:
            if not self.view.placeholder:
                value = self.view.value()
                ms = self._matches(value)
                for s, l in reversed(ms):
                    rep = self._replacement(value, s, l)
                    self.view.ctrl.Replace(self.view.to_ctrl(s, value),
                                           self.view.to_ctrl(s + l, value), rep)
                total += len(ms)
                if ms:
                    self.view.dirty = True
            if st.all_pages:
                if not self.load_all_pages():
                    return
                for p, page in enumerate(self.doc.pages):
                    if p == self.page_index or not page.blocks:
                        continue
                    changed = 0
                    for b in page.blocks:
                        if b.kind == TABLE and b.rows:
                            for row in b.rows:
                                for ci, cell in enumerate(row):
                                    row[ci], n = self._replace_in_text(cell)
                                    changed += n
                        else:
                            new, n = self._replace_in_text(b.text)
                            b.set_text(new)                 # drops inline formatting if changed
                            changed += n
                    if changed:
                        page.source = "edited"
                        self.doc.modified = True
                        if page.recognised and self._ocr_store:       # as in sync_page
                            self._ocr_store.save_page(p, page.blocks)
                    total += changed
        except ValueError as exc:
            wx.MessageBox(str(exc), "Replace", wx.ICON_ERROR, self)
            return
        self.update_title()
        self.announce(f"{total} replacement{'s' if total != 1 else ''} made")
        wx.MessageBox(f"{total} replacement(s) made.", "Replace all", wx.ICON_INFORMATION, self)

    # ==================================================================
    # editing and formatting
    # ==================================================================
    def on_paste(self, evt):
        if self.doc_mode:
            if wx.TheClipboard.Open():
                try:
                    data = wx.TextDataObject()
                    if wx.TheClipboard.GetData(data):
                        self.docview.call("edit", "insert", data.GetText().replace("\r\n", "\n"))
                finally:
                    wx.TheClipboard.Close()
            self.update_title()
            return
        if not self.view.ctrl.IsEditable():
            return
        if wx.TheClipboard.Open():
            try:
                data = wx.TextDataObject()
                if wx.TheClipboard.GetData(data):
                    self.view.ctrl.WriteText(data.GetText().replace("\r\n", "\n"))
            finally:
                wx.TheClipboard.Close()

    def _clip(self, text: str, what: str):
        if wx.TheClipboard.Open():
            try:
                wx.TheClipboard.SetData(wx.TextDataObject(text.replace("\v", "\n")))
            finally:
                wx.TheClipboard.Close()
            self.announce(tr("{what} copied, {count} words").format(
                what=tr(what), count=len(text.split())))

    def on_copy_page(self, evt):
        if self.doc and self.doc_mode:
            self._clip(self.docview.call("flat"), "Document text")
        elif self.doc:
            self._clip(self.view.value(), f"Page {self.page_index + 1}")

    def on_copy_document(self, evt):
        if not self.doc:
            return
        self.sync_page()
        if self.load_all_pages():
            text = "\n\n".join(page_display_text(p.blocks or []) for p in self.doc.pages)
            self._clip(text, "Document text")

    def _editable(self) -> bool:
        if self.doc and self.doc_mode:
            return True
        if not self.doc or self.view.placeholder:
            wx.Bell()
            return False
        return True

    def _char_style(self, which):
        if self._editable():
            if self.doc_mode:
                on = bool(self.docview.call("fmt", which))
            else:
                on = self.view.toggle_char_style(which)
            self.announce(f"{which.capitalize()} {'on' if on else 'off'}")
            self.update_title()

    def _heading(self, level):
        if self._editable():
            if self.doc_mode:
                self.docview.call("fmt", "heading", level)
            else:
                self.view.set_heading(level)
            self.announce(f"Heading level {level}" if level else "Normal text")
            self.update_status()

    def _align(self, align):
        if self._editable():
            if self.doc_mode:
                self.docview.call("fmt", "align", align)
            else:
                self.view.set_alignment(align)
            self.announce({"l": "Left aligned", "c": "Centred", "r": "Right aligned",
                           "j": "Justified"}[align])

    def on_bullet(self, evt):
        if self._editable():
            if self.doc_mode:
                added = bool(self.docview.call("fmt", "bullets"))
            else:
                added = self.view.toggle_bullet()
            self.announce("Bullets added" if added else "Bullets removed")
            self.update_title()

    def on_numbered(self, evt):
        if not self._editable():
            return
        if self.doc_mode:
            added = bool(self.docview.call("fmt", "numbers"))
        else:
            added = self.view.toggle_numbered()
            self.view.refresh_structure()
        self.announce("Numbering added" if added else "Numbering removed")
        self.update_title()

    def _open_doc_menu(self):
        """The same menu in the document view, which asks for it with a message."""
        if self.doc_mode and self.docview.wv:
            ctxmenu.popup(self.docview.wv, wx.DefaultPosition, self.context_menu,
                          self._when_view_free)

    def context_menu(self) -> list:
        """The menu of the Applications key in the document text: what is done most with the
        text at the cursor. The commands are those of the menu bar."""
        if not self.doc:
            return [("&Open...\tCtrl+O", lambda: self.on_open(None)),
                    ("Scan with ca&mera...\tCtrl+Shift+K", lambda: self.on_camera_scan()),
                    ("Con&vert files (pandoc)...\tCtrl+Shift+M", lambda: self.on_convert(None))]
        page = not self.doc_mode                 # the page view; the document view is asked nothing
        image = [("&Recognise page\tCtrl+Shift+O", lambda: self.ocr_pages([self.page_index])),
                 ("Recognise &pages...\tCtrl+Alt+O", lambda: self.on_ocr_pages(None)),
                 ("Page ima&ge\tCtrl+Shift+I", lambda: self.on_page_image(None)),
                 ("Correct beside the page (start or stop)\tCtrl+Alt+K",
                  lambda: self.on_correct(None))] if page and self.doc.image_renderer else []
        where = ("&Where am I\tCtrl+Shift+W", lambda: self.on_where_am_i(None))
        goto = ("&Go to page...\tCtrl+Shift+G", lambda: self.on_goto_page(None))
        if page and self.view.placeholder:       # a page without text: the message says why
            return image + [None, goto, where]
        ctrl = self.view.ctrl
        edit = not page or ctrl.IsEditable()
        chosen = not page or bool(ctrl.GetStringSelection())
        menu = [("&Undo\tCtrl+Z", lambda: self._edit("undo"), not page or ctrl.CanUndo()),
                ("&Redo\tCtrl+Y", lambda: self._edit("redo"), not page or ctrl.CanRedo()),
                None,
                ("Cu&t\tCtrl+X", lambda: self._edit("cut"), chosen and edit),
                ("&Copy\tCtrl+C", lambda: self._edit("copy"), chosen),
                ("&Paste\tCtrl+V", lambda: self.on_paste(None), edit),
                ("Select &all\tCtrl+A", lambda: self._edit("selectall")),
                None,
                ("&Search the web\tCtrl+Shift+F", lambda: self.web_search("search")),
                ("&Define word\tCtrl+Shift+D", lambda: self.web_search("define")),
                ("Trans&late\tCtrl+Shift+R", lambda: self.web_search("translate")),
                ("Trans&literate...\tCtrl+Shift+Y", lambda: self.on_transliterate(None)),
                None,
                ("Read alo&ud from here\tF5", lambda: self.reader.start())]
        if self.doc.has_notes():
            menu.append(("Read &footnote\tF8", lambda: self.on_read_note(None)))
        if page:
            menu.append(("Toggle &bookmark\tCtrl+F2", lambda: self.on_toggle_bookmark(None)))
        menu += [where, None, *image]
        style = [("&Bold\tCtrl+B", lambda: self._char_style("bold")),
                 ("&Italic\tCtrl+I", lambda: self._char_style("italic")),
                 ("&Underline\tCtrl+U", lambda: self._char_style("underline")),
                 None,
                 *[(f"Heading &{n}\tCtrl+{n}", lambda n=n: self._heading(n)) for n in range(1, 7)],
                 ("&Normal text\tCtrl+0", lambda: self._heading(0)),
                 None,
                 ("Bulleted li&st\tCtrl+Shift+L", lambda: self.on_bullet(None)),
                 ("Nu&mbered list\tCtrl+Alt+N", lambda: self.on_numbered(None))]
        places = [("&Find...\tCtrl+F", lambda: self.on_find(False)), goto]
        if page:                                 # the document view leaves these to NVDA
            places += [("&Elements list...\tF7", lambda: self.on_elements(None)),
                       ("Bookmarks li&st...", lambda: self.on_bookmarks(None))]
        if self.doc.has_notes():
            places.append(("List &of footnotes...\tCtrl+F8", lambda: self.on_notes_list(None)))
        return menu + [None, ("F&ormat", style if edit else []), ("&Navigate", places)]

    # ==================================================================
    # view
    # ==================================================================
    def rerender(self):
        if self.doc_mode:
            self.docview.set_css(self._doc_css())
            return
        if not self.doc:
            self.show_welcome()
            return
        caret = self.view.caret()
        self.sync_page()
        self.render_current(caret)
        self.update_status()

    def _keep_changes(self):
        """Before the size of the text changes: a heading is told from bold text by its size, so
        what was typed on this page is read back while the old size still counts."""
        if self.doc and not self.doc_mode:
            self.sync_page()

    def zoom(self, delta):
        self._keep_changes()
        v = self.config["view"]
        v["font_size"] = 14 if delta == 0 else max(8, min(72, int(v["font_size"]) + delta))
        self.config.save()
        self.rerender()
        self.announce(f"Text size {v['font_size']} points")

    def on_font(self, evt):
        v = self.config["view"]
        data = wx.FontData()
        data.SetInitialFont(wx.Font(wx.FontInfo(int(v["font_size"])).FaceName(v["font_face"])))
        data.EnableEffects(False)
        with wx.FontDialog(self, data) as d:
            if d.ShowModal() == wx.ID_OK:
                self._keep_changes()
                f = d.GetFontData().GetChosenFont()
                v["font_face"], v["font_size"] = f.GetFaceName(), f.GetPointSize()
                self.config.save()
                self.rerender()

    def set_theme(self, key):
        self.config["view"]["theme"] = key
        self.config.save()
        self.view.apply_theme()
        if self.doc_mode:
            self.docview.set_css(self._doc_css())
        self._theme_items[key].Check()
        self.announce(f"Theme: {THEMES[key][0]}")

    def on_next_theme(self, evt):
        keys = list(THEMES)
        cur = self.config["view"].get("theme", "system")
        self.set_theme(keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else keys[0])

    def on_wrap(self, evt):
        self.config["view"]["word_wrap"] = self._items["Wrap long lines"].IsChecked()
        self.config.save()
        self.view.recreate()

    def on_statusbar(self, evt):
        show = self._items["Status bar"].IsChecked()
        self.config["view"]["show_status_bar"] = show
        self.status.Show(show)
        self.SendSizeEvent()

    def on_page_image_pane(self, evt):
        self.show_page_image_pane(self._items["Page image beside the text"].IsChecked())

    def show_page_image_pane(self, on: bool, announce: bool = True):
        """The page image beside the text, on or off; remembered for the next time."""
        self.config["view"]["page_image_beside_text"] = bool(on)
        self.config.save()
        self._items["Page image beside the text"].Check(bool(on))
        self._sync_page_image()
        if announce:
            self.announce("Page image shown beside the text" if on else
                          "Page image hidden; it stays while correcting." if self.correcting
                          else "Page image hidden")

    def _sync_page_image(self):
        """Shows or hides the page image beside the text and keeps it on the page shown."""
        pane = getattr(self, "page_image", None)
        if pane is None:
            return
        want = ((bool(self.config["view"].get("page_image_beside_text", False))
                 or self.correcting) and not self.doc_mode)
        if want != pane.IsShown():
            sizer = pane.GetContainingSizer()
            if sizer:
                sizer.Show(pane, want)
            else:
                pane.Show(want)
            self.desk.SendSizeEvent()              # the sheet's width (see _on_desk_size)
            self.desk.Layout()
        if want:
            pane.show_page(self.doc, self.page_index if self.doc else -1)
            if self.doc and not self.view.placeholder:     # the picture follows the caret
                ctrl = self.view.ctrl
                res = ctrl.PositionToXY(ctrl.GetInsertionPoint())
                line = res[-1] if isinstance(res, tuple) else 0
                pane.follow(max(0, line), ctrl.GetNumberOfLines())
        else:
            pane.forget()                          # no pictures kept while it is hidden

    def on_page_image(self, evt):
        if not self.doc or not self.doc.image_renderer:
            wx.MessageBox("This document has no page images (only PDF and image files do).",
                          APP_NAME, wx.ICON_INFORMATION, self)
            return
        with wx.BusyCursor():
            img = self.doc.render_image(self.page_index, 150)
        f = PageImageFrame(self, img, f"{self.doc.title} - page image {self.page_index + 1}")
        self._image_frames = [x for x in self._image_frames if x]
        self._image_frames.append(f)
        f.Show()

    # ==================================================================
    # correcting the OCR text beside the page image (pause and go on later)
    # ==================================================================
    def _check_correct_item(self):
        self._items["Correct beside the page (start or stop)"].Check(self.correcting)

    def on_correct(self, evt):
        if self.correcting:
            self.stop_correcting()
        else:
            self.start_correcting()

    def start_correcting(self):
        """Correct the recognised text page by page with the printed page beside it. Goes to
        the page where correcting stopped before (also in an earlier session)."""
        if not self.doc:
            self.announce("No document open")
        elif self.doc_mode or not self.doc.image_renderer:
            wx.MessageBox("Correcting beside the page works on PDF files and images, whose text "
                          "is recognised with OCR.", APP_NAME, wx.ICON_INFORMATION, self)
        else:
            at = self._correct_at
            if self._ocr_store:
                at = self._ocr_store.correcting_at()
            self.correcting = True
            self._check_correct_item()
            if at is not None and at != self.page_index:
                self.go_to_page(at, announce=False)
            self.update_status()
            msg = (f"Correcting beside the page. {self.page_name()}, {len(self._checked)} of "
                   f"{self.doc.page_count} pages corrected. Ctrl+Alt+Enter marks the page "
                   "corrected and goes to the next; Ctrl+Alt+K stops, and you can go on later.")
            self.announce(msg)
            page = self.doc.ensure_page(self.page_index)
            if page.needs_ocr and page.has_image:
                wx.CallAfter(self.ocr_pages, [self.page_index], True)
            self.focus_text()
            return
        self.correcting = False
        self._check_correct_item()

    def _remember_correcting_place(self):
        self._correct_at = self.page_index
        if self._ocr_store:
            self._ocr_store.set_correcting_at(self.page_index)

    def stop_correcting(self, announce: bool = True):
        """Stop correcting: the corrections are kept (see sync_page) with the page reached, so
        Ctrl+Alt+K goes on there, also after the book is closed and opened again."""
        if not self.correcting:
            return
        if self.doc:
            try:
                self.sync_page()
            except RuntimeError:
                log.warning("stopping correcting: the text was not read", exc_info=True)
            self._remember_correcting_place()
        self.correcting = False
        self._check_correct_item()
        if self.doc:
            self.update_status()
        if announce and self.doc:
            kept = (" You can go on from here with Ctrl+Alt+K, also after closing the book."
                    if self._ocr_store else
                    " You can go on from here with Ctrl+Alt+K while the book is open.")
            self.announce(f"Correcting stopped at page {self.page_index + 1}. "
                          f"{len(self._checked)} of {self.doc.page_count} pages corrected.{kept}")
            self.focus_text()

    def page_corrected(self):
        """Ctrl+Alt+Enter: this page is corrected; go to the next page (and recognise it)."""
        if not self.doc:
            self.announce("No document open")
            return
        if self.doc_mode or not self.doc.image_renderer:
            self.announce("Correcting beside the page works on PDF files and images.")
            return
        page = self.doc.ensure_page(self.page_index)
        if page.needs_ocr:
            self.announce("This page has no text yet. Recognise it first (Ctrl+Shift+O).")
            return
        self.sync_page()
        index = self.page_index
        self._checked.add(index)
        if self._ocr_store:
            self._ocr_store.set_checked(index, True)
        done = f"{len(self._checked)} of {self.doc.page_count} pages corrected."
        if index >= self.doc.page_count - 1:
            self._remember_correcting_place()
            self.update_status()
            self.announce(f"Page {index + 1} corrected. This is the last page. {done}")
            return
        self.go_to_page(index + 1, announce=False)
        self._remember_correcting_place()
        self.update_status()
        nxt = self.doc.pages[self.page_index]
        msg = f"Page {index + 1} corrected. {done} {self.page_name()}"
        if nxt.needs_ocr:
            msg += ". Recognising the text, please wait"
        elif self.page_index in self._checked:
            msg += ", already corrected"
        self.announce(msg)

    # ==================================================================
    # OCR
    # ==================================================================
    def set_engine(self, key):
        self.config["ocr"]["engine"] = key
        self.config.save()
        self._engine_items[key].Check()
        msg = f"OCR engine: {ENGINE_TITLES[key]}"
        self.announce(msg)
        if key == "chrome":
            from .ocr.screenai import ScreenAi
            if not ScreenAi.available():
                from .dialogs import get_chrome_ocr
                if wx.MessageBox("Chrome's OCR library is not on this computer yet; until it is, Indian "
                                 "pages are read with Tesseract. Download Chrome OCR from Google now?",
                                 "Chrome OCR", wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
                    get_chrome_ocr(self, ask=False)

    def on_ocr_config(self, evt):
        dlg = OcrConfigDialog(self, self.config)
        if dlg.ShowModal() == wx.ID_OK:
            eng = self.config["ocr"].get("engine")
            if eng in self._engine_items:
                self._engine_items[eng].Check()
            self._auto_ocr_warned = False
            self._apply_performance()
        dlg.Destroy()

    def _apply_performance(self):
        """Priority and processor cores of OCR settings, Performance, for OCR and training."""
        from .ocr.base import apply_performance
        from .ocr.screenai import ScreenAi
        pr, th = apply_performance(self.config["ocr"])
        log.info("OCR performance: %s priority, %d cores", pr, th)
        if not (self.ocr_thread and self.ocr_thread.is_alive()):
            ScreenAi.stop()                 # the Chrome OCR helper restarts with the new priority

    def on_ocr_pages(self, evt):
        if not self.doc:
            return
        if not self.doc.image_renderer:
            wx.MessageBox("OCR works on PDF files and images. This document already contains text.",
                          APP_NAME, wx.ICON_INFORMATION, self)
            return
        n = self.doc.page_count
        engine_title = ENGINE_TITLES.get(self.config["ocr"].get("engine"), "")
        dlg = OcrPagesDialog(self, n, self.page_index, engine_title,
                             bool(self.config["ocr"].get("background", True)))
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return
        mode, a, b, replace = (dlg.mode.GetSelection(), dlg.start.GetValue() - 1,
                               dlg.end.GetValue() - 1, dlg.replace.GetValue())
        background = dlg.background.GetValue()
        dlg.Destroy()
        if mode != 2:
            self.config["ocr"]["background"] = background
        if mode == 0:
            if not self.load_all_pages():
                return
            pages = [i for i, p in enumerate(self.doc.pages) if self._needs_ocr(p)]
            if not pages:
                wx.MessageBox("Every page already has text.", APP_NAME, wx.ICON_INFORMATION, self)
                return
        elif mode == 1:
            pages = list(range(n))
        elif mode == 2:
            pages = [self.page_index]
        else:
            pages = list(range(min(a, b), max(a, b) + 1))
        if not replace and mode in (1, 3):    # keep pages that have their own readable text
            if not self.load_all_pages():
                return
            asked = len(pages)
            pages = [i for i in pages if self._needs_ocr(self.doc.pages[i])]
            if not pages:
                wx.MessageBox("These pages already have their own text. Tick 'Also recognise "
                              "pages that have their own existing text' to recognise them again.",
                              APP_NAME, wx.ICON_INFORMATION, self)
                return
            if len(pages) < asked:
                self.announce(f"{asked - len(pages)} page(s) have their own text and are kept; "
                              f"recognising {len(pages)} page(s).")
        self.ocr_pages(pages, background=background and len(pages) > 1)

    def ocr_pages(self, indices, auto=False, on_done=None, quiet=False, background=False):
        """OCR pages in a worker thread. auto: started by Sharada Reader itself; quiet: the next
        page recognised in advance (no messages unless the reader is on that page);
        background: no progress window, the user keeps reading (a page the user goes to is
        recognised next; Where am I tells the progress)."""
        doc = self.doc
        if not doc or not indices:
            return
        if self.ocr_thread and self.ocr_thread.is_alive():
            if self._ocr_background and not quiet:   # a background job: take this page first
                if auto or len(indices) == 1:
                    self._ocr_first(indices[0])
                elif not auto:
                    wx.MessageBox("OCR is already running in the background. Stop it first "
                                  "(OCR, Stop recognition).", APP_NAME, wx.ICON_INFORMATION, self)
                return
            if self._ocr_quiet and not quiet:        # a page in advance: yours goes first
                self._ocr_pending = (indices, auto, on_done, background)
                if self.ocr_cancel:
                    self.ocr_cancel.set()
            elif not auto:
                wx.MessageBox("OCR is already running.", APP_NAME, wx.ICON_INFORMATION, self)
            return
        if not doc.image_renderer:
            if not auto:
                wx.MessageBox("OCR works on PDF files and images. This document already contains "
                              "text.", APP_NAME, wx.ICON_INFORMATION, self)
            return
        config = job_config(self.config, doc.kind == "image")
        engine = create_engine(config)
        ok, msg = engine.check()
        if not ok and quiet:
            return
        if not ok:
            if auto:
                if self._auto_ocr_warned:
                    return
                self._auto_ocr_warned = True        # ask only once per document
            if not self._offer_ocr_setup(engine, msg):
                return
            config = job_config(self.config, doc.kind == "image")
            engine = create_engine(config)
            ok, msg = engine.check()
            if not ok:
                wx.MessageBox(msg, "OCR not ready", wx.ICON_WARNING, self)
                return
        if self.view.is_modified() and self.page_index in indices and not self.view.placeholder:
            if wx.MessageBox("OCR will replace your edits on this page. Continue?", APP_NAME,
                             wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
        cancel = threading.Event()
        self.ocr_cancel = cancel
        self._ocr_quiet = quiet
        total = len(indices)
        engine.cancel = cancel                 # Stop kills a running Tesseract at once
        with self._ocr_lock:
            queue = self._ocr_queue = list(indices)
        self._ocr_total, self._ocr_done = total, 0
        self._ocr_done_pages = set()
        self._ocr_background = bool(background) and not auto
        if not auto and not self._ocr_background:
            self.ocr_progress = ProgressWindow(
                self, "Recognising text (OCR)", f"Recognising {total} page(s)...", cancel.set,
                "&Stop recognition", self._ocr_to_background if total > 1 else None)
            self.ocr_progress.Show()

        def worker():
            done, errors, fails = 0, [], 0
            k = 0
            while not cancel.is_set():
                with self._ocr_lock:
                    if not queue:
                        break
                    i = queue.pop(0)
                wx.CallAfter(self._ocr_progress, k, total, i, cancel)
                k += 1
                try:
                    blocks = recognize_page(doc, i, config, engine)
                except OcrCancelled:
                    with self._ocr_lock:
                        queue.insert(0, i)     # stopped midway: still to be read
                    break
                except Exception as exc:  # noqa: BLE001
                    log.exception("OCR failed on page %d", i + 1)
                    errors.append((i, str(exc)))
                    fails += 1
                    if fails >= 3 and done == 0:
                        break
                    continue
                fails = 0
                done += 1
                wx.CallAfter(self._ocr_page_done, doc, i, blocks, auto,
                             list(getattr(engine, "last_models", [])),
                             float(getattr(engine, "last_confidence", -1)))
            wx.CallAfter(self._ocr_finished, doc, done, total, errors, cancel.is_set(), on_done, auto,
                         quiet, cancel)

        self.ocr_thread = threading.Thread(target=worker, name="ocr", daemon=True)
        self.ocr_thread.start()
        if auto and not quiet:
            self.announce("This page has no text. Recognising it with OCR, please wait.")
        elif self._ocr_background:
            self.announce(f"Recognising {total} pages in the background. You can keep reading; "
                          "Ctrl+Shift+W tells the progress, Escape stops.")
        self.update_status()

    def _remember_ocr_left(self) -> int:
        """Recognition was stopped: keep the pages it still had to read (on disk, so they can
        be recognised later, also after the book is closed). Returns how many."""
        with self._ocr_lock:
            left = list(self._ocr_queue)
        cur = self._ocr_working_on
        if cur is not None and cur not in self._ocr_done_pages and cur not in left:
            left.insert(0, cur)
        if self._ocr_store and left:
            self._ocr_store.pause(left)
        return len(left)

    def _ocr_to_background(self):
        """The progress window's "Continue in the background": close it, keep reading."""
        self._ocr_background = True
        if self.ocr_progress:
            self.ocr_progress.Destroy()
            self.ocr_progress = None
        self.focus_text()
        self.announce("Recognition continues in the background. Ctrl+Shift+W tells the progress.")

    def _ocr_first(self, index: int) -> bool:
        """The reader went to a page that is still waiting: recognise it next."""
        with self._ocr_lock:
            if index not in self._ocr_queue:
                return False
            self._ocr_queue.remove(index)
            self._ocr_queue.insert(0, index)
        return True

    def ocr_progress_text(self) -> str:
        if not (self.ocr_thread and self.ocr_thread.is_alive()) or self._ocr_quiet:
            return ""
        with self._ocr_lock:
            left = len(self._ocr_queue)
        return (f"Recognising in the background: {self._ocr_done} of {self._ocr_total} pages "
                f"done, {left} waiting." if self._ocr_background else
                f"Recognising: {self._ocr_done} of {self._ocr_total} pages done.")

    def focus_text(self):
        if self.doc_mode:
            self.docview.focus()
        else:
            self.view.ctrl.SetFocus()

    def stop_ocr(self):
        """Stop the OCR that is running (also a page recognised in advance)."""
        if not (self.ocr_thread and self.ocr_thread.is_alive()):
            self.announce("No recognition is running")
            return
        self._ocr_pending = None
        if self.ocr_cancel:
            self.ocr_cancel.set()
        if not self._ocr_quiet:
            self.announce("Stopping recognition")

    def _ocr_next_page(self):
        """Read the next page in advance, and recognise it when it has no text (OCR settings,
        General), so it is ready when the reader gets there. Its text is read in the background:
        a page with many drawings takes a while, and the window must keep answering."""
        doc = self.doc
        if not doc or not doc.image_renderer:
            return
        nxt = self.page_index + 1
        if nxt >= doc.page_count:
            return
        if doc.pages[nxt].blocks is not None:
            self._next_page_read(doc, nxt)
            return
        if self._reading_ahead == (id(doc), nxt):
            return
        self._reading_ahead = (id(doc), nxt)

        def read():
            try:
                doc.ensure_page(nxt)
            except Exception:  # noqa: BLE001 - it is read again when the reader gets there
                log.debug("could not load page %d", nxt + 1, exc_info=True)
            wx.CallAfter(self._next_page_read, doc, nxt)

        threading.Thread(target=read, name="next-page", daemon=True).start()

    def _next_page_read(self, doc, nxt: int):
        if not self:
            return                                 # the program has closed
        if self._reading_ahead == (id(doc), nxt):
            self._reading_ahead = None
        if doc is not self.doc or nxt != self.page_index + 1 or \
                not self.config["ocr"].get("ocr_next_page", True) or \
                (self.ocr_thread and self.ocr_thread.is_alive()):
            return
        page = doc.pages[nxt]
        if page.needs_ocr and page.has_image:
            self.ocr_pages([nxt], auto=True, quiet=True)

    def _offer_ocr_setup(self, engine, msg: str) -> bool:
        """OCR is not ready: offer to download exactly what is missing. True when fixed."""
        from .ocr import tesseract as T
        if engine.key != "tesseract":
            if wx.MessageBox(msg + "\n\nOpen OCR settings now?", "OCR not ready",
                             wx.YES_NO | wx.ICON_WARNING, self) == wx.YES:
                self.on_ocr_config(None)
            return False
        exe = engine.exe()
        have = T.installed_languages(exe)
        need = [m for m in T.download_list(engine.choice(), engine.use_scripts()) if m not in have]
        parts = []
        if not exe:
            parts.append("the Tesseract OCR engine (about 50 MB)")
        if need:
            names = sorted({T.LANGUAGES.get(m, m.replace("script/", "") + " script")
                            .split(" (")[0] for m in need})
            parts.append(f"{len(need)} language data files ({', '.join(names)})")
        if not parts:
            wx.MessageBox(msg, "OCR not ready", wx.ICON_WARNING, self)
            return False
        extra = ("\n\nTo choose fewer languages, press Open settings, Languages, Manage "
                 "languages." if "auto" in engine.choice() and len(need) > 4 else "")
        from .ocr.screenai import ScreenAi
        if not exe and ScreenAi.available():
            extra += ("\n\nChrome OCR is already on this computer and needs no download: "
                      "choose it in the OCR menu, OCR engine.")
        dlg = wx.MessageDialog(self, f"OCR needs {' and '.join(parts)}.\n\nDownload now? "
                               "An internet connection is needed." + extra,
                               "OCR setup", wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
        dlg.SetYesNoCancelLabels("&Download now", "Open &settings", "Cancel")
        ans = dlg.ShowModal()
        dlg.Destroy()
        if ans == wx.ID_NO:
            self.on_ocr_config(None)
            return False
        if ans != wx.ID_YES:
            return False
        quality = self.config["ocr"].get("tessdata_quality", "best")

        def work(progress, cancel):
            if not exe:
                progress(0, 0, "Downloading the Tesseract engine")
                done, installer = T.install_portable(None, cancel)
                if not done:
                    raise RuntimeError("Tesseract was downloaded to\n" + str(installer) +
                                       "\nbut could not be installed. Run that file, then try "
                                       "OCR again.")
            for k, m in enumerate(need):
                progress(k, len(need), f"Downloading {m}")
                T.download_language(m, quality, None, cancel)
            return True

        try:
            run_with_progress(self, "OCR setup", "Preparing", work, "&Stop download")
        except OcrCancelled:
            self.announce("Download stopped")
            return False
        except Exception as exc:
            log.exception("OCR setup failed")
            wx.MessageBox(str(exc), "OCR setup", wx.ICON_ERROR, self)
            return False
        self.announce("OCR is ready.")
        return True

    # ==================================================================
    # OCR training (teach Tesseract from corrected lines)
    # ==================================================================
    def _training_language(self, codes: list[str], title: str, counts: dict | None = None):
        from .ocr import tesseract as T
        names = [T.LANGUAGES.get(c, c).split(" - ")[0] + (f" ({counts[c]} lines)" if counts else "")
                 for c in codes]
        last = self.config["ocr"].get("training_language")
        with wx.SingleChoiceDialog(self, "Language:", title, names) as d:
            d.SetSelection(codes.index(last) if last in codes else 0)
            ctxmenu.forChoices(d, to_clipboard)
            if d.ShowModal() != wx.ID_OK:
                return None
            lang = codes[d.GetSelection()]
        self.config["ocr"]["training_language"] = lang
        return lang

    def _tesseract_for_training(self):
        from .ocr import tesseract as T
        exe = T.find_tesseract(self.config["ocr"].get("tesseract_path", ""))
        if not exe:
            wx.MessageBox("OCR training needs the Tesseract engine. Download it in the OCR menu, OCR "
                          "settings, Tesseract.", "OCR training", wx.ICON_INFORMATION, self)
        return exe

    def on_training_lines(self, evt):
        from .ocr import tesseract as T
        from .ocr import training
        from .ocr.tesseract import TesseractEngine
        if not self.doc or not self.doc.image_renderer:
            wx.MessageBox("Open a scanned PDF or an image first: training uses the picture of "
                          "the page.", "OCR training", wx.ICON_INFORMATION, self)
            return
        exe = self._tesseract_for_training()
        if not exe:
            return
        installed = T.installed_languages(exe)
        codes = [c for c in list(INDIC) + ["eng"] if c in installed]
        if not codes:
            wx.MessageBox("Download the language first: OCR menu, OCR settings, Languages.",
                          "OCR training", wx.ICON_INFORMATION, self)
            return
        lang = self._training_language(codes, "Correct lines for training")
        if not lang:
            return
        doc, index, dpi = self.doc, self.page_index, int(self.config["ocr"].get("dpi", 300))

        def work(progress, cancel):
            engine = TesseractEngine(self.config)
            engine.cancel = cancel
            return training.page_lines(engine, doc.render_image(index, dpi), lang)

        try:
            lines = run_with_progress(self, "Correct lines for training",
                                      "Finding the lines of this page", work)
        except OcrCancelled:
            return
        except Exception as exc:
            log.exception("training lines failed")
            wx.MessageBox(str(exc), "OCR training", wx.ICON_ERROR, self)
            return
        if not lines:
            wx.MessageBox("No lines of text were found on this page.", "OCR training",
                          wx.ICON_INFORMATION, self)
            return
        name = T.LANGUAGES.get(lang, lang).split(" (")[0]
        self.announce(f"{len(lines)} lines found. Correct each line and press Enter.")
        dlg = TrainingLinesDialog(self, lines, name,
                                  lambda im, text: training.save_sample(lang, im, text),
                                  self.announce)
        dlg.ShowModal()
        saved = dlg.saved
        dlg.Destroy()
        total = len(training.samples(lang))
        hint = ("Choose OCR menu, Train OCR to teach Tesseract." if total >= 10 else
                f"Correct at least {10 - total} more lines, then train. 100 or more give the "
                "best results.")
        self.config.save()
        wx.MessageBox(f"{saved} lines saved. {name} now has {total} corrected lines.\n\n{hint}",
                      "OCR training", wx.ICON_INFORMATION, self)

    def on_train(self, evt):
        from .ocr import OcrCancelled
        from .ocr import training
        from .ocr.tesseract import TesseractEngine
        have = training.languages_with_samples()
        if not have:
            wx.MessageBox("There are no corrected lines yet. Open a scanned page and choose "
                          "OCR menu, Correct lines for training.", "Train OCR",
                          wx.ICON_INFORMATION, self)
            return
        exe = self._tesseract_for_training()
        if not exe:
            return
        lang = self._training_language(list(have), "Train OCR", have)
        if not lang:
            return
        levels = ["quick", "normal", "thorough"]
        with wx.SingleChoiceDialog(self, "Training:", "Train OCR", [
                "Quick (a few minutes)", "Normal (recommended)",
                "Thorough (slow, for many lines)"]) as d:
            d.SetSelection(1)
            ctxmenu.forChoices(d, to_clipboard)
            if d.ShowModal() != wx.ID_OK:
                return
            level = levels[d.GetSelection()]
        try:
            run_with_progress(self, "Train OCR", "Training",
                              lambda prog, cancel: training.train(exe, lang, level, prog, cancel),
                              "&Stop training")
        except OcrCancelled:
            self.announce("Training stopped")
            return
        except Exception as exc:
            log.exception("training failed")
            wx.MessageBox(str(exc), "Train OCR", wx.ICON_ERROR, self)
            return
        self.config["ocr"]["use_trained_models"] = True
        self._items["Use trained models"].Check(True)
        self.config.save()
        TesseractEngine.reset_memory()
        self.announce("Training finished.")
        wx.MessageBox(f"Training finished ({have[lang]} lines). Tesseract now reads this language "
                      "with your trained model. Turn it off in the OCR menu, Use trained "
                      "models.", "Train OCR", wx.ICON_INFORMATION, self)

    def on_use_trained(self, evt):
        on = self._items["Use trained models"].IsChecked()
        self.config["ocr"]["use_trained_models"] = on
        self.config.save()
        self.announce("Trained models on" if on else "Trained models off")

    def on_delete_training(self, evt):
        from .ocr import training
        have = training.languages_with_samples()
        for lang in training.trained_models():
            have.setdefault(lang, 0)
        if not have:
            wx.MessageBox("There is no training data.", "OCR training", wx.ICON_INFORMATION, self)
            return
        lang = self._training_language(list(have), "Delete training data", have)
        if not lang:
            return
        if wx.MessageBox("Delete the corrected lines and the trained model of this language? "
                         "This cannot be undone.", "OCR training",
                         wx.YES_NO | wx.ICON_WARNING, self) != wx.YES:
            return
        training.delete_samples(lang)
        training.delete_trained(lang)
        self.announce("Training data deleted")

    def _ocr_progress(self, k, total, i, job=None):
        if job is not None and job is not self.ocr_cancel:
            return                                 # its document was closed
        self._ocr_working_on = i
        self.SetStatusText(f"OCR: page {i + 1} ({k + 1} of {total})", 3)
        if self.ocr_progress:
            self.ocr_progress.update(k, total, f"Recognising page {i + 1} ({k + 1} of {total})")

    def _ocr_page_done(self, doc, i, blocks, auto, models=(), confidence=-1.0):
        if doc is not self.doc:
            return
        self._ocr_done += 1
        self._ocr_done_pages.add(i)
        if self._ocr_store:                    # kept on disk: stopping loses nothing
            self._ocr_store.save_page(i, blocks)
        page = doc.pages[i]
        if self._ocr_background and i == self.page_index and not self.view.placeholder \
                and not self.doc_mode:
            # the reader is reading this page: new text replaces it without moving the cursor
            caret = self.view.caret()
            page.blocks, page.source, page.needs_ocr = blocks, "ocr", False
            page.recognised = True
            doc.modified = True
            if not self.view.is_modified():
                self.render_current(caret)
            self.update_status()
            return
        page.blocks = blocks
        page.source = "ocr"
        page.needs_ocr = False
        page.recognised = True
        doc.modified = True
        if i == self.page_index:
            self.render_current(0)
            self.update_status()
            # tell what was read and how well
            words = sum(len(b.plain().split()) for b in blocks)
            names = [INDIC[m].english if m in INDIC else ("English" if m == "eng" else "")
                     for m in models]
            lang = ", ".join(n for n in names if n)
            quality = ""
            if confidence >= 0:
                quality = (" Good quality." if confidence >= 80 else
                           " Fair quality, some words may be wrong." if confidence >= 60 else
                           " Poor quality, please check the text.")
                quality = f" Confidence {confidence:.0f}%.{quality}"
            self.announce((f"Text recognised{' (' + lang + ')' if lang else ''}, {words} words."
                           f"{quality}" if blocks else "OCR found no text on this page."))

    def _ocr_finished(self, doc, done, total, errors, cancelled, on_done, auto, quiet=False,
                      job=None):
        if job is not None and job is not self.ocr_cancel:
            return                                 # its document was closed
        if self.ocr_progress:
            self.ocr_progress.Destroy()
            self.ocr_progress = None
            self.view.ctrl.SetFocus()
        left = 0
        if cancelled and total > 1 and not quiet and not auto and doc is self.doc and \
                not self._ocr_pending:
            left = self._remember_ocr_left()
        self.ocr_thread = None
        self._ocr_working_on = None
        self._ocr_quiet = False
        background, self._ocr_background = self._ocr_background, False
        with self._ocr_lock:
            self._ocr_queue = []
        self.update_status()
        pending, self._ocr_pending = self._ocr_pending, None
        if doc is not self.doc:
            return
        if pending:                                   # the reader asked for OCR meanwhile
            p_indices, p_auto, p_done, p_bg = pending
            wx.CallAfter(lambda: self.ocr_pages(p_indices, p_auto, p_done, background=p_bg))
            return
        if quiet:                                     # a page in advance: no messages
            if not errors:
                self._continue_ocr()
            return
        if cancelled:
            self.announce(f"Recognition stopped after {done} page(s).")
            if left:
                self.announce(f"{left} page(s) are left. Press Ctrl+Alt+Shift+O to continue, "
                              "now or after opening the book again.", interrupt=False)
            return
        if errors:
            first = errors[0]
            self._when_back(wx.MessageBox,
                            f"OCR finished {done} of {total} page(s).\nPage {first[0] + 1}: {first[1]}",
                            "OCR", wx.ICON_WARNING, self)
        elif background:
            self.announce(f"Recognition in the background finished: {done} page(s) recognised.",
                          interrupt=False)          # does not cut off what is being read
        elif not auto and total > 1:
            self.announce(f"OCR finished: {done} page(s) recognised.")
        if on_done and not errors:
            on_done()
            return
        if not errors:
            self._continue_ocr()

    def _continue_ocr(self):
        """After an OCR job: recognise the page the reader is on now, or the next one."""
        page = self.doc.pages[self.page_index]
        if page.needs_ocr and page.has_image and self._auto_ocr_on():
            wx.CallAfter(self.ocr_pages, [self.page_index], True)
        else:
            wx.CallAfter(self._ocr_next_page)

    # ==================================================================
    # saving
    # ==================================================================
    def on_save(self, evt):
        self.save()

    def save(self) -> bool:
        if not self.doc:
            return False
        if not self.doc.save_path:
            return self.save_as()
        self.sync_page()
        if self.doc.save_format.startswith("src-") and not self.doc.modified:
            self.announce("No changes to save")
            return True
        return self._export_checked(self.doc.save_path, self.doc.save_format or
                                    exporters.format_for_path(self.doc.save_path), None)

    def save_as(self, current_only: bool = False) -> bool:
        if not self.doc:
            return False
        if current_only and self._text_view_only("The document view has no pages; use Save as."):
            return False
        self.sync_page()
        ex = self.config["export"]
        keys = [k for k, _, _ in exporters.FORMATS]
        last = ex.get("last_format", "docx")
        last = last if last in keys else "docx"
        src = self.doc.save_path or self.doc.path
        stem = Path(self.doc.path).stem + (f" - page {self.page_index + 1}" if current_only else "")
        ext = dict((k, e) for k, _, e in exporters.FORMATS)[last]
        with wx.FileDialog(self, "Save text as", defaultDir=os.path.dirname(src),
                           defaultFile=stem + ext, wildcard=exporters.save_wildcard(),
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            d.SetFilterIndex(keys.index(last))
            if d.ShowModal() != wx.ID_OK:
                return False
            path, fmt = d.GetPath(), keys[d.GetFilterIndex()]
        want = dict((k, e) for k, _, e in exporters.FORMATS)[fmt]
        if exporters.format_for_path(path, "") != fmt:
            path += want
        ex["last_format"] = fmt
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.doc.path)):
            if fmt == self.doc.kind and fmt in exporters.SOURCE_FORMATS:
                fmt = exporters.SOURCE_FORMATS[fmt]          # same file, same format: plain save
            elif wx.MessageBox("This replaces the original document with the text shown in "
                               f"{APP_NAME}. Continue?", APP_NAME,
                               wx.YES_NO | wx.ICON_WARNING, self) != wx.YES:
                return False
        return self._export_checked(path, fmt, [self.page_index] if current_only else None)

    def on_save_braille(self, evt):
        if not self.doc:
            self.announce("No document open")
            return
        self.sync_page()
        dlg = BrailleDialog(self, self.config, self.page_index + 1)
        ok = dlg.ShowModal() == wx.ID_OK
        scope = dlg.scope
        dlg.Destroy()
        if not ok:
            return
        unicode = self.config["braille"].get("output") == "unicode"
        ext, fmt = (".txt", "ubrl") if unicode else (".brf", "brf")
        wildcard = ("Unicode braille text (*.txt)|*.txt" if unicode
                    else "Braille Ready File (*.brf)|*.brf")
        src = self.doc.save_path or self.doc.path
        stem = Path(self.doc.path).stem + (f" - page {self.page_index + 1}" if scope == "page"
                                           else "") + (" - braille" if unicode else "")
        with wx.FileDialog(self, "Save braille as", defaultDir=os.path.dirname(src),
                           defaultFile=stem + ext, wildcard=wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            path = d.GetPath()
        if not path.lower().endswith(ext):
            path += ext
        self._export_checked(path, fmt, [self.page_index] if scope == "page" else None)

    def on_quick_braille(self, evt):
        """BRF of the whole document with the last braille settings; only the main
        language (braille table) is asked."""
        from . import braille
        if not self.doc:
            self.announce("No document open")
            return
        try:
            braille.load()
        except braille.BrailleError as exc:
            wx.MessageBox(str(exc), "Quick braille", wx.ICON_ERROR, self)
            return
        b = self.config["braille"]
        choices = braille.main_choices()[:len(braille.QUICK_CHOICES)]   # Automatic + languages
        keys = [k for k, _ in choices]
        last = braille.main_table(b)
        if last not in keys:                       # a special table chosen in Braille options
            choices.append((last, braille.table_label(last)))
            keys.append(last)
        with wx.SingleChoiceDialog(self, "Braille table:", "Quick braille",
                                   [t for _, t in choices]) as d:
            d.SetSelection(keys.index(last))
            ctxmenu.forChoices(d, to_clipboard)
            if d.ShowModal() != wx.ID_OK:
                return
            b["main"] = keys[d.GetSelection()]
        self.config.save()
        cfg = braille.effective_config(b)
        unicode = cfg.get("output") == "unicode"
        ext, fmt = (".txt", "ubrl") if unicode else (".brf", "brf")
        src = self.doc.save_path or self.doc.path
        name = Path(self.doc.path).stem + (" - braille" if unicode else "") + ext
        with wx.FileDialog(self, "Save braille as", defaultDir=os.path.dirname(src),
                           defaultFile=name, wildcard=f"Braille (*{ext})|*{ext}",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            path = d.GetPath()
        if not path.lower().endswith(ext):
            path += ext
        self._export_checked(path, fmt, None, cfg)

    # ------------------------------------------------------------------
    # speech into files: audio and DAISY books
    # ------------------------------------------------------------------
    def _spoken_pages(self, then) -> bool:
        """All pages with their text, then then() (pages without text are recognised first)."""
        if not self.doc:
            self.announce("No document open")
            return False
        self.sync_page()
        if not self.load_all_pages():
            return False
        pending = [i for i, p in enumerate(self.doc.pages) if p.needs_ocr]
        if pending and self.doc.image_renderer:
            ans = wx.MessageBox(f"{len(pending)} page(s) have no text yet. Recognise them with OCR first?",
                                APP_NAME, wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION, self)
            if ans == wx.CANCEL:
                return False
            if ans == wx.YES:
                self.ocr_pages(pending, on_done=then)
                return False
        then()
        return True

    def _speech_done(self, what: str, synth_missing: set | None = None):
        msg = what
        if synth_missing:
            msg += (" " + tr("The chosen synthesizer has no voice for {lang}; those parts were read "
                             "with another voice.").format(lang=", ".join(sorted(synth_missing))))
        self.announce(msg)

    @staticmethod
    def _kept_pieces(exc) -> str:
        """What to say about the pieces an online voice has already read for an unfinished book."""
        from .online_tts import KEEP_DAYS
        n = getattr(exc, "pieces", 0)
        if not n:
            return ""
        return "\n" + tr("What the online voice has read so far ({n} pieces) is kept for {days} days: save "
                         "the same text with the same voice again, and it goes on from there.").format(
                             n=n, days=KEEP_DAYS)

    def _selected_text(self) -> str:
        """The selected text of the document (empty when nothing is selected)."""
        try:
            if self.doc_mode:
                a, b = self.docview.call("selection")
                return (self.docview.call("query") or "") if a != b else ""
            a, b = self.view.selection()
            return self.view.value()[a:b] if a != b else ""
        except Exception:  # noqa: BLE001 - no selection then
            return ""

    def on_save_audio(self, evt):
        selection = self._selected_text() if self.doc else ""
        self._spoken_pages(lambda: self._save_audio(selection))

    def _save_audio(self, selection: str = ""):
        from . import audiobook
        src = self.doc.save_path or self.doc.path
        all_pages = [p.blocks or [] for p in self.doc.pages]
        labels = [p.label or str(i + 1) for i, p in enumerate(self.doc.pages)]
        with SpeechFileDialog(self, self.config, daisy=False, page_number=self.page_index + 1,
                              pages=all_pages, labels=labels, selection=selection,
                              book=Path(self.doc.path).stem, folder=os.path.dirname(src)) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            opts = d.options()
            pages, labels = d.chosen_pages()
        report: dict = {}
        self.reader.stop()
        try:
            files = run_with_progress(self, tr("Save text to audio"), tr("Reading into audio"),
                                      lambda prog, cancel: audiobook.save_text_audio(
                                          pages, labels, opts["folder"], opts["book"], opts["speech"], opts,
                                          progress=prog, cancel=cancel, report=report))
        except (audiobook.Cancelled, OcrCancelled) as exc:
            kept = getattr(exc, "files", None) or []
            if kept:
                self.announce(tr("Stopped. The {n} finished file(s) were kept in {folder}.").format(
                    n=len(kept), folder=report.get("folder", opts["folder"])))
            else:
                self.announce(tr("Stopped. The audio file is not complete.") + self._kept_pieces(exc))
            return
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.exception("save audio failed")
            kept = getattr(exc, "files", None) or []
            more = ("\n" + tr("The {n} finished file(s) were kept.").format(n=len(kept))) if kept else ""
            more += self._kept_pieces(exc)
            wx.MessageBox(f"{tr('The audio could not be made')}: {exc}{more}", APP_NAME, wx.ICON_ERROR, self)
            return
        self._speech_done(tr("Saved {n} audio file(s) in {folder}.").format(
            n=len(files), folder=report.get("folder", opts["folder"])), report.get("missing"))

    def on_save_daisy(self, evt):
        self._spoken_pages(self._save_daisy)

    def _save_daisy(self):
        from . import audiobook
        from .ocr.indic import language_tag
        src = self.doc.save_path or self.doc.path
        pages = [p.blocks or [] for p in self.doc.pages]
        labels = [p.label or str(i + 1) for i, p in enumerate(self.doc.pages)]
        lang = self.config["export"].get("html_lang", "auto")
        if not lang or lang == "auto":
            lang = language_tag(" ".join(b.plain() for page in pages for b in page)[:20000])
        parent = Path(os.path.dirname(src))
        name = f"{Path(self.doc.path).stem} - DAISY"
        n = 2
        while (parent / name).exists() and any((parent / name).iterdir()):
            name = f"{Path(self.doc.path).stem} - DAISY {n}"
            n += 1
        with SpeechFileDialog(self, self.config, daisy=True, pages=pages, labels=labels,
                              book=name, folder=str(parent), title=self.doc.title, lang=lang) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            opts = d.options()
        folder = Path(opts["folder"]) / opts["book_folder"]
        report: dict = {}
        self.reader.stop()
        try:
            run_with_progress(self, tr("DAISY book"), tr("Making the DAISY book"),
                              lambda prog, cancel: audiobook.export_daisy(
                                  pages, str(folder), opts["title"], opts["speech"], opts["lang"] or lang,
                                  labels, prog, cancel, report=report, split=opts["split"],
                                  audio_format=opts["format"], bitrate=opts["bitrate"], level=opts["level"],
                                  author=opts["author"], publisher=opts["publisher"],
                                  identifier=opts["identifier"], page_numbers=opts["page_numbers"],
                                  pause=opts["pause"], heading_pause=opts["heading_pause"],
                                  make_zip=opts["zip"]))
        except (audiobook.Cancelled, OcrCancelled) as exc:
            self.announce(tr("Stopped. No DAISY book was made.") + self._kept_pieces(exc))
            return
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.exception("DAISY export failed")
            wx.MessageBox(f"{tr('The DAISY book could not be made')}: {exc}{self._kept_pieces(exc)}",
                          APP_NAME, wx.ICON_ERROR, self)
            return
        msg = tr("DAISY book saved in {folder}. Open its ncc.html in a DAISY player.").format(folder=folder.name)
        if report.get("zip"):
            msg += " " + tr("The ZIP file is {name}.").format(name=Path(report["zip"]).name)
        self._speech_done(msg, report.get("missing"))

    def _export_checked(self, path, fmt, pages, braille_cfg=None) -> bool:
        self.sync_page()
        if pages is None:
            if not self.load_all_pages():
                return False
            pages = list(range(self.doc.page_count))
        pending = [i for i in pages if self.doc.pages[i].needs_ocr]
        if pending and self.doc.image_renderer:
            ans = wx.MessageBox(f"{len(pending)} page(s) have no text yet. Recognise them with OCR "
                                "before saving?", APP_NAME,
                                wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION, self)
            if ans == wx.CANCEL:
                return False
            if ans == wx.YES:
                self.ocr_pages(pending, on_done=lambda: self._export(path, fmt, pages, braille_cfg))
                return False
        return self._export(path, fmt, pages, braille_cfg)

    def _export(self, path, fmt, pages, braille_cfg=None) -> bool:
        whole = len(pages) == self.doc.page_count
        blocks = []
        for i in pages:
            page = self.doc.pages[i]
            extra = [Block(PARAGRAPH, f"[{lab}] {text}") for lab, text in page.notes.items()]
            blocks.append(list(page.blocks or []) + extra)
        if fmt in ("brf", "ubrl"):
            from .braille import print_labels       # parts of a long text are not print pages
            labels = print_labels(self.doc.pages, list(pages))
        else:
            labels = [self.doc.pages[i].label or str(i + 1) for i in pages]
        try:
            with wx.BusyCursor():
                exporters.export(blocks, path, fmt, self.doc.title, self.config, labels,
                                 braille_cfg, self.doc.source, self.doc.footnotes)
        except Exception as exc:
            log.exception("export failed")
            wx.MessageBox(f"Could not save {os.path.basename(path)}:\n{exc}", APP_NAME,
                          wx.ICON_ERROR, self)
            return False
        if whole and fmt not in ("brf", "ubrl"):          # braille is a copy, not the document
            self.doc.save_path, self.doc.save_format = path, fmt
            self.doc.modified = False
        self.config.save()
        self.update_title()
        self.announce(f"Saved {os.path.basename(path)}")
        return True

    # ==================================================================
    # tools
    # ==================================================================
    def _query_text(self) -> str:
        if self.doc_mode:
            return self.docview.call("query") or ""
        a, b = self.view.selection()
        value = self.view.value()
        if a != b:
            return value[a:b]
        # word at the caret
        i = self.view.caret()
        s = i
        while s > 0 and (value[s - 1].isalnum() or value[s - 1] in "‌‍'-" or
                         ord(value[s - 1]) > 0x900):
            s -= 1
        e = i
        while e < len(value) and (value[e].isalnum() or value[e] in "‌‍'-" or
                                  ord(value[e]) > 0x900):
            e += 1
        return value[s:e]

    def web_search(self, kind: str):
        q = self._query_text().strip()
        if not q or self.view.placeholder and not self.doc:
            self.announce("Select some text first")
            wx.Bell()
            return
        open_url(search_url(self.config, q, kind))
        self.announce(f"Opening browser for {q[:60]}")

    def on_web_config(self, evt):
        dlg = WebSearchDialog(self, self.config)
        dlg.ShowModal()
        dlg.Destroy()

    def on_statistics(self, evt):
        if not self.doc:
            return
        self.sync_page()
        lines = []
        if not self.doc_mode:
            page = self.lib.text_stats(self.view.value().replace("\v", "\n"))
            lines = [f"Current page ({self.page_index + 1}):"]
            lines += [f"  {k.replace('_', ' ').capitalize()}: {v}" for k, v in page.items()]
        if self.load_all_pages():
            text = "\n\n".join(page_display_text(p.blocks or []) for p in self.doc.pages)
            doc = self.lib.text_stats(text.replace("\v", "\n"))
            lines += ["", f"Whole document ({self.doc.page_count} pages):"]
            lines += [f"  {k.replace('_', ' ').capitalize()}: {v}" for k, v in doc.items()]
            heads = sum(1 for p in self.doc.pages for b in (p.blocks or []) if b.kind == HEADING)
            tables = sum(1 for p in self.doc.pages for b in (p.blocks or []) if b.kind == TABLE)
            empty = sum(1 for p in self.doc.pages if not p.blocks)
            ocrp = sum(1 for p in self.doc.pages if p.source == "ocr")
            lines += [f"  Headings: {heads}", f"  Tables: {tables}",
                      f"  Pages without text: {empty}", f"  Pages recognised with OCR: {ocrp}"]
        TextInfoDialog(self, "Document statistics", "\n".join(lines)).ShowModal()

    # ------------------------------------------------------------------
    # convert files, transliterate
    # ------------------------------------------------------------------
    def on_convert(self, evt):
        from .convert import can_convert
        from .convertdlg import run_convert_dialog
        files = []
        if self.doc and self.doc.path and can_convert(self.doc.path):
            self.sync_page()
            if self.doc.modified or (self.doc_mode and self.docview.is_modified()):
                ans = wx.MessageBox("The file on the disk is converted, and this document has "
                                    "changes that are not saved. Save them first?", APP_NAME,
                                    wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION, self)
                if ans == wx.CANCEL or (ans == wx.YES and not self.save()):
                    return
            files.append(self.doc.save_path if self.doc.save_path and
                         can_convert(self.doc.save_path) else self.doc.path)
        run_convert_dialog(self, self.config, files)

    def _document_preview(self, limit: int) -> str:
        """The beginning of the document's text (only pages already read)."""
        if self.doc_mode:
            return (self.docview.call("flat") or "")[:limit]
        parts, size = [], 0
        for i in range(self.doc.page_count):
            if size >= limit:
                break
            page = self.doc.pages[i]
            if page.blocks is None and i > self.page_index + 3:
                break
            text = page_display_text(self.doc.ensure_page(i).blocks or [])
            parts.append(text)
            size += len(text)
        return "\n\n".join(parts)[:limit]

    def on_transliterate(self, evt):
        from .convertdlg import (PREVIEW_CHARS, TR_COPY, TR_REPLACE, TR_SAVE,
                                 TransliterateDialog)
        texts = {}
        if self.doc:
            try:
                sel = self._selected_text()
                if sel:
                    texts["selection"] = sel.replace("\v", "\n")
                if not self.doc_mode and not self.view.placeholder:
                    texts["page"] = self.view.value().replace("\v", "\n")
                texts["document"] = self._document_preview(PREVIEW_CHARS).replace("\v", "\n")
            except RuntimeError as exc:                 # the document view is not ready
                log.info("transliterate: %s", exc)
        dlg = TransliterateDialog(self, self.config, texts, self.doc_mode)
        action = dlg.ShowModal()
        scope, typed, fn = dlg.scope_key, dlg.typed_text, dlg.transliterate
        target, source = dlg.target_key, dlg.source_key
        digits = dlg.digits.GetValue()
        dlg.Destroy()
        if action not in (TR_COPY, TR_REPLACE, TR_SAVE):
            return
        from . import translit
        name = tr(translit.label(target))
        try:
            if action == TR_COPY:
                if scope == "document":
                    pages = self._translit_document(target, source, digits)
                    if pages is None:
                        return
                    text = "\n\n".join(page_display_text(p) for p, _ in pages)
                elif scope == "typed":
                    text = fn(typed)
                else:
                    text = fn(texts.get(scope, ""))
                self._clip(text, "Transliterated text")
            elif action == TR_REPLACE:
                self._translit_replace(scope, fn, target, source, digits, name)
            else:
                self._translit_save(scope, fn, typed, texts, target, source, digits, name)
        except ValueError as exc:
            wx.MessageBox(str(exc), "Transliterate", wx.ICON_ERROR, self)

    def _translit_document(self, target, source, digits):
        """Every page's blocks and notes, transliterated: [(blocks, notes), ...] or None."""
        from .translit import transliterate_blocks, transliterate_notes
        self.sync_page()
        if not self.load_all_pages():
            return None
        doc = self.doc

        def work(progress, cancel):
            out = []
            for i, p in enumerate(doc.pages):
                if cancel.is_set():
                    return None
                progress(i, doc.page_count, "Transliterating")
                out.append((transliterate_blocks(p.blocks or [], target, source, digits),
                            transliterate_notes(p.notes, target, source, digits)))
            return out

        return run_with_progress(self, "Transliterate", "Transliterating", work, delay=0.5)

    def _translit_replace(self, scope, fn, target, source, digits, name):
        from .translit import transliterate_blocks, transliterate_notes
        if not self.doc:
            return
        if scope == "selection":
            if self.doc_mode:
                a, b = self.docview.call("selection")
                if a == b:
                    return
                flat = self.docview.call("flat") or ""
                new = fn(flat[a:b])
                self.docview.call("replace", [[a, b - a, new]])
            else:
                value = self.view.value()
                a, b = self.view.selection()
                if a == b or self.view.placeholder:
                    return
                new = fn(value[a:b])
                self.view.ctrl.Replace(self.view.to_ctrl(a, value), self.view.to_ctrl(b, value),
                                       new)
                self.view.dirty = True
                self.view.select(a, a + len(new))
            self.update_title()
            self.announce(tr("Selection written in {name}").format(name=name))
            return
        question = (tr("Write the text of this page in {name}?") if scope == "page" else
                    tr("Write the text of the whole document in {name}?")).format(name=name)
        if wx.MessageBox(question + " " + tr("To keep the original, save the result with Save "
                                             "as under another name afterwards."),
                         "Transliterate", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            return
        if scope == "page" and not self.doc_mode:
            self.sync_page()
            page = self.doc.ensure_page(self.page_index)
            if not page.blocks:
                return
            caret = self.view.caret()
            page.blocks = transliterate_blocks(page.blocks, target, source, digits)
            page.notes = transliterate_notes(page.notes, target, source, digits)
            page.source = "edited"
            self.doc.modified = True
            self.render_current(caret=min(caret, len(self.view.value())))
            self.update_title()
            self.announce(tr("Page written in {name}").format(name=name))
            return
        in_doc_view = self.doc_mode
        if in_doc_view:
            self.leave_doc_mode(render=True)
        pages = self._translit_document(target, source, digits)
        if pages is not None:
            for p, (blocks, notes) in zip(self.doc.pages, pages):
                if p.blocks:
                    p.blocks, p.notes, p.source = blocks, notes, "edited"
            self.doc.footnotes = transliterate_notes(self.doc.footnotes, target, source, digits)
            self.doc.modified = True
        if in_doc_view:
            self.enter_doc_mode(announce=False)
        else:
            self.render_current()
        self.update_title()
        if pages is not None:
            self.announce(tr("Document written in {name}").format(name=name))

    def _translit_save(self, scope, fn, typed, texts, target, source, digits, name):
        from .importers import text_to_blocks
        from .translit import transliterate_blocks, transliterate_notes
        notes = None
        if scope == "document":
            pages = self._translit_document(target, source, digits)
            if pages is None:
                return
            blocks = [list(b) + [Block(PARAGRAPH, f"[{lab}] {t}") for lab, t in n.items()]
                      for b, n in pages]
            notes = transliterate_notes(self.doc.footnotes, target, source, digits)
        elif scope == "page" and self.doc and not self.doc_mode:
            self.sync_page()
            page = self.doc.ensure_page(self.page_index)
            blocks = [transliterate_blocks(page.blocks or [], target, source, digits)]
        else:
            blocks = [text_to_blocks(fn(typed if scope == "typed" else texts.get(scope, "")))]
        ex = self.config["export"]
        keys = [k for k, _, _ in exporters.FORMATS if k != "brf"]
        fmts = [f for f in exporters.FORMATS if f[0] != "brf"]
        last = ex.get("last_format", "docx")
        last = last if last in keys else "docx"
        src = (self.doc.save_path or self.doc.path) if self.doc else ""
        stem = (Path(self.doc.path).stem if self.doc else "Text") + f" - {name}"
        with wx.FileDialog(self, tr("Save the transliterated text as"),
                           defaultDir=os.path.dirname(src) if src else "",
                           defaultFile=stem + dict((k, e) for k, _, e in fmts)[last],
                           wildcard="|".join(f"{d}|*{e}" for _, d, e in fmts),
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            d.SetFilterIndex(keys.index(last))
            if d.ShowModal() != wx.ID_OK:
                return
            path, fmt = d.GetPath(), keys[d.GetFilterIndex()]
        want = dict((k, e) for k, _, e in fmts)[fmt]
        if exporters.format_for_path(path, "") != fmt:
            path += want
        if self.doc and os.path.normcase(os.path.abspath(path)) == \
                os.path.normcase(os.path.abspath(self.doc.path)):
            wx.MessageBox("Choose another name: this is the document's own file.",
                          "Transliterate", wx.ICON_INFORMATION, self)
            return
        title = self.doc.title if self.doc else stem
        try:
            with wx.BusyCursor():
                exporters.export(blocks, path, fmt, title, self.config, notes=notes)
        except Exception as exc:  # noqa: BLE001
            log.exception("saving the transliteration failed")
            wx.MessageBox(f"Could not save {os.path.basename(path)}:\n{exc}", APP_NAME,
                          wx.ICON_ERROR, self)
            return
        self.announce(f"Saved {os.path.basename(path)}")

    def on_properties(self, evt):
        if not self.doc:
            return
        d = self.doc
        lines = [f"Title: {d.title}", f"File: {d.path}", f"Type: {d.kind.upper()}",
                 f"Pages: {d.page_count}"]
        try:
            lines.append(f"Size: {os.path.getsize(d.path) / 1024:.1f} KB")
        except OSError:
            pass
        for k, v in d.metadata.items():
            if k not in ("title", "pages") and v not in ("", None):
                lines.append(f"{k.capitalize()}: {v}")
        if d.save_path:
            lines.append(f"Last saved as: {d.save_path}")
        TextInfoDialog(self, "Document properties", "\n".join(lines)).ShowModal()

    def on_preferences(self, evt):
        self._keep_changes()
        dlg = PreferencesDialog(self, self.config, self.speaker.sapi.voices())
        old_wrap = self.config["view"].get("word_wrap")
        old_keep = native.keep_lines
        if dlg.ShowModal() == wx.ID_OK:
            self.speaker.apply_settings()
            native.keep_lines = bool(self.config["general"].get("keep_line_breaks", True))
            if self.doc and native.keep_lines != old_keep:
                self.announce("The new line setting is used when the document is opened again")
            if self.config["view"].get("word_wrap") != old_wrap:
                self._items["Wrap long lines"].Check(bool(self.config["view"]["word_wrap"]))
                self.view.recreate()
            theme = self.config["view"].get("theme")
            if theme in self._theme_items:
                self._theme_items[theme].Check()
            self.view.apply_theme()
            self.rerender()
        dlg.Destroy()

    # ==================================================================
    # help
    # ==================================================================
    def on_manual(self, evt):
        if MANUAL.exists():
            open_file(str(MANUAL))
        else:
            wx.MessageBox(f"The manual was not found at {MANUAL}", APP_NAME, wx.ICON_WARNING, self)

    def on_shortcuts(self, evt):
        lines, last = [], None
        for menu, name, accel in self.shortcuts:
            if menu != last:
                lines.append(("" if last is None else "\n") + f"{menu} menu")
                last = menu
            lines.append(f"  {accel:<22} {name}")
        lines += ["", "In the editor", "  Ctrl+Up / Ctrl+Down    previous / next paragraph",
                  "  Escape                 stop reading aloud, or stop recognition",
                  "  Applications key       menu for the text at the cursor (copy, search, read, format)",
                  "", "In lists", "  Applications key       menu for the selected line"]
        TextInfoDialog(self, "Keyboard shortcuts", "\n".join(lines), size=(640, 600)).ShowModal()

    def on_feedback(self, evt):
        dlg = FeedbackDialog(self, self.config, str(log_dir() / LOG_FILE_NAME))
        dlg.ShowModal()
        dlg.Destroy()

    def on_save_log(self, evt):
        src = log_dir() / LOG_FILE_NAME
        with wx.FileDialog(self, "Save application log", defaultFile="sharadareader-log.txt",
                           wildcard="Text files (*.txt)|*.txt|All files|*.*",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            if d.ShowModal() == wx.ID_OK:
                for h in logging.getLogger().handlers:
                    h.flush()
                try:
                    shutil.copyfile(src, d.GetPath())
                except OSError as exc:
                    wx.MessageBox(f"Could not save the log:\n{exc}", APP_NAME, wx.ICON_ERROR, self)
                    return
                self.announce("Log saved")

    def on_check_updates(self, evt):
        """Help menu: ask GitHub for the latest release and say what was found."""
        if is_packaged():
            wx.MessageBox("This copy of Sharada Reader comes from the Microsoft Store, which updates "
                          "it by itself.", "Check for updates", wx.ICON_INFORMATION, self)
            return
        try:
            rel = run_with_progress(self, "Check for updates", "Asking GitHub for the latest version",
                                    lambda prog, cancel: updates.latest_release())
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.warning("update check failed: %s", exc)
            wx.MessageBox(f"The update check did not work: {exc}\n\nCheck the internet connection "
                          "and try again.", "Check for updates", wx.ICON_ERROR, self)
            return
        if not updates.worth_telling(rel, self.config["general"], automatic=False):
            wx.MessageBox(f"You have the latest version, {APP_VERSION}.", "Check for updates",
                          wx.ICON_INFORMATION, self)
            return
        self._offer_update(rel)

    def _check_updates_quietly(self):
        """The once-a-day check at start: runs in the background, says something only when a
        newer version is there, and only logs a failure (no internet is not worth a message)."""
        general = self.config["general"]
        general["last_update_check"] = time.time()

        def work():
            try:
                rel = updates.latest_release()
            except updates.UpdateError as exc:
                log.info("automatic update check: %s", exc)
                return
            if updates.worth_telling(rel, general, automatic=True):
                wx.CallAfter(self._offer_update, rel, True)

        threading.Thread(target=work, daemon=True, name="update-check").start()

    def _offer_update(self, rel, automatic: bool = False):
        if not self:
            return
        if automatic and not (self.IsActive() and wx.GetApp().IsActive()):
            # another program is in front, or one of our dialogs is open: offer it when the
            # user is back in this window (shown now, it could not take the focus and the
            # window would be locked behind it)
            self._when_back(self._offer_update, rel, True, attention=False)
            return
        dlg = UpdateDialog(self, rel, APP_VERSION)
        dlg.ShowModal()
        choice = dlg.choice
        dlg.Destroy()
        if choice == "page":
            open_url(rel.page)
        elif choice == "skip":
            self.config["general"]["skip_update_version"] = rel.version
            self.config.save()
            self.announce(f"Version {rel.version} skipped")
        elif choice == "install":
            self._install_update(rel)

    def _install_update(self, rel):
        try:
            path = run_with_progress(self, "Download update", f"Downloading {rel.setup_name}",
                                     lambda prog, cancel: updates.download_setup(rel, prog, cancel),
                                     "&Stop download")
        except updates.UpdateCancelled:
            self.announce("Download stopped")
            return
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.warning("update download failed: %s", exc)
            if wx.MessageBox(f"{exc}\n\nOpen the release page in your web browser instead?",
                             "Download update", wx.YES_NO | wx.ICON_ERROR, self) == wx.YES:
                open_url(rel.page)
            return
        if wx.MessageBox(f"The setup of Sharada Reader {rel.version} is saved as {path}.\n\n"
                         "Close Sharada Reader and start the setup now?", "Download update",
                         wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            self.announce("The setup is in your Downloads folder")
            return
        try:
            open_file(str(path))
        except OSError as exc:
            wx.MessageBox(f"The setup could not be started: {exc}", "Download update",
                          wx.ICON_ERROR, self)
            return
        self.Close()

    @staticmethod
    def _braille_version() -> str:
        from . import braille
        try:
            return f"liblouis {braille.load()}"
        except braille.BrailleError:
            return "liblouis not found"

    def on_about(self, evt):
        sr = self.speaker.screen_reader() or "none detected"
        text = (f"{APP_NAME} {APP_VERSION}\n{APP_TAGLINE} for PDF, Word, RTF, text and "
                "scanned books, with OCR and braille.\n\n"
                f"Native core: {self.lib.version} (C, built with GCC)\n"
                f"Python {platform.python_version()}, wxPython {wx.version()}\n"
                f"Screen reader: {sr}\n"
                f"OCR engines: Tesseract, Google Cloud Vision, Chrome / Windows OCR\n"
                f"Braille: {self._braille_version()}\n\n"
                "Free software under the GNU General Public License, version 3 or later. "
                "It comes with ABSOLUTELY NO WARRANTY.")
        wx.MessageBox(text, f"About {APP_NAME}", wx.ICON_INFORMATION, self)
