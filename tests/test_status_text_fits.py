"""What a world says while it starts is never cut off or torn apart (23 Dec, the owner: after Start the words under the
button lost their top and bottom, and the server's download line stood in 130 px of nothing)."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from sharever_connect.client_mods import MISSING, ModState
from sharever_connect.client_mods_qt import Job, WorldMods
from sharever_connect.views import web_worlds
from sharever_connect.views.card_facts import CardLine
from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.state import OFFLINE_JOIN
from tests import test_ui
from tests.test_map_art_frames import TWELVE

CHILD = "SHAREVER_STATUS_SCALE_CHILD"
ROOT = Path(__file__).resolve().parents[1]
JOINS = (web_worlds.NOT_YET_REACHED, web_worlds.HOST_AWAY, web_worlds.NO_JOIN, web_worlds.OTHER_VISIT, OFFLINE_JOIN)
SIZES = ((1707, 960), (1920, 1080), (1280, 800), (820, 620))   # his 2560x1440 at 150 % first
REASONS = (
    "Starting…",
    "Connect is getting the server ready. This can take a few minutes.",
    "Connect is downloading the server’s own copy of the mods, one after the other. The world starts by itself when "
    "they are all in, and you can cancel that under the world’s name at any time without losing what is done.",
    "The Island is running on this PC. Save and stop it first: one PC hosts one world at a time, and the save of the "
    "world that runs now has to be packed before another world’s settings go into the server’s folder. " * 2,
)


def cut(root):
    """The visible labels under ``root`` that are lower than their words need: [(words, height, needed)]."""
    found = []
    for words in root.findChildren(QLabel):
        if not words.isVisible() or not words.text() or words.pixmap() is not None and not words.pixmap().isNull():
            continue
        need = words.heightForWidth(words.width()) if words.wordWrap() else words.sizeHint().height()
        if words.height() < need - 1:
            found.append((words.text()[:60], words.height(), need))
    return found


class StatusTextFitsTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def settle(self, seconds=0.15):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    def test_the_words_under_start_show_whole_on_the_worlds_page(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.show()
        self.addCleanup(window.hide)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.settle()
        view.select(("local", "island"))
        window.page_enter.tween.finish()
        page = window.views[HOSTING]
        for size in SIZES:
            window.resize(*size)
            for reason in (*REASONS, *REVERSED):
                page.card.action.setEnabled(False)
                page.card.action.setProperty("why", reason)
                page.sync()
                self.settle(0.05)
                with self.subTest(size=size, reason=reason[:30]):
                    self.assertTrue(page.why.isVisible())
                    self.assertEqual(cut(page.banner), [])
                    self.assertLessEqual(page.why.height(), page.why.heightForWidth(page.why.width()) + 2)

    def test_why_join_is_off_shows_whole_at_every_width(self):
        """24 Dec: on a friend's PC with 0.5.2 the two lines under Join were cut at the top and the bottom."""
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.show()
        self.addCleanup(window.hide)
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.settle()
        window.views[WORLDS].select(("local", "island"))
        window.page_enter.tween.finish()
        page = window.views[HOSTING]
        action, wrapped = page.card.action, 0
        action.setText("Join")
        for size in ((window.minimumWidth(), window.minimumHeight()), (900, 640), (1100, 700), (1366, 768), (1920, 1080)):
            window.resize(*size)
            self.settle()
            for reason in JOINS:
                action.setEnabled(False)
                action.setProperty("why", reason)
                page.sync()
                self.settle(0.03)
                with self.subTest(size=size, reason=reason[:30]):
                    self.assertEqual((page.why.isVisible(), page.why.text()), (True, reason))
                    self.assertEqual(cut(page.banner), [])
                    lines = page.why.heightForWidth(page.why.width()) / page.why.fontMetrics().lineSpacing()
                    wrapped += lines > 1.5
        self.assertGreater(wrapped, 0, "at least one of them takes two lines, as on that PC")

    def test_a_card_stays_as_it_is_whatever_it_says(self):
        """0.5.6: its one line and its facts are cut with "…"; every card is the same size."""
        from sharever_connect.views.card_facts import NOTE
        window = self.make(test_ui.IDLE, worlds=TWELVE)
        window.guide.close_guide()
        window.show()
        self.addCleanup(window.hide)
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.settle()
        view = window.views[WORLDS]
        first = next(iter(view.rows_by_key().values()))
        said = first.line.findChild(CardLine)
        for size in SIZES:
            window.resize(*size)
            self.settle()
            view.card_sizer.settle()
            self.settle(0.1)
            height, = {row.line.height() for row in view.rows_by_key().values()}
            for reason in (*REASONS, *REVERSED):
                said.put(NOTE, reason)      # in place, as a live update does: nobody asks the page to fit its cards
                self.settle(0.05)
                with self.subTest(size=size, reason=reason[:30]):
                    self.assertEqual(said.toolTip() or said.shown_text(), reason, "the whole of it on hover")
                    self.assertEqual({row.line.height() for row in view.rows_by_key().values()}, {height})

    def test_the_servers_download_line_keeps_together_in_a_taller_card(self):
        from sharever_connect.views.world_overview import ModsNeeds

        class Model(QObject):
            changed = Signal()

        model = Model()
        model.sync = None
        model.server_files_ready = lambda: True
        model.should_offer = model.queued = lambda *_: False
        states = (ModState("1404697612", "Awesome SpyGlass!", 7_000_000, MISSING, None),)
        for busy in (False, True):
            job = Job("w1", ("1404697612",), total=7_000_000, kind="server") if busy else None
            model.server = lambda _world, job=job: WorldMods(states, job)
            model.world = lambda _world: WorldMods(states)
            card = QWidget()
            row = QHBoxLayout(card)
            needs = ModsNeeds(SimpleNamespace(client_mods=model), "w1", "Ragnarok", lambda: None, True)
            row.addWidget(needs)
            card.resize(460, 420)        # the card beside it is much taller
            card.show()
            self.addCleanup(card.deleteLater)
            self.settle(0.05)
            game, server = needs.play, needs.server
            self.assertLessEqual(server.mapTo(card, server.rect().topLeft()).y()
                                 - game.mapTo(card, game.rect().bottomLeft()).y(), 16)
            for line in (game, server):
                shown = sorted((w.geometry() for w in line.findChildren(QWidget)
                                if w.parent() is line and w.isVisible()), key=lambda g: g.top())
                self.assertGreaterEqual(len(shown), 2)
                for above, below in zip(shown, shown[1:]):
                    self.assertLessEqual(below.top() - above.bottom(), 16, "no hole between the words")
                self.assertLessEqual(line.status.height(), line.status.heightForWidth(line.status.width()) + 4)
            self.assertEqual(cut(card), [])
            card.hide()


REVERSED = tuple(reversed(REASONS))


@unittest.skipIf(os.environ.get(CHILD), "the child process of a scale")
class Scales(unittest.TestCase):
    def test_why_join_is_off_at_125_150_and_200_percent(self):
        name = "tests.test_status_text_fits.StatusTextFitsTests.test_why_join_is_off_shows_whole_at_every_width"
        for scale in ("1.25", "1.5", "2"):
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale, CHILD: "1",
                   "QT_SCALE_FACTOR_ROUNDING_POLICY": "PassThrough", "PYTHONIOENCODING": "utf-8"}
            run = subprocess.run([sys.executable, "-m", "unittest", name], cwd=ROOT, env=env, timeout=240,
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace")
            self.assertEqual(run.returncode, 0, f"at {scale}: {run.stderr[-3000:]}")
            self.assertIn("Ran 1 test", run.stderr)
