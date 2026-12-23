"""A mod's extra pictures in Details (23 Dec): mods/lookup's ``previews`` read tolerantly, a strip of thumbnails
in fixed 16:9 frames under the logo, and a large viewer with Previous, Next, a counter and Esc. Only the local
fakes answer; nothing reaches the network."""

import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from sharever_connect import background, mod_pictures
from sharever_connect import workshop_search as ws
from sharever_connect.components import apply_theme
from sharever_connect.views import mod_gallery
from sharever_connect.workshop_search import Preview, WorkshopItem
from tests.fake_mods_server import FakeModsServer
from tests.test_mod_pictures import png
from tests.test_mod_sheet import EXTINCTION, Lookup, SheetBase, SlowSteam, full_item, pump

APP = QApplication.instance() or QApplication([])
HOST = "https://images.steamusercontent.com/ugc/"
OLD_HOST = "https://steamuserimages-a.akamaihd.net/ugc/"


def urls(count):
    return [f"{HOST}{n}/shot/" for n in range(count)]


def previews(count):
    return tuple(Preview(url) for url in urls(count))


def raw_item(shots):
    return {"id": EXTINCTION, "found": True, "appMatches": True, "banned": False, "title": "A mod",
            "previews": shots}


class Parsing(unittest.TestCase):
    def read(self, shots):
        return ws.server_item(raw_item(shots)).previews

    def test_both_steam_image_hosts_pass_and_sizes_are_optional(self):
        got = self.read([{"url": HOST + "1/a/"}, {"url": OLD_HOST + "2/b/", "width": 1920, "height": 1080}])
        self.assertEqual(got, (Preview(HOST + "1/a/"), Preview(OLD_HOST + "2/b/", 1920, 1080)))

    def test_hostile_and_foreign_addresses_are_dropped(self):
        bad = ["http://images.steamusercontent.com/ugc/1/a/", "javascript:alert(1)", "file:///c:/windows/win.ini",
               "https://evil.example/ugc/1/a/", "https://images.steamusercontent.com.evil.example/a",
               "https://user:pw@images.steamusercontent.com/a", "https://images.steamusercontent.com:8443/a",
               "https://sharever.app/a.png", "//images.steamusercontent.com/a", "",
               HOST + "x" * 500, HOST + "a b", HOST + "a\n", " " + HOST + "a"]
        good = HOST + "9/ok/"
        got = self.read([{"url": url} for url in bad] + [{"url": good}])
        self.assertEqual(got, (Preview(good),))

    def test_wrong_types_are_dropped_and_never_lose_the_item(self):
        good = HOST + "9/ok/"
        shots = [None, 7, "text", [good], {"url": 7}, {"url": None}, {"link": good}, {"url": [good]},
                 {"url": good, "width": "1920", "height": -5}, {"url": good}, {"url": HOST + "8/", "width": True,
                                                                              "height": 1.5}]
        self.assertEqual(self.read(shots), (Preview(good), Preview(HOST + "8/")))
        for wrong in (None, "text", 7, {"url": good}, True):
            with self.subTest(wrong=wrong):
                item = ws.server_item(raw_item(wrong))
                self.assertIsNotNone(item)
                self.assertEqual(item.previews, ())
        absent = raw_item([])
        del absent["previews"]
        self.assertEqual(ws.server_item(absent).previews, ())

    def test_at_most_twenty_are_kept(self):
        got = self.read([{"url": url} for url in urls(45)])
        self.assertEqual([p.url for p in got], urls(20))
        # the first twenty entries count, not the first twenty good ones
        self.assertEqual(self.read([{"url": "http://x"}] * 20 + [{"url": HOST + "1/"}]), ())

    def test_the_fake_server_sends_them_with_the_lookup_only(self):
        server = FakeModsServer()
        mod_id = server.catalog[0]["id"]
        server.previews[mod_id] = [{"url": url} for url in urls(25)] + [{"url": "https://evil.example/a.png"}]
        workshop = ws.ServerWorkshop(server.route, Lookup())
        found = workshop.items([mod_id])[mod_id]
        self.assertEqual([p.url for p in found.previews], urls(20))
        other = server.catalog[1]["id"]
        self.assertEqual(workshop.items([other])[other].previews, ())
        server.previews_raw = True
        server.previews[other] = {"url": HOST + "1/"}
        workshop = ws.ServerWorkshop(server.route, Lookup())
        self.assertEqual(workshop.items([other])[other].previews, ())
        page = workshop.search("")
        self.assertTrue(all(item.previews == () for item in page.items))


class Deferred:
    """read_later that waits: the work runs on a thread when the test says so, done back on the UI thread."""

    def __init__(self):
        self.waiting, self.off_ui = [], []

    def __call__(self, owner, key, work, done):
        self.waiting.append((work, done))

    def drain(self):
        while self.waiting:
            work, done = self.waiting.pop(0)
            box = []

            def run():
                self.off_ui.append(threading.current_thread() is not threading.main_thread())
                box.append(work())
            thread = threading.Thread(target=run)
            thread.start()
            thread.join(10)
            done(box[0])


class Steam:
    """Steam's image host as a fake: one picture for every address, each ask kept."""

    def __init__(self, data=None):
        self.data = data if data is not None else png(1920, 1080)
        self.asked, self.fail = [], False

    def __call__(self, url):
        self.asked.append((url, threading.current_thread() is threading.main_thread()))
        if self.fail:
            raise ws.SearchUnavailable("down")
        return self.data


class GalleryBase(SheetBase):
    def setUp(self):
        super().setUp()
        self.folder = Path(tempfile.mkdtemp())
        self.steam = Steam()
        self.later = Deferred()
        self.real = mod_pictures.Pictures(self.folder, fetch=self.steam, read_later=self.later)
        patcher = mock.patch.object(ws, "provider", side_effect=AssertionError("the real provider was asked"))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("fetch_image", "_get", "fetch"):   # the real network is never there
            patcher = mock.patch.object(ws, name, side_effect=AssertionError("the network was asked"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def shots(self):
        """The extra pictures Steam was asked for (the logo is another address)."""
        return [url for url, _on_ui in self.steam.asked if "/shot/" in url]

    def open(self, count, **changes):
        item = full_item(previews=previews(count), **changes)
        sheet = self.sheet(WorkshopItem(EXTINCTION, "Primal Fear Extinction Expansion"), Lookup([item]),
                           pictures=self.real)
        APP.processEvents()
        return sheet


class TheStrip(GalleryBase):
    def test_no_strip_and_no_gap_without_previews(self):
        for item in (full_item(), full_item(previews=())):
            with self.subTest(item=item.previews):
                sheet = self.sheet(WorkshopItem(EXTINCTION, "A mod"), Lookup([item]), pictures=self.real)
                APP.processEvents()
                self.assertIsNone(sheet.gallery)
                self.assertEqual(sheet.findChildren(mod_gallery.PreviewStrip), [])
                self.assertEqual(sheet.findChildren(mod_gallery.Thumb), [])
                column = sheet.body.layout()
                order = [column.itemAt(i).widget() for i in range(column.count())]
                self.assertIs(order[order.index(sheet.tags) + 1], sheet.facts, "nothing between the tags and facts")
                self.later.drain()
                self.assertEqual(self.shots(), [], "only the logo was asked for")
                sheet.close_sheet()

    def test_it_sits_under_the_logo_and_above_the_facts(self):
        sheet = self.open(3)
        strip = sheet.gallery
        self.assertIsNotNone(strip)
        self.assertTrue(strip.isVisible())
        top = sheet.top.mapTo(sheet.body, QPoint(0, 0)).y() + sheet.top.height()
        self.assertGreaterEqual(strip.mapTo(sheet.body, QPoint(0, 0)).y(), top)
        self.assertLessEqual(strip.mapTo(sheet.body, QPoint(0, 0)).y() + strip.height(),
                             sheet.facts.mapTo(sheet.body, QPoint(0, 0)).y())

    def test_the_frames_are_the_same_before_and_after_the_pictures_load(self):
        sheet = self.open(3)
        strip = sheet.gallery

        def places():
            return ([(t.mapTo(sheet.body, QPoint(0, 0)), t.size()) for t in strip.thumbs], strip.size(),
                    sheet.facts.mapTo(sheet.body, QPoint(0, 0)), sheet.body.sizeHint())

        before = places()
        self.assertEqual(len(strip.thumbs), 3)
        for thumb in strip.thumbs:
            self.assertEqual((thumb.width(), thumb.height()), (128, 72))
            self.assertEqual(thumb.width() * 9, thumb.height() * 16, "16:9")
            self.assertFalse(thumb.has_picture)
        self.assertEqual(self.steam.asked, [], "nothing was fetched on the UI thread")
        self.later.drain()
        APP.processEvents()
        self.assertTrue(all(thumb.has_picture for thumb in strip.thumbs))
        self.assertEqual(places(), before, "nothing moved")
        for thumb in strip.thumbs:
            pixmap = thumb.pixmap()
            self.assertEqual((pixmap.width(), pixmap.height()), (128, 72), "decoded and cut to the frame, no bigger")
        self.assertTrue(all(self.later.off_ui))
        self.assertTrue(all(not on_ui for _url, on_ui in self.steam.asked))

    def test_a_render_keeps_the_strip_and_loads_nothing_again(self):
        sheet = self.open(3)
        strip = sheet.gallery
        self.later.drain()
        asked = len(self.steam.asked)
        sheet.render()
        sheet.toggle_more()
        APP.processEvents()
        self.assertIs(sheet.gallery, strip)
        self.assertTrue(strip.isVisible())
        self.assertTrue(all(thumb.has_picture for thumb in strip.thumbs))
        self.assertEqual(len(self.steam.asked), asked)
        self.assertEqual(self.later.waiting, [])

    def test_more_than_fit_slide_sideways_with_named_buttons(self):
        sheet = self.open(8)
        strip = sheet.gallery
        self.assertTrue(strip.overflows())
        for control, word in ((strip.previous_button, "Previous"), (strip.next_button, "Next")):
            self.assertTrue(control.isVisible())
            self.assertIn(word, control.text())
            self.assertTrue(control.accessibleName())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertFalse(strip.previous_button.isEnabled(), "at the start")
        height = strip.height()
        seen = set()
        for _ in range(10):
            if not strip.next_button.isEnabled():
                break
            QTest.mouseClick(strip.next_button, Qt.MouseButton.LeftButton)
            seen.add(strip.offset)
        self.assertEqual(strip.offset, strip.furthest())
        self.assertEqual(strip.row.x(), -strip.offset)
        self.assertGreater(len(seen), 1)
        last = strip.thumbs[-1]
        self.assertLessEqual(last.mapTo(strip.window_, QPoint(0, 0)).x() + last.width(), strip.window_.width())
        self.assertTrue(strip.previous_button.isEnabled())
        while strip.previous_button.isEnabled():
            QTest.mouseClick(strip.previous_button, Qt.MouseButton.LeftButton)
        self.assertEqual(strip.offset, 0)
        self.assertEqual(strip.height(), height)

    def test_a_few_pictures_need_no_buttons_and_the_strip_is_as_tall(self):
        many = self.open(8).gallery.height()
        sheet = self.open(2)
        strip = sheet.gallery
        self.assertFalse(strip.overflows())
        self.assertFalse(strip.previous_button.isVisible())
        self.assertFalse(strip.next_button.isVisible())
        self.assertEqual(strip.height(), many)

    def test_a_repeat_comes_from_the_disk_cache(self):
        sheet = self.open(3)
        self.later.drain()
        asked = len(self.shots())
        self.assertEqual(asked, 3)
        sheet.close_sheet()
        self.real = mod_pictures.Pictures(self.folder, fetch=self.steam, read_later=self.later)
        again = self.open(3)
        self.later.drain()
        self.assertTrue(all(thumb.has_picture for thumb in again.gallery.thumbs))
        self.assertEqual(len(self.shots()), asked, "no second download")

    def test_a_picture_that_fails_leaves_its_frame(self):
        self.steam.fail = True
        sheet = self.open(2)
        size = sheet.gallery.size()
        self.later.drain()
        self.assertFalse(any(thumb.has_picture for thumb in sheet.gallery.thumbs))
        self.assertEqual(sheet.gallery.size(), size)


class Limits(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def pictures(self, data):
        return mod_pictures.Pictures(self.folder, fetch=lambda url: data, read_later=lambda *a: None)

    def test_a_thumbnail_is_decoded_no_bigger_than_its_frame(self):
        image = mod_pictures.decode(png(1920, 1080), (256, 144))
        self.assertEqual((image.width(), image.height()), (256, 144))
        tall = mod_pictures.decode(png(600, 1200), (256, 144))
        self.assertEqual(tall.width(), 256, "as big as it takes to fill the frame")
        got = self.pictures(png(1920, 1080)).preview_image(EXTINCTION, HOST + "1/", 256, 144)
        self.assertEqual((got.width(), got.height()), (256, 144))

    def test_the_viewer_gets_the_whole_picture_in_its_shape(self):
        got = self.pictures(png(1000, 500)).preview_image(EXTINCTION, HOST + "1/", 800, 800, fit=True)
        self.assertEqual((got.width(), got.height()), (800, 400))
        small = self.pictures(png(200, 100)).preview_image(EXTINCTION, HOST + "2/", 800, 800, fit=True)
        self.assertEqual((small.width(), small.height()), (200, 100), "never blown up")

    def test_the_logos_caps_hold(self):
        pictures = self.pictures(png(mod_pictures.MAX_SIDE + 1, 8))
        self.assertIsNone(pictures.preview_image(EXTINCTION, HOST + "1/", 256, 144))
        self.assertIsNone(pictures.preview_image(EXTINCTION, HOST + "1/", 800, 800, fit=True))
        self.assertIsNone(self.pictures(b"<html>not a picture</html>").preview_image(EXTINCTION, HOST + "1/", 9, 9))
        self.assertEqual(list(self.folder.glob("*.img")), [], "nothing that isn't a picture is kept")
        good = self.pictures(png())
        self.assertIsNone(good.preview_image(EXTINCTION, "https://evil.example/a.png", 256, 144))
        self.assertIsNone(good.preview_image(EXTINCTION, "http://images.steamusercontent.com/a", 256, 144))
        self.assertIsNone(good.preview_image("../../x", HOST + "1/", 256, 144))

    def test_steam_is_asked_for_a_small_thumbnail_and_within_the_byte_limit(self):
        asked = []

        def get(url, host_ok, limit, opener=None):
            asked.append((url, limit, host_ok("images.steamusercontent.com"), host_ok("evil.example")))
            return png()

        with mock.patch.object(ws, "_get", get):
            pictures = mod_pictures.Pictures(self.folder, read_later=lambda *a: None)
            pictures.preview_image(EXTINCTION, HOST + "1/", 256, 144)
            pictures.preview_image(EXTINCTION, HOST + "1/", 1600, 900, fit=True)
        self.assertIn("imw=320&imh=180", asked[0][0])
        self.assertIn("imw=1920&imh=1080", asked[1][0])
        self.assertTrue(all(row[1:] == (ws.IMAGE_LIMIT, True, False) for row in asked))


class TheViewer(GalleryBase):
    def viewer(self, count=8, at=2):
        sheet = self.open(count)
        self.later.drain()
        thumb = sheet.gallery.thumbs[at]
        QTest.mouseClick(thumb, Qt.MouseButton.LeftButton)
        APP.processEvents()
        self.assertIsNotNone(sheet.viewer, "a press on a thumbnail opens it large")
        return sheet, sheet.viewer

    @staticmethod
    def key(widget, key):
        QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))

    def test_the_counter_and_next_and_previous_wrap_around(self):
        sheet, viewer = self.viewer(8, 2)
        self.assertTrue(viewer.isVisible())
        self.assertEqual(viewer.geometry(), sheet.rect())
        self.assertEqual(viewer.counter.text(), "3 / 8")
        for control in (viewer.previous_button, viewer.next_button, viewer.close_button):
            self.assertTrue(control.isVisible())
            self.assertTrue(control.text())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        for _ in range(5):
            QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        self.assertEqual(viewer.counter.text(), "8 / 8")
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        self.assertEqual(viewer.counter.text(), "1 / 8", "past the last is the first")
        QTest.mouseClick(viewer.previous_button, Qt.MouseButton.LeftButton)
        self.assertEqual(viewer.counter.text(), "8 / 8", "before the first is the last")
        QTest.mouseClick(viewer.previous_button, Qt.MouseButton.LeftButton)
        self.assertEqual(viewer.counter.text(), "7 / 8")
        self.assertEqual(viewer.accessibleName(), "Picture 7 of 8")

    def test_the_picture_is_whole_in_its_shape_and_loaded_off_the_ui_thread(self):
        self.steam.data = png(1000, 500)
        sheet, viewer = self.viewer(3, 0)
        self.assertIsNone(viewer.pixmap)
        self.assertIsNotNone(viewer.small, "the thumbnail holds its place")
        asked = len(self.steam.asked)
        self.later.drain()
        self.assertIsInstance(viewer.pixmap, QPixmap)
        self.assertEqual(len(self.steam.asked), asked + 1)
        self.assertFalse(self.steam.asked[-1][1], "fetched off the UI thread")
        where, room = viewer.picture_rect(), viewer.box()
        self.assertTrue(room.contains(where))
        self.assertAlmostEqual(where.width() / where.height(), 2.0, delta=0.02)
        self.assertGreater(where.width(), 128 * 2, "large")
        for control in (viewer.close_button, viewer.previous_button, viewer.next_button, viewer.counter):
            self.assertFalse(control.geometry().intersects(where))
        self.assertEqual(viewer.note.text(), "")

    def test_a_large_picture_that_fails_says_so(self):
        sheet, viewer = self.viewer(3, 0)
        self.steam.fail = True
        self.later.drain()
        self.assertIsNone(viewer.pixmap)
        self.assertEqual(viewer.note.text(), mod_gallery.BROKEN)
        self.steam.fail = False
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        self.assertEqual(viewer.note.text(), "")

    def test_an_answer_for_a_picture_stepped_past_is_not_shown(self):
        sheet, viewer = self.viewer(3, 0)
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        work, done = self.later.waiting.pop(0)   # the first picture's answer arrives late
        done(None)
        self.assertEqual(viewer.note.text(), "")
        self.assertEqual(viewer.counter.text(), "2 / 3")

    def test_esc_closes_the_viewer_first_and_then_the_sheet(self):
        sheet, viewer = self.viewer()
        closed = []
        sheet.closed.connect(lambda: closed.append(True))
        self.key(sheet.close_button, Qt.Key.Key_Escape)
        self.assertIsNone(sheet.viewer)
        self.assertFalse(viewer.isVisible())
        self.assertEqual(closed, [], "the sheet stays")
        self.assertFalse(sheet.closing)
        self.key(sheet.close_button, Qt.Key.Key_Escape)
        self.assertEqual(closed, [True])

    def test_close_and_a_press_beside_the_picture_close_it(self):
        sheet, viewer = self.viewer()
        QTest.mouseClick(viewer.close_button, Qt.MouseButton.LeftButton)
        self.assertIsNone(sheet.viewer)
        self.assertFalse(sheet.closing)
        QTest.mouseClick(sheet.gallery.thumbs[1], Qt.MouseButton.LeftButton)
        viewer = sheet.viewer
        self.later.drain()
        self.assertEqual(viewer.counter.text(), "2 / 8")
        QTest.mouseClick(viewer, Qt.MouseButton.LeftButton, pos=viewer.picture_rect().center())
        self.assertIs(sheet.viewer, viewer, "a press on the picture keeps it")
        QTest.mouseClick(viewer, Qt.MouseButton.LeftButton, pos=QPoint(6, viewer.height() // 2))
        self.assertIsNone(sheet.viewer)
        self.assertFalse(sheet.closing, "only the viewer closed")

    def test_the_mouse_back_button_closes_the_viewer_first(self):
        sheet, viewer = self.viewer()
        QTest.mouseClick(viewer, Qt.MouseButton.BackButton, pos=viewer.picture_rect().center())
        self.assertIsNone(sheet.viewer)
        self.assertFalse(sheet.closing)

    def test_no_arrow_keys_but_the_wheel_steps(self):
        sheet, viewer = self.viewer(8, 2)
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Space,
                    Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_Tab):
            self.key(viewer, key)
            self.key(sheet, key)
            self.assertEqual(viewer.counter.text(), "3 / 8")
        self.assertIsNotNone(sheet.viewer)
        spot = QPointF(viewer.picture_rect().center())
        scrolled = sheet.scroll.verticalScrollBar().value()
        for delta, words in ((-120, "4 / 8"), (120, "3 / 8")):
            QApplication.sendEvent(viewer, QWheelEvent(spot, QPointF(viewer.mapToGlobal(spot.toPoint())), QPoint(),
                                                       QPoint(0, delta), Qt.MouseButton.NoButton,
                                                       Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                                                       False))
            self.assertEqual(viewer.counter.text(), words)
        self.assertEqual(sheet.scroll.verticalScrollBar().value(), scrolled)

    def test_one_picture_has_no_previous_or_next(self):
        sheet, viewer = self.viewer(1, 0)
        self.assertEqual(viewer.counter.text(), "1 / 1")
        self.assertFalse(viewer.previous_button.isVisible())
        self.assertFalse(viewer.next_button.isVisible())

    def test_closing_the_sheet_closes_the_viewer(self):
        sheet, viewer = self.viewer()
        sheet.close_sheet()
        self.assertFalse(viewer.isVisible())
        self.assertIsNone(sheet.viewer)

    def test_no_new_button_takes_the_focus(self):
        sheet, viewer = self.viewer()
        for root in (sheet.gallery, viewer):
            for control in root.findChildren(QPushButton):
                self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus, control.text())
        for thumb in sheet.gallery.thumbs:
            self.assertEqual(thumb.focusPolicy(), Qt.FocusPolicy.NoFocus)
            self.assertTrue(thumb.accessibleName())


class Frames(unittest.TestCase):
    def test_thumbnails_arriving_and_fading_in_hold_no_frame_longer_than_8_ms(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from sharever_connect.frame_watchdog import FrameWatchdog
        apply_theme(APP)
        steam = SlowSteam(0.05)
        steam.data = png(1280, 720)
        pictures = mod_pictures.Pictures(Path(tempfile.mkdtemp()), fetch=steam, read_later=background.read_later)
        host = QWidget()
        host.resize(480, 200)
        self.addCleanup(host.deleteLater)
        host.show()
        warm = mod_gallery.Thumb(0, 1)
        warm.show_picture(QPixmap(128, 72), fade=True)
        warm.deleteLater()
        pump(lambda: False, 0.3)
        import gc
        gc.collect()
        dog = FrameWatchdog(APP, lambda: True, sample=True)
        self.addCleanup(dog.close)
        made = []

        def make():
            strip = mod_gallery.PreviewStrip(EXTINCTION, previews(20), pictures)
            strip.setParent(host)
            strip.setGeometry(0, 0, 480, strip.height())
            strip.show()
            made.append(strip)

        loop = QEventLoop()
        began = time.perf_counter()
        poll = QTimer()
        poll.setInterval(5)

        def done():
            shown = made and all(t.has_picture and t.alpha >= 1.0 for t in made[0].thumbs)
            return shown or time.perf_counter() - began > 8

        poll.timeout.connect(lambda: done() and loop.quit())
        poll.start()
        QTimer.singleShot(0, make)
        loop.exec()
        poll.stop()
        dog.close()
        self.assertTrue(all(t.has_picture and t.alpha >= 1.0 for t in made[0].thumbs), "every picture faded in")
        self.assertLessEqual(steam.most, mod_pictures.DOWNLOADS)
        self.assertEqual(dog.stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in dog.stalls]}")


if __name__ == "__main__":
    unittest.main()
