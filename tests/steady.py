"""Watches what a page paints while something happens, and says what moved (0.5.6: "the app jumps on every click").

``Watch(window).during(action)`` runs ``action`` in Qt's real event loop and keeps the place of every word, button and
picture of the shown page at each paint. ``moved()`` lists what is on screen before and after but not at the same place,
``flickered()`` what was gone or elsewhere only for a moment, ``scrolled`` the page's scroll values."""

import time

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QTimer
from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QApplication, QLabel, QLineEdit, QScrollArea, QWidget

from sharever_connect.components import lay_out_now

SHOWN = (QLabel, QAbstractButton, QLineEdit, QAbstractSlider)
NEAR = 1   # px: rounding of a stretched layout


def name_of(widget):
    text = getattr(widget, "text", None)
    text = text() if callable(text) else ""
    return (type(widget).__name__, widget.objectName(), text or widget.accessibleName())


class Watch(QObject):
    def __init__(self, window, page=None):
        super().__init__()
        self.window = window
        self.page = page or window.stack.currentWidget()
        self.frames, self.scrolled = [], []

    def places(self):
        """{(name, its number among the same): rect in the window} of what can be seen of the page."""
        found, seen = {}, {}
        view = self.page.rect().translated(self.page.mapTo(self.window, QPoint(0, 0)))
        for widget in self.page.findChildren(QWidget):
            if not isinstance(widget, SHOWN) or not widget.isVisible():
                continue
            name = name_of(widget)
            if not name[2]:
                continue
            rect = widget.rect().translated(widget.mapTo(self.window, QPoint(0, 0)))
            number = seen[name] = seen.get(name, -1) + 1
            if rect.intersects(view):
                found[(*name, number)] = rect
        return found

    def scroll_value(self):
        page = self.page
        return page.verticalScrollBar().value() if isinstance(page, QScrollArea) else 0

    def keep(self):
        frame = self.places()
        if not self.frames or frame != self.frames[-1]:
            self.frames.append(frame)
        value = self.scroll_value()
        if not self.scrolled or value != self.scrolled[-1]:
            self.scrolled.append(value)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.UpdateRequest and watched is self.window:
            if not self.window.__dict__.get("_frame_due"):
                return False   # the window lets what waits go first (components.frame_ready) and is asked again
            lay_out_now()
            self.keep()
        return False

    def during(self, action, seconds=0.5):
        """Everything that is painted from ``action`` until nothing changed for a while."""
        spin(0.05)
        self.frames, self.scrolled = [], []
        self.keep()
        self.window.installEventFilter(self)
        try:
            action()
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                spin(0.03)
        finally:
            self.window.removeEventFilter(self)
        self.keep()
        return self

    def moved(self):
        """What is on screen before and after, at another place."""
        first, last = self.frames[0], self.frames[-1]
        return [f"{key[2]!r} ({key[0]}): {tuple(first[key].getRect())} -> {tuple(last[key].getRect())}"
                for key in first if key in last and far(first[key], last[key])]

    def flickered(self):
        """What was away, or at another place, only for a moment."""
        first, last = self.frames[0], self.frames[-1]
        found = []
        for key, rect in first.items():
            if key not in last or far(rect, last[key]):
                continue
            for frame in self.frames[1:-1]:
                if key not in frame or far(frame[key], rect):
                    where = tuple(frame[key].getRect()) if key in frame else "gone"
                    found.append(f"{key[2]!r} ({key[0]}): {tuple(rect.getRect())} -> {where} -> back")
                    break
        return found

    def came_and_went(self):
        """What was only there for a moment."""
        first, last = self.frames[0], self.frames[-1]
        return sorted({key[2] for frame in self.frames[1:-1] for key in frame if key not in first and key not in last})


def far(a, b):
    return max(abs(a.x() - b.x()), abs(a.y() - b.y()), abs(a.width() - b.width()), abs(a.height() - b.height())) > NEAR


def spin(seconds):
    """Qt's real loop for a moment, so that deleteLater and posted layouts happen as in the app."""
    loop = QEventLoop()
    QTimer.singleShot(max(1, round(seconds * 1000)), loop.quit)
    loop.exec()
    QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
