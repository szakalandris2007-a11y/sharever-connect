"""The maps' pictures (round 3, map art v2): Sharever's own ARK illustrations from the website.

Three kinds, each as @1x, @1.5x, @2x and @3x JPEGs in assets/maps:

* ``card``   400 x 223: the map's whole illustration scaled down (its own 3840 : 2143 shape, never cut). One
  per map: every world on a map shows the same picture, only its emblem differs. Worlds cards, map picker
  tiles, "Your world so far";
* ``banner`` 700 x 232: the world page's header, right and bottom aligned, as tall as the card, never cropped,
  faded in from the left (made once per size here, not per frame);
* ``game``   196 x 124: the Games page's ARK tile.

Pictures are decoded and scaled on a worker thread and kept per device size; a widget asks for one with
``request`` and repaints when ``ready`` fires. Nothing is decoded while painting, so scrolling, hovering and
switching pages never wait on a JPEG. Until a picture is ready its place shows the flat colour ``PLACEHOLDER``,
then the picture fades in (``FADE_MS``)."""

import json
import random
import weakref
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from .painting import ends_painters

ROOT = Path(__file__).resolve().parent / "assets" / "maps"
SCALES = (1, 1.5, 2, 3)
SIZES = {"card": (400, 223), "banner": (700, 232), "game": (196, 124), "scene": (480, 178)}
CARD_ASPECT = 2143 / 3840   # a card picture's height for its width: the illustration's own shape
FOLDERS = {"card": ("cards", "map-"), "banner": ("banners", "banner-"), "game": ("game", "game-")}
PLACEHOLDER = "#190A0B"
FADE_MS = 160
FADE_FROM, FADE_TO = 0.14, 0.52   # the banner's left fade, as shares of its width (smoothstep on alpha)
LOW_LEVELS = 4   # below this many alpha levels the fade's dither is made exactly, pixel by pixel (few pixels)

_maps = None


def maps():
    """maps.json: a map's name (the catalog's, "Genesis: Part 1") -> {"card": key, "banner": key};
    "default" for a map without art."""
    global _maps
    if _maps is None:
        try:
            _maps = json.loads((ROOT / "maps.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _maps = {}
    return _maps


def entry(map_name):
    table = maps()
    return table.get(map_name) or table.get("default") or {"card": "ark", "banner": "ark"}


def card_key(map_name):
    """The map's one card picture; an unknown map gets the default (map-ark)."""
    return entry(map_name).get("card") or "ark"


def card_height(width):
    """A card picture's height at ``width``: the whole picture, nothing cut."""
    return max(1, round(width * CARD_ASPECT))


def banner_key(map_name):
    return entry(map_name).get("banner") or "ark"


def scene(key, instead):
    """(kind, key) of the picture drawn for a place, or of the map card ``instead`` while there is none."""
    return ("scene", key) if path("scene", key, 1) is not None else ("card", instead)


def path(kind, key, need):
    """The file of ``kind``/``key`` at the smallest scale that covers ``need`` (device px / logical px), else
    the largest; None when there is none."""
    if kind == "scene":   # a page's own picture (assets/scenes): one file, drawn large
        file = ROOT.parent / "scenes" / f"{key}.jpg"
        return file if file.is_file() else None
    folder, prefix = FOLDERS[kind]
    found = [(scale, ROOT / folder / f"{prefix}{key}@{scale:g}x.jpg") for scale in SCALES]
    found = [(scale, file) for scale, file in found if file.is_file()]
    if not found:
        return None
    return next((file for scale, file in found if scale >= need - 1e-6), found[-1][1])


def smoothstep(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


@ends_painters
def fade_mask(width, height=64, seed=0):
    """A ``width`` wide strip of the fade's alpha (Alpha8), ``height`` rows of fresh ±1 dither.

    Painted at 16 bits and dithered by Qt (theme.dither), not pixel by pixel in Python: on the worker thread a
    Python loop over every pixel held the interpreter for about 20 ms and stalled the UI thread's frames (a
    page fade into Home missed its budget while a world banner was being made)."""
    from PySide6.QtCore import QRect
    from .theme import dither
    columns = [smoothstep(((x + 0.5) / width - FADE_FROM) / (FADE_TO - FADE_FROM)) for x in range(width)]
    stop = next((x for x in range(width) if columns[x] >= 1.0), width)
    clear = next((x for x in range(stop) if columns[x] > 0.0), stop)
    stop = max(1, stop)
    row = b"".join(round(value * 65535).to_bytes(2, "little") for value in columns[:stop])
    base = QImage(row, stop, 1, stop * 2, QImage.Format.Format_Grayscale16).copy()
    image = QImage(stop, height, QImage.Format.Format_RGBX64)
    painter = QPainter(image)
    painter.drawImage(QRect(0, 0, stop, height), base)
    dither(painter, image.rect())
    painter.end()
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    line = gray.bytesPerLine()
    data = bytearray(bytes(gray.constBits())[:line * height])
    # theme.dither is exact from about one level up; the fade's first few levels (a handful of columns) and
    # the clear part before it are set here, with the same ±1 triangular dither.
    low = next((x for x in range(clear, stop) if columns[x] * 255 >= LOW_LEVELS), stop)
    rng = random.Random(seed)
    for y in range(height):
        base = y * line
        data[base:base + clear] = bytes(clear)
        for x in range(clear, low):
            data[base + x] = max(0, min(255, int(columns[x] * 255 + rng.random() - rng.random() + 0.5)))
    return QImage(bytes(data), stop, height, line, QImage.Format.Format_Alpha8).copy()


@ends_painters
def faded(image):
    """The banner with its left fade on alpha (0 up to 14 % of the width, full from 52 %), with ±1 triangular
    dither on the 8-bit alpha so the fade shows no steps. Made once per size, on the worker thread."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    mask = fade_mask(image.width(), 64, image.width() * 7919 + image.height())
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    for y in range(0, image.height(), mask.height()):
        painter.drawImage(0, y, mask)
    painter.end()
    return image


def cover(image, width, height):
    """``image`` scaled to cover ``width`` x ``height``, centred and cut to it; never stretched."""
    if image.width() <= 0 or image.height() <= 0:
        return image
    scale = max(width / image.width(), height / image.height())
    scaled = image.scaled(max(1, round(image.width() * scale)), max(1, round(image.height() * scale)),
                          Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - width) // 2, (scaled.height() - height) // 2
    return scaled.copy(x, y, width, height)


def make(kind, key, width, height, ratio):
    """The picture of ``kind``/``key`` at ``width`` x ``height`` logical px on a ``ratio`` screen, or None.
    Safe off the UI thread (QImage only)."""
    device_w, device_h = max(1, round(width * ratio)), max(1, round(height * ratio))
    base_w, base_h = SIZES[kind]
    if kind == "banner":   # right and bottom aligned, as tall as the card: the size is the card's height
        need = device_h / base_h
        device_w = max(1, round(device_h * base_w / base_h))
    else:
        need = max(device_w / base_w, device_h / base_h)
    file = path(kind, key, need)
    if file is None:
        return None
    reader = QImageReader(str(file))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return None
    image.setDevicePixelRatio(1.0)
    if kind == "banner":
        if image.size() != QSize(device_w, device_h):
            image = image.scaled(device_w, device_h, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        image = faded(image)
    else:
        image = cover(image, device_w, device_h)
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    return image


class _Job(QRunnable):
    def __init__(self, store, request_key):
        super().__init__()
        self.store, self.request_key = store, request_key

    def run(self):
        try:
            image = make(*self.request_key)
        except Exception:   # noqa: BLE001 - a broken file is a missing picture, never a crash
            image = None
        try:
            self.store.done.emit(self.request_key, image)
        except RuntimeError:   # the store went away (Connect is closing): nobody waits for the picture
            pass


class Store(QObject):
    """Decoded pictures per (kind, key, width, height, ratio). ``ready`` fires on the UI thread once one is."""

    ready = Signal(tuple)
    done = Signal(tuple, object)   # from the worker

    def __init__(self, parent=None):
        super().__init__(parent)
        self.images = {}
        self.pending = set()
        self.missing = set()
        self.waiting = []      # asked for while a page fade ran: started once it ends (hold_during)
        self.fades = []        # the windows' page fades
        self.paused = 0        # > 0 while a page change takes its pictures, before its fade runs
        # Tiles' pictures by (kind, key), held weakly: a tile's picture is a plain object, so a connection to
        # ``ready`` kept every tile ever made alive and woke them all for each picture (21 Dec: 60-90 ms).
        self.watchers = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.done.connect(self._done, Qt.ConnectionType.QueuedConnection)

    def get(self, kind, key, width, height, ratio):
        """The picture if it is ready, else None (and it is on its way)."""
        request_key = (kind, key, int(width), int(height), round(float(ratio), 3))
        image = self.images.get(request_key)
        if image is None and request_key not in self.pending and request_key not in self.missing:
            self.pending.add(request_key)
            if self.fading():
                self.waiting.append(request_key)
            else:
                self.pool.start(_Job(self, request_key))
        return image

    def hold_during(self, fade):
        """Start no decoding while ``fade`` (a page fade with ``running`` and ``ended``) runs. A first visit to
        Worlds asked for twelve pictures in the fade's first frame, and their decoding took the frame from
        10 ms to 20-22 ms (16 Dec); now they start when the fade is over and fade in on the cards then."""
        self.fades.append(fade)
        fade.ended.connect(self.resume)

    def fading(self):
        from shiboken6 import isValid
        self.fades = [fade for fade in self.fades if isValid(fade)]
        return self.paused > 0 or any(fade.running for fade in self.fades)

    def pause(self):
        self.paused += 1

    def unpause(self):
        self.paused = max(0, self.paused - 1)
        self.resume()

    def resume(self):
        if self.fading():
            return
        waiting, self.waiting = self.waiting, []
        for request_key in waiting:
            self.pool.start(_Job(self, request_key))

    def wait(self, timeout_ms=5000):
        """Tests: until every picture asked for is made."""
        from PySide6.QtCore import QCoreApplication
        waiting, self.waiting = self.waiting, []
        for request_key in waiting:
            self.pool.start(_Job(self, request_key))
        self.pool.waitForDone(timeout_ms)
        QCoreApplication.sendPostedEvents()
        QCoreApplication.processEvents()

    def _done(self, request_key, image):
        self.pending.discard(request_key)
        if image is None:
            self.missing.add(request_key)
            return
        while len(self.images) >= 160:   # drop the oldest only: clearing all made every shown picture fade in again
            del self.images[next(iter(self.images))]
        self.images[request_key] = image
        self.ready.emit(request_key)
        for picture in list(self.watchers.get(request_key[:2], ())):
            picture.arrived(request_key)

    def watch(self, picture):
        """Tell ``picture`` (with ``kind``, ``key`` and ``arrived(request_key)``) when one of its pictures is
        made, for as long as something else keeps it."""
        self.watchers.setdefault((picture.kind, picture.key), weakref.WeakSet()).add(picture)


class Held:
    """The picture a widget shows, kept with the widget. The store drops its oldest pictures (every width a window is
    dragged through makes new ones), also one that is on screen: its next repaint was an empty band, then a fade."""

    def __init__(self):
        self.request_key = self.image = None

    def get(self, kind, key, width, height, ratio):
        """Store.get, asked only while this very picture isn't held yet."""
        request_key = (kind, key, int(width), int(height), round(float(ratio), 3))
        if request_key != self.request_key:
            image = store().get(*request_key)
            if image is None:
                return None
            self.request_key, self.image = request_key, image
        return self.image


_store = None


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


def bottom_shade(painter, rect, start=0.45, colour=QColor(23, 20, 21, 153)):
    """The cards' gradient over a picture: clear down to ``start`` of its height, rgba(23,20,21,.6) at the foot."""
    from PySide6.QtGui import QLinearGradient
    shade = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
    clear = QColor(colour)
    clear.setAlpha(0)
    shade.setColorAt(0, clear)
    shade.setColorAt(start, clear)
    shade.setColorAt(1, colour)
    painter.fillRect(rect, shade)


def placeholder(painter, rect):
    painter.fillRect(rect, QColor(PLACEHOLDER))


def readable():
    """True when this Qt can read the map pictures (the packaged build needs its JPEG plugin)."""
    return b"jpeg" in [bytes(item) for item in QImageReader.supportedImageFormats()]
