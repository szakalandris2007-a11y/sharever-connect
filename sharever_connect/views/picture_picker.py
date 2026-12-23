"""The world picture picker (round 2, step 9): a popover card under a world's picture with the five emblems.
A click picks one and applies it at once; Esc or a click outside closes it. The choice is kept on this PC."""

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..components import Emblem, icon_pixmap, label
from ..world_pictures import NAMES, PICTURES, picture_key
from ..painting import ends_painters

TITLE = "World picture"
FOOTNOTE = "For now this picture shows only on this PC."
TILE = 76
ACCENT = QColor("#E5202E")


class Ring(QWidget):
    """The chosen tile's 2 px accent ring and the small red check badge at its top-right."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.on = False
        self.check = icon_pixmap("Check", "#FFFFFF", 12)

    @ends_painters
    def paintEvent(self, event):
        if not self.on:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(ACCENT, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(1, 1, TILE - 2, TILE - 2), 13, 13)
        badge = QRectF(TILE - 22, 4, 18, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ACCENT)
        painter.drawEllipse(badge)
        painter.drawPixmap(int(badge.x() + 3), int(badge.y() + 3), self.check)


class PictureTile(QWidget):
    """One emblem on the warm glow, its name under it."""

    picked = Signal(str)

    def __init__(self, name, title):
        super().__init__()
        self.name = name
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.picture = Emblem("", radius=14, emblem=name)
        self.picture.setFixedSize(TILE, TILE)
        self.picture.setAccessibleName(title)
        self.picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignHCenter)
        self.ring = Ring(self.picture)
        self.ring.setGeometry(0, 0, TILE, TILE)
        self.title = label(title, "small")
        self.title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(self.title, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_chosen(self, chosen):
        self.ring.on = chosen
        self.ring.update()
        self.setAccessibleDescription("Chosen" if chosen else "")

    @property
    def chosen(self):
        return self.ring.on

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.picked.emit(self.name)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.picked.emit(self.name)
            return
        super().keyPressEvent(event)


class PicturePicker(QFrame):
    """The popover. ``pictures`` is the window's world_pictures.WorldPictures; ``key`` the world."""

    def __init__(self, pictures, key, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.pictures, self.key = pictures, picture_key(key)
        self.setAccessibleName(TITLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame()
        self.card.setObjectName("popover")
        outer.addWidget(self.card)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)
        layout.addWidget(label(TITLE, "card-title"))
        row = QHBoxLayout()
        row.setSpacing(14)
        self.tiles = {}
        for name, title in PICTURES:
            tile = PictureTile(name, title)
            tile.picked.connect(self.pick)
            self.tiles[name] = tile
            row.addWidget(tile)
        layout.addLayout(row)
        self.footnote = label(FOOTNOTE, "small")
        layout.addWidget(self.footnote)
        self.show_chosen()

    def current(self):
        return self.pictures.get(self.key)

    def show_chosen(self):
        current = self.current()
        for name, tile in self.tiles.items():
            tile.set_chosen(name == current)

    def pick(self, name):
        if name in NAMES:
            self.pictures.set(self.key, name)
        self.show_chosen()
        self.close()

    def place(self, anchor):
        """Where the card goes: its left edge on the picture's, 8 px under it, inside the window. It shifts
        left only when it would cross the window's right edge, and opens above when there's no room below."""
        self.adjustSize()
        window = anchor.window()
        left, top = window.mapToGlobal(QPoint(0, 0)).toTuple()
        right, bottom = left + window.width(), top + window.height()
        spot = anchor.mapToGlobal(QPoint(0, anchor.height() + 8))
        if spot.x() + self.width() > right - 8:
            spot.setX(right - 8 - self.width())
        spot.setX(max(left + 8, spot.x()))
        if spot.y() + self.height() > bottom - 8:
            spot.setY(max(top + 8, anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 8))
        return spot

    def open_under(self, anchor):
        """Show the card under ``anchor`` (the world's picture)."""
        self.move(self.place(anchor))
        self.show()
        tile = self.tiles.get(self.current())
        if tile is not None:
            tile.setFocus()
        return self


def open_picker(window, key, anchor):
    """Open the picker for world ``key`` under ``anchor``; None when this window keeps no pictures."""
    pictures = getattr(window, "pictures", None)
    if pictures is None or picture_key(key) is None:
        return None
    picker = PicturePicker(pictures, key, window)
    window.picker = picker
    return picker.open_under(anchor)
