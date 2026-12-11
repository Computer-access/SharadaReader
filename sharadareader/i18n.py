"""Interface languages: English (built in), Kannada and Hindi (sharadareader/locale/*.json).

install(lang) is called once, before any window is made. It routes the labels of menus,
buttons, check boxes, tabs, dialogs, message boxes and announcements through tr(), so the
code itself keeps plain English strings. A catalog maps an English text (without its "&"
access key) to the translation; the access key letter is kept as "(&F)" so Alt+letter
still works with an Indian-language keyboard. "patterns" translate texts with numbers,
e.g. "Page 5 of 20". Untranslated texts stay in English.

Translators: copy locale/kn.json, translate the values, keep the keys. To list every text
of the interface: set SHARADA_I18N_COLLECT=<file> and run test.cmd.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

LANGUAGES = {"en": "English", "kn": "ಕನ್ನಡ (Kannada)", "hi": "हिन्दी (Hindi)"}
LOCALE_DIR = Path(__file__).resolve().parent / "locale"

_catalog: dict[str, str] = {}
_patterns: list[tuple[re.Pattern, str]] = []
_collect: set[str] | None = None
current = "en"


def load(lang: str) -> bool:
    global current
    _catalog.clear()
    _patterns.clear()
    current = "en"
    if lang in ("", "en"):
        return True
    path = LOCALE_DIR / f"{lang}.json"
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return False
    _catalog.update({k: v for k, v in data.get("texts", {}).items() if v})
    for rx, repl in data.get("patterns", []):
        try:
            _patterns.append((re.compile(rx), repl))
        except re.error:
            pass
    current = lang
    return True


def tr(text):
    """Translate one interface text (menu labels keep their "\\tCtrl+O" shortcut)."""
    if not isinstance(text, str) or not text:
        return text
    head, tab, accel = text.partition("\t")
    key = head.replace("&&", "\0").replace("&", "").replace("\0", "&").strip()
    if _collect is not None and key and not key.isdigit():
        _collect.add(key)
    if not _catalog:
        return text
    out = _catalog.get(key)
    if out is None:
        # a message may hold a file name with "&" in it: try the text as it is first
        whole = head.strip()
        for cand in ((whole, key) if whole != key else (key,)):
            for rx, repl in _patterns:
                if rx.fullmatch(cand):
                    out = rx.sub(repl, cand)
                    break
            if out is not None:
                if cand is whole:
                    return out + (tab + accel if tab else "")   # "&" was text, not a key
                break
    if out is None or out == key:
        return text
    m = re.search(r"&([^&\s])", head)
    if m and "&" not in out:
        out = f"{out} (&{m.group(1).upper()})"
    return out + (tab + accel if tab else "")


def _tr_list(items):
    return [tr(i) for i in items] if items else items


def install(lang: str):
    """Translate the interface into `lang` (call before the first window is created)."""
    global _collect
    target = os.environ.get("SHARADA_I18N_COLLECT")
    if target:
        _collect = set()
        import atexit
        atexit.register(lambda: Path(target).write_text(
            "\n".join(sorted(_collect)), "utf-8"))
    if not target and (lang in ("", "en") or not load(lang)):
        return                          # English: nothing to change
    if target:
        load(lang)
    import wx

    def label_at(index):
        def wrap(cls):
            class Translated(cls):
                def __init__(self, *args, **kw):
                    args = list(args)
                    if "label" in kw:
                        kw["label"] = tr(kw["label"])
                    elif len(args) > index:
                        args[index] = tr(args[index])
                    if "choices" in kw:
                        kw["choices"] = _tr_list(kw["choices"])
                    super().__init__(*args, **kw)

                def SetLabel(self, label):
                    super().SetLabel(tr(label))
            Translated.__name__ = cls.__name__
            return Translated
        return wrap

    for name in ("StaticText", "CheckBox", "Button", "RadioBox", "RadioButton"):
        setattr(wx, name, label_at(2)(getattr(wx, name)))

    class Choice(wx.Choice):
        def __init__(self, *args, **kw):
            if "choices" in kw:
                kw["choices"] = _tr_list(kw["choices"])
            super().__init__(*args, **kw)
    wx.Choice = Choice

    for cls in (wx.Dialog, wx.Frame):
        orig = cls.SetTitle
        cls.SetTitle = lambda self, title, _o=orig: _o(self, tr(title))

    class Dialog(wx.Dialog):
        def __init__(self, *args, **kw):
            if "title" in kw:
                kw["title"] = tr(kw["title"])
            elif len(args) > 2:
                args = list(args)
                args[2] = tr(args[2])
            super().__init__(*args, **kw)
    wx.Dialog = Dialog

    nb_add = wx.Notebook.AddPage
    wx.Notebook.AddPage = lambda self, page, text, *a, **k: nb_add(self, page, tr(text), *a, **k)
    sbs = wx.StaticBoxSizer

    class StaticBoxSizer(sbs):
        def __init__(self, *args, **kw):
            args = list(args)
            if len(args) > 2:
                args[2] = tr(args[2])
            if "label" in kw:
                kw["label"] = tr(kw["label"])
            super().__init__(*args, **kw)
    wx.StaticBoxSizer = StaticBoxSizer

    menu_append = wx.Menu.Append

    def append(self, *args, **kw):
        args = list(args)
        if len(args) >= 2 and isinstance(args[1], str):
            args[1] = tr(args[1])
        if len(args) >= 3 and isinstance(args[2], str):
            args[2] = tr(args[2])
        return menu_append(self, *args, **kw)
    wx.Menu.Append = append
    sub = wx.Menu.AppendSubMenu
    wx.Menu.AppendSubMenu = lambda self, submenu, text, *a, **k: sub(self, submenu, tr(text), *a, **k)
    radio = wx.Menu.AppendRadioItem
    wx.Menu.AppendRadioItem = lambda self, i, text, *a, **k: radio(self, i, tr(text), *a, **k)
    mb_append = wx.MenuBar.Append
    wx.MenuBar.Append = lambda self, menu, title: mb_append(self, menu, tr(title))
    add_tool = wx.ToolBar.AddTool

    def tool(self, toolId, label, bitmap, shortHelp="", *a, **k):
        return add_tool(self, toolId, tr(label), bitmap, tr(shortHelp), *a, **k)
    wx.ToolBar.AddTool = tool

    box = wx.MessageBox
    wx.MessageBox = lambda message, caption="Message", *a, **k: box(tr(message), tr(caption), *a, **k)
    choice_dlg = wx.SingleChoiceDialog

    class SingleChoiceDialog(choice_dlg):
        def __init__(self, parent, message, caption, choices, *a, **k):
            super().__init__(parent, tr(message), tr(caption), _tr_list(choices), *a, **k)
    wx.SingleChoiceDialog = SingleChoiceDialog


def collected() -> list[str]:
    return sorted(_collect or ())
