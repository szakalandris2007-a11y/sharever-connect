"""The sign-in screens' state (SignInFlow) with fake servers, and the screen built offscreen."""

import json
import os
import unittest

from sharever_connect.account_auth import AccountSession, AuthError
from sharever_connect.device_protocol import decode_reply
from sharever_connect.device_session import ConnectionState, DeviceSession
from sharever_connect.signin_flow import (BROWSER, CHECK_EMAIL, DENIED, EXPIRED, SETTING_UP, SIGN_IN, TEN_PCS, WELCOME,
                                          SignInFlow)
from tests.test_account_auth import (CODE, DEVICE_ID, DEVICE_KEY, HEADERS, PAIR_ID, TIME, Clock, FakeDeviceSide,
                                     Runner, stamp)

EMAIL, PASSWORD = "player@example.test", "correct horse battery"


class FakeAuth:
    def __init__(self):
        self.settings_answer = {"external": {"google": True}}
        self.settings_error = None
        self.sign_in_error = None
        self.decide_error = None
        self.calls = []

    @staticmethod
    def google_enabled(settings):
        return settings.get("external", {}).get("google") is True

    def settings(self):
        self.calls.append("settings")
        if self.settings_error:
            raise self.settings_error
        return self.settings_answer

    def sign_in(self, email, password):
        self.calls.append("sign_in")
        if self.sign_in_error:
            raise self.sign_in_error
        return AccountSession("access", "refresh", "user", 3600)

    def resend_confirmation(self, email):
        self.calls.append("resend")

    def decide_pairing(self, session, code):
        self.calls.append(("decide", code))
        if self.decide_error:
            raise self.decide_error

    def sign_out(self, session):
        self.calls.append("sign_out")


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.side = FakeDeviceSide()
        self.device = DeviceSession(self.side, self.side, self.clock.after, agent_version="0.5.0",
                                    monotonic=lambda: self.clock.tick, wall_time=lambda: TIME + self.clock.tick,
                                    device_name="Test PC")
        self.auth = FakeAuth()
        self.run = Runner(self.clock)
        self.opened = []
        self.flow = SignInFlow(self.auth, self.device, self.run, self.clock.after, now=lambda: self.clock.tick,
                               open_url=lambda url: self.opened.append(url) or True)
        self.done = []
        self.flow.on_done = lambda: self.done.append(True)

    def reply(self, endpoint, status, data, headers=None):
        entry = self.side.requests[-1]
        self.assertEqual(entry[0], endpoint)
        entry[3](decode_reply(endpoint, status, HEADERS | (headers or {}), json.dumps(data).encode(),
                              TIME + self.clock.tick))

    def started(self, expires=600):
        self.reply("pair/start", 200, {"pairingId": PAIR_ID, "userCode": CODE,
                                       "expiresAt": stamp(TIME + self.clock.tick + expires), "pollIntervalSec": 5})

    def redeemed(self):
        self.reply("pair/redeem", 200, {"deviceId": DEVICE_ID, "deviceCredential": DEVICE_KEY,
                                        "credentialExpiresAt": stamp(TIME + 90 * 86400),
                                        "scopes": ["heartbeat", "commands:read", "commands:report"]})

    def test_welcome_reaches_sharever_and_shows_google_only_when_on(self):
        self.flow.start()
        self.assertIsNone(self.flow.reachable)
        self.run.finish_all()
        self.assertTrue(self.flow.reachable)
        self.assertTrue(self.flow.google)
        self.auth.settings_error = AuthError("unknown", 403, "op")
        flow = SignInFlow(self.auth, self.device, self.run, self.clock.after, now=lambda: self.clock.tick)
        flow.start()
        self.run.finish_all()
        self.assertTrue(flow.reachable)
        self.assertFalse(flow.google)   # unreadable: the button stays hidden

    def test_no_internet_tries_again_every_ten_seconds(self):
        self.auth.settings_error = AuthError("network", None, "op")
        self.flow.start()
        self.run.finish_all()
        self.assertFalse(self.flow.reachable)
        self.assertEqual(self.flow.seconds_to_retry(), 10)
        self.clock.advance(3)
        self.assertEqual(self.flow.seconds_to_retry(), 7)
        self.auth.settings_error = None
        self.clock.advance(7)
        self.run.finish_all()
        self.assertTrue(self.flow.reachable)
        self.assertEqual(self.auth.calls.count("settings"), 2)

    def test_signing_in_links_this_pc_with_each_row_shown_long_enough(self):
        self.flow.open_sign_in()
        self.assertTrue(self.flow.submit(EMAIL, PASSWORD))
        self.assertFalse(self.flow.submit(EMAIL, PASSWORD))   # double press: one request
        self.run.finish_all()
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.assertEqual(self.flow.rows, 1)
        self.started()
        self.run.finish_all()
        self.redeemed()
        self.assertEqual(self.flow.rows, 1)    # "Signed in" stays at least 400 ms
        self.clock.advance(0.39)
        self.assertEqual(self.flow.rows, 1)
        self.clock.advance(0.02)
        self.assertEqual(self.flow.rows, 2)
        self.clock.advance(0.4)
        self.assertEqual(self.flow.rows, 3)
        self.assertEqual(self.done, [])
        self.clock.advance(0.6)
        self.assertEqual(self.done, [True])
        self.run.finish_all()
        self.assertEqual(self.auth.calls.count("sign_in"), 1)
        self.assertIn(("decide", CODE), self.auth.calls)
        self.assertIn("sign_out", self.auth.calls)   # the session goes once the key is saved

    def test_five_wrong_passwords_count_down_thirty_seconds(self):
        self.flow.open_sign_in()
        self.auth.sign_in_error = AuthError("invalid_credentials", 400, "op")
        for attempt in range(4):
            self.flow.submit(EMAIL, PASSWORD)
            self.run.finish_all()
            self.assertEqual(self.flow.error.code, "SV-AUTH-001")
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.assertEqual(self.flow.error.code, "SV-AUTH-003")
        self.assertEqual(self.flow.waiting(), 30)
        self.assertFalse(self.flow.submit(EMAIL, PASSWORD))
        self.clock.advance(30)
        self.assertEqual(self.flow.waiting(), 0)
        self.auth.sign_in_error = None
        self.assertTrue(self.flow.submit(EMAIL, PASSWORD))

    def test_every_sign_in_error_row_reaches_the_form(self):
        rows = {"invalid_credentials": "SV-AUTH-001", "email_not_confirmed": "SV-AUTH-002",
                "rate_limited": "SV-AUTH-003", "suspended": "SV-AUTH-010", "network": "SV-AUTH-030",
                "timeout": "SV-AUTH-030", "server_error": "SV-AUTH-031", "tls": "SV-AUTH-032",
                "bad_answer": "SV-AUTH-033", "redirect": "SV-AUTH-033", "unknown": "SV-AUTH-033"}
        for kind, code in rows.items():
            with self.subTest(kind=kind):
                self.setUp()
                self.flow.open_sign_in()
                self.auth.sign_in_error = AuthError(kind, 400, "op")
                self.flow.submit(EMAIL, PASSWORD)
                self.run.finish_all()
                if kind == "email_not_confirmed":   # step 5: Check your e-mail takes over
                    self.assertEqual(self.flow.screen, CHECK_EMAIL)
                    continue
                self.assertEqual((self.flow.screen, self.flow.error.code), (SIGN_IN, code))
        self.flow.open_sign_in()
        self.assertFalse(self.flow.submit("not an address", PASSWORD))
        self.assertEqual(self.flow.error.code, "SV-AUTH-007")

    def test_pairing_errors_reach_their_screens(self):
        for kind, screen, code in (("device_limit", TEN_PCS, "SV-AUTH-021"), ("unknown", SETTING_UP, "SV-AUTH-020"),
                                   ("network", SETTING_UP, "SV-AUTH-030")):
            with self.subTest(kind=kind):
                self.setUp()
                self.auth.decide_error = AuthError(kind, 400, "op")
                self.flow.open_sign_in()
                self.flow.submit(EMAIL, PASSWORD)
                self.run.finish_all()
                self.started()
                self.run.finish_all()
                self.assertEqual(self.flow.screen, screen)
                error = self.flow.pcs_error or self.flow.setup_error
                self.assertEqual(error.code, code)
                self.auth.decide_error = None
                self.assertTrue(self.flow.retry_setup())   # no password
                self.started()
                self.run.finish_all()
                self.redeemed()
                self.clock.advance(2)
                self.assertEqual(self.done, [True])

    def test_cancel_and_close_leave_nothing_half_done(self):
        self.flow.open_sign_in()
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.started()
        self.flow.cancel_setup()
        self.run.finish_all()
        self.assertEqual(self.flow.screen, SIGN_IN)
        self.assertEqual(self.device.connection.state, ConnectionState.NOT_CONNECTED)
        self.assertIn("sign_out", self.auth.calls)
        self.flow.submit(EMAIL, PASSWORD)
        self.flow.close()   # the window closes while signing in
        self.run.finish_all()
        self.assertEqual(self.flow.screen, SIGN_IN)
        self.assertFalse(self.device.has_key)
        self.assertEqual(self.done, [])

    def test_google_route_links_through_the_browser(self):
        self.flow.start()
        self.flow.google_route()
        self.started()
        self.assertEqual(self.flow.screen, BROWSER)
        self.assertEqual(self.flow.code, CODE)
        self.assertEqual(self.opened, [f"https://sharever.app/link?code={CODE}"])   # 21 Dec: the code filled in
        self.assertEqual(self.flow.seconds_left(), 600)
        self.clock.advance(5)
        self.reply("pair/redeem", 400, {"error": "authorization_pending"})
        self.clock.advance(5)
        self.redeemed()
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.clock.advance(1)
        self.assertEqual(self.done, [True])

    def test_google_code_expired_or_denied(self):
        self.flow.google_route()
        self.started(expires=12)
        self.clock.advance(5)
        self.reply("pair/redeem", 400, {"error": "authorization_pending"})
        self.clock.advance(7)
        self.assertEqual((self.flow.screen, self.flow.browser_error.code), (EXPIRED, "SV-AUTH-022"))
        self.flow.google_route()
        self.started()
        self.clock.advance(5)
        self.reply("pair/redeem", 400, {"error": "invalid_grant"})
        self.assertEqual((self.flow.screen, self.flow.browser_error.code), (DENIED, "SV-AUTH-023"))
        self.flow.back()
        self.assertEqual(self.flow.screen, SIGN_IN)

    def test_google_cancel_goes_back_where_it_came_from(self):
        self.flow.google_route()
        self.started()
        self.flow.back()   # Esc
        self.assertEqual(self.flow.screen, WELCOME)
        self.assertEqual(self.device.connection.state, ConnectionState.NOT_CONNECTED)

    def test_a_removed_pc_opens_sign_in_with_its_bar(self):
        flow = SignInFlow(self.auth, self.device, self.run, self.clock.after, reason="removed")
        self.assertEqual(flow.screen, SIGN_IN)
        self.assertEqual(flow.banner, "This PC was removed from your account. Sign in to use it again.")
        flow = SignInFlow(self.auth, self.device, self.run, self.clock.after, reason="expired")
        self.assertIn("more than 90 days", flow.banner)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class ScreenTests(unittest.TestCase):
    def test_every_screen_builds_and_names_its_controls(self):
        from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
        from sharever_connect.components import apply_theme
        from sharever_connect.views.signin import SignInScreen
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        clock, side, auth = Clock(), FakeDeviceSide(), FakeAuth()
        device = DeviceSession(side, side, clock.after, monotonic=lambda: clock.tick, device_name="Test PC")
        flow = SignInFlow(auth, device, Runner(clock), clock.after, now=lambda: clock.tick)
        screen = SignInScreen(flow, "0.5.0", "Test PC")
        flow.on_change = lambda: screen.refresh(animate=False)
        screen.resize(1360, 824)
        for name in (WELCOME, SIGN_IN, SETTING_UP, TEN_PCS, BROWSER):
            flow.screen = name
            screen.refresh(animate=False)
            self.assertIs(screen.forms.currentWidget(), screen.pages[screen.PAGE_OF[name]])
        for widget in screen.findChildren(QPushButton) + screen.findChildren(QLineEdit):
            self.assertTrue(widget.accessibleName() or widget.text(),
                            f"{type(widget).__name__} {widget.objectName()} in {widget.parent().objectName()}")
        screen.deleteLater()
