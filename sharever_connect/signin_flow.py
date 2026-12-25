"""The first screens' state, without Qt: pick a name and play.

This PC is the key. Start asks sharever.app for a pairing, makes the account under the typed name with it, and the key
comes back to this PC only (device_session, saved with Windows' own encryption). An account that already exists is
opened from another PC, with a code sent to its backup e-mail, or, for the older accounts, with Google in the browser.
There is no password.

The screens (views/signin.py) draw what this holds and call its methods; it calls ``on_change()`` after every change
and ``on_done()`` once this PC has its key. Network work goes through ``run(work, done)`` (a worker thread,
``done(result, error)`` back on the UI thread) and timers through ``after(seconds, callback)``, which returns a cancel
function. Nothing typed is sent before a button is pressed, and no code is written anywhere."""

from __future__ import annotations

import re
import time
import unicodedata

from . import SITE_ORIGIN, link_path
from .account_service import operation_id
from .device_session import ConnectionState
from .signin_errors import error_for
from .social import SocialError

WELCOME, EXISTING, OTHER_PC, EMAIL, CODE = "welcome", "existing", "other_pc", "email", "code"
SETTING_UP, TEN_PCS, USERNAME, BROWSER, STOPPED = "setting_up", "ten_pcs", "username", "browser", "stopped"

KEY_RETRY = 5          # seconds between the looks at a key Windows couldn't open
OFFLINE_RETRY = 10     # seconds between the looks while Sharever can't be reached
WAIT_AT_MOST = 15      # seconds a call may keep a spinner going; then it counts as "can't reach Sharever"
SHOWN_AT_LEAST = 0.6   # the setting-up mark turns at least this long
DONE_PAUSE = 0.5       # its tick, then Home
SLOW_AFTER = 10        # "This is taking longer than usual."
RESEND_AFTER = 60      # "Send a new code in 0:42"
CODE_DIGITS = 8
RENEW_CODES = 3        # an unused code for the other PC is replaced this many times (40 minutes), then it stops
WEB_TERMS = "/terms"
WEB_PRIVACY = "/privacy"
NAME = re.compile(r"[A-Za-z0-9_]{3,20}\Z")
NAME_MAX = 20
ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+\Z")
CONNECTION_CODES = ("SV-AUTH-030", "SV-AUTH-031", "SV-AUTH-032")
LOST = ("network", "tls", "server_error")

BANNERS = {
    "removed": "This PC was removed from your account.",
    "expired": "This PC was away for a long time, so it was signed out to keep your account safe.",
    "unreadable": "Windows couldn't open this PC's key. Connect keeps trying.",
}


def tidy_name(words):
    """What the name field keeps of what was typed: accents become plain letters, a space, dash or dot an underscore,
    anything else goes."""
    plain = unicodedata.normalize("NFKD", words or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9_]", "", re.sub(r"[\s\-.]", "_", plain))[:NAME_MAX]


def tell_name(device, name):
    """A name was just saved: the sidebar and everything else that shows it takes it now, not at the next
    heartbeat's answer. ``device``: the device session."""
    saved = getattr(device, "name_saved", None)
    if name and callable(saved):
        saved(name)


class SignInFlow:
    def __init__(self, service, device, run, after, *, now=time.monotonic, open_url=lambda url: True, reason=None,
                 account=None):
        self.service, self.device, self.after, self.now = service, device, after, now
        self.run = self._limited(run)
        self.account = account          # account/profile and profile-set with this PC's key, or None
        self.open_url = open_url
        self.on_change = lambda: None
        self.on_done = lambda: None
        self.banner = BANNERS.get(reason)
        self.locked = reason == "unreadable"   # the key is on this PC and may open again: looked at every KEY_RETRY
        self.screen = EXISTING if self.banner else WELCOME
        self.reachable = None           # None while checking, then True or False
        self.names = None               # False: sharever.app can't make accounts by name yet, only Google works
        self.retry_at = None
        self.busy = False
        self.error = None               # the SignInError this screen shows
        self.name = ""                  # kept when going back or after an error
        self.suggestion = ""            # a free name the server offers instead of a taken one
        self.email = ""
        self.resend_at = None
        self.note = ""                  # "A new code is on its way."
        self.code = None                # the code this PC shows (Use your other PC, Google)
        self.deadline = None
        self.open_failed = False
        self.pcs = ()                   # the account's PCs when it already has ten
        self.ready = False              # Setting up: the tick
        self.slow = False
        self.done = False
        self.created = False
        self._mail_code = None          # the typed code while a PC is chosen to go (memory only)
        self._came_from = WELCOME       # where a failed set-up goes back to
        self._then = None               # what to do once this PC's pairing is there
        self._renewed = 0
        self._google = False            # the way STOPPED tries again
        self._previous = None
        self._ticket = 0
        self._timers = []
        self._shown_at = None
        self._checking = False

    # Reaching Sharever --------------------------------------------------------------------------------
    def _limited(self, run):
        """``run`` whose answer comes within WAIT_AT_MOST seconds: a call still going then counts as "can't reach
        Sharever" (its late answer is dropped)."""
        def limited(work, done):
            state = {"done": False, "cancel": None}

            def finish(result, error):
                if state["done"]:
                    return
                state["done"] = True
                if state["cancel"] is not None:
                    state["cancel"]()
                done(result, error)
                if getattr(error, "code", None) in LOST:
                    self._lost_connection()

            state["cancel"] = self.after(WAIT_AT_MOST, lambda: finish(None, SocialError("network")))
            run(work, finish)
        return limited

    def _lost_connection(self):
        if self.done:
            return
        self.reachable = False
        self.retry_at = self.now() + OFFLINE_RETRY
        self._later(OFFLINE_RETRY, self.check, "offline")
        self.on_change()

    def start(self):
        self.check()
        if self.locked:
            self._later(KEY_RETRY, self._look_for_key, "key")

    def _look_for_key(self):
        if not self.done and not self.device.has_key and (self.busy or not self._key_back()):
            self._later(KEY_RETRY, self._look_for_key, "key")

    def check(self):
        """Whether sharever.app answers; while it doesn't, again every OFFLINE_RETRY seconds."""
        if self._checking or self.done:
            return
        self._checking, self.retry_at = True, None

        def done(names, error):
            self._checking = False
            if error is None:
                self.reachable = True
                self._names_ready(names)
                if self.error is not None and self.error.code in CONNECTION_CODES:
                    self.error = None   # what was typed stays; nothing is sent again by itself
                self.on_change()

        self.run(self.service.reach, done)

    def _names_ready(self, ready):
        """Until sharever.app has accounts by name, the one way in is Google, on the second screen."""
        self.names = ready
        if not ready and self.screen == WELCOME and not self.busy:
            self.screen, self.error, self.suggestion = EXISTING, None, ""

    def seconds_to_retry(self):
        return None if self.retry_at is None else max(0, round(self.retry_at - self.now()))

    def current_code(self):
        """The error code this screen shows now, for Need help?, or ""."""
        if self.error is not None:
            return self.error.code
        return "SV-AUTH-030" if self.screen == WELCOME and self.reachable is False else ""

    # Moving between screens ---------------------------------------------------------------------------
    def go(self, screen):
        self.screen, self.error, self.note = screen, None, ""
        self.on_change()

    def open_existing(self):
        if not self.busy:
            self.go(EXISTING)

    def open_email(self):
        if not self.busy:
            self.go(EMAIL)

    def back(self):
        """Esc or Back: one step towards the first screen; anything waiting stops cleanly."""
        if self.screen == WELCOME or (self.busy and self.screen != SETTING_UP) or self.device.has_key:
            return False
        if self.screen == EXISTING and self.names is False:
            return False
        to = {EXISTING: WELCOME, OTHER_PC: EXISTING, EMAIL: EXISTING, BROWSER: EXISTING, STOPPED: EXISTING,
              CODE: EMAIL, TEN_PCS: EXISTING, SETTING_UP: self._came_from}.get(self.screen)
        if to is None:   # Pick a name: this PC is signed in already, there is nothing to go back to
            return False
        if self.screen == EXISTING:
            self.banner = None
        self._stop()
        self.go(to)
        return True

    back_one = back

    def _stop(self):
        """Let go of whatever is under way: late answers, timers and an unfinished pairing."""
        self._ticket += 1
        self._clear("shown", "slow", "tick", "done")
        self._mail_code, self._then, self.busy, self.slow, self.pcs = None, None, False, False, ()
        self.created = False   # an account opened after this isn't the one that was being made
        self.code = self.deadline = self.resend_at = None
        self._unhook()
        if self.device.connection.state is ConnectionState.WAITING:
            self.device.cancel_pairing()

    def open_terms(self):
        return self.open_url(SITE_ORIGIN + WEB_TERMS)

    def open_privacy(self):
        return self.open_url(SITE_ORIGIN + WEB_PRIVACY)

    def edited(self):
        """The field changed: its error goes."""
        if self.error is not None or self.suggestion:
            self.error, self.suggestion = None, ""
            self.on_change()

    def _fail(self, error, operation):
        kind = getattr(error, "code", "") if isinstance(error, SocialError) else "unknown"
        self.error = error_for(kind, operation, operation_id())

    # This PC's pairing --------------------------------------------------------------------------------
    def _with_pairing(self, then, fresh=False):
        """Call ``then(pairing)`` once sharever.app has given this PC a pairing: the one it waits with, or, when there
        is none or ``fresh`` is asked for, a new one."""
        if self._key_back():
            return
        self._then = then
        pairing = self.device.pairing
        if pairing is not None and not fresh:
            self._hook()
            self._take_pairing()
            return
        self._unhook()
        if self.device.connection.state is ConnectionState.WAITING:
            self.device.cancel_pairing()
        self._hook()
        self.device.begin_pairing()
        if self._then is not None and self.device.connection.state is not ConnectionState.WAITING:
            self._pairing_ended()   # it couldn't even go out (waiting out a rate limit)

    def _key_back(self):
        """The key this PC couldn't open at start opens now: it is signed in, and nothing new is made."""
        if not self.device.find_key():
            return False
        self._came_from, self.banner, self.locked = EXISTING, None, False
        self._show_set_up()
        self._linked()
        return True

    def _take_pairing(self):
        then, self._then = self._then, None
        if then is not None:
            then(self.device.pairing)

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
        if self.done:
            return
        state = connection.state
        if state is ConnectionState.WAITING:
            if connection.code and self._then is not None:
                self._take_pairing()
        elif self.device.has_key:
            self._linked()   # whichever screen shows: the key is here (also after an answer that got lost)
        elif state in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT):
            self._pairing_ended()

    def _pairing_ended(self):
        reason = self.device.pairing_failure
        if reason == "cancelled":
            return
        expired = reason == "expired" or (self.deadline is not None and self.now() >= self.deadline - 1)
        self._unhook()
        self._ticket += 1
        self._then, self.busy = None, False
        if self.screen == OTHER_PC and expired and self._renewed < RENEW_CODES:
            self._renewed += 1
            self._show_code()
            return
        self.code = self.deadline = None
        self._clear("tick", "slow", "shown")
        if self.screen in (OTHER_PC, BROWSER) and (expired or reason == "refused"):
            self.error = error_for("pairing_expired" if expired else "pairing_refused", "pairing")
            self.screen = STOPPED
        elif self.screen in (CODE, TEN_PCS):
            self._mail_code, self.resend_at, self.screen = None, None, CODE
            self.error = error_for("code_expired", "send_code")
        else:
            minutes = None
            if reason == "start_rate_limited":
                minutes = max(1, round((getattr(self.device, "pairing_retry_after", 0) or 60) / 60))
            self.error = error_for(reason or "failed", "pairing", operation_id(), minutes=minutes)
        self.on_change()

    # A new account ------------------------------------------------------------------------------------
    def submit_name(self, name):
        """Start: the account under ``name``, with this PC as its key. Pressing again after a lost answer goes on with
        the same pairing, so it can't make two accounts."""
        if self.busy or self.screen != WELCOME:
            return False
        self.name = tidy_name(name)
        self.suggestion = ""
        if not NAME.match(self.name):
            self.error = error_for("invalid_name", "create")
            self.on_change()
            return False
        if self._key_back():
            return True
        if not self.device.can_keep_key():
            self.error = error_for("save_failed", "pairing")
            self.on_change()
            return False
        self.busy, self.error = True, None
        self.on_change()
        self._create(again=True)
        return True

    def _create(self, again):
        service, name = self.service, self.name

        def ask(pairing):
            ticket = self._ticket

            def done(_result, error):
                if ticket != self._ticket or self.done or self.device.has_key:
                    return
                if error is None:
                    self.created = True
                    self._set_up(WELCOME)
                    return
                if error.code == "invalid_grant" and again:   # the pairing ran out while the name was typed
                    self._create(again=False)
                    return
                self.busy = False
                if error.code in ("unauthorized", "not_found"):   # Start was pressed before the first look's answer
                    self._names_ready(False)
                    self.on_change()
                    return
                self.suggestion = tidy_name(getattr(error, "suggestion", ""))
                self._fail(error, "create")
                self.on_change()

            self.run(lambda: service.create(pairing, name), done)

        self._with_pairing(ask, fresh=not again)

    # An account that exists: another PC ---------------------------------------------------------------
    def use_other_pc(self):
        """This PC shows a code; the player types it on a PC that is signed in (Settings, PCs, Add a PC)."""
        if self.busy or self.screen not in (EXISTING, STOPPED, OTHER_PC):
            return False
        self._renewed, self._google = 0, False
        self.code = self.deadline = None
        self.go(OTHER_PC)
        self._show_code()
        return True

    def _show_code(self):
        def show(pairing):
            self.code, self.deadline = pairing.code, pairing.deadline
            self.on_change()

        self._with_pairing(show, fresh=True)

    # The backup e-mail --------------------------------------------------------------------------------
    def submit_email(self, email):
        if self.busy or self.screen != EMAIL:
            return False
        self.email = (email or "").strip()
        if not ADDRESS.match(self.email):
            self.error = error_for("invalid_email", "send_code")
            self.on_change()
            return False
        return self._send_code()

    def resend(self):
        """Send a new code, a minute after the last one."""
        if self.busy or self.screen != CODE or self.seconds_to_resend():
            return False
        return self._send_code()

    def _send_code(self):
        """Each code belongs to a pairing of its own: both live ten minutes, and an older code stops working."""
        self.busy, self.error, self.note = True, None, ""
        self.on_change()
        service, email, again = self.service, self.email, self.screen == CODE

        def ask(pairing):
            ticket = self._ticket

            def done(_result, error):
                if ticket != self._ticket:
                    return
                self.busy = False
                if error is not None:
                    self._fail(error, "send_code")
                    self.on_change()
                    return
                self.screen, self.resend_at = CODE, self.now() + RESEND_AFTER
                self.note = "A new code is on its way." if again else ""
                self._tick()

            self.run(lambda: service.enter(pairing, email), done)

        self._with_pairing(ask, fresh=True)
        return True

    def seconds_to_resend(self):
        return 0 if self.resend_at is None else max(0, int(self.resend_at - self.now() + 0.999))

    def _tick(self):
        """Once a second while a countdown shows."""
        self.on_change()
        if self.screen == CODE and self.seconds_to_resend():
            self._later(1, self._tick, "tick")

    def submit_code(self, code, remove=None):
        """The digits from the e-mail; ``remove``: the PC that makes room on a full account."""
        code = "".join(ch for ch in code or "" if ch.isdigit())
        if self.busy or self.screen not in (CODE, TEN_PCS) or len(code) != CODE_DIGITS:
            return False
        pairing = self.device.pairing
        if pairing is None:
            self.error = error_for("code_expired", "enter")
            self.on_change()
            return False
        self.busy, self.error, self.note = True, None, ""
        self.on_change()
        ticket, service = self._ticket, self.service

        def done(_result, error):
            if ticket != self._ticket or self.done or self.device.has_key:
                return
            self.busy = False
            if error is None:
                self._mail_code = None
                self._set_up(EXISTING)
                return
            if error.code == "limit_reached":
                self._mail_code, self.pcs, self.screen = code, getattr(error, "devices", ()), TEN_PCS
                self.on_change()
                return
            if error.code in ("invalid_grant", "code_expired"):
                self._mail_code, self.screen, self.resend_at = None, CODE, None
                self.error = error_for("code_expired", "enter")
            else:
                self._fail(error, "enter")
            self.on_change()

        self.run(lambda: service.enter_code(pairing, code, remove), done)
        return True

    def remove_and_enter(self, device_id):
        """A full account: this PC goes, and the new one comes in with the same code."""
        return self.submit_code(self._mail_code, remove=device_id) if self.screen == TEN_PCS else False

    # Google, for the older accounts -------------------------------------------------------------------
    def approve_url(self):
        return SITE_ORIGIN + link_path(self.code)

    def google_route(self):
        """The website, signed in with Google, lets this PC in."""
        if self.busy or self.screen not in (EXISTING, STOPPED):
            return False
        self.busy, self.error, self._google = True, None, True
        self.on_change()

        def show(pairing):
            self.busy = False
            self.code, self.deadline, self.screen = pairing.code, pairing.deadline, BROWSER
            self.open_failed = not self.open_url(self.approve_url())
            self.on_change()

        self._with_pairing(show, fresh=True)
        return True

    def try_again(self):
        """The button beside a failed step: the same step once more, or back to where it began."""
        if self.screen == OTHER_PC or (self.screen == STOPPED and not self._google):
            return self.use_other_pc()
        if self.screen == STOPPED:
            return self.google_route()
        return self.back()

    def open_page_again(self):
        self.open_failed = not self.open_url(self.approve_url())
        self.on_change()

    # Setting up this PC -------------------------------------------------------------------------------
    def _set_up(self, came_from):
        """sharever.app said yes: fetch the key now instead of at the next look."""
        self._came_from = came_from
        self._show_set_up()
        self._later(SLOW_AFTER, self._slow, "slow")
        self.device.poll_now()

    def _show_set_up(self):
        self.screen, self.busy, self.error, self.ready, self.slow = SETTING_UP, True, None, False, False
        self._shown_at = self.now()
        self.on_change()

    def _slow(self):
        self.slow = True
        self.on_change()

    def _linked(self):
        """The key is saved: the mark's tick, then Home."""
        self._unhook()
        self._ticket += 1
        self._then = self._mail_code = self.code = self.deadline = None
        self._clear("slow", "tick")
        if self.screen == WELCOME:
            self.created = True   # Start's answer was lost, but the account and its key are here
        if self.screen != SETTING_UP:
            self._show_set_up()
        if self.created:
            tell_name(self.device, self.name)
        self._later(max(0.0, SHOWN_AT_LEAST - (self.now() - self._shown_at)), self._look_at_name, "shown")

    def _look_at_name(self):
        """An older account that never chose a name picks one first; if the profile can't be read, Home comes anyway."""
        if self.created or self.account is None:
            self._tick_mark()
            return
        ticket = self._ticket

        def done(profile, error):
            if ticket != self._ticket:
                return
            handle = profile.get("handle") if isinstance(profile, dict) else None
            if error is not None or (isinstance(handle, str) and handle):
                self._tick_mark()
                return
            self.busy = False
            self.go(USERNAME)

        self.run(self.account.profile, done)

    def submit_username(self, name):
        """Pick a name, for an account that has none: one name, shown and searched the same."""
        if self.busy or self.screen != USERNAME or self.account is None:
            return False
        self.name = tidy_name(name)
        if not NAME.match(self.name):
            self.error = error_for("invalid_name", "profile")
            self.on_change()
            return False
        self.busy, self.error = True, None
        self.on_change()
        ticket, account, name = self._ticket, self.account, self.name

        def done(_result, error):
            if ticket != self._ticket:
                return
            if error is not None:
                self.busy = False
                self._fail(error, "profile")
                self.on_change()
                return
            tell_name(self.device, name)
            self._show_set_up()
            self._later(SHOWN_AT_LEAST, self._tick_mark, "shown")

        self.run(lambda: account.set_profile(handle=name.lower(), display_name=name), done)
        return True

    def _tick_mark(self):
        self.ready = True
        self.on_change()
        self._later(DONE_PAUSE, self._finished, "done")

    def _finished(self):
        if not self.done:
            self.done = True
            self._unhook()
            self._clear()
            self.on_done()

    # Closing ------------------------------------------------------------------------------------------
    def close(self):
        """The window closing or Connect quitting mid-way: nothing half-done stays."""
        if not self.done:
            self._stop()
        self._clear()

    # Timers -------------------------------------------------------------------------------------------
    def _later(self, seconds, action, name):
        self._clear(name)
        self._timers.append((name, self.after(seconds, action)))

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
