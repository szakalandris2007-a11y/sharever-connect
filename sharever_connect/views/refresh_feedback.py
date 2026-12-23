"""Visible feedback for a Refresh button: "Refreshing…" while it runs (at least MIN_MS, so a fast answer
still shows), then "Updated just now" for DONE_MS, or the reason with a code. The list itself is left
alone: only the button changes."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer

MIN_MS = 400
DONE_MS = 3000
LIMIT_MS = 60_000   # no answer this long: the button comes back with a plain reason


class RefreshFeedback(QObject):
    def __init__(self, button, idle="Refresh", busy="Refreshing…", done="Updated just now", code="L01",
                 clock=time.monotonic, parent=None):
        super().__init__(parent or button)
        self.button, self.idle, self.busy, self.done_text, self.code = button, idle, busy, done, code
        self.clock = clock
        self.started = None      # clock() when the running refresh began, None when idle
        self.result = None       # (text, ok) waiting for MIN_MS to pass
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._step)

    @property
    def running(self):
        return self.started is not None

    def start(self, work):
        """Run ``work()`` (True when it started). A click while one runs does nothing."""
        if self.running:
            return False
        self.started, self.result = self.clock(), None
        self.tip = self.button.toolTip()
        self.button.setEnabled(False)
        self.button.setText(self.busy)
        if work() is False:
            self.finish("Couldn’t start reading again. Check that this PC is linked")
            return False
        if self.running and self.result is None:   # finished at once: its MIN_MS timer is already set
            self.timer.start(LIMIT_MS)
        return True

    def finish(self, error=None):
        """The refresh ended (``error``: plain words, or None)."""
        if not self.running:
            return
        if error:
            text = str(error).rstrip(". ")
            self.result = (f"Couldn’t refresh: {text} (code {self.code})", False)
        else:
            self.result = (self.done_text, True)
        left = MIN_MS - (self.clock() - self.started) * 1000
        if left > 0:
            self.timer.start(int(left))
        else:
            self._show()

    def _step(self):
        if self.result is None and self.running:
            self.finish("sharever.app didn’t answer in time")
            return
        if self.result is not None and self.running:
            self._show()
            return
        self.button.setText(self.idle)   # the done line is over
        self.button.setToolTip(getattr(self, "tip", self.button.toolTip()))

    def _show(self):
        text, ok = self.result
        self.started, self.result = None, None
        self.button.setEnabled(True)
        self.button.setText(text)
        if not ok:
            from ..components import plain_tip
            self.button.setToolTip(plain_tip(text))   # the error's words may come from the server
        self.timer.start(DONE_MS if ok else DONE_MS * 3)
