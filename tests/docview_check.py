"""Document view and life-cycle check, run by test_python.DocumentViewTests in its own process
(WebView2 and wx need a clean application).

1. A Word file opens in the document view; its structure and inline formatting read back
   exactly; formatting, find, navigation and saving work.
2. Every menu command is run in every state: nothing open, document view, page view of the
   same file, a text file, a PDF, and after closing. Dialogs are cancelled at once; any
   exception is a failure.

Prints "ALL OK" at the end when everything passed.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import wx  # noqa: E402

errors: list[str] = []


def hook(t, v, tb):
    errors.append("".join(traceback.format_exception(t, v, tb)))


sys.excepthook = hook

import sharadareader.app as A  # noqa: E402
from sharadareader import exporters, importers  # noqa: E402
from sharadareader.config import Config  # noqa: E402
from sharadareader.document import (BOLD, HEADING, ITALIC, LIST_ITEM, NUMBERED,  # noqa: E402
                                    PARAGRAPH, TABLE, Block)

TMP = Path(tempfile.mkdtemp(prefix="sharada_dv_"))
app = wx.App(False)
from sharadareader import wxlog  # noqa: E402
wxlog.install()                   # as the program does: no wx "Error" window keeps it from closing

# every dialog is cancelled at once, nothing outside the program is opened
_msgs: list[str] = []
wx.MessageBox = A.wx.MessageBox = lambda *a, **k: (_msgs.append(str(a[0]) if a else ""), wx.NO)[1]
for cls in (wx.Dialog, wx.FileDialog, wx.TextEntryDialog, wx.SingleChoiceDialog,
            wx.PasswordEntryDialog, wx.FontDialog, wx.MessageDialog, wx.DirDialog):
    cls.ShowModal = lambda self: wx.ID_CANCEL
webbrowser.open = lambda *a, **k: True
os.startfile = lambda *a, **k: None


def check(cond, what):
    if not cond:
        errors.append("CHECK FAILED: " + what)
        print("FAIL", what)


def run():
    cfg = Config(TMP / "c.json")
    cfg["speech"]["use_screen_reader"] = False
    cfg["general"]["auto_ocr_empty_pages"] = False
    cfg["ocr"]["ocr_next_page"] = False
    para = Block(PARAGRAPH, "Normal and bold words and italic end.")
    para.runs = [["Normal and ", 0], ["bold words", BOLD], [" and ", 0], ["italic", ITALIC],
                 [" end.", 0]]
    pages = [[Block(HEADING, "Annual Report", 1, "c"), para, Block(HEADING, "Section Two", 2),
              Block(LIST_ITEM, "first", 0, "l", NUMBERED),
              Block(LIST_ITEM, "second", 0, "l", NUMBERED), Block(LIST_ITEM, "bullet"),
              Block(TABLE, rows=[["Name", "Age"], ["Ravi", "30"]]),
              Block(PARAGRAPH, "ಕನ್ನಡ ಪಠ್ಯ  two  spaces\nand a line break.")]]
    docx = TMP / "doc.docx"
    exporters.export(pages, str(docx), "docx", "Report", cfg)
    txt = TMP / "plain.txt"
    txt.write_text("First line\nsecond line\n\nNext paragraph.\n", "utf-8")
    pdf = TMP / "p.pdf"
    import pymupdf
    p = pymupdf.open()
    pg = p.new_page()
    pg.insert_text((72, 80), "PDF text line", fontsize=12)
    p.save(str(pdf))
    p.close()

    f = A.MainFrame(cfg)
    # shown without taking the keyboard focus: what the user types elsewhere while the tests run
    # must not reach this window (an Alt press would open its menu and stop the test)
    f.ShowWithoutActivating()
    said: list[str] = []
    f.speaker.announce = lambda m, i=True: said.append(m)

    # ---------------------------------------------------------- 1. the document view
    f.open_path(str(docx))
    check(f.doc_mode, "Word file opens in the document view")
    got = f.docview.blocks()
    want = pages[0]
    check([(b.kind, b.text, b.level, b.flags & NUMBERED, b.runs, b.rows) for b in got] ==
          [(b.kind, b.text, b.level, b.flags & NUMBERED, b.runs, b.rows) for b in want],
          f"structure reads back exactly: {got}")
    check(got[0].align == "c", "alignment kept")
    check(f.docview.call("next", "h1,h2,h3,h4,h5,h6", False).startswith("Heading level 2"),
          "next heading")
    check("Table with 2 rows" in f.docview.call("next", "table", False), "next table")
    check(f.docview.call("where")["d"] == "Table, row 1, column 1", "where in table")
    f.find_state.text = "bold"
    f.find_next(False)
    check(f.docview.call("query") == "bold", "find selects the match")
    check(f.docview.call("fmt", "bold") is False, "bold off on a bold word")
    check(f.docview.is_modified(), "edit marks the document changed")
    f.find_state.text, f.find_state.replace = "Ravi", "Asha"
    f.replace_all()
    check("Asha" in f.docview.call("flat"), "replace all")
    f.sync_page()
    check(f.doc.modified and not f.docview.is_modified(), "changes go into the document")
    out = TMP / "saved.docx"
    check(f._export(str(out), "docx", list(range(f.doc.page_count))), "save as Word")
    back = importers.load_document(str(out), cfg).pages[0].blocks
    check(back[1].runs == [["Normal and bold", 0], [" words", 1], [" and ", 0],
                           ["italic", 2], [" end.", 0]], f"inline formatting saved: {back[1].runs}")
    check(any(b.kind == TABLE and b.rows[1][0] == "Asha" for b in back), "table saved")
    f.doc.modified = False

    # ---------------------------------------------------------- footnotes
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import footnote_samples as fs
    fdocx = fs.make_docx(TMP / "notes.docx")
    fpdf = fs.make_pdf(TMP / "notes.pdf")
    f.close_document()
    said.clear()
    f.open_path(str(fdocx))
    check(f.doc_mode and "3 footnotes" in said[-1], f"footnotes announced on opening: {said[-1:]}")
    check([b.text for b in f.docview.blocks()] ==
          ["Notes test", "Rama went to the forest.[1]", "He lived there fourteen years.[2][i]"],
          "references read back unchanged in the document view")
    f.next_note(False)
    check(said[-1].startswith("Footnote 1: Dandaka forest"), f"next footnote: {said[-1:]}")
    f.on_read_note(None)
    check(said[-1].startswith("Footnote 1:"), f"read footnote at the cursor: {said[-1:]}")
    f.next_note(False)
    f.next_note(False)
    check(said[-1] == "Footnote i: Valmiki Ramayana.", f"endnote: {said[-1:]}")
    f.next_note(False)
    check(said[-1] == "No next footnote", f"no more: {said[-1:]}")
    f.next_note(True)
    check(said[-1].startswith("Footnote 2:"), f"previous footnote: {said[-1:]}")
    check(f.docview.call("goNote", "1") and f.docview.call("noteAt") == "1", "go to footnote 1")
    f.on_doc_view(None)                                  # page view of the same file
    check(not f.doc_mode, "page view")
    f.view.set_caret(0)
    f.next_note(False)
    check(said[-1].startswith("Footnote 1:"), f"next footnote in the page view: {said[-1:]}")
    f.on_read_note(None)
    check(said[-1].startswith("Footnote 1:"), f"read footnote in the page view: {said[-1:]}")
    notes = f.doc.all_notes()
    check([n[2] for n in notes] == ["1", "2", "i"], f"list of footnotes: {notes}")
    f.doc.modified = False
    f.open_path(str(fpdf))
    check("2 footnotes" in " ".join(said[-2:]) or f._notes_on_page() == 2,
          f"PDF page footnotes: {said[-2:]}")
    f.view.set_caret(0)
    f.next_note(False)
    check(said[-1] == "Footnote 1: Dandaka forest, south of the Vindhyas.", f"PDF footnote: {said[-1:]}")
    f.next_note(False)
    check(said[-1] == "Footnote 2: As promised to Kaikeyi, the second queen.", f"PDF footnote 2: {said[-1:]}")
    f.close_document()
    said.clear()
    f.open_path(str(txt))
    f.next_note(False)
    check(said[-1] == "This document has no footnotes", f"no footnotes: {said[-1:]}")
    f.open_path(str(docx))
    check(f.doc_mode, "back to the first Word file")

    # ---------------------------------------------------------- go to page in the document view
    f.close_document()
    long_doc = TMP / "long.docx"
    exporters.export([[Block(HEADING, f"Chapter {i}", 1)] +
                      [Block(PARAGRAPH, f"Paragraph {i}.{k} " + "word " * 40) for k in range(4)]
                      for i in range(1, 6)], str(long_doc), "docx", "Long", cfg)
    cfg["general"]["page_chars"] = 900
    f.open_path(str(long_doc))
    check(f.doc_mode and f.docview.pages == f.doc.page_count > 3,
          f"page marks in the document view: {f.docview.pages} / {f.doc.page_count}")
    said.clear()
    f.go_to_page(2)
    check(said and said[-1].startswith(f"Page 3 of {f.docview.pages}"), f"go to page 3: {said[-1:]}")
    check(f.docview.call("pageAt") == 3, "the caret is on page 3")
    f.go_to_page(f.page_index + 1)                      # Ctrl+Page Down
    check(said[-1].startswith("Page 4 of"), f"next page: {said[-1:]}")
    f.go_to_page(10 ** 9)                               # Alt+End
    check(said[-1].startswith(f"Page {f.docview.pages} of"), f"last page: {said[-1:]}")
    f.on_where_am_i(None)
    check(f"Page {f.docview.pages} of" in said[-1], f"where am I tells the page: {said[-1:]}")
    # switching views keeps the page (it used to go back to page 1)
    f.go_to_page(2)
    f.on_doc_view(None)
    check(not f.doc_mode and f.page_index == 2, f"page view at the same page: {f.page_index + 1}")
    f.on_doc_view(None)
    check(f.doc_mode and f.docview.call("pageAt") == 3, "document view back at page 3")
    # closed in the document view, opened again at the same page
    f.close_document()
    f.open_path(str(long_doc))
    check(f.doc_mode and f.docview.call("pageAt") == 3, "opened again at page 3")
    f._restore_focus()                                   # back from another program: no error
    f._back_in_program()
    # a call to the page made from an event handled while another call waits for its answer
    # is refused at once: it used to wait forever and freeze the whole window
    from sharadareader.docview import DocViewBusy
    inner: list = []

    def nested():
        try:
            inner.append(f.docview.call("pageAt"))
        except DocViewBusy:
            inner.append("busy")

    wx.CallAfter(nested)
    outer = f.docview.call("flat")
    for _ in range(20):
        wx.Yield()
    check(bool(outer) and inner == ["busy"], f"a call inside another call is refused: {inner}")
    # a menu command that arrives during such a wait runs right after it
    ran: list = []
    test_id = wx.NewIdRef()
    f.Bind(wx.EVT_MENU, lambda e: ran.append(f.docview.busy), id=test_id)
    f._guard_menus()                                    # stays the first to be asked
    wx.CallAfter(lambda: wx.PostEvent(f.GetEventHandler(), wx.CommandEvent(wx.wxEVT_MENU, int(test_id))))
    f.docview.call("flat")
    end = time.time() + 5
    while not ran and time.time() < end:
        wx.Yield()
        time.sleep(0.02)
    check(ran == [0], f"a menu command during a page call runs after it: {ran}")
    f.Unbind(wx.EVT_MENU, id=test_id)
    # a message the program shows by itself waits while another program is in front
    if not f.IsActive():
        before = len(_msgs)
        f._when_back(wx.MessageBox, "test message", "t", wx.OK, f)
        check(len(_msgs) == before and f._on_return, "message kept for when the user comes back")
        f._on_return.clear()
    # page by page: a visible "Page N" line at every page start, never part of the saved text
    shown = f.docview.call("flat") or ""
    check("Page 2" in shown and f"Page {f.docview.pages}" in shown, "every page start shows 'Page N'")
    back = f.docview.blocks()
    check(back and not any(b.text.strip().startswith("Page ") for b in back),
          f"the page lines are not read back as text: {[b.text[:12] for b in back[:3]]}")
    f.doc.modified = False
    f.docview.dirty = False
    f.close_document()
    cfg["general"]["page_chars"] = 4000

    # ---------------------------------------------------------- OCR in the background
    import threading
    import time as _time
    import pymupdf as _pm
    from sharadareader.document import Block as _B
    scan = TMP / "scan.pdf"
    sp = _pm.open()
    for _ in range(5):
        sp.new_page()                                    # pages without text: they need OCR
    sp.save(str(scan))
    sp.close()
    order: list[int] = []

    class FakeEngine:
        key = "tesseract"
        cancel = None
        last_models: list = []
        last_confidence = 90.0

        def check(self):
            return True, ""

    def fake_recognize(doc, i, config, engine):
        _time.sleep(0.5)
        order.append(i)
        return [_B(PARAGRAPH, f"Recognised text of page {i + 1}.")]

    real_create, real_recognize = A.create_engine, A.recognize_page
    A.create_engine = lambda config: FakeEngine()
    A.recognize_page = fake_recognize
    try:
        f.open_path(str(scan))
        said.clear()
        f.ocr_pages(list(range(5)), background=True)
        check(f.ocr_progress is None and f._ocr_background, "no progress window in the background")
        check(any("in the background" in m for m in said), f"background announced: {said[-1:]}")
        for _ in range(30):                              # let the first page start
            wx.Yield()
            _time.sleep(0.02)
        working = f._ocr_working_on
        f.go_to_page(3)
        check(said[-1].endswith("Recognising this page next, please wait") or
              f._ocr_working_on == 3, f"the page the reader goes to is next: {said[-1:]}")
        f.on_where_am_i(None)
        check("Recognising in the background" in said[-1], f"progress in where am I: {said[-1:]}")
        end = _time.monotonic() + 20
        while f.ocr_thread and f.ocr_thread.is_alive() and _time.monotonic() < end:
            wx.Yield()
            _time.sleep(0.02)
        for _ in range(20):
            wx.Yield()
        # the page being recognised when the reader went to page 4 finishes, then page 4
        check(sorted(order) == [0, 1, 2, 3, 4] and working in order and
              order.index(3) == order.index(working) + 1, f"order of recognition: {order}, "
              f"working on {working} when the reader went to page 4")
        check(all(p.blocks and not p.needs_ocr for p in f.doc.pages), "every page recognised")
        check("Recognised text of page 4." in f.view.value(), "the page being read shows its text: "
              f"page {f.page_index + 1}, view {f.view.value()[:60]!r}, placeholder {f.view.placeholder}, "
              f"blocks {f.doc.pages[3].blocks}")
        check(any(m.startswith("Recognition in the background finished: 5") for m in said),
              f"end announced: {said[-3:]}")
        # the progress window's "Continue in the background"
        for p in f.doc.pages:
            p.blocks, p.needs_ocr = [], True
        order.clear()
        f.ocr_pages([0, 1, 2])
        check(f.ocr_progress is not None, "progress window without the background option")
        f._ocr_to_background()
        check(f.ocr_progress is None and f._ocr_background, "continued in the background")
        f.stop_ocr()
        end = _time.monotonic() + 10
        while f.ocr_thread and f.ocr_thread.is_alive() and _time.monotonic() < end:
            wx.Yield()
            _time.sleep(0.02)
        for _ in range(20):
            wx.Yield()
        check(not (f.ocr_thread and f.ocr_thread.is_alive()) and len(order) < 3,
              f"Stop ends a background job: {order}")
    finally:
        A.create_engine, A.recognize_page = real_create, real_recognize
    f.doc.modified = False
    f.close_document()
    f.open_path(str(docx))

    # ---------------------------------------------------------- 2. every command, every state
    mb = f.GetMenuBar()
    items = []

    def collect(menu, path):
        for it in menu.GetMenuItems():
            if it.IsSeparator():
                continue
            if it.GetSubMenu():
                collect(it.GetSubMenu(), path + [it.GetItemLabelText()])
            else:
                items.append((" > ".join(path + [it.GetItemLabelText()]), it.GetId()))

    for i in range(mb.GetMenuCount()):
        collect(mb.GetMenu(i), [mb.GetMenuLabelText(i)])
    skip = ("Exit", "Close", "Full screen", "Recognise page", "Train OCR", "Open log folder",
            "Use trained models", "Clear recent documents")
    items = [(n, i) for n, i in items if not any(n.endswith(s) for s in skip)
             and "Recent documents" not in n]

    def all_commands(state):
        n0 = len(errors)
        for name, cid in items:
            if os.environ.get("DV_TRACE"):          # set DV_TRACE=1 to see each command
                sys.stderr.write("CMD " + name + "\n")
            evt = wx.CommandEvent(wx.wxEVT_MENU, cid)
            evt.SetEventObject(f)
            try:
                f.GetEventHandler().ProcessEvent(evt)
            except Exception:  # noqa: BLE001
                errors.append(f"{state}: {name}\n{traceback.format_exc()}")
            if f.reader.active:
                f.reader.stop()
            for _ in range(3):
                wx.Yield()
            if len(errors) > n0:
                errors[-1] = f"{state}: {name}\n" + errors[-1]
                n0 = len(errors)
        print(f"state '{state}': {len(items)} commands run")

    def settle(doc_view: bool | None = None):
        if f.doc:
            f.doc.modified = False
        if f.doc_mode:
            f.docview.dirty = False
        if doc_view is not None and f.doc and f.doc_mode != doc_view:
            f.on_doc_view(None)

    f.close_document()
    all_commands("nothing open")
    check(f.doc is None and not f.doc_mode, "still nothing open")

    f.open_path(str(docx))
    settle()
    all_commands("Word file, document view")
    settle(doc_view=False)
    check(not f.doc_mode, "page view of the Word file")
    all_commands("Word file, page view")
    settle(doc_view=True)
    check(f.doc_mode, "back to the document view")
    settle()
    f.close_document()
    check(f.doc is None and not f.doc_mode and not f.docview.shown, "closed from the document view")

    f.open_path(str(txt))
    check(not f.doc_mode, "text file opens in the page view")
    settle()
    all_commands("text file")
    settle()
    f.open_path(str(pdf))             # switching documents closes the text file
    check(f.doc is not None and f.doc.kind == "pdf" and not f.doc_mode, "PDF in the page view")
    f.on_doc_view(None)
    check(not f.doc_mode, "a PDF does not enter the document view")
    settle()
    all_commands("PDF")
    settle()
    f.open_path(str(docx))            # PDF -> Word: straight into the document view
    check(f.doc_mode, "switching from a PDF to a Word file")
    settle()
    f.open_path(str(txt))             # Word (document view) -> text file
    check(not f.doc_mode and f.view.ctrl.IsShown(), "switching from the document view")
    settle()
    f.close_document()
    all_commands("after closing")
    f.Close()
    # The window is destroyed when Windows is idle, after the Edge document view has shut down;
    # with the ~20 tool windows the commands opened that took over 5 s now and then.
    import time as _t
    closing = {"left": 150, "start": _t.monotonic()}

    def wait_closed():                       # the main window must really close (Exit works)
        if f and closing["left"] > 0:
            closing["left"] -= 1
            wx.CallLater(100, wait_closed)
            return
        print(f"main window closed after {_t.monotonic() - closing['start']:.1f} s" if not f else
              "main window still open after 15 s")
        if f:                                # say where closing waits, and what was asked last
            import faulthandler
            faulthandler.dump_traceback(all_threads=True)
            print("last messages:", _msgs[-4:], "document:", getattr(f.doc, "title", None))
        check(not f, "the main window closes")
        finish()

    wx.CallLater(100, wait_closed)


def finish():
    import threading as _t
    alive = [t.name for t in _t.enumerate() if t is not _t.main_thread()]
    tops = [w.GetTitle() for w in wx.GetTopLevelWindows()]
    print("threads at the end:", alive, "windows:", tops)
    for e in errors:
        print(e)
    print("ALL OK" if not errors else f"{len(errors)} PROBLEM(S)")
    import faulthandler
    faulthandler.dump_traceback_later(20, exit=True)     # a hang while exiting is reported
    app.ExitMainLoop()


def guarded():
    try:
        run()
    except Exception:  # noqa: BLE001
        errors.append(traceback.format_exc())
        finish()


keeper = wx.Frame(None)           # the main loop needs a window from the start
wx.CallLater(300, guarded)


def timeout():
    """Where the check was waiting when the time ran out (the main thread is then inside a
    nested event loop, so its stack names the step that never finished)."""
    import faulthandler
    sys.stdout.flush()
    faulthandler.dump_traceback(all_threads=True)
    errors.append("TIMEOUT in:\n" + "".join(traceback.format_stack(limit=14)[:-1]))
    finish()


wx.CallLater(240000, timeout)
app.MainLoop()
keeper.Destroy()
