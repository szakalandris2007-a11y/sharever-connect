"""Help (0.5.6): one search on top, four big tiles, what is asked most, a way to be shown around, a check of this
PC, and Still stuck (Discord, Report a problem).

The search answers from the articles Connect carries with it (help_answers), so it works without the internet;
sharever.app's help pages are asked only when Connect has no answer of its own. "Ask" goes to Sharever Help.

The page talks to the server only through a help_api.HelpBackend. Answers are plain text: paragraphs and "- "
bullets become labels, links become buttons (sharever.app only). World info is sent only when the player ticks the
box, and only what help_api.build_context allows.
"""

import logging
import re
import time

from PySide6.QtCore import QEasingCurve, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import matching
from ..ark_worlds import CHECK_PLACE, CHECK_TITLE
from ..components import (Activity, FoldCard, IconTile, MOTION, OneLine, RoundTag, RowHeader, button, card, chevron_icon, divider, icon,
                          icon_button, label, line_edit, plain_tip, reduces_motion, repolish, reveal as open_section, set_shown, show_if, still)
from ..device_protocol import AGENT_VERSION
from ..device_session import ConnectionState
from ..frame_clock import ClockAnimation
from ..pages import page
from . import help_api
from .common import DIAGNOSTICS, GAMES, HELP, HOME, HOST_TITLE, HOSTING, SETTINGS, SUPPORT, WORLDS
from .help_answers import (ANSWERS_MAX, COVERED, PLACES, TAKE_ME_THERE, TILES, Answer, AnswerList, Tile, TileRow, by_code, find, often, setting_answer,
                           tile_articles)
from .help_api import COMING_SOON, QUERY_MAX, QUERY_MIN, QUESTION_MAX, allowed_link, text_blocks
from ..plain_buttons import QCheckBox

log = logging.getLogger(__name__)

TITLE = "What do you need?"
# One field for everything (the owner, 21 Dec card "Egy mező mindenre"): matches show while typing; Enter or Ask
# answers, from a ready help page when one fits (no AI) and with AI only when none does. The answer's chip says
# which (help_api.READY_ANSWER / AI_ANSWER); the AI warning sits only on AI answers.
SEARCH_HINT = "Friends can’t join"
NO_MATCHES = "No matches. Press Enter to ask."
NO_MATCHES_SIGNED_OUT = "No matches. Try other words."
LOOKING = "Looking…"
SITE_AWAY = "The help pages can’t be reached right now. Try again in a moment, or press Enter to ask."
SITE_AWAY_SIGNED_OUT = "The help pages can’t be reached right now. Try again in a moment."
ASK_OPEN = "Ask a follow-up"
ASK_ROW = "Not what you need?"
ASK_TOP = "Ask"
ASK_TIP = "A ready answer from the help pages when one fits, otherwise AI"
UNLINKED_LINE = "Sign in to ask a question."
STUCK_TITLE = "Still stuck?"
OFTEN_TITLE = "Asked most often"
AROUND_TITLE = "Show me around"
TOUR_TITLE, TOUR_LINE = "Take the tour", ""
CHECK_CARD = "Something not working?"
GAMES_LINE = "What Connect does in each game"
SEARCH_HEIGHT, SEARCH_WIDTH = 56, 680
# Three short guides (guides.py), each walked through on the real controls. The tour has a tile beside them.
GUIDES = (
    ("icon:rocket", "Set up this PC", "Sign in and get the files.", "link"),
    ("icon:play", "Start your first world", "Pick a world and press Start.", "world"),
    ("icon:userplus", "Invite your friends", "Send a friend an invite.", "invite"),
)
ASK_TITLE = "Ask Sharever Help"
FOLLOW_UP = "Ask a follow-up"
ASK_HINT = "What’s going on? The more you say, the better the answer."
INCLUDE = "Let it check this PC (no passwords, files, names or addresses)"
INCLUDE_TIP = ("Off by default. On: your question takes along the app version, map, mods, world settings, what "
               "Diagnostics finds and what went wrong lately. Passwords, file paths, names and addresses are removed "
               "first. It only reads: nothing on this PC is changed.")
CHECK_PC = "Check this PC and answer again"
CHECK_PC_TIP = ("Sends what Diagnostics finds and what went wrong lately along. Passwords, file paths, names and addresses "
                "are removed first. It only reads: nothing on this PC is changed.")
REPORT = "Report a problem"
# Words of somebody with a problem, in English and Hungarian: the answer then offers to look at this PC.
TROUBLE = re.compile(r"\b(?:error|problem|issue|bug|broken|fail\w*|crash\w*|stuck|freez\w*|frozen|wrong|why|lost|missing|kicked|"
                     r"code|not|cannot|cant|wont|doesnt|isnt|didnt|nothing|stop(?:s|ped)|slow|lag\w*|hiba\w*|nem|miert|baj|"
                     r"gond|rossz|elakad\w*|lefagy\w*|osszeoml\w*|leall\w*|eltunt\w*|elveszett)\b")
THINKING = "Thinking…"
HELPFUL = "Was this helpful?"
THANKS = "Thanks, noted."
DEBOUNCE_MS = 300
CLEAN_AFTER_S = 600   # away from Help this long: it opens as new
REVEAL_MARGIN = 24   # space kept around a card scrolled into view
SCROLL_MS = MOTION["quick"]

HOSTING_STATES = {"Stopped": "stopped", "Checking": "checking", "Preparing": "preparing", "Starting": "starting",
                  "Hosting": "hosting", "Saving": "saving", "Stopping": "stopping",
                  "Needs attention": "needs_attention"}


# Where things are in Connect: found by search before (and without) the help site.
# (words, title, one line, page)
IN_APP = (
    (("update", "updates", "version", "new version", "upgrade", "check"), "Check for updates",
     "Settings: see your version and get the newest Connect.", SETTINGS),
    (("start", "stop", "save", "run", "host", "launch", "world"), "Start, stop or save a world",
     "Worlds: Start, Stop or Join any world, yours or your crew’s.", WORLDS),
    (("crew", "start here", "copy", "copies", "save copies", "continue", "handover", "host pc offline"), "Continue your crew’s world here",
     "Worlds: Start continues a crew world on your PC from the newest save.", WORLDS),
    (("backup", "backups", "restore", "rollback", "lost"), "Restore a backup",
     "A world’s page → Saves: go back to an earlier save.", WORLDS),
    (("friend", "friends", "add", "handle", "invite", "join", "cant join", "can’t join"), "Friends and invites",
     "Friends’ worlds are on Worlds, with Join. Add friends on Friends, then invite them to a world.", WORLDS),
    (("offline", "invisible", "appear offline", "hide"), "Appear offline",
     "Click your name at the bottom of the sidebar and choose Offline.", HOME),
    (("opt out", "dont host", "don’t host", "hosting off", "my pcs"), HOST_TITLE,
     "Settings → Hosting: turn it off and your PCs never host a crew’s world.", SETTINGS),
    (("hosting", "server", "files", "download", "install", "ark", "prepare", "ready"), "Get this PC ready to host",
     "Home → Get this PC ready: download the ARK server files and check this PC.", HOSTING),
    (("server files", "update server", "repair", "verify", "corrupt", "map missing", "version mismatch", "check"),
     CHECK_TITLE, f"{CHECK_PLACE}: checks and updates the ARK server files. Worlds and saves stay.", SETTINGS),
    (("storage", "server storage", "server folder", "move server files", "delete server files", "another drive", "drive",
      "disk", "space"), "Move or delete the server files",
     "Settings → More settings → Server storage: open the folder, move it to another drive, or free up its space.",
     SETTINGS),
    (("memory", "ram", "free memory", "low memory", "close programs"), "Free up memory",
     "The running world’s page → Free up memory: close open programs that use the most.", WORLDS),
    (("slow", "lag", "error", "problem", "crash", "log", "logs", "diagnostics"), "Find out what’s wrong",
     "☰ → Diagnostics: check this PC for problems and save logs to share.", DIAGNOSTICS),
    (("support", "donate", "help us", "fund"), "Support Sharever",
     "Sharever is free. Support keeps it running.", SUPPORT),
    (("mod", "mods", "workshop", "steam workshop"), "Add mods to a world",
     "New world → Mods: search the Steam Workshop by name, or paste a link or ID.", WORLDS),
    (("creature", "creatures", "dino", "dinos", "spawn", "wild creatures", "animals"), "Choose a world’s creatures",
     "A world’s page → Creatures: switch off what shouldn’t live there.", WORLDS),
    (("respawn", "wipe", "dino wipe", "destroy wild dinos", "respawn dinos"), "Respawn wild creatures",
     "A world’s page → Settings: once after the next start, or by itself every few hours.", WORLDS),
    (("admin", "admins", "cheat", "cheats", "admin password", "enablecheats", "manager"), "Admins of a world",
     "A world’s page → People: who can kick and ban, and who is an admin in ARK.", WORLDS),
    (("map", "maps", "dlc", "island", "ragnarok", "center"), "Pick a map",
     "New world → Map: every official map. Players need it in their own ARK to join.", WORLDS),
    (("report", "bug", "broken", "discord", "contact"), "Report a problem",
     "Press F8 anywhere, or Report a problem. For quicker help, use Discord.", HELP),
    (("tour", "walkthrough", "walk through", "show me around", "learn", "how does it work", "how it works"),
     "Take the Sharever tour", "Everything Sharever does, one short step at a time.", HELP),
    (("privacy", "private", "data", "tracking", "what does connect send", "what connect sends", "Sharever see"),
     "What Connect sends", "Settings → More settings: what Sharever sees, and what stays on your PCs.",
     SETTINGS),
    (("open source", "source code", "source", "gpl", "license", "licence", "github", "free software"),
     "Is Connect open source?",
     "Yes: free software under GPL-3.0. Settings → More settings → Source code opens it on GitHub.",
     SETTINGS),
    (("uninstall", "remove connect", "delete connect"), "Remove Connect",
     "Settings, at the bottom: uninstall Connect and what it added.", SETTINGS),
)
# "Take me there" (build13 plan): the exact place an answer is about, opened and highlighted.
# title -> target for window.take_me_there ("setting:<row title>", or a named control).
TARGETS = {
    "Check for updates": "check-updates",
    HOST_TITLE: f"setting:{HOST_TITLE}",
    "Appear offline": "account",
    "Find out what’s wrong": "diagnostics",
    "Get this PC ready to host": "ready",
    CHECK_TITLE: f"setting:{CHECK_TITLE}",
    "Move or delete the server files": "setting:Server storage",
    "Friends and invites": "friends",
    "Support Sharever": "support",
    # The exact control on Worlds (the owner, 20 Dec: the topics and answers go straight to the point).
    "Start, stop or save a world": "world-action",
    "Continue your crew’s world here": "world-action",
    "Restore a backup": "world-card",
    "Choose a world’s creatures": "world-card",
    "Respawn wild creatures": "world-card",
    "Admins of a world": "world-card",
    "Free up memory": "world-card",
    "Add mods to a world": "new-world",
    "Pick a map": "new-world",
    "Report a problem": "report",
    "Remove Connect": "setting:Remove Connect from this PC",
    "What Connect sends": "setting:What Connect sends",
    "Is Connect open source?": "setting:Source code",
    "Take the Sharever tour": "tour",   # opened, not only shown
}


def take_me_there(ctx, title, page):
    """Open ``title``'s place in Connect: its page, its group or page in Settings opened, the control lit."""
    window = getattr(ctx, "window", None)
    target = TARGETS.get(title, title if title.startswith("setting:") else None)
    if target == "tour" and hasattr(window, "open_tour"):
        window.open_tour(0)
    elif window is not None and hasattr(window, "take_me_there"):
        window.take_me_there(page, target)
    else:
        ctx.open_view(page)


def in_app(query, limit=3):
    """Connect's own places that match ``query``, best first: [(title, line, page)]. By the title, then by the words
    each place is known under (also inside a whole question: "how do I restore a backup"), then by its line (only
    when nothing else matches)."""
    words = " ".join(re.sub(r"[^\w' ]+", " ", matching.fold(query)).split())
    if len(words) < 3:
        return []
    scored = []
    for index, (keys, title, line, place_page) in enumerate(IN_APP):
        keys = {matching.fold(key) for key in keys}
        place = matching.rank(words, title, keys, line)
        score = sum(2 if key == words else 1 for key in keys if f" {key} " in f" {words} ")
        if place is not None and place <= matching.SPREAD:
            order = (0, place, -score)
        elif score:
            order = (1, -score, 0)
        elif place is not None:
            order = (2, place, 0)
        else:
            continue
        scored.append((order, index, (title, line, place_page)))
    if any(order[0] < 2 for order, *_ in scored):   # a passing mention in a line only when nothing answers better
        scored = [entry for entry in scored if entry[0][0] < 2]
    return [item for *_, item in sorted(scored)[:limit]]


def article_place(article):
    """(title or target, page) of what an article is about in Connect, or None."""
    if article.slug.startswith("setting-"):
        return "world-card", WORLDS
    place = PLACES.get(article.slug)
    if place is None:
        return None
    if not isinstance(place, str):
        page_index, target = place
        return target, page_index
    return next(((title, page_index) for _keys, title, _line, page_index in IN_APP if title == place), None)


def answers(query):
    """What Connect itself knows for ``query``, best first: articles, and places no article is about."""
    if len(query.strip()) < QUERY_MIN:
        return []
    coded = by_code(query)
    if coded:
        return coded[:ANSWERS_MAX]
    places = in_app(query)
    own = [place for place in places if place[0] not in COVERED]
    # The place the words name exactly ("tour", "admin") before articles that only mention them.
    first = bool(own) and places[0] is own[0]
    articles = find(query, ANSWERS_MAX - len(own), loose=not first)
    found = own + articles if first else articles + own
    setting, sure = setting_answer(query)
    if setting is None:
        return found
    return ([setting] + found if sure else found[:2] + [setting] + found[2:])[:ANSWERS_MAX]


def about_trouble(question):
    """Whether a question is about something that went wrong, not about how a thing is done."""
    return bool(by_code(question)) or TROUBLE.search(matching.fold(question).replace("'", "")) is not None


def known_names(ctx):
    """The names Connect knows here (worlds, players, crews, PCs): taken out of what Ask Sharever reads."""
    names = set()

    def add(*values):
        names.update(value for value in values if isinstance(value, str))

    hosting, social, window = ctx.hosting, ctx.social, getattr(ctx, "window", None)
    for world in (*(getattr(hosting, "worlds", None) or ()), *(getattr(hosting, "web_worlds", None) or ())):
        add(getattr(world, "title", None), getattr(world, "name", None))
    web = getattr(window.views[WORLDS], "web", None) if hasattr(window, "views") else None
    for world in getattr(web, "worlds", None) or ():   # sharever.app's rows: name, hostName, startingName, crewName …
        if isinstance(world, dict):
            add(*(value for key, value in world.items() if key == "name" or key.endswith("Name")))
    for crew in getattr(social, "crews", None) or ():
        add(getattr(crew, "name", None), *(world[-1] for world in getattr(crew, "worlds", None) or () if world))
    people = getattr(social, "friends", None)
    for group in vars(people).values() if hasattr(people, "__dict__") else ():
        for person in group if isinstance(group, (tuple, list)) else ():
            add(getattr(person, "name", None), getattr(person, "handle", None))
    return names


def problem_code(text):
    """A short code from problem words: "hosting_needs_attention"."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:64] or None


def scroll_area_of(widget):
    """The QScrollArea the page sits in (the window wraps every page in one), or None."""
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, QScrollArea):
        parent = parent.parentWidget()
    return parent


def open_link(url):
    if allowed_link(url):
        QDesktopServices.openUrl(QUrl(url))


class Elided(QLabel):
    """One line of words that never wraps: when there's no room it ends in "…" and the whole text is the
    tooltip."""

    def __init__(self, text, role):
        super().__init__()
        self.full = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", role)
        self.setAccessibleName(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def set_text(self, text):
        if text == self.full:
            return
        self.full = text
        self.setAccessibleName(text)
        shown = self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(1, self.width()))
        self.setText(shown if self.width() > 1 else text)
        self.setToolTip("" if shown == text else plain_tip(text))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        shown = self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, self.width())
        if shown != self.text():
            self.setText(shown)
        self.setToolTip("" if shown == self.full else plain_tip(self.full))


class ResultRow(QWidget):
    def __init__(self, result):
        super().__init__()
        self.result = result
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(14)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(result.title, "row-title", wrap=True)
        words.addWidget(self.title)
        self.snippet = label(result.snippet, "small", wrap=True)
        self.snippet.setVisible(bool(result.snippet))
        words.addWidget(self.snippet)
        layout.addLayout(words, 1)
        self.open = button("Open", lambda: open_link(result.url), "secondary", "External")
        self.open.setAccessibleName(f"Open {result.title}")
        self.open.setToolTip("Opens the help page in your browser")
        layout.addWidget(self.open, 0, Qt.AlignmentFlag.AlignVCenter)


class PlaceRow(QWidget):
    """A place in Connect that answers the search: Take me there opens it, the exact control lit."""

    def __init__(self, title, line, go):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(14)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(title, "row-title", wrap=True)
        words.addWidget(self.title)
        words.addWidget(label(line, "small", wrap=True))
        layout.addLayout(words, 1)
        self.open = button(TAKE_ME_THERE, go, "secondary")
        self.open.setAccessibleName(f"{TAKE_ME_THERE}: {title}")
        self.open.setToolTip("Opens it in Connect")
        layout.addWidget(self.open, 0, Qt.AlignmentFlag.AlignVCenter)


class SourceChip(RoundTag):
    """Where an answer came from, at its top: a book for a ready help-page answer (no AI), a sparkle for an AI
    one, which can be wrong (build18, the owner: like the website)."""

    def __init__(self, source):
        super().__init__()
        ai = source != "faq"
        tone = "warning" if ai else "success"
        row = QHBoxLayout(self)
        row.setContentsMargins(9, 3, 11, 3)
        row.setSpacing(6)
        self.glyph = QLabel()
        self.glyph.setPixmap(icon("spark" if ai else "book", tone, 14).pixmap(14, 14))
        row.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self.words = label(help_api.AI_ANSWER if ai else help_api.READY_ANSWER, "pill")
        row.addWidget(self.words, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setProperty("tone", tone)
        self.words.setProperty("tone", tone)
        self.setAccessibleName(self.words.text())
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)


def closing_x(shown, close):
    """The X that takes an answer or a notice off the page: ``close(shown)``. Hidden without ``close``."""
    x = icon_button("Close", "Close this answer", lambda *_: close(shown), size=32, icon_size=16, tip="Close")
    if close is None:
        x.hide()
    return x


class AnswerCard(QWidget):
    """One question and its answer, with links, where it came from, and thumbs."""

    def __init__(self, answer, feedback, go=None, look=None, report=None, close=None):
        """``look()``: ask again with this PC's checks along (the press is the player's yes), None when they went along
        already. ``report()``: Report a problem with this question in it. Both show for a problem, or after "No".
        ``close(card)``: the X at the top."""
        super().__init__()
        self.answer, self.asked = answer, answer.question
        self.feedback = feedback
        frame, layout = card(spacing=8, margins=(20, 16, 20, 16))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.chip = SourceChip(answer.source)
        self.source = self.chip.words
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        self.close_x = closing_x(self, close)
        top.addWidget(self.close_x, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)
        self.question = label(answer.question, "caption", wrap=True)
        layout.addWidget(self.question)
        self.blocks = []    # the words of each paragraph or list item
        self.markers = []   # a list item's "•" or "1." (its own column, so a long item wraps under its words)
        number = 0
        for kind, text in text_blocks(answer.text):
            number = number + 1 if kind == "ol" else 0
            line = label(text, "body", wrap=True)
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.blocks.append(line)
            if kind == "p":
                layout.addWidget(line)
                continue
            item = QHBoxLayout()
            item.setContentsMargins(8, 0, 0, 0)
            item.setSpacing(8)
            marker = label(f"{number}." if kind == "ol" else "•", "body")
            marker.setFixedWidth(22)
            marker.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            self.markers.append(marker)
            item.addWidget(marker, 0, Qt.AlignmentFlag.AlignTop)
            item.addWidget(line, 1)
            layout.addLayout(item)
        self.links = []
        self.there = None
        there_row = QHBoxLayout()
        there_row.setSpacing(8)
        if go is not None:   # the question is about a place in Connect: open it
            self.there = button(TAKE_ME_THERE, go, "secondary")
            self.there.setAccessibleName(f"{TAKE_ME_THERE}: the place this answer is about")
            there_row.addWidget(self.there)
        self.look = button(CHECK_PC, look, "secondary", "shield") if look is not None else None
        self.report = button(REPORT, report, "secondary", "bug") if report is not None else None
        for more in (self.look, self.report):
            if more is not None:
                there_row.addWidget(more)
        if self.look is not None:
            self.look.setToolTip(CHECK_PC_TIP)
        there_row.addStretch()
        layout.addLayout(there_row)
        for more in (self.look, self.report):   # in the card first: shown before that, each would be a window
            if more is not None:
                show_if(more, about_trouble(answer.question or ""))
        if answer.links:
            row = QHBoxLayout()
            row.setSpacing(8)
            for title, url in answer.links:
                link = button(title, lambda checked=False, u=url: open_link(u), "secondary", "External")
                link.setToolTip(plain_tip(url))
                self.links.append(link)
                row.addWidget(link)
            row.addStretch()
            layout.addLayout(row)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        foot.addStretch()
        self.helpful = label(HELPFUL, "small")
        foot.addWidget(self.helpful)
        self.up = button("", lambda: self.rate(True), "ghost", "ThumbUp")
        self.up.setAccessibleName("Yes, this helped")
        self.up.setToolTip("This helped")
        self.down = button("", lambda: self.rate(False), "ghost", "ThumbDown")
        self.down.setAccessibleName("No, this didn’t help")
        self.down.setToolTip("This didn’t help")
        foot.addWidget(self.up)
        foot.addWidget(self.down)
        layout.addLayout(foot)
        self.rated = None

    def rate(self, helpful):
        if self.rated is not None:
            return
        self.rated = helpful
        self.feedback(self.answer.conversation_id, helpful)
        self.up.hide()
        self.down.hide()
        self.helpful.setText(THANKS)
        if not helpful:
            for more in (self.look, self.report):
                if more is not None:
                    set_shown(more, True)


class NoticeCard(QWidget):
    """A friendly card for a question that didn't get an answer."""

    def __init__(self, question, error, relink, close=None):
        super().__init__()
        self.error, self.asked = error, question
        frame, layout = card(kind="notice", spacing=8, margins=(18, 14, 18, 14))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(label(question or "", "caption", wrap=True), 1)
        self.close_x = closing_x(self, close)
        top.addWidget(self.close_x, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        self.text = label(error.message, "body", wrap=True)
        layout.addWidget(self.text)
        self.relink = button("Sign in again", relink, "secondary", "Link")
        show_if(self.relink, error.relink)
        layout.addWidget(self.relink, 0, Qt.AlignmentFlag.AlignLeft)


class HelpView(QWidget):
    def __init__(self, ctx, backend=None):
        super().__init__()
        self.ctx = ctx
        self.backend = backend if backend is not None else help_api.backend_for(ctx, self)
        self.backend.changed.connect(self.update_from_backend)
        self.conversation_id = None
        self.problem_code = None
        self.origin = "help"
        self.looked = False           # the question on its way has this PC's checks along
        self.dark = False             # the assistant isn't live yet: "coming soon", help pages stay
        self.shown_ask = None         # the (answer, error) pair already on screen
        self.shown_results = None
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.heading = label(TITLE, "title")
        self.heading.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.heading)

        # Search ----------------------------------------------------------------------------
        self.search = line_edit(SEARCH_HINT)
        self.search.setMaxLength(QUERY_MAX)
        self.search.setClearButtonEnabled(True)
        self.search.setObjectName("helpSearch")
        self.search.setFixedHeight(SEARCH_HEIGHT)
        self.search.setMaximumWidth(SEARCH_WIDTH)
        self.search.setStyleSheet(f"QLineEdit#helpSearch {{ min-height: {SEARCH_HEIGHT - 2}px; border-radius: 16px; "
                                  "padding: 0 14px; font-size: 16px; }")
        self.search.addAction(icon("Search", "secondary", 18), self.search.ActionPosition.LeadingPosition)
        self.search.setAccessibleName("Search help")
        self.search.textChanged.connect(self.typed)
        self.search.returnPressed.connect(self.submit)
        search_row = QHBoxLayout()
        search_row.addStretch(1)
        search_row.addWidget(self.search, 1000)
        search_row.addStretch(1)
        layout.addLayout(search_row)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(DEBOUNCE_MS)
        self.debounce.timeout.connect(self.run_search)

        self.results_card, results_layout = card(spacing=0, margins=(0, 4, 0, 4))
        self.results = QVBoxLayout()
        self.results.setSpacing(0)
        results_layout.addLayout(self.results)
        self.empty = label(NO_MATCHES, "muted", wrap=True)
        self.empty.setContentsMargins(18, 10, 18, 10)
        results_layout.addWidget(self.empty)
        self.results_card.hide()
        layout.addWidget(self.results_card)
        self.result_rows = []
        # A question from the field: what it's doing, until the answer card comes (the follow-up box has its own).
        self.asking = QWidget()
        asking_row = QHBoxLayout(self.asking)
        asking_row.setContentsMargins(4, 0, 4, 0)
        asking_row.setSpacing(12)
        self.asking_activity = Activity("Sharever Help is thinking")
        asking_row.addWidget(self.asking_activity, 1, Qt.AlignmentFlag.AlignVCenter)
        self.asking_cancel = button("Cancel", self.backend.cancel, "secondary")
        asking_row.addWidget(self.asking_cancel, 0, Qt.AlignmentFlag.AlignVCenter)
        self.asking.hide()
        layout.addWidget(self.asking)
        # Asking Sharever Help, under what was found.
        self.ask_row, ask_row = card(spacing=10, margins=(18, 12, 18, 12))
        self.include = QCheckBox(INCLUDE)   # off by default, for the first question and its follow-ups alike
        self.include.setChecked(False)
        self.include.setToolTip(INCLUDE_TIP)
        ask_line = QHBoxLayout()
        ask_line.setSpacing(12)
        ask_line.addWidget(OneLine(ASK_ROW, "row-title"), 1)
        self.ask_top = button(ASK_TOP, self.submit, "secondary", "send")
        self.ask_top.setAccessibleName("Ask Sharever Help")
        self.ask_top.setToolTip(ASK_TIP)
        ask_line.addWidget(self.ask_top)
        self.unlinked = QWidget()
        unlinked_row = QHBoxLayout(self.unlinked)
        unlinked_row.setContentsMargins(0, 0, 0, 0)
        unlinked_row.setSpacing(8)
        unlinked_row.addWidget(label(UNLINKED_LINE, "muted"))
        self.link = button("Sign in", self.open_link_step, "secondary")
        unlinked_row.addWidget(self.link)
        ask_line.addWidget(self.unlinked)
        ask_row.addLayout(ask_line)
        ask_row.addWidget(self.include)
        self.ask_row.hide()
        layout.addWidget(self.ask_row)

        self.build_ask(layout)
        self.build_front(layout)
        self.build_stuck(layout)
        layout.addStretch()
        self.ask_closed = False
        self.unsent = False           # words still in the follow-up box when the last answer was closed: it stays
        self.clock = time.monotonic
        self.left = None              # when the player went to another page, None while Help is on screen
        self.unseen = False           # an answer came meanwhile

        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        self.refresh()

    def build_front(self, layout):
        """What Help shows until something is searched."""
        self.front = QWidget()
        front = QVBoxLayout(self.front)
        front.setContentsMargins(0, 0, 0, 0)
        front.setSpacing(16)
        self.tiles = TileRow()
        for index, (glyph, title, _groups, _first) in enumerate(TILES):
            tile = Tile(glyph, title)
            tile.clicked.connect(lambda at=index: self.choose_tile(at))
            self.tiles.add(tile)
        front.addWidget(self.tiles)
        self.list_title = label(OFTEN_TITLE, "card-title")
        front.addSpacing(8)
        front.addWidget(self.list_title)
        self.answers = AnswerList(self.way_to)
        front.addWidget(self.answers)
        self.chosen = None
        self.answers.show_articles(often())

        front.addSpacing(8)
        front.addWidget(label(AROUND_TITLE, "card-title"))
        self.around = TileRow()
        self.tour_tile = self.around.add(Tile("compass", TOUR_TITLE, TOUR_LINE))
        self.tour_tile.clicked.connect(lambda: self.open_guide("tour"))
        self.guide_cards = []
        for emblem, title, line, _step in GUIDES:
            tile = self.around.add(Tile(emblem.removeprefix("icon:"), title, line))
            tile.guide = None
            tile.clicked.connect(lambda tile=tile: self.walk_guide(tile.guide))
            self.guide_cards.append(tile)
        front.addWidget(self.around)
        for grid in (self.tiles, self.around):   # fixed-height tiles: the grid never grows past them
            grid.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.refresh_guides()
        layout.addWidget(self.front)

        self.check_card, check = card(spacing=0, margins=(20, 16, 20, 16))
        check_row = QHBoxLayout()
        check_row.setSpacing(14)
        self.check_tile = IconTile("shield")
        check_row.addWidget(self.check_tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.check_title = OneLine(CHECK_CARD, "row-title")
        self.check_line = OneLine("", "small")   # what the check found
        words.addWidget(self.check_title)
        words.addWidget(self.check_line)
        self.check_line.hide()
        check_row.addLayout(words, 1)
        self.check_details = button("See details", lambda: self.ctx.open_view(DIAGNOSTICS), "secondary")
        self.check_details.hide()
        check_row.addWidget(self.check_details)
        self.check = button("Check now", self.check_now, "primary", "refresh")
        check_row.addWidget(self.check)
        check.addLayout(check_row)
        front.addWidget(self.check_card)

    def build_stuck(self, layout):
        """Still stuck: Discord or a report. Then the Games page and the keys."""
        from .support import discord_button
        from .welcome import DISCORD
        self.stuck, stuck = card(spacing=0, margins=(20, 16, 20, 16))
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(IconTile("chat"), 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(OneLine(STUCK_TITLE, "row-title"), 1)
        self.discord = discord_button(self.stuck, words=DISCORD)
        row.addWidget(self.discord)
        self.report = button("Report a problem", self.report_problem, "secondary", "bug")
        row.addWidget(self.report)
        stuck.addLayout(row)
        layout.addWidget(self.stuck)
        more = QVBoxLayout()   # nothing to do with the words typed: away while searching
        self.more = QWidget()
        self.more.setLayout(more)
        more.setContentsMargins(0, 0, 0, 0)
        more.setSpacing(layout.spacing())
        games, inside = card(spacing=0, margins=(0, 0, 0, 0))
        self.games = RowHeader()
        self.games.setAccessibleName(GAMES_LINE)
        row = QHBoxLayout(self.games)
        row.setContentsMargins(20, 16, 20, 16)
        row.setSpacing(14)
        row.addWidget(IconTile("controller"), 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(OneLine(GAMES_LINE, "row-heading"), 1)
        arrow = QLabel()
        arrow.setPixmap(chevron_icon(0).pixmap(16, 16))
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        self.games.clicked.connect(lambda: self.ctx.open_view(GAMES))
        inside.addWidget(self.games)
        more.addWidget(games)

        from ..shortcuts import LIST as SHORTCUTS
        keys = QWidget()
        rows = QGridLayout(keys)
        rows.setContentsMargins(20, 4, 20, 16)
        rows.setHorizontalSpacing(14)
        rows.setVerticalSpacing(8)
        for at, (key, what) in enumerate(SHORTCUTS):
            rows.addWidget(label(key, "tag"), at, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            rows.addWidget(label(what, "small", wrap=True), at, 1)
        rows.setColumnStretch(1, 1)
        self.shortcuts = FoldCard("window", "Keyboard shortcuts", rows=[keys])
        more.addWidget(self.shortcuts)
        layout.addWidget(self.more)

    def build_ask(self, layout):
        """The answers from Sharever Help, and the box that follows up on them."""
        self.coming_soon = label(COMING_SOON, "muted", wrap=True)
        layout.addWidget(self.coming_soon)

        self.conversation = QVBoxLayout()
        self.conversation.setSpacing(12)
        layout.addLayout(self.conversation)
        self.cards = []

        self.ask_box, ask_layout = card(spacing=10, margins=(20, 16, 20, 16))
        self.ask_title = label(ASK_TITLE, "section")
        ask_top = QHBoxLayout()
        ask_top.setSpacing(10)
        ask_top.addWidget(self.ask_title)
        ask_top.addStretch(1)
        ask_layout.addLayout(ask_top)
        self.question = QPlainTextEdit()
        self.question.setPlaceholderText(ASK_HINT)
        self.question.setTabChangesFocus(True)
        self.question.setFixedHeight(104)
        self.question.setAccessibleName("Your question")
        self.question.textChanged.connect(self.update_ask)
        ask_layout.addWidget(self.question)
        meta = QHBoxLayout()
        meta.addStretch(1)
        self.counter = label(f"0 / {QUESTION_MAX}", "small")
        self.counter.setAccessibleName("Characters used")
        meta.addWidget(self.counter)
        ask_layout.addLayout(meta)
        self.thinking_box = QWidget()
        thinking = QVBoxLayout(self.thinking_box)
        thinking.setContentsMargins(0, 0, 0, 0)
        thinking.setSpacing(6)
        self.activity = Activity("Sharever Help is thinking")
        thinking.addWidget(self.activity)
        thinking.addWidget(label(THINKING, "small"))
        self.thinking_box.hide()
        ask_layout.addWidget(self.thinking_box)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.quota = label("", "small")
        self.quota.hide()
        actions.addWidget(self.quota)
        self.budget = label("Sharever Help’s free monthly budget is running low. Answers may stop until next "
                            "month.", "small")
        self.budget.hide()
        actions.addWidget(self.budget)
        actions.addStretch()
        self.restart = button("Start over", self.start_over, "link")
        self.restart.setToolTip("Ask a new question instead of a follow-up")
        self.restart.hide()
        actions.addWidget(self.restart)
        self.cancel = button("Cancel", self.backend.cancel, "secondary")
        self.cancel.hide()
        actions.addWidget(self.cancel)
        self.send = button("Send", self.ask, "primary")
        actions.addWidget(self.send)
        self.close_button = button("Back", self.close_ask, "ghost", "Back")
        self.close_button.setToolTip("Close this without sending anything (Esc)")
        actions.insertWidget(0, self.close_button)
        ask_layout.addLayout(actions)
        self.ask_box.hide()
        layout.addWidget(self.ask_box)
        # The follow-up box was closed after an answer: it opens again here.
        self.ask_open = button(ASK_OPEN, self.open_ask, "secondary", "chat")
        self.ask_open.hide()
        layout.addWidget(self.ask_open, 0, Qt.AlignmentFlag.AlignLeft)

    # The front ---------------------------------------------------------------------------------
    def way_to(self, article):
        """What an article's Take me there does, or None when it has no place in Connect."""
        place = article_place(article)
        return None if place is None else lambda *_: take_me_there(self.ctx, *place)

    def choose_tile(self, index):
        """A tile puts its answers in the list; pressed again, what is asked most comes back."""
        self.chosen = None if index == self.chosen else index
        with still(self.front):
            for at, tile in enumerate(self.tiles.items):
                tile.set_chosen(at == self.chosen)
            if self.chosen is None:
                self.list_title.setText(OFTEN_TITLE)
                self.answers.show_articles(often())
            else:
                self.list_title.setText(TILES[index][1])
                self.answers.show_articles(tile_articles(index))

    def check_now(self):
        """Diagnostics' own checks, their result said here."""
        window = getattr(self.ctx, "window", None) or self.window()
        diagnostics = window.views[DIAGNOSTICS]
        diagnostics.rerun()
        words, code = diagnostics.problem()
        with still(self.check_card):
            self.check_title.setText(diagnostics.headline.text())
            self.check_line.setText(words or diagnostics.summary.text())
            set_shown(self.check_line, bool(self.check_line.text()))
            self.check.setText("Check again")
            self.check.setProperty("kind", "secondary")
            repolish(self.check)
            glyph, tone = ("Alert", "warning") if code else ("Check", "success")
            size = self.check_tile.glyph
            self.check_tile.setPixmap(icon(glyph, tone, size).pixmap(size, size))
            set_shown(self.check_details, True)

    # Search ------------------------------------------------------------------------------------
    def typed(self, *_):
        self.debounce.start()
        self.show_include()

    def show_include(self):
        """The Ask row, under what was found: only with a question in the field."""
        asked = len(self.search.text().strip()) >= QUERY_MIN
        set_shown(self.include, self.linked)
        set_shown(self.ask_row, not self.dark and asked)

    def run_search(self):
        self.debounce.stop()
        query = self.search.text().strip()
        backend = self.backend
        if len(query) < QUERY_MIN:
            backend.query = ""
            self.show_results(None, hidden=True)
            return
        if answers(query):   # Connect knows it itself: nothing is asked of the site
            self.show_results(())
            return
        if query == backend.query and backend.search_state in ("busy", "done"):   # a failed one is tried again
            if backend.search_state != "busy":
                self.show_results(backend.results)
            return
        backend.search(query)
        if backend.search_state == "busy":
            self.show_results(None)

    def show_results(self, results, hidden=False):
        """What answers the words in the field: Connect's own answers, or the site's when it has none."""
        found = [] if hidden else answers(self.search.text())
        shown = None if hidden else (tuple(getattr(entry, "slug", None) or entry[0] for entry in found),
                                     None if results is None else tuple((getattr(r, "title", ""), getattr(r, "snippet", ""))
                                                                        for r in results))
        if shown is not None and shown == self.shown_results and self.results_card.isVisible():
            return   # the same answers: the rows (and the one under the pointer) stay as they are
        self.shown_results = shown
        with still(self):   # drawn once, every row laid out
            self.fill_results(results, hidden, found)
            set_shown(self.front, hidden)
            set_shown(self.more, hidden)

    def fill_results(self, results, hidden, found):
        for row in self.result_rows:
            row.deleteLater()
        self.result_rows = []
        while self.results.count():
            item = self.results.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
        if hidden:
            self.results_card.hide()
            return
        rows = []
        for entry in found:
            if hasattr(entry, "slug"):
                rows.append(Answer(entry, self.way_to(entry)))
            else:
                title, line, page_index = entry
                rows.append(PlaceRow(title, line, lambda checked=False, t=title, p=page_index:
                                     take_me_there(self.ctx, t, p)))
        if rows and isinstance(rows[0], Answer):
            rows[0].set_expanded(True, animate=False)   # the best answer, read at once
        rows += [ResultRow(result) for result in results or ()]
        for index, row in enumerate(rows):
            if index:
                self.results.addWidget(divider())
            self.result_rows.append(row)
            self.results.addWidget(row)
        waiting = results is None and not rows and self.backend.search_state == "busy"
        asks = self.linked and not self.dark
        if waiting:
            self.empty.setText(LOOKING)
        elif results is None:   # the site didn't answer: not the same as "no matches"
            self.empty.setText(SITE_AWAY if asks else SITE_AWAY_SIGNED_OUT)
        else:
            self.empty.setText(NO_MATCHES if asks else NO_MATCHES_SIGNED_OUT)
        self.empty.setVisible(not rows)
        self.results_card.show()
        self.results.activate()

    # Ask ---------------------------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.clean_if_old()
            self.left, self.unseen = None, False
        self.refresh_guides()

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():   # a minimised window isn't another page: the answer may be followed in the game
            self.left = self.clock()

    def clean_if_old(self):
        """Back after CLEAN_AFTER_S elsewhere: Help as new (26 Dec, the owner: answers go away once they're done with).
        Never while an answer is on its way or unread, or a follow-up is half written."""
        if self.left is None or self.clock() - self.left < CLEAN_AFTER_S:
            return
        writing = self.ask_box.isVisibleTo(self) and self.question.toPlainText().strip()
        if self.unseen or writing or self.backend.ask_state == "busy":
            return
        with still(self):
            self.clear_answers()
            self.question.clear()
            self.search.clear()
            self.run_search()   # the front again, now and not after the typing pause
            if self.chosen is not None:
                self.choose_tile(self.chosen)
            self.refresh()
        area = scroll_area_of(self)
        if area is not None:
            area.verticalScrollBar().setValue(0)

    def refresh_guides(self):
        """Each guide card says what's left on this PC; the most useful first, done ones last."""
        from .guides import guides
        try:
            found = guides(self.ctx, getattr(self.ctx, "ui", None))
        except Exception:   # noqa: BLE001 - a guide that can't read its state keeps its plain words
            return
        with still(self.around):
            for tile, guide in zip(self.guide_cards, found):
                tile.guide = guide
                tile.set_picture(guide.emblem.removeprefix("icon:"))
                tile.set_words(guide.title, "Done" if guide.done else guide.tag.removeprefix("Guide · "), guide.done)
            done = bool(getattr(getattr(self.ctx, "ui", None), "tour_done", False))
            self.tour_tile.set_words(TOUR_TITLE, "Take it again any time" if done else TOUR_LINE, done)

    def walk_guide(self, guide):
        """A guide's steps that are left, one by one on the real controls (the tour's light), checking off."""
        if guide is None:
            return
        window = getattr(self.ctx, "window", None) or self.window()
        tour = getattr(window, "tour", None)
        if tour is not None and hasattr(tour, "open_walk") and getattr(window, "signin", None) is None:
            from .guides import find
            tour.open_walk(guide.title, guide.walk, find)

    def open_guide(self, step):
        window = getattr(self.ctx, "window", None) or self.window()
        if step == "tour":   # the Sharever tour from its first step, a walk-through that changes nothing
            if hasattr(window, "open_tour"):
                window.open_tour(0)
            return
        if hasattr(window, "open_guide"):
            from .guide import STEPS
            window.open_guide(STEPS.index(step))

    def report_problem(self, words=""):
        window = getattr(self.ctx, "window", None) or self.window()
        if hasattr(window, "report_problem"):
            window.report_problem(words) if isinstance(words, str) and words else window.report_problem()

    @property
    def linked(self):
        device = self.ctx.device
        if device is not None and device.connection.state is not ConnectionState.CONNECTED:
            return False
        return self.backend.can_ask

    def close_ask(self):
        """Back or Esc: leave the question at any step. Nothing is sent or filed; a question on its way stops."""
        if not self.ask_box.isVisibleTo(self):
            return False
        if self.backend.ask_state == "busy":
            self.backend.cancel()
        self.ask_closed = True
        self.unsent = False
        open_section(self.ask_box, False)
        self.refresh()
        return True

    def close_card(self, shown):
        """The X on an answer. An answer still on its way to the same question, or to a conversation with nothing
        left on the page, is called off: it must not open again. Words typed so far stay."""
        if shown not in self.cards:
            return
        last = len(self.cards) == 1
        focused = self.focusWidget()
        with still(self):
            if self.backend.ask_state == "busy" and (last or self.backend.question == shown.asked):
                self.backend.cancel()
            if focused is not None and shown.isAncestorOf(focused):
                self.setFocus(Qt.FocusReason.OtherFocusReason)   # or Qt picks the next one and scrolls to it
            if last:   # nothing left to follow up on
                self.clear_answers(keep=bool(self.question.toPlainText().strip()) and self.ask_box.isVisibleTo(self))
            else:
                self.take_off(shown)
            self.refresh()

    def take_off(self, shown):
        self.cards.remove(shown)
        self.conversation.removeWidget(shown)
        shown.hide()
        shown.deleteLater()

    def clear_answers(self, keep=False):
        """Every answer off the page, the conversation over. ``keep``: the words in the follow-up box stay."""
        for shown in tuple(self.cards):
            self.take_off(shown)
        self.conversation_id = None
        self.unsent = keep
        if not keep:
            self.include.setChecked(False)
            self.ask_closed = False
        self.quota.hide()
        self.budget.hide()

    def back_one(self):
        """The mouse's back button: out of the question form first."""
        return self.close_ask()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.close_ask():
            return
        super().keyPressEvent(event)

    def open_ask(self):
        """Ask a follow-up: the box that was closed after an answer."""
        self.ask_closed = False
        open_section(self.ask_box, True, then=self.reveal_ask)
        self.refresh()

    def submit(self):
        """Enter or Ask in the field: the matches stay; the words go to Sharever Help as a new question, which
        answers from a ready help page when one fits and with AI only when none does. Signed out (or while the
        assistant isn't live) it only searches."""
        text = " ".join(self.search.text().split())
        if not self.linked or self.dark or len(text) < QUERY_MIN:
            self.run_search()
            return
        if self.backend.ask_state == "busy":
            return
        self.run_search()
        self.conversation_id = None   # the field starts a new question; the follow-up box continues one
        self.looked = self.include.isChecked()
        context = help_api.build_context(self.info(), True) if self.include.isChecked() else None
        self.backend.ask(text[:QUESTION_MAX], context, None)
        self.refresh()

    def reveal_ask(self):
        if not self.ask_box.isVisibleTo(self):
            return
        self.reveal(self.ask_box)
        self.question.setFocus(Qt.FocusReason.OtherFocusReason)

    def reveal(self, widget):
        """Scroll ``widget`` into view: a quick glide, or an instant jump when motion is reduced."""
        area = scroll_area_of(self)
        if area is None:
            return False
        bar = area.verticalScrollBar()
        animation = getattr(self, "scroll_animation", None)
        if animation is not None:
            animation.stop()
            self.scroll_animation = None
        start = bar.value()
        area.ensureWidgetVisible(widget, 0, REVEAL_MARGIN)
        end = bar.value()
        if end != start and not reduces_motion():
            bar.setValue(start)
            # On the display clock (a QPropertyAnimation steps at 60 Hz on any screen); the page moves: big.
            animation = ClockAnimation(self, big="scroll")
            animation.setDuration(SCROLL_MS)
            animation.setStartValue(start)
            animation.setEndValue(end)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.valueChanged.connect(lambda value, b=bar: b.setValue(round(float(value))))
            animation.finished.connect(lambda: setattr(self, "scroll_animation", None))
            animation.finished.connect(animation.deleteLater)
            self.scroll_animation = animation
            animation.start()
        return True

    def reveal_later(self, widget):
        QTimer.singleShot(0, widget, lambda: self.reveal(widget))

    def open_link_step(self):
        signin = getattr(self.ctx.window, "request_signin", None)
        if callable(signin) and signin():
            return
        guide = getattr(self.ctx.window, "open_guide", None)
        if callable(guide):
            guide(0)
        else:
            self.ctx.open_view(HOME)

    def info(self):
        """Everything the context may hold; help_api.build_context decides what actually goes.

        Reads the world's settings files and the Diagnostics log, so it runs only when the box is ticked.
        """
        ctx = self.ctx
        info = {"appVersion": AGENT_VERSION, "page": self.origin, "problemCode": self.problem_code}
        view, hosting = ctx.view, ctx.hosting
        if view is not None:
            info["hostingState"] = HOSTING_STATES.get(view.status()[0])
            evidence = view.evidence
            if view.running and evidence.map:
                info["map"] = evidence.map
        network = getattr(getattr(hosting, "evidence", None), "network", None) if hosting is not None else None
        if network is not None:
            info["firewall"] = network.firewall
            guest = network.guest
            path = guest.self_path if guest is not None else None
            info["networkPath"] = path if path in ("direct", "relay") else "none"
        if hosting is not None:
            try:
                world = hosting.world_details()
            except Exception:
                world = None
            if isinstance(world, dict):
                info["modIds"], info["settings"] = world.get("modIds"), world.get("settings")
        sink = getattr(ctx.diagnostics, "sink", None)
        path = getattr(sink, "baseFilename", None)
        if path:
            info["logTail"] = help_api.log_tail(path)
        try:   # Diagnostics' own checks and what went wrong lately, as Report a problem has them
            checks = self.ctx.window.views[DIAGNOSTICS]
            checks.rerun()
            found = checks.technical_text()
        except Exception:   # noqa: BLE001 - without them the question still goes
            log.warning("The checks for Ask Sharever couldn't be read", exc_info=True)
            found = ""
        # The checks come last: what is too long is cut from the front.
        info["logTail"] = help_api.pc_report("\n\n".join(part for part in (info.get("logTail"), found) if part),
                                             known_names(ctx))
        return info

    def ask(self):
        text = self.question.toPlainText().strip()
        if not text or len(text) > QUESTION_MAX or not self.linked or self.dark:
            return
        self.looked = self.include.isChecked()
        context = help_api.build_context(self.info(), True) if self.looked else None
        self.backend.ask(text, context, self.conversation_id)

    def look_and_ask(self, question):
        """Check this PC and answer again: the same question with what Diagnostics finds, in the same conversation."""
        if self.backend.ask_state == "busy" or not self.linked or self.dark:
            return
        self.include.setChecked(True)   # the follow-ups keep it; the box shows it and turns it off
        self.looked = True
        self.backend.ask(question[:QUESTION_MAX], help_api.build_context(self.info(), True), self.conversation_id)
        self.refresh()

    def start_over(self):
        """A new question: the old answers go too."""
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)   # first: what has the focus now goes
        self.search.selectAll()
        with still(self):
            self.clear_answers()
            self.question.clear()
            self.refresh()

    def update_from_backend(self):
        backend = self.backend
        if backend.search_state in ("done", "failed") and backend.query == self.search.text().strip():
            self.show_results(backend.results)
        shown = (backend.answer, backend.error)
        if backend.ask_state == "busy":
            self.shown_ask = None   # the same answer to a new question is a new answer: the old one may be closed
        if backend.ask_state in ("done", "failed") and shown != self.shown_ask:
            self.shown_ask = shown
            if backend.answer is not None:
                self.add_answer(backend.answer)
            elif backend.error is not None:
                self.add_error(backend.question, backend.error)
        self.refresh()

    def add_answer(self, answer):
        self.conversation_id = answer.conversation_id or self.conversation_id
        self.unseen = not self.isVisible()
        places = in_app(answer.question or "", limit=1)
        go = None
        first = next((article for article in answers(answer.question or "")[:2] if hasattr(article, "slug")
                      and article_place(article) is not None), None)
        if first is not None:   # the answer Connect has of its own knows the exact place
            go = self.way_to(first)
        elif places:
            title, _, page = places[0]
            go = lambda checked=False, t=title, p=page: take_me_there(self.ctx, t, p)
        look = None if self.looked or not self.linked else lambda *_: self.look_and_ask(answer.question)
        answer_card = AnswerCard(answer, self.backend.feedback, go, look, lambda *_: self.report_problem(
            f"{answer.question}\n\nWhat Sharever Help said:\n{answer.text}"), self.close_card)
        self.unsent = False
        self.cards.append(answer_card)
        self.conversation.addWidget(answer_card)
        self.reveal_later(answer_card)
        self.question.clear()
        self.quota.setText(answer.quota_line)
        self.quota.setVisible(bool(answer.quota_line))
        self.budget.setVisible(answer.budget_low)

    def add_error(self, question, error):
        if error.dark:
            self.dark = True
            return
        self.unseen = not self.isVisible()
        notice = NoticeCard(question, error, self.open_link_step, self.close_card)
        self.cards.append(notice)
        self.conversation.addWidget(notice)
        self.reveal_later(notice)

    def prefill(self, query="", code=None, origin="help"):
        """Open with a problem already typed in: the search runs at once, the code goes in the context."""
        self.clean_if_old()
        self.left = None   # what comes now is new
        self.problem_code = code if code and help_api.CODE.fullmatch(code) else None
        self.origin = origin if origin in help_api.PAGES else "help"
        query = " ".join(query.split())[:QUERY_MAX]
        self.search.setText(query)
        self.run_search()
        if query and not self.question.toPlainText().strip():
            self.question.setPlainText(query[:QUESTION_MAX])

    # State -------------------------------------------------------------------------------------
    def update_ask(self):
        count = len(self.question.toPlainText())
        self.counter.setText(f"{count} / {QUESTION_MAX}")
        self.counter.setProperty("role", "error" if count > QUESTION_MAX else "small")
        self.counter.style().unpolish(self.counter)
        self.counter.style().polish(self.counter)
        busy = self.backend.ask_state == "busy"
        text = self.question.toPlainText().strip()
        self.send.setEnabled(bool(text) and count <= QUESTION_MAX and not busy and self.linked and not self.dark)

    def refresh(self, *_):
        linked = self.linked
        busy = self.backend.ask_state == "busy"
        self.coming_soon.setVisible(self.dark)
        set_shown(self.ask_top, linked)
        self.ask_top.setEnabled(linked and not busy)
        set_shown(self.unlinked, not linked)
        # The follow-up box only once there's an answer to follow up on (one field for a first question).
        if self.dark or not linked or not (self.cards or self.unsent):
            open_section(self.ask_box, False, animate=False)
        elif not self.ask_closed:
            open_section(self.ask_box, True, animate=False)
        follow_up = self.conversation_id is not None
        self.ask_title.setText(FOLLOW_UP if self.cards else ASK_TITLE)
        self.restart.setVisible(follow_up and not busy)
        in_box = self.ask_box.isVisibleTo(self)
        self.asking.setVisible(busy and not in_box)
        self.ask_open.setVisible(follow_up and self.ask_closed and linked and not self.dark)
        self.thinking_box.setVisible(busy)
        self.cancel.setVisible(busy)
        self.question.setReadOnly(busy)
        self.include.setEnabled(not busy)
        self.show_include()
        self.update_ask()
