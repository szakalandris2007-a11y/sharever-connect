"""One animation clock for all of Connect's motion, ticking at the display's refresh rate.

Qt's own animation timer ticks every 16 ms whatever the screen does (measured on a 240 Hz display: 59 ticks a
second), so on a fast display every motion moved in 16 ms steps. ``ClockAnimation`` takes the place of
QVariantAnimation (the same calls: start, stop, setCurrentTime, key values, easing) and is driven by one
``FrameClock`` per application, stepping once a refresh of the screen Connect's window is on (60, 75, 120, 144,
165, 240 or 360 Hz, 59.94 too). Durations are in milliseconds, so a motion takes as long at every rate: a faster
screen only gets more steps. The clock runs only while something moves."""

import gc
import sys
import time

from PySide6.QtCore import QAbstractAnimation, QCoreApplication, QEasingCurve, QEvent, QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QGuiApplication

FALLBACK_HZ = 60.0
BIG_MARGIN = 1.1    # a big motion's frame period stays this far above what its frames cost
MAX_EVERY = 8       # at most every 8th refresh (30 fps at 240 Hz)
RUNS_KEPT = 5       # the last runs' costs that pick N, per window size
PICTURE_WAIT_MS = 100   # a big step waits this long at most for the one before to be drawn
MIN_HZ = 20.0
MAX_HZ = 500.0
MATCH = 0.03        # DWM's period is the window's screen's when within 3 % (else it belongs to another screen)
# Python's full garbage collection walks every object the app holds: 15-25 ms with a few windows' worth of
# widgets, a whole frame and more. It waits while something moves, for at most this long (a motion that never
# ends must not keep memory from being reclaimed).
GC_HELD_MS = 2000
# A worker thread running Python holds the interpreter lock; the UI thread gets it back when the worker is asked
# to let go, after Python's switch interval (5 ms), and on Windows only at the next tick of the system timer
# (15.6 ms): a page change stalled 15-18 ms on the release gate with nothing of its own to do (22 Dec, "QScrollArea
# MetaCall"). While something moves, the lock changes hands after 1 ms and the timer ticks every 1 ms.
MOTION_SWITCH_S = 0.001
MOTION_TIMER_MS = 1
# Like GC_HELD_MS: after this long of motion without a pause the switch interval and the timer are given back (a
# motion that never ends must not keep the whole process at 1 ms), and held again only once the clock has stood
# still for UI_REARM_IDLE_MS (a pulse that loops by starting again is one long motion, not many short ones).
UI_HELD_MS = 2000
UI_REARM_IDLE_MS = 250


class Vsync:
    """Where the display's refreshes fall, from Windows' compositor (DWM): the last vblank and the period, in
    ``time.perf_counter`` milliseconds (both read the same performance counter).

    Why (19 Dec, the owner's 240 Hz 4K screen, "a ghost image on fast scrolling"): a 4 ms timer ticks 250 times a
    second against 240 refreshes. Measured against DWM's vblanks, a fast wheel scroll put two steps into one
    refresh about one step in ten and skipped refreshes about one in five: on a fast panel that uneven step
    reads as a doubled, ghosted page. Paced by the vblanks, the clock steps once a refresh, at the time the
    frame will be on screen."""

    SIZE = 292          # DWM_TIMING_INFO's size as this call accepts it (packed, Windows 8.1 and later)
    REREAD_MS = 250.0   # the phase is read again this often while something moves

    def __init__(self):
        self.usable = None
        self.vblank = 0.0
        self.period = 0.0      # DWM's reading
        self.read_at = -1e9
        # The refresh period of the screen Connect's window is on (FrameClock sets it). DWM times one display
        # (the main one): when the window is on a screen with another rate, the steps keep that screen's
        # period at their own steady phase instead of DWM's.
        self.expected = 0.0
        self.anchor = None
        self.used_period = 0.0

    def read(self):
        import ctypes
        import sys
        if sys.platform != "win32":
            return False
        try:
            buffer = (ctypes.c_ubyte * 512)()
            ctypes.c_uint32.from_buffer(buffer).value = self.SIZE
            if ctypes.windll.dwmapi.DwmGetCompositionTimingInfo(None, buffer) != 0:
                return False
            frequency = ctypes.c_int64()
            ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(frequency))
            period = ctypes.c_uint64.from_buffer(buffer, 12).value / frequency.value * 1000.0
            vblank = ctypes.c_uint64.from_buffer(buffer, 28).value / frequency.value * 1000.0
        except (AttributeError, OSError, ValueError, ZeroDivisionError):
            return False
        if not 2.0 <= period <= 50.0:   # 20-500 Hz, or it isn't a real reading
            return False
        self.vblank, self.period = vblank, period
        return True

    def refresh(self, now):
        """(index, present time) of the refresh after ``now``, or None without compositor timing."""
        if self.usable is False:
            return None
        if now - self.read_at >= self.REREAD_MS:
            self.read_at = now
            ok = self.read()
            if self.usable is None:
                self.usable = ok
            if not ok and not self.period:
                return None
        period, vblank = self.period, self.vblank
        if self.expected and abs(period - self.expected) > self.expected * MATCH:
            period = self.expected
            if self.anchor is None or self.anchor[1] != period:
                self.anchor = (now, period)
            vblank = self.anchor[0]
        else:
            self.anchor = None
        self.used_period = period
        index = int((now - vblank) // period) + 1
        return index, vblank + index * period


def screen_rate():
    """The refresh rate Qt reports for the screen Connect's window is on: the focused window's, else the first
    visible window's, else the primary screen's (0 when there is none). Read while the window is held: a
    QScreen got through a window that is then let go can be gone by the time it is asked."""
    app = QGuiApplication.instance()
    if app is None:
        return 0.0
    window = app.focusWindow()
    if window is None or not window.isVisible():
        window = next((w for w in app.topLevelWindows()
                       if w.isVisible() and w.type() in (Qt.WindowType.Window, Qt.WindowType.Dialog)), None)
    try:
        screen = (window.screen() if window is not None else None) or app.primaryScreen()
        return float(screen.refreshRate()) if screen is not None else 0.0
    except RuntimeError:   # the screen was just unplugged
        return 0.0


def refresh_hz():
    """The refresh rate of the screen Connect's window is on (the owner, 19 Dec: "always follow the monitor's
    refresh rate, not everyone has a 240 Hz monitor"). 60 Hz when the screen doesn't say."""
    rate = screen_rate()
    if not rate or rate <= 1:
        rate = FALLBACK_HZ
    return max(MIN_HZ, min(rate, MAX_HZ))


class FrameClock(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.running = []
        self.hz = FALLBACK_HZ
        self.interval_ms = 16
        self._hz_at = -1e9
        self.waiting = {}   # key -> work waiting for the motion to end (when_idle)
        # Big-area motion (a page change, a fold, a scroll) steps every ``big_every`` refreshes: one step a
        # frame it can actually put on screen, at a steady pace, instead of a frame every refresh it misses.
        self.big_every = 1
        self.flush_ms = 0.0
        self._last_big = 0.0
        # What a big frame really costs, seen while it runs: from a big step to the next tick the UI thread
        # could take (paint and flush included). The last few runs' medians, per window size, pick N.
        self.size_key = None
        # (window size, kind) -> recent runs' median big-frame costs (ms). A kind is what moves (``big`` names
        # it, True is "big"): the sidebar fold costs more a frame than a page fade at the same size, and a
        # first fold paced by the fades' history missed every other refresh at 4K (build14 feedback).
        self.seen = {}
        self._run_kinds = set()
        self._costs = []
        self._big_at = None
        self._drawing_since = None   # a big step waits for its picture since then (wait_for_picture)
        self._passes = 0
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.run_waiting)
        self.vsync = Vsync()
        self.retime()
        self._last_refresh = None
        self.gc_held = False
        self.gc_limit = QTimer(self)
        self.gc_limit.setSingleShot(True)
        self.gc_limit.timeout.connect(self.release_gc)
        self.ui_limit = QTimer(self)
        self.ui_limit.setSingleShot(True)
        self.ui_limit.timeout.connect(self.cap_ui_thread)
        self._motion_since = None   # perf_counter ms when the current stretch of motion began
        self._stopped_at = -1e9     # perf_counter ms when the clock last stopped
        self._ui_capped = False     # this stretch held the UI thread for UI_HELD_MS already

    frame_time = None   # while a vsync-paced tick runs: when its frame will be on screen
    last_wheel = -1e9   # perf_counter ms of the last wheel turn (SmoothScroll): work ahead waits for a pause
    WHEEL_QUIET_MS = 1000.0

    @classmethod
    def wheel_turned(cls):
        cls.last_wheel = time.perf_counter() * 1000.0

    def scrolled_lately(self):
        return time.perf_counter() * 1000.0 - FrameClock.last_wheel < self.WHEEL_QUIET_MS

    @staticmethod
    def now():
        if FrameClock.frame_time is not None:
            return FrameClock.frame_time
        return time.perf_counter() * 1000.0

    HZ_REREAD_MS = 250.0

    def retime(self):
        """Read the window's screen's rate again: when a motion starts, and every HZ_REREAD_MS while it runs
        (the window moved to another screen, or the screen's rate changed)."""
        self._hz_at = time.perf_counter() * 1000.0
        self.hz = refresh_hz()
        self.interval_ms = max(1, int(1000.0 / self.hz))
        self.vsync.expected = 1000.0 / self.hz
        return self.hz

    def timer_ms(self):
        """Paced by the vblanks: a 1 ms check that steps only once a refresh. Without compositor timing, the
        refresh interval itself."""
        if self.vsync.usable is not False and self.vsync.refresh(time.perf_counter() * 1000.0) is not None:
            return 1
        return self.interval_ms

    def add(self, animation):
        holding = self.holding()
        if animation not in self.running:
            self.running.append(animation)
            if kind_of(animation):
                self.update_every()
        if not self.timer.isActive():
            self.retime()   # a screen may have been added or changed, or the window moved
            self._last_refresh = None
            self.timer.start(self.timer_ms())
            self.hold_gc()
        if getattr(animation, "holds_ui", True):
            now = time.perf_counter() * 1000.0
            if not holding and (self._motion_since is None or now - self._stopped_at >= UI_REARM_IDLE_MS):
                self._motion_since, self._ui_capped = now, False   # after a real pause: a new stretch
            self.hold_ui_thread()

    def holding(self):
        """True while a motion that holds the UI thread short runs (a looping pulse doesn't: ``holds_ui``)."""
        return any(getattr(a, "holds_ui", True) for a in self.running)

    def remove(self, animation):
        holding = self.holding()
        if animation in self.running:
            self.running.remove(animation)
        if self._costs and not any(getattr(a, "big", False) for a in self.running):
            self._run_ended()
        if holding and not self.holding():
            self._stopped_at = time.perf_counter() * 1000.0
            self.release_ui_thread()
        if not self.running:
            self.timer.stop()
            self.release_gc()
            self.release_ui_thread()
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

    # The UI thread gets the interpreter back at once while something moves ----------------------------------------
    def hold_ui_thread(self):
        """See MOTION_SWITCH_S, for at most UI_HELD_MS of motion without a pause (see UI_HELD_MS)."""
        if self._ui_capped or _ui_hold["before"] is not None:
            return
        since = self._motion_since if self._motion_since is not None else time.perf_counter() * 1000.0
        left = UI_HELD_MS - (time.perf_counter() * 1000.0 - since)
        if left <= 0:
            self._ui_capped = True
            return
        if _hold_switch(self):
            self.ui_limit.start(max(1, int(left)))

    def cap_ui_thread(self):
        """UI_HELD_MS of motion without a pause: give the 1 ms back until the clock has stood still."""
        self._ui_capped = True
        self.release_ui_thread()

    def release_ui_thread(self):
        self.ui_limit.stop()
        _release_switch(self)   # only what this clock held: another clock's motion keeps its own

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
        return 1000.0 / self.hz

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
        self.update_every()

    def set_size(self, key):
        """The window's size changed: its own history (if any) picks N until the next measure."""
        self.size_key = key
        self.update_every()

    def seen_cost(self, kinds):
        """What big frames of ``kinds`` were seen to cost at this window size (ms). A kind not seen here yet
        counts as the dearest one that was; with no kinds (nothing big moves), the dearest one."""
        here = {kind: costs for (size, kind), costs in self.seen.items() if size == self.size_key and costs}
        dearest = max((max(costs) for costs in here.values()), default=0.0)
        if not kinds:
            return dearest
        return max(max(here[kind]) if kind in here else dearest for kind in kinds)

    def update_every(self):
        kinds = {kind_of(animation) for animation in self.running} - {None}
        self.big_every = max(self.every_for(self.flush_ms), self.every_for(self.seen_cost(kinds)))

    def _run_ended(self):
        costs, self._costs = sorted(self._costs[1:]), []   # the first includes the click's own work
        kinds, self._run_kinds = self._run_kinds or {"big"}, set()
        self._big_at = None
        if len(costs) < 3:
            return
        for kind in kinds:
            recent = self.seen.setdefault((self.size_key, kind), [])
            recent.append(costs[len(costs) // 2])
            del recent[:-RUNS_KEPT]
        self.update_every()

    def tick(self):
        real = self.now()   # outside a tick this is the real time (tests replace it)
        if self._drawing_since is not None and real - self._drawing_since >= PICTURE_WAIT_MS:
            self._drawing_since = None   # nothing draws it (a minimised window)
        if self._big_at is not None and self._drawing_since is None:
            # What a big frame costs: from its step to the first tick the UI thread can take again, in real
            # time (with vblank pacing the steps' own times are whole refreshes apart, whatever they cost).
            self._costs.append(real - self._big_at)
            self._big_at = None
        if real - self._hz_at >= self.HZ_REREAD_MS:
            hz = self.hz
            if self.retime() != hz:
                self._last_refresh = None   # another rate: the next step starts its new cadence
                if self.timer.isActive() and self.timer.interval() != 1:
                    self.timer.setInterval(self.interval_ms)
        paced = self.vsync.refresh(real) if self.timer.interval() == 1 else None
        if paced is not None:
            _index, present = paced
            period = self.vsync.used_period or self.vsync.period
            last = self._last_refresh
            if last is not None and present < last + period * 0.5:
                return   # this refresh has its step already (by time: a new phase reading may shift the index)
            # Never back in time: a fresh phase reading can move the vblank by a few microseconds.
            present = max(present, real, last + period if last is not None else 0.0)
            self._last_refresh = present
            if self.vsync.anchor is not None:
                # Paced at the window's screen's rate with a phase of Connect's own (DWM times another
                # display): there is no real present time to show, so the step is stamped with now. It still
                # steps once a period.
                present = real
            FrameClock.frame_time = present
            try:
                self._tick(FrameClock.frame_time, real)
            finally:
                FrameClock.frame_time = None
            return
        self._tick(real, real)

    def _tick(self, now, real):
        period = self.period_ms
        big_due = self._drawing_since is None and (
            self.big_every <= 1 or now - self._last_big >= period * (self.big_every - 0.5))
        if big_due:
            self._last_big = now
        stepped_big = False
        for animation in list(self.running):
            big = getattr(animation, "big", False)
            if not big_due and big:
                continue
            stepped_big = stepped_big or big
            if big:
                self._run_kinds.add(kind_of(animation))
            try:
                animation._advance(now)
            except RuntimeError:   # deleted while it ran
                self.remove(animation)
        if stepped_big:
            if any(getattr(a, "big", False) for a in self.running):
                self._big_at = real
                self.wait_for_picture(real)
            else:
                self._run_ended()

    def wait_for_picture(self, real):
        """The next big step waits until this one is drawn. Windows hands out a timer's turn before a waiting picture,
        so a fold laid the page out two or three times for each picture that was seen (0.5.6, measured at 4K). An event
        behind the pictures says when it is done; only a running event loop delivers it."""
        if QThread.currentThread().loopLevel() > 0:
            self._drawing_since, self._passes = real, 2
            self._behind_the_pictures()

    def _behind_the_pictures(self):
        QCoreApplication.postEvent(self, QEvent(QEvent.Type.User), Qt.EventPriority.LowEventPriority.value - 1)

    def customEvent(self, _event):   # noqa: N802 - Qt's name
        if self._drawing_since is None:
            return
        self._passes -= 1
        if self._passes:   # the first pass laid the window out, the picture comes with the second (components.frame_ready)
            self._behind_the_pictures()
            return
        self._drawing_since = None
        if self._big_at is not None:
            self._costs.append(time.perf_counter() * 1000.0 - self._big_at)
            self._big_at = None


def kind_of(animation):
    """The kind of big motion ``animation`` is (its ``big``: True is "big"), or None for small motion."""
    big = getattr(animation, "big", False)
    if not big:
        return None
    return "big" if big is True else str(big)


_clock = None


def when_idle(key, work):
    """``work`` now, or once nothing moves (at most half a second later): see FrameClock.when_idle. Without a
    running application it runs now."""
    if QGuiApplication.instance() is None:
        work()
        return
    clock().when_idle(key, work)


HAND_WAIT_MS = 50   # how often work that waits for the mouse button looks again


def when_hands_off(key, work):
    """when_idle, and not while a mouse button is down either: a slider being dragged is no animation, so work done
    ahead ran inside every step of the drag (18 ms a step instead of 7). For work nobody waits for."""
    def run():
        if QGuiApplication.instance() is not None and QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            QTimer.singleShot(HAND_WAIT_MS, lambda: when_hands_off(key, work))
        else:
            work()

    when_idle(key, run)


_settled = False


def settle_heap():
    """Once, after the window and its pages are built: collect, then move everything that exists into the
    permanent generation, so the collector's full passes only walk what was made since (21 Dec: on a big heap a
    full pass took 12-50 ms and stalled whatever frame it landed in). Only the first call does anything."""
    global _settled
    if _settled:
        return
    _settled = True
    gc.collect()
    gc.freeze()


def _timer_period(fine):
    """Windows' system timer at MOTION_TIMER_MS while ``fine`` (for this process only, Windows 10 2004 on), else
    back to its own. Nothing elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        winmm = ctypes.windll.winmm
        (winmm.timeBeginPeriod if fine else winmm.timeEndPeriod)(MOTION_TIMER_MS)
    except (AttributeError, OSError):   # no winmm: the default timer, nothing worse
        pass


# The held switch interval lives here, not on a clock: a clock left behind (a new application made a new one) can't
# leave the process at 1 ms, and timeBeginPeriod / timeEndPeriod stay one to one.
_ui_hold = {"before": None, "by": None}   # the switch interval before the motion, and the clock holding it short


def _hold_switch(by):
    """Switch interval and system timer at 1 ms for clock ``by``. Only if nobody shortened it already (an app or
    test that set its own keeps it). True when this held it now."""
    if _ui_hold["before"] is not None or sys.getswitchinterval() <= MOTION_SWITCH_S:
        return False
    _ui_hold["before"], _ui_hold["by"] = sys.getswitchinterval(), by
    sys.setswitchinterval(MOTION_SWITCH_S)
    _timer_period(True)
    return True


def _release_switch(by=None):
    """Give the switch interval and timer back: what clock ``by`` held, or (None) whatever is held."""
    if _ui_hold["before"] is None or (by is not None and _ui_hold["by"] is not by):
        return
    before = _ui_hold["before"]
    _ui_hold["before"] = _ui_hold["by"] = None
    sys.setswitchinterval(before)
    _timer_period(False)


def clock():
    global _clock
    app = QGuiApplication.instance()
    if _clock is None or _clock.parent() is not app:
        if _clock is not None:
            try:
                _clock.ui_limit.stop()
            except RuntimeError:   # gone with its application
                pass
        _release_switch()   # whatever the old clock held
        _clock = FrameClock(app)
    return _clock


class ClockAnimation(QObject):
    """QVariantAnimation's calls for a float run, driven by the display-rate clock."""

    valueChanged = Signal(object)
    finished = Signal()
    State = QAbstractAnimation.State

    big = False   # a big-area motion: steps at the clock's reduced cadence (FrameClock.big_every)
    holds_ui = True   # False for a pulse that loops while something waits: it doesn't keep the 1 ms switch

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
