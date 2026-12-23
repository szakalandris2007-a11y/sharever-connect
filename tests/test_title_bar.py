"""Mossort step 5: the top bar as the window's title bar (the parts a test can reach; the rest is in
docs/title-bar-checklist.md)."""

import ctypes
import sys
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, QSize

from sharever_connect import title_bar
from sharever_connect.title_bar import (HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT, HTCAPTION, HTCLIENT, HTLEFT,
                                        HTMAXBUTTON, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, hit_test,
                                        maximized_client)
from tests import test_ui

ROOT = Path(__file__).resolve().parents[1]
SIZE = QSize(1360, 900)
MAX = QRect(1360 - 92, 0, 46, 48)
BELL = QRect(1100, 18, 40, 40)


def hit(x, y, maximized=False):
    return hit_test(QPoint(x, y), SIZE, 8, 76, maximized, MAX, [BELL])


class HitTestTests(unittest.TestCase):
    def test_edges_and_corners_resize(self):
        self.assertEqual(hit(0, 0), HTTOPLEFT)
        self.assertEqual(hit(1359, 0), HTTOPRIGHT)
        self.assertEqual(hit(0, 899), HTBOTTOMLEFT)
        self.assertEqual(hit(1359, 899), HTBOTTOMRIGHT)
        self.assertEqual(hit(10, 2), HTTOPLEFT)        # corners reach a little along the edge
        self.assertEqual(hit(0, 400), HTLEFT)
        self.assertEqual(hit(1359, 400), HTRIGHT)
        self.assertEqual(hit(600, 0), HTTOP)
        self.assertEqual(hit(600, 899), HTBOTTOM)

    def test_the_bar_moves_the_window_and_its_controls_stay_clickable(self):
        self.assertEqual(hit(600, 40), HTCAPTION)       # empty bar: drag, double-click maximises
        self.assertEqual(hit(1110, 30), HTCLIENT)       # the bell
        self.assertEqual(hit(600, 300), HTCLIENT)       # the page

    def test_the_maximise_button_is_a_caption_button_for_snap_layouts(self):
        self.assertEqual(hit(1360 - 70, 20), HTMAXBUTTON)
        self.assertEqual(hit(1360 - 70, 2), HTTOP)      # its top edge still resizes a normal window

    def test_a_maximised_window_has_no_resize_edges(self):
        self.assertEqual(hit(0, 0, True), HTCAPTION)
        self.assertEqual(hit(0, 400, True), HTCLIENT)
        self.assertEqual(hit(1360 - 70, 2, True), HTMAXBUTTON)   # Fitts: the very top pixel works

    def test_outside_the_window_is_not_ours(self):
        self.assertEqual(hit(-5, 10), HTCLIENT)


class MaximizedTests(unittest.TestCase):
    def test_a_maximised_window_fills_the_work_area_of_its_own_monitor(self):
        # A second monitor to the right at 150 %: physical px, as Windows gives them.
        work = QRect(QPoint(1920, 0), QPoint(1920 + 2880 - 1, 1680 - 1))
        self.assertEqual(maximized_client(work), work)

    def test_an_auto_hidden_taskbar_keeps_its_pixel(self):
        work = QRect(0, 0, 1920, 1080)
        rect = maximized_client(work, ["bottom"])
        self.assertEqual(rect.bottom(), work.bottom() - 1)
        self.assertEqual(rect.top(), 0)


@unittest.skipUnless(sys.platform == "win32", "Windows messages")
class WindowTests(test_ui.ScreenTests):
    def custom_window(self):
        with patch.object(title_bar, "wanted", return_value=True):
            window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.show()
        for _ in range(4):
            self.app.processEvents()
        return window

    @staticmethod
    def message(kind, wparam=0, lparam=0):
        msg = wintypes.MSG()
        msg.message, msg.wParam, msg.lParam = kind, wparam, lparam
        return msg

    def send(self, window, msg):
        return window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))

    def test_by_default_windows_draws_its_own_dark_caption(self):
        window = self.make(test_ui.IDLE)
        self.assertIsNone(window.title_frame)
        self.assertFalse(hasattr(window, "caption_buttons"))
        with patch.dict("os.environ", {"SHAREVER_TITLE_BAR": "custom"}):
            self.assertTrue(title_bar.wanted())
        with patch.dict("os.environ", {"SHAREVER_TITLE_BAR": ""}):
            self.assertFalse(title_bar.wanted())

    def test_the_window_buttons_sit_top_right_at_46_by_48(self):
        window = self.custom_window()
        buttons = window.caption_buttons
        controls = [buttons.minimize, buttons.maximize, buttons.close_button]
        self.assertEqual([c.size() for c in controls], [QSize(46, 48)] * 3)
        right = controls[-1].mapTo(window, QPoint(controls[-1].width(), 0))
        self.assertEqual((right.x(), right.y()), (window.width(), 0))
        self.assertEqual([c.accessibleName() for c in controls], ["Minimize", "Maximize", "Close"])
        self.assertEqual(window.top_bar.height(), 76)

    def test_maximise_and_restore_follow_the_window(self):
        window = self.custom_window()
        buttons = window.caption_buttons
        buttons.maximize.click()
        self.app.processEvents()
        self.assertTrue(window.isMaximized())
        self.assertEqual(buttons.maximize.accessibleName(), "Restore")
        self.assertEqual(buttons.maximize.text(), title_bar.GLYPH_RESTORE)
        buttons.maximize.click()
        self.app.processEvents()
        self.assertFalse(window.isMaximized())
        self.assertEqual(buttons.maximize.accessibleName(), "Maximize")

    def test_hit_test_messages_answer_for_the_real_bar(self):
        window = self.custom_window()
        frame = window.title_frame
        cases = []
        bell = window.bell.mapTo(window, QPoint(5, 5))
        maximize = window.caption_buttons.maximize.mapTo(window, QPoint(20, 20))
        for point, wanted in ((QPoint(500, 40), HTCAPTION), (bell, HTCLIENT), (maximize, HTMAXBUTTON),
                              (QPoint(0, 0), HTTOPLEFT), (QPoint(700, 500), HTCLIENT)):
            with patch.object(frame, "logical_point", return_value=point):
                cases.append((self.send(window, self.message(title_bar.WM_NCHITTEST)), wanted))
        for (handled, answer), wanted in cases:
            self.assertTrue(handled)
            self.assertEqual(answer, wanted)
        self.assertFalse(window.caption_buttons.maximize.property("ncHover"))   # the last point was the page

    def test_snap_layouts_button_shows_hover_and_clicks_through_windows(self):
        window = self.custom_window()
        frame, maximize = window.title_frame, window.caption_buttons.maximize
        point = maximize.mapTo(window, QPoint(20, 20))
        with patch.object(frame, "logical_point", return_value=point):
            self.send(window, self.message(title_bar.WM_NCHITTEST))
        self.assertTrue(maximize.property("ncHover"))
        self.send(window, self.message(title_bar.WM_NCLBUTTONDOWN, HTMAXBUTTON))
        self.assertTrue(maximize.isDown())
        self.send(window, self.message(title_bar.WM_NCLBUTTONUP, HTMAXBUTTON))
        self.app.processEvents()
        self.assertTrue(window.isMaximized())
        leave = self.message(title_bar.WM_NCMOUSELEAVE)   # not handled: Qt's own turn next
        frame.native_event(b"windows_generic_MSG", ctypes.addressof(leave))
        self.assertFalse(maximize.property("ncHover"))

    def test_the_frame_is_all_client_area(self):
        window = self.custom_window()
        handled, result = self.send(window, self.message(title_bar.WM_NCCALCSIZE, 1))
        self.assertEqual((handled, result), (True, 0))
        msg = self.message(0x0200)   # WM_MOUSEMOVE: left to Qt
        self.assertEqual(window.title_frame.native_event(b"windows_generic_MSG", ctypes.addressof(msg)), (False, 0))

    def test_window_buttons_look_like_windows(self):
        source = (ROOT / "sharever_connect" / "components.py").read_text(encoding="utf-8")
        self.assertIn("background: rgba(255, 255, 255, 0.13)", source)
        self.assertIn('QPushButton#captionClose:hover, QPushButton#captionClose[ncHover="true"] {{ background: #C42B1C;\n        color: #FFFFFF; }}', source)
        self.assertIn('font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 10px;', source)
        frame = (ROOT / "sharever_connect" / "title_bar.py").read_text(encoding="utf-8")
        for needed in ("DwmExtendFrameIntoClientArea", "WS_THICKFRAME", "GetDpiForWindow", "MonitorFromWindow",
                       "(33, 2)"):
            self.assertIn(needed, frame)


for _name in dir(test_ui.ScreenTests):
    if _name.startswith("test_") and _name not in WindowTests.__dict__:
        setattr(WindowTests, _name, None)


if __name__ == "__main__":
    unittest.main()
