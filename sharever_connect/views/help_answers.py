"""Help's own answers (0.5.6): the articles Connect carries with it (help_articles), found and shown without the
internet. ``find`` answers a question, ``AnswerList`` shows answers that open in place, ``Tile`` is one of Help's big
buttons."""

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import matching
from ..ark_worlds import CHECK_TITLE
from ..components import (AccordionRow, HoverFill, IconTile, OneLine, button, divider, hinted, icon, label,
                          set_shown, still)
from ..help_articles import library
from ..layouts import widget_at
from ..pages import CardGrid
from ..theme import color
from .common import FRIENDS, HOME, HOST_TITLE, SETTINGS, SUPPORT, WORLDS

TAKE_ME_THERE = "Take me there"
SHORT_LIST = 6      # a list longer than this shows so many and a "Show all"
ANSWERS_MAX = 6     # a search never shows more
WORTH = 0.55        # an answer this much weaker than the best one is left out

# The four big tiles: (icon, title, the article groups in it, single articles from other groups that come first).
TILES = (
    ("users", "Playing with friends", ("Joining", "Friends and crews"),
     ("invite-friends", "join-a-friends-world", "host-together-as-a-crew", "friends-or-crew")),
    ("play", "Hosting and mods", ("Starting and hosting", "Creating and setting up a world", "Mods"),
     ("your-first-world",)),
    ("save", "Saves and restoring", ("Saves", "Deleting and restoring"), ("move-a-world-to-another-pc",)),
    ("user", "Account and app", ("Signing in and account", "The app"), ("is-sharever-free",)),
)
OFTEN = ("my-world-wont-start", "join-does-nothing", "mod-mismatch", "restore-a-backup", "connection-slow-relay")

# An answer's place in Connect: the title Help knows it by (help.IN_APP), or (page, what take_me_there lights).
PLACES = {
    "create-a-world": "Pick a map", "which-map": "Pick a map", "your-first-world": "Pick a map",
    "invite-friends": "Friends and invites", "add-a-friend": "Friends and invites",
    "request-didnt-arrive": "Friends and invites",
    "continue-crew-world-here": "Continue your crew’s world here",
    "restore-a-backup": "Restore a backup", "your-status": "Appear offline", "hosting-turned-off": HOST_TITLE,
    "get-this-pc-ready": "Get this PC ready to host", "version-mismatch": CHECK_TITLE,
    "not-enough-memory": "Free up memory", "not-enough-disk-space": "Move or delete the server files", "update-connect": "Check for updates",
    "report-a-problem": "Report a problem", "what-does-connect-send": "What Connect sends",
    "remove-connect": "Remove Connect", "add-mods": "Add mods to a world",
    "choose-creatures": "Choose a world’s creatures", "respawn-wild-creatures": "Respawn wild creatures",
    "save-and-stop": "Start, stop or save a world", "my-world-wont-start": "Start, stop or save a world",
    "needs-attention": "Find out what’s wrong",
    "reached-10-pcs": (SETTINGS, "setting:PCs"), "add-a-pc": (SETTINGS, "setting:PCs"),
    "backup-email": (SETTINGS, "setting:Backup e-mail"),
    "change-my-name": (SETTINGS, "setting:Name"),
    "sign-out": (SETTINGS, "setting:Sign out"), "delete-my-account": (SETTINGS, "setting:Delete account"),
    "leave-or-remove": (FRIENDS, "friends"),
    "join-a-friends-world": (WORLDS, "world-action"), "join-does-nothing": (WORLDS, "world-action"),
    "mod-mismatch": (WORLDS, "world-action"), "move-a-world-to-another-pc": (WORLDS, "world-card"),
    "send-a-save": (WORLDS, "world-card"), "where-are-my-saves": (WORLDS, "world-card"),
    "change-a-setting": (WORLDS, "world-card"), "world-password": (WORLDS, "world-card"),
    "max-players": (WORLDS, "world-card"), "who-can-see-my-worlds": (WORLDS, "world-card"),
    "delete-a-world": (WORLDS, "world-card"), "playstyles": (WORLDS, "new-world"),
    "pve-and-pvp": (WORLDS, "world-card"), "create-or-join-crew": (FRIENDS, "friends"),
    "host-together-as-a-crew": (FRIENDS, "friends"), "cant-host-while-offline": (HOME, "account"),
    "is-sharever-free": (SUPPORT, "support"), "recently-deleted": (WORLDS, "worlds"), "restore-deleted-world": (WORLDS, "worlds"),
}
COVERED = {}   # a place's title -> the article that explains it best (the first one above, unless named here)
for _slug, _place in PLACES.items():
    if isinstance(_place, str):
        COVERED.setdefault(_place, _slug)
COVERED["Friends and invites"] = "invite-friends"

# What people call it, for articles whose title says it another way.
ALSO = {
    "friends-cant-see-my-world": "join connect find server list lan friends can't join",
    "join-does-nothing": "nothing happens stuck can't join",
    "connection-slow-relay": "lag ping delay rubber banding slow",
    "not-enough-disk-space": "move server files folder another drive delete free up",
    "world-stopped-by-itself": "crash crashed server closed",
    "my-world-wont-start": "server won't start error failed",
    "restore-a-backup": "lost progress old save go back",
    "windows-firewall": "port forwarding router ports blocked",
    "playstyles": "rates taming breeding harvest xp speed",
    "change-a-setting": "rates difficulty options ini",
    "who-can-see-my-worlds": "private public strangers",
    "what-does-connect-send": "privacy data tracking logs",
    "add-mods": "mod mods install workshop collection",
    "request-didnt-arrive": "friend request",
    "i-cant-sign-in": "login log in password forgot lost account recover",
    "add-a-pc": "new computer laptop second pair",
    "change-my-name": "username display nickname",
    "backup-email": "recovery",
}

# Words that say nothing about the question, and words people type for what an article calls something else.
SMALL = frozenset("and any are can cant did didnt does doesnt for from get gets getting has have how into isnt its "
                  "not that the their them there they this was what when where which who why will with wont you "
                  "your".split())
SHORT = ("pc", "pw")   # the only words of two letters that say something
SAME = {"buddy": "friend", "buddies": "friend", "mate": "friend", "lag": "slow", "laggy": "slow", "ping": "slow",
        "ram": "memory", "dino": "creature", "dinos": "creature", "animals": "creature", "wipe": "respawn",
        "login": "sign", "log": "sign", "logout": "sign", "email": "e-mail", "mail": "e-mail", "bug": "problem",
        "broken": "problem", "error": "problem", "uninstall": "remove", "rollback": "backup", "lost": "backup",
        "launch": "start", "runs": "start", "run": "start", "money": "free",
        "cost": "free", "price": "free", "disk": "space", "storage": "space", "upgrade": "update", "connect": "join",
        "connecting": "join", "server": "world", "workshop": "mod", "pw": "password"}
CODE = re.compile(r"^(?:sv[\s-]*)?([a-z]+)[\s-]*(\d{1,3})$")


def _words(text):
    """The plain words of ``text``, small and without endings that don't matter: "friends" and "friend's" are one."""
    found = []
    for word in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", matching.fold(text).replace("'", "")):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        found.append(word)
    return found


_index = {}   # the library -> [(article, title words, answer words, all words)]


def _indexed(books):
    if _index.get("of") is not books:
        _index["of"] = books
        _index["rows"] = [(article, set(_words(article.title)), set(_words(ALSO.get(article.slug, ""))), set(_words(article.short)),
                           set(_words(" ".join((article.group, *article.steps, article.more, article.why)))))
                          for article in books.articles.values()]
    return _index["rows"]


def _hit(word, words):
    """2 for the word itself, 1 when it starts one ("respaw", still being typed), else 0."""
    return 2 if word in words else 1 if len(word) > 2 and any(other.startswith(word) for other in words) else 0


def find(question, limit=ANSWERS_MAX, books=None, loose=True):
    """The articles that answer ``question``, best first. An error's code ("SV-WORLD-050", "world 50") gives its own
    article. Words that say nothing don't count, and a word an article hasn't got costs it, but doesn't hide it;
    ``loose``: an article with only half the words will do when none has more."""
    books = books or library()
    code = CODE.match(matching.fold(question).strip())
    if code is not None:
        article = books.for_code(f"SV-{code.group(1).upper()}-{int(code.group(2)):03d}")
        if article is not None:
            return [article]
    typed = _words(question)
    asked = [word for word in dict.fromkeys(typed) if word not in SMALL and (len(word) > 2 or word in SHORT)]
    if not asked:
        return []
    ranked = []
    whole = " ".join(typed)
    for order, (article, title, also, short, body) in enumerate(_indexed(books)):
        score, met = 0.0, 0
        for word in asked:
            best = max(3 * _hit(other, title) or 2.5 * _hit(other, also) or 1.2 * _hit(other, short) or 0.5 * _hit(other, body)
                       for other in {word, SAME.get(word, word)})
            score += best + (0.5 if best and _hit(word, also) == 2 else 0)
            met += best > 0
        if not met or met * 2 < len(asked):
            continue
        most = met * 2 > len(asked)   # one word of two only when no article has both
        score *= met / len(asked)
        # Of two titles with the same words, the one that says little else is meant.
        rest = len(title - set(asked) - SMALL)
        score += 1.0 / (1 + rest)
        if whole and (whole in " ".join(_words(article.title)) or whole in " ".join(_words(ALSO.get(article.slug, "")))):
            score += 4
        ranked.append((-score, order, article, most))
    ranked = [entry for entry in ranked if entry[3]] or (ranked if loose else [])
    ranked.sort(key=lambda entry: entry[:2])
    best = -ranked[0][0] if ranked else 0
    return [article for score, _order, article, _most in ranked if -score >= best * WORTH][:limit]


def tile_articles(index, books=None):
    """The articles behind one of the big tiles, the basics first."""
    books = books or library()
    _glyph, _title, groups, first = TILES[index]
    found = [books.article(slug) for slug in first]
    found += [article for group in groups for article in books.articles.values() if article.group == group]
    return [article for article in dict.fromkeys(found) if article is not None]


def often(books=None):
    books = books or library()
    return [article for article in map(books.article, OFTEN) if article is not None]


def step_words(step):
    """A step without the "[Open Settings]" its text carries for the button."""
    return re.sub(r"\s*\[[^\]]*\]$", "", step)


class Answer(AccordionRow):
    """One article: its title, and under it when open the short answer, the steps and a way to the place itself."""

    def __init__(self, article, go=None):
        self.article = article
        self.title = label(article.title, "row-title", wrap=True)
        self.title.setMinimumHeight(24)
        super().__init__(None, article.title, body=self._body(article, go), head=self.title,
                         head_margins=(16, 12, 16, 12), body_margins=(16, 0, 16, 16))

    def _body(self, article, go):
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self.short = hinted(article.short, article.why, "body") if article.why else label(article.short, "body", wrap=True)
        column.addWidget(self.short)
        self.steps = []
        for number, step in enumerate(article.steps if len(article.steps) > 1 else (), 1):
            line = QHBoxLayout()
            line.setSpacing(12)
            line.addWidget(StepNumber(number), 0, Qt.AlignmentFlag.AlignTop)
            words = label(step_words(step), "body", wrap=True)
            words.setMinimumHeight(StepNumber.SIZE)
            words.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(words, 1)
            column.addLayout(line)
            self.steps.append(words)
        self.more = None
        if article.more:
            self.more = label(article.more, "small", wrap=True)
            column.addWidget(self.more)
        self.there = None
        if go is not None:
            self.there = button(TAKE_ME_THERE, go, "secondary")
            self.there.setAccessibleName(f"{TAKE_ME_THERE}: {article.title}")
            column.addWidget(self.there, 0, Qt.AlignmentFlag.AlignLeft)
        return body


class StepNumber(QLabel):
    SIZE = 24

    def __init__(self, number):
        super().__init__(str(number))
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("stepNumber")
        self.setStyleSheet(f"QLabel#stepNumber {{ background: {color('accentSoft').name(color('accentSoft').NameFormat.HexArgb)}; "
                           f"color: {color('text').name()}; border-radius: {self.SIZE // 2}px; font-weight: 600; "
                           f"font-size: 12px; }}")


class AnswerList(QFrame):
    """A card of answers. The same answers again leave every row as it is, open ones too."""

    def __init__(self, go):
        """``go(article)``: what Take me there does for it, or None when it has no place in Connect."""
        super().__init__()
        self.setObjectName("card")
        self.go = go
        self.shown = None
        self.rows = []
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(4, 4, 4, 4)
        self.column.setSpacing(0)
        self.all = button("", self.show_all, "link")
        self.foot = QWidget()
        foot = QHBoxLayout(self.foot)
        foot.setContentsMargins(16, 10, 16, 10)
        foot.addWidget(self.all)
        foot.addStretch(1)
        self.rest = ()

    def show_articles(self, articles, open_first=False, whole=False):
        articles = tuple(articles)
        if self.shown == (articles, whole):
            return
        with still(self):
            self.shown = (articles, whole)
            self._empty()
            shown = articles if whole or len(articles) <= SHORT_LIST + 1 else articles[:SHORT_LIST]
            self.rest = articles
            for index, article in enumerate(shown):
                if index:
                    self.column.addWidget(divider())
                row = Answer(article, self.go(article))
                self.column.addWidget(row)
                self.rows.append(row)
                if open_first and not index:
                    row.set_expanded(True, animate=False)
            if len(shown) < len(articles):
                self.column.addWidget(divider())
                self.all.setText(f"Show all {len(articles)}")
                self.column.addWidget(self.foot)
            set_shown(self.foot, len(shown) < len(articles))

    def show_all(self):
        self.show_articles(self.rest, whole=True)

    def _empty(self):
        self.rows = []
        while self.column.count():
            widget = widget_at(self.column, 0)
            self.column.removeWidget(widget)
            if widget is not self.foot:
                widget.hide()
                widget.deleteLater()


class Tile(QWidget):
    """One of Help's big buttons: a picture, a name and, where it has one, a line. The whole tile is the button."""

    clicked = Signal()
    HEIGHT, WITH_LINE = 108, 126

    def __init__(self, glyph, title, line=None):
        super().__init__()
        self.setObjectName("topic")
        self.fill = HoverFill(self)
        self.rest_border = self.fill.border
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.setFixedHeight(self.HEIGHT if line is None else self.WITH_LINE)
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 16, 16, 14)
        column.setSpacing(4)
        top = QHBoxLayout()
        self.glyph = glyph
        self.picture = IconTile(glyph)
        top.addWidget(self.picture)
        top.addStretch(1)
        self.check = QLabel()
        self.check.setPixmap(icon("Check", "success", 16).pixmap(16, 16))
        self.check.setAccessibleName("Done")
        self.check.hide()
        top.addWidget(self.check, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(top)
        column.addStretch(1)
        self.title = OneLine(title, "row-title")
        column.addWidget(self.title)
        self.line = None
        if line is not None:
            self.line = OneLine(line, "small")
            column.addWidget(self.line)
        for part in (self.picture, self.title, self.line, self.check):
            if part is not None:
                part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._pressed = False

    def set_words(self, title, line, done=False):
        if self.title.text() != title:
            self.title.setText(title)
            self.setAccessibleName(title)
        if self.line is not None and self.line.text() != line:
            self.line.setText(line)
        set_shown(self.check, done)
        self.setAccessibleDescription("Done" if done else line)

    def set_picture(self, glyph):
        if glyph != self.glyph:
            self.glyph = glyph
            size = self.picture.glyph
            self.picture.setPixmap(icon(glyph, "accentHighlight", size).pixmap(size, size))

    def set_chosen(self, on):
        self.fill.border = color("accent") if on else self.rest_border
        self.setProperty("chosen", on)
        self.update()

    def click(self):
        self.clicked.emit()

    def mousePressEvent(self, event):
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, False
        event.accept()
        if pressed and self.rect().contains(event.position().toPoint()):
            self.click()


class TileRow(CardGrid):
    """Four tiles in one line, two by two in a small window."""

    def __init__(self):
        super().__init__(spacing=14, wide=780, medium=0)

    def column_count(self):
        return 4 if self.width() >= self.wide else 2
