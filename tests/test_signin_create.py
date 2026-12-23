"""Sign-in step 5: Create account, Check your e-mail (A1, and A2 after 15 minutes), the six-box code behind its
flag (off in round 1), and Choose your username (A7, A8). Fakes only: no sign-in service, no sharever.app call."""

import os
import unittest

from sharever_connect import signin_flow
from sharever_connect.account_auth import AccountSession, AuthError
from sharever_connect.signin_flow import (CHECK_EMAIL, CHECK_STOPPED, CREATE, SETTING_UP, SIGN_IN, USERNAME,
                                          WELCOME, SignInFlow)
from sharever_connect.social import SocialError
from tests import test_signin_flow as signin_tests
from tests.test_signin_flow import EMAIL, PASSWORD, FakeAuth
from tests.test_signin_gate import GateWindow

NAME = "Mazsolka Test"


class CreateAuth(FakeAuth):
    def __init__(self):
        super().__init__()
        self.sign_up_error = None
        self.sign_up_session = False     # True: the service signs in at once (no e-mail check)
        self.confirmed = False
        self.resend_error = None
        self.verify_error = None

    def sign_up(self, email, password, redirect_to=None):
        self.calls.append("sign_up")
        if self.sign_up_error:
            raise self.sign_up_error
        return AccountSession("access", "refresh", "user", 3600) if self.sign_up_session else None

    def sign_in(self, email, password):
        if self.sign_in_error is None and not self.confirmed and "sign_up" in self.calls:
            self.calls.append("sign_in")
            raise AuthError("email_not_confirmed", 400, "op")
        return super().sign_in(email, password)

    def resend_confirmation(self, email):
        self.calls.append("resend")
        if self.resend_error:
            raise self.resend_error

    def verify_signup_code(self, email, code):
        self.calls.append(("verify", code))
        if self.verify_error:
            raise self.verify_error
        return AccountSession("access", "refresh", "user", 3600)


class FakeAccount:
    def __init__(self, handle=None, display_name="Player"):
        self.handle, self.display_name = handle, display_name
        self.profile_error = None
        self.set_error = None
        self.sets = []

    def profile(self):
        if self.profile_error:
            raise self.profile_error
        return {"displayName": self.display_name, "handle": self.handle}

    def set_profile(self, handle=None, display_name=None):
        if self.set_error:
            raise self.set_error
        self.sets.append({"handle": handle, "displayName": display_name})
        if handle:
            self.handle = handle


class CreateFlowTests(signin_tests.FlowTests):
    """FlowTests' fixture with a service that can create accounts and a profile for the username."""
    locals().update({n: None for n in dir(signin_tests.FlowTests) if n.startswith("test_")})

    def setUp(self, code_entry=False, handle=None):
        super().setUp()
        self.auth = CreateAuth()
        self.account = FakeAccount(handle)
        self.flow = SignInFlow(self.auth, self.device, self.run, self.clock.after, now=lambda: self.clock.tick,
                               open_url=lambda url: self.opened.append(url) or True, account=self.account,
                               code_entry=code_entry)
        self.done = []
        self.flow.on_done = lambda: self.done.append(True)

    def link(self):
        """Setting up this PC to its end (the pairing fakes answer)."""
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.run.finish_all()
        self.started()
        self.run.finish_all()
        self.redeemed()
        self.clock.advance(2)
        self.run.finish_all()

    # Create account -------------------------------------------------------------------------------
    def test_create_account_is_in_the_app_now(self):
        self.assertTrue(self.flow.create_account())
        self.assertEqual(self.flow.screen, CREATE)
        self.assertEqual(self.opened, [], "no website")
        self.flow.back()
        self.assertEqual(self.flow.screen, WELCOME)
        self.flow.create_account()
        self.flow.open_terms()
        self.flow.open_privacy()
        self.assertEqual(self.opened, ["https://sharever.app/terms", "https://sharever.app/privacy"])

    def test_the_apps_own_checks_show_no_code_and_send_nothing(self):
        self.flow.create_account()
        for name, email, password, field in (("", EMAIL, PASSWORD, "name"), ("x" * 41, EMAIL, PASSWORD, "name"),
                                             (NAME, "not an address", PASSWORD, "email"),
                                             (NAME, EMAIL, "short", "password")):
            with self.subTest(field=field):
                self.assertFalse(self.flow.submit_create(name, email, password))
                self.assertEqual(self.flow.create_error.field, field)
                self.assertEqual(self.flow.create_error.code, "")
                self.assertNotIn("SV", self.flow.create_error.line())
        self.assertNotIn("sign_up", self.auth.calls)

    def test_service_errors_reach_the_form_with_their_codes(self):
        rows = {"user_exists": ("SV-AUTH-008", "email"), "signup_disabled": ("SV-AUTH-009", ""),
                "weak_password": ("SV-AUTH-005", "password"), "leaked_password": ("SV-AUTH-006", "password"),
                "invalid_email": ("SV-AUTH-007", "email"), "email_rate_limited": ("SV-AUTH-004", ""),
                "network": ("SV-AUTH-030", ""), "server_error": ("SV-AUTH-031", ""), "unknown": ("SV-AUTH-033", "")}
        for kind, (code, field) in rows.items():
            with self.subTest(kind=kind):
                self.setUp()
                self.flow.create_account()
                self.auth.sign_up_error = AuthError(kind, 400, "op12abcd")
                self.assertTrue(self.flow.submit_create(NAME, EMAIL, PASSWORD))
                self.run.finish_all()
                self.assertEqual(self.flow.screen, CREATE)
                self.assertEqual((self.flow.create_error.code, self.flow.create_error.field), (code, field))
                self.assertFalse(self.flow.busy)
        self.assertEqual(self.flow.create_error.op, "op12abcd", "an unexpected answer keeps its operation id")

    def test_a_double_press_sends_one_request(self):
        self.flow.create_account()
        self.assertTrue(self.flow.submit_create(NAME, EMAIL, PASSWORD))
        self.assertFalse(self.flow.submit_create(NAME, EMAIL, PASSWORD))
        self.flow.back()
        self.assertEqual(self.flow.screen, CREATE, "Back waits while sending")
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("sign_up"), 1)

    def test_without_an_email_check_it_links_this_pc_then_asks_for_a_username(self):
        self.auth.sign_up_session = True
        self.flow.create_account()
        self.flow.submit_create(NAME, EMAIL, PASSWORD)
        self.run.finish_all()
        self.link()
        self.assertEqual(self.flow.screen, USERNAME)
        self.assertEqual(self.flow.suggested, "mazsolka_test")
        self.assertEqual(self.done, [])
        self.flow.submit_username("mazsolka")
        self.run.finish_all()
        self.assertEqual(self.done, [True])
        self.assertEqual(self.account.sets, [{"handle": "mazsolka", "displayName": NAME}])

    # Check your e-mail ----------------------------------------------------------------------------
    def waiting(self):
        self.flow.create_account()
        self.flow.submit_create(NAME, EMAIL, PASSWORD)
        self.run.finish_all()
        self.assertEqual(self.flow.screen, CHECK_EMAIL)

    def test_it_waits_for_the_link_and_continues_by_itself(self):
        self.waiting()
        self.assertEqual(self.auth.calls.count("sign_in"), 0)
        self.clock.advance(signin_flow.CONFIRM_EVERY)
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("sign_in"), 1)
        self.assertEqual(self.flow.screen, CHECK_EMAIL, "not confirmed yet: it keeps waiting")
        self.assertEqual(self.flow.check_line, "", "the quiet look says nothing")
        self.auth.confirmed = True
        self.clock.advance(signin_flow.CONFIRM_EVERY)
        self.run.finish_all()
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.assertIsNone(self.flow._secret, "the password goes as soon as it has signed in")

    def test_it_looks_no_more_often_than_every_thirty_seconds(self):
        self.waiting()
        for _ in range(10):
            self.clock.advance(signin_flow.CONFIRM_EVERY)
            self.run.finish_all()
        self.assertEqual(self.auth.calls.count("sign_in"), 10)   # 10 in five minutes, under the service's limit

    def test_i_opened_the_link_looks_at_once(self):
        self.waiting()
        self.assertTrue(self.flow.check_link())
        self.assertFalse(self.flow.check_link(), "a double press: one look")
        self.run.finish_all()
        self.assertIn("Not confirmed yet", self.flow.check_line)
        self.auth.confirmed = True
        self.flow.check_link()
        self.run.finish_all()
        self.assertEqual(self.flow.screen, SETTING_UP)

    def test_send_it_again_counts_down_a_minute(self):
        self.waiting()
        self.assertEqual(self.flow.seconds_to_resend(), 60)
        self.clock.advance(18)
        self.assertEqual(self.flow.seconds_to_resend(), 42)
        self.assertFalse(self.flow.resend())
        self.clock.advance(42)
        self.assertTrue(self.flow.resend())
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("resend"), 1)
        self.assertEqual(self.flow.check_line, "A new link is on its way.")
        self.assertEqual(self.flow.seconds_to_resend(), 60)
        self.clock.advance(60)
        self.auth.resend_error = AuthError("email_rate_limited", 429, "op")
        self.flow.resend()
        self.run.finish_all()
        self.assertEqual(self.flow.check_note.code, "SV-AUTH-004")

    def test_use_another_email_keeps_the_name_and_address_but_not_the_password(self):
        self.waiting()
        self.flow.use_another_email()
        self.assertEqual(self.flow.screen, CREATE)
        self.assertEqual((self.flow.display_name, self.flow.email), (NAME, EMAIL))
        self.assertIsNone(self.flow._secret)
        self.clock.advance(signin_flow.CONFIRM_EVERY * 3)
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("sign_in"), 0, "nothing keeps waiting")

    def test_after_fifteen_minutes_it_stops_and_drops_the_password(self):
        self.waiting()
        self.clock.advance(signin_flow.CHECK_FOR - 1)
        self.run.finish_all()
        self.assertEqual(self.flow.screen, CHECK_EMAIL)
        self.clock.advance(1)
        self.run.finish_all()
        self.assertEqual(self.flow.screen, CHECK_STOPPED)
        self.assertIsNone(self.flow._secret)
        self.assertTrue(self.flow.resend(), "Send a new link")
        self.run.finish_all()
        self.assertIn("resend", self.auth.calls)
        self.flow.open_sign_in()
        self.assertEqual((self.flow.screen, self.flow.email), (SIGN_IN, EMAIL))

    def test_closing_while_waiting_drops_the_password(self):
        self.waiting()
        self.assertEqual(self.flow._secret, PASSWORD)
        self.flow.close()
        self.assertIsNone(self.flow._secret)
        self.clock.advance(signin_flow.CHECK_FOR)
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("sign_in"), 0)
        self.assertNotIn(PASSWORD, repr(vars(self.flow)))

    def test_an_unconfirmed_sign_in_goes_to_check_your_email_with_a_new_link(self):
        self.flow.open_sign_in()
        self.auth.sign_in_error = AuthError("email_not_confirmed", 400, "op")
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.assertEqual(self.flow.screen, CHECK_EMAIL)
        self.assertIn("resend", self.auth.calls)
        self.auth.sign_in_error = None
        self.flow.check_link()
        self.run.finish_all()
        self.assertEqual(self.flow.screen, SETTING_UP)

    # The six-box code (round 2, behind CODE_ENTRY) -----------------------------------------------
    def test_the_code_flag_is_off_in_round_one(self):
        self.assertFalse(signin_flow.CODE_ENTRY)
        self.waiting()
        self.assertFalse(self.flow.submit_code("123456"))
        self.assertEqual(self.flow._secret, PASSWORD)

    def test_with_the_flag_on_six_digits_sign_in_and_nothing_is_held(self):
        self.setUp(code_entry=True)
        self.waiting()
        self.assertIsNone(self.flow._secret, "the code is the proof: no password held")
        self.assertFalse(self.flow.submit_code("12345"))
        self.assertTrue(self.flow.submit_code("123456"))
        self.assertFalse(self.flow.submit_code("123456"), "one request")
        self.run.finish_all()
        self.assertIn(("verify", "123456"), self.auth.calls)
        self.assertEqual(self.flow.screen, SETTING_UP)

    def test_a_wrong_code_and_an_old_code(self):
        self.setUp(code_entry=True)
        self.waiting()
        self.auth.verify_error = AuthError("code_invalid", 403, "op")
        self.flow.submit_code("000000")
        self.run.finish_all()
        self.assertEqual(self.flow.code_error.code, "SV-AUTH-013")
        self.clock.advance(signin_flow.CODE_LIFETIME)
        self.flow.submit_code("000000")
        self.run.finish_all()
        self.assertEqual((self.flow.code_error.code, self.flow.code_error.action), ("SV-AUTH-014", "Send a new code"))

    # Choose your username -------------------------------------------------------------------------
    def username_screen(self, handle=None):
        self.setUp(handle=handle)
        self.flow.open_sign_in()
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.link()

    def test_an_account_with_a_username_goes_straight_home(self):
        self.username_screen(handle="player_one")
        self.assertEqual(self.done, [True])
        self.assertEqual(self.account.sets, [])

    def test_an_unreadable_profile_doesnt_hold_home_back(self):
        self.setUp()
        self.account.profile_error = SocialError("network")
        self.flow.open_sign_in()
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.link()
        self.assertEqual(self.done, [True])

    def test_the_username_rule_and_a_taken_name(self):
        self.username_screen()
        self.assertEqual(self.flow.screen, USERNAME)
        self.assertEqual(self.flow.suggested, "player")
        for bad in ("ab", "x" * 21, "has space", "dash-name", "ékezet"):
            with self.subTest(bad=bad):
                self.assertFalse(self.flow.submit_username(bad))
                self.assertEqual(self.flow.username_error.code, "SV-AUTH-041")
        self.account.set_error = SocialError("conflict", 409)
        self.assertTrue(self.flow.submit_username("Taken_Name"))   # sent lowercase
        self.run.finish_all()
        self.assertEqual(self.flow.username_error.code, "SV-AUTH-040")
        self.assertEqual(self.done, [])
        self.flow.username_edited()
        self.assertIsNone(self.flow.username_error, "typing again clears it")
        self.account.set_error = None
        self.flow.submit_username("free_name")
        self.run.finish_all()
        self.assertEqual(self.account.sets, [{"handle": "free_name", "displayName": None}])
        self.assertEqual(self.done, [True])

    def test_username_suggestions(self):
        suggest = SignInFlow.suggest
        self.assertEqual(suggest("Mazsola"), "mazsola")
        self.assertEqual(suggest("Kovács Ábel"), "kovacs_abel")
        self.assertEqual(suggest("A.B-C d"), "a_b_c_d")
        self.assertEqual(suggest("!!"), "")
        self.assertEqual(suggest("x" * 30), "x" * 20)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class CreateScreenTests(GateWindow, unittest.TestCase):
    """The screens drawn from the flow: keyboard-only, screen-reader names, error rows, the code boxes."""

    def setUp(self):
        self.gate = self
        self.window = self.window(linked=False)
        self.wait(150)
        self.screen = self.window.signin
        self.auth = CreateAuth()
        self.screen.flow.auth = self.auth

    def to_create(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.assertIs(self.window.focusWidget(), self.screen, "the screen keeps the keys, no button is lit")
        QTest.keyClick(self.screen, Qt.Key.Key_Return)   # Enter: the screen's main button (Create account)
        self.gate.wait(350)
        self.assertEqual(self.screen.flow.screen, CREATE)

    def test_fields_take_tab_and_enter_creates_the_account(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.to_create()
        screen = self.screen
        self.assertIs(self.window.focusWidget(), screen.c_name, "the first empty field")
        QTest.keyClicks(screen.c_name, NAME)
        QTest.keyClick(screen.c_name, Qt.Key.Key_Tab)
        self.assertIs(self.window.focusWidget(), screen.c_email)
        QTest.keyClicks(screen.c_email, EMAIL)
        QTest.keyClick(screen.c_email, Qt.Key.Key_Tab)
        self.assertIs(self.window.focusWidget(), screen.c_password)
        QTest.keyClicks(screen.c_password, PASSWORD)
        # Mouse first (the owner, build11): Tab never lands on a button or link, and Enter in a field submits.
        for control in (screen.create_button, screen.create_google, screen.legal):
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        QTest.keyClick(screen.c_password, Qt.Key.Key_Return)
        self.assertEqual(screen.create_button.text(), "Creating your account…")
        self.assertFalse(screen.create_button.isEnabled())
        self.gate.wait(150)
        self.assertEqual(self.auth.calls.count("sign_up"), 1)
        self.gate.wait(350)
        self.assertEqual(screen.flow.screen, CHECK_EMAIL)
        self.assertFalse(screen.opened_link.hasFocus(), "no keyboard highlight on a link")
        self.assertIn(EMAIL, screen.check_words.accessibleName())
        self.assertEqual(screen.c_password.text(), "", "the password field empties when the form is left")
        self.assertTrue(screen.code_part.isHidden(), "round 1: no code boxes")
        self.assertEqual(screen.resend_link.text(), "Send it again in 1:00")
        self.assertFalse(screen.resend_link.isEnabled())
        QTest.keyClick(screen, Qt.Key.Key_Escape)
        self.gate.wait(350)
        self.assertEqual((screen.flow.screen, screen.c_name.text(), screen.c_email.text()), (CREATE, NAME, EMAIL))

    def test_a_field_shows_its_problem_when_left_not_while_typing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.to_create()
        screen = self.screen
        QTest.keyClicks(screen.c_name, NAME)
        QTest.keyClick(screen.c_name, Qt.Key.Key_Tab)
        QTest.keyClicks(screen.c_email, "not-an-address")
        self.assertIsNone(screen.flow.create_error, "nothing while typing")
        QTest.keyClick(screen.c_email, Qt.Key.Key_Tab)
        self.gate.wait(250)
        self.assertEqual(screen.flow.create_error.field, "email")
        self.assertTrue(screen.c_email.property("invalid"))
        self.assertEqual(screen.c_email_error.words.text(), "That doesn't look like an e-mail address.")
        self.assertTrue(screen.c_email_error.isVisible())
        QTest.keyClicks(screen.c_email, "x")
        self.assertIsNone(screen.flow.create_error, "typing again clears it")

    def test_a_taken_email_shows_under_its_field_with_its_code(self):
        self.to_create()
        screen = self.screen
        self.auth.sign_up_error = AuthError("user_exists", 422, "op")
        screen.c_name.setText(NAME)
        screen.c_email.setText(EMAIL)
        screen.c_password.setText(PASSWORD)
        screen.submit_create()
        self.gate.wait(150)
        self.assertEqual(screen.flow.create_error.code, "SV-AUTH-008")
        self.gate.wait(250)
        self.assertIn("SV‑AUTH‑008", screen.c_email_error.words.text())
        self.assertIs(self.window.focusWidget(), screen.c_email)
        self.assertEqual(screen.c_password.text(), PASSWORD, "an error keeps what was typed on the form")
        self.assertTrue(screen.c_taken.isVisible(), "the ways in to the account that exists")
        screen.c_taken_forgot.click()
        self.assertEqual((screen.flow.screen, screen.flow.email), ("reset", EMAIL))

    def test_the_ways_in_show_only_for_a_taken_email(self):
        self.to_create()
        screen = self.screen
        self.assertFalse(screen.c_taken.isVisible())
        self.auth.sign_up_error = AuthError("user_exists", 422, "op")
        screen.c_name.setText(NAME)
        screen.c_email.setText(EMAIL)
        screen.c_password.setText(PASSWORD)
        screen.submit_create()
        self.gate.wait(150)
        self.assertTrue(screen.c_taken.isVisible())
        screen.c_email.setFocus()
        from PySide6.QtTest import QTest
        QTest.keyClicks(screen.c_email, "x")
        self.assertFalse(screen.c_taken.isVisible(), "typing again clears it")

    def test_screen_reader_names(self):
        self.to_create()
        screen = self.screen
        names = {widget.accessibleName() for widget in (screen.c_name, screen.c_email, screen.c_password,
                                                         screen.create_button, screen.legal)}
        self.assertEqual(names, {"Display name", "E-mail", "Password", "Create account",
                                 "By creating an account you agree to the Terms and the Privacy Policy. "
                                 "Already have an account? Sign in"})
        self.assertEqual([box.accessibleName() for box in screen.code_boxes.boxes],
                         [f"Digit {i} of 6" for i in range(1, 7)])
        self.assertEqual(screen.username.accessibleName(), "Username")

    def test_the_code_boxes_fill_on_paste_and_send_the_sixth_digit(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtTest import QTest
        flow = self.screen.flow
        flow.code_entry = True
        flow.email = EMAIL
        flow._wait_for_link(EMAIL, None)
        self.gate.wait(350)
        boxes = self.screen.code_boxes
        self.assertTrue(self.screen.code_part.isVisible())
        QTest.keyClicks(boxes.boxes[0], "a1")   # a letter does nothing
        self.assertEqual(boxes.code(), "1")
        self.assertIs(self.window.focusWidget(), boxes.boxes[1])
        QTest.keyClick(boxes.boxes[1], Qt.Key.Key_Backspace)
        self.assertIs(self.window.focusWidget(), boxes.boxes[0])
        QGuiApplication.clipboard().setText("Your code: 482 913")
        QTest.keyClick(boxes.boxes[0], Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.gate.wait(6 * 30 + 60)
        self.assertEqual(boxes.code(), "482913")
        self.gate.wait(100)
        self.assertIn(("verify", "482913"), self.auth.calls)

    def test_a_wrong_code_shakes_and_empties_the_boxes(self):
        flow = self.screen.flow
        flow.code_entry = True
        flow._wait_for_link(EMAIL, None)
        self.gate.wait(350)
        self.auth.verify_error = AuthError("code_invalid", 403, "op")
        boxes = self.screen.code_boxes
        boxes.paste("111111")
        self.gate.wait(6 * 30 + 150)
        self.assertEqual(flow.code_error.code, "SV-AUTH-013")
        self.gate.wait(400)
        self.assertEqual(boxes.code(), "", "empty after the shake")
        self.assertIs(self.window.focusWidget(), boxes.boxes[0])
        self.assertIn("SV‑AUTH‑013", self.screen.code_error.words.text())

    def test_the_username_turns_lowercase_while_typing(self):
        from PySide6.QtTest import QTest
        flow = self.screen.flow
        flow.account = FakeAccount()
        flow.suggested = "mazsolka"
        flow.screen = USERNAME
        flow.on_change()
        self.gate.wait(350)
        screen = self.screen
        self.assertEqual(screen.username.text(), "mazsolka")
        screen.username.clear()
        QTest.keyClicks(screen.username, "PlayerOne")
        self.assertEqual(screen.username.text(), "playerone")
        flow.account.set_error = SocialError("conflict", 409)
        screen.submit_username()
        self.gate.wait(150)
        self.assertFalse(screen.username_button.isEnabled(), "Continue waits for a change (A8)")
        self.assertTrue(screen.username_help.isHidden())
        self.gate.wait(250)
        self.assertIn("That username is taken", screen.username_error.words.text())
        QTest.keyClicks(screen.username, "2")
        self.assertTrue(screen.username_button.isEnabled())
        self.assertTrue(screen.username_help.isVisible())


if __name__ == "__main__":
    unittest.main()
