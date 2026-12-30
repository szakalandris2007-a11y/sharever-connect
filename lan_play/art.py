"""The picture on top of a game's card. Original pictures made for Sharever (Lovable, 30 Dec 2026): no game's logo,
character or art is in them. The whole pictures are in the project's files, plan/lan-any-game/game-pictures."""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from sharever_connect.painting import ends_painters

FOLDER = Path(__file__).parent / "scenes"


class Scene(QWidget):
    """Fills its place, cut to fit; its two upper corners are the card's."""

    def __init__(self, key, height=96, radius=15):
        super().__init__()
        self.radius = radius
        self.whole = QPixmap(str(FOLDER / f"{key}.jpg"))
        self.ready, self.made_for = None, None
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def fitted(self):
        """The picture at this size on this screen, scaled once."""
        ratio = self.devicePixelRatioF()
        size = QSize(round(self.width() * ratio), round(self.height() * ratio))
        if self.made_for != size:
            big = self.whole.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                    Qt.TransformationMode.SmoothTransformation)
            self.ready = big.copy((big.width() - size.width()) // 2, (big.height() - size.height()) // 2,
                                  size.width(), size.height())
            self.ready.setDevicePixelRatio(ratio)
            self.made_for = size
        return self.ready

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, self.width(), self.height() + self.radius * 2), self.radius, self.radius)
        painter.setClipPath(clip)
        painter.fillRect(self.rect(), QColor("#1D0D11"))
        if not self.whole.isNull():
            painter.drawPixmap(QPointF(0, 0), self.fitted())
        painter.end()
