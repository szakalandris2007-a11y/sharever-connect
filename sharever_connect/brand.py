"""The Sharever icon at every size, each from the drawing made for it (Mossort step 6).

- sharever-icon.svg (A): 44 px and up; the top bar's logo and the large .ico sizes.
- sharever-icon-small.svg (B): 32-40 px.
- sharever-icon-tiny.svg (C): 16-24 px (the tray, a small taskbar).

A is never scaled down below 44 px and C is never scaled up: every size is rendered from its own drawing.
A is rendered whole and then cut to its rounded tile, so nothing it draws can show outside the tile. The
drawings have no wave (round 2): three stacked layers on a dark tile.
"""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .painting import ends_painters

ASSETS = Path(__file__).resolve().parent / "assets"
LARGE, SMALL, TINY = "sharever-icon.svg", "sharever-icon-small.svg", "sharever-icon-tiny.svg"
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
TILE = (8, 8, 240, 240, 58)   # A's tile and its clipPath, in its 256 viewBox


def drawing_for(size):
    """Which drawing a ``size`` px icon is rendered from."""
    if size <= 24:
        return TINY
    if size <= 40:
        return SMALL
    return LARGE


@ends_painters
def render(size, ratio=1.0, drawing=None):
    """The icon as a ``size`` px image (``ratio`` device pixels per pixel), transparent around the tile."""
    drawing = drawing or drawing_for(round(size * ratio))
    pixels = round(size * ratio)
    image = QImage(pixels, pixels, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    QSvgRenderer(str(ASSETS / drawing)).render(painter, QRectF(0, 0, pixels, pixels))
    if drawing == LARGE:
        scale = pixels / 256
        x, y, width, height, radius = (value * scale for value in TILE)
        tile = QPainterPath()
        tile.addRoundedRect(QRectF(x, y, width, height), radius, radius)
        outside = QPainterPath()
        outside.addRect(QRectF(0, 0, pixels, pixels))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillPath(outside.subtracted(tile), Qt.GlobalColor.transparent)
    painter.end()
    image.setDevicePixelRatio(ratio)
    return image


def pixmap(size, ratio=2.0):
    return QPixmap.fromImage(render(size, ratio))


def app_icon():
    """The window, taskbar and tray icon: the .ico (each size from its own drawing)."""
    return QIcon(str(ASSETS / "sharever.ico"))
