"""A watchdog for the UI thread while something moves (20 Dec, the owner: "jumping everywhere").

A fold or a page slide stays smooth only if nothing else holds the UI thread while it moves. The watchdog cuts
the UI thread's time into pieces at every event Qt delivers, and sorts each piece: the motion's own frame work
(the clock's tick, painting, layout of what moves) or something else (a timer of a page, a reply arriving from
another thread, a click). A piece of something else longer than LIMIT_MS while an animation runs is a stall: it
is kept with what it was and, when sampling is on, the Python code that was running then.

Connect itself runs it with sampling off and writes at most one line a minute to the log; the tests run it
with sampling on and fail on any stall (tests/test_frame_watchdog.py)."""

import logging
import sys
import threading
import time
import traceback

from PySide6.QtCore import QAbstractEventDispatcher, QEvent, QObject

log = logging.getLogger(__name__)

LIMIT_MS = 8.0
LOG_EVERY_S = 60.0
_FRAME_EVENTS = frozenset((QEvent.Type.UpdateRequest, QEvent.Type.Paint, QEvent.Type.LayoutRequest,
                           QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Expose, QEvent.Type.UpdateLater,
                           QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.ShowToParent,
                           QEvent.Type.HideToParent, QEvent.Type.ZOrderChange, QEvent.Type.PolishRequest,
                           QEvent.Type.Polish, QEvent.Type.StyleChange, QEvent.Type.ChildAdded,
                           QEvent.Type.ChildRemoved, QEvent.Type.ChildPolished, QEvent.Type.DeferredDelete))


class Stall:
    __slots__ = ("ms", "what", "where")

    def __init__(self, ms, what, where):
        self.ms, self.what, self.where = ms, what, where

    def __repr__(self):
        return f"{self.ms:.1f} ms {self.what}" + (f" at {self.where}" if self.where else "")


class FrameWatchdog(QObject):
    def __init__(self, app, moving, sample=False, limit_ms=LIMIT_MS, frame_objects=()):
        """``moving()`` says whether an animation runs now; ``frame_objects`` are objects whose timer events
        are frame work (the clock's own timer)."""
        super().__init__(app)
        self.app = app
        self.moving = moving
        self.limit = limit_ms / 1000.0
        self.frame_objects = list(frame_objects)
        self.stalls = []
        self._mark = None
        self._label = None
        self._frame = True
        self._logged = 0.0
        self._sample = sample
        self._main = threading.get_ident()
        self._seen_stack = None
        self._stop = threading.Event()
        app.installEventFilter(self)
        dispatcher = QAbstractEventDispatcher.instance()
        if dispatcher is not None:
            dispatcher.aboutToBlock.connect(self._idle)
            dispatcher.awake.connect(self._awake)
        self._sampler_thread = None
        if sample:
            self._sampler_thread = threading.Thread(target=self._sampler, name="frame-watchdog", daemon=True)
            self._sampler_thread.start()

    def close(self):
        self._stop.set()
        if self._sampler_thread is not None:
            self._sampler_thread.join(1.0)   # never reading the UI thread's stack while it tears things down
        try:
            self.app.removeEventFilter(self)
        except RuntimeError:
            pass

    # Cutting the time ----------------------------------------------------------------------------
    def eventFilter(self, watched, event):   # noqa: N802 - Qt's name
        now = time.perf_counter()
        self._close(now)
        kind = event.type()
        frame = kind in _FRAME_EVENTS or (kind == QEvent.Type.Timer and any(watched is o for o in self.frame_objects))
        self._mark, self._frame, self._seen_stack = now, frame, None
        self._label = None if frame else (type(watched).__name__, kind)
        return False

    def _awake(self):
        # Qt says "awake" between two events too (Windows): the piece before it ends here, not lost.
        now = time.perf_counter()
        self._close(now)
        self._mark, self._frame, self._label, self._seen_stack = now, True, None, None

    def _idle(self):
        self._close(time.perf_counter())
        self._mark = None

    def name(self, what):
        """Name the piece running now (a test's own work, a known job), in place of its event."""
        if self._mark is not None and not self._frame:
            self._label = (what, "")

    def _close(self, now):
        if self._mark is None or self._frame:
            return
        spent = now - self._mark
        if spent > self.limit and self.moving():
            name, kind = self._label
            what = f"{name} {getattr(kind, 'name', kind)}".strip()
            stall = Stall(spent * 1000, what, self._seen_stack)
            self.stalls.append(stall)
            if not self._sample and time.monotonic() - self._logged >= LOG_EVERY_S:
                self._logged = time.monotonic()
                log.info("The UI thread was busy for %.0f ms while something moved (%s)", stall.ms, what)
        self._mark = None

    # Who held it (tests) -------------------------------------------------------------------------
    def _sampler(self):
        while not self._stop.wait(0.002):
            mark = self._mark
            if mark is None or self._frame or self._seen_stack is not None:
                continue
            if time.perf_counter() - mark > self.limit * 0.75:
                frame = sys._current_frames().get(self._main)
                if frame is not None:
                    self._seen_stack = where(frame)


def where(frame):
    """The innermost lines of Connect's own code in ``frame``'s stack, newest last."""
    lines = [f"{entry.filename.replace(chr(92), '/').rsplit('/sharever_connect/', 1)[-1]}:{entry.lineno} "
             f"{entry.name}" for entry in traceback.extract_stack(frame) if "sharever_connect" in entry.filename]
    return " < ".join(reversed(lines[-4:])) if lines else ""
