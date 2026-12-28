"""Says in the log what held the window when it stopped answering (27 Dec: "Connect doesn't respond" on a friend's PC,
and nothing in the report said why).

The UI thread marks every second that it is alive. A thread of its own looks once a second, and when the mark is older
than HELD_S it writes one line with the lines of Connect's code that were running (names of files and functions, never
a path or a value of the player's), and one more once the window answers again. A PC that slept is not a hang: the
watching thread was away then too."""

import logging
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer

from .frame_watchdog import where

log = logging.getLogger("sharever_connect.hang_watch")

BEAT_MS = 1000
LOOK_S = 1.0
HELD_S = 3.0    # Windows writes "Not responding" after 5


class HangWatch(QObject):
    def __init__(self, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.clock = clock
        self.main = threading.get_ident()
        self.beat = self.looked = clock()
        self.held = None         # when the hang that is on now began
        self.stopped = threading.Event()
        self.timer = QTimer(self)
        self.timer.setInterval(BEAT_MS)
        self.timer.timeout.connect(self.alive)

    def start(self):
        self.alive()
        self.timer.start()
        threading.Thread(target=self._run, name="hang-watch", daemon=True).start()
        return self

    def close(self):
        self.stopped.set()
        self.timer.stop()

    def alive(self):
        self.beat = self.clock()

    def _run(self):
        while not self.stopped.wait(LOOK_S):
            self.look()

    def look(self):
        """One look of the watching thread. Returns what it wrote: "held", "back" or ""."""
        now, before = self.clock(), self.looked
        self.looked = now
        if now - before > LOOK_S + HELD_S / 2:
            self.beat = max(self.beat, now - LOOK_S)   # this thread stood still too: the PC slept or was overloaded
            return ""
        if self.held is not None:
            if self.beat <= self.held:
                return ""
            log.warning("The window answers again after %.0f s (code U31)", self.beat - self.held)
            self.held = None
            return "back"
        elif now - self.beat > HELD_S:
            self.held = self.beat
            frame = sys._current_frames().get(self.main)
            log.warning("The window hasn't answered for %.0f s, held by: %s (code U30)", now - self.beat,
                        (where(frame) if frame is not None else "") or "Qt or Windows")
            return "held"
        return ""
