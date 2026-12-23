"""In the tray Connect runs no UI timers (redesign phase 7 budget): only work that must go on without a window,
auto-stop and the crew's save copies, keeps ticking."""
from PySide6.QtCore import QTimer

from sharever_connect.views.common import HOME, HOSTING
from tests import test_ui

ALLOWED = {"AutoStop", "WorldsView"}   # stops an empty world; fetches the crew's newest saves every 2 min


class TrayTimerTests(test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def active(self, window):
        return sorted(type(timer.parent()).__name__ for timer in window.findChildren(QTimer) if timer.isActive())

    def test_only_background_work_ticks_in_the_tray(self):
        for evidence in (test_ui.IDLE, test_ui.LIVE):
            window = self.make(evidence)
            window.open_view(HOSTING)
            for _ in range(5):
                self.app.processEvents()
            self.assertIn("HostingView", self.active(window))
            window.hide()
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(set(self.active(window)) - ALLOWED, set())

    def test_a_page_shown_after_a_break_refreshes_at_once(self):
        window = self.make(test_ui.LIVE)
        window.open_view(HOME)
        for _ in range(3):
            self.app.processEvents()
        home = window.views[HOME]
        window.hide()
        self.app.processEvents()
        self.assertFalse(home.clock.isActive())
        home.hidden_at -= 60
        calls = []
        home.refresh = lambda *a: calls.append(1)
        window.show()
        for _ in range(3):
            self.app.processEvents()
        self.assertTrue(home.clock.isActive())
        self.assertEqual(calls, [1])
