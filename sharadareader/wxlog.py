"""wxWidgets' own messages ("SetFocus failed" and the like) go into Sharada Reader's log file.

By default wx collects them and shows a "<program> Error" window at the next idle moment. For a
screen reader user that is a surprise window about nothing they did, and in the window test it
kept the program from closing. They are written to the log instead.
"""
from __future__ import annotations

import logging

import wx

log = logging.getLogger("sharadareader.wx")


class _ToLogging(wx.Log):
    def DoLogTextAtLevel(self, level, msg):           # noqa: N802 - wx's name
        if level <= wx.LOG_Error:
            log.warning("wx: %s", msg)
        else:
            log.debug("wx: %s", msg)


_target = None


def install():
    """Call once after wx.App is made."""
    global _target
    if _target is None:
        _target = _ToLogging()
        wx.Log.SetActiveTarget(_target)
