"""The sign-in screens' picture (sign-in art v2): the website's whole ARK illustration, filling everything right of
the form, with no box, border or radius, melting into the dark form side.

Quality rules (they hold for every picture in the app):

* never scale a file up: the smallest of the 1920 / 2880 / 3840 files that covers the area's device pixels;
* scale down once, smoothly, off the UI thread, and keep the result per size; while a window is being resized
  the last sharp picture is shown stretched, and the sharp one for the new size swaps in 120 ms after the size
  settles;
* draw on whole device pixels, clipped to the area;
* the flat colour ``PLACEHOLDER`` until the picture is ready, then a 160 ms fade.

The left fade and the bottom scrim are baked into the picture when it is made, so painting is one 1:1 copy."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QLinearGradient, QPainter
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QLabel, QWidget

from ..components import ASSETS, ClockAnimation, reduces_motion

FILES = ((1920, ASSETS / "hero" / "signin-scene-1920.jpg"), (2880, ASSETS / "hero" / "signin-scene-2880.jpg"),
         (3840, ASSETS / "hero" / "signin-scene-3840.jpg"))
SOURCE_SHAPE = (3840, 2143)
ANCHOR = (0.70, 0.50)                 # cover: which part of the picture stays in view
LEFT_FADE = ((0, 0.0), (70, 0.05), (150, 0.28), (240, 0.72), (330, 1.0))   # logical px from the area's left edge
SCRIM_HEIGHT = 300
SCRIM_RGB = (10, 6, 7)
SCRIM_ALPHA = 0.78
SCRIM_SIDE = 300                      # the scrim follows its own left fade: 0 at the left edge, full from 300 px
PLACEHOLDER = "#0D0809"
FADE_MS = 160
SETTLE_MS = 120
OVERLAP = 130                         # the area starts this far left of the 560 px form column's edge (430 at 1360)


def pick(device_width, device_height):
    """The smallest file that covers the area (cover fit) at its device size, else the largest."""
    scale = max(device_width / SOURCE_SHAPE[0], device_height / SOURCE_SHAPE[1])
    need = SOURCE_SHAPE[0] * scale
    for width, path in FILES:
        if width >= need - 0.5:
            return path
    return FILES[-1][1]


def left_alpha(x, stops=LEFT_FADE):
    """The picture's alpha at ``x`` logical px from the area's left edge: linear between the stops."""
    if x <= stops[0][0]:
        return stops[0][1]
    for (x0, a0), (x1, a1) in zip(stops, stops[1:]):
        if x <= x1:
            return a0 + (a1 - a0) * (x - x0) / (x1 - x0)
    return stops[-1][1]


def make(width, height, ratio):
    """The finished picture for a ``width`` x ``height`` logical area on a ``ratio`` screen, or None.
    Safe off the UI thread (QImage only)."""
    device_w, device_h = max(1, round(width * ratio)), max(1, round(height * ratio))
    path = pick(device_w, device_h)
    if not Path(path).is_file():
        return None
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    source = reader.read()
    if source.isNull():
        return None
    scale = max(device_w / source.width(), device_h / source.height())
    scaled_w, scaled_h = max(device_w, round(source.width() * scale)), max(device_h, round(source.height() * scale))
    scaled = source.scaled(scaled_w, scaled_h, Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
    x = round((scaled.width() - device_w) * ANCHOR[0])
    y = round((scaled.height() - device_h) * ANCHOR[1])
    image = scaled.copy(x, y, device_w, device_h).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    # The bottom scrim, itself faded in from the left.
    scrim_top = device_h - SCRIM_HEIGHT * ratio
    shade = QImage(device_w, device_h, QImage.Format.Format_ARGB32_Premultiplied)
    shade.fill(Qt.GlobalColor.transparent)
    shade_painter = QPainter(shade)
    down = QLinearGradient(0, scrim_top, 0, device_h)
    clear = QColor(*SCRIM_RGB, 0)
    dark = QColor(*SCRIM_RGB, round(255 * SCRIM_ALPHA))
    down.setColorAt(0, clear)
    down.setColorAt(1, dark)
    shade_painter.fillRect(QRectF(0, scrim_top, device_w, device_h - scrim_top), down)
    shade_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    side = QLinearGradient(0, 0, SCRIM_SIDE * ratio, 0)
    side.setColorAt(0, QColor(0, 0, 0, 0))
    side.setColorAt(1, QColor(0, 0, 0, 255))
    shade_painter.fillRect(QRectF(0, 0, device_w, device_h), side)
    shade_painter.end()
    painter.drawImage(0, 0, shade)
    # The left fade on the picture's alpha.
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    fade = QLinearGradient(0, 0, LEFT_FADE[-1][0] * ratio, 0)
    for at, alpha in LEFT_FADE:
        fade.setColorAt(at / LEFT_FADE[-1][0], QColor(0, 0, 0, round(255 * alpha)))
    painter.fillRect(QRectF(0, 0, min(device_w, LEFT_FADE[-1][0] * ratio + 1), device_h), fade)
    painter.end()
    image.setDevicePixelRatio(ratio)
    return image


class _Job(QRunnable):
    def __init__(self, maker, key):
        super().__init__()
        self.maker, self.key = maker, key

    def run(self):
        try:
            image = make(*self.key)
        except Exception:   # noqa: BLE001 - a broken file is a missing picture, never a crash
            image = None
        self.maker.done.emit(self.key, image)


class _Maker(QObject):
    done = Signal(tuple, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)


class Scene(QWidget):
    """The picture area and its two lines of words. Its owner sets its geometry (``place``)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName("Picture: a T-rex roaring at a volcano")
        self.images = {}
        self.pending = set()
        self.shown = None          # the picture painted now (may be the last size's, stretched while resizing)
        self.level = 0.0
        self.caption_left = 0
        self.maker = _Maker(self)
        self.maker.done.connect(self._made, Qt.ConnectionType.QueuedConnection)
        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.setInterval(SETTLE_MS)
        self.settle.timeout.connect(self.request)
        self.fade = ClockAnimation(self)
        self.fade.setDuration(FADE_MS)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.valueChanged.connect(self._faded)
        self.title = QLabel("Play with your friends\non your own PCs.", self)
        self.title.setObjectName("scene-title")
        self.sub = QLabel("No rented servers.", self)
        self.sub.setObjectName("scene-sub")
        for label, size, weight, colour in ((self.title, 30, 700, "#FFFFFF"),
                                            (self.sub, 16, 400, "rgba(255, 255, 255, 0.82)")):
            label.setStyleSheet(f"font-size: {size}px; font-weight: {weight}; color: {colour}; "
                                "background: transparent;")
            shadow = QGraphicsDropShadowEffect(label)
            shadow.setOffset(0, 1)
            shadow.setBlurRadius(14)
            shadow.setColor(QColor(0, 0, 0, 140))
            label.setGraphicsEffect(shadow)
        self.title.setAccessibleName("Play with your friends on your own PCs.")

    def key(self):
        return (self.width(), self.height(), round(self.devicePixelRatioF(), 3))

    def place(self, rect, caption_left):
        """Fill ``rect`` (logical, in the parent); the words start ``caption_left`` px into the area."""
        self.caption_left = caption_left
        self.setGeometry(rect)
        self.lower()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.title.adjustSize()
        self.sub.adjustSize()
        bottom = self.height() - 44
        self.sub.move(self.caption_left, bottom - self.sub.height())
        self.title.move(self.caption_left, self.sub.y() - 8 - self.title.height())
        if self.key() in self.images:
            self.shown = self.images[self.key()]
        elif self.shown is None:
            self.request()   # the first size: at once
        else:
            self.settle.start()   # a resize drag: the last picture stretched until the size settles

    def showEvent(self, event):
        super().showEvent(event)
        if self.key() not in self.images:
            self.request()

    def request(self):
        key = self.key()
        if key[0] <= 0 or key[1] <= 0 or key in self.images or key in self.pending:
            return
        self.pending.add(key)
        self.maker.pool.start(_Job(self.maker, key))

    def wait(self, timeout_ms=5000):
        """Tests: until the picture asked for is made."""
        from PySide6.QtCore import QCoreApplication, QElapsedTimer
        clock = QElapsedTimer()
        clock.start()
        while clock.elapsed() < timeout_ms:
            self.maker.pool.waitForDone(timeout_ms)
            QCoreApplication.sendPostedEvents()
            QCoreApplication.processEvents()
            if self.key() in self.images or not self.isVisible():
                return
            self.request()

    def _made(self, key, image):
        self.pending.discard(key)
        if image is None:
            return
        if len(self.images) > 4:
            self.images.clear()
        self.images[key] = image
        first = self.shown is None
        if key != self.key():   # the size changed meanwhile: better stretched than flat, and ask for this size
            if first:
                self.shown = image
                self.level = 1.0
                self.update()
            self.request()
            return
        self.shown = image
        if first and self.isVisible() and not reduces_motion():
            self.level = 0.0
            self.fade.start()
        else:
            self.level = 1.0
        self.update()

    def _faded(self, value):
        self.level = float(value)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setClipRect(self.rect())
        if self.shown is None or self.level < 1.0:   # the flat colour, with the picture's own left fade
            flat = QLinearGradient(0, 0, LEFT_FADE[-1][0], 0)
            for at, alpha in LEFT_FADE:
                colour = QColor(PLACEHOLDER)
                colour.setAlphaF(alpha)
                flat.setColorAt(at / LEFT_FADE[-1][0], colour)
            painter.fillRect(self.rect(), flat)
        if self.shown is None:
            return
        painter.setOpacity(self.level)
        if self.images.get(self.key()) is self.shown:
            from ..theme import blit
            blit(painter, self.shown)   # 1:1 on whole device pixels
        else:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRectF(self.rect()), self.shown)
