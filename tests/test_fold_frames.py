"""Every frame of every fold is what the window would draw fresh (build14 feedback, the owner's video of Diagnostics:
"Van egy ilyen ugrálós bug lenyitáskor"): no stale or doubled drawing, the cards below move as one piece in
small even steps with no snap at either end, also when a fold is turned round mid-way. And the Diagnostics page
never makes a moving fold wait: its checks read nothing slow on the UI thread and read again only once the
motion ends. Offscreen, where the screen's picture is the window's own backing store."""

import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEventLoop, QPoint, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from sharever_connect import components, frame_clock
from sharever_connect.components import Collapsible, FoldCard
from sharever_connect.views import common as V
from sharever_connect.views import diagnostics
from tests import test_ui


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def every_frame(clock):
    """Big motion steps on every display frame, as these tests say. Setting ``big_every`` alone didn't hold: the
    clock picks it again when a motion starts, from what big frames cost earlier in this process at this window
    size (the dearest of the last runs). In the release gate one slow page fade of an earlier test at 1360 x 900
    (the widgets test_add_needs left on screen, deleted only then) paced a fold every third refresh, and World ·
    Settings · Breeding turned round in one jump: "a snap [59, -59]" (22 Dec). What the steps here cost doesn't
    stay in the clock either."""
    return mock.patch.multiple(clock, big_every=1, flush_ms=0.0, seen={})


UNPAINTED = QColor(255, 0, 255)   # under every fresh render: no page is this pink, so a pixel left unpainted shows


def rounding(p, q):
    return all(abs((p >> bits & 255) - (q >> bits & 255)) <= 1 for bits in (0, 8, 16))


def differing(a, b, step=2):
    """How many pixels (every ``step``-th, on every ``step``-th row) differ between two RGB32 images. One level of a
    colour is rounding (a button's gradient drawn at another scroll place), not something seen."""
    if a == b:   # the usual case, compared in C++: no pixel walk
        return 0
    width, height = min(a.width(), b.width()), min(a.height(), b.height())
    bits_a, bits_b = memoryview(a.constBits()).cast("I"), memoryview(b.constBits()).cast("I")
    line_a, line_b = a.bytesPerLine() // 4, b.bytesPerLine() // 4
    count = 0
    for y in range(0, height, step):
        row_a = bits_a[y * line_a:y * line_a + width]
        row_b = bits_b[y * line_b:y * line_b + width]
        if row_a != row_b:   # rows compared whole first: a 4K frame with a small change stays fast
            count += sum(1 for p, q in zip(row_a[::step], row_b[::step]) if p != q and not rounding(p, q))
    return count


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] == "offscreen", "offscreen Qt only")
class FoldFrameTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        # A blinking text cursor (Help's search field has the focus) would differ between two pictures of the
        # same state: no blinking while frames are compared.
        flash = QApplication.cursorFlashTime()
        QApplication.setCursorFlashTime(0)
        self.addCleanup(QApplication.setCursorFlashTime, flash)

    def window(self, size=(1360, 900)):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.tour.hide()
        window.resize(*size)
        window.can_save = False
        window.show()
        wait(300)
        return window

    def step(self, window, toggle, below=None, rapid=False, at_end=None):
        """One fold on a held clock, one display frame (240 Hz) at a time; after each step the window is painted and
        flushed, then what is on screen is compared with a fresh render of the same state. Returns (stale pixels
        per frame, the y of ``below`` at each step)."""
        screen = window.windowHandle().screen()
        clock = frame_clock.clock()
        held = [frame_clock.FrameClock.now()]
        stale, ys = [], [below.mapTo(window, QPoint(0, 0)).y()] if below is not None else []
        # The fresh render of each step is drawn into one picture, as window.grab() draws it into a new one
        # (the same pixels, every one of them, and painted over the colour below first: a pixel the window
        # left out would differ). A new 2560 x 1440 picture for each of 12 000 steps was 3 ms of every 17.
        ratio = window.devicePixelRatioF()
        fresh = QImage(window.size() * ratio, QImage.Format.Format_RGB32)
        fresh.setDevicePixelRatio(ratio)
        with mock.patch.object(frame_clock.FrameClock, "now", staticmethod(lambda: held[0])), every_frame(clock):
            toggle()
            frames = 0
            while clock.running and frames < 400:
                clock.timer.stop()
                held[0] += 1000.0 / 240
                if at_end is not None and len(clock.running) == 1 and frames > 4:
                    at_end()
                clock._tick(held[0], held[0])
                QApplication.sendPostedEvents(None, 0)
                QApplication.processEvents()
                frames += 1
                shown = screen.grabWindow(window.winId()).toImage().convertToFormat(QImage.Format.Format_RGB32)
                fresh.fill(UNPAINTED)
                window.render(fresh)
                stale.append(differing(shown, fresh))
                if below is not None:
                    y = below.mapTo(window, QPoint(0, 0)).y()
                    if y != ys[-1]:
                        ys.append(y)
                if rapid and frames == 12:
                    toggle()
        QApplication.processEvents()
        return stale, ys

    def check_moves(self, label, stale, ys, rapid=False):
        self.assertTrue(stale, f"{label}: it moved")
        self.assertEqual(max(stale), 0, f"{label}: a frame on screen isn't what the window draws: {stale}")
        steps = [b - a for a, b in zip(ys, ys[1:])]
        if len(steps) < 2:
            return
        travel = max(abs(y - ys[0]) for y in ys) or 1
        turns = sum(1 for a, b in zip(steps, steps[1:]) if a * b < 0)
        self.assertLessEqual(turns, 1 if rapid else 0, f"{label}: back and forth {steps}")
        self.assertLessEqual(max(abs(s) for s in steps), max(travel / 2, 40), f"{label}: a snap {steps}")

    @staticmethod
    def below(fold):
        parent = fold.parentWidget()
        layout = parent.layout() if parent is not None else None
        if layout is None:
            return None
        for index in range(layout.indexOf(fold) + 1, layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is not None and widget.isVisible():
                return widget
        return None

    def run_folds(self, window, place, view):
        folds = [c for c in view.findChildren(components.QWidget)
                 if isinstance(c, (FoldCard, Collapsible, components.AccordionRow)) and c.isVisible()
                 and c.header.isVisible()][:3]
        for index, fold in enumerate(folds):
            click = fold.header.click if isinstance(fold, Collapsible) else fold.header.clicked.emit
            for run in ("first", "back", "rapid"):
                pictured = []

                def toggle(click=click, fold=fold):
                    click()
                    pictured.append(getattr(fold, "_shot", None) is not None)

                stale, ys = self.step(window, toggle, self.below(fold), rapid=run == "rapid")
                # A fold drawn from pictures (FoldShot) covers the page below it while it moves and lays the real
                # page out once, under the picture: only what is on screen counts there.
                self.check_moves(f"{place}[{index}] {run}", stale, [] if pictured and pictured[0] else ys,
                                 rapid=run == "rapid")
        return len(folds)

    def test_diagnostics_folds_move_in_one_piece_with_nothing_stale(self):
        window = self.window()
        window.open_view(V.DIAGNOSTICS)
        window.page_enter.tween.finish()
        wait(400)
        self.assertEqual(self.run_folds(window, "diagnostics", window.views[V.DIAGNOSTICS]), 2)

    def test_every_fold_in_the_app_draws_fresh_frames(self):
        from tests.test_world_page_ahead import WORLDS_6
        for size in ((1360, 900), (2560, 1440)):
            window = self.make(test_ui.IDLE, worlds=WORLDS_6)
            window.guide.close_guide()
            window.tour.hide()
            window.can_save = False
            window.resize(*size)
            window.show()
            wait(300)
            count = 0
            for page in ("HELP", "SUPPORT", "NEW_WORLD", "WORLDS"):
                window.open_view(getattr(V, page))
                window.page_enter.tween.finish()
                wait(400)
                count += self.run_folds(window, f"{size} {page}", window.views[getattr(V, page)])
            settings = window.views[V.SETTINGS]
            window.open_view(V.SETTINGS)
            window.page_enter.tween.finish()
            for key in list(settings.section_pages):
                settings.open_section(key)
                wait(400)
                count += self.run_folds(window, f"{size} settings/{key}", settings)
                settings.close_section()
                wait(300)
            worlds = window.views[V.WORLDS]
            window.open_view(V.WORLDS)
            window.page_enter.tween.finish()
            worlds.select(next(iter(worlds.rows_by_key())))
            wait(500)
            world = window.views[V.HOSTING]
            for tab in list(world.tab_buttons):
                world.show_tab(tab)
                wait(400)
                count += self.run_folds(window, f"{size} world/{tab}", world)
            self.assertGreaterEqual(count, 8, "the folds were found")
            window.close()
            self.retire(window)   # deleted now: the next window doesn't run alongside it

    def test_the_sidebar_fold_has_no_stale_frame_and_lands_where_the_page_is(self):
        for size in ((1360, 900), (2560, 1440)):
            window = self.window(size)
            window.open_view(V.HOME)
            window.page_enter.tween.finish()
            wait(300)
            from sharever_connect.pages import Page
            page = next(p for p in window.views[V.HOME].findChildren(Page) if p.isVisible())

            def column():   # where the page's content column starts, in the window
                return page.mapTo(window, QPoint(0, 0)).x() + page.layout().contentsMargins().left()

            for run in ("fold", "unfold", "rapid"):
                landing = []
                offset = column() - window.stack.mapTo(window, QPoint(0, 0)).x()   # the column inside the picture

                def at_end():   # the cover's last picture: where its column is on screen
                    cover = window.fold_cover
                    if cover is not None:
                        corner = cover.mapTo(window, QPoint(0, 0)).x()
                        landing.append(corner + (cover.shift() if getattr(cover, "shift", None) else 0) + offset)

                stale, _ = self.step(window, window.toggle_sidebar, rapid=run == "rapid", at_end=at_end)
                self.assertEqual(max(stale), 0, f"{size} sidebar {run}: stale frames {stale}")
                if landing and run != "rapid":
                    wait(100)
                    self.assertLessEqual(abs(landing[-1] - column()), 6, f"{size} sidebar {run}: the page jumped at the end")
            window.close()
            self.retire(window)   # deleted now: the next window doesn't run alongside it

    def test_a_change_elsewhere_waits_for_the_fold_to_land(self):
        window = self.window()
        window.open_view(V.DIAGNOSTICS)
        wait(600)
        view = window.views[V.DIAGNOSTICS]
        calls = []
        with mock.patch.object(view, "refresh", side_effect=lambda *_: calls.append(time.perf_counter())):
            view.all_checks.header.clicked.emit()
            self.assertTrue(view.all_checks.motion.running or view.all_checks._shot is not None)
            view.refresh_soon()   # what a hosting or connection change does
            self.assertEqual(calls, [], "not while the fold moves")
            wait(900)
            self.assertEqual(len(calls), 1, "once it has landed")

    def test_a_hidden_page_reads_again_only_when_it_shows(self):
        window = self.window()
        window.open_view(V.DIAGNOSTICS)
        wait(300)
        view = window.views[V.DIAGNOSTICS]
        window.open_view(V.HOME)
        wait(300)
        with mock.patch.object(view, "refresh") as refresh:
            view.refresh_soon()
            view.refresh_soon()
            self.assertFalse(refresh.called, "nobody sees it: nothing read")
            window.open_view(V.DIAGNOSTICS)
            wait(500)
            self.assertGreaterEqual(refresh.call_count, 1, "it reads again when it shows")


def row_shift(frame, settled, y, x0, limit):
    """The horizontal move (device pixels) that makes row ``y`` of ``frame`` from ``x0`` on equal to ``settled``'s
    row, or None: a picture that is only slid, never scaled or laid out again, has one."""
    width = min(frame.width(), settled.width())
    bits_f, bits_s = memoryview(frame.constBits()).cast("I"), memoryview(settled.constBits()).cast("I")
    line_f, line_s = frame.bytesPerLine() // 4, settled.bytesPerLine() // 4
    row_f = bits_f[y * line_f:y * line_f + width]
    row_s = bits_s[y * line_s:y * line_s + width]
    for dx in sorted(range(-limit, limit + 1), key=abs):
        lo, hi = max(x0, x0 + dx), min(width, width + dx)   # frame[x] is settled[x - dx], both inside
        if hi - lo < width // 3:
            continue
        if row_f[lo:hi] == row_s[lo - dx:hi - dx]:
            return dx
    return None


class SidebarFoldPictureTests(FoldFrameTests):
    """The sidebar fold slides one picture of the page as it will stay (build16, the owner's 4K video: the page shrank
    to two thirds and grew back, then jumped at the end; the search bar shrank with the fold). Every frame is the
    settled page moved sideways, never scaled or laid out at another width; the last frame is the settled page; the
    top search keeps its width. In this process at 100 %; at 150 % on a 4K screen in a child process."""

    locals().update({n: None for n in dir(FoldFrameTests) if n.startswith("test_")})

    def check_sidebar(self, size, view=V.HOME):
        window = self.window(size)
        window.open_view(view)
        window.page_enter.tween.finish()
        wait(300)
        clock = frame_clock.clock()
        ratio = window.devicePixelRatioF()
        from sharever_connect.theme import TOKENS
        x0 = round((TOKENS["desktop"]["sidebar"] + 40) * ratio)   # right of the widest sidebar: only the page
        limit = round(TOKENS["desktop"]["sidebar"] * ratio)
        for run in ("fold", "unfold"):
            frames, searches = [], []
            held = [frame_clock.FrameClock.now()]
            with mock.patch.object(frame_clock.FrameClock, "now", staticmethod(lambda: held[0])), every_frame(clock):
                window.toggle_sidebar()
                steps = 0
                while clock.running and steps < 400:
                    clock.timer.stop()
                    held[0] += 1000.0 / 240
                    clock._tick(held[0], held[0])
                    QApplication.sendPostedEvents(None, 0)
                    QApplication.processEvents()
                    steps += 1
                    if window.fold_cover is not None:
                        frames.append(window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32))
                    search = window.search_field
                    searches.append((search.width(), window.width() - search.mapTo(window, QPoint(0, 0)).x()))
            wait(200)
            settled = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
            label = f"{size} @{ratio:g} {run}"
            self.assertGreater(len(frames), 10, f"{label}: the page slid as a picture")
            self.assertEqual(len(set(searches)), 1, f"{label}: the search bar kept its width and place: {set(searches)}")
            top = window.stack.mapTo(window, QPoint(0, 0)).y()
            rows = [round((top + window.stack.height() * f) * ratio) for f in (0.08, 0.15, 0.3)]
            rows = [y for y in rows if len(set(settled.copy(x0, y, settled.width() - x0, 1).constBits())) > 8]
            self.assertTrue(rows, f"{label}: rows with page content to compare")
            for index in sorted({0, len(frames) // 2, len(frames) - 1}):
                frame = frames[index]
                for y in rows:
                    self.assertIsNotNone(row_shift(frame, settled, y, x0, limit),
                                         f"{label} frame {index}: row {y} is not the settled page slid (scaled?)")
            last = frames[-1]
            for y in rows:
                self.assertEqual(row_shift(last, settled, y, x0, 0), 0, f"{label}: the last frame is the page as it stays")
        window.close()
        self.retire(window)   # deleted now: the next window doesn't run alongside it

    def test_the_sidebar_fold_slides_the_settled_page_unscaled(self):
        for size in ((1920, 1040), (2560, 1392)):
            self.check_sidebar(size)

    def test_the_sidebar_fold_at_150_percent_on_a_4k_screen(self):
        if os.environ.get("SHAREVER_FOLD_CHILD"):
            self.check_sidebar((2560, 1392))
            return
        import subprocess
        import sys
        import tempfile
        folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        screen = os.path.join(folder, "screen.json")
        with open(screen, "w", encoding="utf-8") as handle:
            handle.write('{"screens": [{"name": "4K", "x": 0, "y": 0, "width": 3840, "height": 2160, '
                         '"logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}')
        # Qt splits the platform options at ":": the file goes by a path relative to here, without a drive.
        env = dict(os.environ, SHAREVER_FOLD_CHILD="1", QT_SCALE_FACTOR="1.5",
                   QT_QPA_PLATFORM="offscreen:configfile=" + os.path.relpath(screen).replace(os.sep, "/"))
        child = subprocess.run([sys.executable, "-m", "unittest",
                                "tests.test_fold_frames.SidebarFoldPictureTests.test_the_sidebar_fold_at_150_percent_on_a_4k_screen"],
                               env=env, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
        self.assertEqual(child.returncode, 0, child.stderr[-3000:])
        self.assertIn("OK", child.stderr)
        self.assertNotIn("skipped", child.stderr, "the 4K check really ran")

    def test_the_fold_picture_keeps_its_size_at_any_pixel_ratio(self):
        from PySide6.QtGui import QColor, QPixmap
        picture = QPixmap(300, 200)
        picture.setDevicePixelRatio(1.5)
        picture.fill(QColor("#123456"))
        flat = components.FoldCover.flat(picture)
        image = flat.toImage()
        self.assertEqual((image.width(), image.height()), (300, 200))
        self.assertEqual(flat.devicePixelRatio(), 1.5)
        self.assertEqual(image.pixelColor(299, 199).name(), "#123456", "drawn at full size, not two thirds")


class SlowSourcesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_network_row_never_waits_for_netd(self):
        def slow():
            time.sleep(0.5)
            return {"version": "0.4.9", "api": 9}

        supervisor = SimpleNamespace(state="running", error=None, recoveries=[], status=slow,
                                     status_cached=lambda: {"version": "0.4.9", "api": 9})
        ctx = SimpleNamespace(crew=SimpleNamespace(sender=SimpleNamespace(
            transport=SimpleNamespace(link=SimpleNamespace(supervisor=supervisor)))))
        started = time.perf_counter()
        row = diagnostics.network_check(ctx)
        self.assertLess(time.perf_counter() - started, 0.1, "the last answer, not a wait")
        self.assertEqual(row[0], "Sharever Network")

    def test_counting_the_saves_happens_off_the_ui_thread(self):
        threads = []

        def slow_count(_ctx):
            threads.append(threading.current_thread() is threading.main_thread())
            time.sleep(0.3)
            return ("Saves and backups", "1 GB in total", "success")

        view = SimpleNamespace(ctx=None, _counted=SimpleNamespace(emit=lambda result: got.append(result)))
        got = []
        with mock.patch.object(diagnostics, "storage_line", slow_count):
            started = time.perf_counter()
            first = diagnostics.DiagnosticsView.storage_check(view, now=0.0)
            self.assertLess(time.perf_counter() - started, 0.1, "the page never waits for the count")
            self.assertIsNone(first, "nothing counted yet")
            deadline = time.monotonic() + 3
            while not got and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(threads, [False])
        self.assertEqual(got, [("Saves and backups", "1 GB in total", "success")])


if __name__ == "__main__":
    unittest.main()
