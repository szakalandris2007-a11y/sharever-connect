"""The mods inside something (0.5.7): a list's own page, a world's Mods tab and New world all show them the same way.

Every mod is a square card: its place in the load order and its switch on the picture, its name, and two words to
press (its size is in its Details). A card is dragged to another place; the same is under More, for who would rather press. A press on the
card opens the mod's details."""

from functools import partial

import shiboken6
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..components import COLORS, OneLine, Toggle, icon, plain_tip, set_shown
from ..painting import ends_painters
from ..popover import PopMenu
from .mods_art import GAP, Capsule, CardPicture, PressCard

SIDE = 264               # what the pictures are asked at: Browse's own, so both share them
WIDTH = 180              # a card is never narrower
MOST = 8                 # cards beside each other
WIDEST = 300             # and never wider: two mods don't fill a 4K window
FIRST = 16               # cards made at once; the rest of a long list one by one, between two frames
EDGE, STEP = 70, 14      # near the window's edge a drag scrolls the page
GONE = "Not on Steam any more"
NEWER = "Newer on Steam"


class Act:
    """One thing a card can do from its More menu: its words, and whether it can be done now."""

    def __init__(self, words, glyph, action):
        self.words, self.glyph, self.action, self.enabled = words, glyph, action, True

    def isEnabled(self):   # noqa: N802 - a button's names
        return self.enabled

    def setEnabled(self, on):   # noqa: N802
        self.enabled = bool(on)

    def click(self):
        if self.enabled:
            self.action()


class SwitchHolder(QWidget):
    """The dark round place under a switch that stands on a picture."""

    def __init__(self, switch):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 0, 5, 0)
        row.addWidget(switch)
        self.setFixedSize(switch.width() + 10, switch.height())

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(9, 9, 11, 205))
        painter.drawRoundedRect(self.rect(), self.height() / 2, self.height() / 2)
        painter.end()


class MemberCard(PressCard):
    """One mod of a list or a world. ``act``: {"details", "settings", "switch", "move", "remove", "retry"} -> what each
    does, called with the mod's id (switch: and on; move: and the step, or "first" and "last"). Without "move" and
    "remove" the card is only looked at."""

    side = SIDE

    def __init__(self, mod_id, name, act, has_settings=False, picture=None):
        super().__init__()
        self.mod_id, self.act = str(mod_id), act
        self.has_settings = has_settings
        self.board = None
        self.on_picture = None        # called once its picture came: the same lookup read its name
        self.newer, self.gone, self.state = False, False, ("", "")
        self.pressed_at = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(WIDTH)
        column = QVBoxLayout(self)
        column.setContentsMargins(1, 1, 1, 12)
        column.setSpacing(10)
        self.picture = CardPicture()
        self.picture.offers = False
        self.picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # the card is pressed and dragged
        self.picture.setFixedHeight(WIDTH)
        column.addWidget(self.picture)
        self.switch = Toggle("On")
        self.switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.switch.toggled.connect(self.switched)
        self.holder = SwitchHolder(self.switch)
        self.holder.setParent(self)
        words = QVBoxLayout()
        words.setContentsMargins(11, 0, 10, 0)
        words.setSpacing(1)
        self.title = OneLine(name, "row-title")
        self.title.setProperty("elides", True)   # the whole name is in its Details
        words.addWidget(self.title)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 8, 0, 0)
        foot.setSpacing(8)
        self.details = Capsule("Details", self.open_details)
        self.mod_settings = Capsule("Settings", lambda: self.act["settings"](self.mod_id))
        self.retry = Capsule("Try again", lambda: self.act["retry"](self.mod_id))
        self.more = Capsule("More", self.show_more)
        for control in (self.details, self.mod_settings, self.retry, self.more):
            foot.addWidget(control)
        self.retry.hide()
        foot.addStretch(1)
        words.addLayout(foot)
        column.addLayout(words)
        self.first = Act("Load first", "Collapse", partial(self.shift, "first"))
        self.up = Act("Load earlier", "Collapse", partial(self.shift, -1))
        self.down = Act("Load later", "Expand", partial(self.shift, 1))
        self.last = Act("Load last", "Expand", partial(self.shift, "last"))
        self.remove = Act("Remove", "trash", lambda: self.act["remove"](self.mod_id))
        self.menu = None
        self.editable = True
        self.set_editable("move" in act)
        self.show_name(name)
        if picture is not None:
            self.picture.set_picture(picture)

    # What it is ---------------------------------------------------------------------------------------------------
    @property
    def tile(self):
        """What mods_parts.fill_pictures gives a picture: the card itself."""
        return self

    @property
    def has_picture(self):
        return self.picture.has_picture

    def show_picture(self, pixmap, fade=False):
        if pixmap is not None:
            self.picture.set_picture(pixmap, fade)

    def show_name(self, name):
        if self.title.text() != name:
            self.title.setText(name)
        self.switch.setAccessibleName(f"{name} on")
        self.details.setAccessibleName(f"Details: {name}")
        self.mod_settings.setAccessibleName(f"Mod settings: {name}")
        self.more.setAccessibleName(f"More: {name}")
        self.retry.setAccessibleName(f"Try again: {name}")

    def set_editable(self, on):
        """Off: somebody else's. Its details and settings can still be opened."""
        self.editable = bool(on)
        set_shown(self.holder, self.editable)
        self.show_buttons()

    def show_buttons(self):
        failed = not self.retry.isHidden()
        # Its settings first, where it has any; Details is then a press on the card, and under More
        set_shown(self.mod_settings, self.has_settings and not failed)
        set_shown(self.details, not failed and not (self.has_settings and self.editable))
        set_shown(self.more, self.editable)

    def set_place(self, index, count):
        self.picture.set_number(index + 1)
        for act in (self.first, self.up):
            act.setEnabled(self.editable and index > 0)
        for act in (self.down, self.last):
            act.setEnabled(self.editable and index < count - 1)
        self.remove.setEnabled(self.editable)

    def set_on(self, on):
        if self.switch.isChecked() != on:
            self.switch.blockSignals(True)
            self.switch.setChecked(on)
            self.switch.blockSignals(False)
        self.picture.set_dim(not on)
        self.show_tag()

    def switched(self, on):
        self.picture.set_dim(not on)
        self.show_tag()
        self.act["switch"](self.mod_id, bool(on))

    def set_facts(self, size="", newer=False, gone=False):
        """Its size in words (the card's tooltip), whether Steam has a newer version than this PC, and whether Steam
        still has it at all."""
        self.newer, self.gone = bool(newer), bool(gone)
        self.setToolTip(plain_tip(size))
        self.show_tag()

    def set_status(self, words, tone="", retry=False):
        """A download's word for this mod: "Waiting", "Downloading 40%", "Failed" (with Try again)."""
        self.state = (words, tone)
        if retry == self.retry.isHidden():
            set_shown(self.retry, retry)
            self.show_buttons()
        self.show_tag()

    @property
    def tag(self):
        """The one thing worth a word on its picture, the most pressing first."""
        if self.state[0]:
            return self.state
        if self.gone:
            return GONE, "warning"
        if self.newer:
            return NEWER, "warning"
        return None if self.switch.isChecked() else ("Off", "")

    def show_tag(self):
        tag = self.tag
        if self.picture.tag != tag:
            self.picture.set_tag(tag)
            self.setAccessibleName(", ".join(part for part in (self.title.text(), tag[0] if tag else "") if part))

    def set_highlight(self, on):
        """A light around the card for a moment (Mod Doctor's Show in list)."""
        self.lit.to(1.0 if on else 0.0)
        self.picture.set_ring(on)

    def set_side(self, side):
        if self.picture.height() != side:
            self.picture.setFixedHeight(side)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.holder.move(self.width() - self.holder.width() - 9, 9)
        self.holder.raise_()

    # What it does -------------------------------------------------------------------------------------------------
    def open_details(self):
        self.act["details"](self.mod_id)

    def shift(self, where):
        self.act["move"](self.mod_id, where)

    def show_more(self):
        self.menu = menu = PopMenu(self.more, name="modCardMore")
        menu.addAction(icon("Info", "secondary", 16), "Details", self.open_details)
        if not self.has_settings and "settings" in self.act:
            menu.addAction(icon("Settings", "secondary", 16), "Ask for settings", self.mod_settings.click)
        menu.addSeparator()
        for act in (self.first, self.up, self.down, self.last):
            menu.addAction(icon(act.glyph, "secondary", 16), act.words, act.click).setEnabled(act.isEnabled())
        menu.addSeparator()
        menu.addAction(icon(self.remove.glyph, "secondary", 16), self.remove.words, self.remove.click)
        menu.open(align="left")

    # A press opens it; a press that travels drags it
    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.pressed_at = event.globalPosition().toPoint()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):   # noqa: N802
        if self.pressed_at is None or self.board is None or not self.editable:
            return
        here = event.globalPosition().toPoint()
        if self.board.held is not self:
            if (here - self.pressed_at).manhattanLength() < QApplication.startDragDistance() or self.board.count < 2:
                return
            self.board.lift(self, self.pressed_at)
        self.board.carry(here)

    def mouseReleaseEvent(self, event):   # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self.pressed_at is None:
            super().mouseReleaseEvent(event)
            return
        event.accept()
        self.pressed_at = None
        if self.board is not None and self.board.held is self:
            self.board.drop(event.globalPosition().toPoint())
        elif self.rect().contains(event.position().toPoint()):
            self.open_details()


class Board(QWidget):
    """The cards in load order, as many beside each other as fit. ``moved(mod id, place)``: a card was dropped there
    (0 .. count, in the order before the move)."""

    def __init__(self, moved=None):
        super().__init__()
        self.moved = moved or (lambda _mod_id, _place: None)
        self.order = []          # the cards as they stand
        self.columns = 1
        self.held, self.grip, self.ghost, self.place = None, QPoint(), None, None
        self.last_point = QPoint()
        self.mark = QFrame(self)   # where a dragged card lands: one line, moved, never a new layout
        self.mark.setObjectName("dropLine")
        self.mark.setStyleSheet(f"QFrame#dropLine {{ background: {COLORS.get('accentHighlight', '#E5484D')}; "
                                "border-radius: 2px; }")
        self.mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.mark.hide()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.scroller = QTimer(self)
        self.scroller.setInterval(16)
        self.scroller.timeout.connect(self.scroll_on)

    @property
    def count(self):
        return len(self.order)

    def show_cards(self, cards):
        """These cards, in this order; one that isn't among them any more goes."""
        cards = list(cards)
        if cards == self.order:
            return
        for old in self.order:
            if old not in cards:
                old.hide()
                old.deleteLater()
        for card in cards:
            if card.board is not self:
                card.board = self
                card.setParent(self)
        self.order = cards
        self.arrange()
        for card in cards:
            set_shown(card, True)
        self.mark.raise_()

    def fitting(self):
        return max(1, min(MOST, (self.width() + GAP) // (WIDTH + GAP)))

    def card_width(self):
        return min(WIDEST, (self.width() - (self.columns - 1) * GAP) // max(1, self.columns))

    def arrange(self):
        """Every card in its place: worked out here, so a long list's page never waits for a layout."""
        self.columns = self.fitting()
        if not self.order:
            self.setFixedHeight(0)
            return
        width = self.card_width()
        for card in self.order:
            card.set_side(width - 2)
        height = self.order[0].sizeHint().height()
        for index, card in enumerate(self.order):
            row, column = divmod(index, self.columns)
            card.setGeometry(column * (width + GAP), row * (height + GAP), width, height)
        rows = (self.count + self.columns - 1) // self.columns
        self.setFixedHeight(rows * (height + GAP) - GAP)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.arrange()

    def sizeHint(self):   # noqa: N802
        return QSize(WIDTH, self.height())

    def minimumSizeHint(self):   # noqa: N802 - its columns follow the window, never the other way round
        return QSize(WIDTH, 0)

    # Dragging -----------------------------------------------------------------------------------------------------
    def lift(self, card, start):
        self.held, self.grip = card, card.mapFromGlobal(start)
        picture = card.grab()
        self.ghost = QLabel(self.window())
        self.ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.ghost.setPixmap(picture)
        self.ghost.resize(card.size())
        self.ghost.show()
        card.picture.set_dim(True)
        card.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.scroller.start()

    def place_at(self, point):
        """The place (0 .. count) a card dropped at the global ``point`` goes to."""
        here = self.mapFromGlobal(point)
        best = self.count
        for index, card in enumerate(self.order):
            area = card.geometry()
            if here.y() < area.top() - GAP // 2:
                return index   # past the end of the row above
            if here.y() <= area.bottom() + GAP // 2 and here.x() < area.center().x():
                return index
        return best

    def carry(self, point):
        self.last_point = point
        self.ghost.move(self.window().mapFromGlobal(point) - self.grip)
        self.place = self.place_at(point)
        if self.place < self.count:
            area = self.order[self.place].geometry()
            before = self.order[self.place - 1].geometry() if self.place else None
            here = self.mapFromGlobal(point)
            if before is not None and before.top() != area.top() and here.y() <= before.bottom() + GAP // 2:
                x, area = before.right() + GAP // 2, before   # the end of the row above, where the pointer is
            else:
                x = area.left() - GAP // 2
        else:
            area = self.order[-1].geometry()
            x = area.right() + GAP // 2
        self.mark.setGeometry(QRect(max(0, min(self.width() - 4, x - 1)), area.top(), 4, area.height()))
        self.mark.raise_()
        self.mark.show()

    def drop(self, point):
        card, place = self.held, self.place_at(point)
        self.scroller.stop()
        self.mark.hide()
        self.ghost.hide()
        self.ghost.deleteLater()
        self.held = self.ghost = None
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        card.picture.set_dim(not card.switch.isChecked())
        self.moved(card.mod_id, place)

    def scroll_on(self):
        """A card held near the upper or lower edge of the page scrolls it."""
        area = self.parentWidget()
        while area is not None and not hasattr(area, "ensureWidgetVisible"):
            area = area.parentWidget()
        if area is None or self.held is None:
            return
        y, bar = area.viewport().mapFromGlobal(self.last_point).y(), area.verticalScrollBar()
        step = -STEP if y < EDGE else STEP if y > area.viewport().height() - EDGE else 0
        if step and bar.minimum() < bar.value() + step < bar.maximum() + STEP:
            bar.setValue(bar.value() + step)
            self.carry(self.last_point)


class Maker:
    """Makes the cards of a long list without holding the window: the first ones at once, then one between two frames.
    ``make(entry)`` returns a card, ``ready(cards)`` puts what is there on the board."""

    def __init__(self, owner, ready):
        self.owner, self.ready, self.left = owner, ready, []

    def start(self, jobs):
        """``jobs``: callables that each make one card."""
        busy, self.left = bool(self.left), list(jobs)
        for _count in range(min(FIRST, len(self.left))):
            self.left.pop(0)()
        if self.left and not busy:
            QTimer.singleShot(0, self.owner, self.next)

    def next(self):
        if not self.left or not shiboken6.isValid(self.owner):
            return
        for _count in range(min(4, len(self.left))):
            self.left.pop(0)()
        self.ready()
        if self.left:
            QTimer.singleShot(8, self.owner, self.next)


__all__ = ["Act", "Board", "Maker", "MemberCard"]
