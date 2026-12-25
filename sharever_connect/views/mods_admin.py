"""Reported lists (0.5.0, board M13): the Sharever admin's review of shared and Community lists.

Only an admin account sees it (reports/role says "admin", server_features.admin), and only once sharever.app
answers the moderation routes (mods_api.ADMIN_ROUTES: admin-reported, admin-action, admin-block, admin-ignore; a
403 or 404 keeps it out of sight for the session). It opens from the account menu's Reported lists row, which carries
the count of lists waiting for a decision.

Each list is shown with its state (hidden and why, or visible with N reports), who made it, what the owner said when
asking for a review, and every pending report (reason, the reporter's words, the reporter, whether it counts).
Restore puts a hidden list back; Keep hidden leaves it out; Hide (with a reason: reports, rules or spam) takes a
visible one out; Block publishing (asked first, with a reason) keeps its owner from publishing, offered only when the
server names the owner's account. Ignore this reporter stops one reporter's reports from counting. Every call goes
off the UI thread; nothing logs a name, reason or note.
"""

import logging
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLineEdit, QScrollArea,
                               QVBoxLayout, QWidget)

from .. import list_pictures
from ..background import read_later
from ..components import Dialog, OneLine, Pill, button, confirm, divider, label, set_shown
from ..plain_buttons import QRadioButton
from ..theme import TabStrip
from ..mods_api import HIDE_REASONS, ModsApi, ModsError
from ..mods_moderation import short_date, split_reason
from .mods_community import KIND_ICONS, KIND_WORDS, error_text, plural
from .mods_art import RedTile
from .mods_parts import ModTile, fill_pictures

log = logging.getLogger("sharever.mods_admin")

ONLY_YOU = "Only your account sees this."
EMPTY = "No reported lists. Nothing waits for a decision."
EMPTY_DECIDED = "Nothing decided yet. Lists that were decided and are still hidden show here."
TABS = (("open", "Open"), ("decided", "Decided"))
SCROLL_MIN = 160     # the cards' area never shrinks below this; the dialog never grows past the screen
HIDDEN_WORDS = {"reports": "Hidden after reports", "rules": "Hidden · against the rules", "spam": "Hidden as spam",
                "blocked": "Hidden · owner blocked"}
HIDE_WORDS = {"reports": ("The reports are right", "Players reported it for a good reason."),
              "rules": ("Against the rules", "What it says or contains isn’t allowed in Community."),
              "spam": ("Spam or advertising", "It is there to advertise, or it repeats other lists.")}
DONE = {"restore": "Back in Community", "keep_hidden": "Kept hidden", "hide": "Hidden from Community",
        "block": "Publishing blocked",
        "remove_picture": "Picture removed"}
BLOCK_MAX = 300
CHECK_EVERY_S = 60


def api_for(ctx):
    client = getattr(getattr(ctx, "social", None), "client", None)
    post = getattr(client, "mods_post", None)
    return ModsApi(post) if callable(post) else None


def is_admin(ctx):
    return getattr(getattr(getattr(ctx, "social", None), "features", None), "admin", False) is True


class Gate(QObject):
    """Per window: whether the moderation routes answer (None not asked, True, False) and the waiting count.

    The account menu's "Reported lists" badge reads ``badge`` (the waiting count for an admin once the routes
    answer, else 0) and listens to ``changed(badge)``; ``refresh_count(window)`` asks sharever.app again (at most
    once a minute unless forced)."""

    changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.live, self.open, self.asked_at = None, 0, None

    @property
    def badge(self):
        return self.open if self.live is True else 0

    def set(self, live=None, open_count=None):
        before = self.badge
        if live is not None:
            self.live = live
        if open_count is not None:
            self.open = open_count
        if self.badge != before:
            self.changed.emit(self.badge)


def gate_of(window):
    gate = getattr(window, "_reported_gate", None)
    if gate is None:
        gate = window._reported_gate = Gate()
    return gate


def show_row(action, gate):
    if action is None:
        return
    action.setVisible(gate.live is True)
    right = str(gate.open) if gate.open else ""
    if action.property("rightText") != right:
        action.setProperty("rightText", right)
        action.setToolTip(f"Reported lists: {gate.open} waiting" if gate.open else "Reported lists")   # redraws the row


def update_menu_row(window, action, *, force=False):
    """The account menu's Reported lists row: hidden unless an admin and the routes answer; the waiting count on
    its right. Asks sharever.app at most once a minute, off the UI thread."""
    ctx = window.ctx
    gate = gate_of(window)
    api = api_for(ctx)
    if not is_admin(ctx) or api is None or gate.live is False:
        if action is not None:
            action.setVisible(False)
        if not is_admin(ctx):
            gate.set(open_count=0)   # a player's badge is always empty
        return False
    show_row(action, gate)
    if not force and gate.asked_at is not None and time.monotonic() - gate.asked_at < CHECK_EVERY_S:
        return False
    gate.asked_at = time.monotonic()

    def work():
        try:
            return api.admin_reported(), None
        except ModsError as error:
            return None, error

    def done(answer):
        page, error = answer
        if error is None:
            gate.set(True, page.open)
        elif error.status in (403, 404):
            gate.set(False)   # not there yet, or not an admin after all: kept for this session
        else:
            log.info("modlists/admin-reported failed: %s", error.code)
        show_row(action, gate)

    read_later(window, "reported lists count", work, done)
    return True


def refresh_count(window, *, force=False):
    """Read the waiting count for the account menu's badge (``gate_of(window).badge`` and ``.changed``), without a
    menu row: the same once-a-minute read as the row's."""
    return update_menu_row(window, None, force=force)


def open_reported(window):
    api = api_for(window.ctx)
    if api is None or not is_admin(window.ctx):
        return None
    toasts = getattr(window, "toasts", None)

    def toast(title, body=""):
        if toasts is not None:
            toasts.show(title, body, "info")

    from .. import mod_pictures
    dialog = ReportedLists(window, api, toast, pictures=mod_pictures.shared())
    dialog.exec()
    action = getattr(window, "reported_action", None)
    if action is not None:
        gate = gate_of(window)
        if dialog.open_count is not None:
            gate.set(open_count=dialog.open_count)
        show_row(action, gate)
    elif dialog.open_count is not None:
        gate_of(window).set(open_count=dialog.open_count)
    return dialog


def clear_scroll(scroll, holder=None):
    """A scroll area inside a dialog that shows the dialog's own colour behind its cards."""
    holder = holder or QWidget()
    holder.setObjectName("clearScroll")
    holder.setStyleSheet("QWidget#clearScroll { background: transparent; }")
    scroll.viewport().setStyleSheet("QWidget#qt_scrollarea_viewport { background: transparent; }")
    scroll.setWidget(holder)
    return holder


def hidden(case):
    return case.list.hidden is not None


def case_line(case):
    """"Mod list by Lilla · 6 mods · published 14 Dec · owner asked for review: “…”"."""
    item = case.list
    parts = [f"{KIND_WORDS.get(item.kind, 'List')} by {item.owner}" if item.owner else KIND_WORDS.get(item.kind, "List")]
    if item.kind != "settings" or item.mod_count:
        parts.append(plural(item.mod_count, "mod"))
    when = short_date(item.published_at)
    if when:
        parts.append(f"published {when}")
    if item.hidden is not None and item.hidden.review_asked:
        parts.append(f"owner asked for review: “{case.review_note}”" if case.review_note else "owner asked for review")
    return " · ".join(parts)


def case_state(case):
    """(pill words, tone): hidden and why, or visible with N reports."""
    if hidden(case):
        return HIDDEN_WORDS.get(case.list.hidden.reason, "Hidden"), "warning"
    if case.owner_blocked:
        return "Publishing blocked", "error"
    return f"Visible · {plural(len(case.reports), 'report')}", "neutral"


def account_age(created, now=None):
    """"account 12 days old" from when the reporter's account was made (ISO), "" when not sent or unreadable."""
    from datetime import datetime, timezone
    try:
        made = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return ""
    if made.tzinfo is None:
        made = made.replace(tzinfo=timezone.utc)
    days = max(0, ((now or datetime.now(timezone.utc)) - made).days)
    return f"account {plural(days, 'day')} old"


def reporter_line(report, now=None):
    """"kata_92 · account 34 days old" (the age only when sharever.app sends it). The reporter's account id is
    never shown."""
    parts = [report.reporter or "A player"]
    age = account_age(getattr(report, "reporter_created_at", None), now)
    if age:
        parts.append(age)
    if not (report.counted or report.ignored):
        parts.append("doesn’t count yet" if age else "doesn’t count yet (new account)")
    return " · ".join(parts)


class ReportRow(QWidget):
    """One report: its reason and words, the reporter, and Ignore this reporter."""

    def __init__(self, report, dialog):
        super().__init__()
        self.report = report
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 8, 0, 8)
        row.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        title, own = split_reason(report.reason)
        title = title or "Report"
        self.reason = label(f"{title} · “{own}”" if own else title, "row-title", wrap=True)
        self.who = OneLine(reporter_line(report), "small")
        words.addWidget(self.reason)
        words.addWidget(self.who)
        row.addLayout(words, 1)
        self.ignore = None
        if report.ignored:
            row.addWidget(Pill("Ignored", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
        elif report.reporter_id:
            self.ignore = button("Ignore this reporter", lambda: dialog.ignore(report), "secondary")
            self.ignore.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.ignore.setAccessibleName(f"Ignore this reporter: {report.reporter or 'a player'}")
            row.addWidget(self.ignore, 0, Qt.AlignmentFlag.AlignVCenter)


class CaseCard(QFrame):
    """One reported list (board M13): tile, name and state, the line about it, the decisions, then its reports."""

    def __init__(self, case, dialog):
        super().__init__()
        self.case = case
        item = case.list
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(14)
        self.picture = RedTile(KIND_ICONS.get(item.kind, "Puzzle"), 104 if item.picture else 44)   # large enough to judge
        list_pictures.shared().want(self.picture, dialog.api, item)
        top.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.name = OneLine(item.name, "row-title")
        head.addWidget(self.name)
        state, tone = case_state(case)
        self.state = Pill(state, tone)
        head.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch()
        words.addLayout(head)
        self.line = label(case_line(case), "small", wrap=True)
        words.addWidget(self.line)
        top.addLayout(words, 1)
        column.addLayout(top)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addSpacing(self.picture.width() + 14)
        self.buttons = {}
        self.add(actions, "Open the list" if item.kind == "mods" else "Open the profile",
                 lambda: dialog.open_list(case), "secondary", None)
        if hidden(case):
            if not case.owner_blocked:
                self.add(actions, "Restore", lambda: dialog.decide(case, "restore"), "primary", "Check")
            if case.waiting:
                self.add(actions, "Keep hidden", lambda: dialog.decide(case, "keep_hidden"), "secondary", None)
        else:
            self.add(actions, "Hide", lambda: dialog.decide(case, "hide"), "secondary", "Lock")
        if item.picture:
            self.add(actions, "Remove picture", lambda: dialog.remove_picture(case), "secondary", "trash")
        if case.owner_id and not case.owner_blocked:
            self.add(actions, "Block publishing", lambda: dialog.block(case), "ghost", None)
        actions.addStretch()
        column.addLayout(actions)
        self.rows = []
        for report in case.reports:
            column.addWidget(divider())
            row = ReportRow(report, dialog)
            self.rows.append(row)
            column.addWidget(row)
        busy = item.id in dialog.busy
        for control in self.buttons.values():
            control.setEnabled(not busy)
        self.setAccessibleName(f"{item.name}, {state}. {case_line(case)}")

    def add(self, row, words, action, kind, glyph):
        control = button(words, lambda checked=False: action(), kind, glyph)
        control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        control.setAccessibleName(f"{words}: {self.case.list.name}")
        self.buttons[words] = control
        row.addWidget(control)


class HideDialog(Dialog):
    """Why a visible list leaves Community: one of the server's three reasons, picked before Hide works."""

    def __init__(self, parent, name):
        super().__init__(parent, f"Hide “{name}”?", "It leaves Community. Its owner, followers and worlds keep it.",
                         confirm="Hide", header_icon="Lock")
        self.choices = QButtonGroup(self)
        for key in HIDE_REASONS:
            title, detail = HIDE_WORDS[key]
            choice = QRadioButton(title)
            choice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            choice.setProperty("reason", key)
            choice.setAccessibleDescription(detail)
            self.choices.addButton(choice)
            self.body.addWidget(choice)
            self.body.addWidget(label(detail, "small", wrap=True))
        self.choices.buttonToggled.connect(lambda *_: self.confirm_button.setEnabled(self.reason() is not None))
        self.confirm_button.setEnabled(False)

    def reason(self):
        chosen = self.choices.checkedButton()
        return chosen.property("reason") if chosen is not None else None


class BlockDialog(Dialog):
    """Block publishing for a list's owner: asked first, with the reason the server keeps."""

    def __init__(self, parent, who):
        super().__init__(parent, f"Block publishing for {who}?",
                         "Their lists leave Community and they can’t publish again. The lists keep working for them, "
                         "their followers and their worlds.", confirm="Block publishing", destructive=True,
                         header_icon="Shield")
        self.body.addWidget(label("Reason (only admins see it)", "small"))
        self.words = QLineEdit()
        self.words.setMaxLength(BLOCK_MAX)
        self.words.setPlaceholderText("For example: keeps publishing spam lists")
        self.words.setAccessibleName("Reason for blocking")
        self.words.textChanged.connect(lambda text: self.confirm_button.setEnabled(bool(text.strip())))
        self.body.addWidget(self.words)
        self.confirm_button.setEnabled(False)


class ReportedLists(Dialog):
    """The admin's Reported lists: hidden ones first, then visible lists with reports."""

    WIDTH = 760
    MAX_WIDTH = 900

    def __init__(self, parent, api, toast, pictures=None):
        # Close sits in the footer, always in sight under the scrolling cards (board M13)
        super().__init__(parent, "Reported lists", confirm="Close", cancel=None, header_icon="Shield", why=ONLY_YOU)
        self.api, self.toast, self.pictures = api, toast, pictures
        self.page = None
        self.error = None
        self.busy = set()
        self.open_count = None
        self.tab = "open"
        self.tabs = TabStrip()
        for key, words in TABS:
            self.tabs.add(key, words, lambda k=key: self.show_tab(k))
        self.tabs.select("open", animate=False)
        self.body.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.count = label("", "eyebrow")
        self.body.addWidget(self.count)
        self.note = label("", "muted", wrap=True)
        self.body.addWidget(self.note)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(SCROLL_MIN)
        holder = clear_scroll(self.scroll)
        self.column = QVBoxLayout(holder)
        self.column.setContentsMargins(0, 0, 6, 0)
        self.column.setSpacing(12)
        self.column.addStretch()
        self.body.addWidget(self.scroll, 1)
        self.cards = []
        self.shown = None
        self.load()
        self.redraw()

    # Reading ---------------------------------------------------------------------------------------------------
    def load(self):
        api = self.api

        def work():
            try:
                return api.admin_reported(), None
            except ModsError as error:
                return None, error

        def done(answer):
            page, error = answer
            if error is None:
                self.page, self.error, self.open_count = page, None, page.open
            else:
                log.info("modlists/admin-reported failed: %s", error.code)
                self.error = error_text(error)
            self.redraw()

        read_later(self, "reported lists", work, done)

    def show_tab(self, key):
        self.tab = key
        self.tabs.select(key)
        self.redraw()

    def set_tab_text(self, key, text):
        tab = self.tabs.tabs[key]
        if tab.text() != text:
            from PySide6.QtGui import QFont, QFontMetricsF
            bold = QFont(tab.font())
            bold.setWeight(QFont.Weight.DemiBold)   # the chosen tab is 600: room for it
            tab.setText(text)
            tab.setMinimumWidth(round(QFontMetricsF(bold).horizontalAdvance(text)) + 2 * 14 + 2)
            self.tabs.follow()

    def redraw(self):
        count = self.open_count
        self.set_tab_text("open", f"Open · {count}" if count else "Open")
        self.count.setText(f"{count} waiting for a decision".upper() if count and self.tab == "open" else "")
        set_shown(self.count, bool(self.count.text()))
        page = self.page
        everything = page.cases if page is not None else ()
        # Open: reports waiting or a review asked. Decided: the rest the server still lists (kept hidden).
        cases = tuple(case for case in everything if case.waiting == (self.tab == "open"))
        empty = EMPTY if self.tab == "open" else EMPTY_DECIDED
        words = self.error or ("Loading…" if page is None else "" if cases else empty)
        self.note.setText(words)
        set_shown(self.note, bool(words))
        cases = tuple(sorted(cases, key=lambda case: (not case.waiting, not hidden(case), -case.report_count)))
        signature = (self.tab, cases, frozenset(self.busy))
        if signature == self.shown:
            return
        self.shown = signature
        for old in self.cards:
            self.column.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.cards = [CaseCard(case, self) for case in cases]
        for index, card_ in enumerate(self.cards):
            self.column.insertWidget(index, card_)
        if self.isVisible():
            self.fit()

    def fit(self):
        """As tall as the cards need, at most 90 % of the screen: past that the cards scroll and the header and
        Close stay in sight (board M13: the second card was cut off and Close was gone)."""
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        layout = self.layout()
        width = max(self.minimumWidth(), min(self.MAX_WIDTH, int(screen.width() * 0.9)))
        holder = self.scroll.widget()
        holder.layout().activate()
        content = holder.layout().totalHeightForWidth(width - 60) if holder.layout().hasHeightForWidth() \
            else holder.sizeHint().height()
        # Everything but the cards, at a height that is known: measured against the area's own hint, a second fit (a
        # tab, a decision) made the dialog twice the screen's height
        self.scroll.setFixedHeight(SCROLL_MIN)
        layout.activate()
        rest = layout.totalSizeHint().height() - SCROLL_MIN
        most = int(screen.height() * 0.9)
        scroll = min(max(SCROLL_MIN, content), max(SCROLL_MIN // 2, most - rest))
        self.scroll.setFixedHeight(scroll)
        layout.activate()   # else its old, taller minimum still holds and the dialog ends past the screen
        self.resize(width, min(rest + scroll, most))

    # Deciding --------------------------------------------------------------------------------------------------
    def act(self, key, list_id, call, then):
        if list_id in self.busy:
            return False
        self.busy.add(list_id)
        self.redraw()

        def work():
            try:
                return call(), None
            except ModsError as error:
                return None, error

        def done(answer):
            _result, error = answer
            self.busy.discard(list_id)
            if error is not None:
                log.info("A moderation step (%s) failed: %s", key, error.code)
                self.toast("Couldn’t do that", "Its owner can’t publish now, so it stays hidden."
                           if error.reason == "owner_blocked" else error_text(error))
                self.redraw()
                return
            then()
            self.load()

        read_later(self, f"moderate {key} {list_id}", work, done)
        return True

    def decide(self, case, action):
        item, reason = case.list, None
        if action == "hide":
            ask = HideDialog(self, item.name)
            if ask.exec() != Dialog.DialogCode.Accepted or ask.reason() is None:
                return False
            reason = ask.reason()
        return self.act(action, item.id, lambda: self.api.admin_action(item.id, action, reason),
                        lambda: self.toast(DONE[action], item.name))

    def remove_picture(self, case):
        """For good: its owner can't give this list another one."""
        if not confirm(self, f"Remove the picture of “{case.list.name}”?",
                       "The list stays. Its owner can’t choose another picture for it.", "Remove", destructive=True):
            return False
        return self.decide(case, "remove_picture")

    def block(self, case):
        item = case.list
        if not case.owner_id:
            return False
        ask = BlockDialog(self, item.owner or "this player")
        if ask.exec() != Dialog.DialogCode.Accepted or not ask.words.text().strip():
            return False
        reason = ask.words.text().strip()
        return self.act("block", item.id, lambda: self.api.admin_block(case.owner_id, True, reason),
                        lambda: self.toast(DONE["block"], item.owner or item.name))

    def ignore(self, report):
        case = next((case for case in (self.page.cases if self.page else ()) if report in case.reports), None)
        if case is None or not report.reporter_id:
            return False
        return self.act("ignore", case.list.id, lambda: self.api.admin_ignore(report.reporter_id, True),
                        lambda: self.toast("Reporter ignored", "Their reports no longer count."))

    def open_list(self, case):
        ListPreview(self, case, self.pictures).exec()


class ListPreview(Dialog):
    """What is in a reported list: its mods in order (Workshop ids too), and its description."""

    def __init__(self, parent, case, pictures=None):
        item = case.list
        super().__init__(parent, item.name, case_line(case), confirm="Close", cancel=None,
                         header_icon=KIND_ICONS.get(item.kind, "Puzzle"), close_x=True)
        mods = item.mods
        if not mods:
            self.body.addWidget(label("No mods in it." if item.kind == "settings" else "Its mods didn’t come with the "
                                      "case.", "muted", wrap=True))
        holder = QWidget()
        rows = QVBoxLayout(holder)
        rows.setContentsMargins(0, 0, 6, 0)
        rows.setSpacing(6)
        tiles = []
        for index, entry in enumerate(mods, 1):
            row = QHBoxLayout()
            row.setSpacing(10)
            number = label(f"{index}.", "small")
            number.setFixedWidth(28)
            row.addWidget(number)
            tile = ModTile(entry.id, 28)
            tiles.append(tile)
            row.addWidget(tile)
            row.addWidget(OneLine(entry.label or "Unnamed mod", "body"), 1)
            row.addWidget(label(entry.id, "mono"))
            rows.addLayout(row)
        rows.addStretch()
        if mods:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            clear_scroll(scroll, holder)
            scroll.setFixedHeight(min(360, 34 * len(mods) + 8))
            fill_pictures(self, pictures, tiles)
            self.body.addWidget(scroll)
