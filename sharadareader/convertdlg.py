"""File, Convert file (pandoc); Tools, Transliterate; and the right-click menu's
"Convert with Sharada Reader" (SharadaReader.exe --convert-to FORMAT FILE, --convert FILE).

Every control is created right after its label, so screen readers say the label with it.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import wx

from . import convert, ctxmenu, translit
from .config import APP_NAME, open_file, open_url
from .dialogs import TextInfoDialog, add_field, run_with_progress, to_clipboard
from .i18n import tr

log = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# pandoc
# ----------------------------------------------------------------------
def ensure_pandoc(parent, config, ask: bool = True) -> Path | None:
    """pandoc.exe: found, or downloaded after asking. None when there is none."""
    cv = config["convert"]
    exe = convert.find_pandoc(cv.get("pandoc", ""))
    if exe:
        return exe
    if sys.platform != "win32":
        wx.MessageBox("Pandoc was not found. Install it with your system's package manager.",
                      "Convert files", wx.ICON_WARNING, parent)
        return None
    if not ask or wx.MessageBox(
            "Converting files needs pandoc, a free program (pandoc.org), and it was not found on "
            "this computer.\n\nDownload pandoc from its official page on GitHub now (about 40 MB)? "
            "The file is checked before it is used. You can also choose a pandoc.exe you have "
            "with the Pandoc program button of the Convert files window.",
            "Get pandoc", wx.YES_NO | wx.ICON_QUESTION, parent) != wx.YES:
        return None
    try:
        exe = run_with_progress(parent, "Get pandoc", "Downloading pandoc",
                                lambda prog, cancel: convert.download_pandoc(prog, cancel))
    except convert.ConvertCancelled:
        wx.MessageBox("The download was stopped. Nothing was installed.", "Get pandoc",
                      wx.ICON_INFORMATION, parent)
        return None
    except Exception as exc:  # noqa: BLE001 - shown to the user
        log.exception("pandoc download failed")
        if wx.MessageBox(tr("Pandoc could not be downloaded: {error}").format(error=exc) + "\n\n"
                         + tr("Open pandoc's download page in the browser?"), "Get pandoc",
                         wx.YES_NO | wx.ICON_ERROR, parent) == wx.YES:
            open_url(convert.PANDOC_PAGE)
        return None
    cv["pandoc"] = ""                       # found by itself in the download folder
    config.save()
    return exe


def _pandoc_label(config) -> str:
    exe = convert.find_pandoc(config["convert"].get("pandoc", ""))
    if not exe:
        return tr("Pandoc: not found. It is downloaded when you convert a file.") \
            if sys.platform == "win32" else tr("Pandoc: not found.")
    v = convert.pandoc_version(exe)
    return tr("Pandoc {version}: {path}").format(
        version=".".join(map(str, v)) if v else "?", path=exe)


# ----------------------------------------------------------------------
# converting
# ----------------------------------------------------------------------
def convert_files(parent, config, files: list[str], fmt: str, folder: str = "",
                  translit_to: str = "", speaker=None) -> list[Path]:
    """Convert the files with a progress window; report the results. Returns the files
    written."""
    exe = ensure_pandoc(parent, config)
    if exe is None:
        return []
    done: list[Path] = []
    notes: list[str] = []
    failed: list[str] = []

    def work(progress, cancel):
        for k, f in enumerate(files):
            if cancel.is_set():
                raise convert.ConvertCancelled("The conversion was stopped.")
            name = os.path.basename(f)
            progress(k, len(files), tr("Converting {name}").format(name=name))
            try:
                dest = convert.output_path(f, fmt, folder) if folder else None
                out, extra = convert.convert(
                    f, fmt, dest, config, exe, translit_to=translit_to,
                    progress=lambda d, t, msg=None: progress(k, len(files),
                                                             tr(msg) if msg else None),
                    cancel=cancel)
                done.append(out)
                notes.extend(f"{name}: {tr(n)}" for n in extra)
            except convert.ConvertCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - listed for the user
                log.warning("could not convert %s: %s", f, exc)
                failed.append(f"{name}: {tr(str(exc))}")

    try:
        run_with_progress(parent, "Convert files", tr("Converting {count} file(s)").format(
            count=len(files)), work, delay=1.0)
    except convert.ConvertCancelled:
        _say(parent, speaker, "Conversion stopped")
        return done
    except Exception as exc:  # noqa: BLE001
        wx.MessageBox(str(exc), "Convert files", wx.ICON_ERROR, parent)
        return done
    if failed or notes or len(files) > 1:
        lines = []
        if done:
            lines.append(tr("Converted:"))
            lines += [f"  {p}" for p in done]
        if failed:
            lines += ["", tr("Not converted:")] + [f"  {x}" for x in failed]
        if notes:
            lines += ["", tr("Notes:")] + [f"  {x}" for x in notes]
        TextInfoDialog(parent, "Convert files", "\n".join(lines).strip()).ShowModal()
    elif done:
        _say(parent, speaker, tr("Converted: {name}").format(name=done[0].name))
    if done and config["convert"].get("open_after"):
        try:
            open_file(done[0])
        except OSError as exc:
            wx.MessageBox(str(exc), "Convert files", wx.ICON_ERROR, parent)
    return done


def _say(parent, speaker, text: str):
    top = wx.GetTopLevelParent(parent) if parent else None
    if top is not None and hasattr(top, "announce"):
        top.announce(text)
    elif speaker is not None:
        speaker.announce(tr(text))


class ConvertDialog(wx.Dialog):
    """Choose files, the format to convert them into and where the new files go."""

    def __init__(self, parent, config, files: list[str] | None = None):
        super().__init__(parent, title="Convert files", size=(640, 600),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config = config
        cv = config["convert"]
        s = wx.BoxSizer(wx.VERTICAL)
        self.files = add_field(self, s, "&Files to convert:", lambda: wx.ListBox(
            self, choices=list(files or []), style=wx.LB_EXTENDED))
        s.GetItem(self.files).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        add = wx.Button(self, label="&Add files...")
        rem = wx.Button(self, label="&Remove")
        row.Add(add, 0, wx.RIGHT, 6)
        row.Add(rem, 0)
        s.Add(row, 0, wx.LEFT | wx.BOTTOM, 6)
        self.format = add_field(self, s, "Convert &to:", lambda: wx.Choice(
            self, choices=[o[1] for o in convert.OUTPUTS]), expand=False)
        keys = convert.OUTPUT_KEYS
        self.format.SetSelection(keys.index(cv.get("format")) if cv.get("format") in keys else 0)
        self.targets = [("", "No transliteration")] + translit.targets()
        self.translit = add_field(self, s, "Transliterate the te&xt into:", lambda: wx.Choice(
            self, choices=[label for _, label in self.targets]), expand=False)
        tkeys = [k for k, _ in self.targets]
        self.translit.SetSelection(tkeys.index(cv.get("translit", ""))
                                   if cv.get("translit", "") in tkeys else 0)
        self.other = wx.CheckBox(self, label="Save in another f&older (otherwise next to each file)")
        self.other.SetValue(bool(cv.get("folder")))
        s.Add(self.other, 0, wx.ALL, 6)
        frow = wx.BoxSizer(wx.HORIZONTAL)
        flabel = wx.StaticText(self, label="Fo&lder:")
        self.folder = wx.TextCtrl(self, value=cv.get("folder", ""))
        browse = wx.Button(self, label="&Browse...")
        frow.Add(flabel, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        frow.Add(self.folder, 1, wx.RIGHT, 6)
        frow.Add(browse, 0)
        s.Add(frow, 0, wx.EXPAND | wx.ALL, 6)
        self.open_after = wx.CheckBox(self, label="O&pen the converted file")
        self.open_after.SetValue(bool(cv.get("open_after")))
        s.Add(self.open_after, 0, wx.ALL, 6)
        self.pandoc = wx.StaticText(self, label=_pandoc_label(config))
        s.Add(self.pandoc, 0, wx.EXPAND | wx.ALL, 6)
        prow = wx.BoxSizer(wx.HORIZONTAL)
        choose = wx.Button(self, label="Pandoc pro&gram...")
        prow.Add(choose, 0, wx.RIGHT, 6)
        if sys.platform == "win32":
            get = wx.Button(self, label="&Download pandoc")
            prow.Add(get, 0)
            get.Bind(wx.EVT_BUTTON, self._on_download)
        s.Add(prow, 0, wx.LEFT | wx.BOTTOM, 6)
        btns = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, "&Convert")
        btns.AddButton(ok)
        btns.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        btns.Realize()
        s.Add(btns, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(s)
        ok.SetDefault()
        add.Bind(wx.EVT_BUTTON, self._on_add)
        rem.Bind(wx.EVT_BUTTON, self._on_remove)
        browse.Bind(wx.EVT_BUTTON, self._on_browse)
        choose.Bind(wx.EVT_BUTTON, self._on_choose)
        self.other.Bind(wx.EVT_CHECKBOX, lambda e: self._enable())
        self.files.Bind(wx.EVT_KEY_DOWN, self._on_key)
        ctxmenu.bind(self.files, self._file_menu)
        ok.Bind(wx.EVT_BUTTON, self._on_ok)
        self._enable()
        if self.files.GetCount():
            self.files.SetSelection(0)
            self.format.SetFocus()
        else:
            add.SetFocus()
        self.CentreOnParent()

    def _enable(self):
        on = self.other.GetValue()
        self.folder.Enable(on)

    def _file_menu(self) -> list:
        chosen = [self.files.GetString(i) for i in self.files.GetSelections()]
        return [("&Add files...", lambda: self._on_add(None)),
                ("&Remove\tDel", lambda: self._on_remove(None), bool(chosen)), None,
                ("Copy the &path", lambda: to_clipboard("\n".join(chosen)), bool(chosen))]

    def _on_key(self, evt):
        if evt.GetKeyCode() == wx.WXK_DELETE:
            self._on_remove(None)
        else:
            evt.Skip()

    def _on_add(self, evt):
        with wx.FileDialog(self, tr("Files to convert"), wildcard=convert.open_wildcard(),
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            have = set(self.files.GetStrings())
            for p in d.GetPaths():
                if p not in have:
                    self.files.Append(p)
        self.files.SetFocus()

    def _on_remove(self, evt):
        for i in sorted(self.files.GetSelections(), reverse=True):
            self.files.Delete(i)
        if self.files.GetCount():
            self.files.SetSelection(0)

    def _on_browse(self, evt):
        with wx.DirDialog(self, tr("Save the converted files in"), self.folder.GetValue()) as d:
            if d.ShowModal() == wx.ID_OK:
                self.folder.SetValue(d.GetPath())
                self.other.SetValue(True)
                self._enable()

    def _on_choose(self, evt):
        wild = "pandoc.exe|pandoc.exe|Programs (*.exe)|*.exe" if sys.platform == "win32" else "*"
        with wx.FileDialog(self, tr("Pandoc program"), wildcard=wild,
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            path = d.GetPath()
        if not convert.pandoc_version(Path(path)):
            wx.MessageBox("This program did not answer like pandoc.", "Convert files",
                          wx.ICON_ERROR, self)
            return
        self.config["convert"]["pandoc"] = path
        self.pandoc.SetLabel(_pandoc_label(self.config))
        self.Layout()

    def _on_download(self, evt):
        cv = self.config["convert"]
        saved, cv["pandoc"] = cv.get("pandoc", ""), ""
        if convert.find_pandoc() and wx.MessageBox(
                "Pandoc is already on this computer. Download the newest pandoc anyway?",
                "Get pandoc", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            cv["pandoc"] = saved
            return
        try:
            run_with_progress(self, "Get pandoc", "Downloading pandoc",
                              lambda prog, cancel: convert.download_pandoc(prog, cancel))
        except convert.ConvertCancelled:
            cv["pandoc"] = saved
            return
        except Exception as exc:  # noqa: BLE001
            cv["pandoc"] = saved
            wx.MessageBox(tr("Pandoc could not be downloaded: {error}").format(error=exc),
                          "Get pandoc", wx.ICON_ERROR, self)
            return
        self.pandoc.SetLabel(_pandoc_label(self.config))
        self.Layout()
        wx.MessageBox("Pandoc is ready.", "Get pandoc", wx.ICON_INFORMATION, self)

    def _on_ok(self, evt):
        if not self.files.GetCount():
            wx.MessageBox("Add the files to convert first.", "Convert files",
                          wx.ICON_INFORMATION, self)
            return
        if self.other.GetValue() and not os.path.isdir(self.folder.GetValue()):
            wx.MessageBox("Choose a folder that exists for the converted files.",
                          "Convert files", wx.ICON_INFORMATION, self)
            self.folder.SetFocus()
            return
        cv = self.config["convert"]
        cv["format"] = convert.OUTPUT_KEYS[self.format.GetSelection()]
        cv["translit"] = self.targets[max(0, self.translit.GetSelection())][0]
        cv["folder"] = self.folder.GetValue() if self.other.GetValue() else ""
        cv["open_after"] = self.open_after.GetValue()
        self.config.save()
        self.EndModal(wx.ID_OK)

    @property
    def paths(self) -> list[str]:
        return list(self.files.GetStrings())


def run_convert_dialog(parent, config, files: list[str] | None = None, speaker=None) -> list[Path]:
    dlg = ConvertDialog(parent, config, files)
    try:
        if dlg.ShowModal() != wx.ID_OK:
            return []
        paths = dlg.paths
    finally:
        dlg.Destroy()
    cv = config["convert"]
    return convert_files(parent, config, paths, cv["format"], cv.get("folder", ""),
                         cv.get("translit", ""), speaker)


def command_line(config, argv: list[str]) -> int:
    """--convert FILE...: the Convert file window for the files.
    --convert-to FORMAT FILE...: convert the files at once (the right-click menu)."""
    from .speech import Speaker
    speaker = Speaker(config)
    args = list(argv)
    mode = args.pop(0)
    fmt = ""
    if mode == "--convert-to":
        fmt = (args.pop(0) if args else "").lower().lstrip(".")
        if fmt not in convert.OUTPUT_KEYS:
            wx.MessageBox(tr("Unknown format: {fmt}").format(fmt=fmt or "?"), APP_NAME,
                          wx.ICON_ERROR)
            return 2
    files = [a for a in args if not a.startswith("--")]
    if mode == "--convert" or not files:
        done = run_convert_dialog(None, config, files, speaker)
    else:
        done = convert_files(None, config, files, fmt, "", "", speaker)
    if done and not speaker.screen_reader():
        _notify(tr("Converted: {name}").format(name=", ".join(p.name for p in done[:3])))
    return 0 if done else 1


def _notify(text: str):
    """A Windows notification (for people who see the screen); the program stays a few
    seconds so it can be shown."""
    try:
        import wx.adv
        n = wx.adv.NotificationMessage(APP_NAME, text)
        n.Show(5)
        frame = wx.Frame(None)                   # keeps the event loop for the notification
        wx.CallLater(5500, frame.Destroy)
        wx.GetApp().MainLoop()
    except Exception:  # noqa: BLE001
        log.debug("notification failed", exc_info=True)


# ----------------------------------------------------------------------
# transliteration
# ----------------------------------------------------------------------
TR_COPY, TR_REPLACE, TR_SAVE = 101, 102, 103
PREVIEW_CHARS = 20000


class TransliterateDialog(wx.Dialog):
    """Write text in another script: the selected text, this page, the whole document or text
    typed or pasted here. The result is shown as it changes; Copy, Replace in the document and
    Save as end the dialog with TR_COPY, TR_REPLACE or TR_SAVE (the main window does the work
    for the page and the document)."""

    SCOPES = [("selection", "The selected text"), ("page", "This page"),
              ("document", "The whole document"), ("typed", "Text I type or paste here")]

    def __init__(self, parent, config, texts: dict, doc_mode: bool = False):
        """texts: scope -> its text (or a beginning of it for "document"); scopes missing from
        it are not offered."""
        super().__init__(parent, title="Transliterate", size=(700, 640),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.config = config
        self.texts = dict(texts)
        tl = config["translit"]
        self.scopes = [(k, v) for k, v in self.SCOPES if k in self.texts or k == "typed"]
        s = wx.BoxSizer(wx.VERTICAL)
        self.scope = add_field(self, s, "&Text to transliterate:", lambda: wx.Choice(
            self, choices=[v for _, v in self.scopes]), expand=False)
        keys = [k for k, _ in self.scopes]
        want = tl.get("scope", "selection")
        if want not in keys:
            want = "selection" if "selection" in keys else ("page" if "page" in keys else
                                                            keys[0])
        self.scope.SetSelection(keys.index(want))
        self.sources = translit.sources()
        self.source = add_field(self, s, "&From:", lambda: wx.Choice(
            self, choices=[v for _, v in self.sources]), expand=False)
        skeys = [k for k, _ in self.sources]
        self.source.SetSelection(skeys.index(tl.get("source")) if tl.get("source") in skeys else 0)
        self.targets = translit.targets()
        self.target = add_field(self, s, "&Into:", lambda: wx.Choice(
            self, choices=[v for _, v in self.targets]), expand=False)
        tkeys = [k for k, _ in self.targets]
        self.target.SetSelection(tkeys.index(tl.get("target")) if tl.get("target") in tkeys
                                 else 0)
        self.digits = wx.CheckBox(self, label="Write the &numbers 0-9 in the script's own digits")
        self.digits.SetValue(bool(tl.get("digits")))
        s.Add(self.digits, 0, wx.ALL, 6)
        self.input = add_field(self, s, "Te&xt:", lambda: wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_RICH2))
        s.GetItem(self.input).SetProportion(1)
        self.result = add_field(self, s, "&Result:", lambda: wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2))
        s.GetItem(self.result).SetProportion(1)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.copy = wx.Button(self, TR_COPY, "&Copy result")
        self.replace = wx.Button(self, TR_REPLACE, "Re&place in the document")
        self.save = wx.Button(self, TR_SAVE, "&Save as...")
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        for b in (self.copy, self.replace, self.save, close):
            row.Add(b, 0, wx.ALL, 3)
        s.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizer(s)
        self._typed = ""
        self._timer = wx.CallLater(10, lambda: None)
        for c in (self.scope, self.source, self.target):
            c.Bind(wx.EVT_CHOICE, self._on_scope if c is self.scope else self._changed)
        self.digits.Bind(wx.EVT_CHECKBOX, self._changed)
        self.input.Bind(wx.EVT_TEXT, self._changed)
        for b in (self.copy, self.replace, self.save):
            b.Bind(wx.EVT_BUTTON, self._on_button)
        self._on_scope(None)
        self.scope.SetFocus()
        self.CentreOnParent()

    # ------------------------------------------------------------------
    @property
    def scope_key(self) -> str:
        return self.scopes[max(0, self.scope.GetSelection())][0]

    @property
    def source_key(self) -> str:
        return self.sources[max(0, self.source.GetSelection())][0]

    @property
    def target_key(self) -> str:
        return self.targets[max(0, self.target.GetSelection())][0]

    @property
    def typed_text(self) -> str:
        return self.input.GetValue()

    def _on_scope(self, evt):
        key = self.scope_key
        if key == "typed":
            self.input.ChangeValue(self._typed)
            self.input.SetEditable(True)
        else:
            if evt is not None and self.input.IsEditable():
                self._typed = self.input.GetValue()
            text = self.texts.get(key, "")
            if key == "document" and len(text) >= PREVIEW_CHARS:
                text = text[:PREVIEW_CHARS] + "\n..."
            self.input.ChangeValue(text)
            self.input.SetEditable(False)
        self.replace.Enable(key != "typed")
        self._update()

    def _changed(self, evt):
        if self._timer.IsRunning():
            self._timer.Stop()
        self._timer = wx.CallLater(300, self._update)

    def _update(self):
        if not self:
            return
        text = self.input.GetValue()[:PREVIEW_CHARS]
        try:
            out = translit.transliterate(text, self.target_key, self.source_key,
                                         self.digits.GetValue())
        except ValueError as exc:
            out = str(exc)
        self.result.ChangeValue(out)

    def _on_button(self, evt):
        if self.scope_key == "typed" and not self.typed_text.strip():
            wx.Bell()
            self.input.SetFocus()
            return
        tl = self.config["translit"]
        tl.update(scope=self.scope_key, source=self.source_key, target=self.target_key,
                  digits=self.digits.GetValue())
        self.config.save()
        if self._timer.IsRunning():
            self._timer.Stop()
        self.EndModal(evt.GetId())

    def transliterate(self, text: str) -> str:
        return translit.transliterate(text, self.target_key, self.source_key,
                                      self.digits.GetValue())
