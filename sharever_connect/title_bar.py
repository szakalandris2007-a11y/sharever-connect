"""Mossort step 5: the top bar as the window's title bar.

The window stays a real Windows window: Qt draws no frame (FramelessWindowHint), but the Windows styles that
give resizing, Aero Snap, Snap Layouts, Alt+Space, the minimise/maximise animations, the shadow and Windows 11's
rounded corners are put back, and two messages are answered here instead of by Windows:

* WM_NCCALCSIZE: the whole window is client area (no caption, no frame), except when maximised, where the
  client area is the monitor's work area, so nothing hangs off the screen on any monitor or DPI.
* WM_NCHITTEST: the edges resize, the top bar moves the window (double-click maximises, Windows does that for a
  caption), the maximise button answers HTMAXBUTTON so Windows 11 shows Snap Layouts over it, and every control
  in the bar stays clickable.

Because the maximise button is a caption button to Windows, its mouse messages arrive as WM_NC* messages: they
are turned into the button's hover and click here.

This is opt-in (``SHAREVER_TITLE_BAR=custom``) until the manual checklist in docs/title-bar-checklist.md passes
on real monitors; by default the window keeps Windows' own dark caption (the step 2 state).

``FullScreen`` (F11, build27) works with both: the window covers its whole screen, taskbar included, and comes back
to exactly the normal size and place it had.
"""

import os
import sys

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .plain_buttons import QPushButton

# Window messages and hit-test answers (WinUser.h).
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCMOUSEMOVE = 0x00A0
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONUP = 0x00A2
WM_NCLBUTTONDBLCLK = 0x00A3
WM_NCMOUSELEAVE = 0x02A2
HTCLIENT, HTCAPTION, HTMAXBUTTON = 1, 2, 9
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17

GLYPH_MINIMIZE, GLYPH_MAXIMIZE, GLYPH_RESTORE, GLYPH_CLOSE = "", "", "", ""
BUTTON = QSize(46, 48)


def wanted(chosen=False):
    """The custom title bar is opt-in until it has passed the manual checklist on real hardware: Settings → App →
    "Try the new title bar" (``chosen``), or SHAREVER_TITLE_BAR=custom."""
    if sys.platform != "win32":
        return False
    return chosen is True or os.environ.get("SHAREVER_TITLE_BAR", "").strip().lower() == "custom"


def hit_test(point, size, border, caption, maximized, max_button=None, controls=()):
    """What Windows should treat ``point`` (window coordinates, logical px) as.

    ``border`` is the resize band, ``caption`` the bar's height, ``max_button`` the maximise button's rect and
    ``controls`` the rects of everything clickable in the bar (they stay client area)."""
    x, y, width, height = point.x(), point.y(), size.width(), size.height()
    if not (0 <= x < width and 0 <= y < height):
        return HTCLIENT
    if not maximized:
        left, right = x < border, x >= width - border
        top, bottom = y < border, y >= height - border
        corner = border * 2   # corners are easier to grab than the thin edge
        if top and (left or x < corner):
            return HTTOPLEFT
        if top and (right or x >= width - corner):
            return HTTOPRIGHT
        if bottom and (left or x < corner):
            return HTBOTTOMLEFT
        if bottom and (right or x >= width - corner):
            return HTBOTTOMRIGHT
        if left:
            return HTLEFT
        if right:
            return HTRIGHT
        if top:
            return HTTOP
        if bottom:
            return HTBOTTOM
    if max_button is not None and max_button.contains(point):
        return HTMAXBUTTON
    if y < caption:
        if any(rect.contains(point) for rect in controls):
            return HTCLIENT
        return HTCAPTION
    return HTCLIENT


def maximized_client(work_area, autohide_edges=()):
    """The client rect of a maximised window: the monitor's work area. An auto-hidden taskbar keeps a 1 px strip
    on its edge, so it can still slide out."""
    rect = QRect(work_area)
    if "top" in autohide_edges:
        rect.setTop(rect.top() + 1)
    if "bottom" in autohide_edges:
        rect.setBottom(rect.bottom() - 1)
    if "left" in autohide_edges:
        rect.setLeft(rect.left() + 1)
    if "right" in autohide_edges:
        rect.setRight(rect.right() - 1)
    return rect


class CaptionButton(QPushButton):
    def __init__(self, glyph, name, close=False):
        super().__init__(glyph)
        self.setObjectName("captionClose" if close else "captionButton")
        self.setFixedSize(BUTTON)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # Alt+Space and the keyboard reach them through Windows
        self.setAccessibleName(name)
        self.setToolTip(name)
        font = QFont("Segoe Fluent Icons")
        font.setFamilies(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
        font.setPixelSize(10)
        self.setFont(font)

    def set_hover(self, on):
        """Hover while Windows owns the mouse (the maximise button is a caption button to it)."""
        if self.property("ncHover") != on:
            self.setProperty("ncHover", on)
            self.style().unpolish(self)
            self.style().polish(self)


class CaptionButtons(QWidget):
    """Minimise, maximise/restore and close: 46 x 48, transparent, white 13 % on hover, close red."""

    closing = Signal()

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.minimize = CaptionButton(GLYPH_MINIMIZE, "Minimize")
        self.maximize = CaptionButton(GLYPH_MAXIMIZE, "Maximize")
        self.close_button = CaptionButton(GLYPH_CLOSE, "Close", close=True)
        for control in (self.minimize, self.maximize, self.close_button):
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignTop)
        self.minimize.clicked.connect(window.showMinimized)
        self.maximize.clicked.connect(self.toggle)
        self.close_button.clicked.connect(window.close)
        self.sync()

    def toggle(self):
        if self.window_.isFullScreen():
            self.window_.full_screen.leave()
        elif self.window_.isMaximized():
            self.window_.showNormal()
        else:
            self.window_.showMaximized()

    def sync(self):
        full, maximized = self.window_.isFullScreen(), self.window_.isMaximized()
        self.maximize.setText(GLYPH_RESTORE if full or maximized else GLYPH_MAXIMIZE)
        name = "Leave full screen" if full else "Restore" if maximized else "Maximize"
        self.maximize.setAccessibleName(name)
        self.maximize.setToolTip(name)


class TitleBarFrame:
    """Wires a QMainWindow and its top bar into a native-feeling custom title bar (Windows only)."""

    def __init__(self, window, bar, buttons):
        self.window = window
        self.bar = bar
        self.buttons = buttons
        self.pressed = False
        window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)

    # Win32 ------------------------------------------------------------------------------------------------
    @staticmethod
    def native():
        """A real Windows window (not the offscreen platform the tests and screenshots use)."""
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        return sys.platform == "win32" and app is not None and app.platformName() == "windows"

    def hwnd(self):
        if not self.native():
            return 0
        try:
            return int(self.window.winId())
        except (TypeError, ValueError):
            return 0

    def apply_styles(self):
        """Put back the styles Qt drops for a frameless window, and ask DWM for the shadow and round corners."""
        if not self.native():
            return False
        import ctypes
        from ctypes import wintypes
        hwnd = self.hwnd()
        if not hwnd:
            return False
        user32, dwmapi = ctypes.windll.user32, ctypes.windll.dwmapi
        GWL_STYLE = -16
        WS_CAPTION, WS_THICKFRAME, WS_SYSMENU = 0x00C00000, 0x00040000, 0x00080000
        WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00020000, 0x00010000
        get = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        put = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get.restype = ctypes.c_ssize_t
        get.argtypes = [wintypes.HWND, ctypes.c_int]
        put.restype = ctypes.c_ssize_t
        put.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        full = self.window.isFullScreen()
        if not full:   # in full screen Qt leaves these off on purpose: with them the taskbar could stay in front
            style = get(hwnd, GWL_STYLE)
            put(hwnd, GWL_STYLE, style | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)

        class MARGINS(ctypes.Structure):
            _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int),
                        ("bottom", ctypes.c_int)]

        dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(0, 0, 0, 0 if full else 1)))   # the shadow
        for attribute, value in ((20, 1),    # DWMWA_USE_IMMERSIVE_DARK_MODE
                                 (33, 2) if not full else (33, 1)):   # DWMWA_WINDOW_CORNER_PREFERENCE: round, or not
            number = ctypes.c_int(value)
            dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(number), ctypes.sizeof(number))
        SWP = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020   # NOSIZE NOMOVE NOZORDER NOACTIVATE FRAMECHANGED
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP)
        return True

    def dpi(self):
        if not self.hwnd():
            return round(96 * (self.window.devicePixelRatioF() or 1.0))
        import ctypes
        try:
            return ctypes.windll.user32.GetDpiForWindow(self.hwnd()) or 96
        except (AttributeError, OSError):
            return 96

    def border(self):
        """The resize band, in logical px: Windows' own frame width for this window's DPI."""
        scale = self.dpi() / 96
        if self.hwnd():
            import ctypes
            try:
                metric = ctypes.windll.user32.GetSystemMetricsForDpi
                frame = metric(32, self.dpi()) + metric(92, self.dpi())   # SM_CXSIZEFRAME + SM_CXPADDEDBORDER
                return max(4, round(frame / scale))
            except (AttributeError, OSError):
                pass
        return 8

    def work_area(self, hwnd):
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        monitor = ctypes.windll.user32.MonitorFromWindow(hwnd, 2)   # MONITOR_DEFAULTTONEAREST
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        ctypes.windll.user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        work, whole = info.rcWork, info.rcMonitor
        edges = self.autohide_edges(whole)
        return maximized_client(QRect(QPoint(work.left, work.top), QPoint(work.right - 1, work.bottom - 1)), edges)

    @staticmethod
    def autohide_edges(monitor):
        import ctypes
        from ctypes import wintypes

        class APPBARDATA(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                        ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]

        edges = []
        shell = ctypes.windll.shell32
        for edge, name in ((0, "left"), (1, "top"), (2, "right"), (3, "bottom")):
            data = APPBARDATA()
            data.cbSize = ctypes.sizeof(APPBARDATA)
            data.uEdge = edge
            data.rc = monitor
            if shell.SHAppBarMessage(0x0000000B, ctypes.byref(data)):   # ABM_GETAUTOHIDEBAREX
                edges.append(name)
        return edges

    # Messages ----------------------------------------------------------------------------------------------
    def controls(self):
        """Rects (window coordinates) of what is clickable in the bar."""
        from PySide6.QtWidgets import QAbstractButton, QLineEdit
        rects = []
        for widget in self.bar.findChildren(QWidget):
            if not widget.isVisible():
                continue
            if isinstance(widget, (QAbstractButton, QLineEdit)) or widget.focusPolicy() != Qt.FocusPolicy.NoFocus:
                rects.append(QRect(widget.mapTo(self.window, QPoint(0, 0)), widget.size()))
        return rects

    def logical_point(self, screen_x, screen_y):
        """Windows gives physical screen px; the window thinks in logical px."""
        from PySide6.QtGui import QCursor
        ratio = self.window.devicePixelRatioF() or 1.0
        if sys.platform == "win32" and self.hwnd():
            import ctypes
            from ctypes import wintypes
            point = wintypes.POINT(screen_x, screen_y)
            ctypes.windll.user32.ScreenToClient(self.hwnd(), ctypes.byref(point))
            return QPoint(round(point.x / ratio), round(point.y / ratio))
        return self.window.mapFromGlobal(QCursor.pos())

    def reset_button(self):
        """The maximise button without the hover or press Windows left it in (full screen came or went)."""
        self.pressed = False
        self.buttons.maximize.setDown(False)
        self.buttons.maximize.set_hover(False)

    def hit(self, point):
        if self.window.isFullScreen():
            return HTCLIENT   # nothing to drag or resize, and the maximise button is an ordinary one
        maximize = self.buttons.maximize
        max_rect = QRect(maximize.mapTo(self.window, QPoint(0, 0)), maximize.size()) if maximize.isVisible() \
            else None
        controls = [rect for rect in self.controls() if rect != max_rect]
        return hit_test(point, self.window.size(), self.border(), self.bar.height(),
                        self.window.isMaximized(), max_rect, controls)

    def native_event(self, event_type, message):
        """QMainWindow.nativeEvent's work. Returns (handled, result)."""
        if sys.platform != "win32" or event_type not in (b"windows_generic_MSG", "windows_generic_MSG"):
            return False, 0
        import ctypes
        from ctypes import wintypes
        msg = wintypes.MSG.from_address(int(message))
        kind = msg.message
        if kind == WM_NCCALCSIZE and msg.wParam:
            # Full screen keeps Qt's "maximised" bit when the window was maximised: there it is the whole screen
            if self.window.isMaximized() and not self.window.isFullScreen():
                class NCCALCSIZE_PARAMS(ctypes.Structure):
                    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

                params = NCCALCSIZE_PARAMS.from_address(msg.lParam)
                area = self.work_area(msg.hWnd)
                params.rgrc[0].left, params.rgrc[0].top = area.left(), area.top()
                params.rgrc[0].right, params.rgrc[0].bottom = area.right() + 1, area.bottom() + 1
            return True, 0   # no frame, no caption: all client area
        if kind == WM_NCHITTEST:
            x = ctypes.c_short(msg.lParam & 0xFFFF).value
            y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
            answer = self.hit(self.logical_point(x, y))
            self.buttons.maximize.set_hover(answer == HTMAXBUTTON)
            return True, answer
        if msg.wParam == HTMAXBUTTON and kind in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK):
            self.pressed = True
            self.buttons.maximize.setDown(True)
            return True, 0
        if kind == WM_NCLBUTTONUP and msg.wParam == HTMAXBUTTON:
            was = self.pressed
            self.pressed = False
            self.buttons.maximize.setDown(False)
            if was:
                self.buttons.toggle()
            return True, 0
        if kind in (WM_NCMOUSELEAVE,) or (kind == WM_NCMOUSEMOVE and msg.wParam != HTMAXBUTTON):
            self.buttons.maximize.set_hover(False)
            if self.pressed and kind == WM_NCMOUSELEAVE:
                self.pressed = False
                self.buttons.maximize.setDown(False)
        return False, 0


class FullScreen(QObject):
    """F11: the window over its whole screen, and back to exactly the normal size and place it had.

    Also when it was maximised before (the owner, 25 Dec): back to maximised looked as if F11 had done nothing, only
    the taskbar came and went. Qt covers the screen the window is on (also at another scale than the main one).
    Nothing about it is ever saved."""

    def __init__(self, window, bar):
        super().__init__(window)
        self.window = window
        self.bar = bar
        self.before = None     # while on: (normal geometry, its screen, that screen's rect)
        self.switching = False
        self.buttons = None    # with Windows' own caption: minimise, leave and close, only while on
        self.margins = None
        self.watched = None    # the native window whose screen is followed while on
        bar.installEventFilter(self)

    @property
    def on(self):
        return self.window.isFullScreen()

    def toggle(self):
        return self.leave() if self.on else self.enter()

    def enter(self):
        window = self.window
        if self.on or not window.isVisible() or window.isMinimized():
            return False
        screen = window.screen()
        self.before = (window.normalGeometry() if window.isMaximized() else window.geometry(), screen,
                       screen.geometry() if screen is not None else QRect())
        self.switch(window.windowState() | Qt.WindowState.WindowFullScreen)
        handle = window.windowHandle()
        if handle is not None and handle is not self.watched:
            self.watched = handle
            handle.screenChanged.connect(self.look_at_screen)
        if screen is not None:
            screen.geometryChanged.connect(self.look_at_screen)
        return self.on

    def leave(self):
        window = self.window
        if not self.on:
            return False
        geometry, screen, area = self.before or (QRect(), None, QRect())
        bits = Qt.WindowState.WindowFullScreen | Qt.WindowState.WindowMaximized
        self.switch(window.windowState() & ~bits)
        if geometry.isNull() or window.isMinimized():
            return True
        now = window.screen()
        if now is not screen or now is None or now.geometry() != area:
            window.screen_resized()   # its screen went or changed meanwhile: the window fits the one it is on
        elif window.geometry() != geometry:
            window.setGeometry(geometry)
        return True

    def switch(self, state):
        """Change the window's state in one step: painting waits until everything has its new place, then the whole
        window is drawn at once, so no half-way size and no empty part shows."""
        from .popover import Popover
        window = self.window
        for popup in window.findChildren(Popover, options=Qt.FindChildOption.FindDirectChildrenOnly):
            popup.close_popup(animate=False)   # also one still fading out: its place is another one now
        window.setUpdatesEnabled(False)
        self.switching = True
        try:
            if not state & Qt.WindowState.WindowFullScreen:
                self.show_buttons(False)   # before the window is small again: they never make it wider
            window.setWindowState(state)
            self.settle()
        finally:
            self.switching = False
            window.setUpdatesEnabled(True)
        if window.isVisible():
            from .components import repaint_now
            repaint_now(window)

    def state_changed(self):
        """The window's state changed, and not by a switch: looked at in a moment, once Windows has said it all (a
        late word about the state before it can come in between)."""
        if not self.switching and self.on != (self.before is not None):
            QTimer.singleShot(0, self, self.catch_up)

    def catch_up(self):
        if self.on != (self.before is not None):   # Windows itself took it out of full screen (or put it in)
            self.settle()

    def settle(self):
        """The top bar and the frame for the state the window is in now."""
        on, frame = self.on, getattr(self.window, "title_frame", None)
        if not on:
            screen = self.before[1] if self.before is not None else None
            self.before = None
            try:
                if screen is not None:
                    screen.geometryChanged.disconnect(self.look_at_screen)
            except (RuntimeError, TypeError):   # that screen was unplugged
                pass
        elif self.before is None:
            self.before = (QRect(), None, QRect())
        if frame is not None:
            frame.reset_button()
            frame.apply_styles()
            frame.buttons.sync()
        else:
            self.show_buttons(on)

    def show_buttons(self, on):
        """Windows' own caption is gone in full screen: its three buttons are in the top bar meanwhile."""
        row = self.bar.layout()
        if on and self.buttons is None:
            self.buttons = CaptionButtons(self.window)
            self.buttons.hide()
            row.addWidget(self.buttons, 0, Qt.AlignmentFlag.AlignTop)
            self.margins = row.contentsMargins()
        if self.buttons is None:
            return
        keep = self.margins
        row.setContentsMargins(keep.left(), keep.top(), 0 if on else keep.right(), keep.bottom())
        self.buttons.setVisible(on)
        self.buttons.sync()

    def look_at_screen(self, *_):
        """The screen got another size, or the window is on another one (its own was unplugged)."""
        QTimer.singleShot(0, self, self.cover_screen)

    def cover_screen(self):
        window = self.window
        screen = window.screen()
        if self.on and not window.isMinimized() and screen is not None and window.geometry() != screen.geometry():
            window.setGeometry(screen.geometry())

    def eventFilter(self, watched, event):   # noqa: N802 - Qt's name
        """A double-click on the empty top bar leaves full screen (elsewhere Windows' caption answers it)."""
        if event.type() == QEvent.Type.MouseButtonDblClick and self.on and \
                event.button() == Qt.MouseButton.LeftButton:
            from PySide6.QtWidgets import QAbstractButton, QLineEdit
            under = watched.childAt(event.position().toPoint())
            while under is not None and under is not watched:
                if isinstance(under, (QAbstractButton, QLineEdit)):
                    return False   # Refresh, pressed twice: off while it reads, so the second press came here
                under = under.parentWidget()
            self.leave()
            return True
        return False
