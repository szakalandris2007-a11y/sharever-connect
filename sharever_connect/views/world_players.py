"""The People tab's players part (build13 feedback): who is playing now, who played before and when they
were last seen, with Kick, Ban and Unban.

The player list is read from the running server, which only the PC that runs the world can do (RCON on
127.0.0.1): there, owners and admins get the list and its buttons, and everyone who shows up is noted in a
local history (player_history). On any other PC one line says where to find it: sharever.app passes kick and
ban on, but gives no other PC the list to pick a player from yet.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..ark_local_protocol import AdminAction, AdminCommand
from ..components import OneLine, button, card, confirm, divider, label
from .state import ago

ELSEWHERE = "Who’s playing, with Kick and Ban, shows on the PC that runs the world."
NOT_RUNNING = "Nobody is playing: the world isn’t running."
NOBODY = "Nobody is playing right now."
BUSY = "The server is busy starting or stopping. Try again in a moment."
NO_HISTORY = "Players show up here once they have played on this PC."


class WorldPlayers(QWidget):
    """``host``: the hosting panel (admin(command, done)) when the world runs on this PC, else None.
    ``history``: the PlayerHistory; ``key``: the world's key in it."""

    def __init__(self, host, history, key, running, toast):
        super().__init__()
        self.host, self.history, self.key, self.running, self.toast = host, history, key, running, toast
        self.playing = []
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.now_frame, self.now_body = card(spacing=10, margins=(24, 20, 24, 20))
        column.addWidget(self.now_frame)
        self.before_frame, self.before_body = card(spacing=10, margins=(24, 20, 24, 20))
        column.addWidget(self.before_frame)
        self.note = None
        self.refresh = None
        self.show_now()
        self.show_before()
        if self.here:
            self.load()

    @property
    def here(self):
        return self.host is not None and self.running

    # Now playing
    def load(self):
        def done(players, problem):
            if problem:
                self.note.setText(problem)
                return
            self.playing = [p for p in players or () if isinstance(p, dict)]
            if self.history is not None and self.key is not None:
                self.history.seen(self.key, self.playing)
            self.show_now()
            self.show_before()

        if self.note is not None:
            self.note.setText("Asking the server…")
        if not self.host.admin(AdminCommand(AdminAction.PLAYERS), done) and self.note is not None:
            self.note.setText(BUSY)

    def show_now(self):
        clear(self.now_body)
        top = QHBoxLayout()
        count = len(self.playing)
        top.addWidget(label(f"Now playing · {count}" if self.here and count else "Now playing", "card-title"), 1)
        if self.here:
            self.refresh = button("Refresh", self.load, "ghost")
            self.refresh.setAccessibleName("Refresh who’s playing")
            top.addWidget(self.refresh)
        self.now_body.addLayout(top)
        if not self.here:
            self.note = label(ELSEWHERE if self.running else NOT_RUNNING, "small", wrap=True)
            self.now_body.addWidget(self.note)
            return
        self.note = label("" if self.playing else NOBODY, "small", wrap=True)
        self.note.setVisible(not self.playing)
        self.now_body.addWidget(self.note)
        for index, player in enumerate(self.playing):
            if index:
                self.now_body.addWidget(divider())
            name = str(player.get("name") or "Player")
            self.now_body.addLayout(self.row(name, "Playing now", (
                ("Kick", lambda checked=False, p=player: self.act(p, AdminAction.KICK)),
                ("Ban", lambda checked=False, p=player: self.act(p, AdminAction.BAN)))))

    # Played before, and bans
    def show_before(self):
        clear(self.before_body)
        self.before_body.addWidget(label("Played before", "card-title"))
        rows = self.history.before(self.key, self.playing) if self.history is not None and self.key else []
        bans = self.history.bans(self.key) if self.history is not None and self.key else []
        banned = {sid for sid, _name in bans}
        if not rows and not bans:
            self.before_body.addWidget(label(NO_HISTORY, "small", wrap=True))
        for index, (sid, name, seen) in enumerate(rows):
            if index:
                self.before_body.addWidget(divider())
            actions = ()
            if self.here and sid not in banned:
                actions = (("Ban", lambda checked=False, s=sid, n=name: self.act({"steamId": s, "name": n},
                                                                                  AdminAction.BAN)),)
            self.before_body.addLayout(self.row(name, f"Last seen {ago(seen).lower()}", actions))
        if bans:
            self.before_body.addWidget(label("Banned", "row-heading"))
            for sid, name in bans:
                actions = (("Unban", lambda checked=False, s=sid, n=name: self.act({"steamId": s, "name": n},
                                                                                    AdminAction.UNBAN)),) \
                    if self.here else ()
                self.before_body.addLayout(self.row(name, "Can’t join this world", actions))

    def row(self, name, small, actions):
        line = QHBoxLayout()
        line.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(OneLine(name, "row-title"))
        words.addWidget(OneLine(small, "small"))
        line.addLayout(words, 1)
        for word, run in actions:
            control = button(word, run, "ghost")
            control.setAccessibleName(f"{word} {name}")
            line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return line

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
            if problem:
                self.toast(f"Couldn’t {word.lower()} {name}", problem, "error")
                return
            past = {"Kick": "kicked", "Ban": "banned", "Unban": "unbanned"}[word]
            self.toast(f"{name} was {past}", "", "success")
            if self.history is not None and self.key is not None:
                if action is AdminAction.BAN:
                    self.history.banned(self.key, player["steamId"], name)
                elif action is AdminAction.UNBAN:
                    self.history.unbanned(self.key, player["steamId"])
            self.load()

        try:
            command = AdminCommand(action, player["steamId"])
        except (KeyError, ValueError):
            self.toast(f"Couldn’t {word.lower()} {name}", "Connect doesn’t know this player’s Steam ID.", "error")
            return
        if not self.host.admin(command, done):
            self.toast(f"Couldn’t {word.lower()} {name}", BUSY, "error")


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear(item.layout())
