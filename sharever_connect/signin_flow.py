"""The sign-in screens' state, without Qt: Welcome, Sign in, Setting up this PC and the Google route.

The screens (views/signin.py) draw what this holds and call its methods; it calls ``on_change()`` after every
change and ``on_done()`` once this PC has its key. Network work goes through ``run(work, done)`` (a worker
thread, ``done(result, error)`` back on the UI thread) and timers through ``after(seconds, callback)``, which
returns a cancel function. The password is never kept here: it goes to the worker in a closure and is gone
once the answer arrives. The session goes straight to SelfPairing, which drops it when linking ends.

Round 1 of the sign-in plan (rev 47). Create account (step 5): the form, then either Setting up this PC at once
(the service signs in without an e-mail check) or Check your e-mail, which waits for the link to be opened by
signing in again now and then with the password it holds in memory only, for at most 15 minutes. With
``CODE_ENTRY`` on (round 2) it shows six code boxes instead, checked with the service's verify call. After a PC
is linked, an account without a username chooses one (Choose your username) before Home."""

from __future__ import annotations

import re
import time

from . import RESET_REDIRECT, SITE_ORIGIN
from .account_auth import AuthError, operation_id
from .device_session import ConnectionState
from . import error_registry
from .signin_errors import SignInError, error_for
from .signin_pairing import DONE as PAIRED, FAILED as PAIRING_FAILED, SelfPairing

WELCOME, SIGN_IN, SETTING_UP, TEN_PCS, BROWSER, EXPIRED, DENIED = (
    "welcome", "sign_in", "setting_up", "ten_pcs", "browser", "expired", "denied")
CREATE, CHECK_EMAIL, CHECK_STOPPED, USERNAME = "create", "check_email", "check_stopped", "username"
RESET, RESET_SENT = "reset", "reset_sent"

OFFLINE_RETRY = 10     # seconds between the reachability checks while Sharever can't be reached
WAIT_AT_MOST = 15      # seconds a call may keep a spinner going; then SV-AUTH-030 (plan: "Gyorsaság")
CONNECTION_CODES = ("SV-AUTH-030", "SV-AUTH-031", "SV-AUTH-032")
LOST = ("network", "timeout", "tls", "server_error")
TRIES = 5              # wrong passwords before the button counts down
WAIT_AFTER_TRIES = 30  # seconds
ROW_AT_LEAST = 0.4     # each "Setting up this PC" row shows at least this long
DONE_PAUSE = 0.2       # the last tick, then Home
# 21 Dec web cleanup: sharever.app/link approves the code (Google route), with this PC's code filled in.
WEB_TERMS = "/terms"
WEB_PRIVACY = "/privacy"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
HANDLE = re.compile(r"^[a-z0-9_]{3,20}$")
NAME_MAX = 40
MIN_PASSWORD = 8          # the service's shortest password (the website's form asks for the same)
CHECK_FOR = 15 * 60       # Check your e-mail waits this long, holding the password in memory, then stops
CONFIRM_EVERY = 30        # seconds between its own looks: well under the service's sign-in rate limit
RESEND_AFTER = 60         # "Send it again in 0:42"
CODE_ENTRY = False        # round 2: six code boxes instead of the link (needs the service's code e-mail)
CODE_DIGITS = 6
CODE_LIFETIME = 10 * 60   # a code older than this is "expired" rather than "not right"
PROFILE_ERRORS = {"conflict": "SV-AUTH-040", "invalid_request": "SV-AUTH-041", "network": "SV-AUTH-030",
                  "server_error": "SV-AUTH-031", "rate_limited": "SV-AUTH-003", "bad_answer": "SV-AUTH-033"}

BANNERS = {
    "removed": "This PC was removed from your account. Sign in to use it again.",
    "expired": "This PC hasn't been online for more than 90 days, so it was signed out to keep your account safe. "
               "Sign in again.",
}


def tell_name(device, name):
    """A display name was just saved: the sidebar and everything else that shows it takes it now, not at the next
    heartbeat's answer. ``device``: the device session."""
    saved = getattr(device, "name_saved", None)
    if name and callable(saved):
        saved(name)


class SignInFlow:
    def __init__(self, auth, device, run, after, *, now=time.monotonic, open_url=lambda url: True, reason=None,
                 pairing=None, account=None, code_entry=None):
        self.auth, self.device, self.after, self.now = auth, device, after, now
        self.run = self._limited(run)
        self.account = account          # account/profile and profile-set with this PC's key, or None
        self.code_entry = CODE_ENTRY if code_entry is None else code_entry
        self.open_url = open_url
        self.on_change = lambda: None
        self.on_done = lambda: None
        self.screen = SIGN_IN if reason in BANNERS else WELCOME
        self.banner = BANNERS.get(reason)
        # Welcome: None while checking, then True or False; Google shows only when the service says it is on.
        self.reachable = None
        self.google = False
        self.retry_at = None
        self.email = ""                 # kept when going back or after an error; the password is not
        self.error = None               # SignInError on the Sign in form
        self.busy = False
        self.failures = 0
        self.wait_until = None          # "Try again in 0:30"
        # Setting up this PC
        self.rows = 0                   # rows ticked: 1 "Signed in", 2 "Linking", 3 "Ready"
        self.setup_error = None
        self.slow = False
        self.pcs_error = None           # SV-AUTH-021
        # Finish in your browser
        self.code = None
        self.deadline = None
        self.open_failed = False
        self.browser_error = None       # SV-AUTH-022 / 023, or a start failure shown on the screen we came from
        self.came_from = WELCOME
        # Create account and Check your e-mail
        self.display_name = ""          # kept like the e-mail; the password is not
        self.create_error = None
        self.created = False            # this flow made the account: its display name goes to the profile
        self.check_until = None
        self.resend_at = None
        self.check_note = None          # SignInError, or a calm line in ``check_line``
        self.check_line = ""
        self.confirming = False
        self.code_error = None
        self.code_sent_at = None
        self._secret = None             # the password while Check your e-mail waits (memory only, 15 minutes)
        # Reset your password
        self.reset_error = None
        self.reset_line = ""
        # Choose your username
        self.suggested = ""
        self.username_error = None
        self.username_busy = False
        self.pairing = pairing or SelfPairing(device, auth, run, after, now=now)
        self.pairing.on_change = self._pairing_changed
        self._ticket = 0
        self._timers = []
        self._previous = None
        self._row_at = None
        self._checking = False
        self.done = False

    # Welcome ----------------------------------------------------------------------------------------
    def _limited(self, run):
        """``run`` whose answer comes within WAIT_AT_MOST seconds: a call still going then counts as "can't reach
        Sharever" (its late answer is dropped), so no spinner turns longer than that. A lost connection also
        starts the reachability checks every OFFLINE_RETRY seconds, on every screen."""
        def limited(work, done):
            state = {"done": False, "cancel": None}

            def finish(result, error):
                if state["done"]:
                    return
                state["done"] = True
                if state["cancel"] is not None:
                    state["cancel"]()
                done(result, error)
                kind = getattr(error, "kind", None) or getattr(error, "code", None)
                if kind in LOST:
                    self._lost_connection()

            state["cancel"] = self.after(WAIT_AT_MOST, lambda: finish(None, AuthError("timeout", None,
                                                                                      operation_id())))
            run(work, finish)
        return limited

    def _lost_connection(self):
        """Sharever didn't answer: look again every OFFLINE_RETRY seconds until it does (Welcome shows it)."""
        if self.reachable is not False:
            self.reachable = False
            self.retry_at = self.now() + OFFLINE_RETRY
            self._later(OFFLINE_RETRY, lambda: self.reachable is False and self.check(), "offline")
            self.on_change()

    def _connection_back(self):
        """Sharever answers again: the "can't reach" lines go; what was typed stays, and nothing is sent again
        by itself (the player presses the button)."""
        for name in ("error", "create_error", "reset_error", "check_note", "username_error", "code_error",
                     "setup_error", "browser_error"):
            error = getattr(self, name, None)
            if error is not None and getattr(error, "code", "") in CONNECTION_CODES:
                setattr(self, name, None)

    def current_code(self):
        """The error code this screen shows now, for Need help? (Help opens at its article), or ""."""
        if self.screen == WELCOME:
            return "SV-AUTH-030" if self.reachable is False else ""
        names = {SIGN_IN: ("error",), CREATE: ("create_error",), RESET: ("reset_error",),
                 RESET_SENT: ("reset_error",), CHECK_EMAIL: ("code_error", "check_note"),
                 CHECK_STOPPED: ("check_note",), USERNAME: ("username_error",), SETTING_UP: ("setup_error",),
                 TEN_PCS: ("pcs_error",), EXPIRED: ("browser_error",), DENIED: ("browser_error",)}
        for name in names.get(self.screen, ()):
            code = getattr(getattr(self, name, None), "code", "")
            if code:
                return code
        return ""

    def start(self):
        self.check()

    def check(self):
        """Reach the sign-in service: it says whether Google is on, and whether Sharever can be reached."""
        if self._checking:
            return
        self._checking = True
        self.retry_at = None
        ticket = self._ticket
        auth = self.auth

        def done(settings, error):
            self._checking = False
            if ticket != self._ticket:
                return
            if error is None:
                if self.reachable is False:
                    self._connection_back()
                self.reachable, self.google = True, auth.google_enabled(settings)
            elif isinstance(error, AuthError) and error.kind in ("network", "timeout", "tls"):
                self.reachable, self.google = False, False
                self.retry_at = self.now() + OFFLINE_RETRY
                self._later(OFFLINE_RETRY, lambda: self.reachable is False and self.check(), "offline")
            else:   # it answered: Sharever is there, but Google's state can't be read, so its button stays hidden
                self.reachable, self.google = True, False
            self.on_change()

        self.run(lambda: auth.settings(), done)

    def seconds_to_retry(self):
        return None if self.retry_at is None else max(0, round(self.retry_at - self.now()))

    # Moving between screens -------------------------------------------------------------------------
    def go(self, screen):
        if screen == self.screen:
            return
        self.screen = screen
        self.on_change()

    def open_sign_in(self):
        if self.busy:
            return
        self.error = None if self.wait_until is None else self.error
        self._clear("reset_tick")
        self.go(SIGN_IN)

    def back(self):
        """Esc or Back: one step towards Welcome; anything waiting stops cleanly."""
        if self.screen == SIGN_IN:
            if self.busy:
                return
            self.banner = None
            self.go(WELCOME)
        elif self.screen == BROWSER:
            self.cancel_browser()
        elif self.screen in (EXPIRED, DENIED):
            self.go(SIGN_IN)
        elif self.screen in (SETTING_UP, TEN_PCS):
            self.cancel_setup()
        elif self.screen == CREATE:
            if not self.busy:
                self.go(WELCOME)
        elif self.screen in (CHECK_EMAIL, CHECK_STOPPED):
            self.use_another_email()
        elif self.screen == RESET:
            if not self.busy:
                self.reset_error = None
                self.go(SIGN_IN)
        elif self.screen == RESET_SENT:
            self.reset_error, self.reset_line = None, ""
            self.go(RESET)

    def create_account(self):
        """Create account: the form in the app (sign-in plan step 5)."""
        if self.busy:
            return False
        self.create_error = None
        self.go(CREATE)
        return True

    def open_terms(self):
        return self.open_url(SITE_ORIGIN + WEB_TERMS)

    def open_privacy(self):
        return self.open_url(SITE_ORIGIN + WEB_PRIVACY)

    def forgot_password(self):
        """Forgot password? Reset your password in the app (sign-in plan step 6). Round 1 sends a link; the new
        password is chosen on the page it opens, then the player signs in here."""
        if self.busy:
            return False
        self.reset_error, self.reset_line = None, ""
        self.go(RESET)
        return True

    def submit_reset(self, email):
        """Send reset link (or Enter). The answer is the same whether or not the address has an account."""
        if self.busy or self.screen not in (RESET, RESET_SENT):
            return False
        if self.screen == RESET_SENT and self.seconds_to_resend():
            return False
        email = email.strip() if email is not None else self.email
        self.email = email
        if not EMAIL.match(email):
            self.reset_error = SignInError("", error_for("invalid_email", "reset").text, "", "", "email")
            self.on_change()
            return False
        self.busy, self.reset_error, self.reset_line = True, None, ""
        self.on_change()
        ticket, auth, again = self._ticket, self.auth, self.screen == RESET_SENT

        def done(_, error):
            if ticket != self._ticket:
                return
            self.busy = False
            if error is not None:
                kind = error.kind if isinstance(error, AuthError) else "unknown"
                self.reset_error = error_for(kind, "reset", getattr(error, "op", None) or operation_id())
                self.on_change()
                return
            self.resend_at = self.now() + RESEND_AFTER
            self.reset_line = "A new link is on its way." if again else ""
            self.screen = RESET_SENT
            self._later(1, self._reset_tick, "reset_tick")
            self.on_change()

        self.run(lambda: auth.request_reset(email, redirect_to=RESET_REDIRECT), done)
        return True

    def resend_reset(self):
        return self.submit_reset(self.email)

    def _reset_tick(self):
        if self.screen == RESET_SENT and self.seconds_to_resend():
            self.on_change()
            self._later(1, self._reset_tick, "reset_tick")
        elif self.screen == RESET_SENT:
            self.on_change()

    # Sign in ----------------------------------------------------------------------------------------
    def waiting(self):
        """Seconds left on "Try again in 0:30", or 0."""
        if self.wait_until is None:
            return 0
        left = self.wait_until - self.now()
        return max(0, int(left + 0.999))

    def check_fields(self, email, password):
        """The error to show before sending, or None."""
        email = email.strip()
        if not EMAIL.match(email):
            return SignInError("SV-AUTH-007", error_for("invalid_email", "sign_in").text, "", "", "email")
        if not password:
            return SignInError("SV-AUTH-001", "Type your password.", "", "", "password")
        return None

    def submit(self, email, password):
        """The Sign in button (or Enter). A second press while sending, or during the countdown, does nothing."""
        if self.busy or self.waiting() or self.screen != SIGN_IN:
            return False
        self.email = email.strip()
        problem = self.check_fields(email, password)
        if problem is not None:
            self.error = problem
            self.on_change()
            return False
        self.busy, self.error = True, None
        self.on_change()
        ticket, auth, address = self._ticket, self.auth, self.email

        def done(session, error):
            if ticket != self._ticket:
                if session is not None:   # signed in after the window let go: end it on the service too
                    self.run(lambda: auth.sign_out(session), lambda *_: None)
                return
            self.busy = False
            if error is not None:
                if isinstance(error, AuthError) and error.kind == "email_not_confirmed":
                    self._wait_for_link(address, password, resend=True)   # SV-AUTH-002: Check your e-mail
                    return
                self._sign_in_failed(error, address)
                return
            self.failures = 0
            self._setting_up(session)

        self.run(lambda: auth.sign_in(address, password), done)
        return True

    def _sign_in_failed(self, error, address):
        kind = error.kind if isinstance(error, AuthError) else "unknown"
        op = getattr(error, "op", None) or operation_id()
        if kind == "invalid_credentials":
            self.failures += 1
            if self.failures >= TRIES:
                kind, self.failures = "rate_limited", 0
        if kind == "rate_limited":
            self._count_down(WAIT_AFTER_TRIES)
        if kind == "email_not_confirmed":   # "A new link is on its way."
            auth = self.auth
            self.run(lambda: auth.resend_confirmation(address), lambda *_: None)
        self.error = error_for(kind, "sign_in", op)
        self.on_change()

    def _count_down(self, seconds):
        self.wait_until = self.now() + seconds

        def tick():
            if self.wait_until is None:
                return
            if self.waiting() <= 0:
                self.wait_until = None
                self.on_change()
                return
            self.on_change()
            self._later(1, tick, "count")

        self._later(1, tick, "count")

    # Create account ---------------------------------------------------------------------------------
    def check_create_fields(self, name, email, password):
        """The error to show before sending, or None. These are Connect's own checks: no code goes with them
        (the field's words say what to change)."""
        name = name.strip()
        if not 1 <= len(name) <= NAME_MAX:
            return SignInError("", f"Type the name your friends see, 1 to {NAME_MAX} characters.", "", "", "name")
        if not EMAIL.match(email.strip()):
            return SignInError("", error_for("invalid_email", "sign_up").text, "", "", "email")
        if len(password) < MIN_PASSWORD:
            return SignInError("", f"Use at least {MIN_PASSWORD} characters.", "", "", "password")
        return None

    def submit_create(self, name, email, password):
        """Create account (or Enter). A second press while sending does nothing."""
        if self.busy or self.screen != CREATE:
            return False
        self.display_name, self.email = name.strip(), email.strip()
        problem = self.check_create_fields(name, email, password)
        if problem is not None:
            self.create_error = problem
            self.on_change()
            return False
        self.busy, self.create_error = True, None
        self.on_change()
        ticket, auth, address = self._ticket, self.auth, self.email

        def done(session, error):
            if ticket != self._ticket:
                if session is not None:
                    self.run(lambda: auth.sign_out(session), lambda *_: None)
                return
            self.busy = False
            if error is not None:
                kind = error.kind if isinstance(error, AuthError) else "unknown"
                op = getattr(error, "op", None) or operation_id()
                self.create_error = error_for(kind, "sign_up", op, min_password=MIN_PASSWORD)
                self.on_change()
                return
            self.created = True
            if session is not None:   # no e-mail check on the service: straight on
                self._setting_up(session)
                return
            self._wait_for_link(address, password)

        self.run(lambda: auth.sign_up(address, password), done)   # an e-mail code, no link: nothing to land on
        return True

    # Check your e-mail ------------------------------------------------------------------------------
    def _wait_for_link(self, address, password, resend=False):
        """Wait (at most CHECK_FOR) for the link in the e-mail to be opened. Round 1 holds the password in
        memory for that long and signs in now and then; with code entry the code is the proof, nothing is held."""
        self.email = address
        self.screen, self.check_note, self.check_line, self.code_error = CHECK_EMAIL, None, "", None
        now = self.now()
        self.check_until, self.resend_at, self.code_sent_at = now + CHECK_FOR, now + RESEND_AFTER, now
        if not self.code_entry:
            self._secret = password
            self._later(CONFIRM_EVERY, self._look, "confirm")
        self._later(CHECK_FOR, self._stop_waiting, "check_for")
        self._later(1, self._check_tick, "check_tick")
        if resend:
            auth = self.auth
            self.run(lambda: auth.resend_confirmation(address), lambda *_: None)
        self.on_change()

    def _check_tick(self):
        if self.screen == CHECK_EMAIL:
            self.on_change()
            self._later(1, self._check_tick, "check_tick")

    def seconds_to_resend(self):
        if self.resend_at is None:
            return 0
        return max(0, int(self.resend_at - self.now() + 0.999))

    def _look(self):
        self.check_link(manual=False)

    def check_link(self, manual=True):
        """Link opened (or the quiet look every CONFIRM_EVERY seconds): sign in with the held password;
        it works once the e-mail is confirmed."""
        if self.screen != CHECK_EMAIL or self._secret is None or self.confirming:
            return False
        self.confirming = True
        if manual:
            self.check_line, self.check_note = "", None
            self.on_change()
        ticket, auth, address, password = self._ticket, self.auth, self.email, self._secret

        def done(session, error):
            if ticket != self._ticket:
                if session is not None:
                    self.run(lambda: auth.sign_out(session), lambda *_: None)
                return
            self.confirming = False
            if self.screen != CHECK_EMAIL:
                return
            if error is None:
                self._leave_check()
                self._setting_up(session)
                return
            kind = error.kind if isinstance(error, AuthError) else "unknown"
            wait = CONFIRM_EVERY
            if kind == "email_not_confirmed":
                if manual:
                    self.check_line = "Not confirmed yet. Open the newest e-mail from Sharever and press its link."
            elif kind == "rate_limited":
                wait = CONFIRM_EVERY * 2
            elif kind == "invalid_credentials":   # the account or its password changed meanwhile: sign in
                self._stop_waiting()
                return
            else:
                self.check_note = error_for(kind, "sign_in", getattr(error, "op", None) or operation_id())
            self._later(wait, self._look, "confirm")
            self.on_change()

        self._clear("confirm")
        self.run(lambda: auth.sign_in(address, password), done)
        return True

    def resend(self):
        """Send it again (after RESEND_AFTER), or Send a new link / code."""
        if self.seconds_to_resend() and self.screen == CHECK_EMAIL:
            return False
        auth, address, ticket = self.auth, self.email, self._ticket
        self.resend_at = self.now() + RESEND_AFTER
        self.check_note, self.code_error = None, None
        self.check_line = "A new link is on its way." if not self.code_entry else "A new code is on its way."

        def done(_, error):
            if ticket != self._ticket:
                return
            if error is None:
                self.code_sent_at = self.now()
            else:
                kind = error.kind if isinstance(error, AuthError) else "unknown"
                self.check_line = ""
                self.check_note = error_for(kind, "sign_up", getattr(error, "op", None) or operation_id())
            self.on_change()

        self.run(lambda: auth.resend_confirmation(address), done)
        self.on_change()
        return True

    def use_another_email(self):
        """Back to Create account with the name and e-mail kept; nothing keeps waiting."""
        self._leave_check()
        self.create_error = None
        self.go(CREATE)

    def _leave_check(self):
        self._secret = None
        self.confirming = False
        self.check_until = self.resend_at = None
        self.check_note, self.check_line, self.code_error = None, "", None
        self._ticket += 1
        self._clear("confirm", "check_for", "check_tick")

    def _stop_waiting(self):
        """After CHECK_FOR: stop waiting and let go of the password; Sign in takes over (A2)."""
        if self.screen != CHECK_EMAIL:
            return
        self._leave_check()
        self.go(CHECK_STOPPED)

    def submit_code(self, code):
        """Round 2 (CODE_ENTRY): the six digits from the e-mail, sent with the service's verify call."""
        code = "".join(ch for ch in code if ch.isdigit())
        if not self.code_entry or self.screen != CHECK_EMAIL or self.busy or len(code) != CODE_DIGITS:
            return False
        self.busy, self.code_error = True, None
        self.on_change()
        ticket, auth, address = self._ticket, self.auth, self.email
        sent_at = self.code_sent_at

        def done(session, error):
            if ticket != self._ticket:
                if session is not None:
                    self.run(lambda: auth.sign_out(session), lambda *_: None)
                return
            self.busy = False
            if error is None:
                self._leave_check()
                self._setting_up(session)
                return
            kind = error.kind if isinstance(error, AuthError) else "unknown"
            op = getattr(error, "op", None) or operation_id()
            if kind in ("code_invalid", "code_expired"):
                old = sent_at is not None and self.now() - sent_at >= CODE_LIFETIME
                code_ = "SV-AUTH-014" if kind == "code_expired" or old else "SV-AUTH-013"
                text, action, _, field = _words(code_)
                self.code_error = SignInError(code_, text, action, "", field)
            else:
                self.code_error = error_for(kind, "sign_up", op)
            self.on_change()

        self.run(lambda: auth.verify_signup_code(address, code), done)
        return True

    # Choose your username ---------------------------------------------------------------------------
    @staticmethod
    def suggest(name):
        """A username from the display name: lowercase, spaces to _, only a to z, 0 to 9 and _."""
        import unicodedata
        plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii").lower()
        plain = re.sub(r"[\s\-.]+", "_", plain.strip())
        plain = re.sub(r"[^a-z0-9_]", "", plain).strip("_")[:20]
        return plain if HANDLE.match(plain) else ""

    def submit_username(self, value):
        value = value.strip().lower()
        if self.screen != USERNAME or self.username_busy or self.account is None:
            return False
        if not HANDLE.match(value):
            text, action, _, field = _words("SV-AUTH-041")
            self.username_error = SignInError("SV-AUTH-041", text, action, "", field)
            self.on_change()
            return False
        self.username_busy, self.username_error = True, None
        self.on_change()
        ticket, account = self._ticket, self.account
        name = self.display_name if self.created else None

        def done(_, error):
            if ticket != self._ticket:
                return
            self.username_busy = False
            if error is None:
                tell_name(self.device, name)
                self._finished()
                return
            code = PROFILE_ERRORS.get(getattr(error, "code", ""), "SV-AUTH-033")
            text, action, _, field = _words(code)
            op = operation_id() if code == "SV-AUTH-033" else ""
            words = error_registry.fill(text, {"minutes": 10, "op": error_registry.short_op(op)})
            self.username_error = SignInError(code, words, action, op if "{op}" in text else "", field)
            self.on_change()

        self.run(lambda: account.set_profile(handle=value, display_name=name), done)
        return True

    def username_edited(self):
        """The field changed: its error goes, and Continue can be pressed again."""
        if self.username_error is not None:
            self.username_error = None
            self.on_change()

    def _ready(self):
        """The PC is linked. An account without a username chooses one first (it's how friends find it);
        if the profile can't be read, Home comes anyway and Friends asks later."""
        if self.account is None:
            self._finished()
            return
        ticket, account = self._ticket, self.account

        def done(profile, error):
            if ticket != self._ticket:
                return
            handle = profile.get("handle") if isinstance(profile, dict) else None
            if error is not None or (isinstance(handle, str) and handle):
                if error is None and self.created and self.display_name:
                    name = self.display_name
                    self.run(lambda: account.set_profile(display_name=name),
                             lambda _, failed: failed is None and tell_name(self.device, name))
                self._finished()
                return
            shown = profile.get("displayName") if isinstance(profile, dict) else ""
            self.suggested = self.suggest(self.display_name or (shown if isinstance(shown, str) else ""))
            self.username_error = None
            self.screen = USERNAME
            self.on_change()

        self.run(lambda: account.profile(), done)

    def _finished(self):
        if not self.done:
            self.done = True
            self._unhook()
            self.on_done()

    # Setting up this PC -----------------------------------------------------------------------------
    def _setting_up(self, session):
        self.screen, self.rows, self.setup_error, self.slow, self.pcs_error = SETTING_UP, 1, None, False, None
        self._row_at = self.now()
        self.on_change()
        self.pairing.start(session)

    def _pairing_changed(self, state):
        if self.screen not in (SETTING_UP, TEN_PCS):
            return
        if state == PAIRED:
            self._linked()
        elif state == PAIRING_FAILED:
            error = self.pairing.error
            if error.code == "SV-AUTH-021":
                self.pcs_error, self.screen = error, TEN_PCS
            else:
                self.setup_error, self.screen = error, SETTING_UP
            self.on_change()
        else:
            if self.pairing.slow != self.slow:
                self.slow = self.pairing.slow
            self.on_change()

    def _linked(self):
        """Tick "Linking", then "Ready", each row at least ROW_AT_LEAST on screen, then Home."""
        self.screen, self.setup_error, self.pcs_error = SETTING_UP, None, None
        shown = self.now() - (self._row_at or self.now())
        ticket = self._ticket

        def ready():
            if ticket == self._ticket:
                self.rows, self._row_at = 3, self.now()
                self.on_change()
                self._later(ROW_AT_LEAST + DONE_PAUSE, finish, "done")

        def linking():
            if ticket == self._ticket:
                self.rows, self._row_at = 2, self.now()
                self.on_change()
                self._later(ROW_AT_LEAST, ready, "ready")

        def finish():
            if ticket == self._ticket and not self.done:
                self._ready()

        self._later(max(0.0, ROW_AT_LEAST - shown), linking, "linking")

    def retry_setup(self):
        """"Try again" after SV-AUTH-020/026, or after removing a PC: no password while the session lasts."""
        if self.pairing.retry():
            self.setup_error, self.pcs_error, self.slow, self.screen = None, None, False, SETTING_UP
            self._row_at = self.now()
            self.on_change()
            return True
        self.setup_error = self.pcs_error = None
        self.error = None
        self.go(SIGN_IN)   # the session ran out: sign in again
        return False

    def cancel_setup(self):
        self.pairing.cancel()
        self._ticket += 1
        self._clear("linking", "ready", "done")
        self.rows, self.setup_error, self.pcs_error, self.slow = 0, None, None, False
        self.go(SIGN_IN)

    def open_pcs_page(self):
        from . import link_path
        return self.open_url(SITE_ORIGIN + link_path())

    # Finish in your browser (Google) ---------------------------------------------------------------
    def approve_url(self):
        from . import link_path
        return SITE_ORIGIN + link_path(self.code)

    def google_route(self):
        """Continue with Google: this PC asks for a code, the website (signed in with Google) approves it."""
        if self.screen == BROWSER or self.busy:
            return False
        if self.screen in (WELCOME, SIGN_IN):
            self.came_from = self.screen
        self.browser_error = None
        self.code, self.deadline, self.open_failed = None, None, False
        self._hook()
        self.device.begin_pairing()
        if self.device.connection.state is not ConnectionState.WAITING:
            self._browser_ended()   # pair/start couldn't go out (waiting out a rate limit)
        return True

    def open_page_again(self):
        self.open_failed = not self.open_url(self.approve_url())
        self.on_change()

    def seconds_left(self):
        return None if self.deadline is None else max(0, int(self.deadline - self.now() + 0.999))

    def cancel_browser(self):
        self._unhook()
        if self.device.connection.state is ConnectionState.WAITING:
            self.device.cancel_pairing()
        self.code = self.deadline = None
        self.go(self.came_from)

    def _hook(self):
        if self._previous is None:
            self._previous = self.device.on_change
            self.device.on_change = self._device_changed

    def _unhook(self):
        if self._previous is not None:
            self.device.on_change = self._previous
            self._previous = None

    def _device_changed(self, connection):
        if self._previous is not None:
            self._previous(connection)
        state = connection.state
        if state is ConnectionState.WAITING and connection.code and self.code is None:
            self.code = connection.code
            pending = getattr(self.device, "_pairing", None)
            self.deadline = getattr(pending, "deadline", self.now() + 600)
            self.screen = BROWSER
            self.open_failed = not self.open_url(self.approve_url())
            self.on_change()
            self._browser_tick()
        elif state in (ConnectionState.LOST, ConnectionState.CONNECTED) and self.device.has_key:
            if self.screen == BROWSER:
                self._unhook()
                self.code = self.deadline = None
                self.screen, self.rows, self._row_at = SETTING_UP, 2, self.now()
                self.on_change()
                self._linked_from_browser()
        elif state in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT):
            self._browser_ended()

    def _browser_tick(self):
        if self.screen == BROWSER and self.deadline is not None:
            self.on_change()
            self._later(1, self._browser_tick, "browser")

    def _linked_from_browser(self):
        ticket = self._ticket

        def finish():
            if ticket == self._ticket and not self.done:
                self._ready()

        def ready():
            if ticket == self._ticket:
                self.rows = 3
                self.on_change()
                self._later(ROW_AT_LEAST + DONE_PAUSE, finish, "done")

        self._later(ROW_AT_LEAST, ready, "ready")

    def _browser_ended(self):
        reason = self.device.pairing_failure
        if reason == "cancelled":
            return
        self._unhook()
        was_waiting = self.code is not None
        expired = self.deadline is not None and self.now() >= self.deadline - 1
        self.code = None
        self._clear("browser")
        if reason == "expired" or (reason == "refused" and expired):
            self.browser_error, self.screen = SignInError("SV-AUTH-022", *_words("SV-AUTH-022")), EXPIRED
        elif reason == "refused" and was_waiting:
            self.browser_error, self.screen = SignInError("SV-AUTH-023", *_words("SV-AUTH-023")), DENIED
        else:
            minutes = None
            kind = {"start_rate_limited": "start_rate_limited"}.get(reason, "unknown")
            if kind == "start_rate_limited":
                minutes = max(1, round((getattr(self.device, "pairing_retry_after", 0) or 60) / 60))
            self.error = error_for(kind, "pairing", operation_id(), minutes=minutes)
            self.screen = SIGN_IN   # the error shows on the form, with the Google button to try again
            self.browser_error = self.error
        self.deadline = None
        self.on_change()

    # Closing ----------------------------------------------------------------------------------------
    def close(self):
        """The window closing or Connect quitting mid-way: nothing half-done stays."""
        self._ticket += 1
        self._clear()
        self._secret = None
        self.pairing.cancel()
        if self._previous is not None:
            self._unhook()
            if self.device.connection.state is ConnectionState.WAITING:
                self.device.cancel_pairing()
        self.busy = False

    # Timers -----------------------------------------------------------------------------------------
    def _later(self, seconds, action, name):
        self._clear(name)
        cancel = self.after(seconds, action)
        self._timers.append((name, cancel))

    def _clear(self, *names):
        keep = []
        for name, cancel in self._timers:
            if names and name not in names:
                keep.append((name, cancel))
                continue
            try:
                cancel()
            except Exception:   # noqa: BLE001 - one that already ran
                pass
        self._timers = keep


def _words(code):
    from .signin_errors import WORDS
    text, action, field = WORDS[code]
    return text, action, "", field
