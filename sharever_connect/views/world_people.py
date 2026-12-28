"""A world's People tab: who can join the world and what each may do, who plays now and who played before
(world_players), and inviting friends.

Two rights that have nothing to do with each other stand side by side (0.5.3, the owner: the old page "is very
misleading"): **Can kick and ban** is Sharever's (``worlds/member-role``, "admin" in the contract; until 0.5.6 it was
called Manages the world, and the owner took it for the right to start one, which it never gives), **Admin in ARK** is the game's own (``worlds/in-game-admin``). Only the world's creator changes them, removes
people (``worlds/member-remove``, after a question) and invites friends (``worlds/invite``); sharever.app refuses it
to everyone else. A row says only what is true: "now" only when this PC started ARK with that account on its list.

Until sharever.app has ``worlds/in-game-admins``, ARK's admins are the list of the PC that has the world (``ingame``:
the hosting panel, ingame_admins), in a card of its own.
"""

import time
from dataclasses import dataclass

import shiboken6
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import Dot, OneLine, Pill, Toggle, button, card, confirm, divider, hinted, icon, in_one_frame, label, still
from ..ingame_admins import ME
from ..popover import PopMenu
from ..social_qt import NOT_CONNECTED
from .friends import Avatar
from .moments import Waiting
from .parts import GAP as GAP_CARDS, PictureRow, TabHead
from .own_admin import STEAM_HERE, give, known_steam

PEOPLE_EVERY = 20   # seconds between quiet reads while the tab is on screen
PEOPLE_GAP = 3      # ...and at least this long between any two
READ_ONLY = "Only the world’s creator can invite or remove people and change what they may do."
MANAGES = "Can kick and ban"
MANAGES_ABOUT = "Kicks and bans players while the world runs on their PC, and messages everyone from any PC."
# Who may start it is another matter: its creator, and the crew it is for (world_user_may_host on sharever.app).
CREW_STARTS = "Nobody needs it to start the world: everyone in the crew can."
OWNER_STARTS = "It doesn’t let them start the world: only its creator can."
IN_ARK, IN_ARK_ABOUT = "Admin in ARK", "Can use ARK’s own commands, like cheat fly."
FRIEND_FIRST = "Add them as a friend first"
REQUESTED = "Friend request sent"
ARK_NEXT = "Admin in ARK from the next start"
ARK_WAITING = "Waiting for their Steam account"
ARK_WAITING_WHY = "It arrives when they join with an up-to-date Connect. Until then they aren’t an admin in ARK."
ARK_MINE_MISSING = "Not an admin in ARK yet. ARK needs your Steam account."
ADD_MINE = "Add my Steam account"
ARK_HOW = "In ARK, press Tab and type, for example, cheat fly."
HINT = "To use a change now: Save and stop, then Start."
OTHER_STEAM = "Use another Steam account…"
OTHER_ABOUT = ("Connect uses the account signed in to Steam now, for this world and the ones you make later. Only "
               "the PC that runs the world gets it.")
SIGN_IN_OTHER = "Sign in to the other one in Steam first, then try again."
ARK_UNCHANGED = "Who is an admin in ARK didn’t change"
ASKED_THERE = ("ARK needs their Steam account first. Connect adds it once they have joined one of your worlds.")
REMOVE_ALL = "They can’t join this world any more. You can invite them again later."
REMOVE_CREW = ("They lose what you allowed them here. If this world is for your crew, they can still play.")
GAP, MENU_ROOM = 12, 36
COLUMN, COLUMN_NARROW, NARROW = 176, 104, 690   # px: a right's column, and under which width it is the narrow one
ARRIVES = 20   # seconds until a list sharever.app sends to a running world is surely here
NO_FRIENDS = "Friends you add in Friends show up here to invite."
ALL_IN = "All your friends are in this world already."
# build18 (the owner): a world on this PC only takes no invites (no call puts it in the account), so its People card
# offers what does: a new world in the account, which friends can be invited to.
LOCAL_WHY = "This world is only on this PC, so nobody can be invited to it. Friends can join a new world."
GAME_TITLE = "Admin in ARK"
GAME_ABOUT = "They can use ARK’s commands here, like cheat fly. Works from the next start."
GAME_READ_ONLY = "Only the world’s creator can change this."
GAME_NOBODY = "Nobody is an admin in ARK."
GAME_SEEN = "Someone missing? Open this tab while they play in this world."
GAME_ELSEWHERE = "This list is on the PC that has the world now."
GAME_BRING = "To change it on this PC, start the world here first."
GAME_BUSY = "Connect is starting or stopping a world. The list shows once that’s done."
BY_HAND = "Admins added on this PC"
BY_HAND_ABOUT = "They are admins in ARK only while this PC runs the world."
# A save that is packed already keeps the list it was packed with, so a change can't promise the next start everywhere.
LATER_THERE = "If a friend starts this world before it runs here again, they get the old list."
LATER_OLD = ("PCs with an older Connect get the new list once the world has run on a PC with the newest one.")
GAME_FIRST = 8   # players who aren't admins, before Show everyone
NOT_THERE = ("not_there", "not_found", "invalid_request")   # answers of a site that doesn't keep this list
LOOK_AGAIN = 5   # seconds between looks whether sharever.app can be reached again
ASK_AGAIN = 30   # seconds before a list that got no answer is asked for again by itself


def local_people(layout, new_world):
    """The People card of a world on this PC only: why nobody is invited, and New world (``new_world()``)."""
    make = button("New world", lambda checked=False: new_world(), "secondary", "Plus")
    make.setAccessibleName("New world: make a world friends can join")
    layout.addWidget(TabHead("Only you", LOCAL_WHY))
    frame, body = card(spacing=0, margins=(20, 6, 20, 6))
    body.addWidget(PictureRow("pc", "Only on this PC", "", make))
    frame.new_world = make
    layout.addWidget(frame)
    return frame


@dataclass(frozen=True)
class Row:
    id: str
    name: str
    tag: str
    role: str        # "owner", "admin" (a manager) or "player"
    you: bool
    inside: bool     # has a place of their own in the world; False: plays here by the crew
    friend: bool
    asked: bool      # your friend request is on its way
    handle: str
    admin: bool | None   # ARK's admin, None: not read
    steam: bool | None   # sharever.app knows their Steam account
    crew: bool

    @property
    def user_id(self):
        return self.id

    @property
    def label(self):
        return self.name

    presence = None   # sharever.app's lists don't say who is online: no dot


class WorldPeopleTab(QWidget):
    """``players``: a WorldPlayers (who plays now, who played before), shown to owners and admins."""

    answers = Signal()   # queued: the first card is made once what arrived in this turn is all there

    def __init__(self, source, social, call, toast, players=None, changed=None, ingame=None):
        super().__init__()
        self.source, self.social, self.call, self.toast = source, social, call, toast
        self.changed = changed or (lambda: None)   # who can play changed: the world list is read again
        self.who = None                            # the owner's Who can play card (world_privacy), once read
        self.running = None                        # whether the world runs, as the world's page last said
        self.twice = set()                         # names that more than one person here has
        self.world_id = str(source[1].get("worldId") or "")
        self.role = str(source[1].get("role") or "")
        self.members = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.head = TabHead("People")
        self.inviting = self.invite_menu = None   # sharever.app takes an invite from the creator only
        if self.role == "owner":
            self.head.add(self.invite_button()).hide()
        column.addWidget(self.head)
        self.status = label("", "small", wrap=True)
        self.status.hide()
        column.addWidget(self.status)
        self.answered = False      # who can join was read, or couldn't be: only then the rows are shown
        self.shown = None          # what the People card was made of (show_people)
        self.slow = Waiting(self, self.say_loading)
        self.retry = button("Try again", self.load, "secondary")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        self.who_layout = QVBoxLayout()   # the owner's Who can play card goes here once the world is read
        self.who_layout.setContentsMargins(0, 0, 0, 0)
        cards = QVBoxLayout()
        cards.setSpacing(GAP_CARDS)
        column.addLayout(cards)
        cards.addLayout(self.who_layout)
        self.list_frame, self.list_body = card(spacing=10, margins=(20, 14, 20, 14))
        self.list_frame.hide()
        cards.addWidget(self.list_frame)
        self.ingame = ingame      # the hosting panel (ingame_admins), or None
        self.game_by_hand = ()    # beside sharever.app's list: who was added on this PC (AdminRow)
        self.game_mode = None     # "web": sharever.app keeps the list; "here": this PC does; None: not known yet
        self.game_rows, self.game_all, self.game_note, self.game_waiting = (), False, "", False
        self.game_seen, self.game_retry = 0, False
        self.game_asked = False    # sharever.app's list of admins in ARK is on its way
        self.together = None       # True: the first card waits for the end of this turn (show_people), then False
        self.answers.connect(self.all_there, Qt.ConnectionType.QueuedConnection)
        self.mine_now = None       # hosting_panel.admin_now for your own account
        self.changed_now = set()   # whose right in ARK changed here while the world runs: from its next start
        self.starting = False
        self.settled = False       # the Steam account kept on this PC was offered to this world
        self.narrow = False
        self.wanted = {}           # (user id, "role" or "ark") -> what was just switched, until the lists say it
        self.world_privacy, self.world_crew = "", ""
        self.manager_toggles, self.row_menus = {}, {}
        self.game_next = 0.0           # when a list that got no answer may be asked for again
        self.game_again = QTimer(self)
        self.game_again.setInterval(LOOK_AGAIN * 1000)
        self.game_again.timeout.connect(self.ask_game_again)
        self.toggles = {}
        self.game_frame, self.game_body = card(spacing=10, margins=(20, 16, 20, 16))
        self.game_frame.hide()
        cards.addWidget(self.game_frame)
        self.players = players
        if players is not None:
            players.setVisible(self.manages)
            cards.addWidget(players)
        self.feed_seen = self.feed_now()
        told = getattr(social, "changed", None)
        if hasattr(told, "connect"):
            told.connect(self.follow_feed)
        self.load()
        self.load_game()
        # Who joined, left or changed shows by itself: at once through the live line, else every PEOPLE_EVERY s.
        self.again = QTimer(self)
        self.again.setInterval(PEOPLE_EVERY * 1000)
        self.again.timeout.connect(self.read_quietly)

    def showEvent(self, event):
        super().showEvent(event)
        live = getattr(getattr(self.window(), "ctx", None), "live", None)
        if live is not None and not self.listens:
            self.listens = True
            live.nudged.connect(self.nudged)
        self.again.start()
        self.read_quietly()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.again.stop()

    def nudged(self, kind, world):
        if kind in ("members", "friends") and world in ("", self.world_id.lower()) and self.isVisible():
            self.read_quietly()

    def read_quietly(self):
        """Read who can join once more without a word on the page; it is only drawn again when it changed. Never
        while a change of the player's own is on its way (its answer reads anyway)."""
        if not self.members or self.pending or self.social is None or not self.isVisible():
            return
        soon = PEOPLE_GAP - (time.monotonic() - self.read_at)
        room = getattr(self.social, "room", None)
        if callable(room) and room() is False:
            soon = max(soon, 5)   # what is left this minute is for the player's own clicks
        if self.reading or soon > 0:   # not lost: once more when that read is over
            if not self.waiting:
                self.waiting = True
                QTimer.singleShot(int(max(0.2, soon) * 1000), self, self._read_waiting)
            return

        def done(result, error):
            self.reading = False
            if not shiboken6.isValid(self) or error or result is None or self.pending:
                return
            if self.seen_as(result) != self.seen:
                self.loaded(result, None)

        self.reading, self.read_at = True, time.monotonic()
        if not self.social.members(self.world_id, done):
            self.reading = False

    def _read_waiting(self):
        self.waiting = False
        self.read_quietly()

    @staticmethod
    def seen_as(result):
        return (frozenset((p.user_id, p.role, p.label, p.tag) for p in result.members),
                getattr(result, "privacy", ""), getattr(result, "crew_id", ""))

    listens, reading, waiting, read_at, seen = False, False, False, 0.0, None

    def feed_now(self):
        """Who is a friend, was asked, or is in a crew: what the rows and the invites here are made of."""
        feed = getattr(self.social, "friends", None)
        return (frozenset(p.user_id for p in getattr(feed, "friends", None) or ()),
                frozenset(p.user_id for p in getattr(feed, "outgoing", None) or ()),
                frozenset((c.crew_id, p.user_id) for c in getattr(self.social, "crews", ()) or () for p in c.members))

    def follow_feed(self):
        now = self.feed_now()
        if now == self.feed_seen:
            return
        before, self.feed_seen = self.feed_seen, now
        if self.world_crew and getattr(self.social, "crews_whole", True) is not False \
                and self.world_crew in {crew for crew, _person in before[2]} - {crew for crew, _person in now[2]}:
            self.crew_gone()
        if self.members:
            self.show_people()
            self.show_invites()

    def forget_crew(self):
        if self.source[0] == "web":
            self.source = (self.source[0], {**self.source[1], "crewId": None, "crewName": None})

    def crew_gone(self):
        """This world's crew was deleted: who can play is read and shown again, without it."""
        self.forget_crew()
        self.world_crew = ""
        self.drop_who()
        self.load()

    def drop_who(self):
        if self.who is not None:
            self.who.frame.hide()
            self.who.frame.deleteLater()
            self.who = None

    @property
    def manages(self):
        return self.role in ("owner", "admin")

    # Reading
    def load(self):
        self.retry.hide()
        if not self.members:   # who is on the page already stays there while it is read again
            self.slow.start()
        if not self.world_id or self.social is None or not hasattr(self.social, "members"):
            return self.failed("Sign in to Sharever to see who can join.")
        if not self.social.members(self.world_id, self.loaded):   # nothing will answer: never stuck on Loading
            self.failed(NOT_CONNECTED)

    def say_loading(self):
        self.status.setText("Loading who can join…")
        self.status.show()

    @in_one_frame
    def failed(self, error):
        self.slow.stop()
        self.answered = True
        self.status.show()
        if self.game_mode == "web":
            self.show_people()   # sharever.app's other list still says who is there
        self.status.setText(error or "Connect couldn’t read who can join this world.")
        self.retry.setVisible(self.social is not None)

    def loaded(self, result, error):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        if error or result is None:
            return self.failed(error)
        self.read_at, self.seen = time.monotonic(), self.seen_as(result)
        with still(self):
            self.show_loaded(result)

    def show_loaded(self, result):
        self.slow.stop()
        self.answered = True
        order = {"owner": 0, "admin": 1}
        before = {person.user_id for person in self.members}
        self.wanted = {key: on for key, on in self.wanted.items() if key[1] != "role" or key[0] in self.pending}
        self.members = tuple(sorted(result.members, key=lambda p: (order.get(p.role, 2), p.label.lower())))
        if getattr(result, "privacy", "") == "crew" and not getattr(result, "crew_id", ""):
            self.forget_crew()   # its crew was deleted: newer than the card this page was opened from
            if self.world_crew:
                self.drop_who()   # it still names that crew
        self.world_privacy = str(self.source[1].get("privacy") or getattr(result, "privacy", "") or "")
        self.world_crew = str(self.source[1].get("crewId") or getattr(result, "crew_id", "") or "").lower()
        if self.game_mode == "web" and before and before != {person.user_id for person in self.members}:
            self.load_game()   # someone came or went: sharever.app's admin list names who is in the world now
        self.status.setVisible(self.role != "owner")
        self.status.setText(READ_ONLY)
        self.show_who(result)
        self.show_members()
        self.show_invites()

    # Showing
    def show_who(self, result):
        """Who can play, for the owner: built once, from what sharever.app says the world is now. Nothing is
        shown when it didn't say."""
        if self.who is not None or self.role != "owner" or self.source[0] != "web":
            return
        world = self.source[1]
        privacy = world.get("privacy") or getattr(result, "privacy", "")
        crew_id = world.get("crewId") or getattr(result, "crew_id", "")
        if not privacy and not crew_id:
            return
        from .world_privacy import WhoCanPlay
        seen = {**world, "privacy": privacy, "crewId": crew_id,
                "crewName": world.get("crewName") or getattr(result, "crew_name", "")}

        def changed():
            self.changed()
            self.load()

        self.who = WhoCanPlay((self.source[0], seen), self.call, self.toast,
                              lambda: getattr(self.social, "crews", ()) or (), changed)
        if self.running is not None:
            self.who.set_running(self.running)
        self.who_layout.addWidget(self.who.frame)

    def set_running(self, running):
        """The world's page says whether the world runs: a Who can play card waiting for a stop follows."""
        before, self.running = self.running, bool(running)
        if self.who is not None:
            self.who.set_running(self.running)
        if getattr(self, "game_mode", None) == "here":
            self.follow_game()
        elif before is not self.running and hasattr(self, "game_mode"):
            self.ran_or_stopped()

    def follow_world(self, starting, host=None, running=None):
        """After set_running: ``starting`` while ARK still loads the world. ``host``: the hosting panel when it runs on
        this PC."""
        if starting is not self.starting:
            self.starting = starting
            self.ran_or_stopped()
        follow = getattr(self.players, "follow_world", None)
        if callable(follow):
            follow(starting, host, running=self.running)

    def ran_or_stopped(self):
        if not self.running or self.starting:
            self.changed_now.clear()   # this start, or the next one, takes the list as it is
        self.mine_now = None
        if self.game_mode == "web":
            self.show_people()
            self.look_now()

    @staticmethod
    def clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                WorldPeopleTab.clear(item.layout())

    def show_members(self):
        self.show_people()

    # The People card: one row per person, what they may do on Sharever and in ARK
    def ark_shown(self):
        return self.ingame is not None and self.game_mode != "here"

    def people(self):
        """The Rows of the card: the creator, managers, players, then crew members who can play here only by their
        crew. sharever.app's two lists put together by account."""
        site = {str(p.get("userId") or "").lower(): p for p in self.game_rows} if self.game_mode == "web" else {}
        feed = getattr(self.social, "friends", None)
        friends = {p.user_id for p in getattr(feed, "friends", None) or ()}
        asked = {p.user_id for p in getattr(feed, "outgoing", None) or ()}
        found, crew = {}, self.crew_people()

        def add(user_id, name, tag="", role="player", handle="", inside=True):
            p = site.get(user_id) or {}
            if p.get("owner") is True:
                role = "owner"
            you = p.get("you") is True or (role == "owner" and self.role == "owner")
            known = bool(p)
            found[user_id] = Row(user_id, " ".join(str(name or "Player").split()), tag, role, you, inside,
                                 user_id in friends, user_id in asked, handle,
                                 (True if role == "owner" else p.get("admin") is True) if known else
                                 None if inside or self.game_mode != "web" else False,
                                 p.get("steamIdSet") is True if known else None, user_id in crew)

        for person in self.members:
            add(person.user_id, person.label, person.tag, person.role, person.handle)
        for user_id, p in site.items():
            if user_id not in found:
                add(user_id, p.get("displayName"))
        for user_id, person in crew.items():
            if user_id not in found:
                add(user_id, person.label, person.tag, "player", person.handle, inside=False)
        order = {"owner": 0, "admin": 1, "player": 2}
        return sorted(found.values(), key=lambda row: (not row.inside, order.get(row.role, 2), row.name.lower()))

    def crew_people(self):
        """{user id: Person} of the crew this world is for: they can play without being invited one by one."""
        if self.world_privacy != "crew" or not self.world_crew:
            return {}
        crew = next((c for c in getattr(self.social, "crews", ()) or () if c.crew_id == self.world_crew), None)
        return {person.user_id: person for person in crew.members} if crew is not None else {}

    def works(self, row):
        """When this person's right in ARK works: "now", "next" (from the next start), or None when Connect can't
        know. Only this PC knows with which list its own ARK started, and only for the account it can compare."""
        if self.starting or not self.running:
            return None   # a world that doesn't run has only its next start: the switch says it all
        if row.you and self.mine_now in ("now", "next"):
            return self.mine_now
        if row.id in self.changed_now or (row.you and self.mine_now == "unlisted" and self.sent_mine()):
            return "next"
        return None

    def ark_line(self, row):
        """(tone, words) under the name about ARK, or None: only what the switch beside it doesn't say."""
        if not self.ark_shown() or row.admin is not True:
            return None
        if row.steam is not True:
            return ("warning", ARK_MINE_MISSING) if row.you else ("neutral", ARK_WAITING)
        return ("warning", ARK_NEXT) if self.works(row) == "next" else None

    def show_people(self):
        """The card is made again only when it says something else than now, and then in one frame: what is on its
        way (a list read again, another row's switch) leaves the rows, the pointer's place and the open menu alone.
        The first card is made before the next frame, not at the first answer: with the admins in ARK arriving in the
        same turn it was made twice (42 ms on the owner's PC)."""
        if self.shown is None and self.game_asked and self.game_mode is None and self.together is not False:
            if self.together is None:
                self.together = True
                self.answers.emit()
            return
        here = bool(self.members) or (self.game_mode == "web" and self.answered)
        rows = self.people() if here else []
        look = (rows, [(row.id, self.works(row), row.id in self.pending) for row in rows], self.role, self.ark_shown(),
                self.narrow, self.world_privacy, dict(self.wanted), self.game_by_hand, self.game_note, self.game_retry, self.running,
                self.starting, frozenset(self.changed_now), self.switches()) if here else None
        if here and look == self.shown:
            return
        with still(self):
            before = self.kept_switches()
            self.clear(self.list_body)
            self.manager_toggles, self.row_menus = {}, {}
            if self.game_mode != "here":
                self.toggles = {}
            if here:
                self.fill_people(rows)
            self.list_frame.setVisible(here)
            self.glide(before)
        self.shown = (*look[:-1], self.switches()) if here else None

    def all_there(self):
        self.together = False
        self.show_people()

    def kept_switches(self):
        return {**{("role", key): switch for key, switch in self.manager_toggles.items()},
                **{("ark", key): switch for key, switch in self.toggles.items()}}

    def switches(self):
        """How the card's switches stand: one that was pressed and refused is set back by a new card."""
        return {key: switch.isChecked() for key, switch in self.kept_switches().items() if shiboken6.isValid(switch)}

    def glide(self, before):
        """The new switches go on from where the old ones stood."""
        for key, switch in self.kept_switches().items():
            old = before.get(key)
            if old is not None and shiboken6.isValid(old):
                switch.follow(old)

    def fill_people(self, rows):
        owner, ark = self.role == "owner", self.ark_shown()
        menus = any(self.has_menu(row) for row in rows)
        names = [row.name for row in rows]
        self.twice = {name for name in names if names.count(name) > 1}
        self.head.say(f"{len(rows)} people" if len(rows) > 1 else "Only you" if owner else "People")
        if self.inviting is not None:
            self.inviting.show()
        head = QHBoxLayout()
        head.setSpacing(GAP)
        head.addStretch(1)
        starts = CREW_STARTS if self.world_privacy == "crew" else OWNER_STARTS if self.world_privacy else ""
        columns = ((MANAGES, "\n".join(filter(None, (MANAGES_ABOUT, starts)))),) + (((IN_ARK, IN_ARK_ABOUT),) if ark else ())
        for title, about in columns:
            head.addWidget(self.column_head(title, about))
        if menus:
            head.addWidget(self.no_menu())
        self.list_body.addLayout(head)
        for row in rows:
            self.list_body.addWidget(divider())
            self.list_body.addLayout(self.person_row(row, owner, ark, menus))
        by_hand = self.game_by_hand if self.game_mode == "web" and owner else ()
        if by_hand:
            self.list_body.addWidget(divider())
            self.list_body.addWidget(hinted(BY_HAND, BY_HAND_ABOUT, "row-title"))
        for person in by_hand:
            self.list_body.addWidget(divider())
            self.list_body.addLayout(self.by_hand_row(person))
        waits = self.running and not self.starting and ark and (
            self.changed_now or any(row.steam and self.works(row) == "next" for row in rows if row.admin))
        for words in ([HINT] if waits and self.manages else []) + ([self.game_note] if ark and self.game_note else []):
            self.list_body.addWidget(label(words, "small", wrap=True))
        if ark and self.game_retry:
            again = button("Try again", self.load_game, "secondary")
            again.setAccessibleName("Try again to read who is an admin in ARK")
            self.list_body.addWidget(again, 0, Qt.AlignmentFlag.AlignLeft)

    def column_head(self, title, about):
        box = QWidget()
        box.setFixedWidth(self.column())
        words = QVBoxLayout(box)
        words.setContentsMargins(0, 0, 0, 0)
        words.addWidget(hinted(title, about, "small").centre())
        words.addStretch(1)
        return box

    def column(self):
        return COLUMN_NARROW if self.narrow else COLUMN

    def cell(self, content):
        """``content`` (a switch or a word) in the middle of its column."""
        box = QWidget()
        box.setFixedWidth(self.column())
        across = QHBoxLayout(box)
        across.setContentsMargins(0, 0, 0, 0)
        across.addWidget(content, 0, Qt.AlignmentFlag.AlignCenter)
        return box

    def has_menu(self, row):
        return bool((self.role == "owner" and row.inside and row.role != "owner")
                    or (self.ark_shown() and row.you and row.steam))

    def person_row(self, row, owner, ark, menus):
        across = QHBoxLayout()
        across.setSpacing(GAP)
        across.addWidget(Avatar(row, 36), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(f"{row.name} (you)" if row.you else row.name, "row-title", wrap=True))
        line, blocked = self.ark_line(row), not row.inside and not row.friend
        if line is not None:
            state = QHBoxLayout()
            state.setSpacing(8)
            state.addWidget(Dot(line[0]), 0, Qt.AlignmentFlag.AlignVCenter)
            state.addWidget(hinted(line[1], ARK_WAITING_WHY) if line[1] == ARK_WAITING else
                            label(line[1], "small", wrap=True), 1)
            words.addLayout(state)
        elif owner and blocked:
            words.addWidget(label(REQUESTED if row.asked else FRIEND_FIRST, "small", wrap=True))
        elif row.tag and row.name in self.twice:   # two of one name: their @names tell them apart
            words.addWidget(OneLine(row.tag, "small"))
        if line is not None and row.you and row.steam is not True:
            mine = button(ADD_MINE, self.set_own_steam, "primary")
            mine.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            words.addSpacing(6)
            words.addWidget(mine, 0, Qt.AlignmentFlag.AlignLeft)
        elif owner and blocked and row.handle and not row.asked:
            ask = button("Add friend", lambda checked=False, r=row: self.add_friend(r), "link")
            ask.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            ask.setAccessibleName(f"Add {row.name} as a friend")
            words.addWidget(ask, 0, Qt.AlignmentFlag.AlignLeft)
        across.addLayout(words, 1)
        may = owner and row.role != "owner"
        busy = row.id in self.pending
        if may:
            switch = self.switch(f"{MANAGES}: {row.name}", self.wanted.get((row.id, "role"), row.role == "admin"), not blocked and not busy,
                                 lambda on, r=row: self.set_role(r, "admin" if on else "player"))
            self.manager_toggles[row.id] = switch
        else:
            switch = label("Creator" if row.role == "owner" else "Yes" if row.role == "admin" else "No", "body")
        across.addWidget(self.cell(switch))
        if ark:
            if row.admin is None:
                switch = label("", "body")   # not read: the line under the card says so
            elif may:
                switch = self.switch(f"{IN_ARK}: {row.name}", self.wanted.get((row.id, "ark"), row.admin), not blocked and not busy,
                                     lambda on, r=row: self.set_ark(r, on))
                self.toggles[row.id] = switch
            else:
                switch = label(("Always" if row.steam else "Not yet") if row.role == "owner" else
                               "No" if not row.admin else "Not yet" if row.you and row.steam is False else "Yes",
                               "body")
            across.addWidget(self.cell(switch))
        if self.has_menu(row):
            across.addWidget(self.row_menu(row), 0, Qt.AlignmentFlag.AlignVCenter)
        elif menus:
            across.addWidget(self.no_menu())
        return across

    @staticmethod
    def no_menu():
        """Keeps a row without a menu in line with the others (a layout's spacer gets no gap beside it)."""
        room = QWidget()
        room.setFixedWidth(MENU_ROOM)
        return room

    @staticmethod
    def switch(name, on, enabled, act):
        switch = Toggle(name)
        switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        switch.setChecked(on)
        switch.setEnabled(enabled)
        switch.toggled.connect(act)
        return switch

    def row_menu(self, row):
        from .friends import menu_caption, more_button, more_menu
        more = more_button(row.name)
        more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        menu = more_menu(more)
        if row.you and self.works(row) == "now":
            menu_caption(menu, ARK_HOW, wrap=True)
            menu.addSeparator()
        if row.you and row.steam and self.ark_shown():
            menu.addAction(OTHER_STEAM).triggered.connect(lambda checked=False: self.other_steam())
        if self.role == "owner" and row.inside and row.role != "owner":
            menu.addAction("Remove…").triggered.connect(lambda checked=False: self.remove(row))
        self.row_menus[row.id] = menu
        return more

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        narrow = self.width() < NARROW
        if narrow != self.narrow:
            self.narrow = narrow
            if not self.list_frame.isHidden():
                QTimer.singleShot(0, self, self.show_people)

    # Admins in ARK
    def load_game(self):
        """Ask sharever.app first; only a site without the route leaves the list to the PC that has the world.
        Without an answer nothing can be changed: sharever.app's list would undo it at the next start."""
        self.game_waiting = False
        self.game_again.stop()
        if not self.world_id or self.source[0] != "web" or self.ingame is None:   # no panel: nothing to say
            return
        if self.game_mode == "here":
            return self.load_game_here()
        if not self.site_there():
            return self.game_unread(NOT_CONNECTED, again=0)

        def done(reply, error, code=None):
            if not shiboken6.isValid(self):
                return
            self.game_asked = False
            if isinstance(reply, dict) and isinstance(reply.get("people"), list):
                self.game_mode = "web"
                self.game_note, self.game_rows = "", tuple(reply["people"])
                self.wanted = {key: on for key, on in self.wanted.items() if key[1] != "ark" or key[0] in self.pending}
                self.show_game()
                self.load_by_hand()
                self.look_now()
                self.settle_mine()
            elif self.game_mode != "web" and code in NOT_THERE:
                self.game_mode = "here"
                self.load_game_here()
            else:
                self.game_unread(error or "Connect couldn’t read who is an admin in ARK.",
                                 again=ASK_AGAIN if code == "network" else None)

        self.game_asked = True
        if not self.call("worlds/in-game-admins", {"worldId": self.world_id}, done, "read who is an admin in ARK"):
            self.game_asked = False
            self.game_unread(NOT_CONNECTED, again=0)

    def site_there(self):
        return self.social is not None and bool(getattr(self.social, "available", True))

    def game_unread(self, note, again):
        """sharever.app's list couldn't be read: say why, with no switches. ``again``: seconds before it is asked for
        again by itself, or None for never."""
        self.game_rows, self.game_by_hand, self.game_note = (), (), note
        self.show_game(retry=True)
        if again is not None:
            self.game_next = time.monotonic() + again
            self.game_again.start()

    def ask_game_again(self):
        if self.isVisible() and self.site_there() and time.monotonic() >= self.game_next:
            self.load_game()

    def load_by_hand(self):
        """With sharever.app's list: who its creator added on this PC by hand, when this PC has the world."""
        read = getattr(self.ingame, "admins_by_hand", None)
        if self.role != "owner" or not callable(read) or not self.game_here():
            self.game_by_hand = ()
            return

        def done(rows, _problem):
            if shiboken6.isValid(self) and rows is not None and tuple(rows) != self.game_by_hand:
                self.game_by_hand = tuple(rows)
                self.show_game()

        read(self.world_id, self.seen_players(), done)

    def follow_game(self):
        """The hosting page moved on: a start in the way is over, someone new plays, or the world came or went."""
        if (self.game_waiting or len(self.seen_players()) != self.game_seen
                or self.game_note.startswith(GAME_ELSEWHERE) is self.game_here()):
            self.load_game_here()

    def game_here(self):
        """True while this PC has the world's own list: it hosted the world last."""
        web = self.source[1]
        elsewhere = web.get("hostDeviceId") and web.get("hostIsThisDevice") is False
        return not elsewhere and self.ingame.has_world_here(self.world_id)

    def load_game_here(self):
        self.game_waiting, self.game_mode = False, "here"
        self.game_seen = len(self.seen_players())
        if not self.game_here():
            self.game_rows = ()
            self.game_note = f"{GAME_ELSEWHERE} {GAME_BRING}" if self.role == "owner" else GAME_ELSEWHERE
            return self.show_game()

        def done(rows, problem):
            if not shiboken6.isValid(self):
                return
            self.game_rows, self.game_note = tuple(rows or ()), problem
            self.show_game(retry=bool(problem))

        if not self.ingame.ingame_admins(self.world_id, self.seen_players(), done):
            self.game_waiting, self.game_rows, self.game_note = True, (), GAME_BUSY
            self.show_game(retry=True)

    def seen_players(self):
        """[(Steam ID, name)] of who plays and has played this world on this PC, newest first."""
        history, key = getattr(self.players, "history", None), getattr(self.players, "key", None)
        return [(sid, name) for sid, name, _seen in history.before(key)] if history is not None and key else []

    def kept_steam(self):
        return known_steam(self.social)

    def sent_mine(self):
        """This PC sent the account known here for this world. Another one there is never replaced by itself."""
        sent = getattr(self.social, "sent_my_steam", None)
        return callable(sent) and sent(self.world_id) is True

    def look_now(self):
        """With which list ARK started on this PC, for the player's own account."""
        read = getattr(self.ingame, "admin_now", None)
        if not callable(read) or not self.running or self.starting or self.game_mode != "web" or not self.game_here():
            self.mine_now = None
            return

        def found(state):
            if shiboken6.isValid(self) and state != self.mine_now:
                self.mine_now = state
                self.show_people()

        read(self.world_id, self.kept_steam(), found)

    def settle_mine(self):
        """The account given before on this PC goes to this world too, once, when it has none for you."""
        you = next((p for p in self.game_rows if p.get("you") is True), None)
        renew = getattr(self.social, "keep_own_steam", None)
        if (self.settled or you is None or you.get("steamIdSet") is True or not callable(renew)
                or not (you.get("admin") is True or you.get("owner") is True) or not self.kept_steam()):
            return
        self.settled = True

        def done(_given):
            if shiboken6.isValid(self):
                self.load_game()
        renew(None, done, first=self.world_id)

    def set_own_steam(self, _checked=False):
        """Add my Steam account: sharever.app gets the account that is signed in to Steam now. It shows it to nobody."""
        def done(steam_id, _given):
            if not shiboken6.isValid(self) or steam_id is None:
                return
            you = next((p for p in self.game_rows if p.get("you") is True), None)
            if self.running and you is not None:
                self.changed_now.add(str(you.get("userId") or "").lower())
                QTimer.singleShot(ARRIVES * 1000, self, self.look_now)
            self.mine_now = None
            self.load_game()
        give(self.world_id, self.role, self.call, self.social, self.ingame, self.toast, done)

    def other_steam(self):
        """Use another Steam account: the one signed in to Steam now, after a question. The one in use stays when it
        is the same."""
        def known(steam_id):
            if not shiboken6.isValid(self):
                return
            if steam_id is not None and str(steam_id) == self.kept_steam():
                return self.toast("That’s the account you use already", SIGN_IN_OTHER, "info")
            if confirm(self.window(), "Use another Steam account?", OTHER_ABOUT, STEAM_HERE):
                self.set_own_steam()

        self.ingame.own_steam_id(known)

    def show_game(self, retry=False):
        """sharever.app's list is part of the People card. The list of this PC (a site without that route) is a card
        of its own: it names Steam accounts, not Sharever's people."""
        self.game_retry = retry
        with still(self):
            if self.game_mode != "here":
                self.clear(self.game_body)
                self.game_frame.hide()
                return self.show_people()
            before = self.kept_switches()
            self.clear(self.game_body)
            self.show_people()
            self.toggles = {}
            self.show_game_here(retry)
            self.glide(before)

    def show_game_here(self, retry):
        owner = self.role == "owner"
        if not owner and not self.game_here():
            return self.game_frame.hide()
        self.game_body.addWidget(hinted(GAME_TITLE, f"{GAME_ABOUT}\n{GAME_SEEN if owner else GAME_READ_ONLY}", "row-heading"))
        people = [(row.ref, row.name, row.on) for row in self.game_rows]
        if not owner:
            people = [person for person in people if person[2]]
        off = [person for person in people if not person[2] and person[0] != ME]
        hidden = off[GAME_FIRST:] if not self.game_all else []
        for person in people:
            if person not in hidden:
                self.game_body.addWidget(divider())
                self.game_body.addLayout(self.game_row(*person, owner))
        if hidden:
            more = button(f"Show {len(hidden)} more", self.show_all_game, "ghost")
            more.setAccessibleName(f"Show {len(hidden)} more who have played here")
            self.game_body.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)
        note = self.game_note or (GAME_NOBODY if not people else "")
        if note:
            self.game_body.addWidget(label(note, "small", wrap=True))
        if retry:
            again = button("Try again", self.load_game, "secondary")
            again.setAccessibleName("Try again to read who is an admin in ARK")
            self.game_body.addWidget(again, 0, Qt.AlignmentFlag.AlignLeft)
        self.game_frame.show()

    def show_all_game(self):
        self.game_all = True
        self.show_game()

    def game_row(self, ref, name, on, owner):
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(label(name, "row-title", wrap=True), 1)
        if not owner:
            row.addWidget(Pill(IN_ARK, "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            return row
        switch = self.switch(f"{IN_ARK}: {name}", on, True, lambda wanted: self.set_game(ref, name, wanted))
        self.toggles[ref] = switch
        row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def by_hand_row(self, person):
        line = QHBoxLayout()
        line.setSpacing(12)
        line.addWidget(label(person.name, "row-title", wrap=True), 1)
        remove = button("Remove", lambda checked=False: self.remove_by_hand(person), "ghost")
        remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        remove.setAccessibleName(f"Remove {person.name} from the admins in ARK")
        line.addWidget(remove, 0, Qt.AlignmentFlag.AlignVCenter)
        return line

    def remove_by_hand(self, person):
        def finished(_rows, problem):
            if not shiboken6.isValid(self):
                return
            if problem:
                self.toast(ARK_UNCHANGED, problem, "error")
            else:
                self.toast(f"{person.name} is not an admin in ARK from the next start", LATER_OLD, "success")
            self.load_by_hand()

        if not self.ingame.set_ingame_admin(self.world_id, person.ref, False, finished):
            self.toast(ARK_UNCHANGED, GAME_BUSY, "error")

    def set_game(self, ref, name, on):
        """Give or take one person's right in ARK, in this PC's own list. The switches wait for the answer, and then
        show what was saved."""
        for switch in self.toggles.values():
            switch.setEnabled(False)

        def finished(_rows, error):
            if not shiboken6.isValid(self):
                return
            if error:
                self.toast(ARK_UNCHANGED, error, "error")
            else:
                self.toast(f"{'You are' if ref == ME else f'{name} is'} {'' if on else 'not '}an admin in ARK from the "
                           "next start", "" if self.running else LATER_THERE, "success")
            self.load_game()

        if not self.ingame.set_ingame_admin(self.world_id, ref, on, finished):
            self.toast(ARK_UNCHANGED, GAME_BUSY, "error")
            self.show_game()

    def set_ark(self, row, on):
        """The creator's switch Admin in ARK: sharever.app's list. It works before their Steam account is known."""
        def change():
            def done(_reply, error, _code=None):
                there = self.finish(row)
                if error:
                    self.wanted.pop((row.id, "ark"), None)
                    self.toast(ARK_UNCHANGED, error, "error")
                else:
                    if self.running and not self.starting and (row.steam or not on):
                        self.changed_now.add(row.id)
                    later = LATER_OLD if row.steam or not on else ASKED_THERE
                    self.toast(f"{row.name} is {'' if on else 'not '}an admin in ARK from the next start"
                               if row.steam or not on else f"{row.name} can be an admin in ARK", later, "success")
                if there:
                    self.reload(row)

            if not self.call("worlds/in-game-admin", {"worldId": self.world_id, "userId": row.id, "admin": on}, done,
                             "change who is an admin in ARK"):
                self.stopped(row, ARK_UNCHANGED, NOT_CONNECTED)

        self.with_place(row, change, ARK_UNCHANGED, ("ark", on))

    def with_place(self, row, change, what, wanted):
        """``change()`` once the person has a place in the world: a crew member who plays here only by the crew gets
        one first (an invite), because sharever.app keeps rights only for those. Nothing is half done quietly."""
        if not self.begin(row):
            return
        self.wanted[(row.id, wanted[0])] = wanted[1]
        self.show_people()   # their switches wait, as they were just set
        if row.inside:
            return change()

        def invited(count, error):   # also with this tab closed meanwhile: an invite alone would be half of it
            if error or not count:
                return self.stopped(row, what, error or "Try again in a moment.")
            change()

        if not self.social.invite(self.world_id, [row.id], invited):
            self.stopped(row, what, NOT_CONNECTED)

    def stopped(self, row, what, why):
        self.pending = self.pending - {row.id}
        self.wanted = {key: on for key, on in self.wanted.items() if key[0] != row.id}
        self.toast(what, why, "error")
        if shiboken6.isValid(self):
            self.reload(row)

    def reload(self, row):
        """What sharever.app has now, for the switches of ``row``: they went back when nothing changed."""
        self.show_people()
        if not row.inside:
            self.load()
        self.load_game()

    def add_friend(self, row):
        def done(_result, error):
            if not self.finish(row):
                return
            if error:
                self.toast("The friend request wasn’t sent", error, "error")
            else:
                self.toast(f"Friend request sent to {row.name}", "Once they accept, you can give them rights here.",
                           "success")
            self.show_people()

        ask = getattr(self.social, "add_friend", None)
        if not callable(ask) or not self.begin(row):
            return
        if not ask(row.handle, done):
            self.stopped(row, "The friend request wasn’t sent", NOT_CONNECTED)

    def friends(self):
        feed = getattr(getattr(self.social, "friends", None), "friends", None) or ()
        inside = {person.user_id for person in self.members}
        return [person for person in feed if person.user_id not in inside]

    def invite_button(self):
        """Invite friends: the friends who aren't in this world yet, one press each."""
        self.inviting = button("Invite friends", None, "secondary", "Plus")
        self.inviting.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.invite_menu = PopMenu(self.inviting, "inviting")
        self.inviting.clicked.connect(self.invite_menu.open)
        self.show_invites()
        return self.inviting

    def show_invites(self):
        """Who can still be invited, in the button's menu."""
        menu = self.invite_menu
        if menu is None or not shiboken6.isValid(menu):
            return
        menu.clear()
        everyone = getattr(getattr(self.social, "friends", None), "friends", None) or ()
        waiting = sorted(self.friends(), key=lambda p: p.label.lower())
        for person in waiting:
            menu.addAction(icon("Plus", "secondary", 16), person.label.replace("&", "&&")).triggered.connect(
                lambda checked=False, p=person: self.invite(p))
        if not waiting:
            menu.addAction(ALL_IN if everyone else NO_FRIENDS).setEnabled(False)

    # Changing
    pending = frozenset()   # people with a change on its way: a second click waits for the first

    def begin(self, person):
        if person.user_id in self.pending:
            return False
        self.pending = self.pending | {person.user_id}
        return True

    def finish(self, person):
        self.pending = self.pending - {person.user_id}
        return shiboken6.isValid(self)

    def send(self, person, sent, what):
        """After ``sent`` (the call's own True or False): a call that couldn't go says so at once."""
        if not sent:
            self.pending = self.pending - {person.user_id}
            self.toast(what, NOT_CONNECTED, "error")

    def set_role(self, person, role):
        what = f"{person.label} {'can’t kick and ban yet' if role == 'admin' else 'can still kick and ban'}"

        def change():
            def done(_reply, error, _code=None):
                there = self.finish(person)
                if error:
                    self.wanted.pop((person.user_id, "role"), None)
                    self.toast(what, error, "error")
                else:
                    self.toast(f"{person.label} {'can kick and ban now' if role == 'admin' else 'can’t kick and ban any more'}", "",
                               "success")
                if there:
                    self.show_people()
                    self.load()

            if not self.call("worlds/member-role", {"worldId": self.world_id, "userId": person.user_id, "role": role},
                             done, "change what this person may do"):
                self.stopped(person, what, NOT_CONNECTED)

        self.with_place(person, change, what, ("role", role == "admin"))

    def remove(self, person):
        if not confirm(self.window(), f"Remove {person.label}?",
                       REMOVE_CREW if getattr(person, "crew", False) else REMOVE_ALL, "Remove",
                       destructive=True):
            return
        if not self.begin(person):
            return

        def done(_reply, error, _code=None):
            if not self.finish(person):
                return
            if error:
                self.toast(f"{person.label} wasn’t removed", error, "error")
            else:
                self.toast(f"{person.label} was removed", "", "success")
                self.load()

        self.send(person, self.call("worlds/member-remove", {"worldId": self.world_id, "userId": person.user_id},
                                    done, "remove this person"), f"{person.label} wasn’t removed")

    def invite(self, person):
        if not self.begin(person):
            return

        def done(count, error):
            if not self.finish(person):
                return
            if error or not count:
                self.toast(f"{person.label} wasn’t invited", error or "Try again in a moment.", "error")
            else:
                self.toast(f"{person.label} was invited", "They can join this world now.", "success")
                self.load()

        self.send(person, self.social.invite(self.world_id, [person.user_id], done), f"{person.label} wasn’t invited")
