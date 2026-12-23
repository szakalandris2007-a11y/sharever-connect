"""Games (build13 plan): the one game Sharever runs today, on a big card: whether it is ready on this PC, what
Sharever does with it and what it needs. Under it, "Pick the next game." and a Vote for the next game button
that opens Home's What's coming on its vote tiles (the owner, 22 Dec: offer the vote, not a request to tell me).
No future game is named here."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QVBoxLayout, QWidget

from ..components import Emblem, FoldCard, OneLine, Pill, SpillRow, button, label
from ..pages import header, page
from .common import HOME, SETTINGS

TITLE = "Games"
SUBTITLE = "The games Sharever can host on your PCs."
GAME = "ARK: Survival Evolved"
GAME_LINE = "Survive, tame dinosaurs and build together in one world that lives on your PCs."
DOES = ("Starts the world on whichever PC of your crew can host it best.",
        "Saves often and keeps backups, so nobody loses progress.",
        "Gets your friends in with one invite, no ports or IP addresses.")
NEEDS = ("ARK: Survival Evolved on Steam, on every PC that plays.",
         "About 36 GB free on the PC that hosts, for the server files.",
         "8 GB of memory works on the hosting PC; with 16 GB or more the world starts much faster.")
PICK = "Pick the next game."
VOTE = "Vote for the next game"
MORE = "Other ideas: uborka.a on Discord"   # small, after the vote, with a Copy (the name, never a link)
# the owner (12-17): if it only works with Steam and that can't be fixed yet, say so big. The Epic Games Store
# version can't be found, joined or listed by Connect today (build13 step 7).
STEAM_ONLY = "Steam version only for now. The Epic Games Store version doesn't work with Sharever yet."
ONE_ROW = 860   # the card's two lists sit side by side from this width
# More about ARK on Sharever, folded under the card (the owner, 20 Dec: "more informative, with things to open").
# Each is (icon, title, summary, lines); every line says what Connect really does today.
DETAILS = (
    ("globe", "Maps", "Every official map, free and paid",
     ("Free maps: The Island, The Center, Ragnarok, Valguero, Crystal Isles, Lost Island and Fjordur.",
      "Paid maps: Scorched Earth, Aberration, Extinction and Genesis Part 1 and 2.",
      "Hosting never needs a map's DLC. Each player needs the map in their own ARK to join.")),
    ("puzzle", "Mods", "Steam Workshop mods, found by name",
     ("Search the Workshop by name in New world, or paste a link or ID.",
      "The hosting PC downloads the mods before the world starts.",
      "Players get the same mods when they join from Connect.")),
    ("save", "Saves and backups", "Saved often, with backups you can restore",
     ("Connect saves the world on a timer and keeps verified backups.",
      "Restore a backup from the world's page in Worlds.",
      "The newest save goes to your crew, so another PC can carry on the world.")),
    ("pc", "Hosting on your PC", "What a running world uses",
     ("A running world uses memory and some upload while friends play.",
      "Connect can save and stop it when nobody has played for a while.",
      "Only one world runs on a PC at a time.")),
    ("users", "Playing together", "No ports, no IP addresses",
     ("Sharever Network connects your friends to your world from anywhere.",
      "Invite friends from Friends, or share the world with your crew.",
      "Bans and in-game admins move with the world when another PC hosts it.")),
)


class GamesView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.heading, self.subtitle, _ = header(layout, TITLE, SUBTITLE)

        # The game's card folds like every other card (the owner, 21 Dec): a click anywhere on its header opens or
        # closes it, and what Sharever does and needs, Maps, Mods, saves, hosting and playing together live
        # inside it and fold away with it. Open while it is the only game; this PC remembers a fold.
        head = QWidget()
        top = QHBoxLayout(head)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(18)
        self.emblem = Emblem(GAME, radius=16)
        self.emblem.setFixedSize(96, 96)
        top.addWidget(self.emblem, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(6)
        self.title = OneLine(GAME, "card-title")
        head.title = self.title
        # The pills go under the name in a narrow window: beside it they cut it to "ARK: Survival Evo…" (22 Dec)
        title_row = SpillRow(spacing=12, room=lambda: self.title.sizeHint().width(), tight=True)
        title_row.set_words(self.title)
        self.status = Pill("Checking…", "neutral")
        title_row.addWidget(self.status)
        self.steam_pill = Pill("Steam only", "warning")
        title_row.addWidget(self.steam_pill)
        words.addLayout(title_row)
        self.line = label(GAME_LINE, "muted", wrap=True)
        words.addWidget(self.line)
        self.steam_only = label(STEAM_ONLY, "row-title", wrap=True)
        words.addWidget(self.steam_only)
        self.found = label("", "small", wrap=True)
        words.addWidget(self.found)
        top.addLayout(words, 1)
        self.settings_button = button("Game settings", lambda: self.open_settings(), "secondary")
        top.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignTop)

        lists_box = QWidget()
        lists_box.setProperty("subrow", True)
        self.lists = QBoxLayout(QBoxLayout.Direction.LeftToRight, lists_box)
        self.lists.setContentsMargins(0, 18, 0, 18)
        self.lists.setSpacing(28)
        self.lists.addLayout(self.bullets("What Sharever does", DOES), 1)
        self.lists.addLayout(self.bullets("What it needs", NEEDS), 1)
        details_box = QWidget()
        details_box.setProperty("subrow", True)
        details = QVBoxLayout(details_box)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(12)
        self.details = []
        for glyph, title, summary, lines in DETAILS:
            rows = [label(line, "small", wrap=True) for line in lines]
            for row in rows:
                row.setContentsMargins(70, 2, 20, 2)
            fold = FoldCard(glyph, title, summary, rows=rows)
            self.details.append(fold)
            details.addWidget(fold)
        self.card = FoldCard("game", GAME, rows=(lists_box, details_box), expanded=self.game_open(),
                             head=head, head_margins=(28, 24, 28, 24), body_margins=(28, 0, 28, 24))
        self.card.toggled.connect(self.remember_fold)
        layout.addWidget(self.card)

        more = QHBoxLayout()
        more.setSpacing(12)
        self.pick = label(PICK, "muted")
        more.addWidget(self.pick, 0, Qt.AlignmentFlag.AlignVCenter)
        self.vote = button(VOTE, self.open_roadmap, "secondary", "thumbsup")
        self.vote.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.vote.setAccessibleName("Vote for the next game, on Home under What's coming")
        more.addWidget(self.vote, 0, Qt.AlignmentFlag.AlignVCenter)
        more.addStretch(1)
        self.more = label(MORE, "small")
        more.addWidget(self.more, 0, Qt.AlignmentFlag.AlignVCenter)
        from .support import discord_button
        self.discord = discord_button(self, words="Copy")
        self.discord.setProperty("kind", "ghost")
        self.discord.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        more.addWidget(self.discord, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(more)
        layout.addStretch(1)

        prep = getattr(ctx, "preparation", None)
        if prep is not None:
            prep.changed.connect(self.refresh)
        self.refresh()

    GAME_KEY = "ark"

    def game_open(self):
        """Open unless this PC folded it (with more games, each card would start folded but the first)."""
        ui = getattr(self.ctx, "ui", None)
        folded = set(getattr(ui, "folded_games", ()) or ()) if ui is not None else set()
        return self.GAME_KEY not in folded

    def remember_fold(self, expanded):
        ui = getattr(self.ctx, "ui", None)
        if ui is None:
            return
        folded = set(getattr(ui, "folded_games", ()) or ())
        (folded.discard if expanded else folded.add)(self.GAME_KEY)
        ui.set(folded_games=tuple(sorted(folded))[-100:])

    @staticmethod
    def bullets(title, lines):
        column = QVBoxLayout()
        column.setSpacing(8)
        column.addWidget(label(title, "row-heading"))
        for line in lines:
            column.addWidget(label("•  " + line, "small", wrap=True))
        column.addStretch(1)
        return column

    def refresh(self):
        prep = getattr(self.ctx, "preparation", None)
        found = prep.client_found() if prep is not None else None
        if prep is None:
            self.status.set("Not checked", "neutral")
            self.found.setText("Connect can't look for games in this build.")
        elif found is None:
            self.status.set("Checking…", "neutral")
            self.found.setText("Looking in your Steam libraries.")
        elif found:
            ready = bool(getattr(prep, "ready", False))
            self.status.set("Ready", "success") if ready else self.status.set("Found in Steam", "success")
            self.found.setText("Found in Steam. The server files are ready on this PC." if ready else
                               "Found in Steam. Connect downloads the server files the first time you host.")
        else:
            self.status.set("Not found", "warning")
            self.found.setText("Install it in Steam, or show Connect where it is in Settings.")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= ONE_ROW
        self.lists.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom)

    def window_(self):
        return getattr(self.ctx, "window", None) or self.window()

    def open_settings(self):
        window = self.window_()
        settings = getattr(window, "views", (None,) * 4)[SETTINGS]
        if hasattr(window, "open_view"):
            window.open_view(SETTINGS)
        if hasattr(settings, "open_section"):
            settings.open_section("worlds")

    def open_roadmap(self):
        """Home, with What's coming open on its Games tab (unfolded, a remembered fold too), scrolled to the vote
        tiles, which glow for a moment."""
        window = self.window_()
        if hasattr(window, "open_view"):
            window.open_view(HOME)
        roadmap = getattr(getattr(window, "views", (None,))[HOME], "roadmap", None)
        if roadmap is None or not hasattr(roadmap, "open_votes"):
            return
        box = roadmap.open_votes()
        if box is None:
            return

        def light():
            stack = getattr(window, "stack", None)
            scroll = stack.currentWidget() if stack is not None else None
            if hasattr(scroll, "ensureWidgetVisible") and box.isVisible():
                scroll.ensureWidgetVisible(box, 0, 24)
            roadmap.light_votes()

        QTimer.singleShot(0, roadmap, light)   # once Home has come in and laid the card out
