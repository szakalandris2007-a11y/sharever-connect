"""The People tab's players part (build13 feedback): who is playing now, who played before and when they
were last seen, with Kick, Ban and Unban.

The player list is read from the running server, which only the PC that runs the world can do (RCON on
127.0.0.1): there, owners and admins get the list and its buttons, and everyone who shows up is noted in a
local history (player_history). Who is banned is read from the world's own list, on the PC that has it: it has
the bans made on the Live tab, on sharever.app and on earlier hosts' PCs too; the history gives the names. Who played
before and who is banned are folded. On any other PC only those show: sharever.app gives no other PC the list of who
plays.
"""

import logging

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..ark_local_protocol import UNANSWERED, AdminAction, AdminCommand
from ..components import FoldCard, button, card, confirm, divider, in_one_frame, label, set_shown
from .parts import GAP, PictureRow, face
from .state import ago

log = logging.getLogger(__name__)

PLAYERS_EVERY = 15   # seconds between quiet looks at who plays, while the tab is on screen
BUSY = "The server is busy starting or stopping. Try again in a moment."
BANS_BUSY = "Connect is busy with the server. The list of banned players shows here in a moment."
BANS_FAILED = "Connect couldn’t read who is banned. Open this tab again in a moment."
LOOK_AGAIN = 3000   # ms: when the ban list is read again after a ban, or while Connect is busy


def seen_in_saves(saves):
    """((name, when), ...) newest first: everyone the saves note, with the newest one each is in."""
    from .worlds import backup_time
    found = {}
    for save in saves or ():
        when = backup_time(save)
        for name in getattr(save, "players", None) or ():
            if when:
                found[name] = max(when, found.get(name, 0))
    return tuple(sorted(found.items(), key=lambda item: -item[1]))


class WorldPlayers(QWidget):
    """``host``: the hosting panel (admin(command, done)) when the world runs on this PC, else None.
    ``history``: the PlayerHistory; ``key``: the world's key in it. ``lists``: the hosting panel that reads the
    world's ban list (banned_players), whether the world runs or not. ``saves``: reads the world's saves on this PC
    (a worker thread's work); each notes who played when it was made."""

    def __init__(self, host, history, key, running, toast, lists=None, saves=None):
        super().__init__()
        self.from_saves = ()   # ((name, when last in a save), ...) newest first
        self.saves_read = saves is None   # "Nobody yet" is said only once the saves were looked at
        self.lists = lists if lists is not None else host
        self.bans, self.bans_note = (), ""   # Steam IDs, and why they can't be shown
        self.host, self.history, self.key, self.running, self.toast = host, history, key, running, toast
        self.playing, self.starting = [], False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(GAP)
        self.now_frame, self.now_body = card(spacing=0, margins=(20, 14, 20, 8))
        column.addWidget(self.now_frame)
        self.before_frame, self.before_body = self.fold(column, "history", "Played before")
        self.banned_frame, self.banned_body = self.fold(column, "shield", "Banned")
        self.note = None
        self.show_now()
        self.show_before()
        if self.here:
            self.load()
        else:
            self.load_bans()
        if saves is not None:
            from ..background import read_later
            read_later(self, "played before", lambda: seen_in_saves(saves()), self.show_saved, self.saves_failed)

    @staticmethod
    def fold(column, glyph, title):
        """A folded card at the end of ``column``, and the layout its rows go in."""
        inside = QWidget()
        rows = QVBoxLayout(inside)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        frame = FoldCard(glyph, title, "", rows=[inside])
        frame.hide()
        column.addWidget(frame)
        return frame, rows

    def show_saved(self, found):
        if found != self.from_saves or not self.saves_read:
            self.from_saves, self.saves_read = found, True
            self.show_before()

    def saves_failed(self, error):
        log.warning("Who played couldn't be read from the saves (%s)", type(error).__name__)
        self.show_saved(())

    def before(self):
        """[(Steam ID or "", name, last seen)] newest first, without those playing now: who Connect saw on this
        tab (their Steam ID is known, so Ban works), and who a save made here notes by name."""
        rows = self.history.before(self.key, self.playing) if self.history is not None and self.key else []
        saved = dict(self.from_saves)
        rows = [(sid, name, max(seen, saved.pop(name, 0))) for sid, name, seen in rows]
        now = {str(player.get("name") or "") for player in self.playing}
        rows += [("", name, seen) for name, seen in saved.items() if name not in now]
        return sorted(rows, key=lambda row: -row[2])

    @property
    def here(self):
        return self.host is not None and self.running

    def set_running(self, running):
        """The page of a world of this PC only: follow_world says the rest."""

    def follow_world(self, starting, host=None, running=False):
        """The world's page says how the world stands now: who plays is read once it runs here."""
        running = bool(running) and not starting
        if (running, starting, host) == (self.running, self.starting, self.host if self.here else None):
            return
        if (running, starting) == (self.running, self.starting) and (host is None) is (self.host is None):
            return
        self.running, self.starting, self.host, self.playing = running, starting, host, []
        self.show_now()
        self.show_before()
        if self.here:
            self.load()

    # Now playing
    timer = None

    def showEvent(self, event):
        super().showEvent(event)
        if self.timer is None:
            self.timer = QTimer(self)
            self.timer.setInterval(PLAYERS_EVERY * 1000)
            self.timer.timeout.connect(self.look_again)
        self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.timer is not None:
            self.timer.stop()

    def look_again(self):
        """Who plays now, asked by itself while the tab is on screen: drawn again only when it changed."""
        if self.here:
            self.load(quiet=True)

    def load(self, quiet=False):
        quiet = quiet is True   # a button's clicked(bool) lands here too

        def done(players, problem):
            if not shiboken6.isValid(self):   # the world's page was closed meanwhile
                return
            if problem:
                if not quiet:
                    self.say(problem)
                return
            found = [p for p in players or () if isinstance(p, dict)]
            if quiet and found == self.playing:
                return
            self.playing = found
            if self.history is not None and self.key is not None:
                self.history.seen(self.key, self.playing)
            self.show_now()
            self.show_before()

        asked = self.host.admin(AdminCommand(AdminAction.PLAYERS), done)
        if quiet:
            return
        if not asked:
            self.say(BUSY)
        self.load_bans()

    def say(self, words):
        """Under the title, also while players are listed."""
        if self.note is not None:
            self.note.setText(words)
            set_shown(self.note, bool(words))
            self.show_card()

    def load_bans(self):
        """The world's own ban list, read on the hosting thread; tried again while Connect is busy."""
        read, here = getattr(self.lists, "banned_players", None), getattr(self.lists, "has_world_here", None)
        if not self.key or not callable(read) or not callable(here) or not here(self.key):
            return

        def done(bans, problem):
            if shiboken6.isValid(self):
                self.show_bans(bans or (), BANS_FAILED if problem else "")

        if not read(self.key, done):
            self.show_bans(self.bans, BANS_BUSY)
            QTimer.singleShot(LOOK_AGAIN, self, self.load_bans)

    def show_bans(self, bans, note):
        if (tuple(bans), note) != (self.bans, self.bans_note):
            self.bans, self.bans_note = tuple(bans), note
            self.show_before()

    @in_one_frame
    def show_now(self):
        """Who plays now: the card is there only while there is somebody, or something to say about it."""
        clear(self.now_body)
        self.now_body.addWidget(label("Playing now", "row-heading"))
        self.note = label("", "small", wrap=True)   # why the server gave no list
        self.note.hide()
        self.now_body.addWidget(self.note)
        for index, player in enumerate(self.playing if self.here else ()):
            if index:
                self.now_body.addWidget(divider())
            name = str(player.get("name") or "Player")
            self.now_body.addWidget(self.row(str(player.get("steamId") or name), name, "", (
                ("Kick", lambda checked=False, p=player: self.act(p, AdminAction.KICK)),
                ("Ban", lambda checked=False, p=player: self.act(p, AdminAction.BAN)))))
        self.show_card()

    def show_card(self):
        set_shown(self.now_frame, (self.running or self.starting) and bool(self.playing or self.note.text()))

    # Played before, and bans
    @in_one_frame
    def show_before(self):
        clear(self.before_body)
        clear(self.banned_body)
        rows = self.before()
        names = self.history.names(self.key) if self.history is not None and self.key else {}
        banned = set(self.bans)
        for index, (sid, name, seen) in enumerate(rows):
            if index:
                self.before_body.addWidget(divider())
            actions = ()
            if self.here and sid and sid not in banned:
                actions = (("Ban", lambda checked=False, s=sid, n=name: self.act({"steamId": s, "name": n},
                                                                                  AdminAction.BAN)),)
            self.before_body.addWidget(self.row(sid or name, name, ago(seen), actions))
        set_shown(self.before_frame, bool(rows))   # nobody yet: nothing to show
        for index, sid in enumerate(self.bans):
            if index:
                self.banned_body.addWidget(divider())
            name = names.get(sid, "Player")
            name = f"Player …{sid[-4:]}" if name == "Player" else name   # never the whole Steam ID
            actions = (("Unban", lambda checked=False, s=sid, n=name: self.act({"steamId": s, "name": n},
                                                                                AdminAction.UNBAN)),) if self.here else ()
            self.banned_body.addWidget(self.row(sid, name, "", actions))
        self.banned_frame.set_summary(self.bans_note)
        set_shown(self.banned_frame, bool(banned or self.bans_note))

    def row(self, ref, name, when, actions):
        """A person: their letter and name, when they were last seen, and what can be done."""
        controls = [label(when, "small")] if when else []
        for word, run in actions:
            control = button(word, run, "ghost")
            control.setAccessibleName(f"{word} {name}")
            controls.append(control)
        return PictureRow(face(name, ref), name, "", *controls, margins=(0, 8, 0, 8))

    def act(self, player, action):
        name = str(player.get("name") or "this player")
        if action is AdminAction.KICK:
            title, text, word = f"Kick {name}?", "They leave the world now and can join again.", "Kick"
        elif action is AdminAction.BAN:
            title, text, word = f"Ban {name}?", "They leave the world now and can’t join it again.", "Ban"
        else:
            title, text, word = f"Unban {name}?", "They can join this world again.", "Unban"
        if not confirm(self.window(), title, text, word, destructive=action is AdminAction.BAN):
            return

        def done(_result, problem):
            if action is AdminAction.BAN and self.history is not None and self.key and (
                    not problem or problem == UNANSWERED):
                self.history.banned(self.key, player["steamId"], player.get("name"))   # keeps the name for the Banned list
            if problem == UNANSWERED:
                self.toast("No answer from ARK", problem, "warning")
                self.reload()
                return
            if problem:
                self.toast(f"Couldn’t {word.lower()} {name}", problem, "error")
                return
            past = {"Kick": "kicked", "Ban": "banned", "Unban": "unbanned"}[word]
            self.toast(f"{name} was {past}", "", "success")
            if action is AdminAction.UNBAN and self.history is not None and self.key:
                self.history.unbanned(self.key, player["steamId"])
            self.reload()

        try:
            command = AdminCommand(action, player["steamId"])
        except (KeyError, ValueError):
            self.toast(f"Couldn’t {word.lower()} {name}", "Connect doesn’t know this player’s Steam ID.", "error")
            return
        if not self.host.admin(command, done):
            self.toast(f"Couldn’t {word.lower()} {name}", BUSY, "error")

    def reload(self):
        """After a kick, ban or unban: both lists now, and the ban list once more in case ARK wrote it a bit later."""
        if shiboken6.isValid(self):
            self.load()
            QTimer.singleShot(LOOK_AGAIN, self, self.load_bans)


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear(item.layout())
