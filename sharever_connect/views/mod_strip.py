"""A world's mods as small pictures, each with one sign: ready, to get, on its way, to repair (0.5.6).

The card shows the row instead of sentences. A press opens the list with every mod's name and what it waits for.
What needs something comes first, so it is never among the ones that don't fit."""

from typing import NamedTuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..client_mods import DOWNLOAD, REPAIR
from ..components import COLORS, Dialog, OneLine, plain_tip, set_tip
from ..mod_sync import RESTART, TODO
from ..painting import ends_painters
from .mods_parts import ModTile, fill_pictures, learn_pictures

READY, ABSENT, LOADING, INSTALLS, BROKEN, HOST = "ready", "absent", "loading", "installs", "broken", "host"
# What the list says about each, and the colour of its sign.
WORDS = {READY: "Ready", ABSENT: "Not in Steam yet", LOADING: "Steam is downloading it",
         INSTALLS: "ARK installs it from its main menu", BROKEN: "ARK’s copy is damaged",
         HOST: "Host has to restart"}
TONES = {READY: "success", ABSENT: "accentHighlight", LOADING: "text", INSTALLS: "text", BROKEN: "warning",
         HOST: "warning"}
ORDER = (HOST, BROKEN, ABSENT, LOADING, INSTALLS, READY)
SIDE, GAP, SIGN = 34, 8, 14


class ModMark(NamedTuple):
    id: str
    title: str
    state: str

    def words(self):
        return f"{self.title}: {WORDS[self.state]}"


def state_of(step, steam_ids):
    if step.action == RESTART:
        return HOST
    if step.action not in TODO:
        return READY
    if step.id not in steam_ids:
        return ABSENT
    return {DOWNLOAD: LOADING, REPAIR: BROKEN}.get(step.why, INSTALLS)


def marks(ready):
    """(ModMark, …) of a mod_sync.Readiness, the ones that need something first."""
    found = [ModMark(step.id, step.title or f"Mod {step.id}", state_of(step, ready.steam_ids)) for step in ready.steps]
    return tuple(sorted(found, key=lambda mark: ORDER.index(mark.state)))


def colour(name):
    return QColor(COLORS[name])


class Sign(QWidget):
    """The round sign in a picture's corner; the picture is darker until the mod is ready."""

    def __init__(self, tile):
        super().__init__(tile)
        self.state = READY
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(0, 0, tile.width(), tile.height())

    def set(self, state):
        self.state = state
        self.raise_()
        self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if self.state != READY:
            painter.setBrush(QColor(8, 6, 7, 150))
            painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
        spot = QRectF(self.width() - SIGN - 1, self.height() - SIGN - 1, SIGN, SIGN)
        painter.setBrush(QColor(8, 6, 7))
        painter.drawEllipse(spot.adjusted(-1.5, -1.5, 1.5, 1.5))
        painter.setBrush(colour(TONES[self.state]))
        painter.drawEllipse(spot)
        draw_sign(painter, spot, self.state)


def draw_sign(painter, spot, state):
    """A tick, a plus, an arrow down, dots, or an exclamation mark, in dark on the sign's colour."""
    painter.setPen(QPen(QColor(10, 8, 9), 1.8, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    x, y, side = spot.x(), spot.y(), spot.width()

    def line(*points):
        painter.drawPolyline([QPointF(x + a * side, y + b * side) for a, b in points])

    if state == READY:
        line((.28, .52), (.44, .68), (.73, .35))
    elif state == ABSENT:
        line((.5, .27), (.5, .73))
        line((.27, .5), (.73, .5))
    elif state == LOADING:
        line((.5, .25), (.5, .72))
        line((.3, .54), (.5, .74), (.7, .54))
    elif state == INSTALLS:
        for at in (.28, .5, .72):
            line((at, .5), (at, .51))
    else:
        line((.5, .24), (.5, .56))
        line((.5, .76), (.5, .765))


def tile_for(mark):
    tile = ModTile(mark.id, SIDE)
    tile.sign = Sign(tile)
    tile.sign.set(mark.state)
    return tile


def give_pictures(owner, ctx, tiles):
    from .. import mod_pictures
    pictures = getattr(ctx, "mod_pictures", None) or mod_pictures.shared()
    learn_pictures(pictures, getattr(ctx, "client_mods", None), [tile.mod_id for tile in tiles])
    fill_pictures(owner, pictures, tiles)
    for tile in tiles:
        tile.sign.raise_()


class ModStrip(QAbstractButton):
    """One row of pictures, as many as fit; the last place says how many more there are. A press opens the list."""

    def __init__(self, ctx, name):
        super().__init__()
        self.ctx, self.name = ctx, name
        self.marks, self.tiles, self.room = (), [], 0
        self.more = OneLine("", "small")
        self.more.setParent(self)
        self.more.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.more.hide()
        self.setFixedHeight(SIDE)
        self.setMinimumWidth(SIDE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(self.open_list)

    def sizeHint(self):   # noqa: N802
        return QSize(max(SIDE, len(self.marks) * (SIDE + GAP) - GAP), SIDE)

    def paintEvent(self, _event):   # noqa: N802
        pass   # the pictures are its look

    def set(self, found):
        if found == self.marks:
            return
        self.marks = found
        waiting = sum(1 for mark in found if mark.state != READY)
        self.setAccessibleName(f"Mods of {self.name}: {len(found) - waiting} of {len(found)} ready. Show them")
        set_tip(self, plain_tip("\n".join(mark.words() for mark in found if mark.state != READY)) or "Show the mods")
        self.updateGeometry()
        self.fill()

    def fits(self):
        """How many pictures there is room for, the "+3" at the end counted as one of them."""
        room = max(1, (self.width() + GAP) // (SIDE + GAP))
        return len(self.marks) if len(self.marks) <= room else room - 1

    def fill(self):
        room = self.room = self.fits()
        shown = self.marks[:room]
        held = {tile.mod_id: tile for tile in self.tiles}
        self.tiles, new = [], []
        for place, mark in enumerate(shown):
            tile = held.pop(mark.id, None)
            if tile is None:
                tile = tile_for(mark)
                tile.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                tile.setParent(self)
                new.append(tile)
            tile.sign.set(mark.state)
            tile.move(place * (SIDE + GAP), 0)
            tile.show()
            self.tiles.append(tile)
        for tile in held.values():
            tile.hide()
            tile.deleteLater()
        rest = len(self.marks) - len(shown)
        self.more.setText(f"+{rest}" if rest else "")
        self.more.setGeometry(len(shown) * (SIDE + GAP), 0, SIDE + GAP, SIDE)
        self.more.setVisible(bool(rest))
        if new:
            give_pictures(self, self.ctx, new)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if self.marks and self.fits() != self.room:
            self.fill()

    def open_list(self):
        ModList(self.window(), self.ctx, self.name, self.marks).exec()


class ModList(Dialog):
    """Every mod of the world with its picture, name and one line."""

    MOST = 360   # px of height before it scrolls

    def __init__(self, parent, ctx, name, found):
        waiting = sum(1 for mark in found if mark.state != READY)
        super().__init__(parent, "Mods" if not name else f"Mods of {name}",
                         f"{len(found) - waiting} of {len(found)} ready", confirm="Close", cancel=None,
                         header_icon="Puzzle")
        holder = QWidget()
        holder.setObjectName("clearScroll")
        holder.setStyleSheet("QWidget#clearScroll { background: transparent; }")
        rows = QVBoxLayout(holder)
        rows.setContentsMargins(0, 0, 10, 0)
        rows.setSpacing(10)
        self.tiles = []
        for mark in found:
            row = QHBoxLayout()
            row.setSpacing(12)
            tile = tile_for(mark)
            self.tiles.append(tile)
            row.addWidget(tile)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(OneLine(mark.title, "body"))
            words.addWidget(OneLine(WORDS[mark.state], "small"))
            row.addLayout(words, 1)
            rows.addLayout(row)
        rows.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setStyleSheet("QWidget#qt_scrollarea_viewport { background: transparent; }")
        self.scroll.setWidget(holder)
        room = max(160, self.screen().availableSize().height() - 260)   # the title and Close stay on a small screen
        self.scroll.setFixedHeight(min(self.MOST, room, rows.sizeHint().height()))
        self.body.addWidget(self.scroll)
        give_pictures(self, ctx, self.tiles)
