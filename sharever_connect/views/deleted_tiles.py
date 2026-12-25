"""Recently deleted on Worlds (0.5.6): every deleted world as its map's picture, dimmed, with how many of its 7 days are
left in a ring, and the two ways on: Bring back, Delete forever. What happens on a press is in worlds.py."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from ..components import FoldCard, OneLine, button, hint, plain_tip, set_shown
from .picture_tiles import DaysRing, EvenTiles, MapPicture

LEAST, MOST = 270, 4
GROUND = QColor(12, 9, 10, 190)
WAIT = "Stop the running world first."


class DeletedPicture(MapPicture):
    """The map, quiet; over its corner the days that are left."""

    def __init__(self, place, days=None):
        super().__init__(place, 96, quiet=True)
        self.ring = None
        if days is not None:
            self.ring = DaysRing(days)
            self.ring.setParent(self)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if self.ring is not None:
            self.ring.move(self.width() - self.ring.width() - 12, 12)

    def paint_over(self, painter, box):
        if self.ring is not None:   # a dark ground: the number is read on any picture
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GROUND)
            painter.drawEllipse(QRectF(self.ring.geometry()).adjusted(-3, -3, 3, 3))


def deleted_tile(name, place, busy, back, forever=None, days=None, saved=True):
    """One deleted world. ``back`` and ``forever`` run on their buttons; without ``forever`` there is only one. The
    picture says which map it was; only that there is no save to bring back needs words."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(1, 1, 1, 1)
    layout.setSpacing(0)
    frame.picture = DeletedPicture(place, days)
    frame.picture.setAccessibleName(place)
    frame.setToolTip(plain_tip(place))
    if not saved:
        frame.picture.say("No saves")
    layout.addWidget(frame.picture)
    inside = QVBoxLayout()
    inside.setContentsMargins(16, 12, 16, 14)
    inside.setSpacing(2)
    title = OneLine(name, "row-heading")
    title.setProperty("elides", True)
    inside.addWidget(title)
    inside.addSpacing(8)
    row = QHBoxLayout()
    row.setSpacing(8)
    ways = [("Bring back", f"Bring back {name}", back, "secondary", "Put this world back")]
    if forever is not None:
        ways.append(("Delete forever", f"Delete {name} forever", forever, "ghost", "This can’t be undone."))
    for words, what, run, kind, tip in ways:
        press = button(words, lambda _checked=False, run=run: run(), kind)
        press.setAccessibleName(what)
        press.setEnabled(not busy)
        press.setToolTip(plain_tip(WAIT if busy else tip))
        row.addWidget(press)
    row.addStretch(1)
    inside.addLayout(row)
    layout.addLayout(inside)
    return frame


class DeletedCard(FoldCard):
    """The fold at the foot of Worlds. ``fill(tiles, why)`` replaces what is in it."""

    def __init__(self):
        self.why = hint("")
        self.why.setAccessibleName("About deleted worlds")
        super().__init__("Trash", "Recently deleted", "", extra=self.why, body_margins=(20, 0, 20, 20))
        self.why.hide()   # until there are words for it
        self.tiles = None

    def fill(self, tiles, why):
        self.why.tip_text = why
        set_shown(self.why, bool(why))
        self.why.setAccessibleDescription(why)
        if self.tiles is not None:
            self.tiles.hide()   # gone at once, not after the next paint
            self.rows_layout.removeWidget(self.tiles)
            self.tiles.deleteLater()
        self.tiles = EvenTiles(tiles, least=LEAST, most=MOST)
        self.tiles.setContentsMargins(0, 16, 0, 0)
        self.rows_layout.addWidget(self.tiles)
        self.title.setText(f"Recently deleted · {len(tiles)}")
