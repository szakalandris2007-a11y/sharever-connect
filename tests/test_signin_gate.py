"""Sign-in step 3: Connect looks at this PC's key first. A linked PC goes straight to Home (the sign-in screens
are never built, so Welcome can't flash); a PC without a key gets the sign-in screens under the top bar; a PC
that loses its key later comes back to Sign in with the reason (B6 removed, B7 90 days), but never while a
world runs here. Signing in ends with a 120 ms fade out, a 180 ms fade in of the sidebar and Home, and one
toast. Fakes only: no sign-in service, no pairing call."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from sharever_connect.device_protocol import Reply
from tests.test_device import ID, OLD, SCOPES, TIME, Fixture, stamp
from tests.signin_fakes import FakeService


class GateWindow:
    """A MainWindow with the sign-in gate, a real device session on fakes, and a fake sign-in service."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from sharever_connect.components import apply_theme
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def window(self, linked):
        from sharever_connect.device_store import Credential
        from sharever_connect.local import Diagnostics, PreferencesStore
        from sharever_connect.window import MainWindow
        folder = Path(self.enterContext(TemporaryDirectory()))
        log = Diagnostics(folder / "events.jsonl")
        self.addCleanup(log.close)
        self.fixture = Fixture()
        if linked:
            self.fixture.credential = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.5.0")
        self.session = self.fixture.session("0.5.0")
        self.auth = FakeService()
        window = MainWindow(PreferencesStore(folder / "preferences.json"), log, device_session=self.session,
                            signin_auth=self.auth)
        self.addCleanup(window.tray.hide)
        self.addCleanup(window.hide)
        self.addCleanup(lambda: window.signin is not None and window.signin.flow.close())
        self.toasts = []
        window.toast = lambda title, *args, **kwargs: self.toasts.append(title)
        window.resize(1360, 900)
        self.session.start()   # as __main__: the key is read and the gate decided before the window shows
        window.check_signin()
        window.show()
        window.activateWindow()
        self.app.processEvents()
        self.wait(20)
        return window

    def wait(self, ms):
        from PySide6.QtTest import QTest
        QTest.qWait(ms)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SignInGateTests(GateWindow, unittest.TestCase):
    def test_a_linked_pc_goes_straight_to_home_and_sign_in_is_never_built(self):
        from sharever_connect.views.signin import SignInScreen
        window = self.window(linked=True)
        self.assertTrue(self.session.has_key)
        self.assertIsNone(window.signin)
        self.assertIs(window.shell.currentWidget(), window.main_area)
        self.assertEqual(window.stack.currentIndex(), 0)
        self.assertEqual(window.findChildren(SignInScreen), [])
        self.assertTrue(window.search_field.isVisible() and window.bell.isVisible())
        self.assertEqual(self.auth.calls, [], "a linked PC never asks the sign-in service")

    def test_a_key_that_opens_a_moment_later_never_brings_the_sign_in_screens(self):
        with mock.patch.object(Fixture, "fail_reads", 2):
            window = self.window(linked=True)
            self.assertIsNone(window.signin)
            self.fixture.advance(3)
        self.app.processEvents()
        self.assertTrue(self.session.has_key)
        self.assertIsNone(window.signin)

    def test_a_key_that_stays_shut_brings_them_with_the_reason(self):
        from sharever_connect.signin_flow import BANNERS
        with mock.patch.object(Fixture, "fail_reads", 9):
            window = self.window(linked=True)
            self.fixture.advance(5)
        self.app.processEvents()
        self.assertEqual((window.signin.flow.screen, window.signin.flow.banner), ("existing", BANNERS["unreadable"]))
        self.assertTrue(window.signin.neither.text().startswith("Neither of these? Restart this PC first."))

    def test_sign_in_pressed_with_a_key_asks_sharever_app_and_keeps_it(self):
        window = self.window(linked=True)
        saved, sent = self.fixture.credential, len(self.fixture.requests)
        self.fixture.requests[-1][3](Reply())   # the first look got no answer
        self.assertTrue(window.request_signin())
        self.fixture.advance(0)
        self.assertEqual(self.fixture.credential, saved)
        self.assertTrue(self.session.has_key)
        self.assertEqual((len(self.fixture.requests), self.fixture.requests[-1][0]), (sent + 1, "heartbeat"))
        self.assertIsNone(window.signin)
        self.assertEqual(self.toasts, ["Checking your sign-in"])

    def test_a_pc_without_a_key_shows_welcome_under_the_top_bar(self):
        window = self.window(linked=False)
        self.assertIsNotNone(window.signin)
        self.assertIs(window.shell.currentWidget(), window.signin)
        self.assertEqual(window.signin.flow.screen, "welcome")
        self.assertIsNone(window.signin.flow.banner)
        self.assertTrue(window.top_bar.isVisible() and window.logo.isVisible())
        for widget in (window.search_field, window.bell, window.more_button, window.sidebar):
            self.assertFalse(widget.isVisible())
        self.assertTrue(window.signin.isAncestorOf(window.focusWidget()), "the keyboard starts on the form")

    def test_the_name_field_is_ready_and_buttons_take_no_focus(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        self.assertIs(window.focusWidget(), screen.name)
        for control in (screen.start, screen.existing):   # mouse first (the owner, build11)
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        QTest.mouseClick(screen.existing, Qt.MouseButton.LeftButton)
        self.wait(400)   # the form's fade
        self.assertEqual(screen.flow.screen, "existing")
        QTest.keyClick(window.focusWidget(), Qt.Key.Key_Escape)
        self.assertEqual(screen.flow.screen, "welcome")
        self.assertEqual([call[0] for call in self.auth.calls], ["reach"], "nothing is sent before Start")

    def removed(self, window, detail):
        self.session._require_reconnect(detail)
        self.app.processEvents()
        self.assertIsNotNone(window.signin)
        return window.signin.flow

    def test_b6_removed_from_the_account_comes_back_to_sign_in_with_its_banner(self):
        from sharever_connect.device_session import REVOKED
        from sharever_connect.signin_flow import BANNERS
        window = self.window(linked=True)
        self.assertIsNone(window.signin)
        flow = self.removed(window, REVOKED)
        self.assertEqual(flow.screen, "existing")
        self.assertEqual(flow.banner, BANNERS["removed"])

    def test_b7_ninety_days_offline_comes_back_to_sign_in_with_its_banner(self):
        from sharever_connect.signin_flow import BANNERS
        window = self.window(linked=True)
        flow = self.removed(window, "This PC's link ran out after 90 days.")
        self.assertEqual(flow.screen, "existing")
        self.assertEqual(flow.banner, BANNERS["expired"])

    def test_a_running_world_keeps_its_controls_until_it_has_stopped(self):
        from sharever_connect.device_session import REVOKED

        class Hosting:
            running = True

            def active(self):
                return self.running

        window = self.window(linked=True)
        window.hosting = hosting = Hosting()
        self.session._require_reconnect(REVOKED)
        self.app.processEvents()
        self.assertIsNone(window.signin)
        self.assertIs(window.shell.currentWidget(), window.main_area)
        hosting.running = None   # unknown is not idle either
        window.consider_signin()
        self.assertIsNone(window.signin)
        hosting.running = False
        window.consider_signin()
        self.assertIsNotNone(window.signin)

    def test_need_help_opens_help_without_the_sidebar_and_back_returns(self):
        from sharever_connect.views.common import HELP
        window = self.window(linked=False)
        window.signin.help.click()
        self.app.processEvents()
        self.assertIs(window.shell.currentWidget(), window.main_area)
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.assertFalse(window.sidebar.isVisible())
        self.assertTrue(window.help_back.isVisible())
        self.assertEqual(window.help_back.accessibleName(), "Back to sign in")
        self.assertFalse(window.help_back.hasFocus(), "no keyboard highlight on Back")
        window.help_back.click()
        self.app.processEvents()
        self.assertIs(window.shell.currentWidget(), window.signin)
        self.assertFalse(window.help_back.isVisible())

    def test_signed_in_fades_out_120_ms_then_home_in_180_ms_then_one_toast(self):
        from PySide6.QtCore import QElapsedTimer
        from sharever_connect.window import SIGNED_IN_MS
        self.assertEqual(SIGNED_IN_MS, (120, 180))
        window = self.window(linked=False)
        screen = window.signin
        clock = QElapsedTimer()
        clock.start()
        switched = []
        window.shell.currentChanged.connect(lambda *_: switched.append(clock.elapsed()))
        window.signed_in()
        window.signed_in()   # a second call (double finish) changes nothing
        self.wait(60)
        self.assertIs(window.shell.currentWidget(), screen, "still fading out")
        self.assertGreater(window.signin_cover.level, 0.0)
        self.wait(520)
        self.assertEqual(len(switched), 1)
        self.assertGreaterEqual(switched[0], 110)
        self.assertLess(switched[0], 240)
        self.assertIs(window.shell.currentWidget(), window.main_area)
        self.assertEqual(window.stack.currentIndex(), 0)
        self.assertIsNone(window.signin)
        self.assertTrue(window.sidebar.isVisible() and window.search_field.isVisible())
        self.assertEqual(self.toasts, ["You’re in. This PC remembers you."])

    def test_reduced_motion_switches_at_once(self):
        window = self.window(linked=False)
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", False)
        window.signed_in()
        self.app.processEvents()
        self.assertIs(window.shell.currentWidget(), window.main_area)
        self.assertEqual(self.toasts, ["You’re in. This PC remembers you."])


if __name__ == "__main__":
    unittest.main()
