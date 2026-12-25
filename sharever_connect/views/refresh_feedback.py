"""Visible feedback for a Refresh button: "Refreshing…" while it runs (at least MIN_MS, so a fast answer
still shows), then "Updated just now" for DONE_MS, or the reason with a code. The list itself is left
alone: only the button changes. IconRefreshFeedback says the same on a button that is an icon only."""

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
        self.say("busy", self.busy)
        if work() is False:
            self.finish("Couldn’t refresh. Check that this PC is signed in")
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
            self.finish("Sharever didn’t answer in time")
            return
        if self.result is not None and self.running:
            self._show()
            return
        self.say("idle", self.idle)   # the done line is over
        self.button.setToolTip(getattr(self, "tip", self.button.toolTip()))

    def say(self, _state, text):
        """Show ``text`` for a state: "idle", "busy", "done" or "failed"."""
        self.button.setText(text)

    def _show(self):
        text, ok = self.result
        self.started, self.result = None, None
        self.button.setEnabled(True)
        self.say("done" if ok else "failed", text)
        if not ok:
            from ..components import plain_tip
            self.button.setToolTip(plain_tip(text))   # the error's words may come from the server
        self.timer.start(DONE_MS if ok else DONE_MS * 3)


class IconRefreshFeedback(RefreshFeedback):
    """The same on a top bar icon button: a turning arc in the icon's place while it runs, a check when it is done,
    the alert sign when it failed, then the arrows again. The words are its tooltip and its accessible name; an
    icon alone never carries a failure, so ``failed(words)`` is called for it to be said on screen."""

    ICONS = {"idle": "Refresh", "busy": "Refresh", "done": "Check", "failed": "Alert"}

    def __init__(self, button, failed=lambda words: None, **kwargs):
        super().__init__(button, **kwargs)
        self.failed = failed
        self.last = (self.done_text, True)   # (words, ok) of the last run
        self.state = "idle"
        self.spinner = None

    def say(self, state, text):
        from ..components import Spinner, plain_tip
        self.state = state
        button = self.button
        button.icon_name = self.ICONS[state]
        button.setProperty("busy", state == "busy")   # the button leaves its icon's place to the arc
        if state == "busy" and self.spinner is None:
            self.spinner = Spinner(button)
        if self.spinner is not None:
            self.spinner.move((button.width() - self.spinner.width()) // 2,
                              (button.height() - self.spinner.height()) // 2)
            self.spinner.setVisible(state == "busy")
        button.setAccessibleName(text)
        button.setToolTip(plain_tip(text))
        button.update()
        if state == "failed":
            self.failed(text)

    def _show(self):
        self.last = self.result
        super()._show()

    def again(self, text, ok):
        """Pressed during the rest after a refresh: nothing is read, and how the last one ended is shown again."""
        if self.running:
            return
        self.say("done" if ok else "failed", text)
        self.timer.start(DONE_MS if ok else DONE_MS * 3)
