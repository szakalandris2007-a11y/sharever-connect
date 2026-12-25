"""A list's own picture (0.5.6): what its owner chose, shown on its card in My lists, in Community and where a world is
made from it. Everybody else's list, and one without a picture, keeps Sharever's red one.

``prepare`` draws the chosen file anew: the middle square, 512 x 512, as a small JPEG that holds the picture and nothing
else (no place, camera or date from a phone's photo). The bytes come and go through sharever.app, six at a time, off the
UI thread; one that came is kept in the cache folder under its list and its SHA-256, so it is asked for once."""

import base64
import binascii
import hashlib
import logging
import os
import re
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QColorSpace, QImage, QImageReader, QImageWriter, QPainter, QPixmap

from .background import read_later
from .mods_api import PICTURE_BYTES, PICTURES_AT_ONCE, SHA, ModsApi, ModsError
from .painting import ends_painters

log = logging.getLogger("sharever.list_pictures")

SIDE = 512
QUALITIES = (88, 80, 70, 58, 45, 32, 20)
FILE_BYTES = 60 * 1024**2      # a bigger file isn't opened
MAX_PIXELS = 120_000_000       # nor one with more pixels (a phone's largest photo has 108 million)
KEPT = 120                     # pictures held in memory
CACHE_BYTES = 30 * 1024**2     # on disk, all of them together
AGAIN_MS = 60_000              # after a read that failed, those pictures are asked for again this much later
TYPES = "Pictures (*.jpg *.jpeg *.png *.webp *.bmp *.gif)"
CANNOT_READ = "Connect can’t open this picture. Choose a JPG or PNG."

# Each of Qt's picture classes is used once here, on import: PySide makes a class at its first use, and two threads
# making the same one at the same moment crash the program (mod_pictures.py).
_first = QImageReader(":/none")
_first.size(), _first.read(), _first.setAutoTransform(True), _first.setDecideFormatFromContent(True), _first.transformation()
_blank = QImage(1, 1, QImage.Format.Format_RGB32)
_blank.convertToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
QImageWriter(":/none", b"jpg").setQuality(80)


@ends_painters
def _first_painter():
    painter = QPainter(_blank)
    painter.end()


_first_painter()


# A picture of one's own ------------------------------------------------------------------------------------
def prepare(path):
    """Blocking (a worker thread): the JPEG for the picture in ``path``. ValueError with words for the player."""
    try:
        if os.path.getsize(path) > FILE_BYTES:
            raise ValueError("This file is too large. Choose a smaller picture.")
    except OSError:
        raise ValueError(CANNOT_READ) from None
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)      # a photo held upright stands upright
    reader.setAllocationLimit(512)
    size = reader.size()
    if not size.isValid() or size.isEmpty() or size.width() * size.height() > MAX_PIXELS:
        raise ValueError(CANNOT_READ)
    if min(size.width(), size.height()) > 2 * SIDE:   # decoded only as large as it takes
        reader.setScaledSize(size.scaled(QSize(2 * SIDE, 2 * SIDE), Qt.AspectRatioMode.KeepAspectRatioByExpanding))
    image = reader.read()
    del reader
    if image.isNull():
        raise ValueError(CANNOT_READ)
    return encode(square(image))


@ends_painters
def square(image):
    """The middle square of ``image``, 512 x 512, on a new picture: nothing but its colours comes along."""
    if image.colorSpace().isValid():
        image = image.convertToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
    side = min(image.width(), image.height())
    middle = image.copy(QRect((image.width() - side) // 2, (image.height() - side) // 2, side, side)).scaled(
        QSize(SIDE, SIDE), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    middle.setDevicePixelRatio(1.0)
    made = QImage(SIDE, SIDE, QImage.Format.Format_RGB32)
    made.fill(QColor("#1B181A"))       # behind a picture with see-through parts
    painter = QPainter(made)
    painter.drawImage(0, 0, middle)
    painter.end()
    return made


def encode(image):
    """``image`` as a JPEG the server takes, as good as fits. Through a file: a QBuffer here answers through Python."""
    handle, name = tempfile.mkstemp(prefix="sharever-picture-", suffix=".jpg")
    os.close(handle)
    try:
        for quality in QUALITIES:
            writer = QImageWriter(name, b"jpg")
            writer.setQuality(quality)
            written = writer.write(image)
            del writer
            data = Path(name).read_bytes() if written else b""
            if 100 <= len(data) <= PICTURE_BYTES:
                return data
        raise ValueError(CANNOT_READ)
    except OSError:
        raise ValueError(CANNOT_READ) from None
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def choose(parent):
    """The file the player picked, or ""."""
    from PySide6.QtWidgets import QFileDialog
    path, _filter = QFileDialog.getOpenFileName(parent, "Choose a picture", "", TYPES)
    return path


# Everybody's pictures --------------------------------------------------------------------------------------
def read_picture(entry):
    """(sha, bytes) of one answered picture whose bytes are what its SHA-256 says, else None."""
    sha, text = entry.get("sha"), entry.get("jpeg")
    if not isinstance(sha, str) or not SHA.fullmatch(sha) or not isinstance(text, str) or len(text) > PICTURE_BYTES * 2:
        return None
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    return (sha, data) if data.startswith(b"\xff\xd8\xff") and hashlib.sha256(data).hexdigest() == sha else None


def decoded(data):
    """A QImage of a 512 x 512 JPEG, else None."""
    from .mod_pictures import decode
    image = decode(data)
    return image if image is not None and (image.width(), image.height()) == (SIDE, SIDE) else None


class ListPictures(QObject):
    """The pictures of lists, for the pages. ``want(widget, api, item)`` gives the widget its picture at once when it
    is here, and otherwise once it came (``widget.set_picture(pixmap, fade)``)."""

    def __init__(self, folder=None):
        super().__init__()
        self.folder = Path(folder) if folder is not None else None
        self.kept = OrderedDict()      # sha -> QPixmap
        self.waiting = OrderedDict()   # (list id, sha, share code) -> [widgets]
        self.asked = {}                # those on their way
        self.failed = set()            # asked for again in a while
        self.trimmed = False
        self.lock = threading.Lock()
        self.api = None
        self.soon = QTimer(self)
        self.soon.setSingleShot(True)
        self.soon.setInterval(0)
        self.soon.timeout.connect(self.ask)
        self.again = QTimer(self)
        self.again.setSingleShot(True)
        self.again.setInterval(AGAIN_MS)
        self.again.timeout.connect(self.try_again)

    def want(self, widget, api, item, code=None):
        """``item``: anything with ``id`` and ``picture`` (its SHA-256 or None)."""
        sha = getattr(item, "picture", None)
        widget.wanted = sha
        if not sha:
            return False
        pixmap = self.kept.get(sha)
        if pixmap is not None:
            self.kept.move_to_end(sha)
            widget.set_picture(pixmap)
            return True
        if api is not None:
            self.api = api
        key = (item.id, sha, code)
        place = self.asked if key in self.asked else self.waiting
        place.setdefault(key, []).append(widget)
        if self.api is not None and key not in self.failed and not self.soon.isActive():
            self.soon.start()
        return False

    def put(self, sha, image):
        """One just made on this PC: shown at once."""
        self.keep(sha, QPixmap.fromImage(image))

    def ask(self):
        """The next pictures: at most six a call, those of a shared list by its own code."""
        if self.asked or self.api is None:
            return
        code, batch = None, {}
        for key in list(self.waiting):
            widgets = [widget for widget in self.waiting[key] if shiboken6.isValid(widget)]
            if not widgets:
                del self.waiting[key]      # its page is gone
            elif key in self.failed or len(batch) == PICTURES_AT_ONCE or (batch and key[2] != code):
                continue
            else:
                code = key[2]
                batch[key] = self.waiting.pop(key)
        if not batch:
            return
        self.asked = batch
        api, keys = self.api, tuple(batch)
        read_later(self, "list pictures", lambda: self.read(api, keys, code), self.came,
                   lambda _error: self.came({}))

    def came(self, found):
        batch, self.asked = self.asked, {}
        for key, widgets in batch.items():
            image = found.get(key)
            if image is None:
                self.waiting[key] = widgets
                self.failed.add(key)
                continue
            pixmap = QPixmap.fromImage(image)
            self.keep(key[1], pixmap)
            for widget in widgets:
                if shiboken6.isValid(widget) and widget.wanted == key[1]:   # its list may have another one by now
                    widget.set_picture(pixmap, True)
        if self.failed and not self.again.isActive():
            self.again.start()
        if self.waiting:
            self.soon.start()

    def try_again(self):
        self.failed.clear()
        self.ask()

    def keep(self, sha, pixmap):
        self.kept[sha] = pixmap
        self.kept.move_to_end(sha)
        while len(self.kept) > KEPT:
            self.kept.popitem(last=False)

    # Blocking ---------------------------------------------------------------------------------------------
    def read(self, api, keys, code):
        """{key: QImage} from the disk, the rest from sharever.app."""
        found, ask = {}, []
        for key in keys:
            image = decoded(self.on_disk(key[1]))
            if image is not None:
                found[key] = image
            else:
                ask.append(key)
        if ask:
            try:
                answered = api.list_pictures([key[0] for key in ask], code)
            except ModsError as error:
                log.info("List pictures couldn't be read: %s", error.code)
                answered = {}
            for key in ask:
                sha, data = answered.get(key[0]) or (None, b"")
                # One changed a moment ago answers its new picture: shown until the list itself is read again
                image = decoded(data)
                if image is not None:
                    found[key] = image
                    if sha == key[1]:
                        self.save(sha, data)
        return found

    def file(self, sha):
        return self.folder / f"{sha}.jpg" if self.folder is not None and SHA.fullmatch(sha) else None

    def on_disk(self, sha):
        path = self.file(sha)
        try:
            if path is None or path.stat().st_size > PICTURE_BYTES:
                return b""
            data = path.read_bytes()
        except OSError:
            return b""
        return data if hashlib.sha256(data).hexdigest() == sha else b""

    def kept_before(self, sha):
        """For Undo: the bytes of the picture a list had, None when it had none."""
        data = self.on_disk(sha) if sha else None
        if sha and not data:
            raise ValueError("The earlier picture isn’t on this PC any more. Choose it again.")
        return data

    def save(self, sha, data):
        path = self.file(sha)
        if path is None:
            return
        with self.lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if not self.trimmed:
                    self.trimmed = True
                    self.trim()
                handle, name = tempfile.mkstemp(dir=self.folder, suffix=".tmp")
                with os.fdopen(handle, "wb") as file:
                    file.write(data)
                os.replace(name, path)
            except OSError as error:
                log.info("A list's picture couldn't be kept: %s", type(error).__name__)

    def trim(self):
        """The oldest go first, once a run; what a stopped write left behind too."""
        total, files = 0, []
        for path in self.folder.iterdir():
            if path.suffix == ".tmp":
                path.unlink(missing_ok=True)
            elif re.fullmatch(r"[0-9a-f]{64}\.jpg", path.name):
                files.append((path.stat().st_mtime, path.stat().st_size, path))
        for _when, size, path in sorted(files, reverse=True):
            total += size
            if total > CACHE_BYTES:
                path.unlink(missing_ok=True)


_shared = None


def shared(root=None):
    """The app's one ListPictures, its cache under Connect's folder."""
    global _shared
    if _shared is None:
        if root is None:
            from .local import Paths
            root = Paths.for_user().root
        _shared = ListPictures(Path(root) / "cache" / "list-pictures")
    return _shared


def api_of(ctx):
    post = getattr(getattr(getattr(ctx, "social", None), "client", None), "mods_post", None)
    return ModsApi(post) if callable(post) else None


__all__ = ["ListPictures", "api_of", "choose", "prepare", "shared"]
