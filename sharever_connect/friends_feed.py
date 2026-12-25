"""The Friends page's data: friends, requests, crews and the blocked list read from sharever.app on a steady
schedule, and every action on them. Built on SocialModel: its one worker thread runs every call, so two calls
never run at once (sharever.app serialises them per device anyway).

Reads: social/friends every 10 s while the Friends page is on screen and every 30 s otherwise; social/crews
every 45 s and after a crew action; social/blocked only when its tab opens and after a block or unblock. After
any action of the player's own, friends are read once more. While the live line is proven (live.py) a change is read
within a second and these looks only catch what time alone changes, so they come less often. When sharever.app says "too many", the interval
doubles up to a minute and the last good list stays, with its age.

Nothing here logs a name, a username or an id: logs say what kind of call failed, nothing more."""

import json
import logging
import re
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import matching
from .background import NewestRead
from .social import READS, Crew, Friends, Person, Presence, SocialError, plain
from .who_plays import stale

log = logging.getLogger("sharever.friends")

FRIENDS_VISIBLE_EVERY = 10   # seconds between friends reads while the Friends page is on screen
FRIENDS_EVERY = 30           # ...and while it isn't
CREWS_EVERY = 45
LIVE_VISIBLE_EVERY = 25      # the same three while sharever.app tells Connect of every change (live.py)
LIVE_EVERY = 45
LIVE_CREWS_EVERY = 180
BACKOFF_MAX = 60             # rate_limited doubles the interval up to this
HOST_SWITCH_HOLD = 6         # seconds the Can host switch rests after a change (presence: 10 calls a minute)
TICK_MS = 1000
CAN_CANCEL_REQUEST = True    # social/friend-remove takes back a request you sent
CAN_REPORT = False           # Report a problem takes no prefilled subject: Report stays hidden

SEARCH = re.compile(r"[a-z0-9_]{3,20}")
INVITE_CODE = re.compile(r"[0-9a-f]{32}")
SEARCH_MAX = 8
WORLD_RUNS = "world_runs"    # delete_crew's own refusal: a world of the crew runs
SAVE_HERE = "save_here"      # leave_crew's own refusal: this PC has, or may have, a world's newest save
MEMBERS_FOR = 60             # seconds a read of the worlds' member lists is used for "You share ..."
MEMBERS_MAX_WORLDS = 20      # more worlds than this: not read at all (the hint just doesn't show)

GENERIC = "Couldn’t do that right now. Try again in a moment."
TOO_MANY = "Too many tries. Try again in a minute."
UNLINKED = "This PC is signed out."
NOBODY = ("Nobody has the name “{typed}”. Check the spelling.")
ERRORS = {
    "send": {"forbidden": "Choose your own name first.", "conflict": "Your friends list is full (300).",
             "already_friends": "You’re already friends.", "rate_limited": TOO_MANY[:-1] + ", or tomorrow."},
    "respond": {"not_found": "That request is no longer there."},
    "join_crew": {"not_found": "That code doesn’t match a crew.",
                  "conflict": "The crew is full, or you’re already in 30 crews.",
                  "expired": "That invite code has expired. Ask the crew’s owner for a new one."},
    "leave_crew": {"forbidden": "The owner can’t leave; delete the crew instead."},
    "delete_crew": {"forbidden": "Only the crew’s owner can delete it.", "not_found": "This crew is gone already.",
                    WORLD_RUNS: "A world of this crew is running. It has to stop first."},
}


def error_text(code, action=""):
    """What to say when ``action`` failed with ``code``: calm words, never a stack trace."""
    special = ERRORS.get(action, {})
    if code in special:
        return special[code]
    if code == "not_found" and action == "send":
        return NOBODY
    if code == "rate_limited":
        return TOO_MANY
    if code == "unauthorized":
        return UNLINKED
    return GENERIC


NO_MATCH = "No name starts with “{typed}”"
NO_MATCH_HINT = "Check the spelling, or ask your friend."
SEARCH_HINT = "Type at least 3 letters."
SEARCHING = "Searching…"
CANT_BE = "Names have 3 to 20 characters: a to z, 0 to 9 and _"


def nobody_text(typed):
    """A send that sharever.app answered not_found (it never says more, so neither does Connect)."""
    return NOBODY.format(typed=plain(typed, 40))


def no_match_text(typed):
    """A search with no match."""
    return NO_MATCH.format(typed=plain(typed, 40))


def search_query(text):
    """The query to search for, or None when ``text`` can't be a username (then nothing is called)."""
    value = (text or "").strip().removeprefix("@").strip().lower()
    return value if SEARCH.fullmatch(value) else None


def invite_code(text):
    """A crew invite code as sharever.app takes it (32 lowercase hex), or None."""
    value = "".join((text or "").split()).lower()
    return value if INVITE_CODE.fullmatch(value) else None


IN_GAME = ("hosting", "playing", "starting")


def group_of(person):
    presence = person.presence
    if presence is None or not presence.online:
        return "offline"
    return "game" if presence.activity in IN_GAME else "online"


GROUPS = (("game", "In a game"), ("online", "Online"), ("offline", "Offline"))


def person_matches(person, query):
    """True when ``query`` finds ``person`` by name or username (matching), or is empty. "@name" is a username."""
    return matching.matches((query or "").strip().removeprefix("@"), person.name, (person.handle,))


def crew_matches(crew, query):
    """A crew is found by its name or by anyone in it."""
    return matching.matches(query, crew.name) or any(person_matches(member, query) for member in crew.members)


def grouped(people, query=""):
    """{group: [people]} in the page's order (in a game, online, offline; then by name), filtered by ``query``
    on the name or username. sharever.app sends the list sorted by id, so the order is made here."""
    result = {key: [] for key, _ in GROUPS}
    for person in people:
        if person_matches(person, query):
            result[group_of(person)].append(person)
    for members in result.values():
        members.sort(key=lambda p: (p.label.casefold(), p.user_id))
    return result


def online_count(people):
    return sum(1 for person in people if person.presence is not None and person.presence.online)


class FriendsFeed(QObject):
    """Friends, requests, crews and blocked players for the page, kept fresh; and the actions on them.

    ``social`` is SocialModel (its client may be a fake). ``seen_path`` keeps the request ids the player has
    seen on the Requests tab, so the sidebar's count shows only new ones, across restarts."""

    changed = Signal()
    arrived = Signal(object)   # Person: a friend request that came in since the last read

    def __init__(self, social, parent=None, *, seen_path=None, now=time.monotonic):
        super().__init__(parent)
        self.social, self.now = social, now
        self.seen_path = Path(seen_path) if seen_path is not None else None
        self.visible = False
        self.live = lambda: False     # live.attach: whether the live line is proven
        self.friends_due = 0.0
        self.crews_due = 0.0
        self.interval = None          # set while backing off (rate_limited)
        self.friends_at = None        # monotonic time of the last good friends read
        self.was_unsure = False       # whether the page was last told that nobody's presence is known (look)
        self.reading = False
        self.refresh_wanted = None    # the Refresh button's callback, waiting for the read on its way
        self.loaded = False
        self.error = ""
        self.blocked = ()
        self.blocked_loaded = False
        self.profile = None           # {"handle", "displayName", "hostOptOut", ...} from account/profile
        self.host_hold_until = 0.0
        self.members = {}             # worldId -> frozenset of member user ids, or None when it couldn't be read
        self.members_names = {}
        self.members_for = ()
        self.members_at = None
        self.members_reading = False
        self.baseline = None          # request ids known at the first read: no toast for those
        self.toasted = set()
        self.searching = NewestRead(self, "friend search")
        self.seen = self._read_seen()
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        social.changed.connect(self.changed)

    # State ------------------------------------------------------------------------------------------
    @property
    def friends(self):
        """The friends as sharever.app last sent them; who is online and what they do only while that still counts."""
        lists = self.social.friends
        if not self.unsure():
            return lists
        if self._unsure_of is None or self._unsure_of[0] is not lists:
            self._unsure_of = lists, replace(lists, friends=tuple(
                replace(person, presence=Presence(known=False)) for person in lists.friends))
        return self._unsure_of[1]

    _unsure_of = None

    def unsure(self):
        return stale(None if self.friends_at is None else self.now() - self.friends_at)

    def look(self):
        """Every few seconds (who_plays.Follow): the pages hear when the last answer got too old."""
        if self.unsure() != self.was_unsure:
            self.was_unsure = not self.was_unsure
            self.changed.emit()

    @property
    def crews(self):
        return self.social.crews

    @property
    def available(self):
        return self.social.available

    @property
    def parity(self):
        return bool(getattr(self.social, "parity", False))

    def gate(self):
        """Why the page can't show anybody; a list read before stays while only the connection is down."""
        return "" if self.loaded and getattr(self.social, "lost", False) is True else self.social.gate()

    def my_handle(self):
        handle = (self.profile or {}).get("handle")
        return plain(handle, 40) if isinstance(handle, str) else ""

    def my_name(self):
        name = (self.profile or {}).get("displayName")
        return plain(name) if isinstance(name, str) else ""

    def is_me(self, person):
        handle = self.my_handle()
        return bool(handle) and person.handle.casefold() == handle.casefold()

    def host_opt_out(self):
        value = (self.profile or {}).get("hostOptOut")
        return value if type(value) is bool else None

    def unseen(self):
        """Incoming requests the player hasn't seen on the Requests tab yet: the sidebar's count."""
        return [person for person in self.friends.incoming if person.request_id not in self.seen]

    def badge(self):
        return len(self.unseen())

    def mark_seen(self):
        ids = {person.request_id for person in self.friends.incoming if person.request_id}
        if ids - self.seen:
            self.seen |= ids
            self._write_seen()
            self.changed.emit()

    def age(self):
        """Seconds since the last good friends read, or None."""
        return None if self.friends_at is None else max(0, int(self.now() - self.friends_at))

    def age_text(self):
        """ "Updated 40 s ago" while the shown list is older than a normal read, else ""."""
        age = self.age()
        if age is None or age < 2 * FRIENDS_EVERY and not self.interval and not self.error:
            return ""
        return f"Updated {age} s ago" if age < 120 else f"Updated {age // 60} min ago"

    # Schedule ---------------------------------------------------------------------------------------
    def start(self):
        self.timer.start()
        self.tick()

    def stop(self):
        self.timer.stop()

    def set_visible(self, visible):
        """The Friends page came on screen (read now when the list is older than the visible interval)."""
        visible = bool(visible)
        if visible == self.visible:
            return
        self.visible = visible
        if visible:
            self.friends_due = min(self.friends_due, (self.friends_at or 0) + FRIENDS_VISIBLE_EVERY)
            if self.profile is None:
                self.load_profile()
            self.tick()

    def friends_every(self):
        if self.interval:
            return self.interval
        if self.live():
            return LIVE_VISIBLE_EVERY if self.visible else LIVE_EVERY
        return FRIENDS_VISIBLE_EVERY if self.visible else FRIENDS_EVERY

    def friends_changed(self):
        """sharever.app says something about friends changed: read them now (after a read under way, once more)."""
        if not self.interval:   # "too many" still holds: the next look comes when it said
            self.friends_due = 0.0
            self.tick()

    def crews_changed(self):
        self.crews_due = 0.0
        self.tick()

    def tick(self):
        if self.reading or not self.available:
            return False
        now = self.now()
        if min(self.friends_due, self.crews_due) <= now and not self._room():
            return False   # the next tick asks again; the calls left are the player's own
        if now >= self.friends_due:
            return self.read_friends()
        if now >= self.crews_due:
            return self.read_crews()
        return False

    def _room(self):
        room = getattr(self.social, "room", None)
        return room() if callable(room) else True

    def read_friends(self, then=None):
        client = self.social.client
        self.reading = True
        self.friends_due = self.now() + self.friends_every()

        def done(result, error):
            self.reading = False
            if error is None:
                self._took_friends(result)
            else:
                self._failed(error)
            if then is not None:
                then(error)
            self._next()

        return self._run(client.friends, done, read=True)

    def backing_off(self):
        """Seconds left of the pause sharever.app asked for ("too many requests"), or 0."""
        return max(0, self.friends_due - self.now()) if self.interval else 0

    def refresh(self, then):
        """Read friends with their requests, then the crews, now and once (the Refresh button). ``then(error)`` when
        both are in, or with the first error. A read on its way is waited for. False: not available, or in the
        pause sharever.app asked for (nothing is sent then)."""
        if not self.available or self.backing_off():
            return False
        if self.reading:
            self.refresh_wanted = then
            return True

        def friends_read(error):
            if error is None:
                self.read_crews(then)
            else:
                then(error)

        self.read_friends(friends_read)
        return True

    def read_crews(self, then=None):
        client = self.social.client
        self.reading = True
        self.crews_due = self.now() + (LIVE_CREWS_EVERY if self.live() else CREWS_EVERY)
        account = getattr(self.social, "account", None)
        account = account() if callable(account) else None

        def done(result, error):
            self.reading = False
            if error is None:
                took = getattr(self.social, "took_crews", None)
                if callable(took):
                    took(result, account)
                else:
                    self.social.crews = tuple(result)
            elif error.code == "rate_limited":
                self.crews_due = self.now() + BACKOFF_MAX
            if then is not None:
                then(error)
            self._next()

        return self._run(client.crews, done, read=True)

    def _next(self):
        """Another read that is due goes next, one at a time, without waiting for the next tick."""
        wanted, self.refresh_wanted = self.refresh_wanted, None
        if wanted is not None:   # Refresh was pressed while a read was on its way
            if self.reading:
                self.refresh_wanted = wanted
            elif not self.refresh(wanted):
                wanted(SocialError("rate_limited" if self.available else "network"))
            return
        now = self.now()
        if now >= self.friends_due or now >= self.crews_due:
            QTimer.singleShot(0, self, self.tick)

    def read_members(self, worlds, then=None):
        """Read who is in each of ``worlds`` ((worldId, name) pairs from the Worlds list Connect holds), one world
        after another in a single worker call, at most once a minute; ``then()`` once they're in. Nothing is
        read per friend. A world whose list couldn't be read is remembered as unknown."""
        worlds = tuple((w, n) for w, n in worlds if w)[:MEMBERS_MAX_WORLDS + 1]
        if not worlds or len(worlds) > MEMBERS_MAX_WORLDS:
            return False
        fresh = self.members_at is not None and self.now() - self.members_at < MEMBERS_FOR
        if fresh and tuple(w for w, _n in worlds) == self.members_for:
            return False
        if self.members_reading:
            return False
        self.members_reading = True
        client = self.social.client

        def work():
            found = {}
            for world_id, _name in worlds:
                if not self._room():
                    found[world_id] = None   # unknown for now: read again in a minute
                    continue
                try:
                    found[world_id] = frozenset(p.user_id for p in client.members(world_id).members)
                except Exception:   # noqa: BLE001 - a list that can't be read is unknown, never "not shared"
                    found[world_id] = None
            return found

        def done(result, error):
            self.members_reading = False
            if error is None and isinstance(result, dict):
                self.members = dict(result)
                self.members_names = dict(worlds)
                self.members_for = tuple(w for w, _n in worlds)
                self.members_at = self.now()
                if then is not None:
                    then()

        return self._run(work, done, read=True)

    def shared_worlds(self, person, worlds):
        """Worlds of ``worlds`` (ids) ``person`` is in, and whether every list was read: (names, complete), or
        None when the lists aren't loaded for these worlds."""
        if self.members_at is None or not worlds or tuple(worlds) != self.members_for:
            return None
        names, complete = [], True
        for world_id in worlds:
            members = self.members.get(world_id)
            if members is None:
                complete = False
            elif person.user_id in members:
                names.append(self.members_names.get(world_id) or "")
        return names, complete

    def is_member(self, world_id, person):
        members = self.members.get(world_id) if self.members_at is not None else None
        return None if members is None else person.user_id in members

    def read_blocked(self):
        def done(result, error):
            if error is None:
                self.blocked = tuple(Person.read(item) for item in (result or {}).get("blocked") or ())
                self.blocked_loaded = True

        return self._call("social/blocked", {}, done)

    def load_profile(self, then=None):
        def done(result, error):
            if error is None and isinstance(result, dict):
                self.profile = dict(result)
                try:
                    self.changed.emit()   # the sidebar footer shows the username from it
                except RuntimeError:   # the feed went with its window before the answer came
                    pass
            if then is not None:
                then(error)

        return self._call("account/profile", {}, done)

    def _took_friends(self, friends):
        self.social.friends = friends
        self.social.loaded = self.loaded = True
        self.social.error = self.error = ""
        self.interval = None
        self.friends_at = self.now()
        ids = {person.request_id for person in friends.incoming if person.request_id}
        if self.baseline is None:
            self.baseline = ids   # the first read: what was already waiting shows in the count, not as toasts
            return
        for person in friends.incoming:
            if person.request_id and person.request_id not in self.baseline | self.toasted | self.seen:
                self.toasted.add(person.request_id)
                self.arrived.emit(person)
        self.baseline |= ids

    def _failed(self, error):
        if error.code == "rate_limited":
            self.interval = min(BACKOFF_MAX, 2 * self.friends_every())
            self.friends_due = self.now() + self.interval
            return
        if not self.loaded:
            self.error = error_text(error.code)
        else:
            self.error = ""   # the last good list stays; its age shows

    def after_action(self, crews=False):
        """Read friends once more (and crews after a crew action) as soon as the worker is free."""
        self.friends_due = 0.0
        if crews:
            self.crews_due = 0.0
        QTimer.singleShot(0, self, self.tick)

    # Calls ------------------------------------------------------------------------------------------
    def _run(self, work, done, read=False):
        """``work`` on the social worker; ``done(result, SocialError or None)`` on the UI thread. Never raises.
        Afterwards a read that came due meanwhile goes next."""
        def finished(result, error):
            try:
                done(result, error)
            finally:
                self._next()

        try:
            submitted = self.social._submit(work, finished, **({"read": True} if read else {}))
        except Exception:   # noqa: BLE001 - a call that can't start is a calm error, never a crash
            log.exception("A friends call couldn't start")
            submitted = False
        if not submitted:
            self.reading = False
            QTimer.singleShot(0, self, lambda: done(None, SocialError("network")))   # no _next: not available
        return submitted

    def _call(self, path, body, done):
        client = self.social.client
        return self._run(lambda: client.parity(path, body), done, read=path in READS)

    def _action(self, work, callback, action, crews=False, after=True):
        """Run an action; ``callback(result, error text or None, code or None)``; then read again."""
        def done(result, error):
            text = None if error is None else error_text(error.code, action)
            try:
                callback(result, text, None if error is None else error.code)
            except Exception:   # noqa: BLE001 - the page's own reaction must not stop the refresh
                log.exception("A friends callback failed")
            if after:
                self.after_action(crews)

        return self._run(work, done)

    def send_request(self, handle, callback):
        """Send a friend request. callback(landed, error, code): landed is "friends" when sharever.app made you
        friends at once (they had asked you), "outgoing" when the request waits, None on an error."""
        client = self.social.client

        def done(result, error):
            if error is not None:
                callback(None, error_text(error.code, "send"), error.code)
                self.after_action()
                return
            wanted = handle.strip().removeprefix("@").casefold()

            def landed(_error):
                if any(p.handle.casefold() == wanted for p in self.friends.friends):
                    callback("friends", None, None)
                else:
                    callback("outgoing", None, None)

            self.read_friends(then=landed)

        return self._run(lambda: client.request_friend(handle), done)

    answering = frozenset()   # requests with an answer on its way

    def respond(self, person, accept, callback):
        """Accept or decline once: a second answer to the same request (a double click, or Accept on its row and
        on its toast) is dropped until the first is back; it used to fail and show an error after "You're now
        friends". Returns False when dropped."""
        key = person.request_id
        if key in self.answering:
            return False
        client = self.social.client
        self.answering = self.answering | {key}

        def answered(result, error, code):
            self.answering = self.answering - {key}
            callback(result, error, code)

        sent = self._action(lambda: client.respond(key, accept), answered, "respond")
        if not sent:
            self.answering = self.answering - {key}
        return sent

    def cancel_request(self, person, callback):
        return self._action(lambda: self.social.client.parity("social/friend-remove", {"userId": person.user_id}),
                            callback, "cancel")

    def remove_friend(self, person, callback):
        return self._action(lambda: self.social.client.parity("social/friend-remove", {"userId": person.user_id}),
                            callback, "remove")

    def block(self, person, callback):
        def done(result, error, code):
            callback(result, error, code)
            if error is None:
                self.read_blocked()
        return self._action(lambda: self.social.client.parity("social/block", {"userId": person.user_id}),
                            done, "block")

    def unblock(self, person, callback):
        def done(result, error, code):
            callback(result, error, code)
            self.read_blocked()
        return self._action(lambda: self.social.client.parity("social/unblock", {"userId": person.user_id}),
                            done, "unblock")

    def search(self, text, callback):
        """callback(players, error): players are dicts (Person, isFriend, pending), at most SEARCH_MAX.
        Nothing is called when ``text`` can't be a username: returns False.

        A search has its own thread, not the social worker: there a new one waited for every older one and for
        whatever else was being read. Only the newest search calls back."""
        query = search_query(text)
        if query is None:
            return False

        def done(result, error):
            if error is not None:
                callback(None, error_text(error.code, "search"))
                return
            players = []
            for item in ((result or {}).get("players") or ())[:SEARCH_MAX]:
                try:
                    players.append({"person": Person.read(item), "isFriend": item.get("isFriend") is True,
                                    "pending": item.get("pending")})
                except (KeyError, AttributeError, TypeError):
                    continue
            callback(players, None)

        social, client = self.social, self.social.client
        if not self.available:
            self.searching.drop()
            QTimer.singleShot(0, self, lambda: done(None, SocialError("network")))
            return False

        def work():
            try:
                return client.parity("social/search", {"query": query}), None
            except SocialError as error:
                return None, error
            except Exception:   # noqa: BLE001 - never let a worker error vanish: show a generic failure
                log.exception("A friend search failed")
                return None, SocialError("server_error")

        def answered(answer):
            result, error = answer
            if error is not None:
                log.info("social/search failed: %s", error.code)
                if error.code == "unauthorized":
                    social.unauthorized()
            done(result, error)

        def ended():
            social.busy = max(0, social.busy - 1)

        social.busy += 1   # counted like every other call: the reads on a timer wait for it
        self.searching.ask(work, answered, ended=ended)
        return True

    def invite_to_world(self, world_id, person, callback):
        return self._action(lambda: self.social.client.invite(world_id, person.user_id), callback, "invite")

    def crew_code(self, crew, callback):
        """The crew's invite code (owners only: members get none, so nothing is asked for them)."""
        if crew.role != "owner":
            return False
        return self._action(lambda: self.social.client.parity("crews/invite", {"crewId": crew.crew_id}),
                            lambda result, error, code: callback((result or {}).get("inviteCode") if error is None
                                                                 else None, error, code),
                            "crew_code", after=False)

    def create_crew(self, name, callback):
        name = plain(name, 40)
        if not name:
            return False
        return self._action(lambda: self.social.client.parity("crews/create", {"name": name}), callback,
                            "create_crew", crews=True)

    def join_crew(self, text, callback):
        code = invite_code(text)
        if code is None:
            return False
        def join():
            joined = self.social.client.join_crew(code)
            self.social.worlds_listed = None   # its worlds aren't in the last list: none of them counts as gone by it
            return joined
        return self._action(join, callback, "join_crew", crews=True)

    def leave_crew(self, crew, callback, held_back=None):
        """``held_back((world id, name) pairs)``: the worlds that keep this PC in the crew (save_first). It is asked
        right before leaving, on the worker, with the crew's worlds as sharever.app lists them at that moment."""
        client = self.social.client

        def work():
            if held_back is not None:
                now = [item for item in client.crews() if item.crew_id == crew.crew_id]
                if held_back(tuple(crew.worlds) + tuple(world for item in now for world in item.worlds)):
                    raise SocialError(SAVE_HERE)
            return client.parity("crews/leave", {"crewId": crew.crew_id})

        return self._action(work, callback, "leave_crew", crews=True)

    def delete_crew(self, crew, callback, runs=None):
        """The owner's own crew, for all its members. ``runs(client)``: True while a world of it runs, asked right
        before deleting, on the worker."""
        client = self.social.client

        def work():
            if runs is not None and runs(client):
                raise SocialError(WORLD_RUNS)
            return client.parity("crews/delete", {"crewId": crew.crew_id})

        return self._action(work, callback, "delete_crew", crews=True)

    def kick(self, crew, person, callback):
        return self._action(lambda: self.social.client.parity("crews/kick", {"crewId": crew.crew_id,
                                                                            "userId": person.user_id}),
                            callback, "kick", crews=True)

    def can_switch_host(self):
        return self.now() >= self.host_hold_until

    def set_can_host(self, can_host, callback):
        """Your own Can host switch (presence/set hostOptOut). Rests HOST_SWITCH_HOLD s after each change."""
        if not self.can_switch_host():
            return False
        self.host_hold_until = self.now() + HOST_SWITCH_HOLD
        opt_out = not can_host

        def done(result, error, code):
            if error is None:
                self.profile = {**(self.profile or {}), "hostOptOut": bool(result) if type(result) is bool
                                else opt_out}
            callback(result, error, code)

        return self._action(lambda: self.social.client.set_host_opt_out(opt_out), done, "can_host", after=False)

    # Seen requests ----------------------------------------------------------------------------------
    def _read_seen(self):
        if self.seen_path is None:
            return set()
        try:
            data = json.loads(self.seen_path.read_text(encoding="utf-8"))
            return {str(item) for item in data.get("seen", ())} if isinstance(data, dict) else set()
        except (OSError, ValueError):
            return set()

    def _write_seen(self):
        if self.seen_path is None:
            return
        try:
            self.seen_path.parent.mkdir(parents=True, exist_ok=True)
            live = {person.request_id for person in self.friends.incoming}
            staged = self.seen_path.with_name(self.seen_path.name + ".tmp")
            staged.write_text(json.dumps({"seen": sorted(self.seen & live or self.seen)}), encoding="utf-8")
            staged.replace(self.seen_path)
        except OSError:
            log.info("Couldn't keep which friend requests were seen")


__all__ = ("FriendsFeed", "Friends", "Crew", "grouped", "group_of", "online_count", "error_text", "nobody_text",
           "person_matches", "crew_matches", "search_query", "invite_code", "no_match_text", "GROUPS", "CAN_CANCEL_REQUEST", "CAN_REPORT")
