"""Find a mod by name (20 Dec, the owner: "mods aren't wired to Steam, so they're hard to find and add").

A search field over result cards: each card has the mod's picture, name, author, subscribers and size, and Add
(or "Added" once it is in the list). Typing searches once the typing stops, Enter at once; the answer comes off
the UI thread through workshop_search's provider, which a later Mods page or a server search can replace. When
Steam can't be asked, the card says so and points to pasting a link or an ID, which always works.

Browse (22 Dec, the owner: "Browse is empty until you search"; "Show more worked once, then the list ended"): with
``browse=True`` (the Mods page only) the results open straight into mods, like the Workshop page: sort tabs
(Most subscribed, Trending this week, Recently updated, New), one filter per Steam tag in mod_tags, two
cards a row in a wide window, and numbered pages of 24 under them (23 Dec, the owner: "only 60 mods? Make pages";
loading more on scroll jumped and left a ghost): "‹ Previous 1 2 3 … N Next ›", each page two of the server's
pages of 12, up to page 50, with "That's all · N mods" on the true last page only. A page turns in one crossfade
from the top of the list. Typed words rank by best match: the tabs grey out and say so. A new search never waits
for an older one still on its way, and only the newest one's answer shows (background.NewestRead); the provider keeps pages for a few minutes. Cards arrive a few per event and pictures are asked only
for cards near the window, so a page never holds a frame. The Create world step and a list's own search keep
the plain search (browse off).
"""

import bisect
import time

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .. import workshop_search as ws
from ..background import NewestRead, read_later
from ..components import ICON_GAP, IconTile, SpillRow, button, label, plain_tip, repolish, set_shown
from ..mod_tags import FILTER_TAGS, tag_label, tag_tip
from ..mod_warnings import HINT as WARNING_HINT, LABEL as WARNING_LABEL, title_warning
from .mods_parts import FactsLine, FadePicture
from ..painting import ends_painters
from ..layouts import widget_at

TYPING_MS = 600        # a search starts once typing stops this long
FIRST_SHOWN = 6        # result cards at first; Show more adds as many again
PICTURE = 56
BROWSE_PICTURE = 120   # a browse card's picture: as high as the card's inside (23 Dec: "a bigger picture")
PILL_HEIGHT = 24       # a status pill's height: a card's name is as high, so both sit on one middle line
SEARCHING = "Searching the Workshop…"
NO_RESULTS = "No ARK mods match that. Try another word, or paste the mod’s Steam link."
# Browse
BATCH = 2              # browse cards made per event: a page of 24 arrives in twelve short steps (8 ms frames)
BLOCK = 12             # Browse cards per block of the grid: a batch lays out only the last block, not every card
TWO_COLUMNS = 760      # browse cards sit two by two from this width
HOLD_MS = 1500         # the first cards wait at most this long for your lists (their "In <list>" pills)
LOADING = "Loading mods…"
LOADING_MORE = "Loading more mods…"
BEST_MATCH = "Best match"
NO_MATCH = "No ARK mods match that. Try another word."
NO_TAGGED = "No ARK mods have all of these tags. Turn one off to see more."
MORE_FAILED = "More mods couldn’t load."
PREVIOUS = "‹ Previous"   # the pager's arrows always have their words
NEXT = "Next ›"
FILTERS_LATER = "Filters arrive with the next server update."
SWAP_FADE = "fade"     # the motion token of the results' crossfade (180 ms)
SWAP_WAIT_MS = 400     # results that take longer than this dim what is shown and say they are loading
SWAP_VEIL_MS = 140     # that dimming's own fade


PLACEHOLDER = "Search by name, ID or Workshop link"


MAPS_END = "That’s all maps in the top 300 · Search by name to find more"


def end_words(count, tags=(), text=""):
    # Steam's own Map filter finds nothing, so sharever.app sorts maps out of the top 300 itself (web cf8a4dc)
    if not text and tuple(tags) == ("Map",):
        return MAPS_END
    return f"That’s all · {count} mod{'' if count == 1 else 's'}"


def limit_words():
    """Under the last page Browse can show when the list goes on past it."""
    return f"That’s the first {ws.MAX_VIEW * ws.VIEW_SIZE:,} mods · Search by name to find more"


def page_entries(current, last):
    """What a pager shows for page ``current`` of ``last``: the first and the last page, the current one and its
    neighbours (three pages at either end), and None for each run left out. A run of one page is that page."""
    near = {1, last, current - 1, current, current + 1}
    if current <= 2:
        near.add(3)
    if current >= last - 1:
        near.add(last - 2)
    entries = []
    for number in sorted(n for n in near if 1 <= n <= last):
        if entries and number - entries[-1] == 2:
            entries.append(number - 1)
        elif entries and number - entries[-1] > 2:
            entries.append(None)
        entries.append(number)
    return entries


def no_results_words(browse=False, takes_links=False, tags=(), pasted=False):
    """What an empty answer says (one place, so a shared empty-state card can take it over). It names pasting
    only where links go into the list right away."""
    if pasted:
        return "No ARK mod has that ID. Check the number or the link."
    if len(tags) == 1:   # one chip on: no "all of these tags" (23 Dec: Maps showed that with one chip)
        return f"No mods found in {tag_label(tags[0])} right now."
    if tags:
        return NO_TAGGED
    if takes_links:
        return NO_RESULTS
    return NO_MATCH if browse else "No ARK mods match that. Try another word."


def unavailable_words(browse=False, takes_links=False, error=""):
    """What a search Steam or sharever.app couldn't answer says (one place, as no_results_words)."""
    if error == ws.RATE_LIMITED:
        return error
    if takes_links:
        return ws.UNAVAILABLE
    if browse:
        return "Mods couldn’t load right now. Try again, or paste a mod’s Workshop link or ID in the search."
    return "Search isn’t available right now. Try again in a moment."


class ResultCard(QFrame):
    """One mod found: picture, name, by whom, how popular and how big, and Add."""

    add = Signal(object)   # the WorkshopItem
    opened = Signal(object)   # the WorkshopItem: its details (only with ``details``)

    def __init__(self, item, added, words="Add", details=""):
        super().__init__()
        self.item = item
        self.words = words   # "Add" in New world, "Add to list" on the Mods page
        self.details = details   # "Details" on the Mods page: a button, and a press on the card, open the mod
        self.setObjectName("modResult")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(12)
        self.picture = FadePicture()
        self.picture.setObjectName("modPicture")
        self.picture.setFixedSize(PICTURE, PICTURE)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder = IconTile("Puzzle", 44)
        holder = QVBoxLayout()
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(self.picture)
        row.addLayout(holder)
        picture = QHBoxLayout(self.picture)
        picture.setContentsMargins(0, 0, 0, 0)
        picture.addWidget(self.placeholder, 0, Qt.AlignmentFlag.AlignCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(item.title, "row-title", wrap=True)
        words.addWidget(self.title)
        facts = [f"by {item.author}" if item.author else "",
                 f"{ws.shown_count(item.subscribers)} subscribers" if item.subscribers is not None else "",
                 ws.shown_size(item.size)]
        self.facts = label(" · ".join(part for part in facts if part), "small", wrap=True)
        words.addWidget(self.facts)
        row.addLayout(words, 1)
        self.more = None
        if details:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.more = button(details, lambda: self.opened.emit(self.item), "ghost", "Info")
            self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.more.setAccessibleName(f"{details}: {item.title}")
            row.addWidget(self.more, 0, Qt.AlignmentFlag.AlignVCenter)
        self.button = button(self.words, lambda: self.add.emit(self.item), "secondary", "Plus")
        self.button.setAccessibleName(f"{self.words} {item.title}")
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_added(added)

    def set_added(self, added):
        from ..components import BUTTON_ICON, spaced_icon
        if getattr(self, "_added", None) == added:
            return
        self._added = added
        self.button.setEnabled(not added)
        self.button.setText("Added" if added else self.words)
        self.button.setIcon(spaced_icon("Check" if added else "Plus", "secondary" if added else "text", BUTTON_ICON))
        self.button.setAccessibleName(f"{self.item.title} added" if added else f"{self.words} {self.item.title}")

    def show_picture(self, pixmap, fade=False):
        self.placeholder.hide()
        self.picture.set_picture(pixmap, fade)

    def mousePressEvent(self, event):   # noqa: N802
        if self.details and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.opened.emit(self.item)
            return
        super().mousePressEvent(event)


def card_facts(item):
    """A browse card's line: size, when Steam last changed it, then subscribers and rating when known."""
    from .mods_parts import when
    updated = when(item.updated) if item.updated else ""
    parts = (ws.shown_size(item.size), f"Updated {updated}" if updated else "",
             f"{ws.shown_count(item.subscribers)} subscribers" if item.subscribers is not None else "",
             ws.shown_rating(item))
    return " · ".join(part for part in parts if part)


class BrowseCard(QFrame):
    """One mod on Browse (23 Dec, the owner: "a bigger picture on the left, the name and the grey facts beside it,
    the buttons under them, Installed in the corner"): its picture, as high as the card, then to its right the
    name, who made it, the grey line (size, last update, subscribers and rating when Steam gives them), and Add to list, Add
    to world and Details. Installed sits in the top right corner; "In My mods" on the author's line, under the
    name. A name too long for its line ends in "…" (the whole of it on hover, and in Details). A press on the
    card opens Details too. The picture is as high as the name, the author, two lines of facts and the buttons,
    so cards are one height whether or not their facts need the second line.

    The three buttons stay on one row: with their icons where the card is wide enough, words alone where it is
    not (two cards a row in a 1280 px window), and only on a card narrower than any the grid makes do they wrap."""

    add = Signal(object)      # the WorkshopItem
    opened = Signal(object)
    world = Signal(object)

    MARGIN = 12
    GAP = 12         # between the picture and the words
    icon_room = None   # the width an icon adds to a button, measured once

    def __init__(self, item, words="Add to list", details="Details", in_list="", installed=False, world=True,
                 compact=False):
        super().__init__()
        self.item = item
        self.details = details
        self.compact = bool(compact)   # the buttons without their icons
        self.setObjectName("modResult")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(self.MARGIN, self.MARGIN, self.MARGIN, self.MARGIN)
        row.setSpacing(self.GAP)
        self.picture = FadePicture()
        self.picture.setObjectName("modPicture")
        self.picture.setProperty("big", True)   # a faint square of its own until the picture arrives
        self.picture.setFixedSize(BROWSE_PICTURE, BROWSE_PICTURE)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder = IconTile("Puzzle", 44)
        tile = QGridLayout(self.picture)   # one cell: the placeholder in its middle, a warning at its foot
        tile.setContentsMargins(0, 6, 0, 6)
        tile.addWidget(self.placeholder, 0, 0, Qt.AlignmentFlag.AlignCenter)
        # "May not work" on a mod whose title says Discontinued, Broken, Testing… (mod_warnings; 23 Dec). Over the
        # picture's foot, so the name's line and the card's height stay as they are. Made only when true.
        self.warning = None
        if title_warning(item.title):
            from ..components import Pill
            self.warning = Pill(WARNING_LABEL, "warning")
            self.warning.setToolTip(plain_tip(WARNING_HINT))
            tile.addWidget(self.warning, 0, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        from ..components import OneLine
        self.title = OneLine(item.title, "row-title")
        self.title.setProperty("elides", True)   # a long name ends in "…": the whole of it on hover and in Details
        self.title.setMinimumHeight(PILL_HEIGHT)   # the name and Installed beside it share one middle line
        # The name has its line to itself but for Installed, in the corner (22 Dec, shot 01 at 1024: beside two
        # pills it was "Sna / Buil / Plus"). "In My mods" goes on the author's line. Each pill is made only when
        # true (a pill restyles slowly).
        self.top = QHBoxLayout()
        self.top.setSpacing(8)
        self.top.addWidget(self.title, 1)
        texts.addLayout(self.top)
        self.by = None   # "by <author>", grey, under the name; nothing without an author
        self.by_row = QHBoxLayout()
        self.by_row.setSpacing(8)
        if item.author:
            self.by = OneLine(f"by {item.author}", "small")
            self.by.setProperty("elides", True)
            self.by_row.addWidget(self.by, 0, Qt.AlignmentFlag.AlignVCenter)
        self.by_row.addStretch(1)
        texts.addLayout(self.by_row)
        self.facts = FactsLine(card_facts(item))
        set_shown(self.facts, bool(self.facts.text()))
        texts.addWidget(self.facts)
        texts.addStretch(1)
        from .mods_doctor import FlowLayout
        self.actions = FlowLayout(6)
        self.icons = []   # (button, icon name): what set_compact takes away and gives back
        words = words or "Add to list"
        self.button = self.action(words, lambda: self.add.emit(self.item), "secondary", "Plus")
        self.button.setAccessibleName(f"{words} {item.title}")
        self.world_button = None
        if world:
            self.world_button = self.action("Add to world", lambda: self.world.emit(self.item), "secondary", "Worlds")
            self.world_button.setAccessibleName(f"Add {item.title} to a world")
        self.more = None
        if details:
            self.more = self.action(details, lambda: self.opened.emit(self.item), "ghost", "Info")
            self.more.setAccessibleName(f"{details}: {item.title}")
        texts.addLayout(self.actions)
        row.addLayout(texts, 1)
        self.installed_pill = self.in_list = None
        self.lists_words, self.on_pc = "", False
        self.set_installed(installed)
        self.set_in_list(in_list)

    def action(self, words, slot, kind, icon_name):
        made = button(words, slot, kind, None if self.compact else icon_name)
        made.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.icons.append((made, icon_name))
        self.actions.addWidget(made)
        return made

    # The buttons' row -----------------------------------------------------------------------------------------
    def row_width(self, icons):
        """The buttons on one row, with or without their icons."""
        extra = self.icon_extra()
        width = self.actions.gap * (len(self.icons) - 1)
        for made, _name in self.icons:
            width += made.sizeHint().width() - (0 if made.icon().isNull() else extra) + (extra if icons else 0)
        return width

    def icon_extra(self):
        """What an icon adds to a button's width (the same for every button: one size, one gap)."""
        if BrowseCard.icon_room is None:
            from ..components import BUTTON_ICON, spaced_icon
            from PySide6.QtGui import QIcon
            from PySide6.QtCore import QSize
            probe = button("Add", None, "secondary")
            bare = probe.sizeHint().width()
            probe.setIcon(spaced_icon("Plus", "text", BUTTON_ICON))
            probe.setIconSize(QSize(BUTTON_ICON + ICON_GAP, BUTTON_ICON))
            BrowseCard.icon_room = max(0, probe.sizeHint().width() - bare)
            probe.setIcon(QIcon())
            probe.deleteLater()
        return BrowseCard.icon_room

    def beside(self):
        """What a card's width holds besides its words: its border, its margins, the picture and the gap."""
        self.ensurePolished()
        margins = self.contentsMargins()   # the card's border
        return margins.left() + margins.right() + 2 * self.MARGIN + BROWSE_PICTURE + self.GAP

    def words_room(self, width=None):
        """The width beside the picture in a card ``width`` px wide (its own by default)."""
        return (self.width() if width is None else width) - self.beside()

    def least_width(self):
        """The narrowest this card keeps its buttons on one row (without their icons)."""
        return self.beside() + self.row_width(False)

    def minimumSizeHint(self):   # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(max(hint.width(), self.least_width()), hint.height())

    def set_compact(self, compact):
        if bool(compact) == self.compact:
            return
        self.compact = bool(compact)
        from ..components import BUTTON_ICON, spaced_icon
        from PySide6.QtGui import QIcon
        for made, name in self.icons:
            if self.compact:
                made.setIcon(QIcon())
            else:
                tint = "text" if made.property("kind") == "secondary" else "secondary"
                made.setIcon(spaced_icon(name, tint, BUTTON_ICON))
                made.setIconSize(QSize(BUTTON_ICON + ICON_GAP, BUTTON_ICON))
        self.actions.invalidate()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.set_compact(self.words_room() < self.row_width(True))

    def set_installed(self, installed):
        if bool(installed) == self.on_pc:
            return
        self.on_pc = bool(installed)
        if self.installed_pill is None:
            from ..components import Pill
            self.installed_pill = Pill("Installed", "success")
            self.top.addWidget(self.installed_pill, 0, Qt.AlignmentFlag.AlignTop)
        else:
            set_shown(self.installed_pill, self.on_pc)

    def set_in_list(self, words):
        if words == self.lists_words:
            return
        self.lists_words = words
        if self.in_list is None:
            from ..components import Pill
            self.in_list = Pill(words, "success")
            self.by_row.insertWidget(self.by_row.count() - 1, self.in_list, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            if words:
                self.in_list.set(words, "success")
            set_shown(self.in_list, bool(words))

    def show_picture(self, pixmap, fade=False):
        self.placeholder.hide()
        self.picture.set_picture(pixmap, fade)

    def mousePressEvent(self, event):   # noqa: N802
        if self.details and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.opened.emit(self.item)
            return
        super().mousePressEvent(event)


def on_screen(widget, rect):
    """``rect`` of ``widget`` as its window last drew it: (the pixels, their scale, where they start against the
    rect's own corner in device pixels), copied from the window's backing store (a millisecond or two; nothing
    is drawn again). None when the store can't be read."""
    from PySide6.QtGui import QImage
    try:
        window = widget.window()
        store = window.backingStore()
        device = store.paintDevice() if store is not None else None
        if not isinstance(device, QImage) or device.isNull():
            return None
        ratio = device.devicePixelRatio()
        corner = widget.mapTo(window, rect.topLeft())
        x, y = corner.x() * ratio, corner.y() * ratio
        area = QRect(round(x), round(y), round(rect.width() * ratio), round(rect.height() * ratio))
        area = area.intersected(device.rect())
        if area.isEmpty():
            return None
        picture = device.copy(area)
        picture.setDevicePixelRatio(1.0)
        return picture, ratio, QPointF(area.x() - x, area.y() - y)
    except (RuntimeError, AttributeError):
        return None


class ResultsSwap(QWidget):
    """The results changing in one crossfade (23 Dec, the owner: "the cards jump and ghost when I filter").

    When the filters, the tab or the words change, this lies over the results showing them exactly as they were
    on screen (a copy of the window's own pixels, so nothing shifts by a hair) while the next ones are made
    under it. Once those are whole, it fades away over them: the old results fade out as the new ones fade in,
    and nothing half made is ever seen. Results that take long dim under "Loading mods…" meanwhile."""

    ended = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        from ..frame_clock import ClockAnimation
        self.home = parent     # where it lives; a page turn lends it to the scrolling window (begin's ``over``)
        self.still = None
        self.ratio, self.nudge = 1.0, QPointF()
        self.level = 1.0       # the still's opacity: 1 while it holds, down to 0 as it fades
        self.veil = 0.0        # the dimming over a still that waits long
        self.phase = "idle"    # "hold" (the still, whole), "fade" (it goes), "idle" (not there)
        self.phases = []       # the phases since the last begin, in order
        self.run = ClockAnimation(self, big=True)
        self.run.valueChanged.connect(self._step)
        self.run.finished.connect(self._finished)
        self.wait = QTimer(self)
        self.wait.setSingleShot(True)
        self.wait.setInterval(SWAP_WAIT_MS)
        self.wait.timeout.connect(self.dim)
        self.hide()

    def begin(self, rect, over=None):
        """Hold what ``rect`` (in the parent's coordinates) shows now; False when it can't be copied. ``over``:
        the widget to lie over instead of its own parent (a page turn: the window the page scrolls in, so the
        page can go to its top under the still)."""
        self.run.stop()
        self.wait.stop()
        self.lie_over(over or self.home)
        found = on_screen(self.parentWidget(), rect) if not rect.isEmpty() else None
        if found is None:
            self.end()
            return False
        self.still, self.ratio, self.nudge = found
        self.level, self.veil = 1.0, 0.0
        self.phase = "hold"
        self.phases = ["hold"]
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)   # nothing under it is pressed
        self.setGeometry(rect)
        self.show()
        self.raise_()
        self.update()
        self.wait.start()
        return True

    def dim(self):
        if self.phase != "hold":
            return
        from ..components import reduces_motion
        if reduces_motion():
            return self._step(1.0)
        self.run.stop()
        self.run.setDuration(SWAP_VEIL_MS)
        self.run.setStartValue(0.0)
        self.run.setEndValue(1.0)
        self.run.start()

    def reveal(self):
        """The next results are whole under it: fade away (at once with reduced motion)."""
        if self.phase != "hold":
            return
        from ..components import motion_ms
        self.wait.stop()
        self.run.stop()
        length = motion_ms(SWAP_FADE)
        if not length or not self.isVisible():
            return self.end()
        self.phase = "fade"
        self.phases.append("fade")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.run.setDuration(length)
        self.run.setStartValue(1.0)
        self.run.setEndValue(0.0)
        self.run.start()

    def lie_over(self, parent):
        if self.parentWidget() is not parent and shiboken6.isValid(parent):
            self.hide()
            self.setParent(parent)

    def end(self):
        self.run.stop()
        self.wait.stop()
        self.still = None
        self.hide()
        self.lie_over(self.home)
        if self.phase != "idle":
            self.phase = "idle"
            self.phases.append("idle")
            self.ended.emit()

    def _step(self, value):
        if self.phase == "fade":
            self.level = float(value)
        elif self.phase == "hold":
            self.veil = float(value)
        self.update()

    def _finished(self):
        if self.phase == "fade":
            self.end()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        if self.still is None:
            return
        from ..theme import color
        painter = QPainter(self)
        painter.setOpacity(self.level)
        painter.save()
        painter.scale(1 / self.ratio, 1 / self.ratio)
        painter.drawImage(self.nudge, self.still)   # pixel for pixel where the window had them
        painter.restore()
        if self.veil <= 0.0:
            return
        shade = color("canvas")
        shade.setAlphaF(0.6 * self.veil)
        painter.fillRect(self.rect(), shade)
        painter.setOpacity(self.level * self.veil)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = self.fontMetrics()
        width, height = metrics.horizontalAdvance(LOADING) + 28, metrics.height() + 14
        box = QRect((self.width() - width) // 2, min(20, max(0, self.height() - height)), width, height)
        painter.setPen(color("dialogBorder"))
        painter.setBrush(color("dialog"))
        painter.drawRoundedRect(box, height / 2, height / 2)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), LOADING)


class Pager(QWidget):
    """Browse's pages: "‹ Previous  1 2 3 … N  Next ›" (23 Dec, the owner: pages, not loading more on scroll).
    ``picked`` carries the page asked for. Its buttons are made once and only renamed after that (a button
    restyles slowly), and they wrap onto a second row in a narrow window."""

    picked = Signal(int)
    SLOTS = 7   # the most numbers page_entries gives

    def __init__(self):
        super().__init__()
        from .mods_doctor import FlowLayout
        row = FlowLayout(6)
        self.setLayout(row)
        self.current, self.last, self.more = 1, 1, False
        self.previous = self.make(PREVIOUS, lambda: self.step(-1))
        self.previous.setAccessibleName("Previous page")
        row.addWidget(self.previous)
        self.numbers, self.gaps = [], []
        for slot in range(self.SLOTS):
            if slot == self.SLOTS - 1:
                self.add_gap(row)   # the run left out before the last page
            made = self.make("", None)
            made.number = None
            made.clicked.connect(lambda _checked=False, made=made: self.pick(made.number))
            made.hide()
            self.numbers.append(made)
            row.addWidget(made)
            if slot == 0:
                self.add_gap(row)   # the run left out after page 1
        self.next = self.make(NEXT, lambda: self.step(1))
        self.next.setAccessibleName("Next page")
        row.addWidget(self.next)
        self.set(1, 1)

    @staticmethod
    def make(words, action):
        made = button(words, action, "ghost")
        made.setProperty("scale", "small")
        made.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return made

    def add_gap(self, row):
        gap = label("…", "small")
        gap.setAccessibleName("More pages")
        gap.hide()
        self.gaps.append(gap)
        row.addWidget(gap)

    def set(self, current, last, more=False):
        """Page ``current`` of the ``last`` one known; ``more``: pages follow the last one known (Next stays)."""
        last = max(1, int(last), int(current))
        current = max(1, int(current))
        self.current, self.last, self.more = current, last, bool(more)
        entries = page_entries(current, last)
        after_first = len(entries) > 2 and entries[1] is None
        before_last = len(entries) > 3 and entries[-2] is None
        numbers = [number for number in entries if number is not None]
        slots = self.numbers[:len(numbers) - 1] + [self.numbers[-1]] if before_last else self.numbers[:len(numbers)]
        for made in self.numbers:
            if made not in slots:
                made.number = None
                set_shown(made, False)
        for made, number in zip(slots, numbers):
            if made.number != number:
                made.number = number
                made.setText(str(number))
            kind = "primary" if number == current else "ghost"
            if made.property("kind") != kind:
                made.setProperty("kind", kind)
                repolish(made)
            made.setAccessibleName(f"Page {number}{', shown now' if number == current else ''}")
            set_shown(made, True)
        set_shown(self.gaps[0], after_first)
        set_shown(self.gaps[1], before_last)
        self.previous.setEnabled(current > 1)
        self.next.setEnabled(current < last or self.more)
        self.layout().invalidate()

    def shown_numbers(self):
        """What it shows between Previous and Next, left to right ("…" for a run left out)."""
        row, shown = self.layout(), []
        for index in range(row.count()):
            widget = widget_at(row, index)
            if widget in (self.previous, self.next) or widget.isHidden():
                continue
            shown.append("…" if widget in self.gaps else widget.number)
        return shown

    def pick(self, number):
        if number is not None and number != self.current:
            self.picked.emit(number)

    def step(self, by):
        number = self.current + by
        if number >= 1 and (number <= self.last or self.more):
            self.picked.emit(number)


class WorkshopResults(QWidget):
    """The search field and its results. ``add`` carries a WorkshopItem; ``is_added(id)`` says whether one is
    already in the list. ``browse`` (the Mods page): mods at once, sort tabs, filters and numbered pages;
    ``in_lists(id)`` then gives a card's "In My mods" words ("" for none)."""

    add = Signal(object)
    opened = Signal(object)   # a WorkshopItem whose details were asked for (with ``details_words``)
    browsing = Signal(bool)   # (browse only) whether mods are listed without words: the page's hint hides

    def __init__(self, is_added, workshop=None, pictures=None, add_words="Add", details_words="", browse=False,
                 in_lists=None, pasted=None, on_world=None, installed=None, lists_loading=None):
        super().__init__()
        # (browse) True while your lists are being read: the first cards wait for them (HOLD_MS at most), so a
        # card never grows when its "In <list>" pill arrives after it (22 Dec, shots 01 and 14)
        self.lists_loading = lists_loading or (lambda: False)
        self.held_since = None
        self.pasted = pasted             # (a world's mods) text -> its Workshop ids: the page adds those itself
        self.on_world = on_world         # (browse) Add to world for a WorkshopItem; no button without it
        self.installed = installed or (lambda _mod_id: False)   # (browse) on this PC: the card's Installed
        self.add_words = add_words
        self.details_words = details_words
        self._pictures = pictures   # mod_pictures.Pictures; the app's shared one (disk cache) by default
        self.is_added = is_added
        self.in_lists = in_lists or (lambda _mod_id: "")
        self._workshop = workshop   # None: the app's provider at each search (sharever.app's once it's live)
        self.browse = browse
        self.side = BROWSE_PICTURE if browse else PICTURE   # a card's picture
        self.page = None
        self.shown = 0
        self.asked = ""
        self.wanted = None   # what is on its way now: the words, or (browse) the query and its page
        self.reads = NewestRead(self, "workshop browse" if browse else "workshop search")
        self.cards = []
        self.card_ids = {}   # mod id -> its card: a picture that arrives finds its card at once
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self.field = QLineEdit()
        self.field.setPlaceholderText("Search Workshop mods by name")
        self.field.setAccessibleName("Search Workshop mods by name")
        self.field.setClearButtonEnabled(True)
        self.field.setMaxLength(300)   # a Workshop link with its extras; words are cut to MAX_TEXT when sent
        self.field.textChanged.connect(self.typed)
        self.field.returnPressed.connect(self.start)
        # The field, and what a page puts beside it (add_beside): under it when the field would get too short for
        # its own words
        self.field_row = SpillRow(spacing=10, room=290)
        self.field_row.addWidget(self.field)
        box.addLayout(self.field_row)
        if browse:
            self.field.setPlaceholderText(PLACEHOLDER)
            self.field.setAccessibleName(PLACEHOLDER)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(TYPING_MS)
        self.timer.timeout.connect(self.start)
        if browse:
            self.build_browse(box)
        self.status = label("", "small", wrap=True)
        self.status.hide()
        box.addWidget(self.status)
        # Under an empty filtered answer: back to every mod in one press
        self.show_all = button("Show all", self.pick_all, "secondary", "Puzzle")
        self.show_all.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_all.hide()
        box.addWidget(self.show_all, 0, Qt.AlignmentFlag.AlignLeft)
        self.list = QVBoxLayout()
        self.list.setSpacing(8)
        box.addLayout(self.list)
        if browse:
            box.addWidget(self.grid_host)
            box.addLayout(self.footer_row)
            box.addWidget(self.pager)
        self.more = button("Show more", self.show_more, "ghost", "Expand")
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more.hide()
        box.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        if browse:
            box.addStretch(1)   # height held for the window's place in the page (hold_page) stays under the list
            self.swap = swap = ResultsSwap(self)
            # A still lent to the scrolling window never outlives the results it stood for
            self.destroyed.connect(lambda _gone=None: shiboken6.isValid(swap) and swap.deleteLater())

    def add_beside(self, widget):
        """A button beside the field (the Mods page: Import a Steam Collection, Build a pack)."""
        self.field_row.addWidget(widget)

    # Searching
    def typed(self, _text):
        if not ws.search_text(self.field.text()):
            self.timer.stop()
            self.asked = ""
            self.reads.drop()   # an answer still on its way is to words that aren't there any more
            self.wanted = None
            if self.browse:
                return self.restart()   # back to browsing: its pages are kept, so it shows at once
            self.show_page(None)
            return
        if self.pasted is not None and self.pasted(self.field.text()):
            self.timer.stop()
            self.asked, self.wanted = "", None
            self.reads.drop()
            return self.show_page(None)   # links and IDs: the page's Add takes them, nothing to search for
        if ws.pasted_id(self.field.text()):
            return self.start()   # a pasted ID or link: nothing more is coming, show that mod now
        self.timer.start()

    @property
    def workshop(self):
        return self._workshop or ws.provider()

    @property
    def loading(self):
        """True while an answer is on its way for what is wanted now."""
        return self.wanted is not None

    def start(self):
        self.timer.stop()
        if self.browse:
            return self.restart()
        if self.pasted is not None and self.pasted(self.field.text()):
            return
        pasted = ws.pasted_id(self.field.text())
        text = pasted or ws.search_text(self.field.text())
        if not text or text.casefold() == self.asked.casefold() and (self.page is not None or self.wanted == text):
            return   # shown already, or still being searched
        self.asked = text
        hit = getattr(self.workshop, "searcher", None)
        hit = hit.cached(text) if hit is not None and not pasted else None
        if hit is not None:
            self.reads.drop()
            self.wanted = None
            return self.show_page(hit)
        self.page = None
        self.clear_cards()   # nothing of the search before stays while this one is on its way
        self.say(SEARCHING)
        workshop = self.workshop
        self.wanted = text

        def work(text=text):
            try:
                if pasted:   # a pasted ID or link: that one mod, if Steam confirms it
                    found = tuple(workshop.items([pasted]).values())
                    return text, ws.SearchPage(text, found, len(found))
                return text, workshop.search(text)
            except ws.SearchUnavailable as error:
                return text, (str(error) if str(error) == ws.RATE_LIMITED else None)
            except Exception:   # noqa: BLE001 - a reply nobody expected: the fallback, never a crash
                return text, None

        self.reads.ask(work, self.arrived, read_later)

    def arrived(self, answer):
        text, page = answer
        if text != self.asked:
            return   # typing went on: a newer search is coming
        self.wanted = None
        if page is None or isinstance(page, str):
            self.page = None
            self.clear_cards()
            return self.say(unavailable_words(False, self.pasted is not None, page or ""))
        self.show_page(page)

    def say(self, text, show_all=False):
        self.status.setText(text)
        self.status.setVisible(bool(text))
        if hasattr(self, "show_all"):
            set_shown(self.show_all, bool(text) and show_all)

    # Showing
    def clear_cards(self):
        for card in self.cards:
            self.list.removeWidget(card)
            if self.browse:
                self.block_of(card).removeWidget(card)
            card.hide()
            card.deleteLater()
        if self.browse and self.cards:
            self.compact_cards = self.cards[-1].compact
        self.cards = []
        self.card_ids = {}
        if self.browse:
            for host, _grid in self.blocks[1:]:   # the first block stays (``grid``)
                self.blocks_box.removeWidget(host)
                host.hide()
                host.deleteLater()
            del self.blocks[1:]
        self.shown = 0
        self.more.hide()

    def show_page(self, page):
        self.page = page
        self.clear_cards()
        if page is None:
            return self.say("")
        if not page.items:
            return self.say(no_results_words(False, self.pasted is not None, (), bool(ws.pasted_id(self.asked))))
        self.say("")
        self.show_more()

    def show_more(self):
        items = self.page.items if self.page is not None else ()
        fresh = items[self.shown:self.shown + FIRST_SHOWN]
        for item in fresh:
            card = self.make_card(item)
            self.list.addWidget(card)
            self.cards.append(card)
        self.shown += len(fresh)
        self.more.setVisible(self.shown < len(items))
        self.ask_pictures([item for item in fresh if item.preview_url])

    def make_card(self, item):
        """One result card, its picture from the cache when it is there, its signals joined to this list's.
        Browse makes a BrowseCard (board M01), the plain search a ResultCard."""
        if self.browse:
            # Made as the card before it is (its buttons with or without icons): the card's width settles it
            card = BrowseCard(item, self.add_words, self.details_words, in_list=self.in_lists(item.id),
                              installed=self.installed(item.id), world=self.on_world is not None,
                              compact=self.cards[-1].compact if self.cards else self.compact_cards)
            card.world.connect(self.on_world or (lambda _item: None))
        else:
            card = ResultCard(item, self.is_added(item.id), self.add_words, self.details_words)
        held = self.pictures.cached(item.id, self.side, self.devicePixelRatioF())
        if held is not None:
            card.show_picture(held)
            card.pictured = True
        card.add.connect(self.add.emit)
        card.opened.connect(self.opened.emit)
        self.card_ids[item.id] = card
        return card

    @property
    def pictures(self):
        if self._pictures is None:
            from .. import mod_pictures
            self._pictures = mod_pictures.shared()
        return self._pictures

    def ask_pictures(self, items):
        """Pictures come from the disk cache or Steam, decoded and scaled off the UI thread (mod_pictures);
        each card keeps its same-size placeholder until its own arrives, so nothing moves."""
        def arrived(mod_id, pixmap):
            card = self.card_ids.get(mod_id)
            if card is not None and shiboken6.isValid(card):
                card.show_picture(pixmap, fade=True)   # it came from the network or the disk: fade in

        self.pictures.want(self, [(item.id, item.preview_url) for item in items], self.side,
                           self.devicePixelRatioF(), arrived)

    def prefetch(self, items):
        """The pictures of a page that just arrived, fetched and decoded ahead on one thread (mod_pictures): the
        cards below the window, and the next page's as it comes, show theirs at once when scrolled to."""
        prefetch = getattr(self.pictures, "prefetch", None)
        wanted = [(item.id, item.preview_url) for item in items if item.preview_url]
        if callable(prefetch) and wanted:
            prefetch(wanted, self.side, self.devicePixelRatioF())

    def refresh_added(self):
        if self.browse and self.queue and not self.batches.isActive() and not self.holding():
            self.batches.start()   # the lists arrived: the waiting cards now, with their pills
        for card in self.cards:
            if self.browse:
                card.set_in_list(self.in_lists(card.item.id))
                card.set_installed(self.installed(card.item.id))
            else:
                card.set_added(self.is_added(card.item.id))

    # Browse ------------------------------------------------------------------------------------------------
    def build_browse(self, box):
        from ..theme import TabStrip
        self.sort = None           # the chosen tab's sort
        self.tags = ()             # the chosen filters' tags (all must be on a mod)
        self.query = None          # (text, sort, tags) the cards show
        self.view_page = 1         # the numbered page shown or on its way (two server pages: workshop_search)
        self.has_next = False      # pages follow the one shown
        self.total = None          # how many mods the query has, when the server says (it stops at 1,200)
        self.end_view = None       # the true last page, once one was seen to be it
        self.seen_views = 0        # the highest page that arrived for this query
        self.counts = {}           # page -> the mods it had
        self.failed = ""
        self.queue = []            # items waiting for their cards (a few per event)
        self.filter_tags = ()
        self.chips = {}
        self.columns = 0
        self.compact_cards = False   # the last cards' buttons had no icons: the next ones start so
        self._scroll = None
        self.sort_row = QWidget()
        sorts = QHBoxLayout(self.sort_row)
        sorts.setContentsMargins(0, 0, 0, 0)
        sorts.setSpacing(12)
        self.sort_tabs = TabStrip()
        for key, words in ws.SORTS:
            tab = self.sort_tabs.add(key, words, lambda k=key: self.pick_sort(k))
            tab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            tab.setToolTip(plain_tip(ws.SORT_TIPS.get(key, "")))
        sorts.addWidget(self.sort_tabs, 0, Qt.AlignmentFlag.AlignVCenter)
        self.best_match = label(BEST_MATCH, "small", wrap=True)
        self.best_match.hide()
        sorts.addWidget(self.best_match, 1, Qt.AlignmentFlag.AlignVCenter)
        sorts.addStretch()
        self.sort_row.hide()
        box.addWidget(self.sort_row)
        from .mods_community import ChipRow
        self.filter_row = ChipRow(chosen=lambda chip: any(self.chips.get(tag) is chip for tag in self.tags))
        self.filters = self.filter_row.flow   # one line; More shows the chips a narrow window has no room for
        self.all_chip = self.chip("All", self.pick_all)
        self.filters.addWidget(self.all_chip)
        self.filter_row.hide()
        box.addWidget(self.filter_row)
        self.filters_later = label(FILTERS_LATER, "small")
        self.filters_later.hide()
        box.addWidget(self.filters_later)
        self.grid_host = QWidget()
        self.blocks_box = QVBoxLayout(self.grid_host)
        self.blocks_box.setContentsMargins(0, 0, 0, 0)
        self.blocks_box.setSpacing(10)   # the grid's own row spacing between its blocks
        self.blocks = []                 # (host, QGridLayout) of BLOCK cards each, top to bottom
        self.grid = self.make_block()    # the first block, always there
        self.footer_row = QHBoxLayout()
        self.footer_row.setSpacing(10)
        self.footer = label("", "small")
        self.footer.hide()
        self.footer_row.addWidget(self.footer, 0, Qt.AlignmentFlag.AlignVCenter)
        self.retry = button("Try again", self.try_again, "secondary", "Refresh")
        self.retry.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.retry.hide()
        self.footer_row.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignVCenter)
        self.footer_row.addStretch()
        self.pager = Pager()
        self.pager.picked.connect(self.go_to)
        self.pager.hide()
        self.batches = QTimer(self)
        self.batches.setSingleShot(True)
        self.batches.setInterval(0)
        self.batches.timeout.connect(self.add_batch)
        self.settle = QTimer(self)   # a scroll's checks wait for the scrolling to pause a moment
        self.settle.setSingleShot(True)
        self.settle.setInterval(40)
        self.settle.timeout.connect(self.look_around)
        self.set_filter_tags(FILTER_TAGS)   # the same chips always (mod_tags.STEAM_FILTERS): label -> Steam tag

    def chip(self, words, action, tip=""):
        chip = button(words.replace("&", "&&"), action, "secondary")   # one "&" would be a shortcut mark
        chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        chip.setAccessibleName(f"Filter: {words}")
        if tip:
            chip.setToolTip(plain_tip(tip))
        return chip

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        if self.browse:
            self.watch_scroll()
            if self.query is None:
                self.restart()   # the first open, or sharever.app's search became live since
            else:
                self.settle.start()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.check_columns()

    def eventFilter(self, watched, event):   # noqa: N802
        if event.type() == QEvent.Type.Resize and self._scroll is not None and watched is self._scroll.viewport():
            self.check_columns()
        return False

    def check_columns(self):
        if self.browse and self.column_count() != self.columns:
            self.place_cards()

    def column_count(self):
        """2 above TWO_COLUMNS, else 1 (at 760 px and less, one card a row: board M23). The width is the room the
        window gives: two columns hold the cards at least two cards wide, so a page that narrowed stayed wider
        than the window, cut at its right edge (22 Dec, x15: "Enter a code" as "Ent", a column of cards cut)."""
        width = self.width()
        scroll = self._scroll
        page = scroll.widget() if scroll is not None else None
        if page is not None:
            width -= max(0, page.width() - scroll.viewport().width())   # what the page has more than its window
        two = 12 + 2 * self.cards[0].minimumSizeHint().width() if self.cards else 0   # two cards at their least
        return 2 if width > TWO_COLUMNS and width >= two else 1

    def place_cards(self):
        self.columns = self.column_count()
        for card in self.cards:
            self.block_of(card).removeWidget(card)
        for _host, grid in self.blocks:
            self.stretch_columns(grid)
        for index, card in enumerate(self.cards):
            self.place(card, index)
        for host, grid in self.blocks[1:]:
            host.setVisible(grid.count() > 0)   # fewer blocks than before: an empty one takes no room

    # The grid is a column of blocks of BLOCK cards, each its own QGridLayout with the same columns and spacing:
    # a batch of cards lays out only the last block (22 Dec review: with ~1,200 cards in one grid, every batch
    # laid all of them out again). BLOCK is a multiple of both column counts, so the rows line up across blocks.
    def make_block(self):
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        self.stretch_columns(grid)
        self.blocks_box.addWidget(host)
        self.blocks.append((host, grid))
        return grid

    def stretch_columns(self, grid):
        columns = self.columns or self.column_count()
        for column in range(2):
            grid.setColumnStretch(column, 1 if column < columns else 0)

    def block_of(self, card):
        host = card.parentWidget()
        return next((grid for block, grid in self.blocks if block is host), self.grid)

    def place(self, card, index):
        number, at = divmod(index, self.block_cards())
        while len(self.blocks) <= number:
            self.make_block()
        if number and self.blocks[number][0].isHidden():
            self.blocks[number][0].show()
        grid = self.blocks[number][1]
        grid.addWidget(card, at // self.columns, at % self.columns)
        # Qt leaves out the gaps beside empty columns: a block with less than one row had wider cards than the others.
        grid.setContentsMargins(0, 0, max(0, self.columns - 1 - at) * grid.horizontalSpacing(), 0)

    def block_cards(self):
        """Cards in a block: whole rows, so the rows line up across blocks."""
        return BLOCK - BLOCK % max(1, self.columns)

    def watch_scroll(self):
        """Join the scroll area the page sits in (the window wraps every page in one)."""
        scroll = self.parentWidget()
        while scroll is not None and not isinstance(scroll, QScrollArea):
            scroll = scroll.parentWidget()
        if scroll is self._scroll:
            return
        if self._scroll is not None and shiboken6.isValid(self._scroll):
            self._scroll.viewport().removeEventFilter(self)
        self._scroll = scroll
        if scroll is not None:
            scroll.viewport().installEventFilter(self)   # a narrower window: one column, even if the page can't be
            bar = scroll.verticalScrollBar()
            bar.valueChanged.connect(lambda _value: self.settle.start())
            bar.valueChanged.connect(self.trim_hold)
            bar.rangeChanged.connect(lambda _low, _high: self.settle.start())

    def current(self):
        pasted = ws.pasted_id(self.field.text())
        if pasted:
            return "#" + pasted, ws.RELEVANCE, ()   # one mod by its ID: no sort, no filters
        text = ws.search_text(self.field.text())
        return text, ws.RELEVANCE if text else self.sort, self.tags

    def restart(self):
        """The words, the tab or the filters changed: the list starts again from page 1 (kept pages at once)."""
        sorts = self.workshop.sorts()
        if self.sort not in sorts:
            self.sort = sorts[0] if sorts else None
        text = ws.search_text(self.field.text()) or ws.pasted_id(self.field.text())
        if not sorts and not text:   # only words can be searched (sharever.app's search isn't live yet)
            self.query = None
            self.reads.drop()
            self.wanted = None
            self.end_swap()
            self.clear_cards()
            self.footer_line("")
            set_shown(self.pager, False)
            self.say("")
            self.update_controls()
            self.browsing.emit(False)
            return
        query = self.current()
        rows = [(row, row.y()) for row in (self.sort_row, self.filter_row, self.filters_later) if not row.isHidden()]
        self.update_controls()
        if query == self.query:
            self.browsing.emit(not text)
            return
        # The rows above the grid come or go with a pasted ID: then the still starts at their top
        moved = [row for row, _y in rows] != [row for row in (self.sort_row, self.filter_row, self.filters_later)
                                              if not row.isHidden()]
        self.begin_swap(min((y for _row, y in rows), default=None) if moved else None)
        self.query = query
        self.browsing.emit(not text)
        self.total, self.end_view, self.seen_views, self.counts = None, None, 0, {}
        self.open_view(1)

    def go_to(self, number):
        """A page picked in the pager: one crossfade to it, from the top of the page."""
        number = max(1, min(ws.MAX_VIEW, int(number)))
        if self.query is None or number == self.view_page:
            return
        self.begin_turn()
        self.open_view(number)

    def open_view(self, number):
        self.batches.stop()
        self.queue = []
        self.clear_cards()
        self.view_page, self.has_next, self.failed = number, False, ""
        self.footer_line("")
        self.load_view()

    def load_view(self):
        """Ask for the page wanted (its two server pages, in one read off the UI thread; kept ones at once)."""
        if self.query is None or self.wanted == (self.query, self.view_page):
            return False
        query, number, workshop = self.query, self.view_page, self.workshop
        pasted = query[0].startswith("#")
        hit = None if pasted else ws.browse_view(workshop, *query, view=number, kept_only=True)
        if hit is not None:
            self.reads.drop()   # what was asked for before is not wanted any more
            self.view_arrived((query, number, hit))
            return True
        self.wanted = (query, number)
        if self.cards or self.queue:
            self.footer_line(LOADING_MORE)
        elif self.swap.phase != "hold":   # under the still nothing moves: it says "Loading mods…" itself
            self.say(SEARCHING if query[0] else LOADING)

        def work():
            try:
                if pasted:   # a pasted ID or link: that one mod, if Steam confirms it
                    found = workshop.items([query[0][1:]])
                    return query, number, ws.BrowseView(tuple(found.values()), False, 1)
                return query, number, ws.browse_view(workshop, *query, view=number)
            except ws.SearchUnavailable as error:
                return query, number, str(error) or ws.BROWSE_LATER
            except Exception:   # noqa: BLE001 - a reply nobody expected: a calm line, never a crash
                return query, number, ws.BROWSE_LATER

        self.reads.ask(work, self.view_arrived, read_later)
        return True

    def view_arrived(self, answer):
        query, number, found = answer
        self.wanted = None
        if query != self.query or number != self.view_page:
            self.load_view()   # the words, tab, filters or page changed meanwhile: what is wanted now
            return
        if isinstance(found, str):
            self.failed = found
            if self.cards or self.queue:
                self.say("")
                self.footer_line(MORE_FAILED, retry=True)
            else:
                self.say(unavailable_words(True, False, found))
                self.footer_line("", retry=True)
            self.show_pager()
            self.reveal_swap()
            return
        text, sort, tags = query
        if text.startswith("#"):
            found = ws.BrowseView(found.items, False, 1, ws.RELEVANCE, ())
        if not text and found.sort != sort:      # a server without this sort: say what the list really is
            self.sort = found.sort
        if tuple(found.tags) != tuple(tags):     # a server without tags: the filters go, the list is unfiltered
            self.tags = tuple(found.tags)
        self.query = (text, ws.RELEVANCE if text else self.sort, self.tags)
        self.update_controls()
        if found.total is not None:
            self.total = found.total
        if number > 1 and not found.items and not found.failed:
            # Past the end (a total that was too high, or a last page that was exactly full): the page before
            # is the last one, and it is the one shown
            self.end_view = number - 1
            self.view_page = number - 1
            self.load_view()
            return
        # The page before an empty one is the last, whatever the server says follows it: no Next there
        self.has_next, self.failed = found.has_next and self.end_view != number, found.failed
        self.seen_views = max(self.seen_views, number)
        self.counts[number] = len(found.items)
        if not found.has_next and not found.failed and self.really_ends(number, len(found.items)):
            self.end_view = number
        fresh = [item for item in found.items if item.id not in self.card_ids]   # a retry adds the missing half
        if number == 1 and not found.items and not self.has_next:
            # words search every category (the filters only lift their mods): never "none have these tags"
            tags = () if text else self.tags
            self.say(no_results_words(True, False, tags, text.startswith("#")), show_all=bool(tags))
        else:
            self.say("")
        self.pager.set(number, self.last_view(), self.has_next)   # shown once the cards are whole (page_done)
        self.queue.extend(fresh)
        self.prefetch(fresh)
        if self.queue:
            self.batches.start()
        else:
            self.page_done()

    def really_ends(self, number, count):
        """Whether a page without a next one is the list's true end, or only the last page the server gives
        (its page 100; its total stops at 1,200 too, so a total of that many says nothing)."""
        if number < ws.MAX_VIEW:
            return True
        most = ws.MAX_VIEW * ws.VIEW_SIZE
        return self.total < most if self.total is not None else count < ws.VIEW_SIZE

    def last_view(self):
        """The last page the pager names: the true last one once seen, else the total's, else the pages seen."""
        if self.end_view is not None:
            return self.end_view
        return max(self.seen_views, self.view_page, ws.view_count(self.total) or 1)

    def mods_in_all(self):
        """How many mods the list has, for its last page's words: the server's total when it ends on that page
        too, else the mods the pages had."""
        if self.total is not None and ws.view_count(self.total) == self.end_view:
            return self.total
        return sum(self.counts.get(number, ws.VIEW_SIZE) for number in range(1, (self.end_view or 0) + 1))

    def show_pager(self):
        self.pager.set(self.view_page, self.last_view(), self.has_next)
        set_shown(self.pager, self.query is not None and (self.pager.last > 1 or self.has_next))

    def holding(self):
        """True while the first cards wait for your lists (at most HOLD_MS, then they come anyway)."""
        if self.cards or not self.lists_loading():
            self.held_since = None
            return False
        if self.held_since is None:
            self.held_since = time.monotonic()
            QTimer.singleShot(HOLD_MS + 20, self, self.refresh_added)
        return time.monotonic() - self.held_since < HOLD_MS / 1000

    def add_batch(self):
        """A few cards per event: a page of 12 never holds the UI thread for a whole frame."""
        if self.holding():
            if self.swap.phase != "hold":
                self.say(LOADING)
            return   # refresh_added starts the batches again when the lists arrive
        if not self.cards and self.status.text() == LOADING:
            self.say("")
        if not self.columns:
            self.columns = self.column_count()
        for item in self.queue[:BATCH]:
            card = self.make_card(item)
            self.place(card, len(self.cards))
            self.cards.append(card)
        del self.queue[:BATCH]
        if self.queue:
            self.batches.start()
        else:
            self.page_done()

    def page_done(self):
        """The page's cards are whole: the still goes, and its last line and the pager show."""
        self.reveal_swap()
        if self.failed:
            self.footer_line(MORE_FAILED, retry=True)
        elif self.end_view == self.view_page:   # the true last page, and only there
            count = self.mods_in_all()
            self.footer_line(end_words(count, self.tags, ws.search_text(self.field.text())) if count else "")
        elif not self.has_next and self.view_page >= ws.MAX_VIEW:
            self.footer_line(limit_words())
        else:
            self.footer_line("")
        set_shown(self.pager, self.pager.last > 1 or self.has_next)
        self.settle.start()   # pictures for what is in view

    # One crossfade when the results change ---------------------------------------------------------------------
    def window_bottom(self):
        """The bottom edge of the window the page scrolls in, in this widget's coordinates (its own without one)."""
        scroll = self._scroll
        if scroll is None or not shiboken6.isValid(scroll):
            return self.height()
        return self.mapFrom(scroll.viewport(), QPoint(0, scroll.viewport().height())).y()

    def swap_rect(self, top=None):
        """What the still covers: from the results' top (``top`` when the rows above them change too) down to
        the window's bottom edge, where the next results will show."""
        if top is None:
            top = self.grid_host.y() if self.status.isHidden() else min(self.status.y(), self.grid_host.y())
        scroll = self._scroll
        if scroll is not None and shiboken6.isValid(scroll):
            top = max(top, self.mapFrom(scroll.viewport(), QPoint(0, 0)).y())
        return QRect(0, top, self.width(), max(0, self.window_bottom() - top))

    def begin_swap(self, top=None):
        """The results are about to change: what shows stays up as a still while the next ones are made under
        it, and the grid keeps its height, so the page neither jumps nor shows cards half made."""
        if self.query is None or not self.isVisible():
            return False
        if not self.swap.begin(self.swap_rect(top)):
            self.grid_host.setMinimumHeight(0)
            return False
        self.grid_host.setMinimumHeight(self.grid_host.height())
        return True

    def begin_turn(self):
        """A page is turned: what the window shows stays up as a still over the whole of it, the page goes to its
        top under that, and the still fades once the page's cards are whole. One crossfade: no jump, no ghost."""
        scroll = self._scroll
        self.setMinimumHeight(0)
        if scroll is None or not shiboken6.isValid(scroll):
            self.grid_host.setMinimumHeight(0)
            return False
        window = scroll.viewport()
        held = self.isVisible() and self.swap.begin(window.rect(), window)
        # Under the still the grid keeps its height: the page stays as long, so the window's scroll bar (and
        # with it the window's width) doesn't come and go while the cards are made
        self.grid_host.setMinimumHeight(self.grid_host.height() if held else 0)
        from ..theme import SmoothScroll
        SmoothScroll.to_top(scroll)
        return held

    def reveal_swap(self):
        """The next results are whole: the still fades away over them. The page keeps the length the window's
        place in it needs (fewer results never pull the page up under the pointer)."""
        if self.swap.phase != "hold":
            return
        self.hold_page()
        self.grid_host.setMinimumHeight(0)
        self.swap.reveal()

    def end_swap(self):
        if self.swap.phase != "idle":
            self.grid_host.setMinimumHeight(0)
            self.swap.end()

    def hold_page(self):
        scroll = self._scroll
        scrolled = scroll is not None and shiboken6.isValid(scroll) and scroll.verticalScrollBar().value() > 0
        self.setMinimumHeight(max(0, self.window_bottom()) if scrolled else 0)

    def trim_hold(self, _value=0):
        """Scrolling up lets the held length go, never faster than the window leaves it."""
        if self.minimumHeight() > 0 and self.swap.phase != "hold":
            scroll = self._scroll
            scrolled = scroll is not None and shiboken6.isValid(scroll) and scroll.verticalScrollBar().value() > 0
            self.setMinimumHeight(min(self.minimumHeight(), max(0, self.window_bottom())) if scrolled else 0)

    def hideEvent(self, event):   # noqa: N802
        super().hideEvent(event)
        if self.browse:
            self.end_swap()

    def footer_line(self, words, retry=False):
        self.footer.setText(words)
        set_shown(self.footer, bool(words))
        set_shown(self.retry, retry)

    def try_again(self):
        """The page again (its half that came stays; the missing one is added under it)."""
        self.failed = ""
        self.footer_line("")
        if not self.cards and not self.queue:
            self.say("")
        self.load_view()

    def look_around(self):
        """After a scroll pauses, a page arrives or the page shows: pictures for the cards in view (and one
        screen around)."""
        if not self.isVisible():
            return
        scroll = self._scroll
        if scroll is None or scroll.widget() is None:
            self.ask_visible(None)
            return
        height, top = scroll.viewport().height(), scroll.verticalScrollBar().value()
        self.ask_visible((top - height, top + 2 * height, scroll.widget()))

    def ask_visible(self, band):
        """Pictures for the cards inside ``band`` (top, bottom, in that widget's coordinates), or every card for
        None. Browse's cards are in rows, top to bottom: only those near the band are looked at (22 Dec review:
        every scroll pause looked at every card)."""
        cards = self.cards
        if band is not None and self.browse and cards:
            top, bottom, root = band
            offset = self.grid_host.mapTo(root, QPoint(0, 0)).y()

            def y_of(card):
                return offset + card.parentWidget().y() + card.y()

            first = bisect.bisect_left(range(len(cards)), top, key=lambda index: y_of(cards[index]) +
                                       cards[index].height())
            first -= first % max(1, self.columns)   # the whole row
            near = []
            for card in cards[first:]:
                if y_of(card) > bottom:
                    break
                near.append(card)
            cards = near
        wanted = []
        for card in cards:
            if getattr(card, "pictured", False) or not card.item.preview_url:
                continue
            if band is not None:
                y = card.mapTo(band[2], QPoint(0, 0)).y()
                if y + card.height() < band[0] or y > band[1]:
                    continue
            card.pictured = True
            wanted.append(card.item)
        if wanted:
            self.ask_pictures(wanted)

    # Tabs and filters
    def pick_sort(self, key):
        if ws.search_text(self.field.text()):
            return   # words rank by best match: the tabs are greyed
        self.sort = key
        self.sort_tabs.select(key)
        self.restart()

    def pick_all(self):
        self.tags = ()
        self.restart()

    def toggle_tag(self, tag):
        if tag in self.tags:
            self.tags = tuple(t for t in self.tags if t != tag)
        elif len(self.tags) < ws.MAX_TAGS:
            self.tags = self.tags + (tag,)
        self.restart()

    def set_filter_tags(self, tags):
        if tags == self.filter_tags:
            return
        self.filter_tags = tags
        for chip in self.chips.values():
            self.filters.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self.chips = {}
        for tag in tags:
            chip = self.chip(tag_label(tag), lambda _checked=False, t=tag: self.toggle_tag(t), tag_tip(tag))
            self.chips[tag] = chip   # by the exact Steam tag, which is what mods/search is sent
            self.filters.addWidget(chip)
        self.update_controls()

    def update_controls(self):
        workshop = self.workshop
        sorts = workshop.sorts()
        text = bool(ws.search_text(self.field.text()))
        pasted = bool(ws.pasted_id(self.field.text()))
        set_shown(self.sort_row, bool(sorts) and not pasted)
        for key, tab in self.sort_tabs.tabs.items():
            set_shown(tab, key in sorts)
            tab.setEnabled(not text)
        if self.sort in sorts and self.sort_tabs.current != self.sort:
            self.sort_tabs.select(self.sort, animate=False)
        self.sort_tabs.follow()
        set_shown(self.best_match, text and bool(sorts))
        tags_ok = bool(sorts) and workshop.tags_ok()
        set_shown(self.filters_later, bool(sorts) and not workshop.tags_ok())
        set_shown(self.filter_row, tags_ok and bool(self.chips) and not pasted)
        self.mark(self.all_chip, not self.tags, "All")
        full = len(self.tags) >= ws.MAX_TAGS
        for tag, chip in self.chips.items():
            self.mark(chip, tag in self.tags, tag_label(tag))
            chip.setEnabled(tag in self.tags or not full)
        self.filter_row.fit()

    @staticmethod
    def mark(chip, on, words):
        kind = "primary" if on else "secondary"
        if chip.property("kind") != kind:
            chip.setProperty("kind", kind)
            repolish(chip)
            chip.setAccessibleName(f"Filter: {words}{', on' if on else ''}")
