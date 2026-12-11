"""Tools menu: Convert file with Pandoc, and Transliterate.

Convert file with Pandoc is also started from the Explorer menu of a file (the installer adds
"Convert with Sharada Reader"):

    SharadaReader.exe --convert "C:\\notes.docx"            the dialog, without the main window
    SharadaReader.exe --convert-to txt "C:\\notes.docx"     straight to a .txt file beside it
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import wx

from . import convert, translit
from .dialogs import _to_clipboard, add_field, run_with_progress
from .i18n import tr

log = logging.getLogger(__name__)

APP = "Sharada Reader"
PANDOC_PAGE = "https://pandoc.org/installing.html"


def _input_wildcard() -> str:
    exts = ";".join("*" + e for e in convert.input_extensions())
    return f"Files Pandoc can read ({exts})|{exts}|All files (*.*)|*.*"


# ----------------------------------------------------------------------
# Convert file with Pandoc
# ----------------------------------------------------------------------
class ConvertDialog(wx.Dialog):
    """Choose a file, the format to convert it to and where the new file goes."""

    def __init__(self, parent, config, path: str = "", standalone: bool = False):
        style = wx.DEFAULT_DIALOG_STYLE
        if standalone:
            # started from Explorer: no main window, so the dialog needs its own taskbar button
            style |= wx.DIALOG_NO_PARENT | wx.MINIMIZE_BOX
        super().__init__(parent, title="Convert file with Pandoc", style=style)
        self.config = config
        self.tools = config["tools"]
        self.result: Path | None = None
        s = wx.BoxSizer(wx.VERTICAL)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.file = add_field(self, s, "&File to convert:",
                              lambda: wx.TextCtrl(self, value=path, size=(440, -1)))
        browse = wx.Button(self, label="&Browse...")
        row.Add(browse, 0, wx.LEFT, 6)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.RIGHT, 6)

        self.kinds: list[str] = []
        self.target = add_field(self, s, "Convert &to:", lambda: wx.Choice(self))
        self.folder = add_field(self, s, "Save in f&older (empty = the folder of the file):",
                                lambda: wx.TextCtrl(self, value=self.tools.get("convert_folder", ""),
                                                    size=(440, -1)))
        row2 = wx.BoxSizer(wx.HORIZONTAL)
        folder_btn = wx.Button(self, label="Choose &folder...")
        row2.Add(folder_btn, 0)
        s.Add(row2, 0, wx.ALIGN_RIGHT | wx.RIGHT, 6)
        self.open_after = wx.CheckBox(self, label="&Open the new file in Sharada Reader")
        self.open_after.SetValue(bool(self.tools.get("convert_open", False)))
        s.Add(self.open_after, 0, wx.ALL, 6)

        self.pandoc_info = wx.StaticText(self, label="")
        s.Add(self.pandoc_info, 0, wx.ALL, 6)
        row3 = wx.BoxSizer(wx.HORIZONTAL)
        pandoc_btn = wx.Button(self, label="Choose &Pandoc program...")
        get_btn = wx.Button(self, label="&Get Pandoc (web page)")
        row3.Add(pandoc_btn, 0, wx.RIGHT, 6)
        row3.Add(get_btn, 0)
        s.Add(row3, 0, wx.ALL, 6)

        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, "Con&vert")
        ok.SetDefault()
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Close"))
        buttons.Realize()
        s.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(s)

        browse.Bind(wx.EVT_BUTTON, self.on_browse)
        folder_btn.Bind(wx.EVT_BUTTON, self.on_folder)
        pandoc_btn.Bind(wx.EVT_BUTTON, self.on_pandoc)
        get_btn.Bind(wx.EVT_BUTTON, lambda e: wx.LaunchDefaultBrowser(PANDOC_PAGE))
        self.file.Bind(wx.EVT_TEXT, lambda e: self._fill_targets())
        ok.Bind(wx.EVT_BUTTON, self.on_convert)
        self._fill_targets()
        self._show_pandoc()
        (self.target if path else self.file).SetFocus()
        if standalone:
            self.Centre()
        else:
            self.CentreOnParent()

    # -- helpers
    def _fill_targets(self):
        keep = self.kinds[self.target.GetSelection()] if self.kinds and self.target.GetSelection() >= 0 \
            else self.tools.get("convert_to", "docx")
        path = self.file.GetValue().strip()
        self.kinds = convert.targets_for(path) if path else list(convert.TARGET_ORDER)
        self.target.Set([tr(convert.WRITERS[k][2]) for k in self.kinds])
        self.target.SetSelection(self.kinds.index(keep) if keep in self.kinds else 0)

    def _pandoc(self):
        return convert.find_pandoc(self.tools.get("pandoc_path", ""))

    def _show_pandoc(self):
        p = self._pandoc()
        if p is None:
            self.pandoc_info.SetLabel(tr("Pandoc was not found on this computer."))
        else:
            ver = convert.pandoc_version(p)
            v = ".".join(map(str, ver)) if ver else "?"
            self.pandoc_info.SetLabel(f"Pandoc {v}: {p}")
        self.Layout()

    # -- events
    def on_browse(self, evt):
        cur = self.file.GetValue().strip()
        with wx.FileDialog(self, "Choose the file to convert", wildcard=_input_wildcard(),
                           defaultDir=str(Path(cur).parent) if cur else "",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self.file.SetValue(d.GetPath())
        self.target.SetFocus()

    def on_folder(self, evt):
        with wx.DirDialog(self, "Where should the new file be saved?",
                          defaultPath=self.folder.GetValue().strip()) as d:
            if d.ShowModal() == wx.ID_OK:
                self.folder.SetValue(d.GetPath())

    def on_pandoc(self, evt):
        with wx.FileDialog(self, "Choose pandoc.exe", wildcard="pandoc.exe|pandoc.exe|Programs (*.exe)|*.exe",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self.tools["pandoc_path"] = d.GetPath()
                self.config.save()
        self._show_pandoc()

    def on_convert(self, evt):
        path = self.file.GetValue().strip().strip('"')
        if not path or not os.path.isfile(path):
            wx.MessageBox("Choose a file that exists.", self.GetTitle(), wx.ICON_WARNING, self)
            self.file.SetFocus()
            return
        if not convert.can_read(path):
            wx.MessageBox(tr("Pandoc cannot read this kind of file. It reads:") + " "
                          + ", ".join(convert.input_extensions()), self.GetTitle(),
                          wx.ICON_WARNING, self)
            return
        pandoc = self._pandoc()
        if pandoc is None:
            if wx.MessageBox("Pandoc was not found on this computer. Pandoc is a free program that "
                             "converts documents; Sharada Reader uses it for this.\n\nOpen the "
                             "Pandoc download page now?", self.GetTitle(),
                             wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
                wx.LaunchDefaultBrowser(PANDOC_PAGE)
            return
        folder = self.folder.GetValue().strip()
        if folder and not os.path.isdir(folder):
            wx.MessageBox("The folder does not exist.", self.GetTitle(), wx.ICON_WARNING, self)
            self.folder.SetFocus()
            return
        target = self.kinds[self.target.GetSelection()]
        self.tools["convert_to"] = target
        self.tools["convert_folder"] = folder
        self.tools["convert_open"] = self.open_after.GetValue()
        self.config.save()
        out = do_convert(self, Path(path), target, Path(folder) if folder else None, pandoc)
        if out is not None:
            self.result = out
            self.EndModal(wx.ID_OK)


def do_convert(parent, src: Path, target: str, folder: Path | None, pandoc) -> Path | None:
    """Convert with a progress window; tells the person what happened. Returns the new file."""
    out = convert.output_path(src, target, folder)
    try:
        run_with_progress(parent, "Convert file with Pandoc",
                          f"{tr('Converting')} {src.name}: {tr(convert.WRITERS[target][2])}",
                          lambda prog, cancel: convert.convert(src, target, out, pandoc,
                                                               cancel=cancel),
                          delay=0.5)
    except convert.ConvertError as exc:
        stopped = str(exc) == convert.STOPPED
        wx.MessageBox(str(exc), "Convert file with Pandoc",
                      wx.ICON_INFORMATION if stopped else wx.ICON_ERROR, parent)
        return None
    except Exception as exc:  # noqa: BLE001 - shown to the person
        log.exception("conversion failed")
        wx.MessageBox(f"The file could not be converted: {exc}", "Convert file with Pandoc",
                      wx.ICON_ERROR, parent)
        return None
    log.info("converted %s -> %s", src, out)
    return out


def converted_message(parent, out: Path, allow_open: bool = True) -> str:
    """Says where the new file is; returns "open", "folder" or "close"."""
    dlg = wx.MessageDialog(parent, tr(f"Saved as {out.name}\nin {out.parent}"),
                           tr("Convert file with Pandoc"),
                           (wx.YES_NO | wx.CANCEL if allow_open else wx.YES_NO) | wx.ICON_INFORMATION)
    if allow_open:
        dlg.SetYesNoCancelLabels(tr("&Open it"), tr("Show in &folder"), tr("&Close"))
    else:
        dlg.SetYesNoLabels(tr("Show in &folder"), tr("&Close"))
    ans = dlg.ShowModal()
    dlg.Destroy()
    if allow_open:
        return {wx.ID_YES: "open", wx.ID_NO: "folder"}.get(ans, "close")
    return "folder" if ans == wx.ID_YES else "close"


def show_in_folder(path: Path):
    import subprocess
    try:
        subprocess.Popen(["explorer", "/select,", str(path)], stdin=subprocess.DEVNULL)
    except OSError:
        try:
            os.startfile(str(path.parent))
        except OSError:
            pass


def run_from_explorer(config, args: list[str]) -> int:
    """--convert FILE or --convert-to FORMAT FILE, started from the Explorer menu."""
    target = None
    files = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--convert-to" and i + 1 < len(args):
            target = args[i + 1].lower().lstrip(".")
            i += 2
            continue
        if not a.startswith("--"):
            files.append(a)
        i += 1
    path = files[0] if files else ""
    tools = config["tools"]
    if target and path and target in convert.WRITERS:
        pandoc = convert.find_pandoc(tools.get("pandoc_path", ""))
        if pandoc is None:
            wx.MessageBox("Pandoc was not found on this computer. Open Sharada Reader, Tools, "
                          "Convert file with Pandoc to choose it or to get it.",
                          "Convert file with Pandoc", wx.ICON_WARNING | wx.STAY_ON_TOP)
            return 1
        out = do_convert(None, Path(path), target, None, pandoc)
        if out is None:
            return 1
        if converted_message(None, out, allow_open=False) == "folder":
            show_in_folder(out)
        return 0
    dlg = ConvertDialog(None, config, path, standalone=True)
    dlg.Raise()
    ok = dlg.ShowModal() == wx.ID_OK
    out, open_it = dlg.result, dlg.open_after.GetValue()
    dlg.Destroy()
    if not ok or out is None:
        return 0
    if open_it:
        return _open_in_reader(out)
    if converted_message(None, out, allow_open=False) == "folder":
        show_in_folder(out)
    return 0


def _open_in_reader(path: Path) -> int:
    import subprocess
    import sys
    try:
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, str(path)], stdin=subprocess.DEVNULL)
        else:
            subprocess.Popen([sys.executable, "-m", "sharadareader", str(path)],
                             stdin=subprocess.DEVNULL)
    except OSError as exc:
        wx.MessageBox(f"Sharada Reader could not be started: {exc}", APP, wx.ICON_ERROR)
        return 1
    return 0


# ----------------------------------------------------------------------
# Transliterate
# ----------------------------------------------------------------------
class TransliterateDialog(wx.Dialog):
    """Text in one script written in another: the text box is filled with the selection or the
    page; the result can be copied, saved or opened as a new document."""

    def __init__(self, parent, config, text: str, on_open_text=None):
        super().__init__(parent, title="Transliterate", size=(720, 600),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config = config
        self.tools = config["tools"]
        self.on_open_text = on_open_text
        s = wx.BoxSizer(wx.VERTICAL)
        self.sources = translit.source_choices()
        self.targets = translit.choices()
        grid = wx.FlexGridSizer(2, 2, 6, 8)
        grid.Add(wx.StaticText(self, label="&From:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.src = wx.Choice(self, choices=[n for _, n in self.sources])
        grid.Add(self.src, 1, wx.EXPAND)
        grid.Add(wx.StaticText(self, label="&To:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.dst = wx.Choice(self, choices=[n for _, n in self.targets])
        grid.Add(self.dst, 1, wx.EXPAND)
        grid.AddGrowableCol(1)
        s.Add(grid, 0, wx.EXPAND | wx.ALL, 8)
        self.digits = wx.CheckBox(self, label="Write numbers with &0-9")
        self.digits.SetValue(bool(self.tools.get("translit_digits", False)))
        s.Add(self.digits, 0, wx.LEFT | wx.RIGHT, 8)
        self.input = add_field(self, s, "Te&xt:", lambda: wx.TextCtrl(
            self, value=text, style=wx.TE_MULTILINE | wx.TE_RICH2, size=(-1, 150)))
        s.GetItem(self.input).SetProportion(1)
        self.output = add_field(self, s, "&Result:", lambda: wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, size=(-1, 150)))
        s.GetItem(self.output).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        go = wx.Button(self, label="Trans&literate")
        copy = wx.Button(self, label="&Copy result")
        save = wx.Button(self, label="&Save result...")
        opened = wx.Button(self, label="Open result as a &document")
        swap = wx.Button(self, label="S&wap From and To")
        close = wx.Button(self, wx.ID_CLOSE, "Close")
        for b in (go, copy, save, opened, swap, close):
            row.Add(b, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 5)
        self.SetSizer(s)
        self._select(self.src, self.sources, self.tools.get("translit_from", translit.AUTO))
        self._select(self.dst, self.targets, self.tools.get("translit_to", "iso"))
        go.SetDefault()
        go.Bind(wx.EVT_BUTTON, lambda e: self.run())
        copy.Bind(wx.EVT_BUTTON, self.on_copy)
        save.Bind(wx.EVT_BUTTON, self.on_save)
        opened.Bind(wx.EVT_BUTTON, self.on_open)
        opened.Enable(on_open_text is not None)
        swap.Bind(wx.EVT_BUTTON, self.on_swap)
        # a result that no longer fits the text or the choices is cleared, so Copy, Save and Open
        # never give the old one
        self.input.Bind(wx.EVT_TEXT, self._stale)
        for ctrl in (self.src, self.dst):
            ctrl.Bind(wx.EVT_CHOICE, self._stale)
        self.digits.Bind(wx.EVT_CHECKBOX, self._stale)
        close.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE))
        self.SetEscapeId(wx.ID_CLOSE)
        self.Bind(wx.EVT_CLOSE, lambda e: self.EndModal(wx.ID_CLOSE))
        self.src.SetFocus()
        self.CentreOnParent()

    def _stale(self, evt):
        evt.Skip()
        if self.output.GetValue():
            self.output.SetValue("")

    @staticmethod
    def _select(ctrl, items, key):
        keys = [k for k, _ in items]
        ctrl.SetSelection(keys.index(key) if key in keys else 0)

    def _keys(self):
        return (self.sources[self.src.GetSelection()][0], self.targets[self.dst.GetSelection()][0])

    def result_text(self) -> str:
        source, target = self._keys()
        return translit.transliterate(self.input.GetValue(), source, target,
                                      western_digits=self.digits.GetValue())

    def run(self) -> str:
        source, target = self._keys()
        if source == target:
            wx.MessageBox("From and To are the same.", self.GetTitle(), wx.ICON_INFORMATION, self)
            return ""
        text = self.input.GetValue()
        if not text.strip():
            wx.MessageBox("There is no text to transliterate.", self.GetTitle(),
                          wx.ICON_INFORMATION, self)
            self.input.SetFocus()
            return ""
        with wx.BusyCursor():
            result = self.result_text()
        self.output.SetValue(result)
        self.tools["translit_from"], self.tools["translit_to"] = source, target
        self.tools["translit_digits"] = self.digits.GetValue()
        self.config.save()
        self.output.SetFocus()
        self.output.SetInsertionPoint(0)
        return result

    def _result(self) -> str:
        return self.output.GetValue() or self.run()

    def on_copy(self, evt):
        text = self._result()
        if text:
            _to_clipboard(text)

    def on_save(self, evt):
        text = self._result()
        if not text:
            return
        with wx.FileDialog(self, "Save the result", wildcard="Text file (*.txt)|*.txt",
                           defaultFile="transliterated.txt",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            path = d.GetPath()
        try:
            Path(path).write_text(text, encoding="utf-8-sig")
        except OSError as exc:
            wx.MessageBox(f"The file could not be saved: {exc}", self.GetTitle(), wx.ICON_ERROR, self)

    def on_open(self, evt):
        text = self._result()
        if text and self.on_open_text:
            self.EndModal(wx.ID_OK)
            wx.CallAfter(self.on_open_text, text, self._keys()[1])

    def on_swap(self, evt):
        source, target = self._keys()
        if source == translit.AUTO:
            source = translit.detect_script(self.input.GetValue()) or "kannada"
        self._select(self.src, self.sources, target)
        self._select(self.dst, self.targets, source)
        result = self.output.GetValue()
        if result:
            self.input.SetValue(result)     # (clears the result box through _stale)
            self.output.SetValue("")
        self.src.SetFocus()
