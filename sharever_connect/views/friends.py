"""Friends (0.5.6): one page, no tabs. Requests on top, then your friends (who plays first), your crews, and the
players you blocked behind one quiet button. Adding a friend by username, and a toast when a request comes in.
Removing, blocking, declining, leaving and deleting take one press, then Undo (undo.Later).

The data comes from friends_feed.FriendsFeed (sharever.app, read on a steady schedule). Every action reads
again afterwards. A call that fails says so calmly in words and never stops the page. Nothing here logs a
name, a username or an id."""

import logging
import time
import zlib

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
                               QVBoxLayout, QWidget, QWidgetAction)

from ..background import read_later
from ..components import (Dialog, IconTile, OneLine, Reveal, RowHeader, Toggle, button, card, chevron_icon, divider,
                          hint, hinted, icon, label, plain_tip, reduces_motion, set_shown, square_icon, still)
from ..friends_feed import (CANT_BE, CAN_CANCEL_REQUEST, CAN_REPORT, GROUPS, NO_MATCH_HINT, SAVE_HERE, SEARCHING,
                            SEARCH_HINT, crew_matches, error_text, group_of, grouped, no_match_text, nobody_text,
                            online_count, person_matches, search_query)
from ..matching import fold
from .common import HOST_LINE, HOST_TITLE
from ..pages import header, page
from ..popover import PopMenu
from ..social import plain
from ..theme import Tween
from ..painting import ends_painters
from .parts import GAP, FitLine
from .picture_tiles import CrewPicture, EvenTiles, Faces, MapPicture, PictureChoice, map_of
from .undo import GONE_FOR, later, world_ref

log = logging.getLogger("sharever.friends")

ABOUT = "See who is playing and join them. A friend’s name is enough to add them."
ABOUT_CREWS = ("Friends who share worlds. Any of their PCs can run a world, so nobody waits for one host.")
FILTER_FROM = 9       # this many friends and more: a search field above them
AVATAR_TONES = ("#8E2A35", "#5A3A78", "#2E5E66", "#6B5A28", "#3A4E7A", "#2F6A4A", "#7A3A5C", "#4E4A46")
DOT_MS = 200          # the presence dot's colour cross-fades
MOVE_MS = 240         # a card that changes group moves
MOVE_EVERY = 2.0      # ...at most once per 2 s per card
SHOW_FOR = 1.5        # "Open <crew>": this long, a card that is drawn anew is lit again
CANCEL_FADE_MS = 140  # a request you took back fades out
PARTS = ("friends", "requests", "crews")
BLOCKING = "They can’t find you, ask you or join your worlds. They aren’t told."
ENDS_SHARED = "The worlds you share end too."
LOOK_WAIT = 1200      # ms a press waits for a look at the saves; after that it is asked instead


def own_worlds(ctx):
    """The ids of the worlds that are your own: they stay in your list when you leave their crew."""
    from .common import WORLDS
    try:
        worlds = ctx.window.views[WORLDS].web.worlds
    except (AttributeError, IndexError, KeyError, TypeError):   # no Worlds list yet
        return set()
    return {str(w.get("worldId")).lower() for w in worlds if isinstance(w, dict) and w.get("role") == "owner"} \
        if isinstance(worlds, (list, tuple)) else set()


def avatar_tone(user_id):
    """A colour for a person's initial, the same for them every time."""
    return AVATAR_TONES[zlib.crc32(str(user_id or "").encode("utf-8")) % len(AVATAR_TONES)]


def initial(person):
    words = (person.name or person.handle or "?").strip()
    return (words[:1] or "?").upper()


def soon(owner, key, work, then, wait=LOOK_WAIT):
    """``work()`` off the UI thread, then ``then(result)``; ``then(None)`` when it fails or takes longer."""
    told = []

    def tell(result):
        if not told:
            told.append(True)
            then(result)

    read_later(owner, key, work, tell, lambda _error: tell(None))
    if not told:
        QTimer.singleShot(wait, owner, lambda: tell(None))


def status_text(person):
    """The line under a friend's name: what they're doing, or just "Offline"."""
    presence = person.presence
    return "Offline" if presence is None else presence.text()


def tells(person):
    """Whether the line says more than the dot: what someone plays, whose world they are connected to, or that it
    isn't known right now."""
    presence = person.presence
    return presence is None or not presence.known or group_of(person) == "game" or presence.activity == "connected"


def status_words(person):
    """The same without the world's name, which stands on its picture."""
    text, world = status_text(person), plain(person.presence.world_name)
    return text.replace(world, "").strip().removesuffix(" in").strip() or text


def hosts_text(crew):
    """ "4 people · Any of you can host"."""
    people, hosts = len(crew.members), sum(bool(member.can_host) for member in crew.members)
    words = f"{people} {'person' if people == 1 else 'people'}"
    if not hosts:
        return words
    return f"{words} · " + ("Any of you can host" if hosts == people > 1 else f"{hosts} can host")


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
            online = person.presence.seen_online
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
        painter.setOpacity(0.55 if self.property("away") else 1.0)   # offline: there, and quiet
        painter.setBrush(QColor(self.tone))
        painter.drawEllipse(QRectF(0, 0, size, size))
        face = QFont(self.font())
        face.setPixelSize(round(size * 0.4))
        face.setWeight(QFont.Weight.Bold)
        painter.setFont(face)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, self.letter)
        painter.setOpacity(1.0)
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
    """One friend's tile. In a game it wears the world's map with its name on it, and Join; else it is a small one
    with their face, whether they're online, and Invite while they're free. "…" has the rest."""

    HEIGHT, BAND = 74, 104

    def __init__(self, view, person):
        super().__init__()
        self.view = view
        self.person = person
        self.setObjectName("card")
        tall = QVBoxLayout(self)
        tall.setContentsMargins(1, 1, 1, 1)
        tall.setSpacing(0)
        self.band = MapPicture(height=self.BAND)
        self.band.hide()
        tall.addWidget(self.band)
        row = QHBoxLayout()
        row.setContentsMargins(15, 0, 9, 0)
        row.setSpacing(12)
        tall.addLayout(row, 1)
        self.avatar = Avatar(person, 42)
        row.addWidget(self.avatar)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch(1)
        self.name = OneLine("", "person")
        self.name.setProperty("elides", True)   # a long one ends in "…": the whole name is on top of its menu
        words.addWidget(self.name)
        self.status = OneLine("", "person-line")
        words.addWidget(self.status)
        words.addStretch(1)
        row.addLayout(words, 1)
        self.join = small(button("Join", self.join_world, "primary", "Play"))
        row.addWidget(self.join)
        self.invite = small(button("Invite", self.open_invite, "secondary"))
        row.addWidget(self.invite)
        self.more = more_button(person.label)
        self.menu = more_menu(self.more)
        self.menu.list.setMinimumWidth(248)
        self.menu.aboutToShow.connect(self.fill_menu)
        row.addWidget(self.more)
        self.set_person(person)

    @property
    def tall(self):
        """Whether it wears a world's picture."""
        return not self.band.isHidden()

    def set_person(self, person):
        self.person = person
        self.avatar.set_person(person)
        if self.name.text() != person.label:
            self.name.setText(person.label)
            self.name.setMinimumWidth(0)
        presence, group = person.presence, group_of(person)
        if self.avatar.property("away") != (group == "offline"):
            self.avatar.setProperty("away", group == "offline")
            self.avatar.update()
        world = plain(presence.world_name) if group == "game" and presence.world_name else ""
        self.show_band(world, presence.world_id if world else "")
        short = status_words(person) if world else status_text(person)
        self.status.setText(short)
        # Online and offline are the dot and the dimmed face; words only for what someone plays (25 Dec, the owner:
        # the small lines under names say too much). A friend whose state isn't known has neither, so it is said.
        set_shown(self.status, tells(person))
        self.setToolTip(plain_tip("" if tells(person) else short))
        if self.status.property("live") != (group == "game"):
            self.status.setProperty("live", group == "game")
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        from .network import in_world
        joinable = (presence is not None and presence.online and presence.can_join and bool(presence.world_id)
                    and not in_world(getattr(self.view, "ctx", None), presence.world_id))   # there already
        set_shown(self.join, joinable)
        set_shown(self.invite, group == "online" and not joinable and self.view.can_invite)
        if joinable:
            lock = bool(presence.password)
            if self.join.property("lock") != lock:
                self.join.setProperty("lock", lock)
                self.join.setIcon(icon("Lock" if lock else "Play", "text", 16))
                self.join.setToolTip("ARK asks for the world’s password" if lock else "")
            self.join.setAccessibleName(f"Join {plain(presence.world_name) or person.label}")
        self.invite.setAccessibleName(f"Invite {person.label} to a world")
        self.setAccessibleName(f"{person.label}, {status_text(person)}")

    def show_band(self, world, world_id):
        set_shown(self.band, bool(world))
        if world:
            self.band.say(world)
            self.band.set_map(map_of(self.view.ctx, world_id))

    def join_world(self):
        self.view.join(self.person)

    def open_invite(self):
        self.view.invite_menu(self.person, self.invite, self.view.my_worlds())

    def fill_menu(self):
        old = [a for a in self.menu.actions() if isinstance(a, QWidgetAction)]
        self.menu.clear()
        if self.name.shown_text() != self.name.text():
            menu_caption(self.menu, self.person.label, wrap=True)
        self.view.fill_friend_menu(self.menu, self.person, self.more)
        self.menu._rebuild_if_needed()
        for action in old:
            action.deleteLater()


class PeopleBoard(QWidget):
    """The friends' tiles, who plays first. Placed by hand, so a tile that changes group can move there (240 ms, at most
    once per 2 s per tile)."""

    LEAST, MOST = 360, 4   # px a tile needs for a whole name beside Join, tiles in a line

    def __init__(self, view, now=time.monotonic):
        super().__init__()
        self.view = view
        self.now = now
        self.cards = {}       # user id -> FriendCard
        self.placed = {}      # user id -> the group it shows in
        self.moved_at = {}    # user id -> when it last changed group
        self.motions = {}     # user id -> (from QRect, to QRect, Tween)
        self.people = {}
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
        """The people from top to bottom: in a game, online, offline; by name in each."""
        places = {key: place for place, (key, _words) in enumerate(GROUPS)}
        return sorted((self.people[user_id] for user_id in self.placed),
                      key=lambda p: (places[self.placed[p.user_id]], p.label.casefold(), p.user_id))

    def boxes(self, width):
        """[(user id, its place)] at ``width``, and how tall all of them are: tiles with a picture first, then the small
        ones, in the same columns."""
        columns = max(1, min(self.MOST, (width + GAP) // (self.LEAST + GAP)))
        room, found, y = width - GAP * (columns - 1), [], 0
        order = [person.user_id for person in self.order()]
        for tall in (True, False):
            kind = [user_id for user_id in order if self.cards[user_id].tall is tall]
            height = FriendCard.HEIGHT + (FriendCard.BAND if tall else 0)
            for index, user_id in enumerate(kind):
                line, place = divmod(index, columns)
                left, right = room * place // columns, room * (place + 1) // columns
                found.append((user_id, QRect(left + GAP * place, y + line * (height + GAP), right - left, height)))
            y += -(-len(kind) // columns) * (height + GAP)
        return found, max(0, y - GAP)

    def arrange(self, animate=False):
        found, height = self.boxes(max(1, self.width()))
        if self.height() != height or self.minimumHeight() != height:
            self.setFixedHeight(height)
        for user_id, target in found:
            card_ = self.cards[user_id]
            start = card_.geometry()
            moving = (animate and card_.isVisible() and self.isVisible() and not reduces_motion()
                      and start.isValid() and start.width() > 1 and start.topLeft() != target.topLeft())
            if moving:
                self.move_card(user_id, start, target)
            else:
                self.motions.pop(user_id, None)
                card_.setGeometry(target)
                card_.show()
        self.update()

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


def small(control):
    """A row's button: the small size, never a focus stop."""
    control.setProperty("scale", "small")
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return control


def person_row(person, title, line, online=None, size=40):
    """A plain row: avatar, ``title``, a small line; returns (widget, the layout for buttons on the right)."""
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
    name = OneLine(title, "person")
    words.addWidget(name)
    if line:
        words.addWidget(FitLine("person-line", *((line,) if isinstance(line, str) else line)))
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


def beside(heading, mark):
    """Put ``mark`` (a "?") right after a page's title."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(10)
    holder = QWidget()
    old = heading.parentWidget().layout() if heading.parentWidget() else None
    if old is not None:
        old.replaceWidget(heading, holder)
    holder.setLayout(row)
    row.addWidget(heading)
    row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
    row.addStretch(1)


def with_handle(person, rest=""):
    """A row's second line: the username, then the rest ("Marci22 · 5 minutes ago")."""
    return " · ".join(part for part in (person.handle, rest) if part)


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
        words.addStretch(1)
        words.addWidget(label("It’s quiet in here.", "hero-title"))
        words.addStretch(1)


class FriendsView(QWidget):
    """The Friends page."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.tab = "friends"     # the part last asked for (show_tab)
        self.can_invite = False  # there is a world of your own to invite to
        self.signatures = {}
        self.open_crews = set()  # crews whose members are shown
        self.crew_cards = {}     # crew id -> its row, for show_crew
        self.host_switch = None
        self.later = later(ctx)
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.heading, self.summary, actions = header(layout, "Friends", "", "Friends")
        self.eyebrow = self.heading.eyebrow
        beside(self.heading, hint(ABOUT))
        self.age = OneLine("", "small")   # "Updated 40 s ago" while sharever.app asks Connect to slow down
        actions.addWidget(self.age, 0, Qt.AlignmentFlag.AlignVCenter)
        self.add = button("Add friend", self.open_add_friend, "primary", "UserPlus")
        actions.addWidget(self.add)

        # The gate, loading and error words: calm, in a card, never a red page.
        self.quiet, quiet = card(spacing=10, margins=(24, 22, 24, 22))
        self.quiet_text = label("", "muted", wrap=True)
        quiet.addWidget(self.quiet_text)
        self.quiet_action = button("Sign in", self.link_pc, "secondary")
        quiet.addWidget(self.quiet_action, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.quiet)

        self.requests_panel = self.holder()   # who wants to be your friend: first, never behind a tab
        layout.addWidget(self.requests_panel)

        # Friends
        self.friends_panel = QWidget()
        friends = QVBoxLayout(self.friends_panel)
        friends.setContentsMargins(0, 0, 0, 0)
        friends.setSpacing(12)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a friend")   # by name or username; a crew also by its name
        self.filter.setAccessibleName("Find a friend")
        self.filter.setClearButtonEnabled(True)
        self.filter.addAction(icon("Search", "secondary", 16), QLineEdit.ActionPosition.LeadingPosition)
        self.filter.setMaximumWidth(320)
        self.filter.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # opening the page doesn't put the cursor in it
        self.filter.textChanged.connect(lambda _text: self.redraw(force=True))
        friends.addWidget(self.filter)
        self.board = PeopleBoard(self)
        friends.addWidget(self.board)
        self.empty = QWidget()
        empty = QVBoxLayout(self.empty)
        empty.setContentsMargins(0, 0, 0, 0)
        empty.setSpacing(16)
        self.banner = QuietBanner()
        empty.addWidget(self.banner)
        steps = QHBoxLayout()
        steps.setSpacing(GAP)
        self.step_copy, step_copy = self.step_card(1, "Give them your name", "")
        self.step_name = step_copy.name_line
        self.copy_name = button("Copy", self.copy_username, "secondary", "Copy")
        step_copy.buttons.addWidget(self.copy_name)
        self.step_add, step_add = self.step_card(2, "Or type theirs", None)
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

        self.sent_panel = self.holder()       # requests you sent that wait for an answer
        layout.addWidget(self.sent_panel)

        # Crews
        self.crews_part = QWidget()
        crews = QVBoxLayout(self.crews_part)
        crews.setContentsMargins(0, 8, 0, 0)
        crews.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label("Crews", "section"))
        top.addWidget(hint(ABOUT_CREWS))
        top.addStretch(1)
        self.join_code = small(button("Join with a code", self.join_crew, "secondary", "Key"))
        self.new_crew = small(button("Start a crew", self.start_crew, "secondary", "Plus"))
        top.addWidget(self.join_code)
        top.addWidget(self.new_crew)
        crews.addLayout(top)
        self.crews_panel = self.holder()
        crews.addWidget(self.crews_panel)
        set_shown(self.crews_panel, True)
        layout.addWidget(self.crews_part)

        self.blocked_button = small(button("Blocked", self.open_blocked, "ghost", "Shield"))
        self.blocked_button.hide()
        layout.addWidget(self.blocked_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        self.panels = {"requests": self.requests_panel, "sent": self.sent_panel, "crews": self.crews_panel}
        feed = self.feed
        if feed is not None:
            # Every finished read of friends (10-45 s) and every presence change: drawn once nothing moves on
            # screen (20 Dec: a reply landing in a fold or a slide redrew the page in the middle of it).
            import shiboken6
            from ..frame_clock import when_idle
            feed.changed.connect(lambda: when_idle(("friends render", id(self)),
                                                   lambda: shiboken6.isValid(self) and self.redraw()))
        if hasattr(getattr(ctx, "hosting", None), "changed"):
            ctx.hosting.changed.connect(self.visit_changed)
        self.later.changed.connect(self.redraw)   # with self's life: Qt drops it with the page
        self.redraw(force=True)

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
        words.addWidget(label(title, "row-title", wrap=True))   # a small window: two lines, never "Give them your…"
        name_line = OneLine(line or "", "person-line")   # (your username)
        set_shown(name_line, line is not None)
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
        """Worlds you may invite to: the ones you created. sharever.app refuses an invite from anyone else."""
        try:
            from .common import WORLDS
            web = self.ctx.window.views[WORLDS].web
            return [(w.get("worldId"), w.get("name") or "World") for w in web.worlds
                    if w.get("role") == "owner" and w.get("worldId")]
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
            if not feed.blocked_loaded and not feed.gate():
                feed.read_blocked()   # once: whether there is anybody behind Blocked
            self.read_members()
        self.redraw()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self.seen)

    def seen(self):
        """The requests stand on top of the page: on screen is seen."""
        if self.isVisible() and self.feed is not None and not self.requests_panel.isHidden():
            self.feed.mark_seen()

    def prepare(self):
        """Build and lay out the page ahead while it is not on screen (the pointer on Friends in the sidebar, or
        Connect idle), so opening it only shows it. Kept: only what changed is built again later."""
        if self.isVisible():
            return False
        self.redraw()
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

    def shown_people(self, people, kind="friend"):
        """``people`` without the ones that wait for their Undo or were just taken away."""
        if kind == "friend":
            return tuple(p for p in people if not self.later.hides(("friend", p.user_id)))
        return tuple(p for p in people if not self.later.hides(("request", self.request_key(p)), ("friend", p.user_id)))

    def redraw(self, force=False):
        feed = self.feed
        gate = "Friends aren’t in this build yet." if feed is None else feed.gate()
        loaded = feed is not None and feed.loaded
        if loaded:
            lists = feed.friends
            self.later.listed("friend", {(p.user_id,) for p in (*lists.friends, *lists.incoming, *lists.outgoing)})
            self.later.listed("request", {(self.request_key(p),) for p in (*lists.incoming, *lists.outgoing)})
            self.later.listed("crew", {(crew.crew_id,) for crew in feed.crews})
        people = self.shown_people(feed.friends.friends) if feed is not None else ()
        incoming = self.shown_people(feed.friends.incoming, "request") if feed is not None else ()
        outgoing = self.shown_people(feed.friends.outgoing, "request") if feed is not None else ()
        handle = feed.my_handle() if feed is not None else ""
        # Header
        self.eyebrow.setText("" if not loaded or feed.unsure() else f"{online_count(people)} OF {len(people)} ONLINE" if people
                             else "")
        self.add.setEnabled(not gate)
        set_shown(self.copy_name, bool(handle))
        self.step_name.setText(handle)
        self.age.setText(feed.age_text() if feed is not None and loaded else "")
        # Gate, loading, error
        quiet = gate or ("" if loaded else (feed.error or "Loading your friends…"))
        set_shown(self.quiet, bool(quiet))
        self.quiet_text.setText(quiet)
        set_shown(self.quiet_action, bool(gate) and feed is not None and not (feed.social.linked or feed.social.lost))
        show = not quiet
        set_shown(self.friends_panel, show)
        if not show:
            for part in (self.requests_panel, self.sent_panel, self.crews_part, self.blocked_button):
                set_shown(part, False)
            return
        # A handful of friends needs no search; while something is typed the field stays.
        searchable = len(people) >= FILTER_FROM or bool(self.filter.text())
        set_shown(self.filter, searchable)
        query = self.filter.text()
        # Friends
        groups = grouped(people, query)
        visible = {p.user_id: p for members in groups.values() for p in members}
        self.can_invite = bool(self.my_worlds())
        self.board.set_people(visible)
        set_shown(self.board, bool(visible))
        set_shown(self.empty, not people and not incoming and not outgoing)
        # One search for the whole page: only what it finds stays, and it says so when that is nothing at all.
        crews_found = [crew for crew in self.crews() if not self.later.hides(("crew", crew.crew_id))
                       and crew_matches(crew, query)]
        found = visible or crews_found or [p for p in (*incoming, *outgoing) if person_matches(p, query)]
        searched = bool(query.strip())
        set_shown(self.no_match, searched and not found)
        set_shown(self.add_typed, searched and not visible)
        self.no_match.setText(f"Nobody and no crew matches “{query.strip()}”." if searched else "")
        set_shown(self.crews_part, not searched or bool(crews_found))
        self.render_part("requests", (incoming, query), self.build_requests, force, bool(incoming))
        self.render_part("sent", (outgoing, query, feed.parity), self.build_sent, force, bool(outgoing))
        crews_key = (self.crews(), people, handle, feed.host_opt_out(), feed.parity, self.leaving_state(), query,
                     self.later.refs())
        self.render_part("crews", crews_key, self.build_crews, force)
        mine = any(not self.later.hides(("crew", crew.crew_id)) for crew in self.crews())
        set_shown(self.new_crew, feed.parity and mine)   # with none yet they are the two pictures below
        set_shown(self.join_code, mine or not feed.parity)
        set_shown(self.blocked_button, bool(feed.blocked))
        self.blocked_button.setText(f"Blocked · {len(feed.blocked)}")
        self.seen()

    def render_part(self, key, signature, build, force, shown=True):
        panel = self.panels[key]
        if force or self.signatures.get(key) != signature:
            self.signatures[key] = signature
            with still(self):
                self.clear(panel)
                try:
                    build(panel.layout())
                except Exception:   # noqa: BLE001 - one part that can't draw doesn't take the page down
                    log.exception("A Friends part couldn't draw")
                set_shown(panel, shown and panel.layout().count() > 0)
        else:
            set_shown(panel, shown and panel.layout().count() > 0)

    def show_tab(self, key):
        """Bring a part of the page in view: "friends", "requests" or "crews"."""
        if key not in PARTS:
            return
        self.tab = key
        self.redraw()
        QTimer.singleShot(0, self, lambda: self.bring(self.crews_part) if key == "crews" else self.bring(None))

    def bring(self, part):
        """Scroll the page so that ``part`` starts near its top; None: the top of the page."""
        area = self.scroll_area()
        if area is None or not self.isVisible():
            return
        from PySide6.QtCore import QPoint
        bar = area.verticalScrollBar()
        bar.setValue(0 if part is None else max(0, part.mapTo(area.widget(), QPoint(0, 0)).y() - 24))

    def scroll_area(self):
        area = self.parentWidget()
        while area is not None and not hasattr(area, "ensureWidgetVisible"):
            area = area.parentWidget()
        return area

    def build_requests(self, box):
        people = self.shown_people(self.feed.friends.incoming, "request")
        people = [p for p in people if person_matches(p, self.filter.text())]
        for person in people:
            widget, layout = card(spacing=0, margins=(20, 8, 14, 8))
            row, buttons = person_row(person, person.label, "Wants to be friends · "
                                      + with_handle(person, ago(person.created_at)), None, 40)
            buttons.addWidget(small(button("No thanks", lambda checked=False, p=person: self.respond(p, False),
                                           "secondary")))
            buttons.addWidget(small(button("Accept", lambda checked=False, p=person: self.respond(p, True), "primary",
                                           "Check")))
            layout.addWidget(row)
            box.addWidget(widget)

    def build_sent(self, box):
        people = self.shown_people(self.feed.friends.outgoing, "request")
        people = [p for p in people if person_matches(p, self.filter.text())]
        self.sent_rows = {}
        if not people:
            return
        tiles = EvenTiles(least=PeopleBoard.LEAST, most=PeopleBoard.MOST)
        for person in people:
            widget, layout = card(spacing=0, margins=(15, 9, 9, 9))
            row, buttons = person_row(person, person.label, "Waiting", None, 42)
            self.sent_rows[self.request_key(person)] = widget
            if CAN_CANCEL_REQUEST and self.feed.parity:
                cancel = small(button("Cancel", lambda checked=False, p=person: self.cancel(p), "ghost"))
                cancel.setAccessibleName(f"Cancel your request to {person.label}")
                buttons.addWidget(cancel)
            layout.addWidget(row)
            tiles.add(widget)
        box.addWidget(tiles)

    def fold_crew(self, crew, members, chevron):
        """Show or hide a crew's members (300 ms, like every fold)."""
        shut = crew.crew_id in self.open_crews
        self.tab = "crews"
        (self.open_crews.discard if shut else self.open_crews.add)(crew.crew_id)
        Reveal.of(members).set_open(not shut)
        chevron.setAccessibleName(("Show" if shut else "Hide") + f" {crew.name}’s members")

    def show_crew(self, crew_id):
        """This crew in view with its members, lit for a moment ("Open <crew>" on one of its worlds)."""
        if self.filter.text():
            self.filter.clear()   # an older search must not hide it
        self.tab = "crews"
        self.open_crews.add(crew_id)
        self.redraw(force=True)

        lit, until = [None], time.monotonic() + SHOW_FOR

        def show():
            # The answer of a refresh may draw the crews again meanwhile: the new row is lit then.
            found, window = self.crew_cards.get(crew_id), self.window()
            if not self.isVisible():
                return   # on another page already
            if time.monotonic() < until:
                QTimer.singleShot(150, self, show)
            if found is None or found is lit[0] or not hasattr(window, "light_up"):
                return
            lit[0] = found
            area = self.scroll_area()
            if area is not None:
                area.ensureWidgetVisible(found, 0, 48)
            window.light_up(found)

        QTimer.singleShot(0, self, show)   # once the page has laid its rows out

    def build_crews(self, box):
        feed = self.feed
        self.crew_cards, self.host_switch = {}, None
        friends = {p.user_id: p for p in feed.friends.friends}
        crews = [crew for crew in self.crews() if not self.later.hides(("crew", crew.crew_id))
                 and crew_matches(crew, self.filter.text())]
        if not crews:
            if not self.filter.text() and feed.parity:   # nobody's crew yet: the two ways in, as pictures
                box.addWidget(EvenTiles((PictureChoice("Start a crew", "Plus", "crew-start", self.start_crew),
                                         PictureChoice("Join with a code", "Key", "crew-join", self.join_crew)),
                                        least=250, most=2))
            elif not self.filter.text():
                box.addWidget(label("No crews yet.", "muted"))
            return
        for crew in crews:
            box.addWidget(self.crew_row(crew, friends))
        # Your own setting: whether your PCs host crew worlds (presence/set hostOptOut, inverted).
        opt_out = feed.host_opt_out()
        if opt_out is not None:
            line, inside = card(spacing=0, margins=(20, 14, 20, 14))
            row = QHBoxLayout()
            row.setSpacing(14)
            inside.addLayout(row)
            row.addWidget(IconTile("Hosting", 36))
            row.addWidget(hinted(HOST_TITLE, HOST_LINE, "row-title"), 1, Qt.AlignmentFlag.AlignVCenter)
            switch = Toggle(HOST_TITLE)
            switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            switch.setChecked(not opt_out)
            switch.toggled.connect(lambda on, s=switch: self.set_can_host(on, s))
            self.host_switch = switch
            row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
            box.addWidget(line)

    def crew_row(self, crew, friends):
        """A crew: who it is and who can host. A press anywhere on it shows its members."""
        feed = self.feed
        widget, layout = card(spacing=0, margins=(1, 1, 1, 1))
        self.crew_cards[crew.crew_id] = widget
        crew_top = RowHeader()
        crew_top.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        top = QHBoxLayout(crew_top)
        top.setContentsMargins(13, 13, 11, 13)
        top.setSpacing(16)
        places = (map_of(self.ctx, world_id) for world_id, _n in crew.worlds)
        top.addWidget(CrewPicture(next((place for place in places if place), "")))
        words = QVBoxLayout()
        words.setSpacing(6)
        name = OneLine(crew.name, "row-heading")
        name.setProperty("elides", True)
        words.addStretch(1)
        words.addWidget(name)
        who = QHBoxLayout()
        who.setSpacing(10)
        who.addWidget(Faces(crew.members))
        hosts = hosts_text(crew).partition(" · ")[2]
        who.addWidget(FitLine("person-line", hosts, hosts.replace("Any of you", "All")), 1)
        words.addLayout(who)
        words.addStretch(1)
        waiting = self.leaving_key(crew)
        if waiting:   # the leave waits for a save to go back: said on the row, with the way back beside it
            for line in self.ctx.leaving.words(waiting):
                if line:
                    words.addWidget(label(line, "warning-small", wrap=True))
        top.addLayout(words, 1)
        if waiting:
            from .save_first import DECIDE, quiet
            stay_here = quiet(button(DECIDE, lambda checked=False, c=crew: self.leave(c), "secondary", "SignOut"))
            stay_here.setProperty("scale", "small")
            stay_here.setAccessibleName(f"{DECIDE}: {crew.name}")
            top.addWidget(stay_here, 0, Qt.AlignmentFlag.AlignVCenter)
        if crew.role == "owner" and feed.parity:
            copy = small(button("Copy invite code", lambda checked=False, c=crew: self.copy_crew_code(c), "secondary",
                                "Copy"))
            copy.setAccessibleName(f"Copy the invite code of {crew.name}")
            top.addWidget(copy, 0, Qt.AlignmentFlag.AlignVCenter)
        if feed.parity:
            more = more_button(crew.name)
            menu = more_menu(more)
            if crew.role == "owner":
                menu.addAction(icon("Trash", "secondary", 16), "Delete crew").triggered.connect(
                    lambda checked=False, c=crew: self.delete_crew(c))
            else:
                menu.addAction(icon("SignOut", "secondary", 16), "Leave crew").triggered.connect(
                    lambda checked=False, c=crew: self.leave(c))
            top.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        is_open = crew.crew_id in self.open_crews
        chevron = button("", None, "ghost")
        square_icon(chevron, 30)
        chevron.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        chevron.setIcon(chevron_icon(90 if is_open else 0))
        chevron.setAccessibleName(("Hide" if is_open else "Show") + f" {crew.name}’s members")
        top.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(crew_top)
        members = QWidget()
        members.setObjectName("crew-members")
        member_box = QVBoxLayout(members)
        member_box.setContentsMargins(20, 6, 12, 14)
        member_box.setSpacing(0)
        faces = EvenTiles(least=PeopleBoard.LEAST - 24, most=PeopleBoard.MOST, gap=12)
        member_box.addWidget(faces)
        shown = [member for member in crew.members if not self.later.hides(("member", crew.crew_id, member.user_id))]
        for member in shown:
            faces.add(self.member_row(crew, member, friends.get(member.user_id)))
        layout.addWidget(members)
        reveal = Reveal.of(members)
        if not is_open:
            reveal.set_open(False, animate=False)
        reveal.progress.connect(lambda value, c=chevron: c.setIcon(chevron_icon(90 * value)))
        chevron.clicked.connect(lambda checked=False, c=crew, m=members, b=chevron: self.fold_crew(c, m, b))
        crew_top.clicked.connect(lambda c=crew, m=members, b=chevron: self.fold_crew(c, m, b))
        crew_top.click = crew_top.clicked.emit   # a guide's light presses what it shows
        crew_top.setAccessibleName(f"{crew.name}: show or hide its members")
        widget.crew_header, widget.crew_members, widget.crew_chevron = crew_top, members, chevron
        return widget

    def member_row(self, crew, member, friend):
        me = self.feed.is_me(member)
        if me:
            online, line = True, ""   # the dot says it
        elif friend is not None:
            seen = friend.presence
            online = seen.seen_online if seen else None
            line = status_text(friend) if seen and tells(friend) else ""
        else:
            online, line = None, ""
        row, right = person_row(member, f"{member.label} (you)" if me else member.label, line, online, 36)
        if member.role == "owner":
            right.addWidget(label("Owner", "tag"), 0, Qt.AlignmentFlag.AlignVCenter)
        elif crew.role == "owner" and not me and self.feed.parity:
            more = more_button(member.label)
            more_menu(more).addAction(icon("Close", "secondary", 16), "Remove from crew").triggered.connect(
                lambda checked=False, c=crew, p=member: self.kick(c, p))
            right.addWidget(more)
        return row

    def open_blocked(self):
        BlockedDialog(self.window(), self).exec()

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
            menu.addAction(icon("Close", "secondary", 16), "Remove friend").triggered.connect(
                lambda checked=False: self.remove(person))
            menu.addAction(icon("Shield", "secondary", 16), "Block").triggered.connect(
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
            self.toast("Name copied", "Send it to a friend. They type it in Add friend.", "success")

    def copy_crew_code(self, crew):
        def done(code, error, kind):
            if error:
                self.report(error, kind)
            elif code:
                copy_text(code)
                self.toast("Invite code copied", f"Send it to a friend you want in {crew.name}.", "success")

        if not self.feed.crew_code(crew, done):
            self.toast(error_text("forbidden"), "", "error")

    visit = ""

    def visit_changed(self):
        """This PC went into a friend's world, or left it: Join goes from its row, or comes back."""
        from .network import in_world
        now = in_world(self.ctx)
        if now != self.visit:
            self.visit = now
            for row in self.findChildren(FriendCard):
                row.set_person(row.person)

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

    def settled(self, entry):
        """How sharever.app answered something that waited for its Undo: an error is said, and it is back."""
        def done(_result, error, code):
            entry.finish(not error)
            self.report(error, code)
        return done

    def one_step(self, refs, title, body, call):
        """``call(done)`` once Undo is over; people and crews are also sent when Connect closes meanwhile."""
        def send(entry):
            if call(self.settled(entry)) is False:
                entry.finish(False)
        return self.later.add(refs, title, body, send, at_quit=True)

    def shares_worlds(self, person):
        """False only when surely no world is shared with them."""
        ask = getattr(self.feed, "shared_worlds", None)
        shared = ask(person, [w for w, _n in self.all_worlds()]) if callable(ask) else None
        return shared is None or bool(shared[0]) or not shared[1]

    def remove(self, person):
        self.one_step([("friend", person.user_id)], f"{person.label} removed",
                      ENDS_SHARED if self.shares_worlds(person) else "",
                      lambda done: self.feed.remove_friend(person, done))

    def block(self, person):
        self.one_step([("friend", person.user_id)], f"{person.label} blocked", "They can’t find you any more.",
                      lambda done: self.feed.block(person, done))

    def respond(self, person, accept):
        if not accept:
            decline(self.ctx, self.feed, person)
            return

        def done(_result, error, code):
            if error:
                self.report(error, code)
            else:
                self.toast(f"You’re now friends with {person.label}.", "", "success")
        self.feed.respond(person, accept, done)

    @staticmethod
    def request_key(person):
        return person.request_id or person.user_id

    def cancel(self, person):
        """Take back a request you sent: once it's done the row fades out (140 ms). They can be asked again."""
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
            self.later.gone[("request", key)] = self.later.now() + GONE_FOR
            self.redraw()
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

    def leave(self, crew, through=False):
        """Leave a crew. With the newest save of one of its worlds on this PC, the dialog offers to send it or keep a
        copy with the same press (0.5.3). ``through``: asked for on the page of one of its worlds."""
        from .save_first import STAY_CREW, decide_first, stay
        key = self.leaving_key(crew)
        if key:   # the leave waits for a save already: show it, with Stay in the crew
            if stay(self.window(), self.ctx, key, crew.name, STAY_CREW):
                self.redraw(force=True)
            return
        worlds = self.worlds_of(crew)
        decide_first(self.ctx, worlds, lambda where: self.leave_or_first_ask(crew, worlds, where, through))

    def leave_or_first_ask(self, crew, worlds, where, through):
        """One press, then Undo, when every newest save of the crew's worlds is surely safe elsewhere. Else the
        question, with the way to send the save."""
        from .save_first import all_safe, decide_first, held_back, leave_or_ask
        whole = getattr(getattr(self.feed, "social", None), "crews_whole", True) is not False
        if not whole or worlds and not all_safe(where, worlds):
            self.ask_leave(crew, worlds, where, through)
            return
        yours = own_worlds(self.ctx)
        gone = [name for world_id, name in worlds if str(world_id).lower() not in yours]
        refs = [world_ref(world_id) for world_id, _name in worlds if str(world_id).lower() not in yours]

        def send(entry):
            def again():   # a save here is newer now, or one of its worlds started
                entry.finish(False)
                now = self.worlds_of(crew)
                decide_first(self.ctx, now, lambda found: self.ask_leave(crew, now, found, through))

            def left(_result, error, code):
                if code == SAVE_HERE:
                    again()
                    return
                entry.finish(not error)
                self.report(error, code)
                if not error:
                    self.reload_worlds()

            leave_or_ask(self.ctx, self.worlds_of(crew), {},
                         lambda: self.feed.leave_crew(crew, left, held_back(self.ctx, {})) is not False
                         or entry.finish(False), again)

        body = f"{len(gone)} worlds leave your list too." if len(gone) > 1 else \
            f"{gone[0] or 'Its world'} leaves your list too." if gone else ""
        self.later.add([("crew", crew.crew_id), *refs], f"You left {crew.name}", body, send, at_quit=True)

    def worlds_of(self, crew):
        """[(world id, name)] of ``crew``: the ones its card showed and any that came since."""
        found = {str(world_id).lower(): name for world_id, name in crew.worlds}
        for now in getattr(self.feed, "crews", None) or ():
            if now.crew_id == crew.crew_id:
                found.update({str(world_id).lower(): name for world_id, name in now.worlds})
        return list(found.items())

    def ask_leave(self, crew, worlds, where, through=False):
        from .. import save_guard
        from .save_first import LeaveCrewDialog, decide_first, held_back, leave_or_ask, listed, open_running
        copies = getattr(self.ctx, "crew", None)   # this PC's save copies (CrewHosting)
        risky = [(world_id, name) for world_id, name in worlds if world_id not in where or not where[world_id].safe]
        yours = own_worlds(self.ctx)
        gone, stays = ([w for w in worlds if (str(w[0]).lower() in yours) is own] for own in (False, True))
        names = [name for _world_id, name in gone if name]
        goes = "Its world goes" if len(gone) == 1 else f"Its {len(gone)} worlds go"
        if 0 < len(names) == len(gone) <= 3:   # by name while that stays one short sentence
            goes = f"{listed(names)} {'goes' if len(names) == 1 else 'go'}"
        detail = f"You’re in this world through {crew.name}. " if through else ""
        detail += f"{goes} from your list. " if gone else ""
        detail += (f"Your own {'world stays' if len(stays) == 1 else 'worlds stay'} in it. " if gone else
                   f"Your own {'world stays' if len(stays) == 1 else 'worlds stay'} in your list. ") if stays else ""
        detail += "You can join again with an invite code."
        if getattr(getattr(self.feed, "social", None), "crews_whole", True) is False:
            detail += " Connect couldn’t read every world of this crew, so it can’t check all of its saves."
        dialog = LeaveCrewDialog(self.window(), crew.name, detail, self.ctx, risky,
                                 next(((world_id, name) for world_id, name in worlds
                                       if save_guard.running_here(copies, world_id)), None), where)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        if dialog.outcome == "open":
            open_running(self.ctx, self, dialog)
            return
        accepted = dialog.accepted_saves()

        def again():   # a newer save, or a world of it started, since the dialog said what is here
            now = self.worlds_of(crew)
            decide_first(self.ctx, now, lambda found: self.ask_leave(crew, now, found, through))

        def left(_result, error, code):
            again() if code == SAVE_HERE else self.report(error, code)

        leave_or_ask(self.ctx, self.worlds_of(crew), accepted,
                     lambda: self.feed.leave_crew(crew, left, held_back(self.ctx, accepted)), again)

    def delete_crew(self, crew):
        """Delete your own crew, for all its members: one press, then Undo. While a world of it runs, or when a
        member's PC may have the only newest save of a world of yours, it is asked first (crew_delete)."""
        from .crew_delete import look
        client, copies = self.feed.social.client, getattr(self.ctx, "crew", None)

        def looked(found):
            if found is None or found.running or found.risky:
                if self.window().isVisible():   # closed while Connect looked: no question over nothing
                    self.ask_delete_crew(crew)
                return
            refs = [("crew", crew.crew_id), *(world_ref(world_id) for world_id, _name in found.others)]
            self.later.add(refs, f"{crew.name} deleted", "Your worlds stay yours." if found.own else "",
                           lambda entry: self.send_delete_crew(crew, entry), at_quit=True)

        soon(self, ("delete crew", crew.crew_id), lambda: look(client, copies, crew), looked)

    def send_delete_crew(self, crew, entry=None, unsure=False, body=None):
        from .crew_delete import runs_now
        copies = getattr(self.ctx, "crew", None)

        def deleted(_result, error, code):
            if entry is not None:
                entry.finish(not error)
            if error:
                self.report(error, code)
                return
            if entry is None:
                self.toast(f"{crew.name} is deleted", body or "", "success")
            self.reload_worlds()

        if self.feed.delete_crew(crew, deleted, lambda asked: runs_now(asked, copies, crew, unsure)) is False \
                and entry is not None:
            entry.finish(False)

    def ask_delete_crew(self, crew):
        from .crew_delete import DeleteCrewDialog, look
        client, copies = self.feed.social.client, getattr(self.ctx, "crew", None)
        dialog = DeleteCrewDialog(self.window(), crew.name, lambda: look(client, copies, crew))
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        if dialog.outcome == "get":
            self.get_save(*dialog.get_world)
            return
        unsure = dialog.found is None
        own = not unsure and bool(dialog.found.own)
        self.send_delete_crew(crew, None, unsure,
                              "Your worlds from it show “Only you” under Who can play now." if own else "")

    def reload_worlds(self):
        """The worlds may be others now: what was read a moment ago still names the crew."""
        web = self.web_worlds()
        if web is not None:
            web.loaded_at = 0.0
            web.refresh(load=True)

    def web_worlds(self):
        """The Worlds page's list from sharever.app, or None."""
        from .common import WORLDS
        views = getattr(self.window(), "views", None) or ()
        web = getattr(views[WORLDS], "web", None) if len(views) > WORLDS else None
        return web if callable(getattr(web, "refresh", None)) else None

    def get_save(self, world_id, name):
        """The world's page, with its newest save on its way to this PC."""
        from ..overlays import open_world
        web = self.web_worlds()
        world = next((w for w in getattr(web, "worlds", None) or ()
                      if str(w.get("worldId") or "").lower() == world_id), None)
        if world is None or not web.get_latest(world):
            self.toast("Try again in a moment", f"Connect can’t get the save of {name or 'this world'} right now.",
                       "info")
            return
        open_world(self.window(), world_id)

    def leaving_key(self, crew):
        """The key of this crew's leave that waits for a save to go back, or None."""
        leaving = getattr(self.ctx, "leaving", None)
        try:
            key = leaving.for_crew(crew.crew_id)[0] if leaving is not None else None
        except Exception:   # noqa: BLE001 - the card draws without it
            return None
        return key if isinstance(key, str) else None

    def leaving_state(self):
        """What the waiting crew leaves show now: the crews part is drawn again when it changes."""
        leaving = getattr(self.ctx, "leaving", None)
        try:
            return tuple(sorted((key,) + tuple(leaving.words(key)) for key in leaving.entries)) if leaving else ()
        except Exception:   # noqa: BLE001
            return ()

    def leaving_changed(self):
        self.redraw()

    def kick(self, crew, person):
        """Take someone out of your crew: one press, then Undo. Asked first while a world of the crew runs, or when a
        member's PC may have the only newest save of a world of yours."""
        from .crew_delete import look
        client, copies = self.feed.social.client, getattr(self.ctx, "crew", None)

        def go():
            self.one_step([("member", crew.crew_id, person.user_id)], f"{person.label} removed",
                          f"From {crew.name}. A new invite code lets them in again.",
                          lambda done: self.feed.kick(crew, person, done))

        def looked(found):
            if found is not None and not found.running and not found.risky:
                go()
            elif self.confirm(f"Remove {person.label} from {crew.name}?",
                              "A world of this crew may be running on their PC, or have its newest save there.",
                              "Remove from crew"):
                self.feed.kick(crew, person, lambda _r, error, code: self.report(error, code))

        if crew.worlds:
            soon(self, ("kick", crew.crew_id, person.user_id), lambda: look(client, copies, crew), looked)
        else:
            go()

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


class BlockedDialog(Dialog):
    """The players you blocked, each with Unblock."""

    def __init__(self, parent, view):
        super().__init__(parent, "Blocked players", confirm="Close", cancel=None, header_icon="Shield",
                         close_x=True, why=BLOCKING)
        self.view = view
        self.list = QWidget()
        self.rows = QVBoxLayout(self.list)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.body.addWidget(self.list)
        self.shown = None
        view.feed.changed.connect(self.fill)
        view.feed.read_blocked()
        self.fill()

    def fill(self):
        people = tuple(self.view.feed.blocked)
        if people == self.shown:
            return
        self.shown = people
        if not people and self.isVisible():
            self.accept()   # nobody left
            return
        self.view.clear(self.list)
        for index, person in enumerate(people):
            if index:
                self.rows.addWidget(divider())
            row, buttons = person_row(person, person.label, person.handle, None, 40)
            free = small(button("Unblock", None, "secondary"))
            free.clicked.connect(lambda checked=False, p=person, b=free: (b.setEnabled(False), self.unblock(p, b)))
            buttons.addWidget(free)
            self.rows.addWidget(row)
        if self.isVisible():
            self.fit()

    def unblock(self, person, control):
        def done(_result, error, code):
            self.view.report(error, code)
            if error:
                try:
                    control.setEnabled(True)
                except RuntimeError:   # the list was drawn again meanwhile
                    pass
        self.view.feed.unblock(person, done)


class JoinCrewDialog(Dialog):
    """Join with a code: 32 hex characters, checked before anything is sent."""

    def __init__(self, parent):
        super().__init__(parent, "Join with a code",
                         confirm="Join crew")
        from ..friends_feed import invite_code
        self.field = QLineEdit()
        self.field.setPlaceholderText("Paste the crew’s invite code")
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
        self.body.addWidget(label("Their Sharever name", "row-title"))
        self.field = QLineEdit()
        self.field.setAccessibleName("Their Sharever name")
        self.field.setMaxLength(40)
        self.body.addWidget(self.field)
        self.hint = label(SEARCH_HINT, "small", wrap=True)
        self.body.addWidget(self.hint)
        self.note = label("", "field-error", wrap=True)
        self.note.hide()
        self.body.addWidget(self.note)
        self.fix = button("Pick a name", self.choose_username, "secondary")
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
        give.addWidget(hinted("Or give them your name", "They type it here in Connect, and you get a request.",
                              "row-title"))
        line = QHBoxLayout()
        line.setSpacing(8)
        mine = OneLine(handle, "body")
        line.addWidget(mine, 1)
        self.copy = button("Copy", lambda: copy_text(handle), "secondary", "Copy")
        line.addWidget(self.copy)
        give.addLayout(line)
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

    @staticmethod
    def wanted(text):
        """The username to look for, or None. A username has no accents: "Dóra", typed out of habit, looks for dora."""
        return search_query(fold(text))

    def typing(self, text):
        self.note.hide()
        self.fix.hide()
        if self.wanted(text) != self.wanted(self.typed):   # the names on screen answer other words: gone now
            self.show_results([], text, quiet=True)
            if self.wanted(text) is not None and self.feed.parity:
                self.hint.setText(SEARCHING)
        self.timer.start()

    def search(self):
        self.timer.stop()
        typed = self.field.text().strip()
        self.typed = typed
        query = self.wanted(typed)
        if query is None:
            self.show_results([], typed, quiet=True)
            if len(typed.removeprefix("@")) >= 3:   # it can never be a username: say what one looks like
                self.say(CANT_BE)
            return False
        if not self.feed.parity:
            self.show_results([], typed, quiet=True)
            return False
        self.searches += 1
        asked = typed
        self.show_results([], typed, quiet=True)
        self.hint.setText(SEARCHING)
        return self.feed.search(query, lambda players, error: self.found(asked, players, error))

    def found(self, asked, players, error):
        if asked != self.field.text().strip():
            return   # the player typed on: a newer search follows
        if error:
            self.hint.setText(SEARCH_HINT)
            self.say(error)
            return
        self.show_results(players or [], asked)

    def say(self, text, fix=False):
        self.note.setText(text)
        self.note.show()
        set_shown(self.fix, fix)
        self.grow()

    def grow(self):
        """As tall as what it says now: a second line used to push the rows below into each other."""
        if self.isVisible():
            self.fit()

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
            row, right = person_row(person, person.label, person.handle, None, 40)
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
        self.grow()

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
        """The account's one name, in Settings (accounts made before 0.5.6 may have none yet)."""
        rows = getattr(getattr(self.ctx, "window", None), "sign_out_rows", lambda: None)()
        if rows is not None:
            rows.change_name()


def decline(ctx, feed, person):
    """Say no to a request: they aren't told, and Undo brings it back."""
    def send(entry):
        def done(_result, error, _code):
            entry.finish(not error)
            if error:
                ctx.toast(error, "", "error")
        if feed.respond(person, False, done) is False:
            entry.finish(False)
    return later(ctx).add([("request", FriendsView.request_key(person))], f"Request from {person.label} declined", "",
                          send, at_quit=True)


def request_toast(ctx, feed, person, window=None):
    """A friend request came in: a toast with Accept and Decline (8 s, waits under the pointer; the bell keeps
    it too). The same request never shows twice."""
    name = person.label

    def answer(accept):
        if not accept:
            decline(ctx, feed, person)
            return

        def done(_result, error, _code):
            if error:
                ctx.toast(error, "", "error")
            else:
                ctx.toast(f"You’re now friends with {name}.", "", "success")
        feed.respond(person, accept, done)

    tile = Avatar(person, 36)
    tile.set_online(None)   # not a friend yet: no presence dot
    return ctx.toast(f"{name} wants to be your friend", person.handle, "info",
                     [("Accept", lambda: answer(True)), ("No thanks", lambda: answer(False))],
                     lifetime=8000, in_ms=200, out_ms=140, tile=tile, key=person.request_id or None, primary=0)
