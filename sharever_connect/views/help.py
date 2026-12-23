"""Help (round 2): "How can I help?", a search field, six popular topics, three short guides, and a card for
when you're still stuck (Discord, Report a problem, Sharever Help). Quick answers come from the help pages
first, then Sharever Help for whatever's left.

The page talks only to a help_api.HelpBackend. Answers are plain text: paragraphs and "- " bullets
become labels, links become buttons (sharever.app only). World info is sent only when
the player ticks the box, and only what help_api.build_context allows.
"""

import re

from PySide6.QtCore import QEasingCurve, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..components import (Activity, Emblem, HoverFill, IconTile, MOTION, button, card, divider, icon, label,
                          line_edit, plain_tip, reduces_motion, reveal as open_section, show_if)
from ..device_protocol import AGENT_VERSION
from ..device_session import ConnectionState
from ..frame_clock import ClockAnimation
from ..pages import CardGrid, header, page
from . import help_api
from .common import HELP, HOME, HOSTING, SETTINGS, WORLDS, DIAGNOSTICS, SUPPORT
from .help_api import BROWSE_URL, COMING_SOON, QUERY_MAX, QUERY_MIN, QUESTION_MAX, allowed_link, text_blocks

TITLE = "How can I help?"
SUBTITLE = "Quick answers first. Ask me if you’re stuck."
# One field for everything (the owner, 21 Dec card "Egy mező mindenre"): matches show while typing; Enter or Ask
# answers, from a ready help page when one fits (no AI) and with AI only when none does. The answer's chip says
# which (help_api.READY_ANSWER / AI_ANSWER); the AI warning sits only on AI answers.
SEARCH_HINT = "Search or ask, like “friends can’t join”"
NO_MATCHES = "No matches. Press Enter to ask."
BROWSE = "Browse help on sharever.app"
ASK_OPEN = "Ask a question"
ASK_TOP = "Ask"
ASK_TIP = "A ready answer from the help pages when one fits, otherwise AI"
UNLINKED_LINE = "Sign in to ask a question here."
STUCK_TITLE = "Still stuck? Ask me."
STUCK_TEXT = "Message me on Discord for quicker help, or report a problem, and I'll take a look."
GUIDE_TAG = "Guide · 3 steps"   # 21 Dec: steps, not minutes (guides.Guide.tag says what's left)
# Three short guides, each opening the setup guide at its step. Pictures: an icon on the warm ground
# (game-general). The Sharever tour is Home's card only (the owner, 21 Dec); Help's search finds it there.
GUIDES = (
    ("icon:rocket", "Set up this PC", "Sign in and get the files.", "link"),
    ("icon:play", "Start your first world", "Pick a world and press Start.", "world"),
    ("icon:userplus", "Invite your friends", "Send a friend an invite.", "invite"),
)
# The answers, folded into three groups (round 2: no loose lists). Each lists IN_APP titles.
ANSWER_GROUPS = (
    ("Play", "Playing and hosting", "Start, stop and host worlds",
     ("Start, stop or save a world", "Get this PC ready to host", "Add mods to a world", "Pick a map",
      "Don’t host on my PCs")),
    ("Users", "Friends and saves", "Friends, crew worlds and backups",
     ("Friends and invites", "Continue your crew’s world here", "Restore a backup", "Appear offline")),
    ("wrench", "The app and problems", "Updates, problems, privacy and support",
     ("Take the Sharever tour", "Check for updates", "Find out what’s wrong", "Report a problem",
      "What Connect sends", "Is Connect open source?", "Remove Connect", "Support Sharever")),
)
# The popular topics are signposts: a title that never wraps and a one-line caption; the steps live in the
# answers. (title, caption, page, icon)
TOPICS = (
    ("Check for updates", "Get the newest Connect.", SETTINGS, "update"),
    ("Start, stop or save a world", "What each button does.", WORLDS, "Play"),
    ("Continue a crew world here", "Start here gets the latest save.", WORLDS, "Users"),
    ("Restore a backup", "Put an earlier save back.", WORLDS, "history"),
    ("Friends and invites", "Add people and share a world.", WORLDS, "userplus"),
    ("Appear offline", "Hide that you are online.", HOME, "moon"),
)
TOPIC_HEIGHT = 78
# An answer's button names where it goes.
PLACE_NAMES = {HOME: "Home", WORLDS: "Worlds", SETTINGS: "Settings", HOSTING: "setup", DIAGNOSTICS: "Diagnostics",
               SUPPORT: "Support", HELP: "Help"}
GUIDE_HEIGHT = 110
ASK_TITLE = "Ask Sharever Help"
FOLLOW_UP = "Ask a follow-up"
ASK_HINT = "What’s going on? The more you say, the better the answer."
INCLUDE = "Include my app and world info (no passwords, files, names or addresses)"
INCLUDE_TIP = ("Off by default. When on, your question also includes the app version, hosting state, map, mod "
               "IDs, safe world settings and recent Connect events, so the answer fits your setup. Passwords, file "
               "paths, names and addresses are removed first.")
THINKING = "Thinking…"
UNLINKED = "Sign in to ask Sharever Help."
HELPFUL = "Was this helpful?"
THANKS = "Thanks for telling me."
DEBOUNCE_MS = 300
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
     "Worlds: Start here continues a crew world from the latest save.", WORLDS),
    (("backup", "backups", "restore", "rollback", "lost"), "Restore a backup",
     "A world’s page → Saves → Backups: put an earlier save back.", WORLDS),
    (("friend", "friends", "add", "handle", "invite", "join", "cant join", "can’t join"), "Friends and invites",
     "Worlds shows friends’ worlds with Join. Add friends on Friends, then invite them to a world from their card.", WORLDS),
    (("offline", "invisible", "appear offline", "hide"), "Appear offline",
     "Click your name at the bottom of the sidebar and choose Appear offline.", HOME),
    (("opt out", "dont host", "don’t host", "hosting off", "my pcs"), "Don’t host on my PCs",
     "Friends → Crews: turn off Let my PCs host crew worlds.", SETTINGS),
    (("hosting", "server", "files", "download", "install", "ark", "prepare", "ready"), "Get this PC ready to host",
     "Home → Get this PC ready: download the ARK server files and check this PC.", HOSTING),
    (("slow", "lag", "error", "problem", "crash", "log", "logs", "diagnostics"), "Find out what’s wrong",
     "☰ → Save diagnostics: check this PC for problems and save logs to share with support.", DIAGNOSTICS),
    (("support", "donate", "help us", "fund"), "Support Sharever",
     "Sharever is free. Support keeps it running.", SUPPORT),
    (("mod", "mods", "workshop", "steam workshop"), "Add mods to a world",
     "New world → Mods: search the Steam Workshop by name, or paste a link or ID.", WORLDS),
    (("map", "maps", "dlc", "island", "ragnarok", "center"), "Pick a map",
     "New world → Map: every official map. Players need it in their own ARK to join.", WORLDS),
    (("report", "bug", "broken", "discord", "contact"), "Report a problem",
     "Report a problem sends what went wrong to me. For quicker help, message me on Discord.", HELP),
    (("tour", "walkthrough", "walk through", "show me around", "learn", "how does it work", "how it works"),
     "Take the Sharever tour", "Home → Take the Sharever tour: everything Sharever does, one short step at a time.",
     HOME),
    (("privacy", "private", "data", "tracking", "what does connect send", "what connect sends", "sharever.app see"),
     "What Connect sends", "Settings → About → What Connect sends: what sharever.app sees, and what stays on your PCs.",
     SETTINGS),
    (("open source", "source code", "source", "gpl", "license", "licence", "github", "free software"),
     "Is Connect open source?", "Yes: free software under GPL-3.0. Settings → About → Source code opens it on GitHub.",
     SETTINGS),
    (("uninstall", "remove connect", "delete connect"), "Remove Connect",
     "Settings → Remove Connect: uninstall Connect and what it added.", SETTINGS),
)
# A popular topic's title as its answer above, when the card says it shorter.
TOPIC_ANSWERS = {"Continue a crew world here": "Continue your crew’s world here"}


# "Take me there" (build13 plan): the exact place an answer is about, opened and highlighted.
# title -> target for window.take_me_there ("setting:<row title>", or a named control).
TAKE_ME_THERE = "Take me there"
TARGETS = {
    "Check for updates": "check-updates",
    "Don’t host on my PCs": "crew-host",
    "Appear offline": "account",
    "Find out what’s wrong": "diagnostics",
    "Get this PC ready to host": "ready",
    "Friends and invites": "friends",
    "Support Sharever": "support",
    # The exact control on Worlds (the owner, 20 Dec: the topics and answers go straight to the point).
    "Start, stop or save a world": "world-action",
    "Continue your crew’s world here": "world-action",
    "Restore a backup": "world-card",
    "Add mods to a world": "new-world",
    "Pick a map": "new-world",
    "Report a problem": "report",
    "Remove Connect": "setting:Remove Connect from this PC",
    "What Connect sends": "setting:What Connect sends",
    "Is Connect open source?": "setting:Source code",
    "Take the Sharever tour": "tour-card",   # Home's tour card, lit (it left Help on 21 Dec)
}


def take_me_there(ctx, title, page):
    """Open ``title``'s place in Connect: its page, its group or page in Settings opened, the control lit."""
    window = getattr(ctx, "window", None)
    if window is not None and hasattr(window, "take_me_there"):
        window.take_me_there(page, TARGETS.get(title))
    else:
        ctx.open_view(page)


def in_app(query, limit=3):
    """Connect's own places that match ``query``, best first: [(title, line, page)]."""
    words = " ".join(re.sub(r"[^\w’' ]+", " ", query.lower()).split())
    if len(words) < 3:
        return []
    scored = []
    for index, (keys, title, line, page) in enumerate(IN_APP):
        score = sum(2 if key == words else 1 for key in keys if key in words or (len(words) >= 4 and words in key))
        if words in title.lower():
            score += 2
        if score:
            scored.append((-score, index, (title, line, page)))
    return [item for *_, item in sorted(scored)[:limit]]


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


class TopicCard(QWidget):
    """One of Help's popular topics: a card that opens the place in Connect it is about. A clickable card
    rather than a QPushButton, so its two lines set its height (a push button keeps its own one-line height)."""

    def __init__(self, title, line, run, glyph=None):
        super().__init__()
        self.run = run
        self.setObjectName("topic")
        HoverFill(self)   # its fill fades on hover; the border and size never change
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        self.setAccessibleDescription(line)
        self.setFixedHeight(TOPIC_HEIGHT)   # round 2: every signpost the same height, one line each
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(14)
        self.tile = None
        if glyph:
            self.tile = IconTile(glyph, 44)
            self.tile.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        column = QVBoxLayout()
        column.setSpacing(2)
        column.addStretch()
        self.words = []
        for text, role in ((title, "row-title"), (line, "small")):
            item = Elided(text, role)
            item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            column.addWidget(item)
            self.words.append(item)
        column.addStretch()
        row.addLayout(column, 1)

    def click(self):
        self.run()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.click()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.click()
            return
        super().keyPressEvent(event)


class GuideCard(TopicCard):
    """One of Help's short guides: a picture band, the "Guide · 2 min" tag, a title and a line. It opens the
    setup guide at its step."""

    def __init__(self, emblem, title, line, run):
        QWidget.__init__(self)
        self.run = run
        self.setObjectName("topic")
        HoverFill(self)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"Guide: {title}")
        self.setAccessibleDescription(line)
        self.setFixedHeight(GUIDE_HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 0, 20, 0)
        row.setSpacing(18)
        # The picture: an 88 x 68 tile on the warm glow with a 60 px emblem.
        self.picture = Emblem("", radius=12, emblem=emblem)
        self.picture.art_size = 60
        self.picture.setFixedSize(88, 68)
        self.picture.setAccessibleName(title)
        self.picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignVCenter)
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addStretch()
        self.tag = label(GUIDE_TAG, "guide-tag")
        tag_line = QHBoxLayout()
        tag_line.addWidget(self.tag)
        tag_line.addStretch(1)
        column.addLayout(tag_line)
        self.title = Elided(title, "support-title")
        self.caption = Elided(line, "small")
        for item in (self.tag, self.title, self.caption):
            item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(self.title)
        column.addWidget(self.caption)
        column.addStretch()
        row.addLayout(column, 1)
        self.guide = None

    def show_guide(self, guide):
        """This PC's version of a guide (guides.Guide): what's left or Done ✓, in the order Help shows them."""
        self.guide = guide
        if self.picture.emblem != guide.emblem:
            self.picture.emblem = guide.emblem
            self.picture.update()
        self.tag.setText(guide.tag)
        self.title.set_text(guide.title)
        self.caption.set_text(guide.caption)
        self.picture.setAccessibleName(guide.title)
        self.setAccessibleName(f"Guide: {guide.title}" + (", done" if guide.done else ""))
        self.setAccessibleDescription(guide.caption)
        if self.property("done") != guide.done:
            self.setProperty("done", guide.done)
            self.tag.setProperty("done", guide.done)
            from ..components import repolish
            repolish(self.tag)


class AnswerRow(QWidget):
    """A common problem: its title and Take me there; a click on the row shows its sentence (and hides it), and
    the sentence is the tooltip too (21 Dec: less text on screen, never hover only)."""

    def __init__(self, title, line, go):
        super().__init__()
        from ..components import SettingRow
        self.row = SettingRow(title, line, go)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.row)
        self.title, self.detail = self.row.title, self.row.detail
        self.detail.hide()
        self.setToolTip(line)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{title}. {line}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            open_section(self.detail, self.detail.isHidden())
            event.accept()
            return
        super().mousePressEvent(event)


class Elided(QLabel):
    """One line of words that never wraps: when there's no room it ends in "…" and the whole text is the
    tooltip."""

    def __init__(self, text, role):
        super().__init__()
        self.full = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", role)
        self.setAccessibleName(text)
        from PySide6.QtWidgets import QSizePolicy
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


class SourceChip(QFrame):
    """Where an answer came from, at its top: a book for a ready help-page answer (no AI), a sparkle for an AI
    one, which can be wrong (build18, the owner: like the website)."""

    def __init__(self, source):
        super().__init__()
        self.setObjectName("pill")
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
        from PySide6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)


class AnswerCard(QWidget):
    """One question and its answer, with links, where it came from, and thumbs."""

    def __init__(self, answer, feedback, go=None):
        super().__init__()
        self.answer = answer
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
        if go is not None:   # the question is about a place in Connect: open it
            self.there = button(TAKE_ME_THERE, go, "secondary")
            self.there.setAccessibleName(f"{TAKE_ME_THERE}: the place this answer is about")
            there_row = QHBoxLayout()
            there_row.addWidget(self.there)
            there_row.addStretch()
            layout.addLayout(there_row)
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


class NoticeCard(QWidget):
    """A friendly card for a question that didn't get an answer."""

    def __init__(self, question, error, relink):
        super().__init__()
        self.error = error
        frame, layout = card(kind="notice", spacing=8, margins=(18, 14, 18, 14))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        if question:
            layout.addWidget(label(question, "caption", wrap=True))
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
        self.dark = False             # the assistant isn't live yet: "coming soon", help pages stay
        self.shown_ask = None         # the (answer, error) pair already on screen
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.heading, self.subtitle, _ = header(layout, TITLE, SUBTITLE, eyebrow="Help")

        # Search ----------------------------------------------------------------------------
        self.search = line_edit(SEARCH_HINT)
        self.search.setMaxLength(QUERY_MAX)
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("Search", "secondary", 16), self.search.ActionPosition.LeadingPosition)
        self.search.setAccessibleName("Search help")
        self.search.textChanged.connect(self.typed)
        self.search.returnPressed.connect(self.submit)
        self.search_row = QHBoxLayout()
        self.search_row.setSpacing(10)
        self.search_row.addWidget(self.search, 1)
        self.ask_top = button(ASK_TOP, self.submit, "primary", "send")
        self.ask_top.setAccessibleName("Ask Sharever Help")
        self.ask_top.setToolTip(ASK_TIP)
        self.search_row.addWidget(self.ask_top, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(self.search_row)
        # Under the field once there's a question in it: the app and world info goes along only when ticked
        # (off by default), for the first question and its follow-ups alike.
        self.include = QCheckBox(INCLUDE)
        self.include.setChecked(False)
        self.include.setToolTip(INCLUDE_TIP)
        self.include.hide()
        layout.addWidget(self.include)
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
        # Help comes into Connect (build12, the owner): no "Browse help on sharever.app" link out.

        # Popular topics: Connect's own places as cards, two or three a line (Mossort step 4).
        self.topics_title = label("Popular topics", "card-title")
        layout.addWidget(self.topics_title)
        self.topics = CardGrid(spacing=16, wide=900)   # three a line from a normal window up (round 2)
        for title, caption, page_index, glyph in TOPICS:
            answer = TOPIC_ANSWERS.get(title, title)
            self.topics.add(TopicCard(title, caption, lambda a=answer, p=page_index: take_me_there(self.ctx, a, p),
                                      glyph))
        layout.addWidget(self.topics)

        # Guides: three picture cards, each opens the setup guide at its step.
        self.guides_title = label("Guides", "card-title")
        layout.addWidget(self.guides_title)
        # Three guides, three a line.
        self.guides = CardGrid(spacing=16, wide=900)
        self.guide_cards = []
        for emblem, title, line, step in GUIDES:
            guide = GuideCard(emblem, title, line, None)
            guide.run = lambda card=guide: self.walk_guide(card.guide)
            self.guide_cards.append(guide)
            self.guides.add(guide)
        self.refresh_guides()
        from PySide6.QtWidgets import QSizePolicy
        for grid in (self.topics, self.guides):   # fixed-height cards: the grid never grows past them
            grid.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.guides)

        # Answers: three folding groups, each a one-line summary; a row opens its place in Connect.
        from ..components import FoldCard, SettingRow
        self.answers_title = label("Common problems", "card-title")
        layout.addWidget(self.answers_title)
        by_title = {title: (line, place) for _, title, line, place in IN_APP}
        self.answer_groups = []
        answers = QVBoxLayout()
        answers.setSpacing(12)
        self.answers_box = answers
        for glyph, title, summary, titles in ANSWER_GROUPS:
            rows = []
            for answer in titles:
                line, place = by_title[answer]
                go = button(TAKE_ME_THERE, lambda _=False, a=answer, p=place: take_me_there(self.ctx, a, p),
                            "secondary")
                go.setAccessibleName(f"{TAKE_ME_THERE}: {answer}, on {PLACE_NAMES.get(place, 'its page')}")
                rows.append(AnswerRow(answer, line, go))
            group = FoldCard(glyph, title, f"{summary} · {len(titles)} answers", rows=rows)
            self.answer_groups.append(group)
            answers.addWidget(group)
        layout.addLayout(answers)

        # Still stuck: Discord, a report, or Sharever Help.
        from .support import discord_button
        self.stuck, stuck_layout = card(spacing=14, margins=(20, 18, 20, 18))
        stuck_row = QHBoxLayout()
        stuck_row.setSpacing(18)
        stuck_row.addWidget(IconTile("chat", 52), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(label(STUCK_TITLE, "support-title"))
        # 21 Dec, less text: the three buttons say it (Discord shows the name to message).
        stuck_row.addLayout(words, 1)
        # The buttons sit on the right; in a narrow window they move under the words.
        self.stuck_actions = QWidget()
        actions_row = QHBoxLayout(self.stuck_actions)
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(10)
        from .welcome import DISCORD
        self.discord = discord_button(self.stuck_actions, words=DISCORD)
        actions_row.addWidget(self.discord)
        self.ask_open = button(ASK_OPEN, self.open_ask, "secondary", "Help")
        self.ask_open.setToolTip(ASK_TIP)
        actions_row.addWidget(self.ask_open)
        self.report = button("Report a problem", self.report_problem, "primary", "bug")
        actions_row.addWidget(self.report)
        actions_row.addStretch(0)
        stuck_row.addWidget(self.stuck_actions, 0, Qt.AlignmentFlag.AlignVCenter)
        stuck_layout.addLayout(stuck_row)
        # Not linked: one quiet line in the same card (yellow is only for real warnings).
        self.unlinked = QWidget()
        unlinked_row = QHBoxLayout(self.unlinked)
        unlinked_row.setContentsMargins(70, 0, 0, 0)   # under the words, past the 52 px tile
        unlinked_row.setSpacing(8)
        unlinked_row.addWidget(label(UNLINKED_LINE, "muted"))
        self.link = button("Sign in", self.open_link_step, "link")
        unlinked_row.addWidget(self.link)
        unlinked_row.addStretch(1)
        stuck_layout.addWidget(self.unlinked)
        self.stuck_row, self.stuck_layout = stuck_row, stuck_layout
        layout.addWidget(self.stuck)

        # Ask -------------------------------------------------------------------------------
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
        layout.addStretch()
        self.ask_closed = False
        self.arrange_sections(layout)

        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        self.refresh()

    # Search ------------------------------------------------------------------------------------
    def typed(self, *_):
        self.debounce.start()
        self.show_include()

    def show_include(self):
        wanted = (self.linked and not self.dark and len(self.search.text().strip()) >= QUERY_MIN) or self.include.isChecked()
        if wanted != self.include.isVisibleTo(self):
            self.include.setVisible(wanted)

    def run_search(self):
        self.debounce.stop()
        query = self.search.text().strip()
        if len(query) < QUERY_MIN:
            self.backend.query = ""
            self.show_results(None, hidden=True)
            return
        backend = self.backend
        if query == backend.query and backend.search_state in ("busy", "done", "failed"):
            # Enter on the words already searched (or still being searched): the list stays as it is. Asking
            # again first showed Connect's own rows alone, and the site's answers vanished (21 Dec, the owner).
            if backend.search_state != "busy":
                self.show_results(backend.results)
            return
        self.backend.search(query)
        # Connect's own places show at once, before (and without) the help site's answer: the search never
        # looks dead while the site is slow or away (the owner, 20 Dec).
        if self.backend.search_state == "busy" and in_app(query):
            self.show_results(None)

    def show_results(self, results, hidden=False):
        places = in_app(self.search.text()) if not hidden else []
        shown = None if hidden else (tuple((title, line) for title, line, _page in places),
                                     None if results is None else tuple((getattr(r, "title", ""), getattr(r, "snippet", ""))
                                                                        for r in results))
        if shown is not None and shown == getattr(self, "shown_results", None) and self.results_card.isVisible():
            return   # the same answers: the rows (and the one under the pointer) stay as they are
        self.shown_results = shown
        # Built with painting paused: the card shows once, every row laid out (no half-built frame under a
        # resting pointer while the answers change).
        self.results_card.setUpdatesEnabled(False)
        try:
            self.fill_results(results, hidden, places)
        finally:
            self.results_card.setUpdatesEnabled(True)

    def fill_results(self, results, hidden, places):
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
        rows = [PlaceRow(title, line, lambda checked=False, t=title, page=page: take_me_there(self.ctx, t, page))
                for title, line, page in places]
        rows += [ResultRow(result) for result in results or ()]
        for index, row in enumerate(rows):
            if index:
                self.results.addWidget(divider())
            self.result_rows.append(row)
            self.results.addWidget(row)
        if results is None and not rows and self.backend.search_state == "busy":
            self.results_card.hide()   # still asking the help site: nothing to say yet
            return
        self.empty.setVisible(not rows)   # nothing found, here or on the help site: say so, and offer to ask
        self.results_card.show()
        self.results.activate()

    # Ask ---------------------------------------------------------------------------------------
    STUCK_SIDE_BY_SIDE = 900   # the Still stuck card's buttons sit beside its words from this width up

    def room(self):
        parent = self.parentWidget()
        while parent is not None and not parent.isWindow():
            if parent.objectName() == "qt_scrollarea_viewport":
                return min(self.width(), parent.width())
            parent = parent.parentWidget()
        return self.width()

    def arrange(self):
        beside = self.room() >= self.STUCK_SIDE_BY_SIDE
        inside_row = self.stuck_row.indexOf(self.stuck_actions) >= 0
        if beside != inside_row:
            (self.stuck_layout if beside else self.stuck_row).removeWidget(self.stuck_actions)
            if beside:
                self.stuck_row.addWidget(self.stuck_actions, 0, Qt.AlignmentFlag.AlignVCenter)
            else:
                self.stuck_layout.insertWidget(1, self.stuck_actions, 0, Qt.AlignmentFlag.AlignLeft)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "guide_cards", None):
            self.refresh_guides()
        parent = self.parentWidget()
        while parent is not None and not parent.isWindow():
            if parent.objectName() == "qt_scrollarea_viewport":
                if getattr(self, "_watched", None) is not parent:
                    parent.installEventFilter(self)
                    self._watched = parent
                break
            parent = parent.parentWidget()
        self.arrange()

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Type.Resize and watched.objectName() == "qt_scrollarea_viewport":
            self.arrange()
        return super().eventFilter(watched, event)

    def refresh_guides(self):
        """Each guide card says what's left on this PC; the most useful first, done ones last."""
        from .guides import guides
        try:
            found = guides(self.ctx, getattr(self.ctx, "ui", None))
        except Exception:   # noqa: BLE001 - a guide that can't read its state keeps its plain words
            return
        for card, guide in zip(self.guide_cards, found):
            card.show_guide(guide)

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

    def report_problem(self):
        window = getattr(self.ctx, "window", None) or self.window()
        if hasattr(window, "report_problem"):
            window.report_problem()

    @property
    def linked(self):
        device = self.ctx.device
        if device is not None and device.connection.state is not ConnectionState.CONNECTED:
            return False
        return self.backend.can_ask

    def arrange_sections(self, layout):
        """build13 plan: search and Ask first, then the guides, then common problems, then the popular topics and
        Still stuck. Built in any order above; laid out in this one. The search right under the title (21 Dec)."""
        order = [self.search_row, self.include, self.results_card, self.asking, self.coming_soon, self.conversation, self.ask_box,
                 self.guides_title, self.guides, self.answers_title, self.answers_box, self.topics_title,
                 self.topics, self.stuck]
        # A layout taken out loses its parent: it goes back with insertLayout (insertItem would leave its
        # widgets unparented and never laid out).
        for index, part in enumerate(order, 1):   # 0 is the header
            for at in range(layout.count()):
                item = layout.itemAt(at)
                if (item.widget() or item.layout()) is part:
                    if at != index:
                        if isinstance(part, QWidget):
                            # removeWidget deletes its old layout item at once. A taken item lived on as the
                            # widget's size-cache owner, so the new one never heard of a change: the search
                            # results kept their first height and the rows showed empty (build18, the owner).
                            layout.removeWidget(part)
                            layout.insertWidget(index, part)
                        else:
                            layout.takeAt(at)
                            layout.insertLayout(index, part)
                    break

    def close_ask(self):
        """Back or Esc: leave the question at any step. Nothing is sent or filed; a question on its way stops."""
        if not self.ask_box.isVisibleTo(self):
            return False
        if self.backend.ask_state == "busy":
            self.backend.cancel()
        self.ask_closed = True
        open_section(self.ask_box, False)
        self.refresh()
        return True

    def back_one(self):
        """The mouse's back button: out of the question form first."""
        return self.close_ask()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.close_ask():
            return
        super().keyPressEvent(event)

    def open_ask(self):
        """Still stuck's Ask a question: the one field at the top. With words in it, they're asked; else it's
        brought into view to type in. After an answer, the follow-up box opens instead."""
        if self.cards and self.linked and not self.dark:
            self.ask_closed = False
            open_section(self.ask_box, True, then=self.reveal_ask)
            self.refresh()
            return
        if self.search.text().strip():
            self.submit()
            return
        self.reveal(self.search)
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)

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
        return info

    def ask(self):
        text = self.question.toPlainText().strip()
        if not text or len(text) > QUESTION_MAX or not self.linked or self.dark:
            return
        context = help_api.build_context(self.info(), True) if self.include.isChecked() else None
        self.backend.ask(text, context, self.conversation_id)

    def start_over(self):
        self.conversation_id = None
        self.question.clear()
        self.ask_closed = True
        open_section(self.ask_box, False)
        self.search.selectAll()
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)
        self.refresh()

    def update_from_backend(self):
        backend = self.backend
        if backend.search_state in ("done", "failed") and backend.query == self.search.text().strip():
            self.show_results(backend.results)
        shown = (backend.answer, backend.error)
        if backend.ask_state in ("done", "failed") and shown != self.shown_ask:
            self.shown_ask = shown
            if backend.answer is not None:
                self.add_answer(backend.answer)
            elif backend.error is not None:
                self.add_error(backend.question, backend.error)
        self.refresh()

    def add_answer(self, answer):
        self.conversation_id = answer.conversation_id or self.conversation_id
        places = in_app(answer.question or "", limit=1)
        go = None
        if places:
            title, _, page = places[0]
            go = lambda checked=False, t=title, p=page: take_me_there(self.ctx, t, p)
        answer_card = AnswerCard(answer, self.backend.feedback, go)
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
        notice = NoticeCard(question, error, self.open_link_step)
        self.cards.append(notice)
        self.conversation.addWidget(notice)
        self.reveal_later(notice)

    def prefill(self, query="", code=None, origin="help"):
        """Open with a problem already typed in: the search runs at once, the code goes in the context."""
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
        open_ = self.ask_box.isVisibleTo(self) or bool(self.cards)
        self.coming_soon.setVisible(self.dark)
        self.ask_open.setVisible(not self.dark and not open_)
        self.ask_top.setVisible(not self.dark)
        self.ask_top.setEnabled(linked and not busy)
        self.ask_top.setToolTip(ASK_TIP if linked else UNLINKED_LINE)
        self.ask_open.setEnabled(linked)
        self.ask_open.setToolTip("" if linked else UNLINKED_LINE)
        self.unlinked.setVisible(not linked and not self.dark)
        # The follow-up box only once there's an answer to follow up on (one field for a first question).
        if self.dark or not linked or not self.cards:
            open_section(self.ask_box, False, animate=False)
        elif not self.ask_closed:
            open_section(self.ask_box, True, animate=False)
        follow_up = self.conversation_id is not None
        self.ask_title.setText(FOLLOW_UP if self.cards else ASK_TITLE)
        self.restart.setVisible(follow_up and not busy)
        in_box = self.ask_box.isVisibleTo(self)
        self.asking.setVisible(busy and not in_box)
        self.thinking_box.setVisible(busy)
        self.cancel.setVisible(busy)
        self.question.setReadOnly(busy)
        self.include.setEnabled(not busy)
        self.show_include()
        self.update_ask()
