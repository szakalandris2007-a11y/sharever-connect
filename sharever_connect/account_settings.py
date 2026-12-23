"""Settings > Account and PCs (sign-in plan step 7), apart from the screen: the display name and username, the
PCs on the account with Remove and its guards, signing this PC out with the SV-AUTH-050/051 cases, changing the
password and the e-mail, and the new-PC toast.

The name, username and PCs go through sharever.app with this PC's key. Changing the password or the e-mail needs a
fresh sign-in: the session it gives lives in memory only, for that one change, and is signed out right after. In
round 1 Connect doesn't know the account's e-mail (the key doesn't give it out), so both changes ask for it.

Signing out tells sharever.app first (devices/revoke for this PC), then forgets only the key: saves, server files
and settings stay on this PC."""

import re

from . import RESET_REDIRECT
from .account_auth import AuthError, operation_id
from .signin_errors import WORDS, SignInError, error_for
from .signin_flow import EMAIL, HANDLE, MIN_PASSWORD, NAME_MAX, PROFILE_ERRORS, tell_name
from .social import SocialError

PC_LIMIT = 10
SAME_NAME = re.compile(r"\s+")

PASSWORD_CHANGED = "Password changed. Your PCs stay signed in."
PASSWORD_TIP = "Think someone else got in? Remove the PCs you don't recognise below."
RESET_SENT = "If that e-mail has an account, a reset link is on its way."
NEW_PC = "New PC linked: {name}, {time}. Not you? Remove it"

# Sign out: what Connect finds on this PC first.
RUNNING, MOVING, SAVES, PLAIN = "running", "moving", "saves", "plain"
SIGN_OUT_WORDS = {
    PLAIN: ("Sign out of Sharever on this PC?", "You can sign in again any time.", "Sign out"),
    SAVES: ("Sign out of Sharever on this PC?", "Your worlds' saves stay on this PC. Sign in again to keep playing "
                                                "them.", "Sign out"),
    MOVING: ("A save is still moving", "Wait for it or cancel it first, then sign out.", "Go to the world"),
}
# Server answers that mean "couldn't reach Sharever": the 051 choice. Anything else that isn't a success is an
# error on the dialog.
UNREACHABLE = {"network", "timeout", "server_error", "tls", "bad_answer"}


def local(field, text):
    """A check Connect does itself before sending anything: no code (the log keeps the kind)."""
    return SignInError("", text, "", "", field)


def account_error(error, operation):
    """An AuthError or SocialError from a call, as the line the dialog shows."""
    if isinstance(error, AuthError):
        return error_for(error.kind, operation, getattr(error, "op", None) or operation_id())
    if isinstance(error, SocialError):
        kind = getattr(error, "code", "") or "bad_answer"
        code = PROFILE_ERRORS.get(kind)
        if code in ("SV-AUTH-040", "SV-AUTH-041"):   # the server refused the name: its message, with its code
            text, action, field = WORDS[code]
            return SignInError(code, text, action, "", field)
        return error_for(kind, operation, operation_id())
    return error_for("bad_answer", operation, operation_id())


class AccountSettings:
    """What the Account and PCs group shows and does. ``run(work, done)`` does ``work`` off the UI thread and
    calls ``done(result, error)`` on it. The guards are callables so the group reads the PC's state as it is now:
    ``running_here()`` a running world's name (or None), ``moving()`` True while a save is sent or fetched,
    ``has_saves()`` True when worlds' saves are on this PC, ``running_on(device_id)`` the name of a world
    running on that PC (or None)."""

    def __init__(self, auth, account, device, run, *, running_here=lambda: None, moving=lambda: False,
                 has_saves=lambda: False, running_on=lambda device_id: None, known_pcs=None, remember_pcs=None,
                 toast=None, open_url=lambda url: True):
        self.auth, self.account, self.device, self.run = auth, account, device, run
        self.running_here, self.moving, self.has_saves, self.running_on = running_here, moving, has_saves, running_on
        self.known_pcs = known_pcs            # () -> set of device ids seen before, or None the first time
        self.remember_pcs = remember_pcs      # (set) -> None
        self.toast = toast                    # (title, action) -> None
        self.open_url = open_url
        self.on_change = lambda: None
        self.profile = None                   # {"displayName", "handle"} once read
        self.profile_error = None
        self.pcs = None                       # [AccountPC] once read
        self.pcs_error = None
        self.loading = False
        self.busy = set()                     # what is being sent now: "name", "username", "password", ...
        self.email = ""                       # the address typed in a dialog this run (memory only)
        self._toasted = set()
        from datetime import datetime
        self.clock = datetime.now             # the new-PC notice's time when the site gives none

    # Reading --------------------------------------------------------------------------------------
    def load(self):
        """The profile and the PCs, once each; the group's header sums them up."""
        if self.loading or self.account is None or not getattr(self.device, "has_key", True):
            return False   # signing in: there is no account to read yet
        self.loading = True
        account = self.account

        def work():
            profile, profile_error, pcs, pcs_error = None, None, None, None
            try:
                profile = account.profile()
            except SocialError as error:
                profile_error = error
            try:
                pcs = account.pcs()
            except SocialError as error:
                pcs_error = error
            fresh = self._seen_pcs(pcs) if pcs is not None else []   # the store is read and written here
            return profile, profile_error, pcs, pcs_error, fresh

        def done(result, error):
            self.loading = False
            if error is not None:
                result = (None, error, None, error, [])
            profile, profile_error, pcs, pcs_error, fresh = result
            if profile is not None:
                self.profile, self.profile_error = profile, None
            elif profile_error is not None:
                self.profile_error = account_error(profile_error, "profile")
            if pcs is not None:
                self.pcs, self.pcs_error = pcs, None
                self._new_pcs(fresh)
            elif pcs_error is not None:
                self.pcs_error = account_error(pcs_error, "devices")
            self.on_change()

        self.run(work, done)
        return True

    def display_name(self):
        return (self.profile or {}).get("displayName") or ""

    def handle(self):
        return (self.profile or {}).get("handle") or ""

    def this_pc(self):
        return next((pc for pc in self.pcs or () if pc.this_pc), None)

    def others(self):
        return [pc for pc in self.pcs or () if not pc.this_pc]

    def summary(self):
        """The group header's line: "Signed in as Mazsolka · This PC and Laptop"."""
        parts = []
        if self.display_name():
            parts.append(f"Signed in as {self.display_name()}")
        if self.pcs is not None:
            parts.append(self.pcs_line())
        return " · ".join(parts) or "Your name, username, e-mail, password and PCs"

    def pcs_line(self):
        others = [pc.name for pc in self.others()]
        if not others:
            return "This PC"
        if len(others) == 1:
            return f"This PC and {others[0]}"
        return f"This PC and {len(others)} more"

    def used_line(self):
        count = len(self.pcs or ())
        return (f"{count} of {PC_LIMIT} PCs used. A removed PC is signed out the next time it’s online. Its files "
                "stay on it.")

    # Name and username ------------------------------------------------------------------------------
    def check_name(self, name):
        name = SAME_NAME.sub(" ", (name or "").strip())
        if not name:
            return None, local("name", "Type a display name.")
        if len(name) > NAME_MAX:
            return None, local("name", f"Use {NAME_MAX} characters or fewer.")
        return name, None

    def check_handle(self, handle):
        handle = (handle or "").strip().lower()
        if not HANDLE.match(handle):
            text, action, field = WORDS["SV-AUTH-041"]
            return None, SignInError("", text, action, "", field)   # Connect's own check: no code
        return handle, None

    def save_display_name(self, name, done):
        """``done(error)``: None when saved."""
        name, error = self.check_name(name)
        if error is not None:
            done(error)
            return False
        return self._set("name", {"display_name": name}, done)

    def save_username(self, handle, done):
        handle, error = self.check_handle(handle)
        if error is not None:
            done(error)
            return False
        if handle == self.handle():
            done(None)
            return False
        return self._set("username", {"handle": handle}, done)

    def _set(self, what, fields, finished):
        if what in self.busy or self.account is None:
            return False
        self.busy.add(what)
        self.on_change()
        account = self.account

        def done(_, error):
            self.busy.discard(what)
            if error is None:
                profile = dict(self.profile or {})
                if "handle" in fields:
                    profile["handle"] = fields["handle"]
                if "display_name" in fields:
                    profile["displayName"] = fields["display_name"]
                self.profile = profile
                if "display_name" in fields:
                    tell_name(self.device, fields["display_name"])
                finished(None)
            else:
                finished(account_error(error, "profile"))
            self.on_change()

        self.run(lambda: account.set_profile(**fields), done)
        return True

    # Password and e-mail (a fresh sign-in each time) ------------------------------------------------
    def change_password(self, email, current, new, done):
        """``done(error, words)``: words is the success line."""
        email = (email or "").strip()
        if not EMAIL.match(email):
            done(local("email", WORDS["SV-AUTH-007"][0]), "")
            return False
        if not current:
            done(local("current_password", "Type your current password."), "")
            return False
        if len(new or "") < MIN_PASSWORD:
            done(local("new_password", f"Use at least {MIN_PASSWORD} characters."), "")
            return False
        if new == current:
            text, action, field = WORDS["SV-AUTH-043"]
            done(SignInError("", text, action, "", field), "")   # Connect can tell this itself: no code
            return False
        self.email = email
        auth = self.auth

        def work():
            session = auth.sign_in(email, current)   # a wrong current password: SV-AUTH-042
            try:
                auth.change_password(session, current, new)
            finally:
                auth.sign_out(session)

        return self._send("password", work, "change_password", PASSWORD_CHANGED, done)

    def change_email(self, email, password, new_email, done):
        email, new_email = (email or "").strip(), (new_email or "").strip()
        if not EMAIL.match(email):
            done(local("email", WORDS["SV-AUTH-007"][0]), "")
            return False
        if not password:
            done(local("password", "Type your password."), "")
            return False
        if not EMAIL.match(new_email):
            done(local("new_email", WORDS["SV-AUTH-007"][0]), "")
            return False
        if new_email.lower() == email.lower():
            done(local("new_email", "That's the e-mail you use now."), "")
            return False
        self.email = email
        auth = self.auth

        def work():
            session = auth.sign_in(email, password)
            try:
                auth.change_email(session, new_email)
            finally:
                auth.sign_out(session)

        words = f"Check {new_email} for a link. Your e-mail changes when you open it."
        return self._send("email", work, "change_email", words, done)

    def send_reset(self, email, done):
        """Forgot password? in the password dialog: the same link as Reset your password."""
        email = (email or "").strip()
        if not EMAIL.match(email):
            done(local("email", "Type the e-mail of your account first."), "")
            return False
        auth = self.auth
        return self._send("reset", lambda: auth.request_reset(email, redirect_to=RESET_REDIRECT), "reset", RESET_SENT, done)

    def _send(self, what, work, operation, words, finished):
        if what in self.busy:
            return False
        self.busy.add(what)
        self.on_change()

        def done(_, error):
            self.busy.discard(what)
            if error is None:
                finished(None, words)
            else:
                finished(account_error(error, operation), "")
            self.on_change()

        self.run(work, done)
        return True

    # PCs ------------------------------------------------------------------------------------------
    def remove_question(self, pc):
        """(title, words, warning, button) for removing another PC."""
        title = f"Remove {pc.name} from your account?"
        world = self.running_on(pc.device_id)
        if world:
            return (title, "It will be signed out the next time it’s online.",
                    f"{world} is running on that PC. Removing the PC stops Sharever from controlling it. Stop the "
                    "world first if you can.", "Remove anyway")
        return title, "It will be signed out the next time it’s online. Its files and saves stay on it.", "", "Remove"

    def remove_pc(self, pc, finished):
        """``finished(error)``. This PC is never removed here: Sign out does that."""
        if pc.this_pc or "remove" in self.busy:
            return False
        self.busy.add("remove")
        self.on_change()
        account = self.account

        def done(_, error):
            self.busy.discard("remove")
            if error is None:
                self.pcs = [item for item in self.pcs or () if item.device_id != pc.device_id]
                finished(None)
            else:
                finished(account_error(error, "devices"))
            self.on_change()

        self.run(lambda: account.remove_pc(pc.device_id), done)
        return True

    def _seen_pcs(self, pcs):
        """Off the UI thread: the PCs this one hasn't seen on the account before (none the first time on an
        account: that look only remembers), and the store updated."""
        if self.known_pcs is None or self.remember_pcs is None:
            return []
        from .seen_store import new_pcs
        try:
            fresh, ids = new_pcs(self.known_pcs(), pcs)
            self.remember_pcs(set(ids))
        except Exception as error:   # noqa: BLE001 - a notice is never worth a failed account read
            import logging
            logging.getLogger("sharever_connect.account_settings").info("Seen PCs: %s", type(error).__name__)
            return []
        return fresh

    def _new_pcs(self, fresh):
        """A PC this one hasn't seen on the account before: one notice each ("New PC linked")."""
        if self.toast is None:
            return
        for pc in fresh:
            if pc.this_pc or pc.device_id in self._toasted:
                continue
            self._toasted.add(pc.device_id)
            self.toast(NEW_PC.format(name=pc.name, time=self.when_linked(pc)), pc)

    def when_linked(self, pc):
        """"22 Dec 14:32": when the site says the PC was linked (linkedAt), else when it was last seen (servers
        before linkedAt), else now (this PC's clock)."""
        from datetime import datetime
        from .device_protocol import ProtocolError, timestamp
        moment = None
        for value in (getattr(pc, "linked", ""), pc.last_seen):
            if not value:
                continue
            try:
                moment = datetime.fromtimestamp(timestamp(value))
                break
            except (ProtocolError, TypeError, ValueError, OverflowError, OSError):
                moment = None
        moment = moment or self.clock()
        from .words import short_day
        return f"{short_day(moment)} {moment.strftime('%H:%M')}"

    # Sign out -------------------------------------------------------------------------------------
    def sign_out_case(self):
        """What signing out meets on this PC now: (RUNNING, world), (MOVING, None), (SAVES, None), (PLAIN, None).
        A running world refuses (SV-AUTH-050)."""
        world = self.running_here()
        if world:
            return RUNNING, world
        if self.moving():
            return MOVING, None
        if self.has_saves():
            return SAVES, None
        return PLAIN, None

    def running_error(self):
        return error_for("running_world", "sign_out", "")

    def sign_out(self, finished):
        """Tells sharever.app (devices/revoke for this PC), then forgets the key. ``finished(error)``: None when
        signed out; the 051 error when Sharever couldn't be reached (then ``sign_out_here`` is the choice)."""
        case, _ = self.sign_out_case()
        if case in (RUNNING, MOVING) or "sign_out" in self.busy:
            return False
        self.busy.add("sign_out")
        self.on_change()
        account, known = self.account, self.this_pc()

        def work():
            pc = known
            if pc is None:
                pc = next((item for item in account.pcs() if item.this_pc), None)
            if pc is not None:
                account.remove_pc(pc.device_id)

        def done(_, error):
            self.busy.discard("sign_out")
            # 051 also when sharever.app is busy: devices/revoke shares the 30-a-minute bucket of this PC, and a
            # 429 there must not keep the player signed in with no way out.
            if error is not None and getattr(error, "code", "") in UNREACHABLE | {"rate_limited"}:
                finished(error_for("sign_out_unreachable", "sign_out", ""))
                self.on_change()
                return
            if error is not None and getattr(error, "code", "") not in ("unauthorized", "forbidden", "not_found"):
                finished(account_error(error, "devices"))   # an answer that isn't "already gone": stay signed in
                self.on_change()
                return
            self.sign_out_here()
            finished(None)

        if account is None:
            done(None, SocialError("network"))
            return True
        self.run(work, done)
        return True

    def sign_out_here(self):
        """Sign out on this PC only: the key goes; nothing else on this PC changes."""
        case, _ = self.sign_out_case()
        if case == RUNNING:
            return False
        self.profile = self.pcs = None
        self.device.sign_out()
        return True
