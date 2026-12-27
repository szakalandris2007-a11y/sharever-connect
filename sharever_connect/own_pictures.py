"""A picture the player chose: opened upright, in true colours, without the photo's own notes, and written small enough.

A list's picture (list_pictures) and a report's (views/reports_view) both come through here, so every kind of file works
the same in both (0.5.8): a phone's photo is turned upright, Paint's colour profile is worked into the colours, and no
place, camera, date or comment comes along. Everything here blocks: it belongs on a worker thread. A 12-megapixel photo
took seconds in a report before, and the window stood still for them."""

import logging
import os
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColorSpace, QImage, QImageReader, QImageWriter, QPainter

from .painting import ends_painters

log = logging.getLogger("sharever.own_pictures")

KINDS = (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".gif")
TYPES = "Pictures ({})".format(" ".join(f"*{kind}" for kind in KINDS))
LOOKS_LIKE = KINDS + (".heic", ".heif", ".avif", ".tif", ".tiff")   # dropped or pasted: these get an answer in words
FILE_BYTES = 60 * 1024**2      # a bigger file isn't opened
MAX_PIXELS = 120_000_000       # nor one with more pixels (a phone's largest photo has 108 million)
CANNOT_READ = "Connect can’t open this picture. Choose a JPG or PNG."
TOO_LARGE = "This file is too large. Choose a smaller picture."
SAMPLE = 192                   # for_report looks at pieces of this size first
STRIP = 128                    # rows drawn at a time, with a breath between: Python lets no other thread run meanwhile
BREATH = 0.0005
REPORT_SIDE = 3840             # a report's picture, along its longer edge: a 4K screen as it is
SHOWN_SIDE = 1920              # what the window keeps of it to show

# Each of Qt's picture classes is used once here, on import: PySide makes a class at its first use, and two threads
# making the same one at the same moment crash the program (mod_pictures.py).
_first = QImageReader(":/none")
_first.size(), _first.read(), _first.setAutoTransform(True), _first.setDecideFormatFromContent(True), _first.transformation()
_blank = QImage(1, 1, QImage.Format.Format_RGB32)
_blank.convertedToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
QImageWriter(":/none", b"jpg").setQuality(80)


@ends_painters
def _first_painter():
    painter = QPainter(_blank)
    painter.end()


_first_painter()


def read(path, side, covers=False):
    """The picture in the file ``path``, upright. Decoded no larger than ``side`` points along its longer edge
    (``covers``: its shorter one). ValueError with words for the player."""
    try:
        if os.path.getsize(path) > FILE_BYTES:
            raise ValueError(TOO_LARGE)
    except OSError:
        raise ValueError(CANNOT_READ) from None
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)   # a PNG named .jpg opens too
    reader.setAutoTransform(True)      # a photo held upright stands upright
    reader.setAllocationLimit(512)
    size = reader.size()
    if not size.isValid() or size.isEmpty() or size.width() * size.height() > MAX_PIXELS:
        raise ValueError(CANNOT_READ)
    if (min if covers else max)(size.width(), size.height()) > side:
        keep = Qt.AspectRatioMode.KeepAspectRatioByExpanding if covers else Qt.AspectRatioMode.KeepAspectRatio
        reader.setScaledSize(size.scaled(QSize(side, side), keep).expandedTo(QSize(1, 1)))
    image = reader.read()
    del reader
    if image.isNull():
        raise ValueError(CANNOT_READ)
    return image


def true_colours(image):
    """``image`` with its colour profile worked into its colours."""
    if not image.colorSpace().isValid():
        return image
    true = image.convertedToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))   # convertTo… answers None
    return image if true.isNull() else true   # a profile Qt can't use: its colours as they are


@ends_painters
def plain(image, back=None):
    """``image`` on a new picture, in true colours: nothing but its colours comes along, no notes of a file. ``back``:
    the colour behind see-through parts, else they stay see-through."""
    wide, high = image.width(), image.height()
    clear = back is None and image.hasAlphaChannel()
    made = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied if clear else QImage.Format.Format_RGB32)
    if made.isNull():      # no memory for it
        raise ValueError(CANNOT_READ)
    painter = QPainter(made)
    for top in range(0, high, STRIP):
        part = true_colours(image.copy(0, top, wide, min(STRIP, high - top)))
        part.setDevicePixelRatio(1.0)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if clear:
            painter.drawImage(0, top, part)
        else:
            painter.fillRect(0, top, wide, STRIP, back or Qt.GlobalColor.black)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.drawImage(0, top, part)
        time.sleep(BREATH)
    painter.end()
    return made


@ends_painters
def _halved_at_most(image, size):
    made = QImage(size, image.format())
    if made.isNull():
        raise ValueError(CANNOT_READ)
    painter = QPainter(made)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    for top in range(0, size.height(), STRIP):
        painter.setClipRect(QRect(0, top, size.width(), STRIP))
        painter.fillRect(0, top, size.width(), STRIP, Qt.GlobalColor.transparent)
        painter.drawImage(QRectF(0, 0, size.width(), size.height()), image, QRectF(image.rect()))
        time.sleep(BREATH)
    painter.end()
    return made


def within(image, side):
    """A plain ``image`` no longer than ``side`` along either edge."""
    size = image.size().scaled(QSize(side, side), Qt.AspectRatioMode.KeepAspectRatio).expandedTo(QSize(1, 1))
    while image.width() > size.width() or image.height() > size.height():
        image = _halved_at_most(image, size.expandedTo(QSize((image.width() + 1) // 2, (image.height() + 1) // 2)))
    return image


def written(image, kind, quality):
    """``image`` as the bytes of a ``kind`` (b"jpg", b"png") file, b"" when it can't be. Through a file: off the UI
    thread a QBuffer answers through Python."""
    handle, name = tempfile.mkstemp(prefix="sharever-picture-", suffix="." + kind.decode())
    os.close(handle)
    try:
        writer = QImageWriter(name, kind)
        writer.setQuality(quality)
        done = writer.write(image)
        del writer
        return Path(name).read_bytes() if done else b""
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def _png_bytes_guess(image):
    """About how large a PNG of ``image`` gets: from five pieces of it, because a whole one of a game's screenshot takes
    seconds and is thrown away."""
    wide, high = min(SAMPLE, image.width()), min(SAMPLE, image.height())
    right, down = image.width() - wide, image.height() - high
    pieces = [image.copy(QRect(x, y, wide, high)) for x, y in (
        (right // 2, down // 2), (right // 4, down // 4), (right * 3 // 4, down // 4), (right // 4, down * 3 // 4),
        (right * 3 // 4, down * 3 // 4))]
    each = sum(len(written(piece, b"png", 80)) for piece in pieces) / (len(pieces) * wide * high)
    return each * image.width() * image.height()


def for_report(image, limit):
    """(the picture to show, the bytes to send) of a report's picture, the bytes at most ``limit``: a PNG while that
    stays small, else a JPEG (a photo, a game's screenshot), made smaller only when that isn't enough either.
    ValueError with words when it can't be."""
    if not isinstance(image, QImage) or image.isNull():
        raise ValueError(CANNOT_READ)
    image = within(plain(image), REPORT_SIDE)
    shown = within(image, SHOWN_SIDE)
    if _png_bytes_guess(image) < limit // 2:
        data = written(image, b"png", 80)
        if 0 < len(data) <= limit:
            return shown, data
    if image.hasAlphaChannel():
        image = plain(image, Qt.GlobalColor.black)
    while True:
        data = written(image, b"jpg", 90)
        if 0 < len(data) <= limit:
            return shown, data
        if not data or max(image.width(), image.height()) < 64:
            raise ValueError(CANNOT_READ)
        image = within(image, max(image.width(), image.height()) * 3 // 4)


def asked(work):
    """``work()``, whose only failure is a ValueError with words: a fault of Connect's own is logged, never blamed on
    Sharever or passed over in silence."""
    try:
        return work()
    except ValueError:
        raise
    except Exception as error:   # noqa: BLE001
        log.warning("A chosen picture couldn't be made ready (%s)", type(error).__name__, exc_info=True)
        raise ValueError(CANNOT_READ) from None
