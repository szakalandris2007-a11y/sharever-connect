"""Sign-in step 6: Reset your password (B1, B2), round 1's link flow. The answer is the same whether or not the
address has an account; the new password is chosen on the page the link opens. Fakes only."""

import os
import unittest

from sharever_connect import signin_flow
from sharever_connect.account_auth import AuthError
from sharever_connect.signin_flow import RESET, RESET_SENT, SIGN_IN
from tests import test_signin_create as create
from tests.test_signin_flow import EMAIL
from tests.test_signin_gate import GateWindow


class ResetAuthMixin:
    def setUp(self, **kwargs):
        super().setUp(**kwargs)
        self.resets = []
        self.reset_error = None

        def request_reset(email, redirect_to=None):
            self.auth.calls.append("reset")
            self.resets.append(email)
            if self.reset_error:
                raise self.reset_error

        self.auth.request_reset = request_reset


class ResetFlowTests(ResetAuthMixin, create.CreateFlowTests):
    locals().update({n: None for n in dir(create.CreateFlowTests) if n.startswith("test_")})

    def test_forgot_password_stays_in_the_app(self):
        self.flow.open_sign_in()
        self.assertTrue(self.flow.forgot_password())
        self.assertEqual(self.flow.screen, RESET)
        self.assertEqual(self.opened, [], "no website")
        self.flow.back()
        self.assertEqual(self.flow.screen, SIGN_IN)

    def test_send_reset_link_then_the_same_answer_for_any_address(self):
        self.flow.forgot_password()
        self.assertTrue(self.flow.submit_reset(f"  {EMAIL} "))
        self.assertFalse(self.flow.submit_reset(EMAIL), "a double press sends one request")
        self.run.finish_all()
        self.assertEqual(self.resets, [EMAIL])
        self.assertEqual(self.flow.screen, RESET_SENT)
        self.assertEqual(self.flow.reset_line, "")
        self.assertNotIn("sign_in", self.auth.calls)

    def test_a_bad_address_is_the_apps_own_check(self):
        self.flow.forgot_password()
        self.assertFalse(self.flow.submit_reset("not an address"))
        self.assertEqual((self.flow.reset_error.code, self.flow.reset_error.field), ("", "email"))
        self.assertEqual(self.resets, [])

    def test_errors_from_the_service_keep_the_form(self):
        rows = {"email_rate_limited": "SV-AUTH-004", "rate_limited": "SV-AUTH-003", "network": "SV-AUTH-030",
                "server_error": "SV-AUTH-031", "unknown": "SV-AUTH-033"}
        for kind, code in rows.items():
            with self.subTest(kind=kind):
                self.setUp()
                self.flow.forgot_password()
                self.reset_error = AuthError(kind, 400, "op12abcd")
                self.flow.submit_reset(EMAIL)
                self.run.finish_all()
                self.assertEqual((self.flow.screen, self.flow.reset_error.code), (RESET, code))
                self.assertFalse(self.flow.busy)

    def test_send_it_again_waits_a_minute(self):
        self.flow.forgot_password()
        self.flow.submit_reset(EMAIL)
        self.run.finish_all()
        self.assertEqual(self.flow.seconds_to_resend(), 60)
        self.assertFalse(self.flow.resend_reset())
        self.clock.advance(60)
        self.assertTrue(self.flow.resend_reset())
        self.run.finish_all()
        self.assertEqual(self.resets, [EMAIL, EMAIL])
        self.assertEqual(self.flow.reset_line, "A new link is on its way.")
        self.clock.advance(60)
        self.reset_error = AuthError("email_rate_limited", 429, "op")
        self.flow.resend_reset()
        self.run.finish_all()
        self.assertEqual((self.flow.screen, self.flow.reset_error.code), (RESET_SENT, "SV-AUTH-004"))

    def test_back_to_sign_in_keeps_the_address(self):
        self.flow.forgot_password()
        self.flow.submit_reset(EMAIL)
        self.run.finish_all()
        self.flow.open_sign_in()
        self.assertEqual((self.flow.screen, self.flow.email), (SIGN_IN, EMAIL))
        self.clock.advance(120)
        self.assertEqual(self.flow._timers, [], "nothing keeps ticking")


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class ResetScreenTests(GateWindow, unittest.TestCase):
    def setUp(self):
        self.window = self.window(linked=False)
        self.wait(150)
        self.screen = self.window.signin
        self.resets = []
        self.screen.flow.auth.request_reset = lambda email, redirect_to=None: self.resets.append(email)

    def test_from_sign_in_to_the_reset_link_and_enter_sends_it(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        screen = self.screen
        screen.flow.open_sign_in()
        self.wait(350)
        QTest.keyClicks(screen.email, EMAIL)
        QTest.keyClick(screen.email, Qt.Key.Key_Tab)
        self.assertIs(self.window.focusWidget(), screen.password, "Tab skips the link (mouse first, the owner)")
        self.assertEqual(screen.forgot.focusPolicy(), Qt.FocusPolicy.NoFocus)
        QTest.mouseClick(screen.forgot, Qt.MouseButton.LeftButton)
        self.wait(350)
        self.assertEqual(screen.flow.screen, RESET)
        self.assertIs(self.window.focusWidget(), screen.r_email)
        self.assertEqual(screen.r_email.text(), EMAIL, "the address typed on Sign in comes along")
        self.assertEqual(screen.r_email.accessibleName(), "E-mail")
        QTest.keyClick(screen.r_email, Qt.Key.Key_Return)
        self.wait(450)
        self.assertEqual(self.resets, [EMAIL])
        self.assertEqual(screen.flow.screen, RESET_SENT)
        self.assertFalse(screen.reset_sent_back.hasFocus())
        self.assertEqual(screen.reset_resend.text(), "Send it again in 1:00")
        self.assertFalse(screen.reset_resend.isEnabled())
        QTest.mouseClick(screen.reset_sent_back, Qt.MouseButton.LeftButton)
        self.wait(350)
        self.assertEqual(screen.flow.screen, SIGN_IN)

    def test_a_bad_address_shows_under_the_field_without_a_code(self):
        screen = self.screen
        screen.flow.forgot_password()
        self.wait(350)
        screen.r_email.setText("nope")
        screen.submit_reset()
        self.wait(250)
        self.assertTrue(screen.r_email.property("invalid"))
        self.assertEqual(screen.reset_error.words.text(), "That doesn't look like an e-mail address.")
        self.assertEqual(self.resets, [])


if __name__ == "__main__":
    unittest.main()
