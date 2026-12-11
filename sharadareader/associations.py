"""Windows "Open with" entries for the file types chosen in Preferences, File types.

The installer adds Sharada Reader to "Open with" for the common document and image types.
When the user turns a file group off, its "Open with" entries of the current user (HKCU) are
removed, and turned back on they are written again. Entries an all-users installation wrote
(HKLM) need an administrator and stay; Sharada Reader then explains that the type is turned off
when such a file is opened. Windows decides the default program itself (Settings, Default apps);
a program may not change it.
"""
from __future__ import annotations

import logging
import os
import sys

from .importers import FILE_GROUPS

log = logging.getLogger(__name__)

PROGID = "SharadaReader.Document"
EXE = "SharadaReader.exe"
CLASSES = r"Software\Classes"
# the extensions the installer registers (kept small: Open with lists stay short)
OPEN_WITH = {
    "pdf": [".pdf"], "word": [".docx"], "rtf": [".rtf"], "text": [".txt"], "markdown": [".md"],
    "html": [".html", ".htm"],
    "image": [".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".avif"],
}


def available() -> bool:
    """Only the program installed with the setup program (SharadaReader.exe) registers itself. The
    Microsoft Store package declares its file types in its package (AppxManifest.xml) instead:
    registry entries written from inside a package would stay hidden in the package."""
    from .config import is_packaged
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False)) and not is_packaged()


def sync(enabled: list[str]) -> bool:
    """Write the "Open with" entries of the enabled groups, remove those of the others."""
    if not available():
        return False
    import winreg
    exe = os.path.abspath(sys.executable)
    command = f'"{exe}" "%1"'
    hk = winreg.HKEY_CURRENT_USER
    try:
        with winreg.CreateKey(hk, rf"{CLASSES}\{PROGID}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "Document (Sharada Reader)")
        with winreg.CreateKey(hk, rf"{CLASSES}\{PROGID}\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f"{exe},0")
        with winreg.CreateKey(hk, rf"{CLASSES}\{PROGID}\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, command)
        with winreg.CreateKey(hk, rf"{CLASSES}\Applications\{EXE}\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, command)
        for key, _, _ in FILE_GROUPS:
            for ext in OPEN_WITH.get(key, []):
                if key in enabled:
                    with winreg.CreateKey(hk, rf"{CLASSES}\{ext}\OpenWithProgids") as k:
                        winreg.SetValueEx(k, PROGID, 0, winreg.REG_NONE, b"")
                    with winreg.CreateKey(hk, rf"{CLASSES}\Applications\{EXE}\SupportedTypes") as k:
                        winreg.SetValueEx(k, ext, 0, winreg.REG_SZ, "")
                else:
                    _delete_value(hk, rf"{CLASSES}\{ext}\OpenWithProgids", PROGID)
                    _delete_value(hk, rf"{CLASSES}\Applications\{EXE}\SupportedTypes", ext)
        _notify()
        return True
    except OSError as exc:
        log.warning("could not update the Open with entries: %s", exc)
        return False


def _delete_value(root, path: str, name: str):
    import winreg
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def _notify():
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)   # SHCNE_ASSOCCHANGED
    except Exception:
        pass


def open_default_apps():
    """Windows Settings, Default apps (where the user picks the default program)."""
    try:
        from .config import open_file
        open_file("ms-settings:defaultapps")
    except OSError:
        pass
