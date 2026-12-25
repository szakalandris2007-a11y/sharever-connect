"""Friends and crews for the UI: SocialClient calls on a worker thread, results back on the UI thread."""

import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .device_session import ConnectionState
from .server_features import OVERRIDE_FIELDS, ServerFeatures
from .social import PRESENCE_MINOR, READS, REQUESTS_MINOR, SOCIAL_MINOR, Friends, SocialError, message

log = logging.getLogger("sharever.social")

CREWS_FRESH = 90     # seconds a read of the crews counts as current for a waiting leave (they are read every 45 s)
READERS = 4          # reads that may be on their way at once
REFRESH_EVERY = 20   # seconds between automatic refreshes (the site allows 30 calls a minute per device)
HOLDS_MINOR = 12     # sharever.app takes claimHost "holds" from this contract minor (2.12)
LIST_FULL = 200      # worlds/list names at most this many worlds: a full one may leave some out
RIGHTS_EVERY = 1800    # seconds between looks at your rights in ARK in one world of somebody else
SETTLE_WAIT = 4        # seconds a Start waits at most for the creator's Steam account to be sent ahead of it
ALWAYS_ASKED = ("worlds/leave", "worlds/delete", "worlds/restore", "worlds/purge")   # what the player chose goes out, also for a world that seems gone
HEARTBEAT_WAIT = 15  # seconds a claim waits for the heartbeat that carries this PC's copies
TRANSIENT = ("network", "server_error", "rate_limited", "bad_answer")   # the claim may not have arrived: same key
CREW_ERRORS = {"not_found": "That invite code doesn’t match a crew. Check it and try again.",
               "conflict": "You’re already in that crew."}
REQUEST_ERRORS = {
    "conflict": "That world is busy right now (starting, stopping or saving). Wait a moment and try again.",
    "fenced": "A start of this world didn’t finish. Try again in a minute.",
    "forbidden": "Another PC hosted this world last. Refresh Worlds, then try again.",
    "not_found": "Sharever doesn’t know this world any more.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
}
CLAIM_ERRORS = {
    "forbidden": "This PC can’t host this world. Only its owner’s and its crew’s PCs can.",
    "conflict": "This world is running or busy on another PC right now. Try again once it has stopped.",
    "fenced": ("Another PC’s start of this world didn’t finish. Open Connect on that PC to clear it."),
    "needs_latest_save": "This PC doesn’t have the newest save yet. Connect gets it while your crew is online, then "
                         "you can start the world here.",
    "not_found": "Sharever doesn’t know this world any more.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
}
CONFLICT_REASONS = {
    "busy": "This world is starting or stopping right now. Try again in a moment.",
    "active": "This world is already running on another PC. Join it instead.",
    "stuck": "Another PC’s start of this world never finished.",
    "final_save_unconfirmed": "The last save from the PC that hosted this world never reached Sharever.",
}
NO_LATEST = ("The newest save is still only on the PC that hosted last. Press Start while that PC is online, or "
             "start the world there. (code R31)")


STOP_ACTIVE = "This world runs on another PC. Stop it there."


def start_error(error, action, overrides):
    """What to say when starting a world was refused, using the site's conflict reason when it gives one."""
    if getattr(error, "reason", None) == "final_save_pending":   # 2.12
        name = getattr(error, "waiting_for", None)
        return (f"Waiting for {name} to finish saving…" if name   # a PC's own name ("Gaming PC")
                else "Waiting for the PC that hosted it to finish saving…")
    if getattr(error, "detail", None) == "final_save_unconfirmed":   # 2.13, either shape
        name = getattr(error, "device_name", None)
        return (f"The last save from {name} never reached Sharever." if name
                else CONFLICT_REASONS["final_save_unconfirmed"])
    if error.code == "conflict" and getattr(error, "reason", None) in CONFLICT_REASONS:
        if error.reason == "active" and action.startswith("stop"):
            return STOP_ACTIVE
        return CONFLICT_REASONS[error.reason]
    return message(error, action, overrides)


def start_code(error):
    """The error code a start passes on, telling a world starting on another PC apart from one running there."""
    code, reason = error.code, getattr(error, "reason", None)
    if reason == "final_save_pending":
        return "final_save_pending"   # the host that stopped still sends its final save: Connect waits
    if code == "conflict" and reason in ("stuck", "final_save_unconfirmed"):
        # 2.13: the stuck-start card; one that may be cleared offers "Clear and start here". The final save of
        # the PC that hosted it last never came (stuck + detail, or the older bare reason): continue from the
        # last save sharever.app knows, or wait for that PC.
        if getattr(error, "detail", None) == "final_save_unconfirmed":
            return "stuck_unconfirmed"
        return "stuck_clearable" if getattr(error, "clearable", False) else "fenced"
    if code == "conflict" and reason == "busy":
        return "starting_elsewhere"
    if (code == "conflict" and reason == "active") or code == "already_running":
        return "running_elsewhere"
    return code


# A call that couldn't even be sent (not linked or signed in right now): said where the reply would have been.
NOT_CONNECTED = "Connect isn’t connected to Sharever right now. Try again in a moment."

PARITY_ERRORS = {
    "forbidden": "Only the world’s owner can change that.",
    "not_found": "Sharever doesn’t have that any more. Refresh and try again.",
    "conflict": "That can’t change right now. Stop the world first, or try again later.",
    "fenced": "Another PC hosts this world now. Refresh and try again.",
    "stale_revision": "Someone changed this world a moment ago. Check the new version and save again.",
    "invalid_request": "Sharever didn’t accept that. Check the values and try again.",
}
WORLD_ERRORS = {
    "forbidden": "Only the world’s owner can invite friends to it, and only friends can be invited.",
    "not_found": "Sharever doesn’t know this world. It may have been deleted. Refresh and try again.",
}


def call_code(error):
    """The code SocialModel.call hands on: sharever.app's own word; "database_check" for the 400 a site gives
    whose database can't take a setting away yet (field "config", reason "database_check")."""
    if error is None:
        return None
    field, why = getattr(error, "field", None), getattr(error, "why", None)
    if error.code == "invalid_request" and (field, why) == ("config", "database_check"):
        return "database_check"
    # A site whose settings schema doesn't take null yet (before web 63920f4 is published) refuses the null
    # itself: zod's invalid_type on settings or settings.<Key>. A setting refused for its value says
    # unknown_or_out_of_range instead and keeps its own words.
    if error.code == "invalid_request" and why == "invalid_type" and isinstance(field, str) and (
            field == "settings" or field.startswith("settings.")):
        return "database_check"
    return error.code


def is_gone(social, world_id):
    """SocialModel.gone_world, for a page whose ``social`` may be missing or a part of one."""
    look = getattr(social, "gone_world", None)
    return callable(look) and look(world_id) is True


def need_world(social, world_id):
    """On the worker, right before a call goes out: for a world that is gone nothing is sent, and the caller gets the
    answer sharever.app would give."""
    if is_gone(social, world_id):
        log.info("Not sent: that world was deleted, or this account isn't in it any more")
        raise SocialError("not_found")


class SocialModel(QObject):
    """State of the Friends page. ``client`` is social.SocialClient (or a fake); ``session`` the
    DeviceSession, read for the link and the site's contract minor. ``unauthorized`` is called when
    sharever.app refuses the device token (DeviceSession.check_now)."""

    changed = Signal()
    features_known = Signal(object)   # ServerFeatures, once the reports/role probe said yes
    crew_joined = Signal(object)      # [(crew name, member name)] who joined a crew you own since the last read
    world_updated = Signal(object, object)   # (what was sent, the reply) of a worlds/update that went through
    world_read = Signal(object, object)      # the same of a worlds/get
    rights = Signal(str, str, str, bool)     # (world id, its name, own_steam's answer, say it now): your right in ARK
    _done = Signal(object, object, object)   # (callback, result, error), emitted on the worker thread

    def __init__(self, client, session, parent=None, *, unauthorized=lambda: None, now=time.monotonic,
                 attempts=None):
        super().__init__(parent)
        self.client, self.session, self.unauthorized, self.now = client, session, unauthorized, now
        self.update_guard = None   # views.start_guard: asked before a worlds/update (a start under way ends by it)
        self.start_asked = None    # CrewHosting.start_asked: told of every Start before it goes to sharever.app
        self.attempts = Path(attempts) if attempts is not None else None   # claimHost keys, kept across restarts
        self.worlds_listed = None  # (account key, when it was asked for, {world id: name}) of the last whole worlds/list
        self.worlds_had = (None, frozenset())   # (account key, every world id a list of this account has named)
        self.worlds_whole = True   # False: the last worlds/list left a world out, so a world missing in it says nothing
        self.deleted_world = lambda world_id: False   # ark_hosting.web_deleted: what the heartbeat said is deleted
        self.claim_refusals = {}   # world id -> {"waitingFor", "deviceName", "since"} of its last refused claim
        from .own_steam import OwnSteam
        self.no_rights_there = set()   # (account, world id): sharever.app has no answer about rights in ARK there
        self.own_steam = OwnSteam(self.attempts.with_name("own-steam.dpapi") if self.attempts is not None else None)
        self.rights_looked = {}    # (account key, world id) -> when a world somebody else made was last asked for them
        self.steam_wanted = {}     # (account key, world id) -> True: an admin in ARK there, without a Steam account
        self.worlds_owned = (None, ())   # (account key, the ids of the worlds it created) of the last worlds/list
        from .seen_store import SeenStore
        # the members of the crews you own this PC has seen, per account (0.5.0)
        self.seen_crews = SeenStore(self.attempts.with_name("seen-crews.json") if self.attempts is not None else None)
        # Changes go one after another. Reads go beside each other, so one slow answer no longer holds up every
        # other page; see _submit for what keeps them truthful.
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-social")
        self.readers = ThreadPoolExecutor(max_workers=READERS, thread_name_prefix="sharever-social-read")
        self.last_change = None    # the newest change's future
        self.changes = 0           # changes sharever.app has answered
        self.probing = False
        probe = getattr(client, "probe_features", None)
        # The reports/mods/INI-override release on sharever.app: asked once per start (server_features).
        route = getattr(client, "probe_route", None)
        routes = ({name: (lambda name=name: route(name)) for name in ("mods", "roadmap", "modlists", "trash")} if callable(route) else {})
        self.features = ServerFeatures(probe if callable(probe) else lambda: ("unknown", None), routes=routes)
        self.friends = Friends()
        self.crews = ()
        self.crews_read = None   # (account key, monotonic time) of the last good read of the crews
        self.crews_whole = True  # False: a crew or a world in the last answer couldn't be read and isn't in ``crews``
        self.error = ""
        self.loading = False
        self.loaded = False
        self.busy = 0
        self.next_refresh = 0.0
        self.closed = False
        self._done.connect(self._finish)
        from . import uninstall
        uninstall.on_before_removal(self.forget_this_device)

    # State -----------------------------------------------------------------------------------------
    @property
    def linked(self):
        connection = getattr(self.session, "connection", None)
        return connection is not None and connection.state is ConnectionState.CONNECTED

    @property
    def lost(self):
        """True while only the connection is down: this PC is still signed in."""
        connection = getattr(self.session, "connection", None)
        return connection is not None and connection.state is ConnectionState.LOST

    @property
    def supported(self):
        return (getattr(self.session, "site_minor", 0) or 0) >= SOCIAL_MINOR

    @property
    def presence(self):
        """True when sharever.app sends friends' presence (contract 2.5)."""
        return (getattr(self.session, "site_minor", 0) or 0) >= PRESENCE_MINOR

    @property
    def requests(self):
        """True when sharever.app takes start/save/stop requests and appear-offline from Connect (2.6)."""
        return (getattr(self.session, "site_minor", 0) or 0) >= REQUESTS_MINOR and not getattr(
            self.session, "requests_refused", False)

    @property
    def available(self):
        return self.client is not None and self.linked and self.supported and not self.closed

    def gate(self):
        """Why the Friends page can't load right now ("" when it can)."""
        if self.client is None:
            return "Friends aren’t in this build yet."
        if self.lost:
            return "Connect can’t reach Sharever right now. Your friends show here as soon as it can."
        if not self.linked:
            return "Sign in to your Sharever account to see your friends and crews."
        if not self.supported:
            return ("Friends are being updated on Sharever. Try again a little later.")
        return ""

    def forget_this_device(self):
        """Remove Sharever Connect is about to delete this PC's sign-in: first remove this PC from the
        account on sharever.app (devices/revoke), so installing Connect again doesn't list it twice.
        Runs on the removal thread; best effort, never blocks the removal for long."""
        from .uninstall import DEVICE_FORGOTTEN
        if not self.available or not self.supported:
            return None
        try:
            reply = self.client.parity("devices/list", {})
            mine = [item.get("deviceId") for item in (reply or {}).get("devices") or ()
                    if isinstance(item, dict) and item.get("isThisDevice") is True and item.get("deviceId")]
            if len(mine) != 1:
                return None
            self.client.parity("devices/revoke", {"deviceId": mine[0]})
            return DEVICE_FORGOTTEN
        except Exception as error:   # noqa: BLE001 - the website can be removed by hand
            log.info("This PC stays on the account (%s)", type(error).__name__)
            return None

    def friend_ids(self):
        return {person.user_id for person in self.friends.friends}

    # Calls -----------------------------------------------------------------------------------------
    def room(self, bucket="social"):
        """Whether a read nobody pressed for may go now (SocialClient.room)."""
        check = getattr(self.client, "room", None)
        return check(bucket) is not False if callable(check) else True

    def _submit(self, work, callback, read=False):
        """``read``: ``work`` changes nothing, so it goes beside other calls. It still never shows an older state
        than one call at a time did: it starts after every change asked before it, and when a change was answered
        while it was on its way, it reads once more."""
        if not self.available:
            return False
        before = self.last_change if read else None

        def reading():
            while before is not None and not before.done() and not self.closed:
                wait([before], 0.25)   # in steps: closing drops waiting changes without a word
            for _ in range(3):
                changes = self.changes
                result = work()
                if changes == self.changes:
                    break
            return result

        def changing():
            try:
                return work()
            finally:
                self.changes += 1   # only this one thread writes it

        def run():
            try:
                result, error = (reading if read else changing)(), None
            except SocialError as failure:
                result, error = None, failure
            except Exception:  # never let a worker error vanish: show a generic failure
                log.exception("Social call failed")
                result, error = None, SocialError("server_error")
            if not self.closed:
                self._done.emit(callback, result, error)

        self.busy += 1
        if read:
            self.readers.submit(run)
        else:
            self.last_change = self.worker.submit(run)
        return True

    def _probe(self):
        """The release probes, beside everything else: four questions that used to stand before the first list."""
        if self.features.settled or self.probing:
            return

        def done(_result, _error):
            self.probing = False
            self._features_checked()

        self.probing = True
        if not self._submit(self.features.check, done, read=True):
            self.probing = False

    def background(self, work, callback):
        """Run ``work`` off the UI thread; callback(result, error) on it. False when sharever.app can't be used."""
        return self._submit(work, callback)

    def check_features(self, callback):
        """Ask the reports/role probe now (once per start, see server_features); callback(features) after."""
        return self._submit(self.features.check, lambda _result, _error: (callback(self.features),
                                                                          self._features_checked()))

    def _features_checked(self):
        """Tell the window once for each part that newly said yes: reports, mods, roadmap."""
        told = self.__dict__.setdefault("_features_told_parts", set())
        parts = {name for name in ("mods", "roadmap", "trash") if self.features.has(name)}
        if self.features.available:
            parts.add("reports")
        if parts - told:
            told |= parts
            self._features_told = "reports" in told
            self.features_known.emit(self.features)

    def _finish(self, callback, result, error):
        self.busy = max(0, self.busy - 1)
        if self.closed:
            return
        if error is not None:
            log.warning("Sharever social call failed: %s %s", error.code, error.status or "")
            if error.code == "unauthorized":
                self.unauthorized()
        callback(result, error)
        # Every page that shows friends, presence or crews redraws from this: once nothing moves on screen
        # (20 Dec: a reply landing in the middle of a fold redrew the Friends page and the world rows there).
        from .frame_clock import when_idle
        when_idle(("social changed", id(self)), self._changed_now)

    def _changed_now(self):
        if not self.closed:
            self.changed.emit()

    def refresh(self, force=False):
        """Read friends, requests and crews. At most every REFRESH_EVERY seconds unless ``force``."""
        if self.loading or not self.available or (not force and self.now() < self.next_refresh):
            return False
        self.loading = True
        self.next_refresh = self.now() + REFRESH_EVERY
        client = self.client
        account = self.account()
        self._probe()   # rides on the friends poll too: it runs once the link is up

        joins = []

        def read():
            friends, crews = client.friends(), client.crews()
            joins.extend(self._crew_joins(crews))   # kept when this reads once more: each is told only once
            return friends, crews, joins

        def done(result, error):
            self.loading = False
            if error is not None:
                self.error = message(error, "load your friends")
                return
            self.friends, crews, _joins = result
            self.took_crews(crews, account)
            self.loaded, self.error = True, ""
            if joins and not self.closed:
                self.crew_joined.emit(joins)

        submitted = self._submit(read, done, read=True)
        if submitted:
            self.changed.emit()
        else:
            self.loading = False
        return submitted

    def account(self):
        """The key of the account this PC is signed in to (seen_store.account_key), or None."""
        from .seen_store import account_key
        return account_key(getattr(self.session, "device_id", None))

    def took_crews(self, crews, account):
        """The crews as sharever.app just listed them for ``account`` (the one signed in when they were asked for)."""
        self.crews, self.crews_whole = tuple(crews), getattr(crews, "whole", True)
        known = account is not None and account == self.account() and self.crews_whole
        self.crews_read = (account, self.now()) if known else None

    # Worlds that are gone (0.5.3) ------------------------------------------------------------------
    def _took_worlds(self, reply, account, asked):
        """worlds/list answered ``account``, which asked at ``asked``. An error never comes here, and an answer with
        a world left out (or a full one) only adds worlds: it never says that one is gone."""
        rows = [row for row in (reply.get("worlds") if isinstance(reply, dict) else None) or () if isinstance(row, dict)]
        self.worlds_whole = getattr(reply, "whole", True) is not False and len(rows) < LIST_FULL
        if account is None or account != self.account():
            return
        names = {str(row.get("worldId") or "").lower(): str(row.get("name") or "") for row in rows}
        self.worlds_owned = (account, tuple(str(row["worldId"]) for row in rows
                                            if row.get("worldId") and row.get("role") == "owner"))
        had, before = self.worlds_had, self.worlds_listed
        self.worlds_had = (account, (had[1] if had[0] == account else frozenset()) | frozenset(names))
        if before is not None and before[0] == account and before[1] > asked:
            return   # asked before the list already here: it can't say that a world is gone
        if self.worlds_whole and getattr(reply, "whole", False) is True:
            self.worlds_listed = (account, asked, names)
        elif before is not None and before[0] == account:
            self.worlds_listed = (account, before[1], {**before[2], **names})
        self._look_rights(account, rows)

    def _look_rights(self, account, rows):
        """Has the creator of one of these worlds made ``account`` an admin in ARK, while sharever.app has no Steam
        account of theirs for it? One world per list, each at most every RIGHTS_EVERY seconds. A known account goes there
        by itself (own_steam), and one by one to the worlds ``account`` created."""
        now, known = self.now(), self.own_steam.known(account) is not None
        due = []
        for row in rows:
            world_id, role = str(row.get("worldId") or ""), row.get("role")
            if world_id and (role in ("admin", "player")
                             or role == "owner" and known and not self.own_steam.has(account, world_id)):
                at = self.rights_looked.get((account, world_id.lower()), -RIGHTS_EVERY)
                if now - at >= RIGHTS_EVERY:
                    due.append((at, world_id, row))
        if due:
            _at, world_id, row = min(due, key=lambda found: found[0])
            self.rights_looked[(account, world_id.lower())] = now
            self._rights(account, world_id, row.get("name"), lambda still: self.own_steam.look(
                self.client, account, world_id, still), mine=row.get("role") == "owner")

    def joined_with(self, world_id, steam_id, name="", account=None):
        """``account`` (None: the one signed in now) is in this world with this Steam account: a join just worked."""
        account = self.account() if account is None else account
        if account is None or steam_id is None:
            return
        here = self.listed_world(world_id) is not False   # False: a world of this PC only, or not in the list yet

        def ask(still):
            if here:
                return self.own_steam.joined(self.client, account, world_id, steam_id, still)
            self.own_steam.played(account, steam_id)
            return "none"
        self._rights(account, world_id, name, ask, str(steam_id))

    def _rights(self, account, world_id, name, ask, steam_id="", mine=False):
        """``ask(still)`` on the worker, and ``rights`` when there is something to say. Nobody waits for it. ``mine``: a
        world ``account`` created, where the right goes without saying."""
        def still():
            return account == self.account()

        def work():
            if not still():
                return None
            try:
                found = ask(still)
                word = f"{world_id}/{steam_id}" if found == "other" else world_id
                first = self.own_steam.tell(account, word, found in ("missing", "other"))
            except SocialError:
                raise
            except Exception as error:   # noqa: BLE001 - its text could hold the ID: only the kind is logged
                log.warning("Your right in ARK couldn't be looked at (%s)", type(error).__name__)
                return None
            return found, (first or found == "given") and not mine

        def done(result, error):
            if error is not None or result is None or not still():
                return   # not known: looked at again later
            found, say = result
            key = (account, str(world_id).lower())
            moved = self.steam_wanted.get(key, False) is not (found == "missing")
            self.steam_wanted[key] = found == "missing"
            if say or moved or (mine and found == "given"):
                self.rights.emit(world_id, " ".join(str(name or "").split()), found, say)

        self._submit(work, done)

    def wants_steam(self, world_id):
        """True when you're an admin in ARK in this world of somebody else, and only your Steam account is missing."""
        return self.steam_wanted.get((self.account(), str(world_id).lower()), False)

    def listed_world(self, world_id, since=None):
        """Whether the last whole worlds/list of the account signed in now names this world: True or False. None when
        that isn't known: no such list yet, signed out, or it was asked for before ``since`` (as self.now())."""
        listed = self.worlds_listed
        if listed is None or listed[0] is None or listed[0] != self.account():
            return None
        if str(world_id or "").lower() in listed[2]:
            return True
        return False if since is None or listed[1] > since else None

    def gone_world(self, world_id):
        """True for a world that was deleted, or that this account had and isn't in any more: the last whole
        worlds/list doesn't name it. Nothing asks sharever.app about it then. Back in the list, it isn't gone."""
        world_id, listed = str(world_id or "").lower(), self.listed_world(world_id)
        if not world_id or listed is True:
            return False
        if listed is False and world_id in self.worlds_had[1]:
            return True
        try:
            return self.deleted_world(world_id) is True
        except Exception:   # noqa: BLE001 - not known: asked as before
            return False

    def world_names(self):
        """The names in the last whole worlds/list of the account signed in now, or None when that isn't known."""
        listed = self.worlds_listed
        if listed is None or listed[0] is None or listed[0] != self.account():
            return None
        return frozenset(" ".join(name.split()) for name in listed[2].values())

    def _unless_gone(self, world_id, work):
        """``work`` for the worker, with need_world before it."""
        def ask():
            need_world(self, world_id)
            return work()
        return ask

    # The creator is an admin in ARK (0.5.3, own_steam) ----------------------------------------------
    def _settle_own(self, account, world_id):
        """This world gets the Steam account its creator gave before, when it has none (not on the UI thread). True when
        it got it now. Nothing here may stop or fail what comes after it."""
        def still():
            return account is not None and account == self.account()
        if not still():
            return False
        try:
            return self.own_steam.settle(self.client, account, world_id, still)
        except SocialError as error:
            log.info("Your Steam account isn't in a world of yours yet: %s", error.code)
            if error.code in ("not_found", "not_there"):   # a sharever.app without the route: not before each start
                self.no_rights_there.add((account, str(world_id).lower()))
        except Exception as error:   # noqa: BLE001 - its text could hold the ID: only the kind is logged
            log.warning("Your Steam account isn't in a world of yours yet (%s)", type(error).__name__)
        return False

    def _settled(self, world_id, work):
        """``work`` (a Start) for the worker, with the creator's Steam account sent first: sharever.app sends the admin
        list to the PC that starts the world right with it. The start waits SETTLE_WAIT seconds at most."""
        account = self.account()
        key = (account, str(world_id).lower())
        owned = {str(owner_of).lower() for owner_of in self.worlds_owned[1]} if self.worlds_owned[0] == account else ()

        def ask():
            if (key[1] in owned and key not in self.no_rights_there and self.own_steam.known(account) is not None
                    and not self.own_steam.has(account, world_id)):
                first = threading.Thread(target=self._settle_own, args=(account, world_id), daemon=True,
                                         name="own-steam")
                first.start()
                first.join(SETTLE_WAIT)
            return work()
        return ask

    def keep_own_steam(self, steam_id, callback=None, *, has=None, first=None, account=None):
        """The player gave ``steam_id`` (a Steam ID, or None: the one known already) as theirs with a press. It is
        kept for this account, and goes to ``first`` (a new world) now. ``has``: the world that press gave it to already.
        The other worlds they created get it one by one (_look_rights), each before its next start at the latest.
        ``account``: who pressed; nothing happens for anyone else. callback(how many other worlds they created)."""
        now = self.account()
        account = now if account is None else account
        if account is None or account != now:
            return False
        owned = self.worlds_owned[1] if self.worlds_owned[0] == account else ()
        for world in (has, first):
            if world is not None:
                self.steam_wanted.pop((account, str(world).lower()), None)
                self.no_rights_there.discard((account, str(world).lower()))

        def work():
            if account != self.account():
                return 0
            if steam_id is not None:
                self.own_steam.keep(account, steam_id)
            if has is not None:
                self.own_steam.leave_out(account, has, False)
                if str(has) in owned:
                    self.own_steam.mark(account, has)
                self.own_steam.went(account, has, self.own_steam.known(account))
                self.own_steam.tell(account, has, False)
            if first is not None:
                self.own_steam.mark(account, first, on=False)   # asked for on purpose: looked at again
                self._settle_own(account, first)
            return sum(str(world) not in (has, first) and not self.own_steam.left_out(account, world) for world in owned)

        return self._submit(work, lambda others, _error: callback(others or 0) if callable(callback) else None)

    def leave_out_steam(self, world_id):
        """A world made with Make me an admin in ARK off: no account is sent for it by itself."""
        account = self.account()
        if account is not None:
            self._submit(lambda: self.own_steam.leave_out(account, world_id), lambda *_: None)

    def steam_left_out(self, world_id):
        return self.own_steam.left_out(self.account(), world_id)

    def sent_my_steam(self, world_id):
        """This PC sent the account known now for this world: its list holds exactly that one."""
        return self.own_steam.sent_known(self.account(), world_id)

    def known_steam(self):
        """The Steam ID the account signed in now gave on this PC, or None. Never shown or logged."""
        return self.own_steam.known(self.account())

    def known_crews(self):
        """The crews when this account's list was read less than CREWS_FRESH seconds ago, else None: a waiting leave
        must know which worlds a crew has now."""
        read = self.crews_read
        if read is None or read[0] != self.account() or self.now() - read[1] > CREWS_FRESH:
            return None
        return self.crews

    def _crew_joins(self, crews):
        """On the worker: [(crew name, member name)] new in the crews you own since the last read on this account
        (the first read on an account only remembers), and the store updated."""
        from .seen_store import account_key, crew_joins
        account = account_key(getattr(self.session, "device_id", None))
        if account is None or self.seen_crews.path is None:
            return []
        try:
            joins, state = crew_joins(self.seen_crews.load(account), crews)
            self.seen_crews.save(account, state)
        except Exception as error:   # noqa: BLE001 - a notice is never worth a failed friends read
            log.info("Crew members seen: %s", type(error).__name__)
            return []
        return [(crew.name, member.label) for crew, member in joins]

    def _then_refresh(self, callback, action, overrides=None):
        def done(result, error):
            callback(result, None if error is None else message(error, action, overrides))
            if error is None or error.code in ("already_friends", "conflict"):
                self.next_refresh = 0
                self.refresh(force=True)
        return done

    def add_friend(self, handle, callback):
        return self._submit(lambda: self.client.request_friend(handle),
                            self._then_refresh(callback, "send that friend request"))

    def respond(self, person, accept, callback):
        return self._submit(lambda: self.client.respond(person.request_id, accept),
                            self._then_refresh(callback, "answer that request"))

    def join_crew(self, code, callback):
        return self._submit(lambda: self.client.join_crew(code),
                            self._then_refresh(callback, "join that crew", CREW_ERRORS))

    def _fetch_work(self, error):
        """sharever.app took a start, save or stop: this PC may be the one to do it, so it asks for its work now.
        Waiting for the next heartbeat cost up to a minute after every press of Start."""
        report = getattr(self.session, "report_now", None)
        if error is None and callable(report):
            report()

    def _start_asked(self, world_id):
        """Tell start_asked. Returns done(error code or None): a clear no undoes what it did."""
        undo = self.start_asked(world_id) if callable(self.start_asked) else None
        return lambda code: undo() if undo is not None and code is not None and code not in TRANSIENT else None

    def _asking(self, world_id, action, key):
        def work():
            return self.client.request_world(world_id, action, key)
        return self._settled(world_id, work) if action == "start" else work

    def request_world(self, world_id, action, callback):
        """Start, save or stop a web world through sharever.app; callback(id, error text or None)."""
        key = uuid.uuid4().hex
        verb = {"start": "start that world", "stop": "stop that world", "save": "save that world"}[action]
        answered = self._start_asked(world_id) if action == "start" else lambda code: None
        def done(result, error):
            self._fetch_work(error)
            answered(None if error is None else error.code)
            callback(result, None if error is None else start_error(error, verb, REQUEST_ERRORS))

        return self._submit(self._unless_gone(world_id, self._asking(world_id, action, key)),
                            done) or answered("unlinked") or False

    def request_world_code(self, world_id, action, callback):
        """request_world with the error code too: callback(id, error text or None, error code or None)."""
        key = uuid.uuid4().hex
        verb = {"start": "start that world", "stop": "stop that world", "save": "save that world"}[action]
        answered = self._start_asked(world_id) if action == "start" else lambda code: None
        def done(result, error):
            self._fetch_work(error)
            answered(None if error is None else error.code)
            callback(result, None if error is None else start_error(error, verb, REQUEST_ERRORS),
                     None if error is None else start_code(error))

        return self._submit(self._unless_gone(world_id, self._asking(world_id, action, key)),
                            done) or answered("unlinked") or False

    def set_appear_offline(self, value, callback):
        """callback(the value sharever.app keeps, error text or None)."""
        return self._submit(lambda: self.client.set_appear_offline(value),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "change how friends see you")))

    def set_presence_mode(self, mode, callback):
        """Online / Invisible / Offline (0.5.0); callback(the mode sharever.app keeps, error text or None)."""
        return self._submit(lambda: self.client.set_presence_mode(mode),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "change how friends see you")))

    @property
    def crew(self):
        """True when sharever.app takes crew hosting from Connect (2.7) and this heartbeat offers it."""
        return self.requests and getattr(self.session, "crew_replicas", False) is True

    def _keys(self):
        if self.attempts is None:
            return {}
        try:
            data = json.loads(self.attempts.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_keys(self, keys):
        if self.attempts is None:
            return
        try:
            self.attempts.parent.mkdir(parents=True, exist_ok=True)
            staged = self.attempts.with_name(self.attempts.name + ".tmp")
            staged.write_text(json.dumps(keys), encoding="utf-8")
            os.replace(staged, self.attempts)
        except OSError:
            log.warning("The claim key couldn’t be kept")

    def claim_key(self, world_id, attempt=None):
        """The idempotency key of this start attempt's next claim. The same one again while the last claim
        may not have reached sharever.app (a network error, Connect closed): it never claims twice."""
        world_id = str(world_id).lower()
        keys = self._keys()
        entry = keys.get(world_id) if isinstance(keys.get(world_id), dict) else None
        if (entry is not None and not entry.get("settled") and entry.get("attempt") == attempt
                and isinstance(entry.get("key"), str) and time.time() - float(entry.get("at", 0)) < 3600):
            return entry["key"]
        key = uuid.uuid4().hex
        keys = {name: item for name, item in keys.items() if isinstance(item, dict)
                and time.time() - float(item.get("at", 0)) < 86400}
        keys[world_id] = {"attempt": attempt, "key": key, "settled": False, "at": time.time()}
        self._save_keys(dict(list(keys.items())[-32:]))
        return key

    def _settle_key(self, world_id, key):
        keys = self._keys()
        entry = keys.get(str(world_id).lower())
        if isinstance(entry, dict) and entry.get("key") == key:
            entry["settled"] = True
            self._save_keys(keys)

    def claim_host(self, world_id, continue_from_last, callback, *, holds=None, attempt=None):
        """callback(new host epoch, error text or None, error code or None, latest save or None).
        The latest save comes with needs_latest_save: what this PC has to get from its crew first.

        A heartbeat goes first and the claim waits for its answer (at most HEARTBEAT_WAIT seconds), so
        sharever.app knows the copy this PC holds before it decides. ``holds`` {"sha256", "sizeBytes"}: the
        save verified in place here, sent to a site that takes it (2.12)."""
        if not self.available:
            return False
        minor = getattr(self.session, "site_minor", 0) or 0
        holds = holds if holds and minor >= HOLDS_MINOR else None
        # The key is reused only for the very same request: a "continue from my copy" or "clear and start
        # here" claim, or one holding another save, is a new request and gets its own key (0.4.8).
        shape = [bool(continue_from_last), (holds or {}).get("sha256")]
        key = self.claim_key(world_id, shape if attempt is None else [attempt, *shape])
        answered = self._start_asked(world_id)

        def done(result, error):
            text = None
            if error is None or error.code not in TRANSIENT:
                self._settle_key(world_id, key)
            # Who sharever.app waits for, in plain words for the card (2.12 waitingFor, 2.13 deviceName).
            self.__dict__.setdefault("claim_refusals", {})[str(world_id).lower()] = {
                "waitingFor": getattr(error, "waiting_for", None), "deviceName": getattr(error, "device_name", None),
                "since": getattr(error, "since", None)} if error is not None else None
            if error is not None:
                text = start_error(error, "start that world here", CLAIM_ERRORS)
                if error.code == "needs_latest_save" and getattr(error, "latest", None) is None:
                    text = NO_LATEST   # the site didn't say which save: nothing to fetch
            self._fetch_work(error)
            answered(None if error is None else error.code)
            callback(result, text, None if error is None else start_code(error), getattr(error, "latest", None))

        def claim():
            if not self._submit(self._unless_gone(world_id, self._settled(world_id, lambda: self.client.claim_host(
                    world_id, key, continue_from_last, **({"holds": holds} if holds else {})))), done):
                answered("unlinked")
                callback(None, "Sign in to Sharever first.", "unlinked", None)

        heartbeat = getattr(self.session, "heartbeat_then", None)
        if not callable(heartbeat):
            claim()
            return True
        sent = []

        def beat(ok=False):
            if sent or self.closed:
                return
            sent.append(ok)
            claim()

        heartbeat(beat)
        if not sent:
            QTimer.singleShot(HEARTBEAT_WAIT * 1000, self, beat)
        return True

    @property
    def parity(self):
        """True when sharever.app takes the 2.8 calls from Connect (appParity is in this heartbeat)."""
        return self.crew and getattr(self.session, "app_parity", False) is True

    def call(self, path, body, callback, action="do that", only_if=None):
        """One contract 2.8 call. callback(reply or None, error text or None, error code or None). ``only_if``: asked
        on the worker right before the call goes out; False sends nothing (code "not_asked")."""
        saved = None
        if path == "worlds/update" and self.update_guard is not None:
            saved = self.update_guard(body)
            if saved is False:
                from .views.start_guard import KEPT
                callback(None, KEPT, "kept_start")
                return True

        listing, sent = path == "worlds/list", []
        account = self.account() if listing else None

        def done(result, error):
            code = call_code(error)
            if listing and error is None:
                self._took_worlds(result, account, sent[-1])   # first: the caller may ask gone_world
            if error is None and callable(saved):
                saved(body.get("worldId"))
            if path == "worlds/in-game-admins" and getattr(error, "status", None) in (404, 501):
                code = "not_there"   # whatever word came with it: this site doesn't keep that list
            if path == "worlds/update" and error is None:
                self.world_updated.emit(body, result)   # first: the caller's own words use the new values
            elif path == "worlds/get" and error is None:
                self.world_read.emit(body, result)
            callback(result, None if error is None else message(error, action, PARITY_ERRORS), code)

        features = self.features
        self._probe()   # quiet: a no or an unknown keeps today's behaviour; a yes tells the window

        def ask():
            if only_if is not None and only_if() is not True:
                raise SocialError("not_asked")
            world_id = (body or {}).get("worldId")
            if world_id and path not in ALWAYS_ASKED:
                need_world(self, world_id)
            if listing:
                sent.append(self.now())
            if any(key in (body or {}) for key in OVERRIDE_FIELDS) and not features.overrides:
                features.check()   # these fields may only go once the release is known
            return self.client.parity(path, features.outgoing(body))

        return self._submit(ask, done, read=path in READS)

    def set_host_opt_out(self, value, callback):
        return self._submit(lambda: self.client.set_host_opt_out(value),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "change whether this PC hosts")))

    def members(self, world_id, callback):
        return self._submit(self._unless_gone(world_id, lambda: self.client.members(world_id)),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "read who can join", WORLD_ERRORS)),
                            read=True)

    def invite(self, world_id, user_ids, callback):
        """Invite each friend in ``user_ids``; callback(count invited, error text or None)."""
        client, people = self.client, tuple(user_ids)

        def work():
            invited = 0
            for user_id in people:
                try:
                    client.invite(world_id, user_id)
                except SocialError as error:
                    if error.code != "conflict":   # already a member counts as done
                        if invited:
                            return invited, error
                        raise
                invited += 1
            return invited, None

        def done(result, error):
            if error is not None:
                callback(0, message(error, "send the invites", WORLD_ERRORS))
                return
            invited, partial = result
            callback(invited, None if partial is None else message(partial, "send every invite", WORLD_ERRORS))

        return self._submit(self._unless_gone(world_id, work), done)

    def close(self):
        self.closed = True
        self.busy = 0   # what is still out is never told
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.readers.shutdown(wait=False, cancel_futures=True)
