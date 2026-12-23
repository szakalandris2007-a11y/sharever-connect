"""The start's budget (build11: 3000 ms to a usable window, build9 1781 ms).

Three app-wide Python event filters each saw every event in the app, about 24 000 while the window is built,
and the hover-grow filter made a Pop for every control of every page as it was first styled. Together that
added 100-240 ms to building the window offscreen, more on a real PC. Now one filter routes each kind of event
to the guards that handle it, and a control gets its Pop when the pointer first reaches it.
"""

import time
import unittest

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect import pop
from sharever_connect.__main__ import log_phases
from sharever_connect.app_guard import AppGuard, KINDS
from sharever_connect.components import HoverGuard, StrayWindowGuard, apply_theme, install_guard
from tests import test_ui

GUARD_BUDGET_MS = 40   # the guards' own work while the window is built (was 100-240 ms); never raise it


class StartupBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)
        install_guard(cls.app)

    def guard(self):
        return self.app._sharever_app_guard

    def test_one_filter_routes_all_three_guards(self):
        guard = self.guard()
        self.assertIsInstance(guard, AppGuard)
        self.assertEqual(sum(isinstance(child, AppGuard) for child in self.app.children()), 1)
        self.assertIsInstance(guard.part("stray"), StrayWindowGuard)
        self.assertIsInstance(guard.part("hover"), HoverGuard)
        self.assertIs(guard.part("pop"), self.app._pop_guard)
        for name, kinds in KINDS.items():
            for kind in kinds:
                self.assertIn(guard.part(name).eventFilter, guard.route[kind])
        self.assertNotIn(QEvent.Type.Paint, guard.route)   # the commonest events reach no guard
        self.assertNotIn(QEvent.Type.LayoutRequest, guard.route)

    def build_window(self):
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        return screens.make(test_ui.IDLE)

    def test_building_the_window_makes_no_pop_and_keeps_the_guards_cheap(self):
        guard = self.guard()
        spent = [0.0]
        routed = {}

        def timed(call):
            def run(watched, event):
                start = time.perf_counter()
                call(watched, event)
                spent[0] += time.perf_counter() - start
            return run

        for kind, calls in guard.route.items():
            routed[kind] = calls
            guard.route[kind] = tuple(timed(call) for call in calls)
        try:
            before = len(self.app._pop_guard.pops)
            window = self.build_window()
        finally:
            guard.route.update(routed)
        self.assertEqual(len(self.app._pop_guard.pops), before, "a Pop is made at the first touch, not at start")
        self.assertLessEqual(spent[0] * 1000, GUARD_BUDGET_MS)
        self.assertTrue(window.isVisible())

    def test_a_control_gets_its_pop_when_the_pointer_first_reaches_it(self):
        # Buttons no longer grow by default (build13); the lazy hand-out is what this checks.
        from unittest.mock import patch as patch_
        growing = patch_.object(pop, "GROW_BUTTONS", True)
        growing.start()
        self.addCleanup(growing.stop)
        control = QPushButton("Start")
        control.setProperty("kind", "primary")
        self.addCleanup(control.deleteLater)
        control.resize(120, 40)
        control.show()
        self.app.processEvents()
        self.assertIsNone(getattr(control, "_pop", None))
        point = QPointF(10, 10)
        self.app.sendEvent(control, QEnterEvent(point, point, control.mapToGlobal(point)))
        self.assertEqual(control._pop.kind, "button")
        self.assertTrue(control._pop.hovered)
        control.setProperty("kind", "nav")
        other = QPushButton("Home")
        other.setProperty("kind", "nav")
        self.addCleanup(other.deleteLater)
        other.show()
        self.app.sendEvent(other, QEnterEvent(point, point, other.mapToGlobal(point)))
        self.assertIsNone(getattr(other, "_pop", None), "sidebar items only fade")
        self.assertEqual(pop.kind_of(other), None)
        self.assertEqual(Qt.FocusPolicy.NoFocus, control.focusPolicy())   # HoverGuard still styles buttons

    def test_the_start_logs_where_its_time_went(self):
        with self.assertLogs("sharever_connect.launch", "INFO") as logs:
            log_phases([("imports", 700), ("qt", 820), ("services", 900), ("window", 1300), ("shown", 1310)])
        self.assertEqual(logs.records[0].getMessage(),
                         "startup phases in ms: imports 700, qt 120, services 80, window 400, shown 10; "
                         "window shown at 1310 ms (code U01)")


if __name__ == "__main__":
    unittest.main()
