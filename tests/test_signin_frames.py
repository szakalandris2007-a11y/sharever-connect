"""Sign-in motion at 1360 x 900, every frame within the frame budget, each motion as long as the plan says:
form fade-through 70 + 150 ms, a refused field's shake 260 ms, the setting-up tick 160 ms, and the way to Home 120 + 180 ms. Set SHAREVER_FRAME_TABLE to a file path to keep the measured table."""
import os
import time
import unittest

from tests.test_feel import FRAME_BUDGET_S
from tests.test_signin_gate import GateWindow


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SignInFrameTests(GateWindow, unittest.TestCase):
    rows = []

    @classmethod
    def tearDownClass(cls):
        path = os.environ.get("SHAREVER_FRAME_TABLE")
        if path and cls.rows:
            with open(path, "a", encoding="utf-8") as table:
                for row in cls.rows:
                    table.write("\t".join(str(item) for item in row) + "\n")

    def run_frames(self, window, done, limit_s=2.0):
        """Frames until ``done()``: returns (how long it took in ms, the slowest frame in ms, frames)."""
        from PySide6.QtTest import QTest
        started = time.perf_counter()
        slowest, frames = 0.0, 0
        while not done() and time.perf_counter() - started < limit_s:
            QTest.qWait(4)
            began = time.perf_counter()
            window.repaint()
            slowest = max(slowest, time.perf_counter() - began)
            frames += 1
        took = (time.perf_counter() - started) * 1000
        self.assertTrue(done(), "the motion ended")
        return took, slowest * 1000, frames

    def check(self, name, planned, took, slowest, frames):
        self.rows.append((name, planned, f"{took:.0f}", f"{slowest:.1f}", frames))
        self.assertLess(slowest, FRAME_BUDGET_S * 1000, f"{name}: a frame took {slowest:.1f} ms")
        self.assertGreaterEqual(took, planned - 10, f"{name}: ended early ({took:.0f} ms)")
        self.assertLess(took, planned + 120, f"{name}: ran long ({took:.0f} ms)")

    def page(self, state):
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.go(state)
        self.run_frames(window, lambda: screen.cover is None and screen.fade is None)
        return window, screen

    def test_every_page_fades_through_in_70_plus_150_ms(self):
        from sharever_connect import signin_flow as flows
        window = self.window(linked=False)
        self.wait(1500)
        self.assertTrue(window.app_warmed, "Home, laid out once behind the first screen, is not part of a fade")
        screen = window.signin
        for state in (flows.EXISTING, flows.OTHER_PC, flows.EMAIL, flows.CODE, flows.SETTING_UP):
            screen.flow.go(state)
            self.check(f"{state} fade-through", 70 + 150,
                       *self.run_frames(window, lambda: screen.cover is None and screen.fade is None))
            self.assertIs(screen.forms.currentWidget(), screen.pages[screen.PAGE_OF[state]])

    def test_a_taken_name_shakes_260_ms_then_its_line_opens(self):
        from sharever_connect.signin_errors import error_for
        window = self.window(linked=False)
        self.wait(500)
        screen = window.signin
        home, moved = screen.name.pos(), []
        screen.flow.error = error_for("name_taken")
        screen.flow.on_change()

        def shaken():
            moved.append(screen.name.x() - home.x())
            return screen.name_error.tween.running or screen.name_error.maximumHeight() > 0

        self.check("Shake", 260, *self.run_frames(window, shaken))
        self.assertTrue(3 <= max(moved) <= 6 and -6 <= min(moved) <= -3, moved)
        self.check("Error line opens", 200, *self.run_frames(window, lambda: not screen.name_error.tween.running))
        self.assertEqual(screen.name.x(), home.x(), "back in place")

    def test_the_setting_up_mark_ticks_in_160_ms(self):
        window, screen = self.page("setting_up")
        screen.mark.set_state("done", animate=True)
        self.check("Setup tick", 160, *self.run_frames(window, lambda: not screen.mark.tween.running))

    def test_a_wrong_code_shakes_260_ms(self):
        window, screen = self.page("code")
        boxes = screen.code_boxes
        home = boxes.pos()
        boxes.wrong()
        self.check("Code shake", 260, *self.run_frames(window, lambda: not boxes.shake.tween.running))
        self.assertEqual(boxes.pos(), home)
        self.assertEqual(boxes.code(), "")

    def test_to_home_120_plus_180_ms(self):
        window = self.window(linked=False)
        from sharever_connect.window import WARM_APP_MS
        self.wait(WARM_APP_MS + 200)   # the player reads Welcome; Home is laid out ahead meanwhile
        self.assertTrue(window.app_warmed)
        window.signed_in()
        self.check("To Home", 120 + 180, *self.run_frames(window, lambda: window.signin is None))
        self.assertEqual(self.toasts, ["You’re in. This PC remembers you."])


if __name__ == "__main__":
    unittest.main()
