"""A calm launch (0.4.8): a dark splash at once, the main window fades in only once it has painted and its
first state has settled, and Windows draws dark title bars. No white frames, no layout jumping in view."""

import logging
import sys
import time

from PySide6.QtCore import QElapsedTimer, QEasingCurve, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

from . import brand
from .components import ASSETS, COLORS, MOTION, dark_title_bar, reduces_motion
from .frame_clock import ClockAnimation
from .painting import ends_painters

SETTLE_MIN_MS = 350     # the window is laid out and painted at least this long before it shows
SETTLE_MAX_MS = 1500    # never wait longer than this for the first state
FADE_MS = MOTION["fade"]


class Splash(QWidget):
    """A small dark card with the Sharever mark, painted in full by itself (nothing white can show)."""

    SIZE = (360, 200)

    def __init__(self):
        super().__init__(None, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFixedSize(*self.SIZE)
        self.setWindowTitle("Sharever Connect")
        self.mark = QSvgRenderer(str(ASSETS / "sharever-icon.svg"))
        self.icon = brand.render(52, self.devicePixelRatioF() or 2.0)   # A, cut to its tile (brand.render)
        self.clock = QElapsedTimer()
        self.clock.start()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.update)
        self.fade = None

    def showEvent(self, event):
        super().showEvent(event)
        if not reduces_motion():
            self.timer.start()

    def fade_out(self):
        """Fades away while the main window fades in, then closes."""
        self.timer.stop()
        self.fade = ClockAnimation(self)   # at the screen's refresh rate, like every motion in Connect
        self.fade.setDuration(FADE_MS)
        self.fade.setStartValue(1.0)
        self.fade.setEndValue(0.0)
        self.fade.valueChanged.connect(lambda value: self.setWindowOpacity(float(value)))
        self.fade.finished.connect(self.close)
        self.fade.start()

    def show_centered(self):
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            self.move(screen.center().x() - self.width() // 2, screen.center().y() - self.height() // 2)
        self.show()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(box, 14, 14)
        painter.fillPath(path, QColor(COLORS["surface"]))
        painter.setPen(QPen(QColor(COLORS["border"]), 1))
        painter.drawPath(path)
        if self.mark.isValid():
            painter.drawImage(QRectF(self.width() / 2 - 26, 44, 52, 52), self.icon)
        painter.setPen(QColor(COLORS["text"]))
        title = QFont(self.font())
        title.setPixelSize(17)
        title.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title)
        painter.drawText(QRectF(0, 110, self.width(), 26), Qt.AlignmentFlag.AlignCenter, "Sharever Connect")
        painter.setPen(QColor(COLORS["muted"]))
        small = QFont(self.font())
        small.setPixelSize(12)
        painter.setFont(small)
        painter.drawText(QRectF(0, 140, self.width(), 20), Qt.AlignmentFlag.AlignCenter, "Starting…")
        # A thin track with a soft accent glow sweeping along it (still, in the middle, with reduced motion).
        track = QRectF(self.width() / 2 - 70, 170, 140, 3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["elevated"]))
        painter.drawRoundedRect(track, 1.5, 1.5)
        phase = (self.clock.elapsed() % 1300) / 1300 if self.timer.isActive() else 0.5
        centre = track.left() - 40 + phase * (track.width() + 80)
        glow = QLinearGradient(centre - 40, 0, centre + 40, 0)
        accent = QColor(COLORS["accent"])
        clear = QColor(accent)
        clear.setAlpha(0)
        glow.setColorAt(0, clear)
        glow.setColorAt(0.5, accent)
        glow.setColorAt(1, clear)
        painter.setBrush(glow)
        painter.drawRoundedRect(track, 1.5, 1.5)


log = logging.getLogger("sharever_connect.launch")
_breath = None
BREATH_S = 0.1


def set_breath(splash):
    """The splash on screen while the window is built (None: nothing is built any more)."""
    global _breath
    _breath = [splash, 0.0] if splash is not None else None


def breathe():
    """Between two parts of the window being built: draw the splash and tell Windows that Connect is alive. Windows
    calls a window "Not responding" when its thread hasn't looked for messages for 5 seconds, and building every page
    takes a slow PC longer than that. No event is handled here: nothing may run in a half-built window."""
    if _breath is None or time.monotonic() - _breath[1] < BREATH_S:
        return
    _breath[1] = time.monotonic()
    try:
        _breath[0].repaint()
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            # PM_NOREMOVE: a look, nothing is taken from the queue
            ctypes.windll.user32.PeekMessageW(ctypes.byref(wintypes.MSG()), None, 0, 0, 0)
    except Exception:   # noqa: BLE001 - never a reason for Connect not to start
        set_breath(None)
IMPORTED = time.monotonic()   # fallback start mark where the process's creation time can't be read


def process_age_ms(now=None):
    """Milliseconds since this process was created (Windows: GetProcessTimes, so the installer's unpacking and
    Python's start count too); elsewhere since this module was imported."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            current = wintypes.FILETIME()
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            if kernel32.GetProcessTimes(kernel32.GetCurrentProcess(), ctypes.byref(created), ctypes.byref(exited),
                                        ctypes.byref(kernel), ctypes.byref(user)):
                kernel32.GetSystemTimeAsFileTime(ctypes.byref(current))
                ticks = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime   # noqa: E731 - 100 ns units
                return max(0, (ticks(current) - ticks(created)) // 10_000)
        except Exception:   # noqa: BLE001 - a measurement never stops the start
            pass
    return int(((time.monotonic() if now is None else now) - IMPORTED) * 1000)


class Reveal:
    """Shows ``window`` invisible (opacity 0) so it lays out and paints off view, then fades it in once
    ``settled()`` says its first state is there (or SETTLE_MAX_MS passed), and closes the splash."""

    def __init__(self, window, splash=None, settled=lambda: True, clock=time.monotonic):
        self.window, self.splash, self.settled, self.clock = window, splash, settled, clock
        self.started = None
        self.done = False
        self.timer = QTimer(window)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.check)
        self.animation = None

    def start(self):
        dark_title_bar(self.window)
        self.window.setWindowOpacity(0.0)
        self.window.show()
        self.started = self.clock()
        self.timer.start()

    def check(self):
        waited = (self.clock() - self.started) * 1000
        if waited < SETTLE_MIN_MS:
            return
        try:
            ready = bool(self.settled())
        except Exception:   # noqa: BLE001 - a state probe must never keep the window hidden
            ready = True
        if ready or waited >= SETTLE_MAX_MS:
            self.finish()

    def finish(self):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        waited = int((self.clock() - self.started) * 1000) if self.started is not None else -1
        # Cold-start budget (redesign plan §8: usable UI <= 3 s): the window takes clicks from here on.
        log.info("ui_usable %d ms after the process started (window shown %d ms after layout began, %s) "
                 "(code U00)", process_age_ms(), waited,
                 "first state settled" if waited < SETTLE_MAX_MS else "settle limit reached")
        self.animation = ClockAnimation(self.window)   # at the screen's refresh rate, not Qt's 60 Hz timer
        self.animation.valueChanged.connect(lambda value: self.window.setWindowOpacity(float(value)))
        self.animation.setDuration(FADE_MS)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(lambda: self.window.setWindowOpacity(1.0))
        self.animation.start()
        if self.splash is not None:
            self.splash.fade_out()   # a crossfade: the splash fades as the window fades in
            self.splash = None
        self.window.raise_()
        self.window.activateWindow()
