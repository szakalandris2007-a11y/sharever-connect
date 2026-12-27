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
from ..help_articles import Article, library, short_codes
from ..layouts import widget_at
from ..pages import CardGrid
from ..settings_search import asked_about, nearest, words_known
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
    "kicked-by-battleye": (WORLDS, "world-card"), "admin-in-ark": "Admins of a world",
    "kick-or-ban": (WORLDS, "world-card"), "crash-protection": (WORLDS, "world-card"),
    "play-while-host-is-offline": (FRIENDS, "friends"), "lost-connection": (WORLDS, "world-action"),
    "turn-off-notifications": (SETTINGS, "setting:Notifications"),
    "connect-in-the-background": (SETTINGS, "setting:Keep running when the window is closed"),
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
    "world-stopped-by-itself": "game crashed ark crashed crash crashes server closed",
    "my-world-wont-start": "server won't start world stuck starting error failed two worlds at once",
    "restore-a-backup": "lost progress lost my base lost my character lost everything items gone old save go back",
    "windows-firewall": "port forwarding router ports blocked",
    "playstyles": "rates taming breeding harvest xp speed",
    "change-a-setting": "rates difficulty options ini settings while running",
    "who-can-see-my-worlds": "private public strangers",
    "what-does-connect-send": "privacy data tracking logs",
    "add-mods": "mod mods install workshop collection remove",
    "starting-takes-long": "stuck on starting stuck loading long slow start forever",
    "save-and-stop": "how to save the game how do i stop the server",
    "where-are-my-saves": "where are save files folder location",
    "mod-mismatch": "friend need missing different version",
    "connect-wont-start": "connect won't open doesn't open launch crash",
    "report-a-problem": "logs log diagnostics zip send bug",
    "kicked-by-battleye": "battle eye anticheat anti cheat client not responding kicked",
    "lost-connection": "kicked disconnected timeout timed out network failure connection lost",
    "admin-in-ark": "admin admins cheat cheats commands spawn give item gfi fly god enablecheats rcon become",
    "kick-or-ban": "kick ban unban banned block player griefer remove",
    "play-while-host-is-offline": "24/7 server always on dedicated rented server host offline away",
    "crash-protection": "autosave automatic save every minutes power cut",
    "move-between-worlds": "cluster transfer obelisk travel upload dino character map server",
    "which-games-work": "minecraft valheim palworld terraria epic games store asa ascended other game cross play crossplay xbox playstation console",
    "windows-warns-about-connect": "smartscreen virus antivirus defender malware safe trojan unknown publisher protected",
    "connect-in-the-background": "tray close window startup autostart start with windows quit exit",
    "turn-off-notifications": "notification popup message sound alert mute",
    "keyboard-shortcuts": "hotkey hotkeys keys key f8 f11 f5 ctrl",
    "language": "hungarian german english translate translation language",
    "old-ark-saves": "import single player singleplayer existing upload own save old server",
    "get-this-pc-ready": "steamcmd download install server files",
    "raw-ini-lines": "ini file gameusersettings game.ini gameini",
    "which-map": "ragnarok island center valguero fjordur crystal isles lost map maps",
    "paid-expansion-maps": "dlc aberration extinction genesis scorched earth",
    "send-a-save": "transfer copy give save friend",
    "ark-evolved-or-ascended": "asa ase",
    "version-mismatch": "version different update ark",
    "needs-attention": "damaged corrupted corrupt broken save",
    "request-didnt-arrive": "friend request",
    "i-cant-sign-in": "login log in password forgot lost account recover",
    "add-a-pc": "new computer laptop second pair",
    "change-my-name": "username display nickname",
    "backup-email": "recovery",
}

# Words that say nothing about the question, and words people type for what an article calls something else.
SMALL = frozenset("mine need needs off out please put set should some something turn turned use using want when "
                  "and any are can cant did didnt does doesnt for from get gets getting has have how into isnt its "
                  "not that the their them there they this was what when where which who why will with wont you "
                  "your".split())
SHORT = ("pc", "pw", "f8", "f5")   # the only words of two letters that say something
SAME = {"buddy": "friend", "buddies": "friend", "mate": "friend", "lag": "slow", "laggy": "slow", "ping": "slow",
        "ram": "memory", "dino": "creature", "dinos": "creature", "animals": "creature", "wipe": "respawn",
        "login": "sign", "log": "sign", "logout": "sign", "email": "e-mail", "mail": "e-mail", "bug": "problem",
        "broken": "problem", "error": "problem", "uninstall": "remove", "rollback": "backup", "lost": "backup",
        "launch": "start", "runs": "start", "run": "start", "money": "free",
        "cost": "free", "price": "free", "disk": "space", "storage": "space", "upgrade": "update", "connect": "join",
        "connecting": "join", "server": "world", "workshop": "mod", "pw": "password", "lagging": "slow", "delay": "slow",
        "freeze": "crash", "frozen": "crash", "crashed": "crash", "crashes": "crash",
        "kicked": "kick", "banned": "ban", "loading": "starting", "pals": "friend", "gone": "backup"}
# How Hungarian says it: how a word starts, without accents, and the words it stands for. The first players are
# Hungarian, and a search that knows only English leaves them with nothing.
HUNGARIAN = {"csatlakoz": "join", "belep": "join", "bejelentkez": "sign account", "indul": "start world", "indit": "start world",
             "elindul": "start world", "elindit": "start world", "szerver": "world", "vilag": "world", "barat": "friend",
             "haver": "friend", "meghiv": "invite", "mentes": "save", "ment": "save", "visszaall": "restore", "vissza": "restore",
             "elveszett": "backup", "eltunt": "backup", "jelszo": "password", "lassu": "slow", "akad": "slow", "laggol": "slow",
             "hiba": "problem", "bug": "problem", "torol": "delete", "torles": "delete", "nev": "name", "letolt": "download",
             "frissit": "update", "beallit": "setting", "terkep": "map", "kirug": "kick", "kidob": "kick", "tilt": "ban",
             "tuzfal": "firewall", "memoria": "memory", "hely": "space", "ingyen": "free", "tamogat": "support",
             "ertesit": "notification", "nyelv": "language", "magyar": "language", "virus": "virus", "leall": "stop",
             "allit": "setting", "kilep": "sign out", "eltavolit": "remove", "leny": "creature", "dino": "creature",
             "gep": "pc", "masik": "another", "szamitogep": "pc", "fiok": "account", "karakter": "character", "modok": "mod",
             "osszeomlik": "crash", "osszeomlott": "crash", "lefagy": "crash", "kod": "problem"}
HUNGARIAN_SMALL = frozenset("nem tudok tud egy hogyan hogy lehet miert mit mi van vagy kell nekem nekunk enyem az es "
                            "ha akkor meg most mar sem semmi valami legyek legyen ez azt ezt".split())
CHANGE = frozenset("max change increase raise lower faster slower more less higher setting rate multiplier option adjust "
                   "world server ark make edit speed amount".split())
CODE = re.compile(r"^(?:sv[\s-]*)?([a-z]+)[\s-]*(\d{1,3})$")
# The same inside a sentence, written as Connect writes them: "SV-WORLD-050", "S05".
CODES_WITHIN = re.compile(r"\bsv-([a-z]+)-(\d{3})\b|\b([a-z])(\d{2})\b")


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


def _vocabulary(books):
    """Every word some article is found by, to mend a typing mistake with."""
    rows = _indexed(books)
    if _index.get("words of") is not books:
        _index["words of"] = books
        _index["words"] = set(SAME).union(words_known(), *(title | also | short for _article, title, also, short, _body in rows))
    return _index["words"]


def _meant(typed, books):
    """The words to look for: Hungarian ones in English, and a mistyped one as the word it is closest to."""
    known, meant = _vocabulary(books), []
    for word in typed:
        if word in known or word in SMALL or word.isdigit():
            meant.append(word)
            continue
        if word in HUNGARIAN_SMALL:
            continue
        said = next((HUNGARIAN[start] for start in sorted(HUNGARIAN, key=len, reverse=True) if word.startswith(start)), None)
        if said is not None:
            meant += said.split()
        elif len(word) > 2 and any(other.startswith(word) for other in known):   # still being typed
            meant.append(min((other for other in known if other.startswith(word)), key=lambda other: (len(other), other)))
        else:
            meant.append(nearest(word, known) or word)
    return meant


def setting_answer(question):
    """(answer, sure): the ARK settings ``question`` is about, as an answer of their own, or (None, False). ``sure``:
    it asks for little else, so this comes before every article."""
    from ..ark_catalog import catalog
    from ..simple_settings import name_of
    keys, words = asked_about(question)
    found = [setting for setting in map(catalog().setting, keys) if setting is not None][:3]
    if not found:
        return None, False
    first, rest = name_of(found[0]), [name_of(setting) for setting in found[1:]]
    asked = [word for word in _words(question) if len(word) > 2 and word not in SMALL and word not in CHANGE]
    answer = Article(f"setting-{found[0].key}", f"Setting: {first}", "Settings",
                     f"Change {first} on the world's Settings tab. It works from the next start.",
                     ("Open the world and go to Settings.", f"Type “{first}” in the search there.",
                      "Change it and press Save changes.", "If the world runs: Save and stop, then Start."),
                     f"See also: {', '.join(rest)}." if rest else "")
    return answer, len(asked) <= words


def _hit(word, words):
    """2 for the word itself, 1 when it starts one ("respaw", still being typed), else 0."""
    return 2 if word in words else 1 if len(word) > 2 and any(other.startswith(word) for other in words) else 0


def by_code(question, books=None):
    """What the codes in ``question`` mean ("s05", "world 50", "it says (code S05)"): each code's own answer, then the
    articles behind them. Empty when it names no code Connect knows."""
    books = books or library()
    text = matching.fold(question).strip()
    whole = CODE.match(text)
    named = [whole.groups()] if whole else [(area or letter, number or digits)
                                            for area, number, letter, digits in CODES_WITHIN.findall(text)]
    first, behind = [], []
    for area, number in named:
        article = books.for_code(f"SV-{area.upper()}-{int(number):03d}")
        if article is not None:
            first.append(article)
            continue
        short = short_codes().get(f"{area.upper()}{number}")   # both digits: "c4" is a thing in ARK
        if short is not None:
            first.append(short)
            behind.append(books.article(short.footer))
    return [article for article in dict.fromkeys(first + behind) if article is not None]


def find(question, limit=ANSWERS_MAX, books=None, loose=True):
    """The articles that answer ``question``, best first. An error's code ("SV-WORLD-050", "world 50", "s05") gives
    its own answer. Words that say nothing don't count, and a word an article hasn't got costs it, but doesn't hide it;
    ``loose``: an article with only half the words will do when none has more."""
    books = books or library()
    coded = by_code(question, books)
    if coded:
        return coded[:limit]
    typed = _meant(_words(question), books)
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
