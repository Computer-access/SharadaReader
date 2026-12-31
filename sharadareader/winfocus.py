"""Bringing a waiting dialog to the front when the user comes back to the program.

A dialog that opens while another program is in front cannot take the focus (Windows keeps
the foreground for the program the user is in). It still blocks the main window, so when the
user came back with Alt+Tab or the taskbar, the main window was there but took no keys, and it
could not even be closed: the dialog, which had never been active, stayed hidden behind it.
Here that dialog is found and brought to the front, so the screen reader reads it.
"""
from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

GW_OWNER = 4


def _owned_by(hwnd: int, owner: int, get_owner, depth: int = 12) -> bool:
    """True when owner is hwnd's owner, or its owner's owner, and so on."""
    h = hwnd
    for _ in range(depth):
        h = get_owner(h)
        if not h:
            return False
        if h == owner:
            return True
    return False


def pick_blocking_window(windows, owner: int, get_owner) -> int | None:
    """The window that keeps owner disabled: the first (front-most) of windows, given as
    (hwnd, visible, enabled) in front-to-back order, that is shown, takes input and belongs to
    owner. None when there is none."""
    for hwnd, visible, enabled in windows:
        if hwnd != owner and visible and enabled and _owned_by(hwnd, owner, get_owner):
            return hwnd
    return None


def bring_forward_blocking_window(owner: int) -> bool:
    """When owner (the main window) is disabled by a dialog of this program, bring that dialog
    to the front and give it the keyboard. Call it when the program has just become active:
    only then may it take the foreground. True when a dialog was brought forward."""
    if sys.platform != "win32" or not owner:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetWindow.restype = wintypes.HWND
        user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        if user32.IsWindowEnabled(wintypes.HWND(owner)):
            return False                          # nothing blocks the main window
        found: list[tuple[int, bool, bool]] = []
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(hwnd, _):
            h = int(hwnd or 0)
            found.append((h, bool(user32.IsWindowVisible(hwnd)), bool(user32.IsWindowEnabled(hwnd))))
            return True

        user32.EnumThreadWindows(kernel32.GetCurrentThreadId(), proc(each), 0)   # front to back

        def get_owner(h):
            return int(user32.GetWindow(wintypes.HWND(h), GW_OWNER) or 0)

        target = pick_blocking_window(found, owner, get_owner)
        if not target:
            return False
        hwnd = wintypes.HWND(target)
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        log.info("brought a waiting dialog to the front (%s)", "done" if ok else "refused")
        return ok
    except Exception:  # noqa: BLE001 - never let this break coming back to the program
        log.debug("could not bring the dialog forward", exc_info=True)
        return False
