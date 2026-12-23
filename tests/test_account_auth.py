"""Signing in from Connect without the UI (sign-in plan steps 1 and 2), against fake servers only."""

import http.server
import io
import json
import logging
import os
import ssl
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect import CONNECT_API_BASE
from sharever_connect import event_log
from sharever_connect.account_auth import AUTH, MAX_REPLY, TIMEOUT, AccountSession, AuthClient, AuthError
from sharever_connect.device_protocol import decode_reply
from sharever_connect.device_session import ConnectionState, DeviceSession
from sharever_connect.device_store import Credential, CredentialStorageError, CredentialStore
from sharever_connect.signin_errors import NBH, WORDS, error_for
from sharever_connect import signin_pairing
from sharever_connect.signin_pairing import (APPROVING, CANCELLED, DONE, FAILED, REDEEMING, STARTING,
                                             SelfPairing)
from sharever_network.backend import open_without_redirects

BASE = "https://auth.example.test"
KEY = "sb_publishable_TESTKEYtestkey0123456789"
EMAIL = "player@example.test"
PASSWORD = "correct horse battery"
ACCESS = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.c2lnbmF0dXJlLXRlc3Q"
REFRESH = "refresh-token-abcdef123456"
CODE = "K7QM-3XWP"
DEVICE_ID = "51a2315e-1400-4b79-9caa-3d68b48fe620"
PAIR_ID = "010d414d-f430-4524-9c54-21eb9ad834b1"
DEVICE_KEY = "shvd_" + "c" * 64
TIME = 1_800_000_000
HEADERS = {"content-type": "application/json", "cache-control": "no-store", "x-sharever-contract": "2"}
SECRETS = (PASSWORD, ACCESS, REFRESH, KEY, CODE, EMAIL, DEVICE_KEY)


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class Answer:
    def __init__(self, status, body=b""):
        self.status, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]


class FakeService:
    """Stands in for urllib's opener: records each request and answers from a queue."""

    def __init__(self):
        self.sent = []
        self.answers = []

    def answer(self, status, doc=None, raw=None):
        body = raw if raw is not None else (b"" if doc is None else json.dumps(doc).encode())
        self.answers.append((status, body))

    def fail(self, error):
        self.answers.append(error)

    def __call__(self, request, timeout=None):
        self.sent.append((request, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        status, body = answer
        if status >= 300:
            raise urllib.error.HTTPError(request.full_url, status, "error", {}, io.BytesIO(body))
        return Answer(status, body)

    def body(self, index=-1):
        return json.loads(self.sent[index][0].data)

    def header(self, name, index=-1):
        return self.sent[index][0].get_header(name.capitalize())


def session():
    return AccountSession(ACCESS, REFRESH, "user-1234-5678", 3600)


class AuthClientTests(unittest.TestCase):
    def setUp(self):
        self.service = FakeService()
        self.client = AuthClient(BASE, KEY, opener=self.service)
        self.logs = self.enterContext(self.assertLogs("sharever_connect.account", logging.INFO))
        logging.getLogger("sharever_connect.account").info("test start")

    def tearDown(self):
        text = "\n".join(self.logs.output)
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        self.assertNotIn(BASE, text)

    def test_sign_in_sends_the_public_key_and_keeps_the_session_in_memory_only(self):
        self.service.answer(200, {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600,
                                  "user": {"id": "user-1234-5678", "email": EMAIL}})
        result = self.client.sign_in(EMAIL, PASSWORD)
        request, timeout = self.service.sent[0]
        self.assertEqual(request.full_url, BASE + "/auth/v1/token?grant_type=password")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(timeout, TIMEOUT)
        self.assertEqual(self.service.header("apikey"), KEY)
        self.assertEqual(self.service.header("authorization"), "Bearer " + KEY)
        self.assertEqual(self.service.body(), {"email": EMAIL, "password": PASSWORD})
        self.assertEqual((result.access_token, result.refresh_token), (ACCESS, REFRESH))
        for secret in (ACCESS, REFRESH):
            self.assertNotIn(secret, repr(result))
            self.assertNotIn(secret, str(result))

    def test_every_account_call_has_its_endpoint_and_a_timeout(self):
        calls = [
            (lambda: self.client.sign_up(EMAIL, PASSWORD), "POST", "/auth/v1/signup",
             {"email": EMAIL, "password": PASSWORD}),
            (lambda: self.client.request_reset(EMAIL), "POST", "/auth/v1/recover", {"email": EMAIL}),
            (lambda: self.client.resend_confirmation(EMAIL), "POST", "/auth/v1/resend",
             {"type": "signup", "email": EMAIL}),
            (lambda: self.client.change_password(session(), PASSWORD, "new password 123"), "PUT", "/auth/v1/user",
             {"password": "new password 123", "current_password": PASSWORD}),
            (lambda: self.client.change_email(session(), "new@example.test"), "PUT", "/auth/v1/user",
             {"email": "new@example.test"}),
            (lambda: self.client.sign_out(session()), "POST", "/auth/v1/logout", {}),
            (lambda: self.client.decide_pairing(session(), CODE), "POST", "/rest/v1/rpc/decide_pairing",
             {"_code": CODE, "_approve": True}),
        ]
        for call, method, path, body in calls:
            with self.subTest(path=path, body=body):
                self.service.answer(204 if "rpc" in path else 200, None if "rpc" in path else {})
                call()
                request, timeout = self.service.sent[-1]
                self.assertEqual((request.get_method(), request.full_url), (method, BASE + path))
                self.assertEqual(timeout, TIMEOUT)
                self.assertEqual(self.service.body(), body)
                expected = ACCESS if "user" in path or "logout" in path or "rpc" in path else KEY
                self.assertEqual(self.service.header("authorization"), "Bearer " + expected)

    def test_sign_up_returns_a_session_only_when_no_e_mail_check_is_needed(self):
        self.service.answer(200, {"id": "user-1", "email": EMAIL, "confirmation_sent_at": "now"})
        self.assertIsNone(self.client.sign_up(EMAIL, PASSWORD))
        self.service.answer(200, {"access_token": ACCESS, "refresh_token": REFRESH, "user": {"id": "u"}})
        self.assertEqual(self.client.sign_up(EMAIL, PASSWORD).access_token, ACCESS)

    def test_sign_up_for_an_address_with_an_account_says_so(self):
        """23 Dec: the service answers 200 as for a new account, but without sign-in methods, and mails nothing:
        Connect waited on "Check your e-mail" for a message that never came."""
        for doc in ({"id": "u", "email": EMAIL, "identities": []}, {"user": {"id": "u", "identities": []}}):
            with self.subTest(doc=list(doc)):
                self.assertEqual(self.kind(200, doc, lambda: self.client.sign_up(EMAIL, PASSWORD)), "user_exists")
        for doc in ({"id": "u", "identities": [{"provider": "email"}]}, {"id": "u"}, {"id": "u", "identities": None}):
            self.service.answer(200, doc)
            self.assertIsNone(self.client.sign_up(EMAIL, PASSWORD), "a new account: the e-mail is on its way")

    def test_only_https_is_accepted(self):
        with self.assertRaises(ValueError):
            AuthClient("http://auth.example.test", KEY, opener=self.service)

    def test_the_default_config_is_one_constant_and_https(self):
        self.assertTrue(AUTH["base"].startswith("https://"))
        self.assertTrue(AUTH["key"].startswith("sb_publishable_"))
        self.assertIs(AuthClient(opener=self.service).opener, self.service)

    def kind(self, status, doc=None, call=None, raw=None):
        self.service.answer(status, doc, raw)
        with self.assertRaises(AuthError) as caught:
            (call or (lambda: self.client.sign_in(EMAIL, PASSWORD)))()
        self.assertTrue(caught.exception.op)
        return caught.exception.kind

    def test_service_errors_become_kinds(self):
        cases = {
            "invalid_credentials": (400, {"error_code": "invalid_credentials"}),
            "email_not_confirmed": (400, {"error_code": "email_not_confirmed"}),
            "user_exists": (422, {"error_code": "user_already_exists"}),
            "weak_password": (422, {"error_code": "weak_password", "weak_password": {"reasons": ["length"]}}),
            "leaked_password": (422, {"error_code": "weak_password", "weak_password": {"reasons": ["pwned"]}}),
            "signup_disabled": (422, {"error_code": "signup_disabled"}),
            "invalid_email": (400, {"error_code": "email_address_invalid"}),
            "same_password": (422, {"error_code": "same_password"}),
            "rate_limited": (429, {"error_code": "over_request_rate_limit"}),
            "suspended": (400, {"error_code": "user_banned"}),
            "session_expired": (401, {"error_code": "bad_jwt"}),
            "server_error": (503, {}),
            "unknown": (400, {"error_code": "something_new"}),
        }
        for expected, (status, doc) in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(self.kind(status, doc), expected)
        self.assertEqual(self.kind(429, {"error_code": "over_email_send_rate_limit"}), "rate_limited")
        self.service.answer(400, {"error_code": "over_email_send_rate_limit"})
        with self.assertRaises(AuthError) as caught:
            self.client.request_reset(EMAIL)
        self.assertEqual(caught.exception.kind, "email_rate_limited")

    def test_every_decide_pairing_message(self):
        decide = lambda: self.client.decide_pairing(session(), CODE)
        messages = {"Sign in required": "sign_in_required",
                    "This code is invalid or has expired": "code_invalid",
                    "Device limit reached (10 per account)": "device_limit",
                    "Too many requests. Try again later.": "rate_limited",
                    "DEVICE LIMIT REACHED (10 PER ACCOUNT)": "device_limit",
                    "Something we have never seen": "unknown"}
        for message, expected in messages.items():
            with self.subTest(message=message):
                self.assertEqual(self.kind(400, {"code": "P0001", "message": message}, decide), expected)
        self.assertEqual(self.kind(401, {"code": "PGRST301", "message": "JWT expired"}, decide), "sign_in_required")
        self.assertEqual(self.kind(500, {"code": "XX000"}, decide), "server_error")
        self.service.answer(204)
        self.assertIsNone(decide())

    def test_connection_failures_and_odd_answers(self):
        failures = {
            "network": urllib.error.URLError(ConnectionRefusedError()),
            "timeout": urllib.error.URLError(TimeoutError()),
            "tls": urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed")),
        }
        for expected, error in failures.items():
            with self.subTest(expected=expected):
                self.service.fail(error)
                with self.assertRaises(AuthError) as caught:
                    self.client.sign_in(EMAIL, PASSWORD)
                self.assertEqual(caught.exception.kind, expected)
        self.service.fail(TimeoutError())
        with self.assertRaises(AuthError) as caught:
            self.client.sign_in(EMAIL, PASSWORD)
        self.assertEqual(caught.exception.kind, "timeout")
        self.service.fail(ssl.SSLError("bad record"))
        with self.assertRaises(AuthError) as caught:
            self.client.sign_in(EMAIL, PASSWORD)
        self.assertEqual(caught.exception.kind, "tls")
        self.assertEqual(self.kind(302, {}), "redirect")
        self.assertEqual(self.kind(200, raw=b"not json"), "bad_answer")
        self.assertEqual(self.kind(200, raw=b"{" + b" " * MAX_REPLY + b"}"), "bad_answer")
        self.assertEqual(self.kind(200, {"no": "token"}), "bad_answer")


class RealOpenerTests(unittest.TestCase):
    """The opener the client uses refuses to follow a redirect and checks certificates."""

    def test_a_redirect_is_never_followed(self):
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                hits.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/start", data=b"{}",
                                             method="POST")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                open_without_redirects(request, timeout=5)
            self.assertEqual(caught.exception.code, 302)
            self.assertEqual(hits, ["/start"])
        finally:
            server.shutdown()
            server.server_close()

    def test_certificates_are_checked(self):
        from sharever_network import backend
        for handler in backend._OPENER.handlers:
            if isinstance(handler, urllib.request.HTTPSHandler):
                context = handler._context or ssl.create_default_context()
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)


class ErrorTableTests(unittest.TestCase):
    def test_every_row_of_the_error_table(self):
        rows = {
            ("invalid_credentials", "sign_in"): "SV-AUTH-001",
            ("email_not_confirmed", "sign_in"): "SV-AUTH-002",
            ("rate_limited", "sign_in"): "SV-AUTH-003",
            ("email_rate_limited", "request_reset"): "SV-AUTH-004",
            ("weak_password", "sign_up"): "SV-AUTH-005",
            ("leaked_password", "sign_up"): "SV-AUTH-006",
            ("invalid_email", "sign_up"): "SV-AUTH-007",
            ("user_exists", "sign_up"): "SV-AUTH-008",
            ("signup_disabled", "sign_up"): "SV-AUTH-009",
            ("suspended", "sign_in"): "SV-AUTH-010",
            ("code_invalid", "pairing"): "SV-AUTH-020",
            ("sign_in_required", "pairing"): "SV-AUTH-020",
            ("unknown", "pairing"): "SV-AUTH-020",
            ("device_limit", "pairing"): "SV-AUTH-021",
            ("start_rate_limited", "pairing"): "SV-AUTH-024",
            ("save_failed", "pairing"): "SV-AUTH-026",
            ("network", "sign_in"): "SV-AUTH-030",
            ("timeout", "pairing"): "SV-AUTH-030",
            ("server_error", "sign_up"): "SV-AUTH-031",
            ("tls", "sign_in"): "SV-AUTH-032",
            ("bad_answer", "sign_in"): "SV-AUTH-033",
            ("redirect", "sign_in"): "SV-AUTH-033",
            ("unknown", "sign_in"): "SV-AUTH-033",
            ("invalid_credentials", "change_password"): "SV-AUTH-042",
            ("same_password", "change_password"): "SV-AUTH-043",
            ("user_exists", "change_email"): "SV-AUTH-044",
        }
        for (kind, operation), code in rows.items():
            with self.subTest(kind=kind, operation=operation):
                self.assertEqual(error_for(kind, operation, "ab12cd34").code, code)

    def test_words_and_the_code_line(self):
        wrong = error_for("invalid_credentials", "sign_in", "ab12cd34")
        self.assertEqual(wrong.text, "That e-mail and password don't match. Check both and try again.")
        self.assertEqual(wrong.action, "Forgot password?")
        self.assertEqual(wrong.line(), wrong.text + f" (SV{NBH}AUTH{NBH}001)")   # never wraps in the code
        self.assertEqual(error_for("weak_password", "sign_up").text,   # the registry's words (v1: 8 characters)
                         "That password is too short or too easy to guess. Use at least 8 characters.")
        self.assertEqual(error_for("start_rate_limited", "pairing", minutes=3).text,
                         "Too many attempts from this network. Try again in 3 minutes.")
        odd = error_for("bad_answer", "sign_in", "ab12cd34ef567890")
        self.assertNotIn("Operation", odd.line())   # registry v1 (15 Dec): the id goes to Details only
        self.assertEqual(odd.op, "ab12cd34ef567890", "Copy gives the whole id")
        self.assertEqual(error_for("invalid_credentials", "sign_in", "ab12cd34").op, "")

    def test_no_generic_words_and_the_app_never_says_i(self):
        for code, (text, _action, _field) in WORDS.items():
            with self.subTest(code=code):
                self.assertNotIn("Something went wrong", text)
                self.assertNotIn(" I ", f" {text} ")


class Clock:
    """Many timers at once, for DeviceSession and SelfPairing together."""

    def __init__(self):
        self.tick = 0.0
        self.timers = []

    def after(self, delay, action):
        timer = [self.tick + delay, action]
        self.timers.append(timer)

        def cancel():
            if timer in self.timers:
                self.timers.remove(timer)

        return cancel

    def advance(self, seconds):
        end = self.tick + seconds
        while True:
            due = sorted((t for t in self.timers if t[0] <= end), key=lambda t: t[0])
            if not due:
                break
            timer = due[0]
            self.timers.remove(timer)
            self.tick = max(self.tick, timer[0])
            timer[1]()
        self.tick = end


class FakeDeviceSide:
    """Transport and store for DeviceSession."""

    def __init__(self):
        self.requests = []
        self.credential = None
        self.fail_writes = False

    def request(self, endpoint, body, token, done):
        entry = [endpoint, body, token, done]
        self.requests.append(entry)

        def cancel():
            entry[3] = None

        return cancel

    def save(self, credential):
        if self.fail_writes:
            raise CredentialStorageError
        self.credential = credential

    def load(self):
        return self.credential


class FakeAuth:
    def __init__(self):
        self.decided = []
        self.signed_out = []
        self.decide_error = None

    def decide_pairing(self, session, code):
        self.decided.append((session, code))
        if self.decide_error is not None:
            raise self.decide_error

    def sign_out(self, session):
        self.signed_out.append(session)


class Runner:
    """``run`` that holds the work until the test lets it finish (as a worker thread would)."""

    def __init__(self, clock=None):
        self.pending = []
        self.clock = clock

    def __call__(self, work, done):
        self.pending.append((work, done))

    def finish_all(self):
        while self.pending:
            work, done = self.pending.pop(0)
            try:
                result, error = work(), None
            except Exception as caught:   # noqa: BLE001
                result, error = None, caught
            done(result, error)
        if self.clock is not None:
            self.clock.advance(0)   # what the UI thread runs next (an ask scheduled "at once")


class SelfPairingTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.side = FakeDeviceSide()
        self.device = DeviceSession(self.side, self.side, self.clock.after, agent_version="0.5.0",
                                    monotonic=lambda: self.clock.tick, wall_time=lambda: TIME + self.clock.tick,
                                    device_name="Test PC")
        self.auth = FakeAuth()
        self.run = Runner(self.clock)
        self.pairing = SelfPairing(self.device, self.auth, self.run, self.clock.after, now=lambda: self.clock.tick)
        self.states = []
        self.pairing.on_change = self.states.append
        self.session = session()
        self.logs = self.enterContext(self.assertLogs("sharever_connect", logging.INFO))
        logging.getLogger("sharever_connect.account").info("start")

    def tearDown(self):
        text = "\n".join(self.logs.output)
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def reply(self, endpoint, status, data, headers=None):
        entry = self.side.requests[-1]
        self.assertEqual(entry[0], endpoint)
        if entry[3] is not None:
            entry[3](decode_reply(endpoint, status, HEADERS | (headers or {}), json.dumps(data).encode(),
                                  TIME + self.clock.tick))

    def started(self, expires=600):
        self.reply("pair/start", 200, {"pairingId": PAIR_ID, "userCode": CODE,
                                       "expiresAt": stamp(TIME + self.clock.tick + expires), "pollIntervalSec": 5})

    def redeemed(self):
        self.reply("pair/redeem", 200, {"deviceId": DEVICE_ID, "deviceCredential": DEVICE_KEY,
                                        "credentialExpiresAt": stamp(TIME + 90 * 86400),
                                        "scopes": ["heartbeat", "commands:read", "commands:report"]})

    def endpoints(self):
        return [entry[0] for entry in self.side.requests]

    def test_signing_in_links_this_pc_and_drops_the_session(self):
        self.assertTrue(self.pairing.start(self.session))
        self.assertEqual(self.pairing.state, STARTING)
        self.started()
        self.assertEqual(self.pairing.state, APPROVING)
        self.run.finish_all()
        self.assertEqual(self.auth.decided, [(self.session, CODE)])   # with its dash, as pair/start gave it
        self.assertEqual(self.pairing.state, REDEEMING)
        self.assertEqual(self.endpoints(), ["pair/start", "pair/redeem"])   # asked at once, not after 5 s
        self.redeemed()
        self.assertEqual(self.pairing.state, DONE)
        self.assertEqual(self.side.credential.token, DEVICE_KEY)
        self.assertFalse(self.pairing.has_session)
        self.run.finish_all()
        self.assertEqual(self.auth.signed_out, [self.session])
        self.assertEqual(self.states, [STARTING, APPROVING, REDEEMING, DONE])

    def test_redeem_answers_while_waiting(self):
        self.pairing.start(self.session)
        self.started()
        self.run.finish_all()
        self.reply("pair/redeem", 400, {"error": "authorization_pending"})
        self.assertEqual(self.pairing.state, REDEEMING)
        self.clock.advance(4.9)
        self.assertEqual(self.endpoints().count("pair/redeem"), 1)   # never within 4 s (slow_down)
        self.clock.advance(0.2)
        self.assertEqual(self.endpoints().count("pair/redeem"), 2)
        self.reply("pair/redeem", 400, {"error": "slow_down"})
        self.clock.advance(9.9)
        self.assertEqual(self.endpoints().count("pair/redeem"), 2)   # slowed down by 5 s more
        self.clock.advance(0.2)
        self.reply("pair/redeem", 429, {"error": "rate_limited"}, {"retry-after": "40"})
        self.assertEqual(self.pairing.state, REDEEMING)
        self.clock.advance(40.1)
        self.redeemed()
        self.assertEqual(self.pairing.state, DONE)

    def test_invalid_grant_ends_it_with_a_code(self):
        self.pairing.start(self.session)
        self.started()
        self.run.finish_all()
        self.reply("pair/redeem", 400, {"error": "invalid_grant"})
        self.assertEqual(self.pairing.state, FAILED)
        self.assertEqual(self.pairing.error.code, "SV-AUTH-020")
        self.assertEqual(self.pairing.error.op, "", "the registry's SV-AUTH-020 has no operation id")
        self.assertIsNone(self.side.credential)
        self.assertTrue(self.pairing.has_session)   # Try again without the password

    def test_every_decide_pairing_error(self):
        cases = {"device_limit": "SV-AUTH-021", "code_invalid": "SV-AUTH-020", "sign_in_required": "SV-AUTH-020",
                 "rate_limited": "SV-AUTH-003", "unknown": "SV-AUTH-020", "network": "SV-AUTH-030",
                 "timeout": "SV-AUTH-030", "tls": "SV-AUTH-032", "server_error": "SV-AUTH-031",
                 "bad_answer": "SV-AUTH-033"}
        for kind, code in cases.items():
            with self.subTest(kind=kind):
                self.auth.decide_error = AuthError(kind, 400, "op12")
                self.pairing.start(self.session)
                self.started()
                self.run.finish_all()
                self.assertEqual(self.pairing.state, FAILED)
                self.assertEqual(self.pairing.error.code, code)
                self.assertEqual(self.device.connection.state, ConnectionState.NOT_CONNECTED)
                self.assertNotIn("pair/redeem", self.endpoints())
                self.side.requests.clear()
                self.clock.advance(1)

    def test_ten_pcs_then_try_again_after_removing_one(self):
        self.auth.decide_error = AuthError("device_limit", 400, "op12")
        self.pairing.start(self.session)
        self.started()
        self.run.finish_all()
        self.assertEqual(self.pairing.error.code, "SV-AUTH-021")
        self.auth.decide_error = None
        self.assertTrue(self.pairing.retry())   # no password
        self.started()
        self.run.finish_all()
        self.redeemed()
        self.assertEqual(self.pairing.state, DONE)

    def test_a_second_press_sends_one_request(self):
        self.assertTrue(self.pairing.start(self.session))
        self.assertFalse(self.pairing.start(self.session))
        self.assertFalse(self.pairing.retry())
        self.started()
        self.assertFalse(self.pairing.start(self.session))
        self.run.finish_all()
        self.assertEqual(self.endpoints(), ["pair/start", "pair/redeem"])
        self.assertEqual(len(self.auth.decided), 1)

    def test_cancel_at_every_step_leaves_nothing_half_done(self):
        for step in ("starting", "approving", "redeeming"):
            with self.subTest(step=step):
                self.setUp()
                self.pairing.start(self.session)
                if step != "starting":
                    self.started()
                if step == "redeeming":
                    self.run.finish_all()
                self.pairing.cancel()
                self.assertEqual(self.pairing.state, CANCELLED)
                self.assertEqual(self.device.connection.state, ConnectionState.NOT_CONNECTED)
                self.assertFalse(self.pairing.has_session)
                # late answers change nothing
                if step == "starting":
                    self.started()
                self.run.finish_all()
                if step == "redeeming":
                    self.redeemed()
                self.clock.advance(700)
                self.assertEqual(self.pairing.state, CANCELLED)
                self.assertIsNone(self.side.credential)
                self.assertIn(self.session, self.auth.signed_out)
                self.assertNotIn("pair/redeem", self.endpoints()[2:])
                self.tearDown()

    def test_closing_the_window_while_idle_or_done_just_drops_the_session(self):
        self.pairing.start(self.session)
        self.started()
        self.run.finish_all()
        self.redeemed()
        self.pairing.cancel()
        self.assertEqual(self.pairing.state, DONE)
        self.pairing.cancel()
        self.assertEqual(self.states[-1], DONE)

    def test_the_code_expiring_ends_it(self):
        self.pairing.start(self.session)
        self.started(expires=20)
        self.auth.decide_error = None
        self.run.finish_all()
        for _ in range(5):
            if self.pairing.state is not REDEEMING:
                break
            self.reply("pair/redeem", 400, {"error": "authorization_pending"})
            self.clock.advance(5.1)
        self.assertEqual(self.pairing.state, FAILED)
        self.assertEqual(self.pairing.error.code, "SV-AUTH-020")

    def test_a_slow_link_says_so_after_ten_seconds(self):
        self.pairing.start(self.session)
        self.clock.advance(9.9)
        self.assertFalse(self.pairing.slow)
        self.clock.advance(0.2)
        self.assertTrue(self.pairing.slow)
        self.assertEqual(self.pairing.state, STARTING)

    def test_the_session_is_kept_at_most_ten_minutes(self):
        self.pairing.start(self.session)
        self.started()
        self.run.finish_all()
        for _ in range(130):
            if self.pairing.state is not REDEEMING:
                break
            entry = self.side.requests[-1]
            if entry[0] == "pair/redeem" and entry[3] is not None:
                self.reply("pair/redeem", 400, {"error": "authorization_pending"})
            self.clock.advance(5)
        self.assertEqual(self.pairing.state, FAILED)
        self.assertLessEqual(self.clock.tick, signin_pairing.SESSION_FOR + 5)
        self.assertFalse(self.pairing.has_session)
        self.run.finish_all()
        self.assertIn(self.session, self.auth.signed_out)
        self.assertFalse(self.pairing.retry())   # the password is needed again

    def test_too_many_codes_from_this_network(self):
        self.pairing.start(self.session)
        self.reply("pair/start", 429, {"error": "rate_limited"}, {"retry-after": "180"})
        self.assertEqual(self.pairing.state, FAILED)
        self.assertEqual(self.pairing.error.code, "SV-AUTH-024")
        self.assertIn("3 minutes", self.pairing.error.text)
        self.assertTrue(self.pairing.retry())
        self.assertEqual(self.pairing.state, FAILED)   # still waiting it out: no new request
        self.assertEqual(self.endpoints(), ["pair/start"])

    def test_the_key_not_saving_says_so(self):
        self.side.fail_writes = True
        self.pairing.start(self.session)
        self.started()
        self.run.finish_all()
        self.redeemed()
        self.assertEqual(self.pairing.state, FAILED)
        self.assertEqual(self.pairing.error.code, "SV-AUTH-026")

    def test_already_linked_needs_no_approval(self):
        self.device._credential = Credential(DEVICE_ID, DEVICE_KEY, stamp(TIME + 86400), ("heartbeat",), "0.5.0")
        self.pairing.start(self.session)
        self.assertEqual(self.pairing.state, DONE)
        self.assertEqual(self.endpoints(), [])
        self.run.finish_all()
        self.assertEqual(self.auth.signed_out, [self.session])


class SecretsTests(unittest.TestCase):
    def test_the_log_redacts_what_the_sign_in_touches(self):
        line = (f"account sign_in op=ab12cd34 email={EMAIL} password={PASSWORD} Bearer {ACCESS} "
                f"apikey {KEY} {DEVICE_KEY}")
        redacted = event_log.redact(line)
        for secret in (EMAIL, ACCESS, KEY, DEVICE_KEY, "correct"):
            self.assertNotIn(secret, redacted)

    def test_the_log_file_and_diagnostics_zip_hold_no_secret_after_signing_in(self):
        import zipfile
        folder = Path(self.enterContext(TemporaryDirectory()))
        handler = event_log.JsonLines(folder / "connect.log")
        logger = logging.getLogger("sharever_connect")
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.INFO)
        try:
            service = FakeService()
            client = AuthClient(BASE, KEY, opener=service)
            service.answer(200, {"access_token": ACCESS, "refresh_token": REFRESH, "user": {"id": "u", "email": EMAIL}})
            signed_in = client.sign_in(EMAIL, PASSWORD)
            service.answer(400, {"error_code": "invalid_credentials", "msg": "Invalid login credentials"})
            with self.assertRaises(AuthError):
                client.sign_in(EMAIL, "wrong " + PASSWORD)
            service.answer(400, {"code": "P0001", "message": "Device limit reached (10 per account)"})
            with self.assertRaises(AuthError):
                client.decide_pairing(signed_in, CODE)
            service.answer(204)
            client.decide_pairing(signed_in, CODE)
            service.answer(204)
            client.sign_out(signed_in)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
            handler.sink.close()
            handler.close()
        log_text = (folder / "connect.log").read_text(encoding="utf-8")
        self.assertIn("decide_pairing", log_text)
        event_log.collect(folder / "diag.zip", {"connect/connect.log": folder / "connect.log"})
        with zipfile.ZipFile(folder / "diag.zip") as archive:
            zipped = "\n".join(archive.read(name).decode("utf-8") for name in archive.namelist())
        for text in (log_text, zipped):
            for secret in SECRETS + (BASE, "auth.example.test"):
                self.assertNotIn(secret, text)

    def test_sign_in_code_writes_nothing_to_disk(self):
        import sharever_connect.account_auth as auth_module
        import sharever_connect.signin_pairing as pairing_module
        for module in (auth_module, pairing_module):
            source = Path(module.__file__).read_text(encoding="utf-8")
            for writer in ("open(", "write_text", "write_bytes", "CredentialStore", "preferences", "json.dump("):
                with self.subTest(module=module.__name__, writer=writer):
                    self.assertNotIn(writer, source.replace("self.opener(", "").replace("opener=", ""))


@unittest.skipUnless(os.name == "nt", "DPAPI is Windows only")
class OldKeyTests(unittest.TestCase):
    def test_the_store_reads_a_key_written_by_0_4_9(self):
        from sharever_connect.device_store import CurrentUserDPAPI
        folder = self.enterContext(TemporaryDirectory())
        path = Path(folder) / "device-v2.dpapi"
        # The record exactly as 0.4.9 (aaa30ce) writes it: version 1, the API origin, the credential fields.
        record = ('{"version":1,"origin":"%s","credential":{"device_id":"%s","token":"%s",'
                  '"expires_at":"%s","scopes":["heartbeat","commands:read","commands:report"],'
                  '"agent_version":"0.4.9","rotation_pending":false}}'
                  % (CONNECT_API_BASE, DEVICE_ID, DEVICE_KEY, stamp(TIME)))
        path.write_bytes(CurrentUserDPAPI().protect(record.encode("utf-8")))
        loaded = CredentialStore(path).load()
        self.assertEqual((loaded.device_id, loaded.token, loaded.agent_version, loaded.rotation_pending),
                         (DEVICE_ID, DEVICE_KEY, "0.4.9", False))
        self.assertEqual(loaded.scopes, ("heartbeat", "commands:read", "commands:report"))


if __name__ == "__main__":
    unittest.main()
