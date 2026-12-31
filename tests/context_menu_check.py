"""The menus of the Applications key, Shift+F10 and the right click, run by
test_python.ContextMenuTests in its own process: opens each one with real key presses and clicks,
reads its lines and its place, and chooses some.

Prints "ALL OK" at the end when everything passed.
"""
from __future__ import annotations

import os
import sys
import tempfile
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import wx  # noqa: E402

import menuprobe  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="sharada_menu_"))
app = wx.App(False)
import sharadareader.app as A  # noqa: E402
from sharadareader import dialogs, wxlog  # noqa: E402
from sharadareader.config import Config  # noqa: E402
from sharadareader.convertdlg import ConvertDialog  # noqa: E402

wxlog.install()
webbrowser.open = lambda *a, **k: True
os.startfile = lambda *a, **k: None
errors: list[str] = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        errors.append(what)


def run():
    cfg = Config(TMP / "c.json")
    cfg["speech"]["use_screen_reader"] = False
    cfg["general"]["auto_ocr_empty_pages"] = False
    cfg["ocr"]["ocr_next_page"] = False
    txt = TMP / "plain.txt"
    txt.write_text("First line\nsecond line\n\nNext paragraph.\n", "utf-8")
    from PIL import Image
    png = TMP / "page.png"
    Image.new("RGB", (400, 600), "white").save(png)

    f = A.MainFrame(cfg)
    said: list[str] = []
    f.speaker.announce = lambda m, i=True: said.append(m)
    f.Show()
    yield 1.0
    f.Raise()
    three = menuprobe.threeWays
    yield from three(check, "nothing open", f.view.ctrl, ["Open...", "Scan with camera..."])

    f.open_path(str(txt))
    yield 0.3
    f.view.set_caret(3)
    yield from three(check, "document text", f.view.ctrl, [
        "Paste", "Select all", "Search the web", "Define word", "Translate", "Read aloud from here",
        "Toggle bookmark", "Where am I", "Format", "Navigate"])
    before = len(f._bookmarks())
    yield from menuprobe.openMenu("apps", choose="Toggle bookmark")
    check(len(f._bookmarks()) == before + 1, "Toggle bookmark in the menu adds a bookmark")
    f.view.select(0, 5)
    menu = yield from menuprobe.openMenu("shift+f10")
    check(menu is not None and menu.has("Cut", "Copy"), f"with text selected, Cut and Copy: {menu!r}")
    check(f.view.ctrl.GetStringSelection() == "First", "the text stays selected")

    f.open_path(str(png))
    yield 0.5
    menu = yield from menuprobe.openMenu("apps")
    check(menu is not None and menu.has("Recognise page", "Page image", "Go to page"),
          f"a page without text: {menu!r}")
    f.on_page_image(None)
    yield 0.6
    picture = f._image_frames[-1]
    picture.Raise()
    yield from three(check, "page image window", picture.win, ["Zoom in", "Zoom out", "Fit width", "Close"])
    zoom = picture.zoom
    yield from menuprobe.openMenu("apps", choose="Zoom in")
    check(picture.zoom > zoom, "Zoom in in the menu")
    picture.Close()
    yield 0.3
    f.show_page_image_pane(True)
    yield 1.5
    check(f.page_image.IsShown(), "the page image is beside the text")
    yield from three(check, "page image beside the text", f.page_image,
                     ["Zoom in", "Zoom out", "Fit width", "Back to the text"])

    gone = []
    dlg = dialogs.ChoiceListDialog(f, "Bookmarks", "&Bookmarks:", ["one", "two", "three"], gone.append)
    dlg.Show()
    yield 0.3
    yield from three(check, "list of places", dlg.list, ["Go to", "Delete", "Copy this line", "Copy all the lines"])
    dlg.list.SetSelection(1)
    yield from menuprobe.openMenu("apps", choose="Delete")
    check(gone == [1] and list(dlg.list.GetStrings()) == ["one", "three"], f"Delete in the menu: {gone}")
    dlg.Destroy()

    dlg = dialogs.ElementsDialog(f, lambda kind, whole: [("Chapter 1", (0, 0)), ("Chapter 2", (0, 5))])
    dlg.Show()
    yield 0.3
    yield from three(check, "elements list", dlg.list, ["Go to", "Copy this line"])
    dlg.Destroy()

    dlg = dialogs.TextInfoDialog(f, "Properties", "one\ntwo\nthree")
    dlg.Show()
    yield 0.3
    yield from three(check, "text window", dlg.text, ["Copy all the text", "Select all", "Close"])
    dlg.Destroy()

    dlg = ConvertDialog(f, cfg, [str(txt), str(png)])
    dlg.Show()
    yield 0.3
    yield from three(check, "files to convert", dlg.files, ["Add files...", "Remove", "Copy the path"])
    yield from menuprobe.openMenu("apps", choose="Remove")
    check(dlg.files.GetCount() == 1, "Remove in the menu")
    dlg.Destroy()

    dlg = dialogs.PreferencesDialog(f, cfg, [])
    dlg.Show()
    book = next(w for w in dlg.GetChildren() if isinstance(w, wx.BookCtrlBase))
    book.SetSelection(book.FindPage(dlg.types.GetParent()))
    yield 0.3
    dlg.types.SetSelection(0)
    dlg.types.Check(0, True)
    yield from three(check, "file types to tick", dlg.types, ["Untick", "All types"])
    yield from menuprobe.openMenu("apps", choose="Untick")
    check(not dlg.types.IsChecked(0), "Untick in the menu")
    dlg.Destroy()
    f.Destroy()


def done(error):
    if error:
        errors.append(error)
    for e in errors:
        print(e)
    print("ALL OK" if not errors else f"{len(errors)} PROBLEM(S)", flush=True)
    os._exit(0 if not errors else 1)


keeper = wx.Frame(None)
wx.CallLater(300, lambda: menuprobe.run(run(), done))
wx.CallLater(200000, lambda: done("the time ran out"))
app.MainLoop()
