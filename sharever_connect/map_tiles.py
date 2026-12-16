"""Round 3 (map art v2): the Games page's game tile and the Create-world map picker's tiles.

Playground only for now: nothing in the app shows them yet. Their pictures come from map_art's Store, decoded
and scaled off the UI thread and kept per device size; until one is ready the tile shows the placeholder and
fades the picture in when it arrives."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from . import map_art
from .components import COLORS, ClockAnimation

GAME_SIZE = (196, 124)
GAME_RADIUS = 14
PICKER_WIDTH = 148                                # four per row (board W2-1)
PICKER_PICTURE = map_art.card_height(PICKER_WIDTH)   # the map's whole picture at its own shape
MIN_PICKER_WIDTH = 132   # a tile never gets narrower: its name and chip still fit
MAX_PICKER_WIDTH = 236   # nor wider: past this the grid takes another column
PICKER_NAME = 34         # one name line under the picture: padding 7 / 12 / 9, 15 px semibold
PICKER_RADIUS = 12
CHECK = 20               # the selected tile's check badge, 8 px from the top right
CHIP = {"base": "Base game", "free": "Free map", "paid": "Paid expansion"}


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
        map_art.store().ready.connect(self._ready)

    def request(self, width, height):
        return self.kind, self.key, width, height, self.widget.devicePixelRatioF()

    def get(self, width, height):
        image = map_art.store().get(*self.request(width, height))
        if image is not None and self.fade is None and self.level == 0.0:
            self.level = 1.0   # already made: no fade
        return image

    def _ready(self, request_key):
        try:
            width, height = request_key[2], request_key[3]
            if request_key != (self.kind, self.key, width, height, round(float(self.widget.devicePixelRatioF()), 3)):
                return
        except RuntimeError:
            return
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
    (build13, András: "the selection comes late"). No growing on hover: a calm lighter border instead."""

    pop_kind = ""   # never grows (pop.kind_of)

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled() and not self.isChecked():
            self.setChecked(True)
            self.repaint()   # shown now, not at the next frame after the release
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
        self.setFixedSize(PICKER_WIDTH, PICKER_PICTURE + PICKER_NAME)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.picture = _Picture(self, "card", map_art.card_key(map_name))

    def showEvent(self, event):
        super().showEvent(event)
        self.picture.get(self.width(), self.picture_height)   # asked for before it is painted or scrolled to

    def set_width(self, width):
        """As wide as the grid gives it (build13: use the whole window); the picture keeps its own shape."""
        width = max(MIN_PICKER_WIDTH, int(width))
        if width == self.width():
            return
        self.picture_height = map_art.card_height(width)
        self.setFixedSize(width, self.picture_height + PICKER_NAME)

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
        chip_font.setPixelSize(11)
        chip_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(chip_font)
        words = painter.fontMetrics().horizontalAdvance(self.chip)
        chip = QRectF(6, self.picture_height - 6 - (painter.fontMetrics().height() + 8), words + 14,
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
        font.setPixelSize(15)   # the board: 15 px semibold (design review)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS.get("text", "#FFFFFF")))
        name = painter.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, round(rect.width()) - 24)
        painter.drawText(QRectF(12, self.picture_height + 7, rect.width() - 24, PICKER_NAME - 16),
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
            badge = QRectF(rect.width() - CHECK - 8, 8, CHECK, CHECK)
            # A dark ring keeps the red badge apart from a red picture.
            painter.setPen(QPen(QColor(23, 20, 21, 230), 2))
            painter.setBrush(QColor(COLORS["accent"]))
            painter.drawEllipse(badge)
            tick = QPainterPath()
            tick.moveTo(badge.left() + 5.8, badge.center().y() + 0.4)
            tick.lineTo(badge.left() + 8.6, badge.center().y() + 3.2)
            tick.lineTo(badge.right() - 5.4, badge.center().y() - 3.2)
            painter.setPen(QPen(QColor("#FFFFFF"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tick)


class MapGrid(QWidget):
    """The map tiles in as many columns as the width allows (2 to 6), each tile as wide as its column, so the
    grid always fills its card and never runs past it (build13: the fourth column was cut at 1280 px)."""

    SPACING = 12

    def __init__(self, tiles=()):
        super().__init__()
        self.tiles = list(tiles)
        for tile in self.tiles:
            tile.setParent(self)
        self.columns = 0
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(2 * MIN_PICKER_WIDTH + self.SPACING)
        self.setFixedHeight(self.heightForWidth(4 * PICKER_WIDTH + 3 * self.SPACING))

    @classmethod
    def columns_for(cls, width):
        columns = max(2, min(6, (width + cls.SPACING) // (MIN_PICKER_WIDTH + cls.SPACING)))
        while columns < 6 and (width - cls.SPACING * (columns - 1)) / columns > MAX_PICKER_WIDTH:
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
        tile_width = max(MIN_PICKER_WIDTH, int((width - self.SPACING * (columns - 1)) // columns))
        rows = -(-len(self.tiles) // columns)
        return rows * (map_art.card_height(tile_width) + PICKER_NAME) + (rows - 1) * self.SPACING

    def sizeHint(self):   # noqa: N802
        from PySide6.QtCore import QSize
        width = max(self.width(), self.minimumWidth())   # asks for no width: it takes what the card has
        return QSize(width, self.heightForWidth(width))

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        height = self.layout_tiles(self.width())
        if height != self.height():
            self.setFixedHeight(height)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self, self.refit_parents)

    def refit_parents(self):
        """Its height changed with its width: every layout above it forgets the heights it measured for its
        width (box layouts keep them per width while wrapped lines are about) and lays out again, so the card
        holding the grid grows with it (build13 check: 6 px past its card at 800x600)."""
        def forget(layout):
            layout.invalidate()
            for index in range(layout.count()):
                inner = layout.itemAt(index).layout()
                if inner is not None:
                    forget(inner)

        chain, widget = [], self.parentWidget()
        while widget is not None and not widget.isWindow():
            chain.append(widget)
            if widget.inherits("QAbstractScrollArea"):
                break
            widget = widget.parentWidget()
        for widget in chain:
            if widget.layout() is not None:
                forget(widget.layout())
            widget.updateGeometry()
        for widget in chain:
            if widget.layout() is not None:
                widget.layout().activate()


def map_names():
    return [name for name in map_art.maps() if name != "default"]
