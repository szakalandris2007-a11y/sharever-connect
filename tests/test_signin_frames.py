"""Sign-in motion at 1360 x 900, every frame within the frame budget, each motion as long as the plan says:
form fade-through 70 + 150 ms, a wrong password's shake 260 ms, a setup tick 160 ms (each row shows at least
400 ms), and the way to Home 120 + 180 ms. Set SHAREVER_FRAME_TABLE to a file path to keep the measured table."""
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

    def sign_in_page(self):
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.open_sign_in()
        self.run_frames(window, lambda: screen.cover is None and screen.fade is None)
        return window, screen

    def test_form_fade_through_70_plus_150_ms(self):
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.open_sign_in.click()
        self.check("Form fade-through", 70 + 150,
                   *self.run_frames(window, lambda: screen.cover is None and screen.fade is None))
        self.assertEqual(screen.flow.screen, "sign_in")

    def test_wrong_password_shake_260_ms(self):
        from sharever_connect.signin_errors import error_for
        window, screen = self.sign_in_page()
        screen.flow.error = error_for("invalid_credentials", "sign_in", "ab12cd34")
        home = screen.password.pos()
        moved = []
        screen.shake_password.tween.changed.connect(lambda *_: moved.append(screen.password.x() - home.x()))
        screen.shake_password.start()
        self.check("Shake", 260, *self.run_frames(window, lambda: not screen.shake_password.tween.running))
        self.assertEqual(screen.password.pos(), home, "back in place")
        self.assertTrue(4 <= max(moved) <= 6 and -6 <= min(moved) <= -4, moved)   # 6 px swings, as sampled

    def test_setup_tick_160_ms_and_each_row_at_least_400_ms(self):
        from sharever_connect import signin_flow
        self.assertEqual(signin_flow.ROW_AT_LEAST, 0.4)
        window = self.window(linked=False)
        screen = window.signin
        screen.flow.screen, screen.flow.rows = signin_flow.SETTING_UP, 0
        screen.refresh(animate=False)
        self.app.processEvents()
        mark = screen.rows.marks[0]
        mark.set_state("done", animate=True)
        self.check("Setup tick", 160, *self.run_frames(window, lambda: not mark.tween.running))

    def test_create_account_fades_through_70_plus_150_ms(self):
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.create.click()
        self.check("Create account fade-through", 70 + 150,
                   *self.run_frames(window, lambda: screen.cover is None and screen.fade is None))
        self.assertEqual(screen.flow.screen, "create")

    def test_check_your_email_fades_through_70_plus_150_ms(self):
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.create_account()
        self.run_frames(window, lambda: screen.cover is None and screen.fade is None)
        screen.flow._wait_for_link("player@example.test", "correct horse battery")
        self.check("Check your e-mail fade-through", 70 + 150,
                   *self.run_frames(window, lambda: screen.cover is None and screen.fade is None))
        screen.flow.close()

    def test_reset_your_password_fades_through_70_plus_150_ms(self):
        window, screen = self.sign_in_page()
        screen.forgot.click()
        self.check("Reset fade-through", 70 + 150,
                   *self.run_frames(window, lambda: screen.cover is None and screen.fade is None))
        self.assertEqual(screen.flow.screen, "reset")

    def test_a_wrong_code_shakes_260_ms(self):
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.code_entry = True
        screen.flow._wait_for_link("player@example.test", None)
        self.run_frames(window, lambda: screen.cover is None and screen.fade is None)
        boxes = screen.code_boxes
        home = boxes.pos()
        boxes.wrong()
        self.check("Code shake", 260, *self.run_frames(window, lambda: not boxes.shake.tween.running))
        self.assertEqual(boxes.pos(), home)
        self.assertEqual(boxes.code(), "")
        screen.flow.close()

    def test_a_username_error_opens_in_200_ms(self):
        from sharever_connect.signin_errors import SignInError, WORDS
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        flow = screen.flow
        flow.screen = "username"
        flow.suggested = "player"
        flow.on_change()
        self.run_frames(window, lambda: screen.cover is None and screen.fade is None)
        text, action, field = WORDS["SV-AUTH-040"]
        flow.username_error = SignInError("SV-AUTH-040", text, action, "", field)
        flow.on_change()
        self.check("Error line opens", 200,
                   *self.run_frames(window, lambda: not screen.username_error.tween.running))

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
