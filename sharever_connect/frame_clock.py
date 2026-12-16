"""One animation clock for all of Connect's motion, ticking at the display's refresh rate.

Qt's own animation timer ticks every 16 ms whatever the screen does (measured on a 240 Hz display: 59 ticks a
second), so on a fast display every motion moved in 16 ms steps. ``ClockAnimation`` takes the place of
QVariantAnimation (the same calls: start, stop, setCurrentTime, key values, easing) and is driven by one
``FrameClock`` per application, a precise timer at the fastest attached screen's refresh interval (about 4 ms
at 240 Hz). The clock runs only while something moves."""

import gc
import time

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication

FALLBACK_HZ = 60.0
BIG_MARGIN = 1.1    # a big motion's frame period stays this far above what its frames cost
MAX_EVERY = 8       # at most every 8th refresh (30 fps at 240 Hz)
RUNS_KEPT = 5       # the last runs' costs that pick N, per window size
MAX_HZ = 240.0
# Python's full garbage collection walks every object the app holds: 15-25 ms with a few windows' worth of
# widgets, a whole frame and more. It waits while something moves, for at most this long (a motion that never
# ends must not keep memory from being reclaimed).
GC_HELD_MS = 2000


def refresh_hz():
    app = QGuiApplication.instance()
    rates = [screen.refreshRate() for screen in (app.screens() if app is not None else [])]
    rate = max([r for r in rates if r and r > 1] or [FALLBACK_HZ])
    return min(rate, MAX_HZ)


class FrameClock(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.running = []
        self.interval_ms = max(1, int(1000.0 / refresh_hz()))
        self.waiting = {}   # key -> work waiting for the motion to end (when_idle)
        # Big-area motion (a page change, a fold, a scroll) steps every ``big_every`` refreshes: one step a
        # frame it can actually put on screen, at a steady pace, instead of a frame every refresh it misses.
        self.big_every = 1
        self.flush_ms = 0.0
        self._last_big = 0.0
        # What a big frame really costs, seen while it runs: from a big step to the next tick the UI thread
        # could take (paint and flush included). The last few runs' medians, per window size, pick N.
        self.size_key = None
        self.seen = {}           # window size -> recent runs' median big-frame costs (ms)
        self._costs = []
        self._big_at = None
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.run_waiting)
        self.gc_held = False
        self.gc_limit = QTimer(self)
        self.gc_limit.setSingleShot(True)
        self.gc_limit.timeout.connect(self.release_gc)

    @staticmethod
    def now():
        return time.perf_counter() * 1000.0

    def add(self, animation):
        if animation not in self.running:
            self.running.append(animation)
        if not self.timer.isActive():
            self.interval_ms = max(1, int(1000.0 / refresh_hz()))   # a screen may have been added or changed
            self.timer.start(self.interval_ms)
            self.hold_gc()

    def remove(self, animation):
        if animation in self.running:
            self.running.remove(animation)
        if self._costs and not any(getattr(a, "big", False) for a in self.running):
            self._run_ended()
        if not self.running:
            self.timer.stop()
            self.release_gc()
            if self.waiting:
                QTimer.singleShot(0, self, self.run_waiting)   # after the last frame is on screen

    # Garbage collection waits for the motion ------------------------------------------------------------
    def hold_gc(self):
        """No automatic garbage collection while something moves (see GC_HELD_MS). Only if it was on: an app
        or a test that turned it off itself keeps it off."""
        if self.gc_held or not gc.isenabled():
            return
        gc.disable()
        self.gc_held = True
        self.gc_limit.start(GC_HELD_MS)

    def release_gc(self):
        self.gc_limit.stop()
        if self.gc_held:
            self.gc_held = False
            gc.enable()

    # Work that can wait for the motion ---------------------------------------------------------------
    LONGEST_WAIT_MS = 500

    def when_idle(self, key, work):
        """Run ``work`` now when nothing moves, else as soon as the last motion ends and at most
        LONGEST_WAIT_MS from now (round 3: status polls refreshing the pages, and the heartbeat's look at the
        saves on disk, cost 40-90 ms each on the UI thread, and every one that fell inside a motion was a
        stall). Work under the same ``key`` that is still waiting is replaced: only the latest runs."""
        if not self.running:
            work()
            return
        if not self.waiting:
            self.deadline.start(self.LONGEST_WAIT_MS)
        self.waiting[key] = work

    def run_waiting(self):
        self.deadline.stop()
        waiting, self.waiting = self.waiting, {}
        for work in waiting.values():
            try:
                work()
            except Exception:   # noqa: BLE001 - one failing piece of work must not keep the others waiting
                import logging
                logging.getLogger("sharever_connect").exception("Work waiting for the motion failed")

    @property
    def period_ms(self):
        return 1000.0 / refresh_hz()

    def big_period_ms(self):
        return self.period_ms * self.big_every

    def every_for(self, cost_ms):
        """N: the smallest whole number of refreshes whose period is safely (BIG_MARGIN) above ``cost_ms``."""
        period = self.period_ms
        every = 1
        while every < MAX_EVERY and every * period < cost_ms * BIG_MARGIN:
            every += 1
        return every

    def set_flush(self, flush_ms):
        """The measured cost of putting a big area on screen (paint and flush): big motion then steps every N
        refreshes. What big frames are later seen to cost at this window size counts too (the larger wins)."""
        self.flush_ms = float(flush_ms)
        self.big_every = max(self.every_for(self.flush_ms), self.every_for(max(self.seen.get(self.size_key, [0]))))

    def set_size(self, key):
        """The window's size changed: its own history (if any) picks N until the next measure."""
        self.size_key = key
        self.big_every = max(self.every_for(self.flush_ms), self.every_for(max(self.seen.get(key, [0]))))

    def _run_ended(self):
        costs, self._costs = sorted(self._costs[1:]), []   # the first includes the click's own work
        self._big_at = None
        if len(costs) < 3:
            return
        recent = self.seen.setdefault(self.size_key, [])
        recent.append(costs[len(costs) // 2])
        del recent[:-RUNS_KEPT]
        self.big_every = max(self.every_for(self.flush_ms), self.every_for(max(recent)))

    def tick(self):
        now = self.now()
        if self._big_at is not None:
            self._costs.append(now - self._big_at)
            self._big_at = None
        period = self.period_ms
        big_due = self.big_every <= 1 or now - self._last_big >= period * (self.big_every - 0.5)
        if big_due:
            self._last_big = now
        stepped_big = False
        for animation in list(self.running):
            big = getattr(animation, "big", False)
            if not big_due and big:
                continue
            stepped_big = stepped_big or big
            try:
                animation._advance(now)
            except RuntimeError:   # deleted while it ran
                self.remove(animation)
        if stepped_big:
            if any(getattr(a, "big", False) for a in self.running):
                self._big_at = now
            else:
                self._run_ended()


_clock = None


def when_idle(key, work):
    """``work`` now, or once nothing moves (at most half a second later): see FrameClock.when_idle. Without a
    running application it runs now."""
    if QGuiApplication.instance() is None:
        work()
        return
    clock().when_idle(key, work)


def clock():
    global _clock
    app = QGuiApplication.instance()
    if _clock is None or _clock.parent() is not app:
        _clock = FrameClock(app)
    return _clock


class ClockAnimation(QObject):
    """QVariantAnimation's calls for a float run, driven by the display-rate clock."""

    valueChanged = Signal(object)
    finished = Signal()
    State = QAbstractAnimation.State

    big = False   # a big-area motion: steps at the clock's reduced cadence (FrameClock.big_every)

    def __init__(self, parent=None, big=False):
        super().__init__(parent)
        self.big = big
        self._start = 0.0
        self._end = 0.0
        self._keys = {}
        self._duration = 250
        self._easing = QEasingCurve(QEasingCurve.Type.Linear)
        self._state = QAbstractAnimation.State.Stopped
        self._began = 0.0
        self._time = 0
        self._value = 0.0

    # QVariantAnimation's setters and getters
    def setStartValue(self, value):   # noqa: N802 - Qt's names throughout
        self._start = float(value)

    def startValue(self):   # noqa: N802
        return self._start

    def setEndValue(self, value):   # noqa: N802
        self._end = float(value)

    def endValue(self):   # noqa: N802
        return self._end

    def setKeyValueAt(self, step, value):   # noqa: N802
        self._keys[float(step)] = float(value)

    def setDuration(self, ms):   # noqa: N802
        self._duration = max(0, int(ms))

    def duration(self):
        return self._duration

    def setEasingCurve(self, curve):   # noqa: N802
        self._easing = QEasingCurve(curve) if not isinstance(curve, QEasingCurve) else curve

    def easingCurve(self):   # noqa: N802
        return self._easing

    def state(self):
        return self._state

    def currentTime(self):   # noqa: N802
        return self._time

    def currentValue(self):   # noqa: N802
        return self._value

    # The run
    def value_at(self, ms):
        progress = 1.0 if self._duration <= 0 else max(0.0, min(1.0, ms / self._duration))
        eased = self._easing.valueForProgress(progress)
        points = sorted({0.0: self._start, 1.0: self._end, **self._keys}.items())
        for (a, va), (b, vb) in zip(points, points[1:]):
            if eased <= b or (b, vb) == points[-1]:
                share = 0.0 if b == a else (eased - a) / (b - a)
                return va + (vb - va) * share
        return self._end

    def start(self):
        self._began = FrameClock.now()
        self._state = QAbstractAnimation.State.Running
        self._show(0)
        clock().add(self)

    def stop(self):
        if self._state != QAbstractAnimation.State.Stopped:
            self._state = QAbstractAnimation.State.Stopped
            clock().remove(self)

    def pause(self):
        if self._state == QAbstractAnimation.State.Running:
            self._state = QAbstractAnimation.State.Paused
            clock().remove(self)

    def resume(self):
        if self._state == QAbstractAnimation.State.Paused:
            self._began = FrameClock.now() - self._time
            self._state = QAbstractAnimation.State.Running
            clock().add(self)

    def setCurrentTime(self, ms):   # noqa: N802
        ms = max(0, int(ms))
        self._began = FrameClock.now() - ms
        if self._state != QAbstractAnimation.State.Stopped and ms >= self._duration:
            self._show(self._duration)
            self.stop()
            self.finished.emit()
        else:
            self._show(ms)

    def _show(self, ms):
        self._time = ms
        self._value = self.value_at(ms)
        self.valueChanged.emit(self._value)

    def _advance(self, now):
        if self._state != QAbstractAnimation.State.Running:
            return
        elapsed = now - self._began
        if elapsed >= self._duration:
            self._show(self._duration)
            self.stop()
            self.finished.emit()
        else:
            self._time = round(elapsed)
            self._value = self.value_at(elapsed)
            self.valueChanged.emit(self._value)
