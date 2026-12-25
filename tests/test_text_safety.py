"""No text, however long, makes a page wider than its window or starts a resize loop (after the build9 crash).

Every label on every page is given a 300 character sentence and then a 120 character word with no break in it,
at the smallest window, a usual one and a 2560 x 1440 one. A page wider than its view means some label asked for
more width than it got; a page that keeps being resized means a feedback loop like the one that crashed Settings.
"""

import unittest

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QAbstractButton, QLabel

from sharever_connect.views.common import DIAGNOSTICS, HELP, HOME, HOSTING, SETTINGS, SUPPORT, WORLDS
from tests.test_settings_crash import Base

SENTENCE = ("A world name, a map, a PC or a summary from real data that goes on and on and on " * 4)[:300]
WORD = "W" * 120
SIZES = ((820, 600), (1360, 900), (2560, 1440))
PAGES = (HOME, WORLDS, HOSTING, SETTINGS, DIAGNOSTICS, SUPPORT, HELP)
RESIZE_LIMIT = 40   # resizes of one page while it settles once; a loop runs into the thousands


class ResizeCounter(QObject):
    def __init__(self):
        super().__init__()
        self.count = 0

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.Resize:
            self.count += 1
        return False


def where(widget):
    parts = []
    while widget is not None and len(parts) < 6:
        parts.append(type(widget).__name__ + (f"#{widget.objectName()}" if widget.objectName() else ""))
        widget = widget.parentWidget()
    return " < ".join(parts)


class TextSafetyTests(Base):
    def check_page(self, window, index, text):
        window.open_view(index)
        window.page_enter.tween.finish()
        self.pump(4)
        scroll = window.stack.currentWidget()
        page = scroll.widget()
        labels = [item for item in page.findChildren(QLabel) if not isinstance(item.parentWidget(), QAbstractButton)]
        counter = ResizeCounter()
        page.installEventFilter(counter)
        try:
            for item in labels:
                item.setText(text)
            self.pump(8)
        finally:
            page.removeEventFilter(counter)
        self.assertLess(counter.count, RESIZE_LIMIT, f"page {index} kept being resized ({counter.count} times)")
        room = scroll.viewport().width()
        if page.width() > room + 1:
            wide = sorted(((max(item.minimumSizeHint().width(), item.minimumWidth()), where(item)) for item in labels
                           if item.isVisibleTo(page)), reverse=True)[:5]
            self.fail(f"page {index} is {page.width()} wide in a {room} view with {text[:10]!r}…; widest labels: {wide}")

    def test_no_page_grows_past_its_window_with_long_text(self):
        for size in SIZES:
            for text in (SENTENCE, WORD):
                # One window for the seven pages: each page gets the text once, and only its own labels change.
                window = self.window()
                window.resize(*size)
                self.pump(4)
                for index in PAGES:
                    with self.subTest(size=size, page=index, text=text[:8]):
                        self.check_page(window, index, text)
                self.retire(window)   # hidden and deleted now, not kept with the others to the end


if __name__ == "__main__":
    unittest.main()
