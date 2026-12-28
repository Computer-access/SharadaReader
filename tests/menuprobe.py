"""Opens a context menu the way a person does (Applications key, Shift+F10, right click) and reads it.

For the tests, on Windows only. A menu keeps the program busy until it is closed, so a thread looks for the
menu window, reads its lines and its place on the screen, and closes it with Escape.

These are real keys and mouse clicks, and they go to the window in front. So these tests run in the GitHub build;
on a computer in use they are left out, unless MENU_TESTS=1 is set.
"""
import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes

import wx

WANTED = bool(os.environ.get("GITHUB_ACTIONS") or os.environ.get("MENU_TESTS"))

user32 = ctypes.WinDLL("user32", use_last_error=True)
MN_GETHMENU = 0x01E1
MF_BYPOSITION = 0x0400
MF_GRAYED, MF_DISABLED, MF_SEPARATOR = 0x1, 0x2, 0x800
VK_ESCAPE = 0x1B
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.GetMenuItemCount.argtypes = [wintypes.HMENU]
user32.GetMenuStringW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
user32.GetMenuState.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
user32.GetSubMenu.argtypes = [wintypes.HMENU, ctypes.c_int]
user32.GetSubMenu.restype = wintypes.HMENU


class Menu:
    """The lines of the menu ([(text, enabled, lines of its submenu or None)]) and its rectangle on the screen."""

    def __init__(self, lines, rect):
        self.lines, self.rect, self.again = lines, rect, False     # again: a second menu came after the first

    def texts(self, all_=False):
        return [clean(t) for t, on, _sub in self.lines if t and (on or all_)]

    def has(self, *wanted):
        texts = self.texts()
        return all(any(t.startswith(w) for t in texts) for w in wanted)

    def __repr__(self):
        return " | ".join(clean(t) + ("" if on else " (off)") + (f" > {len(sub)}" if sub else "")
                          for t, on, sub in self.lines if t)


def clean(text):
    return text.split("\t")[0].replace("&", "")


def _lines(handle):
    result = []
    for i in range(max(0, user32.GetMenuItemCount(handle))):
        buffer = ctypes.create_unicode_buffer(400)
        user32.GetMenuStringW(handle, i, buffer, 400, MF_BYPOSITION)
        state = user32.GetMenuState(handle, i, MF_BYPOSITION)
        sub = user32.GetSubMenu(handle, i)
        result.append((buffer.value, not state & (MF_GRAYED | MF_DISABLED), _lines(sub) if sub else None))
    return result


def _menuWindow():
    window = None
    while True:
        window = user32.FindWindowExW(None, window, "#32768", None)
        if not window:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(pid))
        if pid.value == os.getpid() and user32.IsWindowVisible(wintypes.HWND(window)):
            return window


def _press(code):
    user32.keybd_event(code, 0, 0, 0)
    user32.keybd_event(code, 0, 2, 0)


class _Watch(threading.Thread):
    def __init__(self, seconds, choose):
        super().__init__(daemon=True)
        self.seconds, self.choose, self.menu = seconds, choose, None

    def run(self):
        end = time.time() + self.seconds
        while time.time() < end:
            window = _menuWindow()
            if window:
                time.sleep(0.15)
                handle = ctypes.c_size_t()
                user32.SendMessageTimeoutW(window, MN_GETHMENU, 0, 0, 2, 2000, ctypes.byref(handle))
                rect = wintypes.RECT()
                user32.GetWindowRect(wintypes.HWND(window), ctypes.byref(rect))
                self.menu = Menu(_lines(handle.value) if handle.value else [],
                                 wx.Rect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top))
                if self.choose:
                    text = next((t for t, on, _sub in self.menu.lines if on and clean(t).startswith(self.choose)), "")
                    if "&" in text:
                        _press(ord(text[text.index("&") + 1].upper()))
                        time.sleep(0.3)
                for _try in range(5):
                    if not _menuWindow():
                        return
                    self.menu.again = _try > 0
                    _press(VK_ESCAPE)
                    time.sleep(0.25)
                return
            time.sleep(0.02)


def openMenu(how="apps", at=None, choose=None, seconds=2.5):
    """Use as: menu = yield from openMenu("apps"). how: "apps", "shift+f10" or "click" (at: a screen point).
    choose: the start of a line to choose with its access letter; without it Escape closes the menu.
    None when no menu came."""
    sim = wx.UIActionSimulator()
    watch = _Watch(seconds, choose)
    watch.start()
    if how == "click":
        sim.MouseMove(at)
        yield 0.1
        sim.MouseClick(wx.MOUSE_BTN_RIGHT)
    elif how == "shift+f10":
        sim.KeyDown(wx.WXK_F10, wx.MOD_SHIFT)
        sim.KeyUp(wx.WXK_F10, wx.MOD_SHIFT)
    else:
        sim.KeyDown(wx.WXK_WINDOWS_MENU)
        sim.KeyUp(wx.WXK_WINDOWS_MENU)
    while watch.is_alive():
        yield 0.05
    yield 0.15
    return watch.menu


def threeWays(check, name, ctrl, wanted, line=None, own=True):
    """Applications key, Shift+F10 and a right click on ctrl (at line: a client point) must each open a menu
    with the wanted lines, beside the control. own: a menu of the program, not the one of Windows.
    check(condition, text) reports."""
    ctrl.SetFocus()
    yield 0.2
    size = ctrl.GetClientSize()
    at = ctrl.ClientToScreen(line or wx.Point(min(25, size.width // 2), min(12, size.height // 2)))
    for how in ("apps", "shift+f10", "click"):
        menu = yield from openMenu(how, at)
        check(menu is not None and menu.has(*wanted), f"{name}, {how}: {menu!r}")
        if menu is not None:
            check(not menu.again, f"{name}, {how}: one menu, closed with one Escape")
            box = ctrl.GetScreenRect().Inflate(4, 4)
            check(box.Intersects(menu.rect), f"{name}, {how}: the menu is at the control ({menu.rect}, {box})")
            letters = [t[t.index("&") + 1].lower() for t, _on, _sub in menu.lines if "&" in t]
            check(not own or len(letters) == len(set(letters)), f"{name}, {how}: every access letter is used once")


def orLeaveOut():
    """Ends the test program without an error when real keys are not wanted on this computer."""
    if not WANTED:
        print("Left out: this test presses real keys. Set MENU_TESTS=1 to run it, and touch nothing meanwhile.")
        sys.stdout.flush()
        os._exit(0)


def run(generator, done):
    """Runs the steps of a test inside the program's main loop; each yield is a wait in seconds."""
    import traceback
    try:
        wait = next(generator)
    except StopIteration:
        done(None)
        return
    except Exception:
        done(traceback.format_exc())
        return
    wx.CallLater(max(1, int(wait * 1000)), run, generator, done)
