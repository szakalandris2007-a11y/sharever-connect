"""A small scene of its own for each game: drawn here, nothing taken from any game."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from sharever_connect.painting import ends_painters

SKIES = {"minecraft": ("#2A1420", "#7A2A35"), "zomboid": ("#15161F", "#4A2230"), "factorio": ("#231710", "#7A3A20"),
         "terraria": ("#1B1830", "#6A2A48"), "rv": ("#2B1524", "#B04A3A"), "other": ("#1A1216", "#3A1A22")}


def _fill(painter, color):
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))


def _ridge(painter, color, w, h, base, height, waves, shift=0.0):
    path = QPainterPath(QPointF(0, h))
    for step in range(41):
        x = step / 40
        path.lineTo(x * w, h * base - h * height * (0.5 + 0.5 * math.sin(waves * x * math.tau + shift)))
    path.lineTo(w, h)
    _fill(painter, color)
    painter.drawPath(path)


def _blocks(p, w, h):
    size = h / 7
    _fill(p, "#F2B27A")
    p.drawRect(QRectF(w * 0.72, h * 0.16, size * 1.5, size * 1.5))
    columns = math.ceil(w / size)
    for shade, base, waves in (("#4A1E29", 3.6, 1.3), ("#2C1219", 2.2, 2.1)):
        for column in range(columns):
            tall = round(base + 1.2 * math.sin(column / columns * math.tau * waves + base))
            _fill(p, shade)
            p.drawRect(QRectF(column * size, h - tall * size, size + 0.5, tall * size))
            p.setBrush(QColor("#A8404A" if base < 3 else "#6E2C38"))
            p.drawRect(QRectF(column * size, h - tall * size, size + 0.5, size * 0.28))


def _town(p, w, h):
    _fill(p, "#E8D9C8")
    p.drawEllipse(QPointF(w * 0.78, h * 0.30), h * 0.13, h * 0.13)
    _ridge(p, "#2A1620", w, h, 0.80, 0.12, 1.5)
    for x, wide, tall, lit in ((0.08, 0.16, 0.36, True), (0.30, 0.12, 0.28, False), (0.47, 0.19, 0.42, True), (0.82, 0.13, 0.26, False)):
        left, top, width = x * w, h * (0.92 - tall), wide * w
        _fill(p, "#120B0F")
        p.drawRect(QRectF(left, top, width, h))
        p.drawPolygon(QPolygonF([QPointF(left - 5, top), QPointF(left + width / 2, top - h * 0.17), QPointF(left + width + 5, top)]))
        if lit:
            p.setBrush(QColor("#F2A65A"))
            p.drawRect(QRectF(left + width * 0.24, top + h * 0.09, width * 0.17, h * 0.11))
            p.drawRect(QRectF(left + width * 0.58, top + h * 0.09, width * 0.17, h * 0.11))
    _fill(p, "#0C0709")
    p.drawRect(QRectF(0, h * 0.90, w, h * 0.1))


def _gear(p, x, y, radius, teeth, color, hole):
    path = QPainterPath()
    for step in range(teeth * 4):
        r = radius if step % 4 in (0, 1) else radius * 0.78
        angle = (step - 0.5) / (teeth * 4) * math.tau
        point = QPointF(x + r * math.cos(angle), y + r * math.sin(angle))
        path.moveTo(point) if step == 0 else path.lineTo(point)
    path.closeSubpath()
    cut = QPainterPath()
    cut.addEllipse(QPointF(x, y), radius * hole, radius * hole)
    _fill(p, color)
    p.drawPath(path.subtracted(cut))


def _works(p, w, h):
    _fill(p, "#2A1712")
    for x, tall in ((0.60, 0.62), (0.70, 0.50), (0.86, 0.70)):
        p.drawRect(QRectF(x * w, h * (0.86 - tall), w * 0.05, h))
    p.drawRect(QRectF(w * 0.55, h * 0.55, w * 0.42, h))
    _gear(p, w * 0.20, h * 0.50, h * 0.36, 11, "#C4552E", 0.36)
    _gear(p, w * 0.20 + h * 0.55, h * 0.28, h * 0.21, 8, "#7E3520", 0.36)
    _fill(p, "#120B08")
    p.drawRect(QRectF(0, h * 0.84, w, h * 0.16))
    for step in range(9):
        p.setBrush(QColor("#E9A24C" if step % 3 else "#C4552E"))
        p.drawRoundedRect(QRectF((step + 0.3) * w / 9, h * 0.75, h * 0.11, h * 0.09), 2, 2)


def _digging(p, w, h):
    _ridge(p, "#3A1D3C", w, h, 0.62, 0.22, 1.2, 1.0)
    for x, size in ((0.16, 1.0), (0.30, 0.75), (0.80, 1.1)):
        _fill(p, "#1D0E16")
        p.drawRect(QRectF(x * w - 2, h * 0.36, 4, h * 0.3))
        p.setBrush(QColor("#A83A55"))
        p.drawEllipse(QPointF(x * w, h * 0.36), h * 0.15 * size, h * 0.17 * size)
    for top, color in ((0.62, "#5A2636"), (0.68, "#331722"), (0.86, "#1D0D14")):
        _fill(p, color)
        p.drawRect(QRectF(0, h * top, w, h))
    path = QPainterPath(QPointF(w * 0.50, h * 0.62))
    path.lineTo(w * 0.56, h * 0.62)
    path.lineTo(w * 0.56, h * 0.76)
    path.lineTo(w * 0.72, h * 0.76)
    path.lineTo(w * 0.72, h * 0.90)
    path.lineTo(w * 0.50, h * 0.90)
    path.closeSubpath()
    _fill(p, "#0E0609")
    p.drawPath(path)
    for x, y, color in ((0.68, 0.83, "#F2B45A"), (0.12, 0.79, "#E8606A"), (0.34, 0.90, "#F2B45A"), (0.88, 0.80, "#E8606A")):
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(x * w, y * h), 3, 3)


def _road(p, w, h):
    _fill(p, "#F6C08A")
    p.drawEllipse(QPointF(w * 0.30, h * 0.42), h * 0.17, h * 0.17)
    _ridge(p, "#6A2A34", w, h, 0.66, 0.30, 1.6, 0.4)
    _ridge(p, "#3A1822", w, h, 0.78, 0.18, 1.1, 2.4)
    _fill(p, "#150C10")
    p.drawRect(QRectF(0, h * 0.80, w, h * 0.2))
    p.setBrush(QColor("#E8D9C8"))
    for step in range(8):
        p.drawRect(QRectF((step + 0.2) * w / 8, h * 0.895, w * 0.05, 2))
    left, top, wide, tall = w * 0.56, h * 0.44, w * 0.27, h * 0.36
    p.setBrush(QColor("#EFE3D8"))
    p.drawRoundedRect(QRectF(left, top, wide, tall), 7, 7)
    p.drawRoundedRect(QRectF(left + wide * 0.7, top + tall * 0.36, wide * 0.46, tall * 0.64), 6, 6)
    p.setBrush(QColor("#CF2F3F"))
    p.drawRect(QRectF(left, top + tall * 0.62, wide * 1.15, tall * 0.14))
    p.setBrush(QColor("#2B1D21"))
    p.drawRoundedRect(QRectF(left + wide * 0.12, top + tall * 0.18, wide * 0.24, tall * 0.28), 3, 3)
    p.drawRoundedRect(QRectF(left + wide * 0.44, top + tall * 0.18, wide * 0.24, tall * 0.28), 3, 3)
    for x in (0.22, 0.92):
        p.setBrush(QColor("#0C0709"))
        p.drawEllipse(QPointF(left + wide * x, top + tall), tall * 0.17, tall * 0.17)
        p.setBrush(QColor("#8A7F82"))
        p.drawEllipse(QPointF(left + wide * x, top + tall), tall * 0.07, tall * 0.07)


def _any(p, w, h):
    size = min(h * 0.44, w * 0.24)
    centres = [QPointF(w * x, h * y) for x, y in ((0.18, 0.62), (0.50, 0.32), (0.82, 0.62))]
    p.setPen(QPen(QColor("#E63946"), 2.5))
    p.drawLine(centres[0], centres[1])
    p.drawLine(centres[1], centres[2])
    for centre in centres:
        box = QRectF(centre.x() - size / 2, centre.y() - size * 0.36, size, size * 0.68)
        foot = box.bottom() + size * 0.17
        p.setPen(QPen(QColor("#BDB2B5"), 2))
        p.setBrush(QColor("#1D0D11"))
        p.drawRoundedRect(box, 4, 4)
        p.drawLine(QPointF(centre.x(), box.bottom()), QPointF(centre.x(), foot))
        p.drawLine(QPointF(centre.x() - size * 0.2, foot), QPointF(centre.x() + size * 0.2, foot))


SCENES = {"minecraft": _blocks, "zomboid": _town, "factorio": _works, "terraria": _digging, "rv": _road, "other": _any}


class Scene(QWidget):
    """The picture on top of a game's card: its two upper corners are the card's."""

    def __init__(self, key, height=96, radius=15):
        super().__init__()
        self.key, self.radius = key, radius
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h + self.radius * 2), self.radius, self.radius)
        painter.setClipPath(clip)
        sky = QLinearGradient(0, 0, 0, h)
        top, bottom = SKIES[self.key]
        sky.setColorAt(0, QColor(top))
        sky.setColorAt(1, QColor(bottom))
        painter.fillRect(self.rect(), sky)
        SCENES[self.key](painter, w, h)
        painter.end()
