"""A mod's extra pictures in Details (23 Dec): mods/lookup's ``previews`` read tolerantly, a strip of thumbnails
in fixed 16:9 frames under the logo, and a large viewer with Previous, Next, a counter and Esc. The viewer's
picture has its frame at once (it never jumps), empty with a turning arc until the sharp picture is there (never
the thumbnail enlarged), its neighbours are fetched ahead, and Left and Right step. Only the local fakes answer;
nothing reaches the network."""

import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from sharever_connect import background, mod_pictures
from sharever_connect import workshop_search as ws
from sharever_connect.components import Spinner, apply_theme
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
        self.waiting, self.off_ui, self.keys = [], [], {}

    def __call__(self, owner, key, work, done):
        self.waiting.append((work, done))
        self.keys[work] = key

    def drain(self, only="", most=None):
        """Everything that waits, in order; with ``only`` what was asked under a key starting so, with ``most``
        that many at most. The rest goes on waiting."""
        todo = [entry for entry in self.waiting if self.keys.get(entry[0], "").startswith(only)][:most]
        while todo:
            work, done = entry = todo.pop(0)
            self.waiting.remove(entry)
            box = []

            def run():
                self.off_ui.append(threading.current_thread() is not threading.main_thread())
                box.append(work())
            thread = threading.Thread(target=run)
            thread.start()
            thread.join(10)
            done(box[0])
            if not only and most is None:   # what that answer asked for in turn, too
                todo = list(self.waiting)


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
        sheet.redraw()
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
        self.assertIsNone(viewer.frame.full, "nothing holds its place: the frame is empty")
        asked = len(self.steam.asked)
        self.later.drain()
        self.assertIsInstance(viewer.pixmap, QPixmap)
        large = self.steam.asked[asked:]
        self.assertEqual([url for url, _on_ui in large].count(urls(3)[0]), 1, "the picture on show, once")
        self.assertEqual(len(large), 3, "and the one before and the one after it, ahead (23 Dec)")
        self.assertTrue(all(not on_ui for _url, on_ui in large), "fetched off the UI thread")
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
        self.assertTrue(viewer.note.isVisible())
        self.assertIs(viewer.note.parent(), viewer.frame, "said in the frame itself")
        self.steam.fail = False
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        self.assertEqual(viewer.note.text(), "")
        self.assertFalse(viewer.note.isVisible())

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

    def test_other_keys_do_nothing_but_the_wheel_steps(self):
        sheet, viewer = self.viewer(8, 2)
        for key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Space, Qt.Key.Key_PageDown, Qt.Key.Key_Home,
                    Qt.Key.Key_Tab):
            self.key(viewer, key)
            self.key(sheet, key)
            self.assertEqual(viewer.counter.text(), "3 / 8")
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):   # only the bare arrows are the viewer's
            for held in (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier,
                         Qt.KeyboardModifier.ShiftModifier):
                QApplication.sendEvent(sheet, QKeyEvent(QEvent.Type.KeyPress, key, held))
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

    # The Left and Right arrow keys (23 Dec, the owner's own ask: the one exception to "no keyboard navigation") ----
    def test_left_and_right_step_and_wrap_around(self):
        sheet, viewer = self.viewer(3, 0)
        self.assertEqual(viewer.counter.text(), "1 / 3")
        # whatever has the focus in the window: the sheet (as in the app), one of its buttons, the viewer
        for target, key, words in ((sheet, Qt.Key.Key_Right, "2 / 3"), (sheet.close_button, Qt.Key.Key_Right, "3 / 3"),
                                   (viewer, Qt.Key.Key_Right, "1 / 3"), (sheet, Qt.Key.Key_Left, "3 / 3"),
                                   (viewer, Qt.Key.Key_Left, "2 / 3"), (sheet, Qt.Key.Key_Left, "1 / 3")):
            self.key(target, key)
            self.assertEqual(viewer.counter.text(), words)
        self.assertIs(sheet.viewer, viewer)
        self.assertEqual(viewer.accessibleName(), "Picture 1 of 3")
        self.assertEqual(viewer.focusPolicy(), Qt.FocusPolicy.NoFocus, "it takes the keys without the focus")

    def test_a_real_key_press_in_the_window_steps_once(self):
        sheet, viewer = self.viewer(8, 2)
        QTest.keyClick(sheet, Qt.Key.Key_Right)
        self.assertEqual(viewer.counter.text(), "4 / 8", "one step a press, not one per widget it passes")
        QTest.keyClick(sheet, Qt.Key.Key_Left)
        QTest.keyClick(sheet, Qt.Key.Key_Left)
        self.assertEqual(viewer.counter.text(), "2 / 8")

    def test_the_arrows_work_right_after_opening_without_a_click(self):
        """The key goes to the window, as Windows sends it, and Qt finds who gets it."""
        for focus in ("as the sheet left it", "nobody", "a button"):
            with self.subTest(focus=focus):
                sheet, viewer = self.viewer(8, 2)
                if focus == "nobody":
                    sheet.window().focusWidget().clearFocus()
                    self.assertIsNone(sheet.window().focusWidget())
                elif focus == "a button":
                    sheet.close_button.setFocus()
                window = self.host.windowHandle()
                self.assertIsNone(viewer.pixmap, "not even loaded yet")
                QTest.keyClick(window, Qt.Key.Key_Right)
                self.assertEqual(viewer.counter.text(), "4 / 8")
                QTest.keyClick(window, Qt.Key.Key_Left)
                QTest.keyClick(window, Qt.Key.Key_Left)
                self.assertEqual(viewer.counter.text(), "2 / 8")
                sheet.close_sheet()
                self.later.waiting.clear()   # nothing in memory for the next round

    def test_the_arrows_never_reach_the_sheet_behind_the_viewer(self):
        sheet, viewer = self.viewer(8, 2)
        seen = self.spy(sheet, sheet.scroll, sheet.close_button)
        offset, scrolled = sheet.gallery.offset, sheet.scroll.verticalScrollBar().value()
        for target in (sheet, sheet.scroll, sheet.close_button):
            self.key(target, Qt.Key.Key_Left)
            self.key(target, Qt.Key.Key_Right)
        self.assertEqual(seen, [], "the viewer took every one")
        self.assertEqual(viewer.counter.text(), "3 / 8")
        self.assertEqual((sheet.gallery.offset, sheet.scroll.verticalScrollBar().value()), (offset, scrolled))
        self.assertFalse(sheet.closing)

    def test_the_arrows_do_nothing_when_the_viewer_is_closed(self):
        sheet = self.open(8)
        self.later.drain()
        offset = sheet.gallery.offset

        def nothing_happened(when):
            self.assertIsNone(sheet.viewer, when)
            self.assertEqual(sheet.findChildren(mod_gallery.PreviewViewer), [], when)
            self.assertEqual(sheet.gallery.offset, offset, when)
            self.assertFalse(sheet.closing, when)
            self.assertEqual(self.later.waiting, [], when)

        for target in (sheet, sheet.gallery, sheet.gallery.thumbs[0]):   # never opened
            self.key(target, Qt.Key.Key_Left)
            self.key(target, Qt.Key.Key_Right)
        nothing_happened("before a viewer was ever open")
        QTest.mouseClick(sheet.gallery.thumbs[2], Qt.MouseButton.LeftButton)
        viewer = sheet.viewer
        self.later.drain()
        self.key(sheet, Qt.Key.Key_Right)
        self.assertEqual(viewer.counter.text(), "4 / 8")
        self.later.drain()
        QTest.mouseClick(viewer.close_button, Qt.MouseButton.LeftButton)
        APP.processEvents()
        seen = self.spy(sheet)
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.key(sheet, key)
        self.assertEqual(seen, [Qt.Key.Key_Left, Qt.Key.Key_Right], "closed: it takes no key from anybody")
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Right):
            self.key(viewer, key)   # even sent to the closed viewer itself
        self.assertEqual(viewer.counter.text(), "4 / 8", "closed: it steps no more")
        import shiboken6
        shiboken6.delete(viewer)   # gone for good
        self.key(sheet, Qt.Key.Key_Left)
        self.key(sheet, Qt.Key.Key_Right)
        nothing_happened("after the viewer closed")

    def test_the_arrows_are_not_taken_under_a_dialog_or_in_another_window(self):
        sheet, viewer = self.viewer(8, 2)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        other.show()
        seen = self.spy(other)
        self.key(other, Qt.Key.Key_Right)
        self.assertEqual(seen, [Qt.Key.Key_Right], "another window keeps its keys")
        self.assertEqual(viewer.counter.text(), "3 / 8")
        with mock.patch.object(QApplication, "activeModalWidget", return_value=other):
            self.key(sheet, Qt.Key.Key_Right)
        self.assertEqual(viewer.counter.text(), "3 / 8", "a dialog over the viewer has the keys")

    def test_one_picture_takes_the_arrows_and_stays(self):
        sheet, viewer = self.viewer(1, 0)
        seen = self.spy(sheet)
        self.key(sheet, Qt.Key.Key_Right)
        self.key(sheet, Qt.Key.Key_Left)
        self.assertEqual(viewer.counter.text(), "1 / 1")
        self.assertEqual(seen, [])
        self.assertIs(sheet.viewer, viewer)

    def test_esc_still_closes_after_stepping_with_the_arrows(self):
        sheet, viewer = self.viewer(8, 2)
        self.key(sheet, Qt.Key.Key_Right)
        self.key(sheet, Qt.Key.Key_Escape)
        self.assertIsNone(sheet.viewer)
        self.assertFalse(viewer.isVisible())
        self.assertFalse(sheet.closing, "the sheet stays")

    def spy(self, *widgets):
        """The arrow keys that reach ``widgets`` themselves, in order."""
        seen = []

        class Spy(QObject):
            def eventFilter(self, watched, event):   # noqa: N802
                if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    seen.append(event.key())
                return False

        spy = Spy()
        for widget in widgets:
            widget.installEventFilter(spy)
        self.addCleanup(spy.deleteLater)
        self.spies = getattr(self, "spies", []) + [spy]
        return seen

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


class TheFrame(GalleryBase):
    """23 Dec, build 26 on the owner's PC: a picture first showed as its thumbnail stretched large, then the sharp
    one replaced it smaller. The frame has its final size and place at once, and nothing in it changes size."""

    FULL = "mod preview "

    def viewer(self, count=8, at=2, thumbs=True, shots=None):
        item = full_item(previews=shots if shots is not None else previews(count))
        sheet = self.sheet(WorkshopItem(EXTINCTION, "Primal Fear Extinction Expansion"), Lookup([item]),
                           pictures=self.real)
        APP.processEvents()
        if thumbs:
            self.later.drain()
        else:
            self.later.waiting.clear()   # the thumbnails never arrive
        QTest.mouseClick(sheet.gallery.thumbs[at], Qt.MouseButton.LeftButton)
        APP.processEvents()
        return sheet, sheet.viewer

    def test_the_frame_is_16_to_9_fitted_to_the_window_at_once(self):
        sheet, viewer = self.viewer(thumbs=False)
        frame, room = viewer.frame.geometry(), viewer.box()
        self.assertTrue(viewer.frame.isVisible())
        self.assertTrue(room.contains(frame))
        self.assertAlmostEqual(frame.width() / frame.height(), 16 / 9, delta=0.01)
        self.assertTrue(frame.width() == room.width() or frame.height() == room.height(), "as large as it fits")
        self.assertLessEqual((frame.center() - room.center()).manhattanLength(), 1, "in the middle")
        self.assertEqual(viewer.frame_rect(), frame)
        self.assertEqual(viewer.picture_rect(), frame, "the place is known before anything has loaded")
        for control in (viewer.close_button, viewer.previous_button, viewer.next_button, viewer.counter):
            self.assertFalse(control.geometry().intersects(frame))

    def test_the_frame_is_the_same_before_and_after_the_full_picture_loads(self):
        sheet, viewer = self.viewer(thumbs=False)
        before = viewer.frame.geometry()
        self.assertIsNone(viewer.pixmap)
        self.later.drain()
        self.assertIsInstance(viewer.pixmap, QPixmap)
        self.assertEqual(viewer.frame.geometry(), before, "the frame didn't move or change size")
        self.assertEqual(viewer.picture_rect(), before, "and a 16:9 picture fills it")
        self.assertEqual(viewer.pixmap.size(), before.size(), "made as big as the frame, off the paint path")

    def test_the_thumbnail_is_never_shown_large(self):
        """24 Dec, the owner: "there should not be a big blurry picture first"."""
        sheet, viewer = self.viewer()
        frame = viewer.frame
        before = frame.geometry()
        self.assertTrue(sheet.gallery.thumbs[2].has_picture, "the strip has it, and it stays there")
        self.assertTrue(all(self.later.keys[work].startswith(self.FULL) for work, _done in self.later.waiting),
                        "only whole pictures are asked for")
        self.assertIsNone(frame.full)
        self.assertEqual(self.colours(frame), {mod_gallery.FRAME_FILL.name()}, "the empty frame and nothing else")
        self.later.drain(self.FULL)
        self.assertTrue(all(self.later.off_ui))
        self.assertIsInstance(viewer.pixmap, QPixmap)
        self.assertEqual(frame.geometry(), before, "the sharp picture is where the empty frame was")
        self.assertEqual(viewer.picture_rect(), before, "and as big")
        self.assertEqual(viewer.pixmap.size(), before.size())
        self.assertEqual(self.colours(frame), {"#c0203a"})

    def test_the_fade_changes_no_size(self):
        sheet, viewer = self.viewer()
        frame = viewer.frame
        before = frame.geometry()
        with mock.patch.object(mod_gallery, "motion_ms", lambda name: 180):   # whatever this PC's setting
            self.later.drain(self.FULL)
        self.assertLess(frame.alpha, 1.0, "the sharp picture fades in")
        self.assertIs(frame.full, viewer.pixmap)
        seen = set()

        def faded():
            seen.add((frame.geometry().getRect(), frame.place(frame.full).getRect()))
            return frame.alpha >= 1.0

        self.assertTrue(pump(faded, 3.0))
        self.assertEqual(seen, {(before.getRect(), frame.rect().getRect())},
                         "one size and one place through the whole fade")
        self.assertEqual(viewer.picture_rect(), before)

    def test_a_late_thumbnail_changes_nothing_in_the_viewer(self):
        sheet = self.open(8)
        QTest.mouseClick(sheet.gallery.thumbs[2], Qt.MouseButton.LeftButton)   # no thumbnail is there yet
        viewer = sheet.viewer
        late = [entry for entry in self.later.waiting if self.later.keys[entry[0]].endswith(" 0")]
        self.assertEqual(len(late), 8)
        rest = [entry for entry in self.later.waiting if entry not in late]
        self.later.waiting[:] = late
        self.later.drain()
        self.assertTrue(sheet.gallery.thumbs[2].has_picture)
        self.assertIsNone(viewer.frame.full, "the strip's own business")
        self.assertEqual(self.colours(viewer.frame), {mod_gallery.FRAME_FILL.name()})
        self.later.waiting[:] = rest
        self.later.drain()
        self.assertIsInstance(viewer.pixmap, QPixmap)
        self.assertIs(viewer.frame.full, viewer.pixmap)

    # Until the sharp picture is there ---------------------------------------------------------------------------
    @staticmethod
    def colours(widget):
        """Every colour ``widget`` shows (each fourth pixel)."""
        image = widget.grab().toImage()
        return {image.pixelColor(x, y).name() for x in range(0, image.width(), 4) for y in range(0, image.height(), 4)}

    def moving(self):
        """Motion as on a PC that doesn't ask for less of it."""
        self.enterContext(mock.patch.object(mod_gallery, "motion_ms", lambda name: 180))
        self.enterContext(mock.patch("sharever_connect.components.reduces_motion", return_value=False))

    def shown(self, widget):
        """Each time ``widget`` appears."""
        seen = []

        class Spy(QObject):
            def eventFilter(self, watched, event):   # noqa: N802
                if event.type() == QEvent.Type.Show:
                    seen.append(True)
                return False

        spy = Spy()
        widget.installEventFilter(spy)
        self.addCleanup(spy.deleteLater)
        self.spies = getattr(self, "spies", []) + [spy]
        return seen

    def resting(self, viewer):
        """Nothing of the viewer turns, fades or is about to."""
        frame = viewer.frame
        still = frame.fade is None or frame.fade.state() == frame.fade.State.Stopped
        return (still and not frame.slow.isActive() and not frame.ring.isVisible() and not viewer.again.isActive()
                and not Spinner._timer.isActive())

    def test_a_slow_connection_shows_the_loading_sign_in_the_empty_frame(self):
        self.moving()
        sheet, viewer = self.viewer()
        frame = viewer.frame
        before = frame.geometry()
        self.assertFalse(frame.ring.isVisible(), "not at once")
        self.assertIsInstance(frame.ring, Spinner, "the app's own sign")
        self.assertTrue(pump(frame.ring.isVisible, 3.0))
        self.assertTrue(Spinner._timer.isActive(), "it turns")
        angle = Spinner.angle
        self.assertTrue(pump(lambda: Spinner.angle != angle, 3.0))
        self.assertLessEqual((frame.ring.geometry().center() - frame.rect().center()).manhattanLength(), 2)
        self.assertEqual(frame.geometry(), before, "the frame is where it was, as big as it was")
        self.assertIsNone(frame.full)
        self.assertNotIn("#c0203a", self.colours(frame), "never the thumbnail")
        frame.ring.hide()
        self.assertEqual(self.colours(frame), {mod_gallery.FRAME_FILL.name()}, "the sign and nothing else")
        frame.ring.show()
        self.later.drain()
        self.assertFalse(frame.ring.isVisible(), "gone as the picture comes")
        self.assertLess(frame.alpha, 1.0, "which fades in")
        self.assertEqual(frame.geometry(), before)
        self.assertTrue(pump(lambda: frame.alpha >= 1.0 and self.resting(viewer), 3.0))
        self.assertEqual(self.colours(frame), {"#c0203a"})

    def test_a_picture_there_within_a_moment_flashes_no_loading_sign(self):
        self.assertEqual(mod_gallery.RING_AFTER_MS, 150)
        self.moving()
        sheet, viewer = self.viewer()
        seen = self.shown(viewer.frame.ring)
        self.later.drain()
        self.assertFalse(viewer.frame.slow.isActive())
        pump(lambda: False, 0.3)
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)   # fetched ahead
        self.assertFalse(viewer.frame.slow.isActive(), "in memory: nothing is waited for")
        self.assertEqual(viewer.frame.alpha, 1.0)
        pump(lambda: False, 0.3)
        self.assertEqual(seen, [])

    def test_a_failed_picture_says_so_and_a_later_try_succeeds(self):
        self.moving()
        sheet, viewer = self.viewer(3, 0)
        frame, before = viewer.frame, viewer.frame.geometry()
        self.assertTrue(pump(frame.ring.isVisible, 3.0))
        self.steam.fail = True
        self.later.drain()
        self.assertEqual(viewer.note.text(), mod_gallery.BROKEN)
        self.assertTrue(viewer.note.isVisible())
        self.assertEqual(viewer.note.geometry(), frame.rect(), "in the middle of the frame")
        self.assertEqual(frame.geometry(), before)
        self.assertTrue(pump(lambda: self.resting(viewer), 3.0), "no sign left turning")
        self.key(Qt.Key.Key_Right)
        self.assertFalse(viewer.note.isVisible(), "the next one is on its way")
        self.later.drain()
        self.assertTrue(viewer.note.isVisible(), "it failed too")
        self.steam.fail = False
        self.key(Qt.Key.Key_Left)
        self.assertFalse(viewer.note.isVisible())
        self.later.drain()
        self.assertIsInstance(viewer.pixmap, QPixmap, "asked again, and there")
        self.assertFalse(viewer.note.isVisible())
        self.assertEqual(viewer.note.text(), "")
        self.assertTrue(pump(lambda: self.resting(viewer), 3.0))

    def test_an_error_while_a_picture_is_made_is_a_failed_picture(self):
        """The background read hands over nothing after an error: the viewer would have waited for ever."""
        sheet, viewer = self.viewer(1, 0)
        with mock.patch.object(self.real, "preview_image", side_effect=MemoryError("no room")):
            self.later.drain()
        self.assertEqual(viewer.note.text(), mod_gallery.BROKEN)
        self.assertFalse(viewer.frame.slow.isActive())
        self.assertEqual(self.real.inflight, set())

    def key(self, key):
        QTest.keyClick(self.host.windowHandle(), key)

    def many_colours(self, count):
        """Each picture its own colour: which one is shown can be seen."""
        colours = {url: f"#{40 + 10 * number:02x}8040" for number, url in enumerate(urls(count))}
        ask = self.steam

        def fetch(url):
            ask(url)
            return png(1920, 1080, colours.get(url, "#c0203a"))

        self.real = mod_pictures.Pictures(Path(tempfile.mkdtemp()), fetch=fetch, read_later=self.later)
        return [colours[url] for url in urls(count)]

    def test_very_fast_stepping_shows_only_the_last_picture(self):
        self.moving()
        colours = self.many_colours(20)
        sheet, viewer = self.viewer(20, 0)
        frame, before = viewer.frame, viewer.frame.geometry()
        rings, full = self.shown(frame.ring), []
        show = frame.show_full
        frame.show_full = lambda pixmap, fade=False: (full.append(viewer.index), show(pixmap, fade))
        for number in range(1, 13):
            self.key(Qt.Key.Key_Right)
            APP.processEvents()
            self.assertEqual(viewer.counter.text(), f"{number + 1} / 20")
        self.assertEqual((rings, full), ([], []), "calm: an empty frame all the way")
        self.assertTrue(pump(frame.ring.isVisible, 3.0), "one sign, for the last one")
        wanted = [entry for entry in self.later.waiting
                  if any(cell.cell_contents == urls(20)[12] for cell in entry[0].__closure__)]
        self.assertEqual(len(wanted), 1)
        rest = [entry for entry in self.later.waiting if entry not in wanted]
        self.assertGreaterEqual(len(rest), 12)
        self.later.waiting[:] = rest
        self.later.drain()   # every answer but the wanted one
        self.assertIsNone(viewer.pixmap)
        self.assertEqual(full, [], "a late answer is not shown")
        self.assertTrue(frame.ring.isVisible(), "still waiting for its own")
        self.assertFalse(viewer.note.isVisible())
        self.later.waiting[:] = wanted
        self.later.drain()
        self.assertEqual(full, [12])
        self.assertTrue(pump(lambda: self.resting(viewer), 3.0), "nothing is left running")
        self.assertEqual(self.colours(frame), {colours[12]})
        self.assertEqual(frame.geometry(), before)
        self.assertEqual(len(rings), 1)

    def test_stepping_during_the_fade_ends_it(self):
        self.moving()
        sheet, viewer = self.viewer(8, 2)
        self.later.drain(self.FULL, most=1)
        self.assertLess(viewer.frame.alpha, 1.0)
        self.key(Qt.Key.Key_Right)
        self.assertEqual(viewer.frame.fade.state(), viewer.frame.fade.State.Stopped)
        self.assertIsNone(viewer.frame.full, "the next one's empty frame, not the last one's rest")
        self.assertEqual(self.colours(viewer.frame), {mod_gallery.FRAME_FILL.name()})

    def test_nothing_runs_after_closing(self):
        self.moving()
        for when in ("before the sign", "the sign turns", "the picture fades in"):
            with self.subTest(when=when):
                self.real.viewer.clear()   # not in memory from the last round
                sheet, viewer = self.viewer(8, 2)
                if when == "the sign turns":
                    self.assertTrue(pump(viewer.frame.ring.isVisible, 3.0))
                elif when == "the picture fades in":
                    self.later.drain(self.FULL, most=1)
                    self.assertLess(viewer.frame.alpha, 1.0)
                seen = self.shown(viewer.frame.ring)
                viewer.close_viewer()
                self.assertFalse(viewer.frame.slow.isActive())
                self.assertFalse(viewer.frame.ring.isVisible())
                self.assertTrue(pump(lambda: not Spinner._timer.isActive(), 1.0), "the arc rests")
                for work, done in list(self.later.waiting):   # the answers that come after it
                    done(work())
                self.later.waiting.clear()
                self.assertTrue(self.resting(viewer))
                self.assertIsNone(viewer.frame.full)
                pump(lambda: False, 0.2)
                self.assertEqual(seen, [])
                sheet.close_sheet()

    def test_nothing_moves_while_the_viewer_is_hidden(self):
        self.moving()
        sheet, viewer = self.viewer(8, 2)
        frame = viewer.frame
        self.assertTrue(pump(frame.ring.isVisible, 3.0))
        sheet.hide()   # another page
        self.assertTrue(pump(lambda: not Spinner._timer.isActive(), 1.0), "nobody sees it: it rests")
        sheet.show()
        APP.processEvents()
        self.assertTrue(frame.ring.isVisible() and Spinner._timer.isActive(), "still loading: it turns again")
        self.later.drain(self.FULL, most=1)
        self.assertLess(frame.alpha, 1.0)
        sheet.hide()
        self.assertEqual(frame.fade.state(), frame.fade.State.Stopped)
        self.assertEqual(frame.alpha, 1.0, "simply there when it is shown again")
        self.assertTrue(pump(lambda: self.resting(viewer), 1.0))
        viewer.go(6)
        self.later.drain()
        self.assertEqual(frame.alpha, 1.0, "nothing fades unseen")
        self.assertIs(frame.full, viewer.pixmap)

    def test_another_shape_is_letterboxed_inside_the_same_frame(self):
        for size, shape in (((1000, 500), 2.0), ((600, 900), 2 / 3), ((320, 180), 16 / 9)):
            with self.subTest(size=size):
                self.steam.data = png(*size)
                self.real = mod_pictures.Pictures(Path(tempfile.mkdtemp()), fetch=self.steam, read_later=self.later)
                sheet, viewer = self.viewer(3, 0)
                before = viewer.frame.geometry()
                self.later.drain()
                self.assertEqual(viewer.frame.geometry(), before, "the frame never jumps")
                where = viewer.picture_rect()
                self.assertTrue(before.contains(where))
                self.assertAlmostEqual(where.width() / where.height(), shape, delta=0.02)
                self.assertTrue(where.width() == before.width() or where.height() == before.height(),
                                "as large as the frame lets it be: never a small picture in a big frame")
                self.assertLessEqual(abs(where.center().x() - before.center().x()), 1)
                self.assertLessEqual(abs(where.center().y() - before.center().y()), 1)
                sheet.close_sheet()

    def test_a_size_the_server_sent_shapes_the_frame_at_once(self):
        self.steam.data = png(1000, 500)
        shots = (Preview(urls(2)[0], 1000, 500), Preview(urls(2)[1]))
        sheet, viewer = self.viewer(at=0, shots=shots)
        before, room = viewer.frame.geometry(), viewer.box()
        self.assertAlmostEqual(before.width() / before.height(), 2.0, delta=0.01)
        self.assertTrue(room.contains(before))
        self.later.drain()
        self.assertEqual(viewer.frame.geometry(), before)
        self.assertEqual(viewer.picture_rect(), before, "its own shape from the start: no bars, no jump")
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        other = viewer.frame.geometry()
        self.assertAlmostEqual(other.width() / other.height(), 16 / 9, delta=0.01, msg="no size sent: 16:9")

    def test_the_frame_is_never_more_pixels_than_steam_is_asked_for(self):
        sheet, viewer = self.viewer(thumbs=False)
        with mock.patch.object(mod_gallery, "FRAME_MOST", (640, 360)):
            frame = viewer.frame_rect()
        self.assertEqual((frame.width(), frame.height()), (640, 360))
        self.assertLessEqual((frame.center() - viewer.box().center()).manhattanLength(), 1)
        self.assertEqual(mod_gallery.FRAME_MOST, mod_pictures.FULL_BOXES[0])

    def test_a_press_in_the_frame_keeps_the_viewer_and_one_beside_it_closes(self):
        self.steam.data = png(600, 900)   # bars left and right of it
        sheet, viewer = self.viewer(3, 0)
        self.later.drain()
        frame, where = viewer.frame.geometry(), viewer.picture_rect()
        self.assertLess(where.width(), frame.width())
        QTest.mouseClick(viewer, Qt.MouseButton.LeftButton, pos=QPoint(frame.left() + 4, frame.center().y()))
        self.assertIs(sheet.viewer, viewer, "a bar is the frame's")
        QTest.mouseClick(viewer, Qt.MouseButton.LeftButton, pos=QPoint(frame.left() - 4, frame.center().y()))
        self.assertIsNone(sheet.viewer)

    # The pictures before and after, ahead -----------------------------------------------------------------------
    def held(self):
        return [key[1][1] for key in self.real.viewer]

    def test_the_neighbours_are_fetched_ahead_and_a_step_shows_at_once(self):
        sheet, viewer = self.viewer(8, 2)
        thumbs = len(self.shots())
        self.assertEqual(self.shots()[thumbs:], [], "nothing on the UI thread")
        self.later.drain()
        shot = urls(8)
        self.assertEqual(sorted(self.shots()[thumbs:]), [shot[1], shot[2], shot[3]], "the one on show and both beside")
        self.assertTrue(all(not on_ui for _url, on_ui in self.steam.asked))
        self.assertEqual(sorted(self.held()), [shot[1], shot[2], shot[3]])
        self.assertEqual(self.held()[-1], shot[2], "the one on show is the last the store would drop")
        before = viewer.frame.geometry()
        pump(lambda: viewer.frame.alpha >= 1.0, 3.0)
        for step, (control, number) in enumerate(((viewer.next_button, 3), (viewer.next_button, 4),
                                                  (viewer.previous_button, 3), (viewer.previous_button, 2))):
            with self.subTest(step=step):
                self.assertEqual(self.later.waiting, [])
                QTest.mouseClick(control, Qt.MouseButton.LeftButton)
                self.assertEqual(viewer.counter.text(), f"{number + 1} / 8")
                self.assertIsInstance(viewer.pixmap, QPixmap, "there at once: it was fetched ahead")
                self.assertIs(viewer.frame.full, viewer.pixmap)
                self.assertEqual(viewer.frame.alpha, 1.0, "no fade")
                self.assertFalse(viewer.frame.slow.isActive(), "and no loading sign")
                self.assertEqual(viewer.frame.geometry(), before)
                self.assertEqual(viewer.picture_rect(), before)
                self.assertLessEqual(len(self.later.waiting), 1, "only the new neighbour is asked for")
                self.later.drain()
                near = [shot[number - 1], shot[number], shot[number + 1]]
                self.assertEqual(sorted(self.held()), near)
                self.assertEqual(self.held()[-1], shot[number])
        large = self.shots()[thumbs:]
        self.assertEqual(len(large), len(set(large)), "no picture was downloaded twice")

    def test_a_neighbour_of_another_shape_is_fetched_at_its_own_size(self):
        """A square picture beside a 16:9 one was fetched ahead at the wide one's size, so the step asked again."""
        shapes = ((1920, 1080), (1000, 1000), (1920, 1080), (600, 1200))
        sheet, viewer = self.viewer(shots=tuple(Preview(shot.url, *shape)
                                                for shot, shape in zip(previews(4), shapes)), at=0)
        self.later.drain()
        for number in (1, 2, 3, 0):
            with self.subTest(picture=number):
                QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
                self.assertEqual(viewer.index, number)
                self.assertIsInstance(viewer.pixmap, QPixmap, "there at once")
                self.assertEqual(viewer.frame.alpha, 1.0)
                self.later.drain()

    def test_fetching_ahead_stays_within_the_viewers_store(self):
        sheet, viewer = self.viewer(8, 0)
        self.later.drain()
        shot = urls(8)
        self.assertEqual(sorted(self.held()), sorted([shot[7], shot[0], shot[1]]), "it wraps: the last one too")
        for _ in range(8):
            QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
            self.later.drain()
            self.assertLessEqual(len(self.real.viewer), mod_pictures.VIEWER_KEPT)
            self.assertLessEqual(self.real.viewer_bytes(), mod_pictures.VIEWER_BYTES)
            self.assertIn(urls(8)[viewer.index], self.held())
        self.assertEqual((mod_pictures.VIEWER_KEPT, mod_pictures.VIEWER_BYTES), (3, 40 * 1024 ** 2))
        self.assertEqual([key for key in self.real.pixmaps if isinstance(key[1], tuple) and key[1][4]], [],
                         "none among the logos")

    def test_two_pictures_and_one_ask_for_no_picture_twice(self):
        sheet, viewer = self.viewer(2, 0)
        thumbs = len(self.shots())
        self.later.drain()
        self.assertEqual(sorted(self.shots()[thumbs:]), urls(2))
        sheet.close_sheet()
        self.real = mod_pictures.Pictures(Path(tempfile.mkdtemp()), fetch=self.steam, read_later=self.later)
        self.steam.asked.clear()
        sheet, viewer = self.viewer(1, 0)
        self.later.drain()
        self.assertEqual(self.shots(), urls(1) * 2, "its thumbnail and itself: there is no neighbour")

    def test_stepping_onto_a_picture_still_being_fetched_ahead_shows_it_when_it_arrives(self):
        sheet, viewer = self.viewer(8, 2)
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)   # its download is under way
        self.assertIsNone(viewer.pixmap)
        self.later.drain()
        self.assertIsInstance(viewer.pixmap, QPixmap)
        self.assertEqual(viewer.note.text(), "")
        self.assertEqual(self.shots().count(urls(8)[3]), 2, "its thumbnail, and one download of the large one")

    def test_a_neighbour_that_fails_says_nothing_until_it_is_the_one_on_show(self):
        sheet, viewer = self.viewer(3, 0)
        self.later.drain(self.FULL, most=1)   # the one on show arrives
        self.steam.fail = True
        self.later.drain()
        self.assertEqual(viewer.note.text(), "")
        self.assertIsInstance(viewer.pixmap, QPixmap)
        QTest.mouseClick(viewer.next_button, Qt.MouseButton.LeftButton)
        self.later.drain()
        self.assertEqual(viewer.note.text(), mod_gallery.BROKEN)
        self.assertEqual(viewer.frame.geometry(), viewer.frame_rect())

    def test_a_resize_places_the_frame_at_once_and_loads_at_that_size(self):
        sheet, viewer = self.viewer(3, 0)
        self.later.drain()
        self.host.resize(self.host.width() - 200, self.host.height() - 120)
        APP.processEvents()
        frame = viewer.frame.geometry()
        self.assertEqual(frame, viewer.frame_rect())
        self.assertTrue(viewer.box().contains(frame))
        self.assertTrue(pump(lambda: bool(self.later.waiting), 3.0), "the picture is asked for at the new size")
        self.later.drain()
        self.assertEqual(viewer.frame.geometry(), frame)
        self.assertEqual(viewer.picture_rect(), frame)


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

    def test_the_viewer_opening_fading_and_stepping_holds_no_frame_longer_than_8_ms(self):
        self.stepped(0.05, 1)

    def test_the_loading_sign_turning_holds_no_frame_longer_than_8_ms(self):
        self.assertGreaterEqual(self.stepped(0.5, 3), 4, "opened, and each step onto a picture not fetched yet")

    def stepped(self, delay, by):
        """Opens the viewer and steps four times, ``by`` pictures each; how often the loading sign came."""
        from PySide6.QtCore import QEventLoop, QTimer
        from sharever_connect.frame_watchdog import FrameWatchdog
        apply_theme(APP)
        steam = SlowSteam(delay)
        steam.data = png(1920, 1080)
        pictures = mod_pictures.Pictures(Path(tempfile.mkdtemp()), fetch=steam, read_later=background.read_later)
        host = QWidget()
        host.resize(1280, 800)
        self.addCleanup(host.deleteLater)
        host.show()
        small = QPixmap(128, 72)
        warm = mod_gallery.PictureFrame(host)   # the first fade of a run makes the clock: not what is measured
        warm.setGeometry(0, 0, 64, 36)
        warm.show()
        warm.ring.show()
        pump(lambda: False, 0.05)
        warm.show_full(small, fade=True)
        pump(lambda: warm.alpha >= 1.0, 1.0)
        warm.deleteLater()
        pump(lambda: False, 0.3)
        import gc
        gc.collect()
        dog = FrameWatchdog(APP, lambda: True, sample=True)
        self.addCleanup(dog.close)
        made, steps, turned = [], [], []

        def make():
            made.append(mod_gallery.PreviewViewer(host, EXTINCTION, previews(20), pictures, 2))

        def settled():
            viewer = made[0] if made else None
            return (viewer is not None and viewer.pixmap is not None and viewer.frame.alpha >= 1.0
                    and all(viewer.held(near, (viewer.frame.width(), viewer.frame.height()), 1.0) is not None
                            for near in viewer.neighbours()))

        loop = QEventLoop()
        began = time.perf_counter()
        poll = QTimer()
        poll.setInterval(5)

        def tick():
            viewer = made[0] if made else None
            if viewer is not None and viewer.frame.ring.isVisible() and viewer.index not in turned:
                turned.append(viewer.index)
            if time.perf_counter() - began > 12:
                loop.quit()
            elif settled():
                if len(steps) == 4:
                    loop.quit()
                    return
                steps.append(viewer.index)
                if by > 1:
                    viewer.go(viewer.index + by)
                    return
                QApplication.sendEvent(host, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right,
                                                       Qt.KeyboardModifier.NoModifier))

        poll.timeout.connect(tick)
        poll.start()
        QTimer.singleShot(0, make)
        loop.exec()
        poll.stop()
        dog.close()
        self.assertEqual(steps, [2 + by * n for n in range(4)], "opened, the picture faded in, and four steps")
        self.assertEqual(made[0].frame.geometry(), made[0].frame_rect())
        made[0].close_viewer()
        self.assertEqual(dog.stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in dog.stalls]}")
        return len(turned)


if __name__ == "__main__":
    unittest.main()
