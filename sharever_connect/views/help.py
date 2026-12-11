"""Help: quick answers from the help pages first, then Sharever Help for whatever's left.

The page talks only to a help_api.HelpBackend. Answers are plain text: paragraphs and "- " bullets
become labels, links become buttons (sharever.app and discord.gg only). World info is sent only when
the player ticks the box, and only what help_api.build_context allows.
"""

import re

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QPropertyAnimation, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget

from ..components import Activity, button, card, divider, icon, label, line_edit, reduces_motion, reveal as open_section, show_if
from ..device_protocol import AGENT_VERSION
from ..device_session import ConnectionState
from ..pages import header, page
from . import help_api
from .common import HOME, HOSTING, SETTINGS, WORLDS, DIAGNOSTICS, SUPPORT
from .help_api import BROWSE_URL, COMING_SOON, QUERY_MAX, QUERY_MIN, QUESTION_MAX, allowed_link, text_blocks

TITLE = "Help"
SUBTITLE = "Quick answers first. Ask if you’re stuck."
SEARCH_HINT = "Search Connect and help, like “friends can’t join” (Ctrl+K)"
NO_MATCHES = "No matches. Try other words, or ask below."
BROWSE = "Browse help on sharever.app"
ASK_OPEN = "Still stuck? Ask Sharever Help"
ASK_TITLE = "Ask Sharever Help"
FOLLOW_UP = "Ask a follow-up"
ASK_HINT = "What’s going on? The more you say, the better the answer."
INCLUDE = "Include my app and world info (no passwords, files, names or addresses)"
INCLUDE_TIP = ("Off by default. When on, your question also includes the app version, hosting state, map, mod "
               "IDs, safe world settings and recent Connect events, so the answer fits your setup. Passwords, file "
               "paths, names and addresses are removed first.")
THINKING = "Thinking…"
UNLINKED = "Link this PC to ask Sharever Help."
HELPFUL = "Was this helpful?"
THANKS = "Thanks for telling me."
DEBOUNCE_MS = 300
REVEAL_MARGIN = 24   # space kept around a card scrolled into view
SCROLL_MS = 150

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
     "Worlds → More → Backups: put an earlier save back.", WORLDS),
    (("friend", "friends", "add", "handle", "invite", "join", "cant join", "can’t join"), "Friends and invites",
     "Worlds shows friends’ worlds with Join. Add friends and invite them on sharever.app.", WORLDS),
    (("offline", "invisible", "appear offline", "hide"), "Appear offline",
     "Click your name at the bottom of the sidebar and choose Appear offline.", HOME),
    (("opt out", "dont host", "don’t host", "hosting off", "my pcs"), "Don’t host on my PCs",
     "Settings: keep crew worlds from starting on your PCs.", SETTINGS),
    (("hosting", "server", "files", "download", "install", "ark", "prepare", "ready"), "Get this PC ready to host",
     "Home → Get this PC ready: download the ARK server files and check this PC.", HOSTING),
    (("slow", "lag", "error", "problem", "crash", "log", "logs", "diagnostics"), "Find out what’s wrong",
     "Help & more → Diagnostics: check this PC for problems and get logs to share with support.", DIAGNOSTICS),
    (("support", "donate", "help us", "fund"), "Support Sharever",
     "Sharever is free. Support keeps it running.", SUPPORT),
)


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
    """A place in Connect that answers the search: Go opens it."""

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
        self.open = button("Go", go, "secondary")
        self.open.setAccessibleName(f"Go to {title}")
        self.open.setToolTip("Opens it in Connect")
        layout.addWidget(self.open, 0, Qt.AlignmentFlag.AlignVCenter)


class AnswerCard(QWidget):
    """One question and its answer, with links, where it came from, and thumbs."""

    def __init__(self, answer, feedback):
        super().__init__()
        self.answer = answer
        self.feedback = feedback
        frame, layout = card(spacing=8, margins=(20, 16, 20, 16))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.question = label(answer.question, "caption", wrap=True)
        layout.addWidget(self.question)
        self.blocks = []
        for kind, text in text_blocks(answer.text):
            line = label(f"•  {text}" if kind == "li" else text, "body", wrap=True)
            if kind == "li":
                line.setContentsMargins(8, 0, 0, 0)
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.blocks.append(line)
            layout.addWidget(line)
        self.links = []
        if answer.links:
            row = QHBoxLayout()
            row.setSpacing(8)
            for title, url in answer.links:
                link = button(title, lambda checked=False, u=url: open_link(u), "secondary", "External")
                link.setToolTip(url)
                self.links.append(link)
                row.addWidget(link)
            row.addStretch()
            layout.addLayout(row)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.source = label(answer.source_line, "small")
        foot.addWidget(self.source)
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
        self.relink = button("Link this PC again", relink, "secondary", "Link")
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
        header(layout, TITLE, SUBTITLE)

        # Search ----------------------------------------------------------------------------
        self.search = line_edit(SEARCH_HINT)
        self.search.setMaxLength(QUERY_MAX)
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("Search", "secondary", 16), self.search.ActionPosition.LeadingPosition)
        self.search.setAccessibleName("Search help")
        self.search.textChanged.connect(self.typed)
        self.search.returnPressed.connect(self.run_search)
        layout.addWidget(self.search)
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
        self.browse = button(BROWSE, lambda: open_link(BROWSE_URL), "link", "External")
        self.browse.setToolTip("Opens sharever.app/help in your browser")
        self.browse.hide()
        layout.addWidget(self.browse, 0, Qt.AlignmentFlag.AlignLeft)

        # Ask -------------------------------------------------------------------------------
        self.ask_open = button(ASK_OPEN, self.open_ask, "secondary", "Help")
        layout.addWidget(self.ask_open, 0, Qt.AlignmentFlag.AlignLeft)
        self.unlinked, unlinked_layout = card(kind="notice", spacing=8, margins=(18, 12, 18, 12))
        unlinked_layout.addWidget(label(UNLINKED, "body", wrap=True))
        self.link = button("Link this PC", self.open_link_step, "secondary", "Link")
        unlinked_layout.addWidget(self.link, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.unlinked)
        self.coming_soon = label(COMING_SOON, "muted", wrap=True)
        layout.addWidget(self.coming_soon)

        self.conversation = QVBoxLayout()
        self.conversation.setSpacing(12)
        layout.addLayout(self.conversation)
        self.cards = []

        self.ask_box, ask_layout = card(spacing=10, margins=(20, 16, 20, 16))
        self.ask_title = label(ASK_TITLE, "section")
        ask_layout.addWidget(self.ask_title)
        self.question = QPlainTextEdit()
        self.question.setPlaceholderText(ASK_HINT)
        self.question.setTabChangesFocus(True)
        self.question.setFixedHeight(104)
        self.question.setAccessibleName("Your question")
        self.question.textChanged.connect(self.update_ask)
        ask_layout.addWidget(self.question)
        meta = QHBoxLayout()
        self.include = QCheckBox(INCLUDE)
        self.include.setChecked(False)
        self.include.setToolTip(INCLUDE_TIP)
        meta.addWidget(self.include, 1)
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
        ask_layout.addLayout(actions)
        self.ask_box.hide()
        layout.addWidget(self.ask_box)
        layout.addStretch()

        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        self.refresh()

    # Search ------------------------------------------------------------------------------------
    def typed(self, *_):
        self.debounce.start()

    def run_search(self):
        self.debounce.stop()
        query = self.search.text().strip()
        if len(query) < QUERY_MIN:
            self.backend.query = ""
            self.show_results(None, hidden=True)
            return
        self.backend.search(query)

    def show_results(self, results, hidden=False):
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
            self.browse.hide()
            return
        places = in_app(self.search.text())
        rows = [PlaceRow(title, line, lambda checked=False, page=page: self.ctx.open_view(page))
                for title, line, page in places]
        rows += [ResultRow(result) for result in results or ()]
        for index, row in enumerate(rows):
            if index:
                self.results.addWidget(divider())
            self.result_rows.append(row)
            self.results.addWidget(row)
        if results is None and not rows:  # search unavailable: the help site still works
            self.results_card.hide()
            self.browse.show()
            return
        self.empty.setVisible(not rows)
        self.results_card.show()
        self.browse.setVisible(not results)

    # Ask ---------------------------------------------------------------------------------------
    @property
    def linked(self):
        device = self.ctx.device
        if device is not None and device.connection.state is not ConnectionState.CONNECTED:
            return False
        return self.backend.can_ask

    def open_ask(self):
        if not self.question.toPlainText().strip():
            self.question.setPlainText(self.search.text().strip())
        # The form opens below the fold: once it has finished opening and the layout has settled,
        # bring it into view and type there.
        open_section(self.ask_box, True, then=self.reveal_ask)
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
            animation = QPropertyAnimation(bar, b"value", self)
            animation.setDuration(SCROLL_MS)
            animation.setStartValue(start)
            animation.setEndValue(end)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.finished.connect(lambda: setattr(self, "scroll_animation", None))
            self.scroll_animation = animation
            animation.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        return True

    def reveal_later(self, widget):
        QTimer.singleShot(0, widget, lambda: self.reveal(widget))

    def open_link_step(self):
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
        answer_card = AnswerCard(answer, self.backend.feedback)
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
        self.ask_open.setEnabled(linked)
        self.ask_open.setToolTip("" if linked else UNLINKED)
        self.unlinked.setVisible(not linked and not self.dark)
        if self.dark or not linked:
            open_section(self.ask_box, False, animate=False)
        elif self.cards:
            open_section(self.ask_box, True, animate=False)
        follow_up = self.conversation_id is not None
        self.ask_title.setText(FOLLOW_UP if follow_up else ASK_TITLE)
        self.restart.setVisible(follow_up and not busy)
        self.thinking_box.setVisible(busy)
        self.cancel.setVisible(busy)
        self.question.setReadOnly(busy)
        self.include.setEnabled(not busy)
        self.update_ask()
