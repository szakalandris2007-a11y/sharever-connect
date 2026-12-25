"""Round 3 (map art v2): the Games page's game tile and the Create-world map picker's tiles.

Playground only for now: nothing in the app shows them yet. Their pictures come from map_art's Store, decoded
and scaled off the UI thread and kept per device size; until one is ready the tile shows the placeholder and
fades the picture in when it arrives."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from . import map_art
from .components import COLORS, ClockAnimation, repaint_now
from .painting import ends_painters

GAME_SIZE = (196, 124)
GAME_RADIUS = 14
PICKER_WIDTH = 148                                # four per row (board W2-1)
PICKER_PICTURE = map_art.card_height(PICKER_WIDTH)   # the map's whole picture at its own shape
# 20 Dec (the owner: "the map tiles are small, even in a small window"): about half as big again. Three to a row in
# a normal window; a fourth and fifth column only where each tile still gets this much.
MIN_PICKER_WIDTH = 180   # a tile never gets narrower (in a grid of two or more)
ROOMY_PICKER_WIDTH = 260   # a fourth or fifth column only when every tile still gets this much
MOST_COLUMNS = 5
MAX_PICKER_WIDTH = 400   # no wider, short of MOST_COLUMNS
PICKER_NAME = 34         # the name line at the smallest tile: padding 7 / 12 / 9, 15 px semibold
PICKER_RADIUS = 12
CHECK = 20               # the selected tile's check badge, 8 px from the top right
CHIP = {"base": "Base game", "free": "Free map", "paid": "Paid expansion"}


def type_sizes(width):
    """(name px, chip px, check px, name line height) for a tile ``width`` wide: the words grow with the tile, so
    they never look small on a big one."""
    name = round(min(22, max(15, width / 13)))
    chip = round(min(15, max(11, width / 18)))
    check = round(min(28, max(CHECK, width / 10)))
    return name, chip, check, name + 19


def tile_height(width):
    return map_art.card_height(width) + type_sizes(width)[3]


def map_kind(map_name):
    """"base", "free" or "paid" for a catalog map name ("Genesis: Part 1")."""
    from .ark_worlds import MAPS
    from .map_access import PAID
    map_id = next((key for key, value in MAPS.items() if value[0] == map_name), None)
    if map_id == "TheIsland":
        return "base"
    return "paid" if map_id in PAID else "free"


class _Picture:
    """A tile's picture from the shared store, faded in over the placeholder when it arrives."""

    def __init__(self, widget, kind, key):
        self.widget, self.kind, self.key = widget, kind, key
        self.level = 0.0
        self.fade = None
        self.held = map_art.Held()
        self.asked = None   # the picture this waits for, until it is here
        map_art.store().watch(self)

    def request(self, width, height):
        return self.kind, self.key, width, height, self.widget.devicePixelRatioF()

    def get(self, width, height):
        image = self.held.get(*self.request(width, height))
        self.asked = (self.kind, self.key, int(width), int(height),
                      round(float(self.widget.devicePixelRatioF()), 3)) if image is None else None
        if image is not None and self.fade is None and self.level == 0.0:
            self.level = 1.0   # already made: no fade
        return image

    def arrived(self, request_key):
        from shiboken6 import isValid
        if request_key != self.asked or not isValid(self.widget):
            return   # on screen already, or the same picture in another tile's size: this one stays as it is
        self.asked = None
        self.fade = ClockAnimation(self.widget)
        self.fade.setDuration(map_art.FADE_MS)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.valueChanged.connect(self._step)
        self.fade.start()

    def _step(self, value):
        self.level = float(value)
        self.widget.update()

    def draw(self, painter, rect):
        map_art.placeholder(painter, rect)
        image = self.get(round(rect.width()), round(rect.height()))
        if image is not None:
            from .theme import blit
            painter.setOpacity(self.level)
            blit(painter, image, rect.left(), rect.top())   # 1:1 on whole device pixels, never resampled
            painter.setOpacity(1.0)


class GameTile(QAbstractButton):
    """A game on the Games page: its picture, 196 x 124, radius 14, the name over the bottom shade."""

    def __init__(self, name="ARK: Survival Evolved", key="ark"):
        super().__init__()
        self.setText(name)
        self.setAccessibleName(name)
        self.setFixedSize(*GAME_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.picture = _Picture(self, "game", key)

    def showEvent(self, event):
        super().showEvent(event)
        self.picture.get(self.width(), self.height())   # asked for before it is painted or scrolled to

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, GAME_RADIUS, GAME_RADIUS)
        painter.setClipPath(shape)
        self.picture.draw(painter, rect)
        map_art.bottom_shade(painter, rect)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), GAME_RADIUS, GAME_RADIUS)
        font = QFont(self.font())
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(rect.adjusted(14, 0, -14, -12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                         self.text())


class PickOnPress:
    """A choice that is chosen the moment it is pressed, like a radio button, not when the press is let go
    (build13, the owner: "the selection comes late"). No growing on hover: a calm lighter border instead."""

    pop_kind = ""   # never grows (pop.kind_of)

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled() and not self.isChecked():
            self.setChecked(True)
            repaint_now(self)   # shown now, not at the next frame after the release
        super().mousePressEvent(event)

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.update()


class MapTile(PickOnPress, QAbstractButton):
    """A map in the Create-world picker: its whole picture over one name line, a chip on the picture ("Base
    game", "Free map", "Paid expansion"); the chosen one has an accent border with a ring and a 20 px check."""

    def __init__(self, map_name):
        super().__init__()
        self.map_name = map_name
        self.setText(map_name)
        self.chip = CHIP[map_kind(map_name)]
        self.setAccessibleName(f"{map_name}, {self.chip}")
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.picture_height = PICKER_PICTURE
        self.setFixedSize(PICKER_WIDTH, tile_height(PICKER_WIDTH))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.picture = _Picture(self, "card", map_art.card_key(map_name))

    def showEvent(self, event):
        super().showEvent(event)
        self.picture.get(self.width(), self.picture_height)   # asked for before it is painted or scrolled to

    def set_width(self, width):
        """As wide as the grid gives it (build13: use the whole window); the picture keeps its own shape."""
        width = max(1, int(width))
        if width == self.width():
            return
        self.picture_height = map_art.card_height(width)
        self.setFixedSize(width, tile_height(width))

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect.adjusted(1, 1, -1, -1), PICKER_RADIUS, PICKER_RADIUS)
        painter.setClipPath(shape)
        painter.fillRect(rect, QColor(COLORS["surface"]) if "surface" in COLORS else QColor("#1C1718"))
        self.picture.draw(painter, QRectF(0, 0, rect.width(), self.picture_height))
        chip_font = QFont(self.font())
        name_px, chip_px, check, name_line = type_sizes(rect.width())
        chip_font.setPixelSize(chip_px)
        chip_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(chip_font)
        words = painter.fontMetrics().horizontalAdvance(self.chip)
        pad = round(chip_px * 0.6)
        chip = QRectF(pad, self.picture_height - pad - (painter.fontMetrics().height() + 8), words + 2 * pad + 2,
                      painter.fontMetrics().height() + 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(12, 9, 10, 199))
        painter.drawRoundedRect(chip, 6, 6)
        painter.setPen(QColor(255, 255, 255, 235))
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, self.chip)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
        painter.drawLine(QPointF(0, self.picture_height - 0.5), QPointF(rect.width(), self.picture_height - 0.5))
        font = QFont(self.font())
        font.setPixelSize(name_px)   # the board: 15 px semibold on the smallest tile (design review)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS.get("text", "#FFFFFF")))
        name = painter.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, round(rect.width()) - 24)
        # The line's whole height: in one 16 px lower the "g" of Ragnarok lost its bottom
        painter.drawText(QRectF(12, self.picture_height - 1, rect.width() - 24, name_line),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        selected = self.isChecked()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if selected:   # 1 px accent border and a 1 px ring
            painter.setPen(QPen(QColor(COLORS["accent"]), 1))
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), PICKER_RADIUS, PICKER_RADIUS)
            ring = QColor(COLORS["accent"])
            ring.setAlpha(110)
            painter.setPen(QPen(ring, 1))
            painter.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5), PICKER_RADIUS - 1, PICKER_RADIUS - 1)
        else:   # under the pointer: the border a little lighter, nothing moves
            painter.setPen(QPen(QColor(255, 255, 255, 70 if self.underMouse() else 23), 1))
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), PICKER_RADIUS, PICKER_RADIUS)
        if selected:
            badge = QRectF(rect.width() - check - 8, 8, check, check)
            # A dark ring keeps the red badge apart from a red picture.
            painter.setPen(QPen(QColor(23, 20, 21, 230), 2))
            painter.setBrush(QColor(COLORS["accent"]))
            painter.drawEllipse(badge)
            tick = QPainterPath()
            k = check / CHECK
            tick.moveTo(badge.left() + 5.8 * k, badge.center().y() + 0.4 * k)
            tick.lineTo(badge.left() + 8.6 * k, badge.center().y() + 3.2 * k)
            tick.lineTo(badge.right() - 5.4 * k, badge.center().y() - 3.2 * k)
            painter.setPen(QPen(QColor("#FFFFFF"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tick)


class MapGrid(QWidget):
    """The map tiles in as many columns as the width allows (1 to MOST_COLUMNS), each tile as wide as its column,
    so the grid always fills its card and never runs past it (build13: the fourth column was cut at 1280 px)."""

    SPACING = 12

    def __init__(self, tiles=()):
        super().__init__()
        self.tiles = list(tiles)
        for tile in self.tiles:
            tile.setParent(self)
        self.columns = 0
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(MIN_PICKER_WIDTH)
        self.setFixedHeight(self.heightForWidth(3 * MIN_PICKER_WIDTH + 2 * self.SPACING))

    @classmethod
    def columns_for(cls, width):
        columns = max(1, min(3, (width + cls.SPACING) // (MIN_PICKER_WIDTH + cls.SPACING)))
        while columns < MOST_COLUMNS and (width - cls.SPACING * columns) / (columns + 1) >= ROOMY_PICKER_WIDTH:
            columns += 1
        return columns

    def layout_tiles(self, width):
        columns = self.columns_for(width)
        tile_width = int((width - self.SPACING * (columns - 1)) // columns)
        height = 0
        for index, tile in enumerate(self.tiles):
            tile.set_width(tile_width)
            row, column = divmod(index, columns)
            tile.move(column * (tile_width + self.SPACING), row * (tile.height() + self.SPACING))
            height = max(height, tile.y() + tile.height())
        self.columns = columns
        return height

    def heightForWidth(self, width):   # noqa: N802
        if not self.tiles:
            return 0
        columns = self.columns_for(width)
        tile_width = max(1, int((width - self.SPACING * (columns - 1)) // columns))
        rows = -(-len(self.tiles) // columns)
        return rows * tile_height(tile_width) + (rows - 1) * self.SPACING

    def sizeHint(self):   # noqa: N802
        from PySide6.QtCore import QSize
        width = max(self.width(), self.minimumWidth())   # asks for no width: it takes what the card has
        return QSize(width, self.heightForWidth(width))

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        height = self.layout_tiles(self.width())
        self.laid()
        if height != self.height():
            self.setFixedHeight(height)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self, self.refit_parents)

    def laid(self):
        """The tiles have a new size (MapPicker folds to one row of them)."""

    def refit_parents(self):
        """(build13 check: the grid 6 px past its card at 800x600.)"""
        from .components import refit_parents
        refit_parents(self)


class MapPicker(QWidget):
    """The maps to choose from: one row of them, "All 12 maps" for the rest. The chosen one is always in the row."""

    def __init__(self, tiles, tip=""):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout
        from .components import Reveal, button, hint
        self.order = list(tiles)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.holder = QWidget()   # folds down to the first row; the grid in it keeps its size
        inside = QVBoxLayout(self.holder)
        inside.setContentsMargins(0, 0, 0, 0)
        self.grid = MapGrid(self.order)
        self.grid.laid = self.follow
        inside.addWidget(self.grid)
        column.addWidget(self.holder)
        self.more = button("", self.turn, "link")
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.foot = QHBoxLayout()   # what there is to say about the chosen map goes at its end
        self.foot.setSpacing(6)
        self.foot.addWidget(self.more)
        if tip:
            self.foot.addWidget(hint(tip), 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(self.foot)
        self.reveal = Reveal.of(self.holder, floor=self.first_row())
        self.set_open(False, animate=False)

    def first_row(self):
        return self.order[0].height()

    @property
    def open(self):
        return self.reveal.target

    def turn(self):
        self.set_open(not self.open)

    def set_open(self, on, animate=True):
        if not on:
            self.lead_with_chosen()
        self.reveal.floor = self.first_row()
        self.reveal.set_open(on, animate=animate)
        self.more.setText("Fewer maps" if on else f"All {len(self.order)} maps")

    def lead_with_chosen(self):
        """Folded, the row starts with the chosen map when it isn't one of its own."""
        chosen = next((tile for tile in self.order if tile.isChecked()), None)
        tiles = list(self.order)
        if chosen is not None and tiles.index(chosen) >= self.grid.columns_for(max(1, self.grid.width())):
            tiles.remove(chosen)
            tiles.insert(0, chosen)
        if tiles != self.grid.tiles:
            self.grid.tiles = tiles
            self.grid.layout_tiles(self.grid.width())

    def choose(self, tile):
        """``tile`` is the chosen one now (picked here, or by an import): in the row too while the rest is folded."""
        if not self.open:
            self.lead_with_chosen()

    def follow(self):
        """The tiles have a new size: one row of them is as tall."""
        if not self.open and not self.reveal.running and self.holder.maximumHeight() != self.first_row():
            self.reveal.floor = self.first_row()
            self.holder.setMaximumHeight(self.first_row())


def map_names():
    return [name for name in map_art.maps() if name != "default"]
