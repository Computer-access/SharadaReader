"""The menu of the Applications key, Shift+F10 and the right mouse button.

Windows gives every text box a small menu of its own (Copy, Select all), but none to a list or
a picture, so the program makes them. bind() gives a control its menu. show() opens it beside
what it is about: under the selected line of a list, or at the cursor of a text. A right click
first selects the line under the pointer, as in Windows Explorer, so the menu is always about
the line that was clicked.

The entries of a menu: (label, handler), (label, handler, enabled), (label, [entries]) for a
submenu, and None for a line between groups. A label can have its key after a tab:
"&Copy\\tCtrl+C". The labels are plain English; i18n.py translates them as the menu is made.
"""

from __future__ import annotations

import sys

import wx


def bind(ctrl, entries, onSelect=None, run=None):
    """Give ctrl a menu for the Applications key, Shift+F10 and the right click; see show()."""
    ctrl.Bind(wx.EVT_CONTEXT_MENU, lambda event: show(ctrl, event, entries, onSelect, run))
    if isinstance(ctrl, wx.TextCtrl):
        # A rich text box answers these keys with its own small menu before the program hears of it.
        def onKey(event):
            key, keys = event.GetKeyCode(), event.GetModifiers()
            if (key == wx.WXK_WINDOWS_MENU and not keys) or (key == wx.WXK_F10 and keys == wx.MOD_SHIFT):
                show(ctrl, None, entries, onSelect, run)
            else:
                event.Skip()
        ctrl.Bind(wx.EVT_CHAR_HOOK, onKey)


def show(ctrl, event, entries, onSelect=None, run=None):
    """Open the menu of ctrl. entries: the list, or a function that makes it; the function is called after
    the clicked line is selected. onSelect(): called when a right click selected another line.
    run(handler): runs the chosen command (default: calls it)."""
    popup(ctrl, _place(ctrl, event, onSelect), entries, run)


def popup(ctrl, point, entries, run=None):
    """Open the menu at a point of ctrl (wx.DefaultPosition: at the mouse)."""
    menu, handlers = build(entries() if callable(entries) else entries)
    try:
        if not menu.GetMenuItemCount():
            return
        chosen = ctrl.GetPopupMenuSelectionFromUser(menu, point)
    finally:
        menu.Destroy()
    handler = handlers.get(chosen)               # run after the menu is closed, so it can open a window
    if handler is not None:
        (run or (lambda h: h()))(handler)


def build(entries, handlers=None):
    """(menu, {id: handler}) of the entries. Separators at the ends or in a row are left out."""
    menu = wx.Menu()
    handlers = {} if handlers is None else handlers
    labels = iter(accessLetters([entry[0] for entry in entries if entry is not None]))
    line = False
    for entry in entries:
        if entry is None:
            line = menu.GetMenuItemCount() > 0
            continue
        if line:
            menu.AppendSeparator()
            line = False
        label = next(labels)
        if isinstance(entry[1], (list, tuple)):
            menu.AppendSubMenu(build(entry[1], handlers)[0], label)
            continue
        item = menu.Append(wx.ID_ANY, label)
        handlers[item.GetId()] = entry[1]
        if len(entry) > 2 and not entry[2]:
            item.Enable(False)
    return menu, handlers


def accessLetters(labels):
    """The labels, each with an access letter (&) that no other line of the menu has, where one is free."""
    used, result = set(), []
    for label in labels:
        text, tab, key = label.partition("\t")
        at = text.find("&")
        if at >= 0 and text[at + 1:at + 2].lower() not in used:
            used.add(text[at + 1:at + 2].lower())
            result.append(label)
            continue
        plain = text.replace("&", "")
        starts = [i for i, c in enumerate(plain) if i == 0 or plain[i - 1] == " "]
        for i in starts + [i for i in range(len(plain)) if i not in starts]:
            if plain[i].isascii() and plain[i].isalnum() and plain[i].lower() not in used:
                used.add(plain[i].lower())
                plain = plain[:i] + "&" + plain[i:]
                break
        result.append(plain + tab + key)
    return result


# ----- where the menu opens -----

def _place(ctrl, event, onSelect):
    position = event.GetPosition() if isinstance(event, wx.ContextMenuEvent) else wx.DefaultPosition
    if position != wx.DefaultPosition:           # the mouse
        point = ctrl.ScreenToClient(position)
        ctrl.SetFocus()
        if _selectAt(ctrl, point) and onSelect:
            onSelect()
        return point
    rect = _currentRect(ctrl) or wx.Rect(0, 0, 0, 0)
    size = ctrl.GetClientSize()
    return wx.Point(max(0, min(rect.x + 16, size.width - 1)),
                    max(0, min(rect.y + rect.height, size.height - 1)))


def _selectAt(ctrl, point):
    """Select the line at point (in a text: put the cursor there, unless the selected text was clicked).
    True when another line of a list was selected."""
    if isinstance(ctrl, wx.ListCtrl):
        index = ctrl.HitTest(point)[0]
        if index < 0 or ctrl.IsSelected(index):
            return False
        while ctrl.GetFirstSelected() >= 0:
            ctrl.Select(ctrl.GetFirstSelected(), False)
        ctrl.Select(index)
        ctrl.Focus(index)
        return True
    if isinstance(ctrl, wx.ListBox):
        index = ctrl.HitTest(point)
        if index < 0 or ctrl.IsSelected(index):
            return False
        for other in ctrl.GetSelections() if _several(ctrl) else ():
            ctrl.Deselect(other)
        ctrl.SetSelection(index)
        return True
    if isinstance(ctrl, wx.TreeCtrl):
        item = ctrl.HitTest(point)[0]
        if item.IsOk() and item != ctrl.GetSelection():
            ctrl.SelectItem(item)                # the tree tells the program itself
    elif isinstance(ctrl, wx.TextCtrl):
        result, position = ctrl.HitTestPos(point)[:2]
        start, end = ctrl.GetSelection()
        if result != wx.TE_HT_UNKNOWN and not start <= position < end:
            ctrl.SetInsertionPoint(position)
    return False


def _currentRect(ctrl):
    """The place of the selected line or of the cursor in ctrl, or None."""
    if isinstance(ctrl, wx.ListCtrl):
        index = ctrl.GetFocusedItem() if ctrl.GetFocusedItem() >= 0 else ctrl.GetFirstSelected()
        return ctrl.GetItemRect(index) if index >= 0 else None
    if isinstance(ctrl, wx.ListBox):
        chosen = ctrl.GetSelections() if _several(ctrl) else [ctrl.GetSelection()]
        return _listLineRect(ctrl, chosen[0]) if len(chosen) and chosen[0] >= 0 else None
    if isinstance(ctrl, wx.TreeCtrl):
        item = ctrl.GetSelection()
        return ctrl.GetBoundingRect(item, True) if item.IsOk() else None
    if isinstance(ctrl, wx.TextCtrl):
        point = ctrl.PositionToCoords(ctrl.GetInsertionPoint())
        return wx.Rect(point.x, point.y, 1, ctrl.GetCharHeight()) if point != wx.DefaultPosition else None
    return None


def _several(box):
    return box.HasFlag(wx.LB_EXTENDED) or box.HasFlag(wx.LB_MULTIPLE)


def _listLineRect(box, index):
    if sys.platform != "win32":                  # wx has no call for it; only Windows is asked directly
        return None
    import ctypes
    from ctypes import wintypes
    rect = wintypes.RECT()
    send = ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]
    send.restype = ctypes.c_ssize_t
    if send(box.GetHandle(), 0x0198, index, ctypes.byref(rect)) < 0:         # LB_GETITEMRECT
        return None
    return wx.Rect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


# ----- the list of a wx.SingleChoiceDialog -----

def forChoices(dlg, copy):
    """Give the list of a wx.SingleChoiceDialog a menu: choose the line, copy it, copy all. copy(text)."""
    box = next((c for c in dlg.GetChildren() if isinstance(c, wx.ListBox)), None)
    if box is None:
        return

    def entries():
        return [("&Choose this one\tEnter",
                 lambda: dlg.ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_OK)), box.GetSelection() >= 0),
                None, ("Copy this &line", lambda: copy(box.GetStringSelection()), box.GetSelection() >= 0),
                ("Copy &all the lines", lambda: copy("\n".join(box.GetStrings())), box.GetCount() > 0)]
    bind(box, entries)


# ----- a read-only text, and a list of boxes to tick -----

def forText(ctrl, copy, more=()):
    """Give a read-only text a menu: copy the selection, copy all, select all, then more. copy(text)."""
    def entries():
        text = ctrl.GetStringSelection()
        return [("&Copy\tCtrl+C", lambda: copy(text), bool(text)),
                ("Copy all the &text", lambda: copy(ctrl.GetValue()), not ctrl.IsEmpty()),
                ("&Select all\tCtrl+A", ctrl.SelectAll, not ctrl.IsEmpty()), None, *more]
    bind(ctrl, entries)


def forTicks(box, more=()):
    """Give a wx.CheckListBox a menu: tick or untick the line, then more."""
    def turn():
        index = box.GetSelection()
        box.Check(index, not box.IsChecked(index))
        event = wx.CommandEvent(wx.wxEVT_CHECKLISTBOX, box.GetId())     # as Space does
        event.SetInt(index)
        event.SetEventObject(box)
        box.ProcessEvent(event)

    def entries():
        index = box.GetSelection()
        ticked = index >= 0 and box.IsChecked(index)
        return [("&Untick\tSpace" if ticked else "&Tick\tSpace", turn, index >= 0), *more]
    bind(box, entries)
