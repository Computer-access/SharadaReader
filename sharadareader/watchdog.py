"""Notes in the log when the window stops answering.

A timer in the window marks every second that the program still handles its events (it also
fires while a dialog or message box is open, so those do not count). A background thread
looks at that mark; when it is older than the limit, the place where the program is stuck is
written to the log once, and again when the window answers. If the window freezes again, the
log shows why.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
import traceback

log = logging.getLogger(__name__)


class FreezeWatch:
    """Keeps the beat (call beat() from the window's timer) and reports a stuck window."""

    def __init__(self, limit: float = 10.0, clock=time.monotonic):
        self.limit = limit
        self.clock = clock
        self.last = clock()
        self.stuck_since: float | None = None
        self.main = threading.main_thread().ident
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self):
        self.last = self.clock()

    def check(self) -> str | None:
        """'stuck' the first time the beat is older than the limit, 'back' when it comes
        again after that; None otherwise. Writes the log lines."""
        now = self.clock()
        late = now - self.last
        if late > self.limit and self.stuck_since is None:
            self.stuck_since = self.last
            frame = sys._current_frames().get(self.main)
            where = "".join(traceback.format_stack(frame)) if frame else "(no stack)"
            log.warning("the window has not answered for %.0f seconds; it is busy here:\n%s",
                        late, where)
            return "stuck"
        if late <= self.limit and self.stuck_since is not None:
            log.warning("the window answers again after %.0f seconds", self.last - self.stuck_since)
            self.stuck_since = None
            return "back"
        return None

    def start(self, every: float = 2.0):
        def run():
            while not self._stop.wait(every):
                try:
                    self.check()
                except Exception:  # noqa: BLE001 - a log helper must never stop the program
                    log.debug("freeze check failed", exc_info=True)

        self._thread = threading.Thread(target=run, daemon=True, name="freeze-watch")
        self._thread.start()

    def stop(self):
        self._stop.set()
