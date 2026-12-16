"""One log line when a frame of a named animation comes late (build9 feedback: "no lags or fps drops ever").

A frame counts as late when it arrives more than twice the screen's refresh interval after the one before it.
Only the animation's name, the gap in ms and the page's name are written: nothing about the user. At most one
line per animation a second and 200 a session, so a slow PC never fills the log."""

import logging
import time

from PySide6.QtWidgets import QApplication

log = logging.getLogger("sharever_connect.frames")

PER_SESSION = 200
PER_SECOND = 1.0


def refresh_ms():
    app = QApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    rate = screen.refreshRate() if screen is not None else 60.0
    return 1000.0 / (rate if rate and rate > 1 else 60.0)


class FrameLog:
    def __init__(self):
        self.written = 0
        self.last = {}      # animation -> when its last line was written
        self.ticks = {}     # animation -> when its last frame came

    def start(self, name):
        """The animation (re)started: the next frame is measured from now."""
        self.ticks[name] = time.perf_counter()

    def stop(self, name):
        self.ticks.pop(name, None)

    def frame(self, name, page=""):
        now = time.perf_counter()
        before = self.ticks.get(name)
        self.ticks[name] = now
        if before is None:
            return None
        gap = (now - before) * 1000
        if gap > 2 * refresh_ms():
            self.late(name, gap, page)
        return gap

    def late(self, name, ms, page=""):
        now = time.monotonic()
        if self.written >= PER_SESSION or now - self.last.get(name, -10.0) < PER_SECOND:
            return False
        self.last[name] = now
        self.written += 1
        log.info("Slow frame: %s took %.0f ms%s", name, ms, f" on {page}" if page else "")
        return True


FRAMES = FrameLog()
