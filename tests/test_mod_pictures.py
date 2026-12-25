"""Workshop preview pictures: fetched once, kept on disk within a limit, decoded off the UI thread, scaled."""

import os
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from sharever_connect import mod_pictures as mp

URL = "https://images.steamusercontent.com/ugc/1/ABC/"
APP = QApplication.instance() or QApplication([])


def png(width=320, height=180, colour="#c0203a"):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(colour))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


class Later:
    """read_later on a real thread, done back on the caller (the UI thread) once the test drains it."""

    def __init__(self):
        self.done, self.threads = [], []

    def __call__(self, owner, key, work, done):
        def run():
            self.threads.append(threading.current_thread() is not threading.main_thread())
            self.done.append((done, work()))
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(5)

    def drain(self):
        while self.done:
            done, result = self.done.pop(0)
            done(result)


class PicturesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.fetched = []
        self.answer = png()
        self.later = Later()
        self.pictures = mp.Pictures(self.folder, fetch=self.fetch, read_later=self.later)

    def fetch(self, url):
        self.fetched.append((url, threading.current_thread() is threading.main_thread()))
        return self.answer

    def ask(self, items, side=56, ratio=1.5):
        got = {}
        self.pictures.want(object(), items, side, ratio, lambda mod_id, pixmap: got.__setitem__(mod_id, pixmap))
        self.later.drain()
        return got

    def test_a_picture_is_fetched_once_off_the_ui_thread_and_scaled_to_a_square(self):
        got = self.ask([("731604991", URL)])
        pixmap = got["731604991"]
        self.assertEqual((pixmap.width(), pixmap.height()), (84, 84))   # 56 logical px at 150 %
        self.assertEqual(pixmap.devicePixelRatio(), 1.5)
        self.assertEqual(self.fetched, [(URL, False)])                  # never on the UI thread
        self.assertTrue(all(self.later.threads))
        self.assertIs(self.pictures.cached("731604991", 56, 1.5), pixmap)
        self.assertEqual(len(list(self.folder.glob("*.img"))), 1)
        # The next run reads it from disk, no network.
        again = mp.Pictures(self.folder, fetch=self.fetch, read_later=self.later)
        self.pictures = again
        self.assertIn("731604991", self.ask([("731604991", URL)]))
        self.assertEqual(len(self.fetched), 1)

    def test_nothing_is_asked_again_once_held(self):
        self.ask([("731604991", URL)])
        self.assertFalse(self.pictures.want(object(), [("731604991", URL)], 56, 1.5, lambda *_: None))

    def test_a_reply_that_is_not_a_picture_is_neither_kept_nor_shown(self):
        self.answer = b"<html>not a picture</html>"
        self.assertEqual(self.ask([("731604991", URL)]), {})
        self.assertEqual(list(self.folder.iterdir()) if self.folder.exists() else [], [])
        self.assertIn("731604991", self.pictures.missing)   # not asked again this run
        self.assertFalse(self.pictures.want(object(), [("731604991", URL)], 56, 1.5, lambda *_: None))

    def test_a_small_file_claiming_a_huge_picture_is_never_decoded_or_kept(self):
        import struct, zlib as z
        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", z.crc32(kind + body))
        self.answer = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 20000, 8, 6, 0, 0, 0))
                       + chunk(b"IDAT", z.compress(b"\0" * 4096)) + chunk(b"IEND", b""))
        with mock.patch.object(mp.QImageReader, "read", side_effect=AssertionError("decoded")):
            self.assertEqual(self.ask([("731604991", URL)]), {})
        self.assertEqual(list(self.folder.glob("*.img")), [], "a picture that didn't decode is not cached")

    def test_a_cut_off_picture_is_not_kept(self):
        self.answer = png()[:200]
        self.assertEqual(self.ask([("731604991", URL)]), {})
        self.assertEqual(list(self.folder.glob("*.img")), [])

    def test_a_part_file_left_by_a_crash_goes_when_the_cache_is_trimmed(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        old, fresh = self.folder / "a.part123", self.folder / "b.part456"
        old.write_bytes(b"x")
        fresh.write_bytes(b"y")
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        self.pictures.trim()
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists(), "one being written right now stays")

    def test_a_download_that_trickles_in_stops_at_its_deadline(self):
        from sharever_connect import workshop_search as ws
        class Trickle:
            def __enter__(self): return self
            def __exit__(self, *exc): return False
            def read(self, n):
                time.sleep(0.03)
                return b"x" * n
        reads = []
        class Counted(Trickle):
            def read(self, n):
                reads.append(n)
                return super().read(n)
        with mock.patch.object(ws, "WHOLE_S", 0.05):
            self.assertIsNone(ws.fetch_image(URL, opener=lambda request, timeout: Counted()))
        self.assertLessEqual(len(reads), 3, "stopped at the deadline, not at the size limit")

    def test_only_steam_image_hosts_over_https_and_real_ids(self):
        for mod_id, url in (("731604991", "http://images.steamusercontent.com/ugc/1/"),
                            ("731604991", "https://example.com/a.png"),
                            ("../x", URL)):
            with self.subTest(url=url, mod_id=mod_id):
                self.assertIsNone(self.pictures.image(mod_id, url, 56))
        self.assertEqual(self.fetched, [])

    def test_the_disk_cache_keeps_to_its_limit_dropping_the_least_recently_used(self):
        size = len(self.answer)
        self.pictures.limit = size * 2 + 10
        for number, mod_id in enumerate(("100001", "100002", "100003")):
            self.pictures.image(mod_id, URL + str(number), 56)
            for path in self.folder.glob(f"{mod_id}-*.img"):
                os.utime(path, (time.time() - 100 + number, time.time() - 100 + number))
        self.pictures.image("100001", URL + "0", 56)   # read again: now the newest
        self.pictures.image("100004", URL + "3", 56)
        kept = sorted(path.name.split("-")[0] for path in self.folder.glob("*.img"))
        self.assertEqual(kept, ["100001", "100004"])
        self.assertLessEqual(sum(path.stat().st_size for path in self.folder.glob("*.img")), self.pictures.limit)

    def test_memory_holds_a_bounded_number_of_pixmaps(self):
        for number in range(mp.KEPT + 5):
            self.pictures.keep((str(100000 + number), 56), QPixmap(2, 2))
        self.assertEqual(len(self.pictures.pixmaps), mp.KEPT)

    def test_a_tall_picture_is_cropped_to_its_middle_not_letterboxed(self):
        image = mp.cover(QImage.fromData(png(100, 300)), 40)
        self.assertEqual((image.width(), image.height()), (40, 40))
        self.assertEqual(image.pixelColor(0, 0).name(), "#c0203a")   # no bars at the edge

    def test_a_mod_known_only_by_id_is_looked_up_off_the_ui_thread_once(self):
        looked = []

        def previews(ids):
            looked.append((list(ids), threading.current_thread() is threading.main_thread()))
            return {"731604991": URL, "839162288": ""}

        got, queued = {}, []
        self.pictures.read_later = lambda *call: queued.append(call)   # still on its way
        self.assertTrue(self.pictures.want_ids(object(), ["731604991", "839162288", "../x", "731604991"], 40, 1.5,
                                               got.__setitem__, previews))
        self.assertFalse(self.pictures.want_ids(object(), ["731604991"], 40, 1.5, got.__setitem__, previews),
                         "asked once while the first answer is on its way")
        self.pictures.read_later = self.later
        for call in queued:
            self.later(*call)
        self.later.drain()
        self.assertEqual(looked, [(["731604991", "839162288"], False)])
        self.assertEqual(list(got), ["731604991"])
        self.assertEqual(got["731604991"].width(), 60)
        self.assertIn("839162288", self.pictures.missing)   # no picture: keeps its icon, not asked again
        self.assertFalse(self.pictures.want_ids(object(), ["731604991", "839162288"], 40, 1.5, got.__setitem__,
                                                previews))
        self.assertEqual(len(looked), 1)

    def test_an_address_from_a_search_needs_no_lookup(self):
        self.ask([("731604991", URL)], side=56)
        got = {}
        self.pictures.want_ids(object(), ["731604991"], 40, 1.0, got.__setitem__,
                               lambda ids: self.fail("looked up again"))
        self.later.drain()
        self.assertEqual(got["731604991"].width(), 40)
        self.assertEqual(len(self.fetched), 1, "the picture comes from the disk cache")

    def test_a_failed_lookup_never_breaks_the_page(self):
        def broken(ids):
            raise OSError("offline")
        got = {}
        self.pictures.want_ids(object(), ["731604991"], 40, 1.0, got.__setitem__, broken)
        self.later.drain()
        self.assertEqual(got, {})
        self.assertEqual(self.pictures.pending, set())

    def test_by_id_pictures_only_through_sharever_app(self):
        from sharever_connect import workshop_search as ws
        steam = ws.SteamWorkshop(searcher=object(), details=lambda ids: self.fail("Steam asked"))
        self.assertEqual(steam.previews(["731604991"]), {})   # the keyless page has no by-id pictures
        asked = []

        def route(path, body):
            asked.append((path, body))
            return {"items": [{"id": "731604991", "title": "Structures Plus (S+)", "found": True, "appMatches": True,
                               "previewUrl": URL},
                              {"id": "839162288", "title": "Primal Fear", "found": True, "appMatches": True,
                               "previewUrl": "https://example.com/x.png"}]}
        server = ws.ServerWorkshop(route, fallback=steam)
        self.assertEqual(server.previews(["731604991", "839162288", "nope"]), {"731604991": URL})
        self.assertEqual(asked, [("mods/lookup", {"gameId": "ark_se", "ids": ["731604991", "839162288"]})])

    def test_category_icons(self):
        self.assertEqual(mp.category_icon(("maps", "qol")), "compass")
        self.assertEqual(mp.category_icon(("unknown",)), "Puzzle")
        self.assertEqual(mp.category_icon(()), "Puzzle")
        self.assertEqual(set(mp.CATEGORY_ICONS), set(__import__("sharever_connect.mods_api").mods_api.ALL_TAGS))
        icons = Path(mp.__file__).with_name("assets") / "icons"
        for name in mp.CATEGORY_ICONS.values():
            self.assertTrue((icons / f"{name}.svg").exists(), name)


class FetchAheadTests(unittest.TestCase):
    """22 Dec robustness review: one worker fetches ahead, a new page replaces what it hadn't fetched yet, it
    leaves the cards on screen most of the downloads, and only "no picture" counts as missing (for a while)."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.fetched, self.gate = [], threading.Event()
        self.threads = set()

    def slow(self, url):
        self.threads.add(threading.current_thread().name)
        self.fetched.append(url)
        self.gate.wait(5)
        return png()

    def wait(self, check, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not check():
            time.sleep(0.01)
        return check()

    def items(self, first, count):
        return [(str(100000 + n), f"{URL}{n}") for n in range(first, first + count)]

    def test_a_new_page_replaces_the_queue_of_the_last_one_on_one_worker(self):
        pictures = mp.Pictures(self.folder, fetch=self.slow, read_later=Later())
        before = threading.active_count()
        pictures.prefetch(self.items(0, 10), 56, 1.0)
        self.assertTrue(self.wait(lambda: len(self.fetched) == 1))
        for page in range(1, 6):   # pages scrolled past while the first picture downloads
            pictures.prefetch(self.items(page * 10, 10), 56, 1.0)
        self.assertLessEqual(threading.active_count(), before + 1, "one worker, not a thread a page")
        self.gate.set()
        self.assertTrue(self.wait(lambda: not pictures.ahead_worker))
        self.assertEqual(len(self.fetched), 11, "the first one, then only the newest page")
        self.assertTrue(all(url.startswith(URL + "5") for url in self.fetched[1:]))
        self.assertEqual(self.threads, {"mod-pictures-ahead"})

    def test_fetching_ahead_uses_at_most_two_of_the_download_slots(self):
        self.assertEqual(mp.AHEAD_SLOTS, 2)
        self.assertLess(mp.AHEAD_SLOTS, mp.DOWNLOADS)
        pictures = mp.Pictures(self.folder, fetch=self.slow, read_later=Later())
        with mock.patch.object(mp, "_ahead_slots", threading.BoundedSemaphore(1)) as slots:
            slots.acquire()   # both taken elsewhere: fetching ahead waits, nothing downloads
            pictures.prefetch(self.items(0, 2), 56, 1.0)
            time.sleep(0.2)
            self.assertEqual(self.fetched, [])
            slots.release()
            self.gate.set()
            self.assertTrue(self.wait(lambda: len(pictures.images) == 2))

    def test_fetching_ahead_waits_while_a_card_on_screen_waits(self):
        pictures = mp.Pictures(self.folder, fetch=self.slow, read_later=Later())
        self.gate.set()
        with pictures.url_lock:
            pictures.inflight.add((1, "999999", 56))   # a card's own read on its way
        with mock.patch.object(mp, "AHEAD_YIELD_S", 5):
            pictures.prefetch(self.items(0, 1), 56, 1.0)
            time.sleep(0.2)
            self.assertEqual(self.fetched, [], "the card on screen first")
            with pictures.url_lock:
                pictures.inflight.clear()
                pictures.ahead_done.notify_all()
            self.assertTrue(self.wait(lambda: len(self.fetched) == 1))

    def test_only_no_picture_marks_a_mod_missing_and_only_for_a_while(self):
        from sharever_connect import workshop_search as ws
        later = Later()

        def ask(pictures):
            got = {}
            pictures.want(object(), [("731604991", URL)], 56, 1.0, got.__setitem__)
            later.drain()
            return got

        def unreachable(url):
            raise ws.SearchUnavailable("Steam couldn't be reached")

        pictures = mp.Pictures(self.folder, fetch=unreachable, read_later=later)
        self.assertEqual(ask(pictures), {})
        self.assertNotIn("731604991", pictures.missing, "a network error isn't 'no picture'")
        # Steam's own fetch: 404 is no picture, anything else a network error
        import urllib.error

        def opener(code):
            def open_(request, timeout):
                raise urllib.error.HTTPError(request.full_url, code, "x", {}, None)
            return open_
        self.assertRaises(ws.NoPicture, ws.fetch_image, URL, opener(404), True)
        self.assertRaises(ws.SearchUnavailable, ws.fetch_image, URL, opener(503), True)
        self.assertIsNone(ws.fetch_image(URL, opener(404)), "without strict: None, as before")
        steam = mp.Pictures(self.folder, read_later=later)
        with mock.patch.object(ws, "_opener", lambda: opener(503)):
            self.assertEqual(ask(steam), {})
        self.assertNotIn("731604991", steam.missing)
        with mock.patch.object(ws, "_opener", lambda: opener(404)):
            self.assertEqual(ask(steam), {})
        self.assertIn("731604991", steam.missing, "404: no picture")
        self.assertFalse(steam.want(object(), [("731604991", URL)], 56, 1.0, lambda *_: None))
        later_on = time.monotonic() + mp.MISSING_S + 1
        with mock.patch.object(mp.time, "monotonic", return_value=later_on):
            self.assertFalse(steam.is_missing("731604991"), "asked again after a few minutes")


if __name__ == "__main__":
    unittest.main()
