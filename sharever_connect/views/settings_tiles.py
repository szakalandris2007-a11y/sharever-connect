"""The pictures and tiles Settings, My game, Diagnostics and the setup guide are built from (0.5.6): a switch as a tile,
a tile with its buttons under its words, a picture that opens a page, and the grid they stand in.
Facts in a ring and rows come from views.parts. Every setting's tile is still a SettingRow, so the search and Take me there treat it as one."""

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import map_art
from ..components import SURFACES, OneLine, SettingRow, chevron_icon, label, repolish, show_if
from ..layouts import layout_at
from ..map_tiles import _Picture
from ..painting import ends_painters
from .parts import GAP as CARD_GAP, put_away
from .setting_rows import OpenCard, PageCard, Row

GAP = 12            # between tiles inside a card (cards stand parts.GAP apart)
LEAST = 300         # a tile is at least this wide; with less room there is one column


class RowTile(Row):
    """A setting as a tile: its picture, its name with the "?", and its control at the right."""

    PAD = (14, 12, 14, 12)

    def __init__(self, glyph, title, control=None, why="", line=""):
        super().__init__(title, control, why, line)
        self.lead(glyph)
        self.layout().setContentsMargins(*self.PAD)
        self.layout().setSpacing(12)
        self.title.setWordWrap(True)
        self.setObjectName("switchTile")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMinimumWidth(1)   # the grid's columns are equal, whatever the words ask for

    def words_width(self):
        """The room the words have beside the picture and the control."""
        layout = self.layout()
        margins = layout.contentsMargins()
        taken = margins.left() + margins.right() + self.tile.width() + layout.spacing()
        controls = self.controls.sizeHint().width()
        return self.width() - taken - (controls + layout.spacing() if controls else 0)

    def fit_words(self):
        if not hasattr(self, "tile"):
            return
        room = self.words_width()
        if room <= 0:
            return
        changed = False
        for text in (self.title, self.detail):
            if text.isHidden() or not text.text():
                continue
            text.ensurePolished()
            before = (text.minimumWidth(), text.minimumHeight())
            width = room
            mark = getattr(self, "mark", None)
            if text is self.title and mark is not None:   # as wide as its words, so the "?" stands right after them
                least = 1 + max(text.fontMetrics().horizontalAdvance(line) for line in text.text().split("\n"))
                width = min(least + 1, max(1, room - mark.width() - 8))
                if text.maximumWidth() != width or text.minimumWidth() != width:
                    text.setFixedWidth(width)
            text.setMinimumHeight(0)   # heightForWidth never answers less than the minimum
            text.setMinimumHeight(max(0, text.heightForWidth(width)))
            changed |= (text.minimumWidth(), text.minimumHeight()) != before
        if changed:
            self.updateGeometry()


class SwitchBox(RowTile):
    """A switch as a tile: a press anywhere on it turns it, and it looks lit while it is on."""

    def __init__(self, glyph, title, toggle, why="", line=""):
        super().__init__(glyph, title, toggle, why, line)
        self.toggle = toggle
        self._pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        toggle.toggled.connect(self.show_on)
        self.show_on()

    def show_on(self, *_):
        on = self.toggle.isChecked()
        if self.property("on") != on:
            self.setProperty("on", on)
            repolish(self)

    def mousePressEvent(self, event):   # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton and self.toggle.isEnabled()
        event.accept()

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self._pressed = self._pressed, False
        event.accept()
        if pressed and self.rect().contains(event.position().toPoint()):
            self.toggle.toggle()


class ActionTile(RowTile):
    """A tile whose buttons stand under its words: they never squeeze them, however many there are."""

    def __init__(self, glyph, title, why="", line="", head=None):
        super().__init__(glyph, title, None, why, line)
        outer = self.layout()
        if head is not None:   # a ring in the icon's place
            outer.replaceWidget(self.tile, head)
            self.tile.hide()
            self.tile.deleteLater()
            self.tile = head
        outer.setAlignment(self.tile, Qt.AlignmentFlag.AlignTop)
        words = layout_at(outer, 1)
        outer.setAlignment(words, Qt.AlignmentFlag(0))
        outer.removeItem(self.controls)
        self.controls.setParent(None)
        words.addStretch(1)   # tiles of one line share a height: the buttons stand level
        words.addSpacing(8)
        words.addLayout(self.controls)
        self.controls.addStretch(1)

    def add(self, control):
        self.controls.insertWidget(self.controls.count() - 1, control)
        return control

    def words_width(self):
        layout = self.layout()
        margins = layout.contentsMargins()
        return self.width() - margins.left() - margins.right() - self.tile.width() - layout.spacing()


class TileGrid(QWidget):
    """Tiles in as many equal columns as fit, at most ``most``. One with the ``whole`` property takes a line of its own,
    and so does the last one left alone. A hidden tile leaves no gap."""

    def __init__(self, tiles=(), most=2, least=LEAST, gap=GAP):
        super().__init__()
        self.tiles, self.most, self.least = [], most, least
        # Never taller than its tiles: a tile that stretches would make the whole card take the page's spare room, and a
        # card that folds would only give it back with a jump at the end
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(gap)
        self.placed = None
        for tile in tiles:
            self.add(tile)

    def add(self, tile):
        self.tiles.append(tile)
        tile.installEventFilter(self)
        self.place()

    def eventFilter(self, watched, event):   # noqa: N802
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent):
            self.place()
        return False

    def columns(self, count):
        room = self.width() if self.width() > 1 else 2 * self.least + self.grid.spacing()
        fits = (room + self.grid.spacing()) // (self.least + self.grid.spacing())
        columns = max(1, min(self.most, count, fits))
        if columns > 2 and count % columns == 1:
            columns -= 1   # two and two, not one left alone under three
        return columns

    def place(self):
        shown = [tile for tile in self.tiles if not put_away(tile)]
        halves = [tile for tile in shown if not tile.property("whole")]
        columns = self.columns(max(1, len(halves)))
        spots, line, column = [], 0, 0
        for index, tile in enumerate(shown):
            if tile.property("whole"):
                if column:
                    line, column = line + 1, 0
                spots.append((line, 0, columns))
                line += 1
                continue
            alone = column == 0 and columns > 1 and not any(not t.property("whole") for t in shown[index + 1:])
            spots.append((line, column, columns if alone else 1))
            column += 1
            if column == columns or alone:
                line, column = line + 1, 0
        placed = (tuple(map(id, shown)), columns, tuple(spots))
        if placed == self.placed:
            return
        for tile in self.tiles:
            self.grid.removeWidget(tile)
        for tile, (row, at, span) in zip(shown, spots):
            self.grid.addWidget(tile, row, at, 1, span)
        for at in range(max(columns, self.most)):
            self.grid.setColumnStretch(at, 1 if at < columns else 0)
        self.placed = placed

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.place()


class TileCard(OpenCard):
    """An open card of Settings whose settings are tiles, its name inside it like My game's cards."""

    BODY = (20, 18, 20, 20)

    def __init__(self, glyph, title, rows, most=2, named=True):
        super().__init__(glyph, title, ())
        self.name = label(title, "row-heading")
        self.rows_layout.addWidget(self.name)   # in the card before it is shown or hidden
        self.name.setVisible(named)
        if named:
            self.rows_layout.addSpacing(12)
        self.tiles = TileGrid(most=most)
        self.rows_layout.addWidget(self.tiles)
        for row in rows:
            self.add(row)
        if not named:   # one setting alone: the card is its tile
            self.rows_layout.setContentsMargins(6, 6, 6, 6)
            for row in rows:
                row.setObjectName("")

    def add(self, row):
        if not hasattr(self, "tiles"):   # the card is still being made
            return super().add(row)
        self.tiles.add(row)
        self.rows.append(row)
        return row


def rounded(rect, radius):
    shape = QPainterPath()
    shape.addRoundedRect(rect, radius, radius)
    return shape


class Pressed(QFrame):
    """A card that is one button."""

    clicked = Signal()

    def __init__(self, name):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)
        self._pressed = False

    def mousePressEvent(self, event):   # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self._pressed = self._pressed, False
        event.accept()
        if pressed and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


def arrow():
    mark = label("")
    mark.setPixmap(chevron_icon(0, "secondary", 16).pixmap(QSize(16, 16)))
    return mark


class PictureCard(Pressed):
    """A picture that opens a page: Sharever's own art, a name and at most one line."""

    RADIUS = 16

    def __init__(self, art, title, line="", height=132):
        """``art``: (kind, key) of map_art, as map_art.scene gives it."""
        super().__init__(title)
        self.setObjectName("pictureCard")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.picture = _Picture(self, *art)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 16, 18, 16)
        words = QVBoxLayout()
        words.setSpacing(2)
        row.addLayout(words, 1)   # in the card before anything is shown
        words.addStretch(1)
        self.title, self.line = OneLine(title, "row-heading"), OneLine(line, "small")
        words.addWidget(self.title)
        words.addWidget(self.line)
        show_if(self.line, bool(line))
        row.addWidget(arrow(), 0, Qt.AlignmentFlag.AlignBottom)

    def set_words(self, title, line=""):
        self.title.setText(title)
        self.line.setText(line)
        self.line.setVisible(bool(line))

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        painter.setClipPath(rounded(rect, self.RADIUS))
        self.picture.draw(painter, rect)
        # Two shades over it: the foot, and the side the words are on
        map_art.bottom_shade(painter, rect, 0.2, QColor(10, 7, 8, 215))
        side = QLinearGradient(rect.left(), 0, rect.left() + rect.width() * 0.7, 0)
        side.setColorAt(0, QColor(10, 7, 8, 120))
        side.setColorAt(1, QColor(10, 7, 8, 0))
        painter.fillRect(rect, side)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 70 if self.underMouse() else 23), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, self.RADIUS)


class PictureRow(SettingRow):
    """A picture that opens a page and is one of Settings' rows, so the search finds it by its name."""

    def __init__(self, art, title, open_):
        super().__init__(title)
        self.card = PictureCard(art, title)
        self.card.clicked.connect(open_)
        self.title.hide()
        layout = self.layout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.setStretch(0, 0)
        layout.addWidget(self.card, 1)
        self.setMinimumWidth(1)

    def fit_words(self):
        """Its words are the picture's."""


WARM = "#2A0A0E"


class WarmCard(PageCard):
    """The card that opens the account: a soft red light from its left, as on a world's header."""

    def __init__(self, glyph, title, line="", picture=None):
        super().__init__(glyph, title, line, picture)
        self.setObjectName("warmCard")
        self.layout().setContentsMargins(24, 20, 20, 20)
        self.layout().setSpacing(18)
        self.title.setProperty("role", "panel-title")
        self._drawn = None, None

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        from ..theme import dithered_gradient
        ratio, rect = self.devicePixelRatioF(), QRectF(self.rect())
        key = self.width(), self.height(), ratio
        if self._drawn[0] != key:
            wide, tall = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
            light = dithered_gradient(wide, tall, QPointF(0, 0), QPointF(wide, 0),
                                      ((0, WARM), (0.6, SURFACES["card"]), (1, SURFACES["card"])))
            light.setDevicePixelRatio(ratio)
            picture = QPixmap(wide, tall)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipPath(rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), PictureCard.RADIUS))
            painter.drawImage(QPointF(0, 0), light)
            painter.end()
            self._drawn = key, picture
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.drawPixmap(0, 0, self._drawn[1])
        painter.setPen(QPen(QColor(255, 255, 255, 60 if self.property("hover") else 23), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), PictureCard.RADIUS, PictureCard.RADIUS)


class Beside(QWidget):
    """One thing with others stacked beside it; under each other in a narrow window."""

    def __init__(self, first, others, turn=620):
        super().__init__()
        self.turn = turn
        self.line = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.line.setContentsMargins(0, 0, 0, 0)
        self.line.setSpacing(CARD_GAP)
        self.line.addWidget(first, 1)
        stack = QVBoxLayout()
        stack.setSpacing(CARD_GAP)
        for other in others:
            stack.addWidget(other)
        self.line.addLayout(stack, 1)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        way = QBoxLayout.Direction.LeftToRight if self.width() >= self.turn else QBoxLayout.Direction.TopToBottom
        if way != self.line.direction():
            self.line.setDirection(way)
