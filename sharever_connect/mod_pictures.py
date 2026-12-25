"""Workshop preview pictures for the Mods page (21 Dec, the owner: each mod's own picture from Steam).

A picture is fetched once from Steam's image host (https only, at most 1 MiB, already scaled down by Steam),
kept on disk in the cache folder (at most CACHE_BYTES; the least recently used go first) and decoded and scaled
off the UI thread into a QImage. The UI thread only turns a finished image into a pixmap, once per mod and size,
so painting never fetches or decodes anything. Until a picture is there, a card shows a placeholder of the same
size; without one, the mod's category icon.

Faster (22 Dec, "the pictures load slowly"): each picture is its own read, so the first shows without waiting for
the rest, and at most DOWNLOADS (6) download at once, whoever asks. A page that arrives has its pictures fetched
and decoded ahead on one thread (``prefetch``), so a card made or scrolled to later shows its picture at once; a
card asking for one being fetched ahead waits for that download instead of starting a second. Steam's own small
size (imw/imh, workshop_search.fetch_image) keeps each download small. The decoded pixmaps stay in memory (KEPT,
least recently used first out), so a repeat needs neither disk nor network.

A mod known only by its id (a list's row, a Builder pick) gets its picture with ``want_ids``: its preview address
is read with sharever.app's mods/lookup off the UI thread first (remembered for the run, and learnt from every
search result too). Before sharever.app's Workshop routes are live nothing is asked and the icon stays."""

import hashlib
import logging
import os
import tempfile
import threading
import time
import zlib
from collections import OrderedDict
from pathlib import Path

import shiboken6
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap

from . import workshop_search as ws
from .mods_api import WORKSHOP_ID

log = logging.getLogger("sharever.mod_pictures")

CACHE_BYTES = 40 * 1024**2     # on disk, all pictures together
KEPT = 400                     # pixmaps held in memory (mod and size)
KEPT_BYTES = 96 * 1024**2      # and never more than this, all of them together (Browse's pictures are large)
VIEWER_KEPT = 3                # of the viewer's large pictures (up to 1920x1080), the last few only
VIEWER_BYTES = 40 * 1024**2    # and never more than this decoded, all of them together
MAX_SIDE = 4096                # a picture claiming more is not decoded
MAX_PIXELS = 16_000_000        # nor one whose area is bigger (about 64 MB decoded)
DECODE_MB = 64                 # Qt refuses to allocate more than this for one picture
DOWNLOADS = 6                  # pictures downloading at once, whatever asks (22 Dec: one at a time was slow)
PREFETCHED = 120               # decoded pictures held ahead of their cards (the rest of a page, the next one)
AHEAD_SLOTS = 2                # of the DOWNLOADS, at most this many fetch ahead: cards on screen come first
MISSING_S = 300                # a mod without a picture is asked again after this long (Steam may get one)
BATCH = 50                     # mods one mods/lookup takes
LOOKED_UP = 200                # and the most one screen looks up: as many as a world takes
LAST_ANSWER_S = 60             # a lookup waits this long for the answer of the one before it
AHEAD_YIELD_S = 2.0            # fetching ahead waits up to this long while cards on screen wait for theirs
_decoding = threading.BoundedSemaphore(2)   # at most two pictures decode at once, whatever asks
_downloading = threading.BoundedSemaphore(DOWNLOADS)
_ahead_slots = threading.BoundedSemaphore(AHEAD_SLOTS)
NOT_NOW = object()   # image(): Steam couldn't be reached (a network error): not "no picture", asked again later


# PySide makes each of its classes at its first use, and two threads making the same one at the same moment crash the
# whole program (seen 25 Dec 2026 with several pictures decoding at once): each is used once here, on import.
_first = QImageReader(":/none")
_first.size(), _first.read(), _first.setAllocationLimit(DECODE_MB), _first.setDecideFormatFromContent(True)
QImage(1, 1, QImage.Format.Format_RGB32).scaled(QSize(1, 1), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).copy(
    QRect(0, 0, 1, 1)).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def decode(data, box=None):
    """A QImage of picture bytes, or None. The size the picture claims is read before anything is decoded, so a
    small file that unpacks into hundreds of megabytes is never unpacked (22 Dec review). With ``box`` (width,
    height) a bigger picture is decoded only as big as it takes to fill that box (a strip's thumbnail)."""
    if not data:
        return None
    # Read from a file, never from a QBuffer: Qt holds one lock for all its picture formats while it asks the source
    # for bytes, and a QBuffer made here answers through Python. With another thread waiting for that lock while it held
    # Python's own, both waited for ever and the whole window froze (25 Dec 2026).
    handle, name = tempfile.mkstemp(prefix="sharever-picture-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        return _decode_file(name, box)
    except OSError as error:
        log.info("A picture couldn't be read: %s", type(error).__name__)
        return None
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def _decode_file(name, box):
    reader = QImageReader(name)
    reader.setDecideFormatFromContent(True)
    reader.setAllocationLimit(DECODE_MB)
    size = reader.size()
    if (not size.isValid() or size.width() <= 0 or size.height() <= 0 or size.width() > MAX_SIDE
            or size.height() > MAX_SIDE or size.width() * size.height() > MAX_PIXELS):
        return None
    if box is not None and box[0] > 0 and box[1] > 0 and (size.width() > box[0] and size.height() > box[1]):
        reader.setScaledSize(size.scaled(QSize(*box), Qt.AspectRatioMode.KeepAspectRatioByExpanding))
    with _decoding:
        image = reader.read()
    del reader   # lets go of the file: Windows deletes none that is open
    if image.isNull() or image.width() > MAX_SIDE or image.height() > MAX_SIDE:
        return None
    return image


MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")
# Category icons (assets/icons) for the server's tags, in its order; a mod without a known tag gets the puzzle.
CATEGORY_ICONS = {"qol": "wrench", "pve": "shield", "pvp": "bolt", "hardcore": "crown", "relaxed": "leaf",
                  "building": "home", "creatures": "paw", "maps": "compass", "overhaul": "layers",
                  "visuals": "image", "performance": "activity", "economy": "star"}


def category_icon(tags=()):
    """The icon for a mod's first known tag, else "Puzzle"."""
    for tag in tags or ():
        if tag in CATEGORY_ICONS:
            return CATEGORY_ICONS[tag]
    return "Puzzle"


def looks_like_picture(data):
    return isinstance(data, (bytes, bytearray)) and any(bytes(data[:8]).startswith(magic) for magic in MAGIC) \
        or isinstance(data, (bytes, bytearray)) and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def file_name(mod_id, url):
    """The cache file for a mod's picture: its id and a digest of the address (a new picture is a new file)."""
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return f"{mod_id}-{digest}.img"


def cover(image, side):
    """``image`` scaled to fill a ``side`` x ``side`` square, the middle kept (no letterbox bars)."""
    if image.isNull() or side <= 0:
        return QImage()
    scaled = image.scaled(QSize(side, side), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - side) // 2, (scaled.height() - side) // 2
    return scaled.copy(QRect(x, y, side, side)).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def cover_box(image, width, height):
    """``image`` scaled to fill ``width`` x ``height``, the middle kept (a strip's 16:9 frame)."""
    if image.isNull() or width <= 0 or height <= 0:
        return QImage()
    scaled = image.scaled(QSize(width, height), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - width) // 2, (scaled.height() - height) // 2
    return scaled.copy(QRect(x, y, width, height)).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def contain(image, width, height, grow=False):
    """``image`` whole inside ``width`` x ``height``, its shape kept; a smaller one is never blown up, unless
    ``grow`` (the viewer's frame: every picture as large as its frame lets it be)."""
    if image.isNull() or width <= 0 or height <= 0:
        return QImage()
    if grow:
        # A shape within a pixel or two of the box (16:9 in a 16:9 frame, rounded) is the box exactly: the
        # picture is then as big as its frame to the pixel, and nothing changes size when it arrives.
        size = image.size().scaled(QSize(width, height), Qt.AspectRatioMode.KeepAspectRatio)
        if width - size.width() <= GROW_SNAP and height - size.height() <= GROW_SNAP:
            size = QSize(width, height)
        if size != image.size() and size.width() > 0 and size.height() > 0:
            image = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
    elif image.width() > width or image.height() > height:
        image = image.scaled(QSize(width, height), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


GROW_SNAP = 2                             # pixels a grown picture may be stretched to meet its frame
THUMB_BOX = (320, 180)                    # what Steam is asked for a strip's thumbnail
FULL_BOXES = ((1920, 1080), (960, 540))   # and for the viewer: the smaller one when the big one is over the limit


def parallel(work, values):
    """``work(value)`` for each value, DOWNLOADS at a time on short threads, the answers in order."""
    values = list(values)
    if len(values) <= 1:
        return [work(value) for value in values]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(DOWNLOADS, len(values)), thread_name_prefix="mod-picture") as pool:
        return list(pool.map(work, values))


class _Turn:
    """One lookup's place in want_ids' row of them: ``over`` once it is answered, ``stop`` when it had no address."""

    def __init__(self):
        self.over, self.stop = threading.Event(), False


class Pictures:
    """The disk cache and the in-memory pixmaps. ``fetch(url)`` returns bytes or None (workshop_search's by
    default); ``read_later`` runs work off the UI thread (background.read_later by default)."""

    def __init__(self, folder, fetch=None, read_later=None, limit=CACHE_BYTES):
        self.folder = Path(folder)
        self.fetch = fetch   # None: workshop_search.fetch_image, looked up at each fetch
        if read_later is None:
            from .background import read_later
        self.read_later = read_later
        self.limit = limit
        self.pixmaps = OrderedDict()      # (mod id, pixels) -> QPixmap
        self.pixmap_bytes = 0
        self.viewer = OrderedDict()       # preview_key(fit) -> the viewer's large QPixmap (VIEWER_KEPT)
        self.urls = {}                    # mod id -> preview address, from searches and lookups this run
        self.pending = set()              # (mod id, pixels) asked by id and not answered yet
        self.missing = {}                 # mod id -> time.monotonic() it was found to have no picture
        self.lock = threading.Lock()      # the disk, between reads on two threads
        self.url_lock = threading.Lock()  # the addresses only: never held while the disk is read
        self.asked = 0
        self.images = OrderedDict()       # (mod id, pixels) -> QImage decoded ahead of its card (prefetch)
        self.ahead = set()                # (mod id, pixels) being fetched ahead right now
        self.ahead_done = threading.Condition(self.url_lock)
        self.inflight = set()             # (id(owner), mod id, pixels) asked and not answered yet
        # Fetching ahead: one worker at a time, working down ``ahead_queue``; a new page replaces the queue.
        self.ahead_queue = []             # [(mod id, url, pixels)] still to fetch ahead
        self.ahead_generation = 0
        self.ahead_worker = False         # the worker thread runs

    def is_missing(self, mod_id):
        """True while ``mod_id`` is known to have no picture (for MISSING_S after it was found so)."""
        found = self.missing.get(mod_id)
        if found is None:
            return False
        if time.monotonic() - found < MISSING_S:
            return True
        self.missing.pop(mod_id, None)
        return False

    # The UI thread ----------------------------------------------------------------------------------
    def learn(self, addresses):
        """{mod id: preview address} Connect read for something else (Steam's details of a world's mods): no
        lookup asks for these any more. An address a search or a lookup gave stays."""
        for mod_id, url in addresses.items():
            if not ws.image_url(url):
                continue
            with self.url_lock:
                if mod_id in self.urls:
                    continue
                self.urls[mod_id] = url
            self.missing.pop(mod_id, None)   # "no picture" was only "no address" then

    def cached(self, mod_id, side, ratio=1.0):
        """The pixmap for a mod at ``side`` logical pixels, if it is ready (no disk, no network), else None. A
        picture decoded ahead (``prefetch``) becomes its pixmap here, once."""
        key = (mod_id, round(side * ratio))
        pixmap = self.pixmaps.get(key)
        if pixmap is not None:
            self.pixmaps.move_to_end(key)
            return pixmap
        with self.url_lock:
            image = self.images.pop(key, None) if self.images else None
        if image is None or image.isNull():
            return None
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        self.keep(key, pixmap)
        return pixmap

    def want(self, owner, items, side, ratio, done):
        """Ask for pictures: ``items`` is [(mod id, preview url)]. ``done(mod_id, pixmap)`` runs on the UI thread
        for each one as it arrives (each is its own read, DOWNLOADS of them downloading at once); a mod with no
        picture never calls it (its card keeps the category icon). One decoded ahead is handed over at once."""
        pixels = round(side * ratio)
        with self.url_lock:
            self.urls.update((mod_id, url) for mod_id, url in items if url)
        wanted = [(mod_id, url) for mod_id, url in dict(items).items()
                  if url and not self.is_missing(mod_id) and (mod_id, pixels) not in self.pixmaps]
        if not wanted:
            return False
        asked = False
        arrived = self._arrived(ratio, pixels, done)
        for mod_id, url in wanted:
            held = self.cached(mod_id, side, ratio)
            if held is not None:
                done(mod_id, held)
                asked = True
                continue
            slot = (id(owner), mod_id, pixels)
            with self.url_lock:
                if slot in self.inflight:
                    continue
                self.inflight.add(slot)
            self.asked += 1

            def work(mod_id=mod_id, url=url, slot=slot):
                try:
                    with self.url_lock:   # being fetched ahead right now: that one answer, not a second download
                        if (mod_id, pixels) in self.ahead:
                            self.ahead_done.wait_for(lambda: (mod_id, pixels) not in self.ahead, ws.WHOLE_S)
                        image = self.images.pop((mod_id, pixels), None)
                    return {mod_id: image if image is not None else self.image(mod_id, url, pixels)}
                finally:
                    with self.url_lock:
                        self.inflight.discard(slot)
                        self.ahead_done.notify_all()   # fetching ahead may go on

            self.read_later(owner, f"mod picture {mod_id} {pixels}", work, arrived)
            asked = True
        return asked

    def prefetch(self, items, side, ratio):
        """Fetch and decode ``items`` ([(mod id, preview url)]) ahead of their cards, so a card made or scrolled
        to later shows its picture at once (``cached``). Nothing is called back. One worker does it, one picture
        at a time and at most AHEAD_SLOTS of the DOWNLOADS, waiting while cards on screen wait for theirs; a new
        page's prefetch replaces what the last one hadn't fetched yet (a thread a page, never stopped, kept
        downloading pages nobody looked at any more)."""
        pixels = round(side * ratio)
        with self.url_lock:
            self.urls.update((mod_id, url) for mod_id, url in items if url)
        todo = [(mod_id, url, pixels) for mod_id, url in dict(items).items()
                if url and not self.is_missing(mod_id) and (mod_id, pixels) not in self.pixmaps]
        if not todo:
            return False
        with self.url_lock:
            self.ahead_generation += 1
            self.ahead_queue = todo
            start, self.ahead_worker = not self.ahead_worker, True
            self.ahead_done.notify_all()
        if start:
            threading.Thread(target=self._fetch_ahead, name="mod-pictures-ahead", daemon=True).start()
        return True

    def _fetch_ahead(self):
        while True:
            with self.url_lock:
                if not self.ahead_queue:
                    self.ahead_worker = False
                    return
                # cards on screen first: wait (a while) until none waits for its picture
                self.ahead_done.wait_for(lambda: not self.inflight and not self.pending, AHEAD_YIELD_S)
                if not self.ahead_queue:
                    self.ahead_worker = False
                    return
                mod_id, url, pixels = self.ahead_queue.pop(0)
                key = (mod_id, pixels)
                # a card asked for it meanwhile, or it is here already: skipped
                if (key in self.pixmaps or key in self.images or key in self.ahead
                        or any(slot[1:] == key for slot in self.inflight)):
                    continue
                self.ahead.add(key)
            try:
                with _ahead_slots:
                    image = self.image(mod_id, url, pixels)
            except Exception:   # noqa: BLE001 - a picture never breaks the page
                image = None
            with self.url_lock:
                self.ahead.discard(key)
                if image is not None and image is not NOT_NOW and not image.isNull():
                    self.images[key] = image
                    while len(self.images) > PREFETCHED:
                        self.images.popitem(last=False)
                self.ahead_done.notify_all()

    def want_ids(self, owner, ids, side, ratio, done, previews=None):
        """Like ``want`` for mods known only by their Workshop ids. ``previews(ids) -> {id: preview address}``
        runs off the UI thread (the app's Workshop provider by default: sharever.app's mods/lookup once live,
        nothing before). A mod without a picture keeps its icon and isn't asked for again this run. The mods whose
        address isn't known are looked up BATCH at a time, LOOKED_UP at most, each batch only after the last one's
        answer; one without any address (an error, or no keyed route) ends it, and the rest is asked next time."""
        pixels = round(side * ratio)
        with self.url_lock:
            busy, addressed = set(self.pending), set(self.urls)
        wanted = [mod_id for mod_id in dict.fromkeys(str(mod_id) for mod_id in ids)
                  if WORKSHOP_ID.fullmatch(mod_id) and not self.is_missing(mod_id)
                  and (mod_id, pixels) not in self.pixmaps and (mod_id, pixels) not in busy]
        if not wanted:
            return False
        ask = previews or (lambda numbers: ws.provider().previews(numbers))
        if len(wanted) <= BATCH:
            parts = [wanted]
        else:
            known = [mod_id for mod_id in wanted if mod_id in addressed]
            unknown = [mod_id for mod_id in wanted if mod_id not in addressed][:LOOKED_UP]
            parts = [group[at:at + BATCH] for group in (known, unknown) for at in range(0, len(group), BATCH)]
        with self.url_lock:   # all of them now: a look meanwhile doesn't start a second round
            self.pending.update((mod_id, pixels) for part in parts for mod_id in part)
        before = None
        for part in parts:
            before = self._read_part(owner, part, pixels, ask, before, self._arrived(ratio, pixels, done))
        return True

    def _read_part(self, owner, part, pixels, ask, before, arrived):
        """One read of want_ids: ``part``'s addresses, once ``before`` (the last part's lookup) has its answer, and
        then its pictures. Returns this part's own turn."""
        turn = _Turn()
        self.asked += 1

        def work():
            try:
                return pictures()
            finally:   # answered here, even when the asking screen has closed meanwhile
                turn.over.set()
                with self.url_lock:
                    self.pending.difference_update((mod_id, pixels) for mod_id in part)
                    self.ahead_done.notify_all()   # fetching ahead may go on

        def pictures():
            with self.url_lock:
                known = {mod_id: self.urls[mod_id] for mod_id in part if mod_id in self.urls}
            unknown = [mod_id for mod_id in part if mod_id not in known]
            if unknown and before is not None and (not before.over.wait(LAST_ANSWER_S) or before.stop
                                                   or not shiboken6.isValid(owner)):   # its screen has closed
                turn.stop = True
            if unknown and not turn.stop:
                try:
                    found = ask(unknown) or {}
                except Exception:   # noqa: BLE001 - a picture never breaks the page
                    found = {}
                found = {mod_id: url for mod_id, url in found.items() if mod_id in unknown and url}
                turn.stop = not found
                with self.url_lock:
                    self.urls.update(found)
                known.update(found)
                nothing = None
            else:
                nothing = NOT_NOW   # not asked: that isn't "no picture"
            turn.over.set()   # the next lookup needn't wait for these pictures
            return dict(zip(part, parallel(lambda mod_id: self.image(mod_id, known[mod_id], pixels)
                                           if mod_id in known else nothing, part)))

        self.read_later(owner, f"mod pictures {self.asked}", work, arrived)
        return turn

    def _arrived(self, ratio, pixels, done):
        def arrived(images):
            for mod_id, image in images.items():
                if image is NOT_NOW:   # Steam couldn't be reached: asked again next time
                    continue
                if image is None or image.isNull():
                    self.missing[mod_id] = time.monotonic()   # no picture: not asked again for MISSING_S
                    continue
                pixmap = QPixmap.fromImage(image)
                pixmap.setDevicePixelRatio(ratio)
                self.keep((mod_id, pixels), pixmap)
                done(mod_id, pixmap)
        return arrived

    # A mod's extra pictures (mods/lookup "previews"): the Details strip and its viewer -------------------------
    @staticmethod
    def preview_key(mod_id, url, width, height, fit, grow=False):
        return str(mod_id), ("preview", url, int(width), int(height), bool(fit)) + (("grow",) if fit and grow
                                                                                    else ())

    def preview_cached(self, mod_id, url, width, height, ratio=1.0, fit=False, grow=False):
        """An extra picture's pixmap at ``width`` x ``height`` logical pixels if it is in memory, else None."""
        key = self.preview_key(mod_id, url, round(width * ratio), round(height * ratio), fit, grow)
        held = self.viewer if fit else self.pixmaps
        pixmap = held.get(key)
        if pixmap is not None:
            held.move_to_end(key)
        return pixmap

    def want_preview(self, owner, mod_id, url, width, height, ratio, done, fit=False, grow=False):
        """Ask for one extra picture. ``done(pixmap)`` runs on the UI thread: the picture cut to fill ``width`` x
        ``height`` (a thumbnail, decoded no bigger than that), or with ``fit`` the whole picture inside that box
        (the viewer; with ``grow`` a smaller one is scaled up to it, so it fills the viewer's frame); None when
        there is none or it couldn't be fetched. The download, the disk cache and the decoding are the logos'
        own, off the UI thread."""
        wide, high = round(width * ratio), round(height * ratio)
        key = self.preview_key(mod_id, url, wide, high, fit, grow)
        held = self.preview_cached(mod_id, url, width, height, ratio, fit, grow)
        if held is not None:
            done(held)
            return False
        slot = (id(owner),) + key
        with self.url_lock:
            if slot in self.inflight:
                return False
            self.inflight.add(slot)
        self.asked += 1

        def work():
            try:
                return self.preview_image(mod_id, url, wide, high, fit, grow)
            except Exception:   # noqa: BLE001 - its asker always hears back, or the viewer would wait for ever
                return NOT_NOW
            finally:
                with self.url_lock:
                    self.inflight.discard(slot)
                    self.ahead_done.notify_all()   # fetching ahead may go on

        def arrived(image):
            if image is None or image is NOT_NOW or image.isNull():
                done(None)
                return
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(ratio)
            if fit:
                self.keep_viewer(key, pixmap)
            else:
                self.keep(key, pixmap)
            done(pixmap)

        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
        self.read_later(owner, f"mod preview {mod_id} {digest} {wide}x{high} {int(fit) + int(bool(fit and grow))}",
                        work, arrived)
        return True

    def preview_image(self, mod_id, url, width, height, fit=False, grow=False):
        """Off the UI thread: an extra picture as a QImage, from disk or Steam (the logos' byte and size limits);
        None when there is none, NOT_NOW when Steam couldn't be reached."""
        url = ws.image_url(url)
        if not url or len(url) > ws.PREVIEW_URL_MAX or not WORKSHOP_ID.fullmatch(str(mod_id)):
            return None
        for box in FULL_BOXES if fit else (THUMB_BOX,):
            path = self.folder / file_name(mod_id, f"{url}#{box[0]}x{box[1]}")
            data = self.read(path)
            fresh = data is None
            if fresh:
                try:
                    with _downloading:   # DOWNLOADS at once, whoever asks
                        data = self.fetch(url) if self.fetch is not None else ws.fetch_image(url, strict=True,
                                                                                             box=box)
                except ws.NoPicture:
                    return None
                except Exception:   # noqa: BLE001 - a picture never breaks the sheet; maybe too big: a smaller one
                    data = NOT_NOW
                if data is NOT_NOW:
                    continue
                if not looks_like_picture(data):
                    return None
            image = decode(data, None if fit else (width, height))
            if image is None:
                return None
            if fresh:
                self.write(path, data)   # only a picture that decoded is kept
            return contain(image, width, height, grow) if fit else cover_box(image, width, height)
        return NOT_NOW

    def keep(self, key, pixmap):
        old = self.pixmaps.get(key)
        if old is not None:
            self.pixmap_bytes -= old.width() * old.height() * 4
        self.pixmaps[key] = pixmap
        self.pixmaps.move_to_end(key)
        self.pixmap_bytes += pixmap.width() * pixmap.height() * 4
        while len(self.pixmaps) > 1 and (len(self.pixmaps) > KEPT or self.pixmap_bytes > KEPT_BYTES):
            _key, gone = self.pixmaps.popitem(last=False)
            self.pixmap_bytes -= gone.width() * gone.height() * 4

    def keep_viewer(self, key, pixmap):
        """A large picture of the viewer. Never among the logos (KEPT counts pictures, and one of these is as
        big as hundreds of logos; its key holds the box, so each window size would add a copy): only the last
        VIEWER_KEPT, and at most VIEWER_BYTES together. The newest always stays; the rest is on disk."""
        self.viewer[key] = pixmap
        self.viewer.move_to_end(key)
        while len(self.viewer) > 1 and (len(self.viewer) > VIEWER_KEPT or self.viewer_bytes() > VIEWER_BYTES):
            self.viewer.popitem(last=False)

    def viewer_bytes(self):
        return sum(pixmap.width() * pixmap.height() * 4 for pixmap in self.viewer.values())

    # Off the UI thread -------------------------------------------------------------------------------
    def image(self, mod_id, url, pixels):
        """A mod's picture as a square QImage of ``pixels``, from disk or Steam; None when there is none (404, or an
        answer that isn't a picture), NOT_NOW when Steam couldn't be reached."""
        url = ws.image_url(url)
        if not url or not WORKSHOP_ID.fullmatch(str(mod_id)):
            return None
        path = self.folder / file_name(mod_id, url)
        data = self.read(path)
        if data is None:
            try:
                with _downloading:   # DOWNLOADS at once, whoever asks
                    data = self.fetch(url) if self.fetch is not None else ws.fetch_image(url, strict=True)
            except ws.NoPicture:
                data = None
            except Exception:   # noqa: BLE001 - a picture never breaks the page; a network error isn't "none"
                return NOT_NOW
            if not looks_like_picture(data):
                return None
            image = decode(data)
            if image is None:
                return None
            self.write(path, data)   # only a picture that decoded is kept
            return cover(image, pixels)
        image = decode(data)
        if image is None:
            return None
        return cover(image, pixels)

    def read(self, path):
        with self.lock:
            try:
                data = path.read_bytes()
                os.utime(path)   # recently used: kept when the cache is trimmed
            except OSError:
                return None
        return data if looks_like_picture(data) else None

    def write(self, path, data):
        with self.lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                part = path.with_suffix(f".part{zlib.crc32(path.name.encode()) & 0xFFFF}")
                part.write_bytes(data)
                os.replace(part, path)
            except OSError as error:
                log.info("A mod picture couldn't be kept: %s", type(error).__name__)
                return
            self.trim()

    def trim(self):
        """Keep the folder under ``limit``: the least recently used pictures go first."""
        try:
            entries = list(self.folder.iterdir())
            files = [(entry.stat().st_mtime, entry.stat().st_size, entry) for entry in entries
                     if entry.is_file() and entry.suffix == ".img"]
        except OSError:
            return
        for entry in entries:   # a write cut off by a crash leaves its .part file: never kept for ever
            if entry.suffix.startswith(".part") and entry.is_file():
                try:
                    if entry.stat().st_mtime < time.time() - 3600:
                        entry.unlink()
                except OSError:
                    pass
        total = sum(size for _, size, _ in files)
        for _, size, entry in sorted(files, key=lambda item: item[0]):
            if total <= self.limit:
                break
            try:
                entry.unlink()
                total -= size
            except OSError:
                pass


_shared = None


def shared(root=None):
    """The app's one Pictures, its cache under Connect's folder (``root``, Paths().root by default)."""
    global _shared
    if _shared is None:
        if root is None:
            from .local import Paths
            root = Paths.for_user().root
        _shared = Pictures(Path(root) / "cache" / "mod-pictures")
    return _shared
