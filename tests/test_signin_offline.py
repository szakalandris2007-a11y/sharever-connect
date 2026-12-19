"""Sign-in step 8 (the parts that don't need the error registry): no spinner turns longer than 15 seconds; when
Sharever can't be reached, every screen looks again every 10 seconds and its "can't reach" line goes once
Sharever answers (nothing is sent again by itself); Need help? opens Help at the code on screen. Fakes only."""
import os
import unittest

from sharever_connect import signin_flow
from sharever_connect.account_auth import TIMEOUT, AuthError
from sharever_connect.signin_flow import CREATE, RESET, SIGN_IN, WELCOME
from tests import test_signin_create as create
from tests.test_signin_flow import EMAIL, PASSWORD
from tests.test_signin_gate import GateWindow


class OfflineFlowTests(create.CreateFlowTests):
    locals().update({n: None for n in dir(create.CreateFlowTests) if n.startswith("test_")})

    def test_every_request_and_every_spinner_ends_within_fifteen_seconds(self):
        self.assertEqual(TIMEOUT, 15)
        self.assertEqual(signin_flow.WAIT_AT_MOST, 15)
        self.flow.open_sign_in()
        self.flow.submit(EMAIL, PASSWORD)
        self.assertTrue(self.flow.busy)
        self.clock.advance(14.9)
        self.assertTrue(self.flow.busy)
        self.clock.advance(0.1)
        self.assertFalse(self.flow.busy, "no spinner past 15 s")
        self.assertEqual(self.flow.error.code, "SV-AUTH-030")
        self.run.finish_all()   # the late answer is dropped: this PC is not linked behind the player's back
        self.assertEqual(self.flow.screen, SIGN_IN)
        self.assertEqual(self.flow.error.code, "SV-AUTH-030")

    def test_a_lost_connection_looks_again_every_ten_seconds_on_any_screen(self):
        self.flow.create_account()
        self.auth.sign_up_error = AuthError("network", None, "op")
        self.flow.submit_create("Andriska", EMAIL, PASSWORD)
        self.run.finish_all()
        self.assertEqual((self.flow.screen, self.flow.create_error.code), (CREATE, "SV-AUTH-030"))
        self.assertFalse(self.flow.reachable)
        self.assertEqual(self.flow.seconds_to_retry(), 10)
        self.auth.settings_error = AuthError("network", None, "op")
        self.clock.advance(10)
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("settings"), 1)
        self.assertEqual(self.flow.create_error.code, "SV-AUTH-030", "still away")
        self.auth.settings_error = None
        self.clock.advance(10)
        self.run.finish_all()
        self.assertTrue(self.flow.reachable)
        self.assertIsNone(self.flow.create_error, "the line goes once Sharever answers")
        self.assertEqual(self.auth.calls.count("sign_up"), 1, "nothing is sent again by itself")
        self.assertEqual((self.flow.display_name, self.flow.email), ("Andriska", EMAIL), "what was typed stays")

    def test_other_errors_stay_when_the_connection_comes_back(self):
        self.flow.open_sign_in()
        self.auth.sign_in_error = AuthError("invalid_credentials", 400, "op")
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.flow._lost_connection()
        self.clock.advance(10)
        self.run.finish_all()
        self.assertEqual(self.flow.error.code, "SV-AUTH-001")

    def test_need_help_knows_the_code_on_screen(self):
        self.assertEqual(self.flow.current_code(), "")
        self.flow.reachable = False
        self.assertEqual((self.flow.screen, self.flow.current_code()), (WELCOME, "SV-AUTH-030"))
        self.flow.forgot_password()
        self.flow.submit_reset("nope")
        self.assertEqual(self.flow.screen, RESET)
        self.assertEqual(self.flow.current_code(), "", "Connect's own check has no code")
        self.reset_error = AuthError("email_rate_limited", 429, "op")
        self.auth.request_reset = lambda email, redirect_to=None: (_ for _ in ()).throw(self.reset_error)
        self.flow.submit_reset(EMAIL)
        self.run.finish_all()
        self.assertEqual(self.flow.current_code(), "SV-AUTH-004")


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class NeedHelpTests(GateWindow, unittest.TestCase):
    def test_need_help_opens_help_searching_the_code_on_screen(self):
        from sharever_connect.signin_errors import error_for
        from sharever_connect.views.common import HELP
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.open_sign_in()
        screen.flow.error = error_for("invalid_credentials", "sign_in", "")
        screen.refresh(animate=False)
        screen.help.click()
        self.wait(200)
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.assertEqual(window.views[HELP].search.text(), "SV-AUTH-001")
        window.help_back.click()
        self.wait(100)
        self.assertIs(window.shell.currentWidget(), screen)

    def test_offline_welcome_tells_when_it_looks_again(self):
        from sharever_connect.account_auth import AuthError as Error
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.auth.settings_error = Error("network", None, "op")
        screen.flow.check()
        # The check runs on a worker thread: wait for its answer (a slow CI runner took over 200 ms), not a guess.
        import time
        deadline = time.monotonic() + 5
        while screen.flow.reachable is not False and time.monotonic() < deadline:
            self.wait(10)
        self.wait(20)
        self.assertIs(screen.flow.reachable, False)
        self.assertTrue(screen.offline.isVisible())
        self.assertFalse(screen.welcome_buttons.isVisible())


if __name__ == "__main__":
    unittest.main()
