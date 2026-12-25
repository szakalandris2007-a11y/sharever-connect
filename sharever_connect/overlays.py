"""The window's two overlays from the Mossort plan (step 3): the bell's notification panel and Ctrl+K search.

Both only read what Connect already has: the notes its toasts and Windows notices said, the diagnostics
log, the worlds list, the Settings sections, your friends, the mods on this PC and in your lists, Help's
in-app places and problem codes. Nothing new is asked from sharever.app but where the pictures of the mods
found are (mod_pictures, once the typing rests); a search for help articles opens Help, which asks as it
always did. What matches, and how well, is matching.py's one rule.
"""

import logging
import re
import time

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from .plain_buttons import QPushButton
from .popover import Popover
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
    QWidgetAction,
)

from . import matching
from .components import Dot, TONES, button, divider, icon_pixmap, label, lay_out_now
from .theme import Scrim, Tween, blit, color, duration as duration_of, glyph_pixmap, styled_menu
from .views.common import FRIENDS, GAMES, HELP, HOME, HOSTING, MODS, SETTINGS, SUPPORT, WORLDS
from .views.note_pictures import NotePicture
from .views.picture_tiles import ScenePicture
from .painting import ends_painters
from .layouts import widget_at

log = logging.getLogger(__name__)

PANEL_WIDTH = 400
SEARCH_WIDTH = 640
EDGE = 22          # the search from the window's top, and at least from its sides
FIELD = 58         # its field and the line under it
PALETTE_ROW = 46   # one result
HEADING = 32
GROUP_MAX = 4
ANSWERS = 2        # of Help's own answers
WORLD_SETTINGS = "World settings"   # its heading names the world
# What each kind of result is listed under.
GROUPS = {"Do": "Do", "Report": "Help", "Code": "Help", "Place": "Help", "Answer": "Help", "Help": "Help", "Page": "Pages",
          "World": "Worlds", "Setting": "Settings", "ArkSetting": WORLD_SETTINGS, "Friend": "Friends", "Mod": "Mods",
          "List": "Mods"}
OWN = ("Page", "Setting", "ArkSetting", "Place")   # Connect's own things: their names are Connect's words
GUESS = matching.SPREAD + 0.5   # the likeliest world setting when only its longer text has the words
PICTURES_AFTER_MS = 250   # the found mods' pictures are asked for this long after the last key
CODE = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)+")


def ago(when, now=None):
    seconds = max(0, int((now or time.time()) - when))
    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} d ago"


# The bell -----------------------------------------------------------------------------------------
class NoteRow(QWidget):
    """One notification: its picture (a face, the world's map or a sign), the title and line, the time top right with
    the crimson unread dot under it, and the notice's own small button if it has one."""

    def __init__(self, note, unread, panel):
        super().__init__()
        when, title, body, tone, action = note[:5]
        self.resolved = len(note) > 6 and note[6] is True   # its condition is gone (notify.CONDITIONS)
        if self.resolved:
            tone, action = "success", None
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 10, 10)
        row.setSpacing(12)
        self.unread = unread
        self.picture = NotePicture(note[7] if len(note) > 7 else None, tone, note[5] if len(note) > 5 else "")
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(title, "row-title", wrap=True)
        words.addWidget(self.title)
        if body:
            words.addWidget(label(body, "small", wrap=True))
        if action:
            text, run = action
            control = button(text, lambda: (panel.close_menu(), run()), "secondary")
            control.setProperty("scale", "small")
            words.addSpacing(4)
            words.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(words, 1)
        side = QVBoxLayout()
        side.setSpacing(8)
        side.addWidget(label(f"Resolved · {ago(when)}" if self.resolved else ago(when), "small"), 0,
                       Qt.AlignmentFlag.AlignRight)
        self.dot = Dot("accent", 8)   # crimson: green reads as "online"
        self.dot.setVisible(unread)
        side.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignRight)
        side.addStretch()
        row.addLayout(side)

    def mark_read(self):
        self.unread = False
        self.dot.hide()


class NotesPanel:
    """The bell's panel (400 wide, on Mossort's popup surface): the newest notifications, "Mark all as read",
    a notice's own button inline, and one link to the activity log at the bottom."""

    def __init__(self, window, bell):
        self.window = window
        self.menu = Popover(bell, None, "notes", width=PANEL_WIDTH - 14 + 12)
        self.rows = []

    def close_menu(self):
        self.menu.close_popup()

    def mark_all_read(self):
        for row in self.rows:
            row.mark_read()
        self.mark.hide()

    def open_log(self):
        self.close_menu()
        opener = getattr(self.window, "open_activity_log", None)
        if opener is not None:
            opener()

    def build(self, notes, seen, activity=()):
        holder = QWidget()
        holder.setObjectName("notesList")
        column = QVBoxLayout(holder)
        column.setContentsMargins(8, 8, 8, 8)
        column.setSpacing(2)
        head = QHBoxLayout()
        head.setContentsMargins(10, 4, 4, 6)
        head.addWidget(label("Notifications", "menu-title"))
        head.addStretch()
        unread = max(0, len(notes) - seen)
        self.mark = button("Mark all as read", self.mark_all_read, "link")
        self.mark.setVisible(bool(unread))
        head.addWidget(self.mark)
        column.addLayout(head)
        if not notes:
            quiet = ScenePicture("notes-quiet", "Bell", 132, corners="all")
            quiet.say("All quiet")
            quiet.setAccessibleName("No notifications yet")
            column.addWidget(quiet)
        self.rows = [NoteRow(note, index < unread, self) for index, note in enumerate(notes[:6])]
        for index, note_row in enumerate(self.rows):
            if index == unread and index:   # what is new stands apart from what was seen
                earlier = label("Earlier", "small")
                earlier.setContentsMargins(10, 8, 0, 2)
                column.addWidget(earlier)
            column.addWidget(note_row)
        column.addSpacing(6)
        column.addWidget(divider())
        foot = QHBoxLayout()
        foot.setContentsMargins(4, 6, 4, 2)
        self.log_link = button("Open activity log", self.open_log, "link", "Activity")
        foot.addWidget(self.log_link)
        foot.addStretch()
        column.addLayout(foot)
        holder.setFixedWidth(PANEL_WIDTH - 14)
        self.menu.set_content(holder)
        self.holder = holder
        return holder

    def popup(self, _anchor=None):
        self.menu.open(align="right")


def window_menu(parent, name):
    from PySide6.QtWidgets import QMenu
    menu = QMenu(parent)
    menu.setObjectName(name)
    return menu


# Search ---------------------------------------------------------------------------------------------
class ElidedLabel(QLabel):
    """One line that ends in "…" when there isn't room, never cut mid-word at the edge."""

    def __init__(self, text, role):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", role)   # the role's font and colour, as every label gets them
        self.full = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        shown = self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, max(0, self.width()))
        if shown != self.text():
            self.setText(shown)


class Result(QPushButton):
    """One search result on one line: its picture, its name, and in grey on the right what helps to tell it apart (a
    world's map, a setting's value). The name comes first where both don't fit."""

    def __init__(self, glyph_name, title, line, kind, run):
        super().__init__()
        self.title_text, self.line_text, self.kind = title, line, kind
        self.run = run
        self.setObjectName("paletteRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(True)
        self.setAccessibleName(f"{title}. {line}" if line else title)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 14, 0)
        row.setSpacing(12)
        if glyph_name.startswith("world:"):   # a world: its own picture (round 2, step 9)
            from .components import Emblem
            mark = Emblem("", radius=8)
            mark.setFixedSize(32, 32)
            mark.show_world(glyph_name.split(":", 1)[1])
        elif glyph_name.startswith("mod:"):   # a mod: its Workshop picture, as in the lists
            from .views.mods_parts import ModTile
            mark = ModTile(glyph_name.split(":", 1)[1], 32)
        else:
            mark = QLabel()
            mark.setFixedSize(32, 32)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pixmap = glyph_pixmap(glyph_name, "text", 18)
            mark.setPixmap(pixmap if pixmap is not None else icon_pixmap(glyph_name, "text", 18))
        self.mark = mark
        self.name, self.side = ElidedLabel(title, "body"), ElidedLabel(line, "small")
        self.side.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.side.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        row.addWidget(mark)
        row.addWidget(self.name, 1)
        row.addWidget(self.side)
        for part in (mark, self.name, self.side):
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.side.setVisible(bool(line))
        self.setFixedHeight(PALETTE_ROW)

    def share(self, width):
        """The room of the two texts in a row ``width`` px wide: known before the row is ever laid out."""
        room = width - 12 - 32 - 12 - 14
        if self.line_text:
            room -= 12
            name = self.name.fontMetrics().horizontalAdvance(self.title_text) + 4
            side = self.side.fontMetrics().horizontalAdvance(self.line_text) + 4
            side = min(side, max(room - name, room // 3))
            self.side.setFixedWidth(max(0, side))


class Shade(Scrim):
    """The dark over the window behind the search. A press on it closes the search and presses nothing under it."""

    def __init__(self, host, close):
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.close_search = close

    def mousePressEvent(self, event):   # noqa: N802 - Qt's name
        event.accept()
        self.close_search()

    def wheelEvent(self, event):   # noqa: N802
        event.accept()   # the page under it stays where it is


PALETTE = """
QWidget#searchDrop { background: #1A1718; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 16px; }
QLineEdit#paletteField, QLineEdit#paletteField:hover, QLineEdit#paletteField:focus { background: transparent;
  border: 0; padding: 0; font-size: 16px; min-height: 56px; max-height: 56px; }
QFrame#paletteLine { background: rgba(255, 255, 255, 0.10); border: 0; }
QLabel#searchGroup { color: #A9A2A4; font-size: 13px; font-weight: 400; letter-spacing: 0; padding: 8px 12px 4px 12px; }
QWidget#searchList, QScrollArea#searchScroll, QScrollArea#searchScroll > QWidget > QWidget#searchList { background: transparent; border: 0; }
QPushButton#paletteRow { background: transparent; border: 0; border-radius: 10px; padding: 0; text-align: left;
  min-height: 46px; max-height: 46px; }
QPushButton#paletteRow:hover { background: rgba(255, 255, 255, 0.05); }
QPushButton#paletteRow:checked { background: rgba(255, 255, 255, 0.10); }
"""


class SearchDrop(QWidget):
    """Ctrl+K, or a press on the top bar's Search: one field over the darkened window that finds everything in Connect.
    Before anything is typed it offers what you do most (start or join a world, add a friend, make a world) and your
    worlds. Results come in groups, the one with the best match first, one line each. The first is lit, and Enter opens
    it; the arrow keys move the light. A group that has more than fits has Show all, which shows that group alone. Results on screen follow
    what Connect reads meanwhile (worlds, friends, lists). Esc, choosing a result or a press outside closes it.

    ``field`` is the top bar's Search: words put into it open the search with them."""

    closed = Signal()

    def __init__(self, window, field):
        super().__init__(window.centralWidget() or window)
        self.window_ = window
        self.field = field
        self.shade = None
        self.setObjectName("searchDrop")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(PALETTE)
        column = QVBoxLayout(self)
        column.setContentsMargins(1, 1, 1, 8)
        column.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(19, 0, 19, 0)
        top.setSpacing(14)
        glass = QLabel()
        glass.setFixedSize(18, 18)
        glass.setPixmap(icon_pixmap("Search", "text", 18))
        top.addWidget(glass)
        self.typed = QLineEdit()
        self.typed.setObjectName("paletteField")
        self.typed.setPlaceholderText("Worlds, friends, mods, settings, help")
        self.typed.setAccessibleName("Search Connect and help")
        top.addWidget(self.typed, 1)
        column.addLayout(top)
        line = QFrame()
        line.setObjectName("paletteLine")
        line.setFixedHeight(1)
        column.addWidget(line)
        self.list = QWidget()
        self.list.setObjectName("searchList")
        self.rows = QVBoxLayout(self.list)
        self.rows.setContentsMargins(8, 4, 8, 0)
        self.rows.setSpacing(0)
        self.scroll = QScrollArea()   # scrolls only for one group's whole list (Show all)
        self.scroll.setObjectName("searchScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.list)
        column.addWidget(self.scroll)
        self.only = None      # the group shown alone, whole
        self.results = []
        self.kept = {}        # (glyph, title, line, kind) -> its Result row, kept while it stays in the results
        self.shown_keys = None
        self.current = -1
        self.followed = []    # the signals that bring new things to find, joined at the first search
        self.pictures_soon = QTimer(self)   # the mods' pictures are asked for once the typing rests
        self.pictures_soon.setSingleShot(True)
        self.pictures_soon.setInterval(PICTURES_AFTER_MS)
        self.pictures_soon.timeout.connect(self.ask_pictures)
        self.hide()
        self.typed.textChanged.connect(self.typed_changed)
        self.typed.installEventFilter(self)
        field.textChanged.connect(self.words_in_the_bar)
        field.installEventFilter(self)
        self.parentWidget().installEventFilter(self)

    # The whole app's clicks are watched only while the search is open (a click outside closes it).
    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    # Opening and closing ----------------------------------------------------------------------
    def open(self, words=""):
        """Ctrl+K, or a press on the top bar's Search. Open already: the words are marked, to type over them."""
        if self.isHidden():
            self.only = None
            blocked = self.typed.blockSignals(True)
            self.typed.setText(words)
            self.typed.blockSignals(blocked)
            self.shade = Shade(self.parentWidget(), self.close_panel)
            self.stand_in(True)
            self.update_results(words)
        elif words:
            self.typed.setText(words)
        self.typed.setFocus(Qt.FocusReason.ShortcutFocusReason)
        if not words:
            self.typed.selectAll()

    def words_in_the_bar(self, words):
        """The top bar's field got words by itself (typed there, or put there): the search opens with them."""
        if words.strip():
            self.open(words)
        elif self.isVisible() and self.typed.text().strip():
            self.typed.clear()

    def typed_changed(self, words):
        if self.isVisible():
            self.only = None
            self.update_results(words)

    def stand_in(self, on):
        """The top bar's Search isn't drawn while this one is open: half of it stuck out behind the panel."""
        away = getattr(self.field, "set_away", None)
        if away is not None:
            away(on)

    def show_only(self, group):
        """One group's results, all of them (Show all); None: every group again, the best of each."""
        self.only = group
        self.update_results(self.typed.text())
        self.scroll.verticalScrollBar().setValue(0)
        self.typed.setFocus(Qt.FocusReason.OtherFocusReason)

    def close_panel(self, clear=True, at_once=False):
        """``at_once``: the dark goes without its fade, because another page is about to show."""
        was_open = self.isVisible()
        self.hide()
        shade, self.shade = self.shade, None
        if shade is not None and shiboken6.isValid(shade):
            if at_once:
                shade.hide()
                shade.deleteLater()
            else:
                shade.leave()
        for field in (self.field, self.typed):
            blocked = field.blockSignals(True)
            field.clear()
            field.blockSignals(blocked)
            field.clearFocus()
        self.stand_in(False)
        self.field.update()   # its "Ctrl+K" is back
        if was_open:
            self.closed.emit()

    def place(self):
        host = self.parentWidget()
        width = min(SEARCH_WIDTH, host.width() - 2 * EDGE)
        for result in self.results:
            result.share(width - 18)
        self.setFixedWidth(width)
        self.setFixedHeight(self.drop_height(width))
        self.move((host.width() - width) // 2, EDGE)

    def drop_height(self, width):
        """Added up from the rows (a button's own layout never reaches its size hint)."""
        margins = self.rows.contentsMargins()
        rows = [widget_at(self.rows, i) for i in range(self.rows.count())]
        total = 0
        for row in rows:
            if row is not None:
                inner = width - 2 - margins.left() - margins.right()
                height = row.heightForWidth(inner) if row.hasHeightForWidth() else -1
                total += max(row.minimumHeight(), row.sizeHint().height(), height)
        whole = FIELD + margins.top() + total + self.layout().contentsMargins().bottom()
        return min(whole, self.parentWidget().height() - 2 * EDGE) if self.only else whole

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.KeyPress and watched in (self.typed, self.field) and (
                self.isVisible() or event.key() == Qt.Key.Key_Escape):
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.close_panel()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.results:
                self.choose(self.results[max(0, self.current)])
                return True
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.results:
                step = 1 if key == Qt.Key.Key_Down else -1
                self.highlight((self.current + step) % len(self.results))
                return True
        elif watched is self.field and kind == QEvent.Type.MouseButtonPress:
            if not hasattr(self.field, "on_pill") or self.field.on_pill(event.position()):
                self.open()
                return True
        elif watched is self.parentWidget() and kind == QEvent.Type.Resize and self.isVisible():
            self.shown_keys = None   # another height has room for more or fewer
            self.update_results(self.typed.text())
        elif kind == QEvent.Type.MouseButtonPress and self.isVisible() and hasattr(event, "globalPosition"):
            point = event.globalPosition().toPoint()
            if not QRect(self.mapToGlobal(QPoint(0, 0)), self.size()).contains(point):
                self.close_panel()
                return True   # it only closes: what lies under the dark isn't pressed
        return False

    # Results ----------------------------------------------------------------------------------
    def follow(self):
        """Results on screen follow the worlds, friends and lists as they are read (joined once the pages exist)."""
        window = self.window_
        if self.followed or not hasattr(window, "views"):
            return
        ctx = window.ctx
        for source in (getattr(window.views[WORLDS], "web", None), ctx.hosting, getattr(ctx, "friends", None),
                       getattr(window.views[MODS], "model", None), getattr(ctx, "client_mods", None)):
            changed = getattr(source, "changed", None)
            if hasattr(changed, "connect"):
                changed.connect(self.look_again)
                self.followed.append(changed)
        # Your own lists are read when Mods opens; a search before that reads them itself and shows them then.
        mods = getattr(window.views[MODS], "model", None)
        if getattr(mods, "lists", {}).get("mine", ()) is None:
            mods.load("mine")

    def look_again(self, *_):
        if not self.isVisible():
            return
        from .frame_clock import when_idle   # a burst of news is one look, never inside a motion
        when_idle(("search results", id(self)), lambda: shiboken6.isValid(self) and self.isVisible() and
                  self.update_results(self.typed.text(), keep=True))

    def rows_that_fit(self, groups):
        """How many results the window has room for, headings kept."""
        room = self.parentWidget().height() - 2 * EDGE - FIELD - 12
        return max(4, int((room - HEADING * groups) // PALETTE_ROW))

    def grouped(self, query):
        """{group: ([its rows, best first], how many there are in all)}, the group with the best match first. When
        they don't all fit, the weakest go first; no group loses its best row."""
        groups = {}
        for result in find(self.window_, query):
            groups.setdefault(GROUPS.get(result[3], "Help"), []).append(result)
        count = {group: len(items) for group, items in groups.items()}
        if self.only in groups:
            return {self.only: (groups[self.only], count[self.only])}
        self.only = None
        shown = {group: items[:GROUP_MAX] if group != "Help" else items[:GROUP_MAX - 1] + items[-1:]
                 if len(items) >= GROUP_MAX else items for group, items in groups.items()}
        while sum(map(len, shown.values())) > self.rows_that_fit(len(shown)):
            longest = max(reversed(shown), key=lambda group: len(shown[group]))
            if len(shown[longest]) <= 1:
                break
            shown[longest] = shown[longest][:-1] if longest != "Help" else shown[longest][:-2] + shown[longest][-1:]
        return {group: (items, count[group]) for group, items in shown.items()}

    def heading(self, group, shown, count):
        """A group's name, and at the right "Show all 9" when it has more than shows, or the way back from there."""
        world = settings_world(self.window_) if group == WORLD_SETTINGS else None
        words = ElidedLabel(f"Settings of {world[1]}" if world else group, "small")
        words.setObjectName("searchGroup")
        words.setFixedHeight(HEADING)
        if group != self.only and (shown >= count or group in ("Help", "Do")):
            return words
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 14, 0)
        row.addWidget(words, 1)
        more = button("Back to all results" if group == self.only else f"Show all {count}",
                      lambda checked=False, to=None if group == self.only else group: self.show_only(to), "link")
        more.setObjectName("searchMore")
        more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        holder.setFixedHeight(HEADING)
        return holder

    def update_results(self, query, keep=False):
        """The results for ``query``. Rows that stay in the list are the same widgets, so the row under a
        resting pointer keeps its hover while you type; only what changed is built, and the search repaints
        once, with every row laid out (build13, the owner's video: typing "join" with the pointer on the first
        result made that row flicker between its normal look and a broken, washed-out one, every row being
        built again under the pointer at each key). ``keep``: the lit row stays lit (news came in, nothing was typed)."""
        self.follow()
        groups = self.grouped(query)
        nothing = bool(query.strip()) and all(kind in ("Help", "Report") for items, _count in groups.values()
                                              for _g, _t, _l, kind, _r in items)
        keys = (self.only, nothing and " ".join(query.split()), tuple(
            (group, count, tuple(result[:4] for result in items)) for group, (items, count) in groups.items()))
        if keys == self.shown_keys and self.isVisible():
            for items, _count in groups.values():   # the same rows: only what they run may differ
                for *key, run in items:
                    self.kept[tuple(key)].run = run
            return
        lit = self.results[self.current] if keep and 0 <= self.current < len(self.results) else None
        self.setUpdatesEnabled(False)
        try:
            old = self.kept
            self.kept = {}
            while self.rows.count():
                widget = widget_at(self.rows, 0)
                if widget is not None:
                    self.rows.removeWidget(widget)   # not takeAt: a kept row would keep its old item's height
                else:
                    self.rows.takeAt(0)
                if widget is not None and widget not in old.values():
                    widget.hide()   # gone now, not when Qt gets round to deleting it
                    widget.deleteLater()
            self.results = []
            if nothing:
                none = ElidedLabel(f"Nothing found for “{' '.join(query.split())}”", "body")
                none.setObjectName("searchNone")
                none.setContentsMargins(12, 0, 12, 0)
                none.setFixedHeight(PALETTE_ROW)
                self.rows.addWidget(none)
            for group, (items, count) in groups.items():
                if not nothing:
                    self.rows.addWidget(self.heading(group, len(items), count))
                for *key, run in items:
                    key = tuple(key)
                    result = old.pop(key, None)
                    if result is None:
                        result = Result(*key, run)
                        result.clicked.connect(lambda checked=False, r=result: self.choose(r))
                    result.run = run
                    self.kept[key] = result
                    self.rows.addWidget(result)
                    self.results.append(result)
            self.show_pictures()
            for result in old.values():   # rows that left the list
                result.hide()
                result.deleteLater()
            self.shown_keys = keys
            self.highlight(self.results.index(lit) if lit in self.results else 0)
            self.place()
            self.layout().activate()
            self.rows.activate()
            for index in range(self.rows.count()):
                widget = widget_at(self.rows, index)
                if widget is not None:
                    widget.show()
            if self.isHidden():
                self.show()
            self.raise_()
        finally:
            self.setUpdatesEnabled(True)

    def mod_tiles(self):
        """The mods' tiles that show no picture yet."""
        return [result.mark for result in self.results if result.kind == "Mod" and not result.mark.has_picture]

    def show_pictures(self):
        """The pictures already in memory, before the rows show; the others once the typing rests, so a word typed
        letter by letter is one lookup."""
        from . import mod_pictures
        for tile in self.mod_tiles():
            tile.show_picture(mod_pictures.shared().cached(tile.mod_id, tile.side, self.devicePixelRatioF()))
        if self.mod_tiles():
            self.pictures_soon.start()
        else:
            self.pictures_soon.stop()

    def ask_pictures(self):
        tiles = self.mod_tiles() if self.isVisible() else ()
        if tiles:
            from . import mod_pictures
            from .views.mods_parts import fill_pictures, learn_pictures
            pictures = mod_pictures.shared()
            learn_pictures(pictures, getattr(self.window_.ctx, "client_mods", None), [tile.mod_id for tile in tiles])
            fill_pictures(self, pictures, tiles)

    def highlight(self, index):
        self.current = index
        for position, result in enumerate(self.results):
            result.setChecked(position == index)
        if self.only and 0 <= index < len(self.results):
            self.scroll.ensureWidgetVisible(self.results[index], 0, HEADING)

    def choose(self, result):
        run = result.run
        self.close_panel(at_once=True)
        QTimer.singleShot(0, run)


class TopSearch(QLineEdit):
    """The top bar's search field at Mossort's top-bar size (build11 feedback: ours was oversized): 240 x 36,
    radius 8, a 14 px magnifier and 15 px words, like Mossort's "Search" (12 x 8 inside). While it is empty and
    not in use, "Ctrl+K" shows quietly at its right end (the owner, build12: say how to open it).

    A click anywhere outside it leaves it, like Esc (build12: once inside, there was no way out by mouse,
    because Connect's buttons take no focus).

    Only the visible pill takes the mouse: a press on the corners outside its radius goes to what is under it,
    and the I-beam shows only over the pill (it felt wider than it looked)."""

    WIDTH, COMPACT_WIDTH, HEIGHT, RADIUS = 240, 180, 36, 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topSearch")
        self.setPlaceholderText("Search")
        self.setAccessibleName("Search Connect and help")
        self.setAccessibleDescription("Ctrl+K")
        from PySide6.QtGui import QIcon
        self.addAction(QIcon(icon_pixmap("Search", "secondary", 14)), QLineEdit.ActionPosition.LeadingPosition)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setMouseTracking(True)
        # By a click or Ctrl+K only: as Tab's next stop it took the focus whenever a page's own field hid (22 Dec,
        # shot 04: a caret in Search after leaving Browse)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.watching = False

    KEYS = "Ctrl+K"
    away = False   # the open search stands in its place

    def set_away(self, away):
        self.away = away
        for glass in self.actions():   # the magnifier
            glass.setVisible(not away)
        self.update()

    def shows_keys(self):
        """"Ctrl+K" shows while the field is empty and not in use."""
        return not self.text() and not self.hasFocus()

    @ends_painters
    def paintEvent(self, event):
        if self.away:
            return
        super().paintEvent(event)
        if not self.shows_keys():
            return
        painter = QPainter(self)
        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(color("muted"))
        box = QRectF(self.rect()).adjusted(0, 0, -12, 0)
        painter.drawText(box, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), self.KEYS)
        painter.end()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if not self.watching:
            self.watching = True
            QApplication.instance().installEventFilter(self)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.watching:
            self.watching = False
            QApplication.instance().removeEventFilter(self)
        self.update()

    def eventFilter(self, watched, event):
        """While it has the focus: a press outside it, and outside its results, leaves it."""
        if event.type() == QEvent.Type.MouseButtonPress and hasattr(event, "globalPosition"):
            point = event.globalPosition().toPoint()
            drop = getattr(self.window(), "_search_drop", None)
            keep = [self] + ([drop] if drop is not None and drop.isVisible() else [])
            if not any(QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size()).contains(point) for widget in keep):
                if drop is not None:
                    drop.close_panel()
                self.clearFocus()
        return False

    def set_compact(self, compact):
        self.setFixedWidth(self.COMPACT_WIDTH if compact else self.WIDTH)

    def pill(self):
        from PySide6.QtGui import QPainterPath
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self.RADIUS, self.RADIUS)
        return path

    def on_pill(self, point):
        return self.pill().contains(QPointF(point))

    def mousePressEvent(self, event):
        if not self.on_pill(event.position()):
            event.ignore()   # outside the pill: not ours
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self.on_pill(event.position()):
            event.ignore()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if not event.buttons():
            self.setCursor(Qt.CursorShape.IBeamCursor if self.on_pill(event.position())
                           else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)


def find(window, query):
    """What Ctrl+K offers for ``query``: [(glyph, title, line, kind, run)], best first (matching.rank). Without words:
    what you do most, and your worlds."""
    typed = " ".join(query.split())
    if not typed:
        return [*first_actions(window), *first_worlds(window)]
    ranked = []   # (how well, result): equals stay in the order of the sources below
    # Problem codes (the warning bars' "Code: …"): look the code up in Help. Only as they are written, with their
    # "_": any two words ("scorched duo") used to count as a code and stood above the world of that name.
    code = typed.lower().replace(" ", "_")
    if CODE.fullmatch(code) and "_" in typed:
        ranked.append((-1, ("Alert", code, "Problem code", "Code",
                            lambda: window.open_help(code.replace("_", " "), code, "search"))))
    for source in (find_actions, find_worlds, find_pages, find_settings, find_ark_settings, find_friends, find_mods,
                   find_places, find_answers):
        try:
            ranked.extend(source(window, typed))
        except Exception:   # noqa: BLE001 - one page that can't be read never empties the search
            log.exception("The search couldn't look through %s", source.__name__)
    if any(place <= matching.SPREAD and result[3] in OWN for place, result in ranked):
        # "world" is in the text of settings that have nothing to do with it (Crosshair, Notifications): once a name
        # has the words, what only its longer text has is left out.
        ranked = [(place, result) for place, result in ranked if place not in (GUESS, matching.ANYWHERE)]
    found = [result for _place, result in sorted(ranked, key=lambda pair: pair[0])]
    found.append(("Help", f"Search Help for “{typed}”", "", "Help", lambda: window.open_help(typed, None, "search")))
    if len(found) == 1:   # nothing in Connect answers it: say so to the maker
        found.append(("Alert", "Report a problem", "", "Report", window.report_problem))
    return found


# What you can do ----------------------------------------------------------------------------------
def world_presses(window):
    """[(the words of its button, its name, what it does)]: every world Worlds shows that can be started or joined now,
    the one played last first. It is the card's own press, with every check and question of it."""
    if not hasattr(window, "views"):
        return []
    from .views import world_card
    view = window.views[WORLDS]
    if not hasattr(view, "rows_by_key"):
        return []
    rows, found = view.rows_by_key(), []
    for world_id, _picture, title, _map, _summary in in_order(window):
        key = card_key(view, world_id)
        words = world_card.words(window.ctx, getattr(rows.get(key), "action", None))
        if words.startswith(("Start", "Join")):
            words = "Join" if words.startswith("Join") else words.replace(" here", "")
            found.append((words, title, lambda k=key: world_card.go(view, k)))
    return found


def other_actions(window):
    """[(glyph, title, the words it is known under, what it does)]"""
    if not hasattr(window, "views"):
        return []

    def on(page, name):
        def run():
            window.open_view(page)
            getattr(window.views[page], name)()
        return run
    return [("UserPlus", "Add a friend", ("invite", "new friend"), on(FRIENDS, "open_add_friend")),
            ("Plus", "Make a new world", ("create a world", "new world", "add a world"), on(WORLDS, "open_create")),
            ("Alert", "Report a problem", ("bug", "broken", "feedback", "contact"), window.report_problem)]


def first_actions(window):
    for words, name, run in world_presses(window)[:GROUP_MAX - 1]:
        yield "Play", f"{words} {name}", "", "Do", run
    for glyph_name, title, _known, run in other_actions(window)[:2]:
        yield glyph_name, title, "", "Do", run


def first_worlds(window):
    from .views.state import map_name
    for world_id, picture, title, game_map, _summary in in_order(window):
        yield (f"world:{picture}", title, map_name(game_map) if game_map else "", "World",
               lambda w=world_id: open_world(window, w))


def find_actions(window, typed):
    for words, name, run in world_presses(window):
        title = f"{words} {name}"
        place = matching.rank(typed, title)
        if place is not None:
            if any(matching.fold(word).startswith(matching.fold(typed.split()[0])) for word in ("start", "join")):
                place = min(place, matching.STARTS)   # "join": what it does before what is called so
            yield place, ("Play", title, "", "Do", run)
    for glyph_name, title, known, run in other_actions(window):
        place = matching.rank(typed, title, known)
        if place is not None:
            yield place, (glyph_name, title, "", "Do", run)


# The pages of the sidebar: (page, name, glyph, other words)
PAGES = ((HOME, "Home", "Home", ()), (WORLDS, "Worlds", "Worlds", ("servers",)), (MODS, "Mods", "Puzzle", ("workshop",)),
         (FRIENDS, "Friends", "Users", ("crews", "requests")), (GAMES, "Games", "Games", ("roadmap", "vote")),
         (HELP, "Help", "Help", ()), (SETTINGS, "Settings", "Settings", ("options", "preferences")),
         (SUPPORT, "Support Sharever", "Heart", ("donate",)))


def find_pages(window, typed):
    for page, name, glyph_name, known in PAGES:
        place = matching.rank(typed, name, known)
        if place is not None and page in getattr(window, "nav", {}):
            yield place, (glyph_name, name, "", "Page", lambda p=page: window.open_view(p))


# A world's own settings ---------------------------------------------------------------------------
def settings_world(window):
    """(id, name, map, whether its server password can be set here) of the world whose settings the search looks
    through: the one whose page is open, else the one running or played last. Only a world of sharever.app: one kept
    on this PC alone has no settings to change in Connect. None without one."""
    from .views.worlds import uuid_key
    worlds = [entry for entry in in_order(window) if entry[4]]
    if worlds and window.stack.currentIndex() == HOSTING:
        here = uuid_key((getattr(window.views[HOSTING], "key", None) or ("", ""))[1])
        worlds.sort(key=lambda entry: uuid_key(entry[0]) != here)
    if not worlds:
        return None
    world_id, _picture, name, game_map, summary = worlds[0]
    return world_id, name, game_map, summary.get("role") == "owner" and hasattr(window.ctx.hosting, "world_access")


def find_ark_settings(window, typed):
    """ARK's settings, for one world; the value too, when its settings have been read."""
    world = settings_world(window)
    if world is None or len(typed) < 3:
        return
    from .settings_search import find_settings as search, other_words
    from .simple_settings import name_of
    from .views.world_settings import SECRET_KEYS, shared_catalog
    from .views.worlds import uuid_key
    items = [item for item in shared_catalog().form(world[2]) if item.key not in SECRET_KEYS]
    tab = getattr(window.views[HOSTING], "settings_tab", None)
    here = tab if tab is not None and uuid_key(getattr(tab, "world_id", None)) == uuid_key(
        world[0]) else None
    values = {**here.base, **here.edits} if here is not None and here.base else None
    from .views.server_password import KNOWN, TITLE
    place = matching.rank(typed, TITLE, KNOWN) if world[3] else None
    if place is not None:
        yield place, ("Lock", TITLE, "", "ArkSetting", lambda w=world[0]: open_server_password(window, w))
    known, hits = other_words(typed), []
    for index, item in enumerate(search(items, typed)):
        said = "" if values is None else setting_value(item, values)
        place = matching.rank(typed, name_of(item), (item.key,), item.help or "")
        # In the order the settings' own search gives; what it knows by another word is as good as a word in a name.
        text_only = place == matching.ANYWHERE and item.key not in known
        best = (GUESS if text_only else matching.SPREAD) if index == 0 else matching.OTHER
        place = best if place is None else min(place, best) if index == 0 or not text_only else place
        hits.append((place if place == matching.EXACT else max(place, matching.WORD), (
            "Settings", name_of(item), said, "ArkSetting", lambda k=item.key, w=world[0]: open_ark_setting(window, w, k))))
    if hits and hits[0][0] != GUESS:   # the likeliest one stands first ("tame": Taming speed), above names that begin so
        hits[0] = (min(place for place, _hit in hits), hits[0][1])
    yield from hits


def setting_value(item, values):
    """What a setting stands at, as its row shows it; "" where it is more than a word."""
    from .simple_settings import flipped
    from .views.settings_editor import start_value
    value = start_value(item, values)
    if item.type == "boolean":
        return "On" if bool(value) != flipped(item.key) else "Off"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value) if isinstance(value, (int, str)) and len(str(value)) < 16 else ""


def settings_tab(window, world_id):
    """The Settings tab of this world, on screen; None when its page couldn't be opened."""
    key = open_world(window, world_id)
    page = window.views[HOSTING]
    if key is None or getattr(page, "key", None) != key or window.stack.currentIndex() != HOSTING:
        return None
    page.show_tab("settings")
    return getattr(page, "settings_tab", None)


def open_ark_setting(window, world_id, setting):
    """The world's page with this one setting lit on its Settings tab."""
    tab = settings_tab(window, world_id)
    if tab is not None and hasattr(tab, "highlight_settings"):
        tab.highlight_settings((setting,))


def open_server_password(window, world_id):
    tab = settings_tab(window, world_id)
    if tab is not None and hasattr(tab, "show_password"):
        tab.show_password()


def find_places(window, typed):
    """Connect's own places (Help's in-app answers), as well as their own title answers; a place found only by the
    words it is known under comes after everything found by name."""
    from .views.help import in_app, take_me_there
    for title, line, page in in_app(typed, limit=GROUP_MAX - 1):
        place = matching.rank(typed, title)
        where = line.split(":")[0] if ":" in line else ""
        yield (matching.OTHER if place is None else place), (
            "Info", title, where if len(where) <= 48 else "", "Place",
            lambda t=title, p=page: take_me_there(window.ctx, t, p))


def find_answers(window, typed):
    """Help's own answers, without the internet. They stand after everything found by name, and one whose place in
    Connect is already listed is left out. A press opens Help with that answer open."""
    from .views.help import in_app
    from .views.help_answers import COVERED, find as answers
    listed = {COVERED.get(title) for title, *_ in in_app(typed, limit=GROUP_MAX - 1)}
    found = [article for article in answers(typed, limit=ANSWERS + len(listed)) if article.slug not in listed]
    for article in found[:ANSWERS]:
        yield matching.OTHER, ("Info", article.title, "", "Answer",
                               lambda article=article: open_answer(window, article))


def open_answer(window, article):
    """Help with ``article`` found and open."""
    window.open_help(article.title, None, "search")
    for row in window.views[HELP].result_rows:
        if getattr(row, "article", None) == article:
            row.set_expanded(True, animate=False)


def known_worlds(window):
    """Every world Worlds lists: [(id, picture key, title, map id, sharever.app's summary or None)]. One world is
    one entry (this PC's copy and sharever.app's row have the same id); two worlds with one name are two."""
    from .views.undo import hidden, world_ref
    from .views.worlds import uuid_key
    from .world_truth import named, shown_map
    hosting = window.ctx.hosting
    view = window.views[WORLDS] if hasattr(window, "views") else None
    web = getattr(view, "web", None)
    summaries = {uuid_key(world.get("worldId")): world for world in getattr(web, "worlds", ()) or ()}
    found, here = [], set()
    for world in tuple(getattr(hosting, "worlds", ()) or ()) + tuple(getattr(hosting, "web_worlds", ()) or ()):
        key = getattr(world, "key", None)
        if key in here:
            continue
        here.add(key)
        summary = summaries.get(uuid_key(key))
        found.append((key, key, getattr(named(world, summary), "title", "") or "",
                      shown_map(summary, getattr(world, "map", "") or ""), summary))
    for world in view.web_rows(here) if web is not None and hasattr(view, "web_rows") else ():
        found.append((uuid_key(world.get("worldId")), world.get("worldId"),
                      world.get("name") or world.get("title") or "", world.get("mapId") or world.get("map") or "", world))
    return [entry for entry in found if entry[0] and entry[2]
            and not hidden(window.ctx, world_ref(entry[0]))]   # one waiting for its Undo is off every list


def in_order(window):
    """known_worlds, the one running or starting here first, then the one played last, then the rest."""
    from .views.worlds import uuid_key
    if not hasattr(window, "views"):
        return []
    ctx, page = window.ctx, window.views[WORLDS]
    view = getattr(ctx, "view", None)
    running = getattr(getattr(view, "evidence", None), "world", None) if getattr(view, "running", False) else None
    starting = page.starting_key() if hasattr(page, "starting_key") else None
    now = {uuid_key(key) or key for key in (running, starting) if key}
    last = getattr(getattr(ctx, "ui", None), "last_world", None)
    return sorted(known_worlds(window), key=lambda entry: 0 if (uuid_key(entry[0]) or entry[0]) in now
                  else 1 if last and entry[2] == last else 2)


def card_key(view, world_id):
    """The key Worlds keeps this world's card under, or None while the card isn't shown."""
    from .views.worlds import uuid_key
    return next((key for key in view.rows_by_key()
                 if key[1] == world_id or uuid_key(key[1]) == (uuid_key(world_id) or None)), None)


def world_whose(summary):
    """What tells two worlds with one name apart: whose it is, and the PC that hosts it."""
    from .views.worlds import world_group
    if not summary:
        return "On this PC"
    whose = {"yours": "Yours", "friends": "A friend’s"}.get(world_group(summary)) or (
        f"Crew {summary['crewName']}" if summary.get("crewName") else "A crew’s")
    host = "on this PC" if summary.get("hostIsThisDevice") else f"on {summary['hostName']}" if summary.get(
        "hostName") else ""
    return " · ".join(part for part in (whose, host) if part)


def find_worlds(window, typed):
    from .views.state import map_name
    hits = []
    for world_id, picture, title, game_map, summary in known_worlds(window):
        crew = (summary or {}).get("crewName") or ""
        place = matching.rank(typed, title, (map_name(game_map) if game_map else "", game_map, crew))
        if place is not None:
            hits.append((place, world_id, picture, title, map_name(game_map) if game_map else "", summary))
    names = [matching.fold(hit[3]) for hit in hits]
    for place, world_id, picture, title, map_words, summary in hits:
        parts = [map_words]
        if names.count(matching.fold(title)) > 1:
            parts.append(world_whose(summary))
        yield place, (f"world:{picture}", title, " · ".join(part for part in parts if part), "World",
                      lambda w=world_id: open_world(window, w))


def find_settings(window, typed):
    if not hasattr(window, "views"):
        return
    from .components import SettingRow
    for row in window.views[SETTINGS].findChildren(SettingRow):
        if not shown_in_page(row, window.views[SETTINGS]):
            continue
        title, detail = row.title.text(), row.detail.text()
        place = matching.rank(typed, title, (), detail)
        if place is not None:
            yield place, ("Settings", title, "", "Setting", lambda r=row: open_setting(window, r))
    for words, line, page, widget in getattr(window.views[SETTINGS], "finds", ()):
        place = matching.rank(typed, words, (), line)
        if place is not None:
            yield place, ("Settings", words, "", "Setting", lambda p=page, w=widget: open_find(window, p, w))


def open_find(window, page, widget):
    """A choice on a page another part added to Settings (SettingsView.add_page), scrolled to and lit."""
    window.open_view(SETTINGS)
    window.views[SETTINGS].open_section(page)
    scroll = window.stack.currentWidget()
    if isinstance(scroll, QScrollArea):
        lay_out_now()
        scroll.ensureWidgetVisible(widget, 0, 120)
    window.light_up(widget)


def find_friends(window, typed):
    """Your friends and the requests waiting for you, by name or username, as last read."""
    feed = getattr(window.ctx, "friends", None)
    if feed is None or not hasattr(window, "views") or feed.gate():
        return
    from .views.friends import status_text
    for people, asks in ((feed.friends.friends, False), (feed.friends.incoming, True)):
        for person in people:
            place = matching.rank(typed.removeprefix("@"), person.name, (person.handle,))
            if place is None:
                continue
            line = " · ".join(part for part in (person.tag, "Wants to be your friend" if asks else
                                                status_text(person)) if part)
            yield place, ("Users", person.label, line, "Friend",
                          lambda p=person, tab="requests" if asks else "friends": open_friend(window, p, tab))


def find_mods(window, typed):
    """The mods this PC knows by name (in ARK's folder, in your worlds, in your lists) and the lists themselves."""
    if not hasattr(window, "views"):
        return
    from .workshop_search import WorkshopItem, known_title
    view, here = window.views[MODS], getattr(window.ctx, "client_mods", None)
    model = getattr(view, "model", None)
    names, where = {}, {}
    details = getattr(here, "details", None) or {}

    def add(mod_id, words, name=""):
        name = name or getattr(details.get(mod_id), "title", "") or known_title(mod_id)
        if name and mod_id not in names:
            names[mod_id], where[mod_id] = name, words

    for entry in getattr(here, "inventory", None) or ():
        add(entry[0], "On this PC")
    worlds = getattr(here, "names", None) or {}
    for world_id, (numbers, _at) in (getattr(here, "lists", None) or {}).items():
        for mod_id in numbers or ():
            add(str(mod_id), f"In {worlds[world_id]}" if worlds.get(world_id) else "In one of your worlds")
    for item in (getattr(model, "known", None) or {}).values():
        for mod in getattr(item, "mods", ()) or ():
            add(mod.id, f"In {item.name}", mod.label)
    for mod_id, name in names.items():
        place = matching.rank(typed, name, (mod_id,))
        if place is not None:
            yield place, (f"mod:{mod_id}", name, where[mod_id], "Mod",
                          lambda i=mod_id, n=name: open_mod(window, WorkshopItem(i, n)))
    pages = getattr(model, "lists", None) or {}
    for scope, words in (("mine", "Your list"), ("following", "A list you follow")):
        for item in getattr(pages.get(scope), "lists", ()) or ():
            place = matching.rank(typed, item.name)
            if place is not None:
                yield place, ("Puzzle", item.name, f"{words} · {item.mod_count} mod"
                              f"{'' if item.mod_count == 1 else 's'}", "List",
                              lambda i=item: open_mod_list(window, i))


def open_world(window, world_id):
    """The page of the world with this id: this PC's key for it, or sharever.app's."""
    window.open_view(WORLDS)
    view = window.views[WORLDS]
    key = card_key(view, world_id)
    if key is None:   # the list shows one kind of world only (Your worlds, Crew worlds …)
        view.show_group("all")
        key = card_key(view, world_id)
    if key is not None:
        view.select(key)
    return key


def open_friend(window, person, tab="friends"):
    """Friends, with this friend's card in view and lit for a moment."""
    window.open_view(FRIENDS)
    view = window.views[FRIENDS]
    if view.filter.text():
        view.filter.clear()   # the friend found here must not be hidden by an older search there
    view.show_tab(tab)
    if tab != "friends":
        return

    def show():
        found = view.board.cards.get(person.user_id)
        if found is None:
            return
        scroll = window.stack.currentWidget()
        if hasattr(scroll, "ensureWidgetVisible"):
            scroll.ensureWidgetVisible(found, 0, 48)
        window.light_up(found)

    QTimer.singleShot(0, view, show)   # once the page has laid its cards out


def open_mod(window, item):
    window.open_view(MODS)
    window.views[MODS].open_mod(item)


def open_mod_list(window, item):
    window.open_view(MODS)
    window.views[MODS].open_list(item)


def fold_of(widget):
    """The folding group a row sits in, or None."""
    from .components import FoldCard
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, FoldCard):
        parent = parent.parentWidget()
    return parent


def shown_in_page(row, page):
    """True when the row would show once its group is open: a closed group doesn't hide it from search."""
    fold = fold_of(row)
    if fold is None:
        return row.isVisibleTo(page)
    if not row.isVisibleTo(fold.body):
        return False
    # A Settings page that isn't open is hidden, not gone (build13 plan): its settings are still found.
    widget = fold
    while widget is not None and widget is not page:
        if widget.isHidden() and not getattr(widget, "settings_page", False):
            return False
        widget = widget.parentWidget()
    return widget is page


def open_setting(window, row):
    window.open_view(SETTINGS)
    if getattr(row, "expanded", True) is False:
        row.header.clicked.emit()
    fold = fold_of(row)
    if fold is not None and not fold.expanded:
        fold.set_expanded(True, animate=False)   # open at once, so the scroll can find the row
    scroll = window.stack.currentWidget()
    if isinstance(scroll, QScrollArea):
        lay_out_now()   # the page just opened, as tall as it stays: a shorter one scrolls short of the row
        scroll.ensureWidgetVisible(row, 0, 48)
    window.light_up(row)


# Check for updates --------------------------------------------------------------------------------
UPDATE_WIDTH = 460
MB = 1024 * 1024

# What went wrong, by the update model's own words: (code, what to tell the user). The code is what Help
# and support look up, written like the warning bars' codes.
CHECK_PROBLEMS = {
    "no connection to Sharever": (
        "update_offline", "Connect can’t reach the update server. Check your internet connection and try again."),
    "Sharever didn’t answer in time": (
        "update_timeout", "The update server didn’t answer in time. Check your internet connection and try again."),
    "Sharever answered with an error": (
        "update_server", "The update server answered with an error. Try again in a few minutes."),
    "the update information wasn’t signed by Sharever": (
        "update_signature", "The update wasn’t signed by Sharever, so Connect didn’t use it. Try again later."),
}


def check_problem(updates):
    return CHECK_PROBLEMS.get(getattr(updates, "check_problem", "") or "", (
        "update_check", "Connect can’t reach the update server. Check your internet connection and try again."))


def download_problem(updates):
    problem = getattr(updates, "problem", "") or ""
    if "free space" in problem:
        return "update_disk", "Connect couldn’t save the update. Check that your drive has free space, then try again."
    if "didn’t match" in problem:
        return "update_signature", ("The download didn’t match what Sharever published, so Connect didn’t keep it. "
                                    "Try again in a moment.")
    return "update_download", "The download stopped. Check your internet connection and try again."


def megabytes(size):
    return max(1, round(size / MB))


def time_left(seconds):
    if seconds is None or seconds <= 0:
        return ""
    if seconds < 10:
        return "A few seconds left"
    if seconds < 90:
        return f"About {int(round(seconds / 5) * 5)} seconds left"
    minutes = int(round(seconds / 60))
    return f"About {minutes} minute{'s' if minutes != 1 else ''} left"


def checked_when(updates):
    last = getattr(updates, "last_check", 0.0) or 0.0
    minutes = int((time.monotonic() - last) // 60) if last else 0
    if minutes < 1:
        return "Checked just now."
    if minutes < 60:
        return f"Checked {minutes} minute{'s' if minutes != 1 else ''} ago."
    return "Checked earlier today."


def note_points(update, limit=3):
    """Up to ``limit`` points from the signed release notes (their New / Better / Fixed sections first)."""
    if update is None:
        return []
    points = [point for _, items in (update.sections or ()) for point in items]
    if not points and update.notes:
        points = [line.strip(" •-\t") for line in update.notes.splitlines() if line.strip(" •-\t")]
    return points[:limit]


# The tile at the card's top left, per state: (icon, its colour, the tile's fill).
UPDATE_TILES = {
    "off": ("Info", "secondary", "rgba(255, 255, 255, 0.06)"),
    "checking": (None, "text", "rgba(255, 255, 255, 0.06)"),
    "current": ("Check", "success", "rgba(74, 222, 128, 0.14)"),
    "available": ("Download", "accentHighlight", "rgba(229, 32, 46, 0.16)"),
    "downloading": ("CloudDownload", "accentHighlight", "rgba(229, 32, 46, 0.16)"),
    "ready": ("Rocket", "accentHighlight", "rgba(229, 32, 46, 0.16)"),
    "check_failed": ("Alert", "warning", "rgba(251, 191, 36, 0.12)"),
    "failed": ("Alert", "warning", "rgba(251, 191, 36, 0.12)"),
}
TILE = 48


class UpdateTile(QWidget):
    """The 40 px rounded tile with the state's icon; while checking, a turning ring instead."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(TILE, TILE)
        self.mode = "checking"
        from .components import Spinner
        self.ring = Spinner(self)
        self.ring.setFixedSize(22, 22)
        self.ring.move((TILE - 22) // 2, (TILE - 22) // 2)
        self.picture = None

    def set_mode(self, mode):
        self.mode = mode
        name, tone, _ = UPDATE_TILES[mode]
        self.ring.setVisible(name is None)
        self.picture = icon_pixmap(name, tone, 22) if name else None
        self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rgba(UPDATE_TILES[self.mode][2]))
        painter.drawRoundedRect(QRectF(self.rect()), 12, 12)
        if self.picture is not None:
            painter.drawPixmap(QPoint((TILE - 22) // 2, (TILE - 22) // 2), self.picture)


def rgba(text):
    red, green, blue, alpha = (part.strip() for part in text[text.index("(") + 1:text.rindex(")")].split(","))
    return QColor(int(red), int(green), int(blue), round(float(alpha) * 255))


class ProgressLine(QWidget):
    """A thin accent bar: how much of the download has arrived."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(8)
        self.value = 0.0

    def set_value(self, value):
        value = max(0.0, min(1.0, value))
        if value != self.value:
            self.value = value
            self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 20))
        painter.drawRoundedRect(QRectF(self.rect()), 4, 4)
        if self.value > 0:
            painter.setBrush(color("accent"))
            painter.drawRoundedRect(QRectF(0, 0, max(8.0, self.width() * self.value), self.height()), 4, 4)


def boxed(widget, gap):
    """``widget`` with ``gap`` px above it, in one box: hidden, it takes no room (a loose spacing would)."""
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, gap, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(widget)
    return box


class UpdateCard(QWidget):
    """"Check for updates" (☰): one card centred over the dimmed window, from the first click to the restart.

    Checking → "You're up to date", or "Version X is ready" (what's new, Download and install) → Downloading
    (a progress bar, Cancel) → "Ready to install" (Restart and install) — or "Couldn't …" with its error code and
    Try again. Downloading and installing go through the same UpdateModel and signed installer as Settings: the
    manifest's signature, the file's size and SHA-256 are checked as before. Restart is never offered while a
    world runs on this PC; Connect never stops a world for an update. Esc or a click outside closes the card;
    a check or download carries on without it."""

    def __init__(self, window):
        super().__init__(window.centralWidget() or window)
        self.window_ = window
        self.updates = window.ctx.updates
        self.shot = None
        self.samples = []   # (time, bytes received) while downloading: how long is left
        self.arrival = Tween(self, 0.0, "dialog")
        self.arrival.changed.connect(self.update)
        self.arrival.finished.connect(self._settled)
        self.panel = QFrame(self)
        self.panel.setObjectName("searchPanel")
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(28, 26, 28, 24)
        column.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(16)
        self.tile = UpdateTile()
        head.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = label("Checking for updates…", "card-title", wrap=True)
        self.title.setObjectName("updateTitle")
        head.addWidget(self.title, 1, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(head)
        column.addSpacing(14)
        self.detail = label("", "body", wrap=True)
        column.addWidget(self.detail)

        self.notes = QFrame()
        self.notes.setObjectName("updateNotes")
        notes = QVBoxLayout(self.notes)
        notes.setContentsMargins(14, 12, 14, 12)
        notes.setSpacing(6)
        notes.addWidget(label("What’s new", "row-title"))
        self.points = [label("", "small", wrap=True) for _ in range(3)]
        for point in self.points:
            notes.addWidget(point)
        self.notes_box = boxed(self.notes, 16)
        column.addWidget(self.notes_box)

        self.progress_box = QWidget()
        progress = QVBoxLayout(self.progress_box)
        progress.setContentsMargins(0, 16, 0, 0)
        progress.setSpacing(8)
        self.bar = ProgressLine()
        progress.addWidget(self.bar)
        numbers = QHBoxLayout()
        numbers.setSpacing(12)
        self.amount = label("", "small")
        self.left = label("", "small")
        numbers.addWidget(self.amount)
        numbers.addStretch(1)
        numbers.addWidget(self.left)
        progress.addLayout(numbers)
        column.addWidget(self.progress_box)

        self.warning = QFrame()
        self.warning.setObjectName("updateWarning")
        warning = QHBoxLayout(self.warning)
        warning.setContentsMargins(12, 10, 12, 10)
        warning.setSpacing(10)
        mark = QLabel()
        mark.setFixedSize(18, 18)
        mark.setPixmap(icon_pixmap("Alert", "warning", 18))
        warning.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        self.warning_text = label("", "small", wrap=True)
        warning.addWidget(self.warning_text, 1)
        self.warning_box = boxed(self.warning, 16)
        column.addWidget(self.warning_box)

        self.code = label("", "muted", wrap=True)
        self.code.setObjectName("updateCode")
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.code_box = boxed(self.code, 10)
        column.addWidget(self.code_box)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addStretch(1)
        self.secondary = button("Close", self.act_secondary, "secondary")
        self.primary = button("Close", self.act, "primary")
        actions.addWidget(self.secondary)
        actions.addWidget(self.primary)
        column.addSpacing(22)
        column.addLayout(actions)
        self.mode = "checking"
        if self.updates is not None:
            self.updates.changed.connect(self.refresh)
        self.hide()
        self.parentWidget().installEventFilter(self)

    # Opening and closing ----------------------------------------------------------------------
    def open(self):
        updates = self.updates
        if updates is not None and updates.state not in ("downloading", "ready"):
            updates.check()   # nothing new while a check or download is already under way
        self.off = updates is None or not updates.fetch_enabled
        self.refresh()
        self.setGeometry(self.parentWidget().rect())
        self.picture()
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.arrival.to(1.0)

    def close_card(self):
        if self.isHidden():
            return
        self.picture()
        self.arrival.to(0.0, name="toastOut")

    def picture(self):
        if duration_of("dialog") > 0 and self.parentWidget().isVisible():
            shown = self.isVisible()
            if shown:
                self.hide()
            self.shot = self.parentWidget().grab()
            if shown:
                self.show()
                self.raise_()
        else:
            self.shot = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, self.shot is not None)

    def _settled(self):
        self.shot = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        if self.arrival.value <= 0:
            self.hide()
        else:
            self.update()

    # What it says -----------------------------------------------------------------------------
    def state(self):
        updates = self.updates
        if updates is None or getattr(self, "off", False):
            return "off"
        if updates.update is not None and updates.state in ("available", "downloading", "ready", "failed"):
            return updates.state
        return {"checking": "checking", "current": "current", "unpublished": "current",
                "failed": "check_failed"}.get(updates.checked, "checking")

    def blocked(self):
        """Why Restart and install waits, or "": a world running on this PC above all (never stopped for it)."""
        window = self.window_
        try:
            from .window import HostActivity
            if window.activity() == HostActivity.ACTIVE:
                view = getattr(window.ctx, "view", None)
                title = view.world_title() if view is not None and hasattr(view, "world_title") else ""
                who = title or "Your world"
                return f"{who} is running on this PC. Save and stop it first, or install later."
        except Exception:
            pass
        reason = window.update_blocked() if hasattr(window, "update_blocked") else ""
        return reason

    def refresh(self):
        updates = self.updates
        mode = self.mode = self.state()
        update = updates.update if updates is not None else None
        version = updates.version if updates is not None else None
        current = updates.current if updates is not None else ""
        self.tile.set_mode(mode)
        points = note_points(update) if mode == "available" else []
        warning = self.blocked() if mode == "ready" else ""
        code = ""
        left_text = ""
        secondary, primary = "Close", None
        if mode == "off":
            title, detail = "Update checks are off", "This copy of Connect doesn’t check for updates."
            secondary, primary = None, "Close"
        elif mode == "checking":
            title, detail = "Checking for updates…", "This takes a few seconds."
            secondary = "Cancel"
        elif mode == "current":
            title = "You’re up to date"
            detail = f"Sharever Connect {current} is the newest version. {checked_when(updates)}"
            secondary, primary = None, "Close"
        elif mode == "available":
            title = f"Version {version} is ready"
            detail = f"You have {current}. The download is {megabytes(update.size)} MB."
            secondary, primary = "Later", "Download and install"
        elif mode == "downloading":
            title = f"Downloading {version}…"
            detail = "Your worlds keep running while it downloads."
            secondary = "Cancel"
            received = getattr(updates, "received", 0) or 0
            self.samples.append((time.monotonic(), received))
            self.samples = [sample for sample in self.samples if sample[0] > time.monotonic() - 4]
            left_text = self.estimate(update.size - received)
            self.bar.set_value(received / update.size if update.size else updates.progress)
            self.amount.setText(f"{min(megabytes(update.size), received // MB)} of {megabytes(update.size)} MB")
        elif mode == "ready":
            title = "Ready to install"
            detail = "Connect closes, updates and opens again. It takes about a minute."
            secondary, primary = "Later", "Restart and install"
        elif mode == "check_failed":
            code, detail = check_problem(updates)
            title = "Couldn’t check for updates"
            primary = "Try again"
        else:   # failed: the download or its check
            code, detail = download_problem(updates)
            title = "Couldn’t download the update"
            primary = "Try again"
        if mode != "downloading":
            self.samples = []
        self.title.setText(title)
        self.detail.setText(detail)
        self.notes_box.setVisible(bool(points))
        for index, point in enumerate(self.points):
            point.setVisible(index < len(points))
            point.setText(f"•  {points[index]}" if index < len(points) else "")
        self.progress_box.setVisible(mode == "downloading")
        self.left.setText(left_text)
        self.left.setVisible(bool(left_text))
        self.warning_box.setVisible(bool(warning))
        self.warning_text.setText(warning)
        self.code_box.setVisible(bool(code))
        self.code.setText(f"Error code: {code}" if code else "")
        self.secondary.setVisible(secondary is not None)
        self.secondary.setText(secondary or "")
        self.secondary.setEnabled(True)
        self.primary.setVisible(primary is not None)
        if primary is not None:
            self.primary.setText(primary)
            self.primary.setEnabled(not (mode == "ready" and warning))
        from .components import update_busy
        update_busy(self.primary)
        self.panel.layout().invalidate()
        if self.isVisible():
            self.place()

    def estimate(self, remaining):
        if len(self.samples) < 2:
            return ""
        (first, got), (last, now) = self.samples[0], self.samples[-1]
        if last - first < 1.0 or now <= got:
            return ""
        return time_left(remaining / ((now - got) / (last - first)))

    # What the buttons do (each answers on the click: the card changes before anything slow) ---
    def act(self):
        mode, updates = self.mode, self.updates
        if mode in ("off", "current"):
            self.close_card()
        elif mode == "check_failed":
            if updates is not None:
                updates.check()   # says "checking" at once
            self.refresh()
        elif mode in ("available", "failed"):
            if updates is not None and updates.start_download():
                self.refresh()
        elif mode == "ready":
            if self.blocked():
                self.refresh()
                return
            self.primary.setText("Restarting…")
            self.primary.setEnabled(False)
            self.secondary.setEnabled(False)
            from .components import update_busy
            update_busy(self.primary)
            QTimer.singleShot(0, self, self.install)

    def install(self):
        # The signed installer: install_after_exit checks the file's SHA-256 against the signed manifest.
        if self.window_.install_update() is not True:
            self.refresh()

    def act_secondary(self):
        if self.mode == "downloading" and self.updates is not None:
            self.updates.cancel()   # back to "Version X is ready"; the half-downloaded file is deleted
            self.refresh()
            return
        self.close_card()

    # Layout and painting ----------------------------------------------------------------------
    def place(self):
        width = min(UPDATE_WIDTH, self.width() - 48)
        layout = self.panel.layout()
        self.panel.setFixedWidth(width)
        layout.activate()
        self.panel.setFixedHeight(layout.totalHeightForWidth(width) if layout.hasHeightForWidth()
                                  else layout.sizeHint().height())
        self.panel.move((self.width() - width) // 2, max(24, (self.height() - self.panel.height()) // 2))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        if self.shot is not None:
            blit(painter, self.shot)
        painter.fillRect(self.rect(), QColor(0, 0, 0, round(128 * self.arrival.value)))
        panel = QRectF(self.panel.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self.arrival.value)
        painter.setPen(QPen(color("dialogBorder"), 1))
        painter.setBrush(color("dialog"))   # the same near-black as every dialog (build13 feedback)
        painter.drawRoundedRect(panel, 14, 14)

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.close_card()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_card()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.primary.isVisible() \
                and self.primary.isEnabled():
            self.primary.click()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(self.parentWidget().rect())
        return False
