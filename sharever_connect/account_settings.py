"""Settings > Account and PCs, apart from the screen: the one name, the backup e-mail, the PCs on the account (letting
one in, removing one), signing this PC out, deleting the account, and the new-PC notice.

Everything goes through sharever.app with this PC's key; there is no password. This PC may be the only thing that
opens the account: then signing out or removing Connect says so first (``only_key``).

Signing out tells sharever.app first (devices/revoke for this PC), then forgets only the key: saves, server files
and settings stay on this PC."""

import re

from . import ACCOUNT_PATH, SITE_ORIGIN
from .account_service import operation_id
from .signin_errors import WORDS, SignInError, error_for
from .signin_flow import ADDRESS, NAME, tell_name, tidy_name
from .social import SocialError

PC_LIMIT = 10
PC_CODE = re.compile(r"[A-HJ-NP-Z2-9]{8}\Z")   # the pairing codes' letters: no 0, 1, I or O
NEW_PC = "New PC linked: {name}, {time}. Not you? Remove it"

# Sign out: what Connect finds on this PC first.
RUNNING, MOVING, LAST, UNKNOWN, PLAIN, GOOGLE = "running", "moving", "last", "unknown", "plain", "google"
SIGN_OUT_WORDS = {
    PLAIN: ("Sign out on this PC?", "Your saves stay here. To come back, use another PC or your backup e-mail.",
            "Sign out"),
    GOOGLE: ("Sign out on this PC?", "Your saves stay here. To come back, sign in with Google.", "Sign out"),
    LAST: ("Sign out and lose this account?", "Only this PC opens it. If you sign out, nobody can open it again, "
                                              "not even you. A backup e-mail keeps it safe.", "Lose the account"),
    UNKNOWN: ("Sign out on this PC?", "Connect can’t check right now what else opens this account. If only this PC "
                                      "does, the account is lost for good.", "Sign out anyway"),
    MOVING: ("A save is still moving", "Wait for it or cancel it first, then sign out.", "Go to the world"),
}
# Server answers that mean "couldn't reach Sharever": the 051 choice. Anything else that isn't a success is an
# error on the dialog.
UNREACHABLE = {"network", "timeout", "server_error", "tls", "bad_answer"}


def local(field, text):
    """A check Connect does itself before sending anything: no code (the log keeps the kind)."""
    return SignInError("", text, "", "", field)


def account_error(error, operation):
    """A failed call, as the line the dialog shows."""
    kind = error.code if isinstance(error, SocialError) else "bad_answer"
    return error_for(kind, operation, operation_id())


def pc_code(words):
    """The code another PC shows, as sharever.app keeps it ("k7qm 3xwp" -> "K7QM-3XWP"), or ""."""
    plain = re.sub(r"[^A-Z0-9]", "", (words or "").upper())
    return f"{plain[:4]}-{plain[4:]}" if PC_CODE.match(plain) else ""


class AccountSettings:
    """What the Account and PCs group shows and does. ``run(work, done)`` does ``work`` off the UI thread and
    calls ``done(result, error)`` on it. The guards are callables so the group reads the PC's state as it is now:
    ``running_here()`` a running world's name (or None), ``moving()`` True while a save is sent or fetched,
    ``has_saves()`` True when worlds' saves are on this PC, ``running_on(device_id)`` the name of a world
    running on that PC (or None)."""

    def __init__(self, service, account, device, run, *, running_here=lambda: None, moving=lambda: False,
                 has_saves=lambda: False, running_on=lambda device_id: None, known_pcs=None, remember_pcs=None,
                 toast=None, open_url=lambda url: True):
        self.service, self.account, self.device, self.run = service, account, device, run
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
        self.busy = set()                     # what is being sent now: "name", "username", "backup", ...
        self.backup = None                    # {"kind", "hint", "pcs"} once read: what opens the account beside its PCs
        self.names = None                     # False: sharever.app can't do backup e-mails or let PCs in by code yet
        self.offer_backup = None              # called once when the account has worlds but no backup e-mail
        self._toasted = set()
        from datetime import datetime
        self.clock = datetime.now             # the new-PC notice's time when the site gives none

    # Reading --------------------------------------------------------------------------------------
    def load(self):
        """The profile and the PCs, once each; the group's header sums them up."""
        if self.loading or self.account is None or not getattr(self.device, "has_key", True):
            return False   # signing in: there is no account to read yet
        self.loading = True
        account, service = self.account, self.service

        def work():
            profile, profile_error, pcs, pcs_error, backup, names = None, None, None, None, None, True
            try:
                profile = account.profile()
            except SocialError as error:
                profile_error = error
            try:
                pcs = account.pcs()
            except SocialError as error:
                pcs_error = error
            try:
                backup = service.backup()
            except SocialError:   # not known now, or a sharever.app from before accounts by name
                try:
                    names = service.reach()
                except SocialError:
                    names = None
            fresh = self._seen_pcs(pcs) if pcs is not None else []   # the store is read and written here
            return profile, profile_error, pcs, pcs_error, backup, names, fresh

        def done(result, error):
            self.loading = False
            if error is not None:
                result = (None, error, None, error, None, None, [])
            profile, profile_error, pcs, pcs_error, backup, names, fresh = result
            if profile is not None:
                self.profile, self.profile_error = profile, None
            elif profile_error is not None:
                self.profile_error = account_error(profile_error, "profile")
            if pcs is not None:
                self.pcs, self.pcs_error = pcs, None
                self._new_pcs(fresh)
            elif pcs_error is not None:
                self.pcs_error = account_error(pcs_error, "devices")
            if names is not None:
                self.names = names
            if backup is not None:
                self.backup = backup
                if backup["kind"] == "none" and self.has_saves() and self.offer_backup is not None:
                    self.offer_backup()
            self.on_change()

        self.run(work, done)
        return True

    def display_name(self):
        """The account's one name. An older account may still show another name than the one friends type."""
        return (self.profile or {}).get("displayName") or self.handle()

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
        return " · ".join(parts) or "Your name, backup and PCs"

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

    def only_key(self):
        """True when this PC alone opens the account: no other PC, no backup e-mail, no Google. None: not known now."""
        if self.backup is None:
            return None
        return self.backup["kind"] == "none" and self.backup["pcs"] <= 1

    # Name -------------------------------------------------------------------------------------------
    def save_name(self, name, finished):
        """One name for everything: what friends see and what they type. ``finished(error)``: None when saved."""
        name = tidy_name(name)
        if not NAME.match(name):
            finished(local("name", WORDS["SV-AUTH-041"][0]))
            return False
        if name == self.display_name() and name.lower() == self.handle():
            finished(None)
            return False
        account = self.account

        def saved():
            self.profile = dict(self.profile or {}, handle=name.lower(), displayName=name)
            tell_name(self.device, name)

        return self._send("name", lambda: account.set_profile(handle=name.lower(), display_name=name), "profile",
                          finished, saved)

    def _send(self, what, work, operation, finished, then=None):
        """One change at a time: ``work`` off the UI thread, ``then()`` when it went well, ``finished(error)``."""
        if what in self.busy or self.account is None:
            return False
        self.busy.add(what)
        self.on_change()

        def done(_, error):
            self.busy.discard(what)
            if error is None and then is not None:
                then()
            finished(account_error(error, operation) if error is not None else None)
            self.on_change()

        self.run(work, done)
        return True

    # Backup e-mail ----------------------------------------------------------------------------------
    def send_code(self, purpose, finished):
        """A code to the address the account has now (account_service.CHANGE before it changes,
        DELETE before the account goes)."""
        service = self.service
        return self._send("code", lambda: service.send_code(purpose), "send_code", finished)

    def backup_start(self, email, old_code, finished):
        """A code to the new address. ``old_code``: from the address it replaces, or None when there is none."""
        email = (email or "").strip()
        if not ADDRESS.match(email):
            finished(local("email", WORDS["SV-AUTH-007"][0]))
            return False
        service = self.service
        return self._send("backup", lambda: service.backup_start(email, old_code), "send_code", finished)

    def backup_confirm(self, code, finished):
        service = self.service

        def saved():
            self.backup = dict(self.backup or {"pcs": 1}, kind="email", hint="")
            self.load()   # the address as sharever.app shows it

        return self._send("backup", lambda: service.backup_confirm(code), "enter", finished, saved)

    # Delete -----------------------------------------------------------------------------------------
    def delete_on_site(self):
        """Until the app can delete an account itself, sharever.app's own page does."""
        return self.open_url(SITE_ORIGIN + ACCOUNT_PATH)

    def needs_code(self):
        """Deleting asks for a code from the account's e-mail when it has one."""
        return self.backup is None or self.backup["kind"] != "none"

    def delete_account(self, name, code, finished):
        """The account and everything in it, for good; the key of this PC goes with it."""
        if tidy_name(name).lower() != self.handle():
            finished(local("name", "Type your name exactly."))
            return False
        if self.running_here():
            finished(error_for("world_running", "delete"))
            return False
        service, handle = self.service, self.handle()

        def gone():
            self.profile = self.pcs = self.backup = None
            self.device.sign_out()

        return self._send("delete", lambda: service.delete(handle, code or None), "delete", finished, gone)

    # PCs ------------------------------------------------------------------------------------------
    def find_pc(self, code, finished):
        """The PC that shows ``code`` now: ``finished(name, error)``."""
        code = pc_code(code)
        if not code:
            finished("", local("code", "Type the 8 characters the other PC shows."))
            return False
        service, found = self.service, []
        return self._send("add_pc", lambda: found.append(service.preview_pc(code)), "add_pc",
                          lambda error: finished(found[0] if error is None else "", error))

    def add_pc(self, code, finished):
        """Let that PC in: it opens the whole account from then on."""
        service, code = self.service, pc_code(code)
        return self._send("add_pc", lambda: service.approve_pc(code), "add_pc", finished, self.load)

    def remove_question(self, pc):
        """(title, words, warning, button) for removing another PC."""
        title = f"Remove {pc.name} from your account?"
        world = self.running_on(pc.device_id)
        if world:
            return (title, "It will be signed out the next time it’s online.",
                    f"{world} is running on that PC. Stop it first if you can: once the PC is removed, Sharever "
                    "can’t control the world.", "Remove anyway")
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
                if self.backup is not None:   # one key fewer: this PC may be the only one now
                    self.backup = dict(self.backup, pcs=max(1, self.backup["pcs"] - 1))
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
        """What signing out meets on this PC now: (RUNNING, world), (MOVING, None), (LAST, None), (UNKNOWN, None),
        (GOOGLE, None), (PLAIN, None).
        A running world refuses (SV-AUTH-050)."""
        world = self.running_here()
        if world:
            return RUNNING, world
        if self.moving():
            return MOVING, None
        if self.only_key():
            return LAST, None
        if self.names is False:
            return GOOGLE, None
        return (UNKNOWN if self.only_key() is None else PLAIN), None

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
        self.profile = self.pcs = self.backup = None
        self.device.sign_out()
        return True
