"""The window's two overlays from the Mossort plan (step 3): the bell's notification panel and Ctrl+K search.

Both only read what Connect already has: the notes its toasts and Windows notices said, the diagnostics
log, the worlds list, the Settings sections, Help's in-app places and problem codes. Nothing new is
asked from sharever.app; a search for help articles opens Help, which asks as it always did.
"""

import re
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from .popover import Popover
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
    QWidgetAction,
)

from .components import Dot, TONES, button, divider, icon_pixmap, label
from .theme import Tween, blit, color, duration as duration_of, glyph_pixmap, styled_menu
from .views.common import SETTINGS, WORLDS
from .painting import ends_painters

PANEL_WIDTH = 400
SEARCH_WIDTH = 420
GROUP_MAX = 4
# What each kind of result is listed under, and the tag on its right.
GROUPS = {"Code": ("Help", "Answer"), "Place": ("Help", "Answer"), "Help": ("Help", "Guide"),
          "World": ("Worlds", "World"), "Setting": ("Settings", "Setting")}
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
NOTE_ICONS = {"success": "Check", "warning": "Alert", "error": "Alert", "info": "Bell"}


class NoteRow(QWidget):
    """One notification (Mossort review): a 36 px icon tile by kind, the title and line, the time top right with
    the crimson unread dot under it, and the notice's own small button if it has one."""

    TILE = 36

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
        tile = QLabel()
        tile.setObjectName("toastTile")
        tile.setProperty("tone", tone if tone in ("success", "warning", "error") else "")
        tile.setFixedSize(self.TILE, self.TILE)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        kind = tone if tone in NOTE_ICONS else "info"
        tint = {"success": "success", "warning": "warning", "error": "error"}.get(kind, "accent")
        tile.setPixmap(icon_pixmap(NOTE_ICONS[kind], tint, 18))
        row.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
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
            empty = label("Nothing yet. When a world is ready, saved or has a problem, Connect tells you here too.",
                          "small", wrap=True)
            empty.setContentsMargins(10, 4, 10, 8)
            column.addWidget(empty)
        self.rows = [NoteRow(note, index < unread, self) for index, note in enumerate(notes[:6])]
        for note_row in self.rows:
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
    """One search result: a glyph, the title, one line, and what kind of thing it is."""

    def __init__(self, glyph_name, title, line, kind, run, tag=None):
        super().__init__()
        self.title_text, self.line_text, self.kind = title, line, kind
        self.tag_text = kind if tag is None else tag
        self.run = run
        self.setObjectName("result")   # its 52 px minimum comes from the style sheet (QPushButton#result)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(True)
        self.setAccessibleName(f"{title}. {line}")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        if glyph_name.startswith("world:"):   # a world: its own picture (round 2, step 9)
            from .components import Emblem
            mark = Emblem("", radius=8)
            mark.setFixedSize(32, 32)
            mark.show_world(glyph_name.split(":", 1)[1])
        else:
            mark = QLabel()
            mark.setObjectName("resultTile")
            mark.setFixedSize(32, 32)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pixmap = glyph_pixmap(glyph_name, "accentText", 16)
            mark.setPixmap(pixmap if pixmap is not None else icon_pixmap(glyph_name, "accentHighlight", 16))
        self.mark = mark
        mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(mark)
        words = QVBoxLayout()
        words.setSpacing(1)
        for text, role in ((title, "row-title"), (line, "small")):
            item = ElidedLabel(text, role)
            item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            words.addWidget(item)
        row.addLayout(words, 1)
        if self.tag_text:
            tag = label(self.tag_text, "tag")
            tag.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row.addWidget(tag, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumHeight(52)


class SearchDrop(QWidget):
    """The top bar's search (round 2): a real field top right, and as you type, results drop down under it,
    420 wide, grouped Help / Worlds / Settings with a small tag on the right (Guide, Answer, World, Setting) and
    a last row "Can't find it? Report a problem". Enter opens the first result; Esc, choosing a result or a
    click outside closes it. Nothing is pre-selected and no keyboard hints show."""

    closed = Signal()

    def __init__(self, window, field):
        super().__init__(window.centralWidget() or window)
        self.window_ = window
        self.field = field
        self.setObjectName("searchDrop")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.setSpacing(2)
        self.list = QWidget()
        self.rows = QVBoxLayout(self.list)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(2)
        column.addWidget(self.list)
        self.results = []
        self.kept = {}        # (glyph, title, line, tag) -> its Result row, kept while it stays in the results
        self.shown_keys = None
        self.current = -1
        self.hide()
        field.textChanged.connect(self.update_results)
        field.installEventFilter(self)
        self.parentWidget().installEventFilter(self)

    # The whole app's clicks are watched only while the results show (a click outside closes them).
    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    # Opening and closing ----------------------------------------------------------------------
    def open(self):
        """Ctrl+K: the field takes the typing; the results show once there is something to look for."""
        self.field.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.field.selectAll()
        if self.field.text().strip():
            self.update_results(self.field.text())

    def close_panel(self, clear=False):
        was_open = self.isVisible()
        self.hide()
        if clear:
            self.field.clear()
        if was_open:
            self.closed.emit()

    def place(self):
        top_left = self.field.mapTo(self.parentWidget(), QPoint(0, 0))
        width = min(SEARCH_WIDTH, self.parentWidget().width() - 24)
        x = min(top_left.x() + self.field.width() - width, self.parentWidget().width() - width - 12)
        self.setFixedWidth(width)
        self.setFixedHeight(self.drop_height(width))
        self.move(max(12, x), top_left.y() + self.field.height() + 8)

    def drop_height(self, width):
        """Added up from the rows (a button's own layout never reaches its size hint)."""
        margins = self.layout().contentsMargins()
        inner = width - margins.left() - margins.right()
        rows = [self.rows.itemAt(i).widget() for i in range(self.rows.count())]
        rows = [row for row in rows if row is not None]
        total = 0
        for row in rows:
            height = row.heightForWidth(inner) if row.hasHeightForWidth() else -1
            total += max(row.minimumHeight(), row.sizeHint().height(), height)
        total += self.rows.spacing() * max(0, len(rows) - 1)
        return margins.top() + margins.bottom() + total

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.field and kind == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.close_panel(clear=True)
                self.field.clearFocus()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.results:
                self.choose(self.results[max(0, self.current)])
                return True
        elif watched is self.field and kind == QEvent.Type.FocusIn and self.field.text().strip():
            self.update_results(self.field.text())
        elif watched is self.parentWidget() and kind == QEvent.Type.Resize and self.isVisible():
            self.place()
        elif kind == QEvent.Type.MouseButtonPress and self.isVisible() and hasattr(event, "globalPosition"):
            point = event.globalPosition().toPoint()
            inside = any(QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size()).contains(point)
                         for widget in (self, self.field))
            if not inside:
                self.close_panel()
        return False

    # Results ----------------------------------------------------------------------------------
    def update_results(self, query):
        """The results for ``query``. Rows that stay in the list are the same widgets, so the row under a
        resting pointer keeps its hover while you type; only what changed is built, and the drop repaints
        once, with every row laid out (build13, the owner's video: typing "join" with the pointer on the first
        result made that row flicker between its normal look and a broken, washed-out one, every row being
        built again under the pointer at each key)."""
        if not query.strip():
            self.clear_rows()
            self.close_panel()
            return
        groups = {"Help": [], "Worlds": [], "Settings": []}
        for glyph_name, title, line, kind, run in find(self.window_, query):
            group, tag = GROUPS.get(kind, ("Help", "Answer"))
            if kind == "Page":
                group, tag = ("Worlds", "World") if title == "Worlds" else ("Settings", "Setting")
            if len(groups[group]) < GROUP_MAX:
                groups[group].append((glyph_name, title, line, kind, run, tag))
        keys = tuple((group, tuple((g, t, l, tag) for g, t, l, _k, _r, tag in items))
                     for group, items in groups.items() if items)
        if keys == self.shown_keys and self.isVisible():
            for group, items in groups.items():   # the same rows: only what they run may differ
                for glyph_name, title, line, kind, run, tag in items:
                    self.kept[(glyph_name, title, line, tag)].run = run
            return
        self.setUpdatesEnabled(False)
        try:
            old = self.kept
            self.kept = {}
            while self.rows.count():
                item = self.rows.takeAt(0)
                widget = item.widget()
                if widget is not None and widget not in old.values() and widget is not getattr(self, "report_row", None):
                    widget.hide()   # gone now, not when Qt gets round to deleting it
                    widget.deleteLater()
            self.results = []
            for group, items in groups.items():
                if not items:
                    continue
                heading = label(group.upper(), "eyebrow-small")
                heading.setObjectName("searchGroup")
                self.rows.addWidget(heading)
                for glyph_name, title, line, kind, run, tag in items:
                    key = (glyph_name, title, line, tag)
                    result = old.pop(key, None)
                    if result is None:
                        result = Result(glyph_name, title, line, kind, run, tag)
                        result.clicked.connect(lambda checked=False, r=result: self.choose(r))
                    result.run = run
                    self.kept[key] = result
                    self.rows.addWidget(result)
                    self.results.append(result)
            for result in old.values():   # rows that left the list
                result.hide()
                result.deleteLater()
            self.rows.addWidget(divider())
            report = getattr(self, "report_row", None)
            if report is None:
                report = Result("Alert", "Can’t find it? Report a problem", "Say what you were looking for",
                                "Report", lambda: self.window_.report_problem(), "")
                report.setObjectName("result")
                report.clicked.connect(lambda checked=False, r=report: self.choose(r))
                self.report_row = report
            self.rows.addWidget(report)
            self.shown_keys = keys
            self.highlight(-1)   # nothing pre-selected
            self.place()
            self.layout().activate()
            self.rows.activate()
            for index in range(self.rows.count()):
                widget = self.rows.itemAt(index).widget()
                if widget is not None:
                    widget.show()
            if self.isHidden():
                self.show()
            self.raise_()
        finally:
            self.setUpdatesEnabled(True)

    def clear_rows(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.kept, self.results, self.shown_keys = {}, [], None
        self.report_row = None

    def highlight(self, index):
        self.current = index
        for position, result in enumerate(self.results):
            result.setChecked(position == index)

    def choose(self, result):
        self.close_panel(clear=True)
        self.field.clearFocus()
        QTimer.singleShot(0, result.run)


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

    def shows_keys(self):
        """"Ctrl+K" shows while the field is empty and not in use."""
        return not self.text() and not self.hasFocus()

    @ends_painters
    def paintEvent(self, event):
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
    """What Ctrl+K offers for ``query``: [(glyph, title, line, kind, run)], best first."""
    words = " ".join(query.lower().split())
    found = []
    ctx = window.ctx
    if not words:
        for page, name, line in ((WORLDS, "Worlds", "Start, stop and join worlds"),
                                 (SETTINGS, "Settings", "How Connect runs on this PC")):
            found.append(("Worlds" if page == WORLDS else "Settings", name, line, "Page",
                          lambda p=page: window.open_view(p)))
        return found
    # Problem codes (the warning bars' "Code: …"): look the code up in Help.
    if CODE.fullmatch(words.replace(" ", "_")) and "_" in words:
        code = words.replace(" ", "_")
        found.append(("Alert", code, "Look this problem code up in Help", "Code",
                      lambda c=code: window.open_help(c.replace("_", " "), c, "search")))
    # Worlds this PC keeps, and the site's.
    hosting = ctx.hosting
    titles = []
    for world in tuple(getattr(hosting, "worlds", ()) or ()) + tuple(getattr(hosting, "web_worlds", ()) or ()):
        titles.append((getattr(world, "title", "") or "", getattr(world, "map", "") or "", getattr(world, "key", None)))
    web = getattr(window.views[WORLDS], "web", None) if hasattr(window, "views") else None
    for world in getattr(web, "worlds", ()) or ():
        titles.append((world.get("name") or world.get("title") or "", world.get("map") or "", world.get("worldId")))
    seen = set()
    for title, game_map, key in titles:
        if title and words in title.lower() and title not in seen:
            seen.add(title)
            found.append((f"world:{key}" if key else "Worlds", title, f"World · {game_map}" if game_map else "World",
                          "World",
                          lambda t=title: open_world(window, t)))
    # Settings sections.
    if hasattr(window, "views"):
        from .components import SettingRow
        for row in window.views[SETTINGS].findChildren(SettingRow):
            if not shown_in_page(row, window.views[SETTINGS]):
                continue
            title, detail = row.title.text(), row.detail.text()
            if words in title.lower() or words in detail.lower():
                found.append(("Settings", title, detail, "Setting", lambda r=row: open_setting(window, r)))
    # Connect's own places (Help's in-app answers).
    from .views.help import in_app
    for title, line, page in in_app(query, limit=4):
        found.append(("Info", title, line, "Place", lambda p=page: window.open_view(p)))
    found.append(("Help", f"Search Help for “{query.strip()}”", "Articles and answers from Sharever Help",
                  "Help", lambda q=query.strip(): window.open_help(q, None, "search")))
    return found


def open_world(window, title):
    window.open_view(WORLDS)
    view = window.views[WORLDS]
    for key, row in view.rows_by_key().items():
        if title in (row.accessibleName() or "") or any(title == item.text() for item in row.findChildren(QLabel)):
            view.select(key)
            scroll = window.stack.currentWidget()
            if hasattr(scroll, "ensureWidgetVisible"):
                scroll.ensureWidgetVisible(row, 0, 48)
            return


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
        content = scroll.widget()
        if content is not None and content.layout() is not None:
            content.layout().activate()
        scroll.ensureWidgetVisible(row, 0, 48)


# Check for updates --------------------------------------------------------------------------------
UPDATE_WIDTH = 460
MB = 1024 * 1024

# What went wrong, by the update model's own words: (code, what to tell the user). The code is what Help
# and support look up, written like the warning bars' codes.
CHECK_PROBLEMS = {
    "no connection to sharever.app": (
        "update_offline", "Connect can’t reach the update server. Check your internet connection and try again."),
    "sharever.app didn’t answer in time": (
        "update_timeout", "The update server didn’t answer in time. Check your internet connection and try again."),
    "sharever.app answered with an error": (
        "update_server", "The update server answered with an error. Try again in a few minutes."),
    "the update information wasn’t signed by Sharever": (
        "update_signature", "The update information wasn’t signed by Sharever, so Connect didn’t use it. Try "
                            "again later."),
}


def check_problem(updates):
    return CHECK_PROBLEMS.get(getattr(updates, "check_problem", "") or "", (
        "update_check", "Connect can’t reach the update server. Check your internet connection and try again."))


def download_problem(updates):
    problem = getattr(updates, "problem", "") or ""
    if "free space" in problem:
        return "update_disk", "Connect couldn’t save the update. Check that your drive has free space, then try again."
    if "didn’t match" in problem:
        return "update_signature", ("The downloaded update didn’t match what Sharever published, so Connect didn’t "
                                    "keep it. Try again in a moment.")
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
