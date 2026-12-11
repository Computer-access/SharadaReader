"""Entry point: python -m sharadareader [document]"""
from __future__ import annotations

import logging
import sys
import traceback


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--screenai-worker"]:          # helper process for Chrome's OCR library
        from .ocr.screenai import worker_main
        return worker_main()
    from .config import APP_NAME, APP_VERSION, FROZEN, Config, setup_logging
    log_path = setup_logging()
    log = logging.getLogger("sharadareader")
    log.info("%s %s starting (Python %s)", APP_NAME, APP_VERSION, sys.version.split()[0])

    import wx
    app = wx.App(False)
    app.SetAppName(APP_NAME)
    from . import wxlog
    wxlog.install()                         # wx messages into the log file, never an "Error" window

    def excepthook(etype, value, tb):
        log.error("unhandled exception:\n%s", "".join(traceback.format_exception(etype, value, tb)))
        try:
            wx.MessageBox(f"An unexpected error occurred:\n{value}\n\nDetails were written to the "
                          f"log file:\n{log_path}", APP_NAME, wx.ICON_ERROR)
        except Exception:
            pass

    sys.excepthook = excepthook

    try:
        from . import native
        native.lib()
    except Exception as exc:
        log.exception("native library missing")
        hint = ("Install Sharada Reader again." if FROZEN
                else "Run build.cmd to compile the C core with GCC.")
        wx.MessageBox(f"{exc}\n\n{hint}", APP_NAME, wx.ICON_ERROR)
        return 1

    config = Config()
    from . import i18n                       # before any window: menus, dialogs, messages
    i18n.install(config["general"].get("ui_language", "en"))
    if "--convert" in argv or "--convert-to" in argv:
        # Explorer menu of a file: "Convert with Sharada Reader" (no main window)
        from .tools_dialogs import run_from_explorer
        code = run_from_explorer(config, argv)
        config.save()
        log.info("exit (convert)")
        return code
    from .app import MainFrame
    frame = MainFrame(config, [a for a in argv if not a.startswith("-")])
    frame.Show()
    app.MainLoop()
    log.info("exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
