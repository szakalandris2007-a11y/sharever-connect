"""Friends (round 3, step one): your friends grouped by what they're doing, requests, crews and the players
you blocked; adding a friend by username; and a toast when a request comes in.

The data comes from friends_feed.FriendsFeed (sharever.app, read on a steady schedule). Every action reads
again afterwards. A call that fails says so calmly in words and never stops the page. Nothing here logs a
name, a username or an id."""

import logging
import time
import zlib

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
                               QVBoxLayout, QWidget, QWidgetAction)

from .. import ACCOUNT_PATH
from ..components import (Dialog, IconTile, OneLine, Reveal, RowHeader, Toggle, button, card, chevron_icon, dialog,
                          divider, icon, label, reduces_motion, set_shown, square_icon)
from ..friends_feed import (CAN_CANCEL_REQUEST, CAN_REPORT, GROUPS, NO_MATCH_HINT, SAVE_HERE, SEARCH_HINT,
                            error_text, group_of, grouped, no_match_text, nobody_text, online_count, search_query)
from ..pages import header, page
from ..popover import PopMenu
from ..theme import TabStrip, Tween
from ..painting import ends_painters

log = logging.getLogger("sharever.friends")

SUBTITLE = "Your friends, your crews and who's playing right now."
AVATAR_TONES = ("#8E2A35", "#5A3A78", "#2E5E66", "#6B5A28", "#3A4E7A", "#2F6A4A", "#7A3A5C", "#4E4A46")
DOT_MS = 200          # the presence dot's colour cross-fades
MOVE_MS = 240         # a card that changes group moves
MOVE_EVERY = 2.0      # ...at most once per 2 s per card
CANCEL_FADE_MS = 140  # a request you took back fades out
TABS = (("friends", "Friends"), ("requests", "Requests"), ("crews", "Crews"), ("blocked", "Blocked"))
BLOCKING = ("They can’t find you or send you a friend request.",
            "They can’t invite you to a crew or join your worlds.",
            "They are not told that you blocked them. You can unblock any time.")
HOST_TITLE = "Let my PCs host crew worlds"
HOST_LINE = "On by default. When off, your PCs never host a crew’s world. You can still play in them."
ENDS_SHARED = "It also ends the worlds you share."


def avatar_tone(user_id):
    """A colour for a person's initial, the same for them every time."""
    return AVATAR_TONES[zlib.crc32(str(user_id or "").encode("utf-8")) % len(AVATAR_TONES)]


def initial(person):
    words = (person.name or person.handle or "?").strip()
    return (words[:1] or "?").upper()


def tab_text(name, count):
    """ "Friends · 4", or only "Friends" when there are none."""
    return f"{name} · {count}" if count > 0 else name


def status_text(person):
    """The line under a friend's name: what they're doing, or just "Offline"."""
    presence = person.presence
    if presence is None or not presence.online:
        return "Offline"
    return presence.text()


def short_world(name, limit=18):
    name = name or "world"
    return name if len(name) <= limit else name[:limit - 1].rstrip() + "…"


def copy_text(text):
    QGuiApplication.clipboard().setText(text)


class Avatar(QWidget):
    """A round initial on the person's colour; a presence dot at the bottom right (green online, grey offline,
    none when unknown) whose colour cross-fades in 200 ms."""

    def __init__(self, person=None, size=48):
        super().__init__()
        self.size_ = size
        self.setFixedSize(size, size)
        self.letter, self.tone, self.online = "?", AVATAR_TONES[0], None
        self.dot = Tween(self, 0.0, DOT_MS)
        self.dot.changed.connect(self.update)
        if person is not None:
            self.set_person(person)

    def set_person(self, person, online=None):
        letter, tone = initial(person), avatar_tone(person.user_id)
        if online is None and person.presence is not None:
            online = person.presence.online
        if (letter, tone) != (self.letter, self.tone):
            self.letter, self.tone = letter, tone
            self.update()
        self.set_online(online)

    def set_online(self, online):
        if online == self.online:
            return
        first = self.online is None or online is None
        self.online = online
        self.dot.to(1.0 if online else 0.0, animate=not first and self.isVisible())
        self.update()

    @ends_painters
    def paintEvent(self, _event):
        from ..theme import mix
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = self.size_
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.tone))
        painter.drawEllipse(QRectF(0, 0, size, size))
        face = QFont(self.font())
        face.setPixelSize(round(size * 0.4))
        face.setWeight(QFont.Weight.Bold)
        painter.setFont(face)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, self.letter)
        if self.online is not None:
            radius = max(5.0, size * 0.135)
            centre_x, centre_y = size - radius * 0.9, size - radius * 0.9
            painter.setPen(QPen(QColor("#151214"), 2.5))
            painter.setBrush(mix("#6E6669", "#3DD68C", self.dot.value))
            painter.drawEllipse(QRectF(centre_x - radius, centre_y - radius, 2 * radius, 2 * radius))
        painter.end()


def more_button(name):
    more = button("", None, "ghost", "More")
    more.setAccessibleName(f"More for {name}")
    square_icon(more, 36, 32)
    return more


def more_menu(more, **options):
    """``more``'s "…" menu: a click on it opens the menu (or closes it). A PopMenu only places itself by its
    button; it never listened to its click, so every "…" on Friends did nothing (build11)."""
    menu = PopMenu(more, **options)
    more.clicked.connect(menu.toggle)
    more.menu_ = menu
    return menu


class FriendCard(QFrame):
    """One friend: avatar, name (and a Crew tag), what they're doing, Join when their world lets you in,
    and "…"."""

    HEIGHT = 78

    def __init__(self, view, person):
        super().__init__()
        self.view = view
        self.person = person
        self.setObjectName("card")
        self.setFixedHeight(self.HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 0, 14, 0)
        row.setSpacing(14)
        self.avatar = Avatar(person)
        row.addWidget(self.avatar)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.name = OneLine("", "person")
        top.addWidget(self.name, 0)
        self.crew = label("Crew", "crew-tag")
        top.addWidget(self.crew, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        words.addLayout(top)
        self.status = OneLine("", "person-line")
        words.addWidget(self.status)
        words.addStretch(1)
        row.addLayout(words, 1)
        self.join = button("Join", self.join_world, "primary", "Play")
        self.join.setProperty("scale", "small")
        row.addWidget(self.join)
        self.more = more_button(person.label)
        self.menu = more_menu(self.more)
        self.menu.list.setMinimumWidth(248)
        self.menu.aboutToShow.connect(self.fill_menu)
        row.addWidget(self.more)
        self.set_person(person)

    def set_person(self, person):
        self.person = person
        self.avatar.set_person(person)
        if self.name.text() != person.label:
            self.name.setText(person.label)
            self.name.setMinimumWidth(0)
        set_shown(self.crew, self.view.in_crew(person))
        status = status_text(person)
        if self.status.text() != status:
            self.status.setText(status)
        live = group_of(person) == "game"
        if self.status.property("live") != live:
            self.status.setProperty("live", live)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        presence = person.presence
        joinable = presence is not None and presence.online and presence.can_join and bool(presence.world_id)
        set_shown(self.join, joinable)
        if joinable:
            words = f"Join {short_world(presence.world_name)}"
            if self.join.text() != words:
                self.join.setText(words)
            self.join.setIcon(icon("Lock" if presence.password else "Play", "text", 16))
            self.join.setToolTip("ARK asks for the world’s password" if presence.password else "")
        self.setAccessibleName(f"{person.label}, {status}")

    def join_world(self):
        self.view.join(self.person)

    def fill_menu(self):
        old = [a for a in self.menu.actions() if isinstance(a, QWidgetAction)]
        self.menu.clear()
        self.view.fill_friend_menu(self.menu, self.person, self.more)
        self.menu._rebuild_if_needed()
        for action in old:
            action.deleteLater()


class PeopleBoard(QWidget):
    """The Friends tab's grouped cards, placed by hand in one or two columns so a card that changes group
    can move there (240 ms, at most once per 2 s per card)."""

    GAP = 12
    CAPTION = 20
    CAPTION_GAP = 12
    GROUP_GAP = 26
    TWO_COLUMNS = 720   # two cards side by side need room for a name, Join and "…"

    def __init__(self, view, now=time.monotonic):
        super().__init__()
        self.view = view
        self.now = now
        self.cards = {}       # user id -> FriendCard
        self.placed = {}      # user id -> the group it shows in
        self.moved_at = {}    # user id -> when it last changed group
        self.motions = {}     # user id -> (from QRect, to QRect, Tween)
        self.people = {}
        self.captions = {}
        for key, _words in GROUPS:
            caption = label("", "caps")
            caption.setParent(self)
            caption.hide()
            self.captions[key] = caption
        self.held = QTimer(self)
        self.held.setSingleShot(True)
        self.held.timeout.connect(lambda: self.set_people(self.people))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def set_people(self, people):
        """``people``: user id -> Person, in any order."""
        self.people = dict(people)
        now = self.now()
        wait = None
        for user_id in list(self.cards):
            if user_id not in self.people:
                self.motions.pop(user_id, None)
                card_ = self.cards.pop(user_id)
                card_.hide()
                card_.deleteLater()
                self.placed.pop(user_id, None)
        for user_id, person in self.people.items():
            wanted = group_of(person)
            shown = self.placed.get(user_id)
            if shown is not None and shown != wanted:
                since = now - self.moved_at.get(user_id, float("-inf"))
                if since < MOVE_EVERY:
                    wait = min(wait or MOVE_EVERY, MOVE_EVERY - since)
                    wanted = shown
                else:
                    self.moved_at[user_id] = now
            self.placed[user_id] = wanted
            card_ = self.cards.get(user_id)
            if card_ is None:
                card_ = self.cards[user_id] = FriendCard(self.view, person)
                card_.setParent(self)
            else:
                card_.set_person(person)
        if wait is not None:
            self.held.start(max(50, round(wait * 1000) + 20))
        self.arrange(animate=True)

    def order(self):
        groups = {key: [] for key, _ in GROUPS}
        for user_id, key in self.placed.items():
            groups[key].append(self.people[user_id])
        for members in groups.values():
            members.sort(key=lambda p: (p.label.casefold(), p.user_id))
        return groups

    def columns(self):
        return 2 if self.width() >= self.TWO_COLUMNS else 1

    def arrange(self, animate=False):
        width = max(1, self.width())
        columns = self.columns()
        column_w = (width - self.GAP * (columns - 1)) // columns
        y = 0
        targets = {}
        for key, words in GROUPS:
            members = self.order()[key]
            caption = self.captions[key]
            if not members:
                caption.hide()
                continue
            caption.setText(f"{words.upper()} · {len(members)}")
            caption.setGeometry(0, y, width, self.CAPTION)
            caption.show()
            y += self.CAPTION + self.CAPTION_GAP
            for index, person in enumerate(members):
                column, line = index % columns, index // columns
                targets[person.user_id] = QRect(column * (column_w + self.GAP),
                                                y + line * (FriendCard.HEIGHT + self.GAP), column_w, FriendCard.HEIGHT)
            lines = (len(members) + columns - 1) // columns
            y += lines * (FriendCard.HEIGHT + self.GAP) - self.GAP + self.GROUP_GAP
        height = max(0, y - self.GROUP_GAP)
        if self.height() != height or self.minimumHeight() != height:
            self.setFixedHeight(height)
        for user_id, target in targets.items():
            card_ = self.cards[user_id]
            start = card_.geometry()
            moving = (animate and card_.isVisible() and self.isVisible() and not reduces_motion()
                      and start.isValid() and start.width() > 1 and start.topLeft() != target.topLeft()
                      and start.size() == target.size())
            if moving:
                self.move_card(user_id, start, target)
            else:
                self.motions.pop(user_id, None)
                card_.setGeometry(target)
                card_.show()

    def move_card(self, user_id, start, end):
        motion = self.motions.get(user_id)
        if motion is not None:
            motion[2].stop()
        tween = Tween(self.cards[user_id], 0.0, MOVE_MS)
        self.motions[user_id] = (start, end, tween)

        def step(t, uid=user_id):
            entry = self.motions.get(uid)
            card_ = self.cards.get(uid)
            if entry is None or card_ is None:
                return
            a, b, _ = entry
            card_.setGeometry(round(a.x() + (b.x() - a.x()) * t), round(a.y() + (b.y() - a.y()) * t),
                              b.width(), b.height())

        def done(uid=user_id, mine=tween):
            entry = self.motions.get(uid)
            if entry is not None and entry[2] is mine:
                del self.motions[uid]

        tween.changed.connect(step)
        tween.finished.connect(done)
        tween.to(1.0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            for _start, _end, tween in self.motions.values():
                tween.stop()
            self.motions.clear()
            self.arrange(animate=False)


def person_row(person, line, online=None, size=40):
    """A plain row: avatar, name, a small line; returns (widget, the layout for buttons on the right)."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 6, 0, 6)
    layout.setSpacing(14)
    avatar = Avatar(size=size)
    avatar.set_person(person, online)
    if online is None:
        avatar.set_online(None)
    layout.addWidget(avatar)
    words = QVBoxLayout()
    words.setSpacing(2)
    name = OneLine(person.label, "person")
    words.addWidget(name)
    words.addWidget(OneLine(line, "person-line"))
    layout.addLayout(words, 1)
    row.name = name
    row.avatar = avatar
    return row, layout


def menu_caption(menu, text, icon_name=None, wrap=False):
    """A menu line that only says something: not clickable, no hover, no focus stop (36 px, the rows' left
    padding, a 14 px icon and 13 px text at white 60%)."""
    row = QWidget()
    row.setObjectName("menuCaption")
    row.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(12, 8 if wrap else 0, 16, 8 if wrap else 0)
    layout.setSpacing(10)
    if icon_name:
        mark = QLabel()
        mark.setFixedSize(16, 16)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(icon(icon_name, "#99FFFFFF", 14).pixmap(14, 14))
        layout.addWidget(mark)
    words = QLabel(text)
    words.setTextFormat(Qt.TextFormat.PlainText)   # world names are other people's words: never markup
    words.setProperty("role", "menu-caption")
    words.setWordWrap(wrap)
    layout.addWidget(words, 1)
    if wrap:
        row.setFixedWidth(240)
    else:
        row.setFixedHeight(36)
    row.setAccessibleName(text)
    row.text = text
    action = QWidgetAction(menu)
    action.setDefaultWidget(row)
    menu.addAction(action)
    return action


def shared_text(shared):
    """The friend menu's caption from FriendsFeed.shared_worlds: None hides it (lists not loaded, or none
    shared while some list couldn't be read: never "No shared world yet" on a guess)."""
    if shared is None:
        return None
    names, complete = shared
    if len(names) >= 2:
        return f"You share {len(names)} worlds"
    if len(names) == 1:
        return f"You share {names[0]}" if names[0] else "You share a world"
    return "No shared world yet" if complete else None


def with_handle(person, rest=""):
    """A row's second line: the username, then the rest ("Marci22 · Sent 5 minutes ago")."""
    return " · ".join(part for part in (person.handle, rest) if part)


def section_card(title):
    widget, layout = card(spacing=6, margins=(24, 20, 24, 18))
    caption = label(title, "caps")
    layout.addWidget(caption)
    widget.caption = caption
    return widget, layout


class ActionCard(QFrame):
    """A wide clickable card: a tile, a title and a line (Start a crew, Join with a code)."""

    clicked = Signal()

    def __init__(self, glyph, title, line):
        super().__init__()
        self.setObjectName("card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 20, 24, 20)
        row.setSpacing(16)
        row.addWidget(IconTile(glyph, 44))
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(OneLine(title, "row-title"))
        # The line wraps in a narrow window, never "Paste the invite code a crew's owner…" (23 Dec, 1024x700)
        words.addWidget(label(line, "person-line", wrap=True))
        row.addLayout(words, 1)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(event)


class QuietBanner(QFrame):
    """No friends yet: the island banner on the right with the world banner's left fade."""

    def __init__(self):
        super().__init__()
        from .world_page import BannerCard

        class Island(BannerCard):
            def request(self):
                return ("banner", "island", self.width(), self.height(), round(self.devicePixelRatioF(), 3))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.art = Island()
        self.art.setMinimumHeight(176)
        layout.addWidget(self.art)
        words = QVBoxLayout(self.art)
        words.setContentsMargins(32, 28, 32, 28)
        words.setSpacing(10)
        words.addWidget(label("It’s quiet in here.", "hero-title"))
        line = label("Add your first friend and play in each other’s worlds. It takes a minute.", "page-subtitle",
                     wrap=True)
        line.setMaximumWidth(520)
        words.addWidget(line)
        words.addStretch(1)


class FriendsView(QWidget):
    """The Friends page."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.tab = "friends"
        self.signatures = {}
        self.cancelled = set()   # requests you took back: gone from the list at once, before the next read
        widget, layout = page(roomy=True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.heading, self.summary, actions = header(layout, "Friends", SUBTITLE, "Friends")
        self.eyebrow = self.heading.eyebrow
        self.copy_name = button("Copy my username", self.copy_username, "secondary", "Copy")
        actions.addWidget(self.copy_name)
        self.add = button("Add friend", self.open_add_friend, "primary", "UserPlus")
        actions.addWidget(self.add)
        bar = QHBoxLayout()
        bar.setSpacing(12)
        self.tabs = TabStrip()
        for key, words in TABS:
            self.tabs.add(key, words, lambda k=key: self.show_tab(k))
        bar.addWidget(self.tabs)
        self.age = OneLine("", "small")   # "Updated 40 s ago" while sharever.app asks Connect to slow down
        self.age.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bar.addWidget(self.age, 1, Qt.AlignmentFlag.AlignVCenter)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a friend by username")
        self.filter.setAccessibleName("Find a friend")
        self.filter.setClearButtonEnabled(True)
        self.filter.addAction(icon("Search", "secondary", 16), QLineEdit.ActionPosition.LeadingPosition)
        self.filter.setMinimumWidth(140)   # a narrow window: the field gives way before the tabs do
        self.filter.setMaximumWidth(260)
        self.filter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.filter.textChanged.connect(lambda _text: self.render(force=True))
        bar.addWidget(self.filter)
        layout.addLayout(bar)
        layout.addSpacing(8)

        # The gate, loading and error words: calm, in a card, never a red page.
        self.quiet, quiet = card(spacing=10, margins=(24, 22, 24, 22))
        self.quiet_text = label("", "muted", wrap=True)
        quiet.addWidget(self.quiet_text)
        self.quiet_action = button("Sign in", self.link_pc, "secondary")
        quiet.addWidget(self.quiet_action, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.quiet)

        # Friends
        self.friends_panel = QWidget()
        friends = QVBoxLayout(self.friends_panel)
        friends.setContentsMargins(0, 0, 0, 0)
        friends.setSpacing(16)
        self.board = PeopleBoard(self)
        friends.addWidget(self.board)
        self.empty = QWidget()
        empty = QVBoxLayout(self.empty)
        empty.setContentsMargins(0, 0, 0, 0)
        empty.setSpacing(16)
        self.banner = QuietBanner()
        empty.addWidget(self.banner)
        steps = QHBoxLayout()
        steps.setSpacing(12)
        self.step_copy, step_copy = self.step_card(1, "Give them your username", "")
        self.step_name = step_copy.name_line
        step_copy.buttons.addWidget(button("Copy", self.copy_username, "secondary", "Copy"))
        self.step_add, step_add = self.step_card(2, "Or type theirs", "They get a request and decide.")
        step_add.buttons.addWidget(button("Add friend", self.open_add_friend, "primary", "UserPlus"))
        steps.addWidget(self.step_copy, 1)
        steps.addWidget(self.step_add, 1)
        empty.addLayout(steps)
        friends.addWidget(self.empty)
        self.no_match = label("", "muted", wrap=True)
        friends.addWidget(self.no_match)
        self.add_typed = button("Add friend", lambda: self.open_add_friend(self.filter.text()), "secondary", "UserPlus")
        self.add_typed.setAccessibleName("Add the friend you typed")
        self.add_typed.hide()
        friends.addWidget(self.add_typed, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.friends_panel)

        # Requests, Crews, Blocked: rebuilt when their data changes.
        self.requests_panel = self.holder()
        self.crews_panel = self.holder()
        self.blocked_panel = self.holder()
        for panel in (self.requests_panel, self.crews_panel, self.blocked_panel):
            layout.addWidget(panel)
        layout.addStretch(1)
        self.panels = {"friends": self.friends_panel, "requests": self.requests_panel, "crews": self.crews_panel,
                       "blocked": self.blocked_panel}
        feed = self.feed
        if feed is not None:
            # Every finished read of friends (10-45 s) and every presence change: drawn once nothing moves on
            # screen (20 Dec: a reply landing in a fold or a slide redrew the page in the middle of it).
            import shiboken6
            from ..frame_clock import when_idle
            feed.changed.connect(lambda: when_idle(("friends render", id(self)),
                                                   lambda: shiboken6.isValid(self) and self.render()))
        self.tabs.select("friends", animate=False)
        self.render(force=True)

    # Pieces -----------------------------------------------------------------------------------------
    @property
    def feed(self):
        return getattr(self.ctx, "friends", None)

    def holder(self):
        widget = QWidget()
        box = QVBoxLayout(widget)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(16)
        widget.hide()
        return widget

    def step_card(self, number, title, line):
        frame = QFrame()
        frame.setObjectName("card")
        row = QHBoxLayout(frame)
        row.setContentsMargins(20, 18, 18, 18)
        row.setSpacing(14)
        badge = label(str(number), "step-number")
        badge.setFixedSize(26, 26)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(badge)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(OneLine(title, "row-title"))
        name_line = OneLine(line, "person-line")
        words.addWidget(name_line)
        row.addLayout(words, 1)
        buttons = QHBoxLayout()
        row.addLayout(buttons)
        frame.name_line = name_line
        frame.buttons = buttons
        return frame, frame

    def clear(self, panel):
        box = panel.layout()
        while box.count():
            item = box.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                self._drop(item.layout())

    def _drop(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                self._drop(item.layout())

    def toast(self, title, body="", tone="info", action=None):
        try:
            self.ctx.toast(title, body, tone, action)
        except Exception:   # noqa: BLE001 - a toast that can't show never stops the page
            log.exception("A Friends toast couldn't show")

    def report(self, error, code=None):
        """An action's error, said once as a toast; unlinked offers Sign in."""
        if error:
            action = ("Sign in", self.link_pc) if code == "unauthorized" else None
            self.toast(error, "", "error", action)

    def link_pc(self):
        signin = getattr(getattr(self.ctx, "window", None), "request_signin", None)
        if callable(signin) and signin():
            return
        guide = getattr(getattr(self.ctx, "window", None), "open_guide", None)
        if callable(guide):
            guide(0)

    # Data helpers -----------------------------------------------------------------------------------
    def crews(self):
        feed = self.feed
        return tuple(feed.crews) if feed is not None else ()

    def in_crew(self, person):
        return any(person.user_id == member.user_id for crew in self.crews() for member in crew.members)

    def all_worlds(self):
        """Every world in the Worlds list Connect holds (any role): where a friend may share one with you."""
        try:
            from .common import WORLDS
            web = self.ctx.window.views[WORLDS].web
            return [(w.get("worldId"), w.get("name") or "") for w in web.worlds if w.get("worldId")]
        except Exception:   # noqa: BLE001 - no Worlds list yet
            return []

    def read_members(self):
        feed = self.feed
        if feed is not None and hasattr(feed, "read_members"):
            feed.read_members(self.all_worlds())

    def my_worlds(self):
        """Worlds you may invite to: yours, and those you're an admin of (from the Worlds list Connect holds)."""
        try:
            from .common import WORLDS
            web = self.ctx.window.views[WORLDS].web
            return [(w.get("worldId"), w.get("name") or "World") for w in web.worlds
                    if w.get("role") in ("owner", "admin") and w.get("worldId")]
        except Exception:   # noqa: BLE001 - no Worlds list yet: nothing to invite to
            return []

    def owned_crews(self):
        return [crew for crew in self.crews() if crew.role == "owner"]

    # Rendering --------------------------------------------------------------------------------------
    def refresh(self):
        """The page is opening: read again sooner, and show what is held (only the parts that changed are built
        again, so a page prepared ahead shows as it is)."""
        feed = self.feed
        if feed is not None:
            feed.set_visible(True)
            if self.tab == "blocked":
                feed.read_blocked()
            self.read_members()
        self.render()

    def prepare(self):
        """Build and lay out the page ahead while it is not on screen (the pointer on Friends in the sidebar, or
        Connect idle), so opening it only shows it. Kept: only what changed is built again later."""
        if self.isVisible():
            return False
        self.render()
        page = self.parentWidget()
        while page is not None and page.parentWidget() is not None and not hasattr(page, "verticalScrollBar"):
            page = page.parentWidget()
        target = page if page is not None else self
        target.ensurePolished()
        layout = self.layout()
        if layout is not None:
            layout.activate()
        target.grab()   # style, layout, fonts and the cards' first paint, off the motion path
        self.prepared_at = time.monotonic()
        return True

    def render(self, force=False):
        feed = self.feed
        gate = "Friends aren’t in this build yet." if feed is None else feed.gate()
        people = tuple(feed.friends.friends) if feed is not None else ()
        incoming = tuple(feed.friends.incoming) if feed is not None else ()
        handle = feed.my_handle() if feed is not None else ""
        loaded = feed is not None and feed.loaded
        # Header
        if loaded and people:
            self.eyebrow.setText(f"{online_count(people)} OF {len(people)} ONLINE")
        elif loaded:
            self.eyebrow.setText("NO FRIENDS YET")
        else:
            self.eyebrow.setText("FRIENDS")
        set_shown(self.copy_name, bool(handle))
        self.add.setEnabled(not gate)
        self.step_name.setText(handle)
        counts = {"friends": len(people), "requests": len(incoming), "crews": len(self.crews()),
                  "blocked": len(feed.blocked) if feed is not None else 0}
        for key, words in TABS:
            self.set_tab_text(key, tab_text(words, counts[key]))
        self.age.setText(feed.age_text() if feed is not None and loaded else "")
        # Gate, loading, error
        quiet = gate or ("" if loaded else (feed.error or "Loading your friends…"))
        set_shown(self.quiet, bool(quiet))
        self.quiet_text.setText(quiet)
        set_shown(self.quiet_action, bool(gate) and feed is not None and not feed.social.linked
                  if feed is not None else False)
        show = not quiet
        for key, panel in self.panels.items():
            set_shown(panel, show and key == self.tab)
        if not show:
            return
        # Nobody to look through yet: no search box, so nobody looks for a new friend in it (that is Add friend).
        searchable = bool(people or incoming or feed.friends.outgoing or feed.blocked)
        if not searchable and self.filter.text():
            self.filter.blockSignals(True)
            self.filter.clear()
            self.filter.blockSignals(False)
        set_shown(self.filter, searchable)
        query = self.filter.text()
        # Friends
        groups = grouped(people, query)
        visible = {p.user_id: p for members in groups.values() for p in members}
        self.board.set_people(visible)
        set_shown(self.board, bool(visible))
        set_shown(self.empty, not people)
        set_shown(self.no_match, bool(people) and not visible)
        set_shown(self.add_typed, bool(people) and not visible and bool(query.strip()))
        self.no_match.setText(f"No friend matches “{query.strip()}”." if query.strip() else "")
        self.render_part("requests", (incoming, tuple(feed.friends.outgoing), query, frozenset(self.cancelled)),
                         self.build_requests, force)
        crews_key = (self.crews(), people, handle, feed.host_opt_out(), feed.parity)
        self.render_part("crews", crews_key, self.build_crews, force)
        self.render_part("blocked", (feed.blocked, feed.blocked_loaded, query), self.build_blocked, force)

    def render_part(self, key, signature, build, force):
        if not force and self.signatures.get(key) == signature:
            return
        self.signatures[key] = signature
        panel = self.panels[key]
        self.clear(panel)
        try:
            build(panel.layout())
        except Exception:   # noqa: BLE001 - one part that can't draw doesn't take the page down
            log.exception("A Friends part couldn't draw")

    def set_tab_text(self, key, text):
        tab = self.tabs.tabs[key]
        if tab.text() == text:
            return
        from PySide6.QtGui import QFontMetricsF
        bold = QFont(tab.font())
        bold.setWeight(QFont.Weight.DemiBold)
        tab.setText(text)
        tab.setMinimumWidth(round(QFontMetricsF(bold).horizontalAdvance(text)) + 2 * 14 + 2)
        self.tabs.follow()

    def show_tab(self, key):
        if key not in self.panels:
            return
        self.tab = key
        self.tabs.select(key)
        feed = self.feed
        if feed is not None:
            if key == "requests":
                feed.mark_seen()
            elif key == "blocked":
                feed.read_blocked()
        self.render()

    @staticmethod
    def matches(person, query):
        wanted = (query or "").strip().casefold()
        return not wanted or wanted in person.name.casefold() or wanted in person.handle.casefold()

    def build_requests(self, box):
        feed = self.feed
        query = self.filter.text()
        incoming = [p for p in feed.friends.incoming if self.matches(p, query)]
        outgoing = [p for p in feed.friends.outgoing if self.matches(p, query) and self.request_key(p) not in self.cancelled]
        self.sent_rows = {}
        if not incoming and not outgoing:
            widget, layout = card(spacing=6, margins=(24, 22, 24, 22))
            layout.addWidget(label("No friend requests right now.", "muted"))
            box.addWidget(widget)
            return
        if incoming:
            widget, layout = section_card(f"FOR YOU · {len(incoming)}")
            for index, person in enumerate(incoming):
                if index:
                    layout.addWidget(divider())
                row, buttons = person_row(person, with_handle(person, sent_text(person)), None, 44)
                decline = button("Decline", lambda checked=False, p=person: self.respond(p, False), "secondary")
                accept = button("Accept", lambda checked=False, p=person: self.respond(p, True), "primary", "Check")
                for control in (decline, accept):
                    control.setProperty("scale", "small")
                    buttons.addWidget(control)
                layout.addWidget(row)
            box.addWidget(widget)
        if outgoing:
            widget, layout = section_card(f"SENT BY YOU · {len(outgoing)}")
            for index, person in enumerate(outgoing):
                if index:
                    layout.addWidget(divider())
                line = with_handle(person, sent_text(person) + " · Waiting for an answer")
                row, buttons = person_row(person, line, None, 44)
                self.sent_rows[self.request_key(person)] = row
                if CAN_CANCEL_REQUEST and feed.parity:
                    cancel = button("Cancel request", lambda checked=False, p=person: self.cancel(p), "secondary")
                    cancel.setProperty("scale", "small")
                    buttons.addWidget(cancel)
                layout.addWidget(row)
            box.addWidget(widget)

    def folded(self):
        ui = getattr(self.ctx, "ui", None)
        return set(getattr(ui, "folded_crews", ()) or ()) if ui is not None else set()

    def fold_crew(self, crew, members, chevron):
        """Open or close a crew's members (300 ms, like every fold); this PC remembers it."""
        folded = self.folded()
        shut = crew.crew_id not in folded
        (folded.add if shut else folded.discard)(crew.crew_id)
        ui = getattr(self.ctx, "ui", None)
        if ui is not None:
            ui.set(folded_crews=tuple(sorted(folded))[-100:])
        Reveal.of(members).set_open(not shut)
        chevron.setAccessibleName(("Show" if shut else "Hide") + f" {crew.name}’s members")

    def build_crews(self, box):
        feed = self.feed
        friends = {p.user_id: p for p in feed.friends.friends}
        folded = self.folded()
        for crew in self.crews():
            widget, layout = card(spacing=0, margins=(14, 12, 14, 14))
            # The whole top opens and closes the members, with the hover every fold has (the owner, 20 Dec), not
            # only the chevron. Its buttons keep their own clicks.
            crew_top = RowHeader()
            top = QHBoxLayout(crew_top)
            top.setContentsMargins(10, 8, 10, 8)
            top.setSpacing(16)
            top.addWidget(IconTile("Users", 52))
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(OneLine(crew.name, "card-title"))
            shared = len(crew.worlds)
            words.addWidget(OneLine(f"{len(crew.members)} member{'s' if len(crew.members) != 1 else ''} · "
                                    f"{shared} shared world{'s' if shared != 1 else ''}", "person-line"))
            top.addLayout(words, 1)
            if crew.role == "owner" and feed.parity:
                copy = button("Copy invite code", lambda checked=False, c=crew: self.copy_crew_code(c), "secondary",
                              "Copy")
                copy.setProperty("scale", "small")
                top.addWidget(copy, 0, Qt.AlignmentFlag.AlignVCenter)
            more = more_button(crew.name)
            menu = more_menu(more)
            if crew.role != "owner" and feed.parity:
                menu.addAction("Leave crew…").triggered.connect(lambda checked=False, c=crew: self.leave(c))
            more.setVisible(bool(menu.actions()))   # no link out to sharever.app (build12): no "…" when it's empty
            top.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
            shut = crew.crew_id in folded
            chevron = button("", None, "ghost")
            square_icon(chevron, 30)
            chevron.setIcon(chevron_icon(0 if shut else 90))
            chevron.setAccessibleName(("Show" if shut else "Hide") + f" {crew.name}’s members")
            top.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(crew_top)
            members = QWidget()
            members.setObjectName("crew-members")
            member_box = QVBoxLayout(members)
            member_box.setContentsMargins(10, 10, 10, 0)
            member_box.setSpacing(0)
            for index, member in enumerate(crew.members):
                if index:
                    member_box.addWidget(divider())
                me = feed.is_me(member)
                friend = friends.get(member.user_id)
                if me:
                    online, line = True, "Online"
                elif friend is not None:
                    online, line = (friend.presence.online if friend.presence else None), status_text(friend)
                else:
                    online, line = None, "Crew member"
                shown = member
                if me:
                    from dataclasses import replace
                    shown = replace(member, name=f"{member.label} (you)")
                row, right = person_row(shown, line, online, 40)
                if member.role == "owner":
                    right.addWidget(label("Owner", "tag"), 0, Qt.AlignmentFlag.AlignVCenter)
                elif crew.role == "owner" and not me and feed.parity:
                    kick_more = more_button(member.label)
                    kick = more_menu(kick_more)
                    kick.addAction("Remove from crew…").triggered.connect(
                        lambda checked=False, c=crew, p=member: self.kick(c, p))
                    right.addWidget(kick_more)
                member_box.addWidget(row)
            layout.addWidget(members)
            reveal = Reveal.of(members)
            if shut:
                reveal.set_open(False, animate=False)
            reveal.progress.connect(lambda value, c=chevron: c.setIcon(chevron_icon(90 * value)))
            chevron.clicked.connect(lambda checked=False, c=crew, m=members, b=chevron: self.fold_crew(c, m, b))
            crew_top.clicked.connect(lambda c=crew, m=members, b=chevron: self.fold_crew(c, m, b))
            crew_top.setAccessibleName(f"{crew.name}: show or hide its members")
            widget.crew_header = crew_top
            widget.crew_members = members
            widget.crew_chevron = chevron
            box.addWidget(widget)
        # Your own setting: whether your PCs host crew worlds (presence/set hostOptOut, inverted).
        opt_out = feed.host_opt_out()
        if opt_out is not None:
            frame = QFrame()
            frame.setObjectName("card")
            row = QHBoxLayout(frame)
            row.setContentsMargins(24, 18, 24, 18)
            row.setSpacing(16)
            row.addWidget(IconTile("Hosting", 44))
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(OneLine(HOST_TITLE, "row-title"))
            words.addWidget(label(HOST_LINE, "person-line", wrap=True))
            row.addLayout(words, 1)
            switch = Toggle(HOST_TITLE)
            switch.setChecked(not opt_out)
            switch.toggled.connect(lambda on, s=switch: self.set_can_host(on, s))
            self.host_switch = switch
            row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
            box.addWidget(frame)
        actions = QHBoxLayout()
        actions.setSpacing(16)
        start = ActionCard("Plus", "Start a crew", "For the friends you host worlds with.")
        start.clicked.connect(self.start_crew)
        join = ActionCard("Key", "Join with a code", "Paste the invite code a crew’s owner sent you.")
        join.clicked.connect(self.join_crew)
        set_shown(start, feed.parity)
        actions.addWidget(start, 1)
        actions.addWidget(join, 1)
        box.addLayout(actions)

    def build_blocked(self, box):
        feed = self.feed
        query = self.filter.text()
        blocked = [p for p in feed.blocked if self.matches(p, query)]
        widget, layout = section_card(f"BLOCKED · {len(blocked)}" if blocked else "BLOCKED")
        if not feed.blocked_loaded:
            layout.addWidget(label("Loading…", "muted"))
        elif not blocked:
            layout.addWidget(label("You haven’t blocked anyone.", "muted"))
        for index, person in enumerate(blocked):
            if index:
                layout.addWidget(divider())
            row, buttons = person_row(person, with_handle(person, "Blocked"), None, 44)
            unblock = button("Unblock", lambda checked=False, p=person: self.unblock(p), "secondary")
            unblock.setProperty("scale", "small")
            buttons.addWidget(unblock)
            layout.addWidget(row)
        box.addWidget(widget)
        about = QFrame()
        about.setObjectName("card")
        row = QHBoxLayout(about)
        row.setContentsMargins(24, 20, 24, 20)
        row.setSpacing(16)
        row.addWidget(IconTile("Shield", 44), 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(6)
        words.addWidget(label("What blocking does", "row-title"))
        for line in BLOCKING:
            item = QHBoxLayout()
            item.setSpacing(8)
            tick = label("", "small")
            tick.setPixmap(icon("Check", "accent", 12).pixmap(12, 12))
            item.addWidget(tick, 0, Qt.AlignmentFlag.AlignVCenter)
            item.addWidget(label(line, "person-line", wrap=True), 1)
            words.addLayout(item)
        row.addLayout(words, 1)
        box.addWidget(about)

    # The "…" menu -----------------------------------------------------------------------------------
    def fill_friend_menu(self, menu, person, anchor):
        feed = self.feed
        worlds = self.my_worlds()
        every = [w for w, _n in self.all_worlds()]
        caption = None
        if feed is not None and hasattr(feed, "shared_worlds"):
            caption = shared_text(feed.shared_worlds(person, every))
            self.read_members()   # at most once a minute, for all worlds at once: never per friend
        menu.setAccessibleName(f"{person.label}. {caption}" if caption else person.label)
        if caption:
            menu_caption(menu, caption, "Worlds")
            menu.addSeparator()
        if worlds:
            invite = menu.addAction(icon("Games", "secondary", 16), "Invite to a world")
            invite.setProperty("rightText", "›")
            invite.triggered.connect(
                lambda checked=False: QTimer.singleShot(0, self, lambda: self.invite_menu(person, anchor, worlds)))
        if feed is not None and feed.parity:
            for crew in self.crews():
                if any(member.user_id == person.user_id for member in crew.members):
                    row = menu.addAction(icon("Users", "secondary", 16), crew.name)
                    row.setProperty("rightText", "Crew member")
                    row.setEnabled(False)
                elif crew.role == "owner":
                    menu.addAction(icon("Users", "secondary", 16), f"Copy {crew.name} invite code").triggered.connect(
                        lambda checked=False, c=crew: self.copy_crew_code(c))
        if feed is not None and feed.parity:
            if menu.actions():
                menu.addSeparator()
            menu.addAction(icon("User", "secondary", 16), "Remove friend…").triggered.connect(
                lambda checked=False: self.remove(person))
            menu.addAction(icon("Shield", "secondary", 16), "Block…").triggered.connect(
                lambda checked=False: self.block(person))
        if CAN_REPORT:
            menu.addAction("Report…")
        if not menu.actions():   # no link out to sharever.app (build12): say so instead of an empty menu
            menu.addAction("Nothing to do here yet").setEnabled(False)

    def invite_menu(self, person, anchor, worlds):
        if getattr(self, "world_menu", None) is not None:
            self.world_menu.hide_now()
            self.world_menu.deleteLater()
        menu = PopMenu(None)
        feed = self.feed
        for world_id, name in worlds:
            inside = feed.is_member(world_id, person) if feed is not None and hasattr(feed, "is_member") else None
            row = menu.addAction(icon("Worlds", "secondary", 16), name)
            if inside:
                row.setProperty("rightText", "Already in")
                row.setEnabled(False)
            else:
                row.triggered.connect(lambda checked=False, w=world_id, n=name: self.invite(person, w, n))
        menu.addSeparator()
        menu_caption(menu, "They can join only the worlds you invite them to.", wrap=True)
        self.world_menu = menu
        menu.trigger = anchor
        menu.open()

    # Actions ----------------------------------------------------------------------------------------
    def copy_username(self):
        feed = self.feed
        handle = feed.my_handle() if feed is not None else ""
        if handle:
            copy_text(handle)
            self.toast("Username copied", "Send it to a friend. They type it in Add friend.", "success")

    def copy_crew_code(self, crew):
        def done(code, error, kind):
            if error:
                self.report(error, kind)
            elif code:
                copy_text(code)
                self.toast("Invite code copied", f"Send it to a friend you want in {crew.name}.", "success")

        if not self.feed.crew_code(crew, done):
            self.toast(error_text("forbidden"), "", "error")

    def join(self, person):
        presence = person.presence
        if presence is None or not presence.world_id:
            return
        try:
            from .network import join_friend
            from .web_worlds import joinable
            world = joinable(self.ctx, presence.world_id)
            if world is None or not join_friend(self.ctx, world):
                if world is None:
                    self.toast("That world isn’t ready to join yet", "Try again in a moment.", "info")
        except Exception:   # noqa: BLE001 - Join never crashes the page
            log.exception("Join from Friends failed")
            self.toast(error_text("server_error"), "", "error")

    def invite(self, person, world_id, name):
        def done(_result, error, code):
            if error:
                self.report(error, code)
            else:
                self.toast(f"Invited to {name}", "They can join it from their Connect.", "success")
        self.feed.invite_to_world(world_id, person, done)

    def confirm(self, title, detail, words):
        box = Dialog(self.window(), title, detail, confirm=words, cancel="Cancel", destructive=True)
        return box.exec() == Dialog.DialogCode.Accepted

    def remove(self, person):
        if self.confirm(f"Remove {person.label}?", f"You won’t be friends any more. {ENDS_SHARED}",
                        "Remove friend"):
            self.feed.remove_friend(person, lambda _r, error, code: self.report(error, code))

    def block(self, person):
        if self.confirm(f"Block {person.label}?", f"They stop being your friend and can’t find you. {ENDS_SHARED}",
                        "Block"):
            self.feed.block(person, lambda _r, error, code: self.report(error, code))

    def unblock(self, person):
        self.feed.unblock(person, lambda _r, error, code: self.report(error, code))

    def respond(self, person, accept):
        def done(_result, error, code):
            if error:
                self.report(error, code)
            elif accept:
                self.toast(f"You’re now friends with {person.label}.", "", "success")
        self.feed.respond(person, accept, done)

    @staticmethod
    def request_key(person):
        return person.request_id or person.user_id

    def cancel(self, person):
        """Take back a request you sent: no confirm; once it's done the row fades out (140 ms) and the
        "Sent by you" count drops."""
        def done(_result, error, code):
            if error:
                self.report(error, code)
            else:
                self.fade_out_sent(person)
        self.feed.cancel_request(person, done)

    def fade_out_sent(self, person):
        key = self.request_key(person)
        row = getattr(self, "sent_rows", {}).get(key)

        def gone():
            self.cancelled.add(key)
            self.render()
        try:
            alive = row is not None and row.isVisible()
        except RuntimeError:   # the row was built again meanwhile
            alive = False
        if not alive:
            gone()
            return
        effect = QGraphicsOpacityEffect(row)
        row.setGraphicsEffect(effect)
        fade = Tween(row, 1.0, CANCEL_FADE_MS)
        fade.changed.connect(effect.setOpacity)
        fade.finished.connect(gone)
        row.fade = fade
        fade.to(0.0)

    def leave(self, crew):
        detail = "You can join again with an invite code."
        if crew.worlds:
            detail += " Worlds this person hosts for the crew may need attention."
        if not self.confirm(f"Leave {crew.name}?", detail, "Leave crew"):
            return
        from .. import leave_guard
        found, saves = [], getattr(self.ctx, "crew", None)

        def held_back(worlds):   # on the worker: it reads the disk
            found[:] = leave_guard.held_back(saves, worlds)
            return found

        def left(_reply, error, code):
            if error and code == SAVE_HERE and found:
                self.stay(crew, found)
            else:
                self.report(error, code)

        self.feed.leave_crew(crew, left, held_back)

    def stay(self, crew, found):
        """Leaving the crew was refused (0.5.0): which world keeps this PC in it, and what to do."""
        from ..leave_guard import HOW
        name, state = found[0]
        more = f" The same goes for {len(found) - 1} more of its worlds." if len(found) > 1 else ""
        dialog(self.window(), f"You’re still in {crew.name}", f"{name}: {HOW[state]}{more}")

    def kick(self, crew, person):
        detail = f"{person.label} can join again only with a new invite code."
        if crew.worlds:
            detail += " Worlds this person hosts for the crew may need attention."
        if self.confirm(f"Remove {person.label} from {crew.name}?", detail, "Remove from crew"):
            self.feed.kick(crew, person, lambda _r, error, code: self.report(error, code))

    def set_can_host(self, on, switch):
        feed = self.feed

        def done(_result, error, code):
            if error:
                self.report(error, code)
                switch.blockSignals(True)
                switch.setChecked(not on)
                switch.blockSignals(False)

        if not feed.set_can_host(on, done):
            switch.blockSignals(True)
            switch.setChecked(not on)
            switch.blockSignals(False)
            self.toast("Wait a moment", "You just changed this. Try again in a few seconds.", "info")

    def start_crew(self):
        box = Dialog(self.window(), "Start a crew", "Name it for the friends you host worlds with.",
                     confirm="Start crew")
        field = QLineEdit()
        field.setMaxLength(40)
        field.setPlaceholderText("Crew name")
        box.body.addWidget(field)
        box.confirm_button.setEnabled(False)
        field.textChanged.connect(lambda text: box.confirm_button.setEnabled(bool(text.strip())))
        if box.exec() == Dialog.DialogCode.Accepted:
            self.feed.create_crew(field.text(), lambda _r, error, code: self.report(error, code))

    def join_crew(self):
        dialog = JoinCrewDialog(self.window())
        if dialog.exec() == Dialog.DialogCode.Accepted:
            def done(result, error, code):
                if error:
                    self.report(error, code)
                elif isinstance(result, tuple) and len(result) == 2:
                    self.toast(f"You joined {result[1]}", "", "success")
            self.feed.join_crew(dialog.field.text(), done)

    def open_add_friend(self, typed=""):
        """Add friend; ``typed`` is a name looked for among the friends in vain, searched for there at once."""
        if self.feed is None or self.feed.gate():
            return None
        dialog = AddFriendDialog(self.window(), self.feed, self.toast, self.ctx)
        dialog.open()
        if isinstance(typed, str) and typed.strip():   # a button's own click hands over True or False
            dialog.field.setText(typed.strip())
        self.add_dialog = dialog
        return dialog


def sent_text(person):
    when = ago(person.created_at)
    return f"Sent {when}" if when else "Sent"


def ago(stamp, now=None):
    """ "just now", "5 minutes ago", "3 hours ago", "yesterday", "4 days ago" from an ISO time, or ""."""
    from datetime import datetime, timezone
    if not stamp:
        return ""
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    seconds = ((now or datetime.now(timezone.utc)) - when).total_seconds()
    if seconds < 90:
        return "just now"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} minutes ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    return "yesterday" if days == 1 else f"{days} days ago"


class JoinCrewDialog(Dialog):
    """Join with a code: 32 hex characters, checked before anything is sent."""

    def __init__(self, parent):
        super().__init__(parent, "Join with a code", "Paste the invite code a crew’s owner sent you.",
                         confirm="Join crew")
        from ..friends_feed import invite_code
        self.field = QLineEdit()
        self.field.setPlaceholderText("32 letters and numbers")
        self.field.setMaxLength(80)
        self.body.addWidget(self.field)
        self.note = label("", "field-error", wrap=True)
        self.body.addWidget(self.note)
        self.confirm_button.setEnabled(False)

        def check(text):
            valid = invite_code(text) is not None
            self.confirm_button.setEnabled(valid)
            self.note.setText("" if valid or not text.strip() else "An invite code is 32 letters (a–f) and numbers.")
        self.field.textChanged.connect(check)


class AddFriendDialog(Dialog):
    """Add a friend: search usernames from the third letter (300 ms after typing stops, at most 8 matches),
    each with Send request, or Friends / Request sent. Below: your own username to give them."""

    DEBOUNCE_MS = 300

    def __init__(self, parent, feed, toast, ctx=None):
        super().__init__(parent, "Add a friend", confirm="Close", cancel=None, header_icon="UserPlus", close_x=True)
        self.feed, self.toast, self.ctx = feed, toast, ctx
        self.typed = ""
        self.body.addWidget(label("Their username", "row-title"))
        self.field = QLineEdit()
        self.field.setAccessibleName("Their username")
        self.field.setMaxLength(40)
        self.body.addWidget(self.field)
        self.hint = label(SEARCH_HINT, "small", wrap=True)
        self.body.addWidget(self.hint)
        self.note = label("", "field-error", wrap=True)
        self.note.hide()
        self.body.addWidget(self.note)
        self.fix = button("Choose a username", self.choose_username, "secondary")
        self.fix.hide()
        self.body.addWidget(self.fix, 0, Qt.AlignmentFlag.AlignLeft)
        self.results, results = card(spacing=0, margins=(14, 6, 14, 6))
        self.results.hide()
        self.result_rows = results
        self.body.addWidget(self.results)
        self.rows = {}
        handle = feed.my_handle()
        self.give = QWidget()
        give = QVBoxLayout(self.give)
        give.setContentsMargins(0, 6, 0, 0)
        give.setSpacing(8)
        give.addWidget(label("Or give them your username", "row-title"))
        line = QHBoxLayout()
        line.setSpacing(8)
        mine = OneLine(handle, "body")
        line.addWidget(mine, 1)
        self.copy = button("Copy", lambda: copy_text(handle), "secondary", "Copy")
        line.addWidget(self.copy)
        give.addLayout(line)
        give.addWidget(label("They type it here in Connect and you get a request. You still decide.", "small",
                             wrap=True))
        set_shown(self.give, bool(handle))
        self.body.addWidget(self.give)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DEBOUNCE_MS)
        self.timer.timeout.connect(self.search)
        self.field.textChanged.connect(self.typing)
        self.field.returnPressed.connect(self.search)
        self.searches = 0

    def showEvent(self, event):
        super().showEvent(event)
        self.field.setFocus(Qt.FocusReason.OtherFocusReason)

    def typing(self, _text):
        self.note.hide()
        self.fix.hide()
        self.timer.start()

    def search(self):
        self.timer.stop()
        typed = self.field.text().strip()
        self.typed = typed
        if search_query(typed) is None:
            self.show_results([], typed, quiet=True)
            return False
        if not self.feed.parity:
            self.show_results([], typed, quiet=True)
            return False
        self.searches += 1
        asked = typed
        return self.feed.search(typed, lambda players, error: self.found(asked, players, error))

    def found(self, asked, players, error):
        if asked != self.field.text().strip():
            return   # the player typed on: a newer search follows
        if error:
            self.say(error)
            return
        self.show_results(players or [], asked)

    def say(self, text, fix=False):
        self.note.setText(text)
        self.note.show()
        set_shown(self.fix, fix)

    def show_results(self, players, typed, quiet=False):
        while self.result_rows.count():
            item = self.result_rows.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.rows = {}
        if quiet:
            self.results.hide()
            self.hint.setText(SEARCH_HINT)
            return
        if not players:
            self.results.hide()
            self.hint.setText(NO_MATCH_HINT)
            self.say(no_match_text(typed))
            return
        self.hint.setText(SEARCH_HINT)
        for index, player in enumerate(players):
            if index:
                self.result_rows.addWidget(divider())
            person = player["person"]
            row, right = person_row(person, person.handle, None, 40)
            state = "Friends" if player.get("isFriend") else (
                "Request sent" if player.get("pending") == "outgoing" else None)
            if state:
                right.addWidget(label(state, "person-line"), 0, Qt.AlignmentFlag.AlignVCenter)
            else:
                send = button("Send request", lambda checked=False, p=person: self.send(p), "primary", "UserPlus")
                send.setProperty("scale", "small")
                right.addWidget(send)
                row.send = send
            self.rows[person.user_id] = (row, right)
            self.result_rows.addWidget(row)
        self.results.show()

    def send(self, person):
        handle = person.handle or self.typed
        row = self.rows.get(person.user_id, (None, None))[0]
        sender = getattr(row, "send", None)
        if sender is not None:
            sender.setEnabled(False)

        def done(landed, error, code):
            if error:
                if sender is not None:
                    try:
                        sender.setEnabled(True)
                    except RuntimeError:
                        pass
                self.say(nobody_text(handle) if code == "not_found" else error, fix=code == "forbidden")
                return
            if landed == "friends":
                self.toast(f"You’re now friends with {person.label}.", "", "success")
            else:
                self.toast(f"Request sent to {person.label}.", "", "success")
            if sender is not None:
                try:
                    sender.setText("Friends" if landed == "friends" else "Request sent")
                except RuntimeError:
                    pass

        self.feed.send_request(handle, done)

    def choose_username(self):
        if self.ctx is not None and hasattr(self.ctx, "open_web"):
            self.ctx.open_web(ACCOUNT_PATH)   # the website's account part, after sign-in (in-app later)


def request_toast(ctx, feed, person, window=None):
    """A friend request came in: a toast with Accept and Decline (8 s, waits under the pointer; the bell keeps
    it too). The same request never shows twice."""
    name = person.label

    def answer(accept):
        def done(_result, error, _code):
            if error:
                ctx.toast(error, "", "error")
            elif accept:
                ctx.toast(f"You’re now friends with {name}.", "", "success")
        feed.respond(person, accept, done)

    tile = Avatar(person, 36)
    tile.set_online(None)   # not a friend yet: no presence dot
    return ctx.toast(f"{name} wants to be your friend", person.handle, "info",
                     [("Accept", lambda: answer(True)), ("Decline", lambda: answer(False))],
                     lifetime=8000, in_ms=200, out_ms=140, tile=tile, key=person.request_id or None, primary=0)
