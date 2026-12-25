"""Pictures for questions about a drive (0.5.6): how much of its free space something takes, and from which drive to
which something moves."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import COLORS, OneLine, card, icon_pixmap, label, plain_tip
from ..painting import ends_painters


class Bar(QWidget):
    """The free space as a bar: what is taken of it in red, all of it in the error colour when it doesn't fit."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(10)
        self.share, self.fits = 0.0, True

    def say(self, share, fits):
        self.share, self.fits = share, fits
        self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        box = QRectF(self.rect())
        painter.setBrush(QColor(255, 255, 255, 26))
        painter.drawRoundedRect(box, 5, 5)
        painter.setBrush(QColor(COLORS["accent"] if self.fits else COLORS["error"]))
        box.setWidth(max(box.height(), box.width() * min(1.0, self.share)))
        painter.drawRoundedRect(box, 5, 5)


class RoomBar(QWidget):
    """"36 GB needed", "400 GB free on D:" and the bar of the two. Hidden while either isn't known."""

    def __init__(self):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 2, 0, 2)
        column.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(12)
        self.needs, self.has = label("", "row-title"), OneLine("", "small")
        self.has.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.needs)
        line.addWidget(self.has, 1)
        column.addLayout(line)
        self.bar = Bar()
        column.addWidget(self.bar)
        self.hide()

    def say(self, needed, free, drive):
        """``needed`` or ``free`` None: nothing is drawn, a guess least of all."""
        known = needed is not None and free is not None
        if known:
            from .state import size_text
            self.needs.setText(f"{size_text(needed)} needed")
            self.has.setText(f"{size_text(free)} free on {drive}")
            self.bar.say(needed / free if free > 0 else 1.0, needed <= free)
            self.setAccessibleName(f"{self.needs.text()}, {self.has.text()}")
        self.setVisible(known)


class FromTo(QWidget):
    """From this drive to that one, as two tiles with an arrow between them."""

    def __init__(self, old, new):
        super().__init__()
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        for index, name in enumerate((old, new)):
            if index:
                arrow = label("", "small")
                arrow.setPixmap(icon_pixmap("Chevron", "secondary", 18))
                line.addWidget(arrow)
            tile, inside = card(spacing=6, margins=(12, 12, 12, 12))
            picture = label("", "small")
            picture.setPixmap(icon_pixmap("Storage", "accentHighlight" if index else "secondary", 24))
            picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
            words = OneLine(name, "row-title")
            words.setAlignment(Qt.AlignmentFlag.AlignCenter)
            words.setToolTip(plain_tip(name))
            inside.addWidget(picture)
            inside.addWidget(words)
            line.addWidget(tile, 1)
        self.setAccessibleName(f"From {old} to {new}")
