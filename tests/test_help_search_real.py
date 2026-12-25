"""Help search the way a player uses it (21 Dec, the owner: typing "friend" left empty bars; Enter flashed the
results and they vanished). The real page in the real window, keys typed one by one, the real debounce, and
an engine whose help search answers on another thread a moment later, as sharever.app does."""

import threading
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest

from sharever_connect.views import help_api
from sharever_connect.views.common import HELP
from tests import test_ui

REPLY = {"results": [{"id": "friends", "title": "Play with friends", "snippet": "Add a friend by username.",
                      "url": "https://sharever.app/help/friends"}]}


class SlowEngine(QObject):
    """HostingJobs' help search: answers on a worker thread after ``delay`` s, back on the UI thread."""

    answered = Signal(object, object)

    def __init__(self, delay=0.3, reply=REPLY):
        super().__init__()
        self.delay, self.reply, self.asked = delay, reply, []
        self.answered.connect(lambda callback, doc: callback(200, doc), Qt.ConnectionType.QueuedConnection)

    def search(self, query, callback):
        self.asked.append(query)

        def run():
            time.sleep(self.delay)
            self.answered.emit(callback, self.reply)
        threading.Thread(target=run, daemon=True).start()
        return True

    def ask(self, *args):
        return False


class HelpSearchRealTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def page(self, engine):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HELP)
        window.page_enter.tween.finish()
        page = window.views[HELP]
        page.backend.hosting = engine
        for _ in range(6):
            self.app.processEvents()
        return window, page

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            QTest.qWait(10)

    def shown_titles(self, page):
        return [row.title.text() for row in page.result_rows if row.isVisibleTo(page)]

    def assert_real_rows(self, page):
        self.assertTrue(page.results_card.isVisibleTo(page), "the results card is shown")
        self.assertTrue(page.result_rows, "it has rows")
        for row in page.result_rows:
            self.assertTrue(row.title.text(), "every row has its words")
            self.assertGreater(row.height(), 20)
            self.assertGreater(row.title.width(), 20)
            self.assertTrue(row.isVisibleTo(page))

    def test_typing_shows_rows_with_words_and_they_stay(self):
        engine = SlowEngine()
        _window, page = self.page(engine)
        page.search.setFocus()
        QTest.keyClicks(page.search, "zzzqqq")
        self.wait(1.2)   # debounce + the site's answer
        self.assertEqual(engine.asked[-1], "zzzqqq")
        self.assert_real_rows(page)
        titles = self.shown_titles(page)
        self.assertIn("Play with friends", titles)
        self.wait(1.0)
        self.assertEqual(self.shown_titles(page), titles, "nothing goes away by itself")

    def test_enter_keeps_the_results(self):
        engine = SlowEngine()
        _window, page = self.page(engine)
        page.search.setFocus()
        QTest.keyClicks(page.search, "zzzqqq")
        self.wait(1.2)
        before = self.shown_titles(page)
        self.assertIn("Play with friends", before)
        QTest.keyClick(page.search, Qt.Key.Key_Return)
        for _ in range(30):   # every moment after Enter, not just the end
            self.app.processEvents()
            QTest.qWait(20)
            self.assertIn("Play with friends", self.shown_titles(page), "Enter never clears the list")
        self.assertEqual(self.shown_titles(page), before)

    def test_enter_before_the_debounce_runs_once_and_shows_results(self):
        engine = SlowEngine()
        _window, page = self.page(engine)
        page.search.setFocus()
        QTest.keyClicks(page.search, "zzzqqq")
        QTest.keyClick(page.search, Qt.Key.Key_Return)
        self.wait(1.2)
        self.assertEqual(engine.asked, ["zzzqqq"], "one search, not two")
        self.assertIn("Play with friends", self.shown_titles(page))

    def test_a_site_that_never_answers_still_shows_connects_own_answer(self):
        engine = SlowEngine(delay=30)
        _window, page = self.page(engine)
        page.search.setFocus()
        QTest.keyClicks(page.search, "friend")
        self.wait(0.9)
        self.assert_real_rows(page)
        self.assertIn("Invite friends", self.shown_titles(page))
        self.assertEqual(engine.asked, [], "Connect knows it itself")

    def test_a_site_answer_with_nothing_says_so_and_keeps_connects_own(self):
        engine = SlowEngine(reply={"results": []})
        _window, page = self.page(engine)
        page.search.setFocus()
        QTest.keyClicks(page.search, "zzzzqqq")
        self.wait(1.2)
        self.assertTrue(page.results_card.isVisibleTo(page))
        self.assertTrue(page.empty.isVisibleTo(page), "No results, said plainly")


class AskPanelTests(HelpSearchRealTests):
    """Ask Sharever Help (21 Dec, the owner: the panel's parts were drawn on top of each other)."""

    def parts(self, page):
        return {"question": page.question, "counter": page.counter, "back": page.close_button, "send": page.send,
                "title": page.ask_title}

    def assert_apart(self, page, label):
        from PySide6.QtCore import QRect
        rects = {}
        for name, widget in self.parts(page).items():
            if widget.isVisibleTo(page):
                top_left = widget.mapTo(page.ask_box, widget.rect().topLeft())
                rects[name] = QRect(top_left, widget.size())
        names = sorted(rects)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if {a, b} in ({"back", "send"},):
                    continue   # side by side on one line: checked below
                overlap = rects[a].intersected(rects[b])
                self.assertTrue(overlap.isEmpty() or overlap.height() <= 0,
                                f"{label}: {a} {rects[a].getRect()} and {b} {rects[b].getRect()} overlap")
        for a, b in (("back", "send"),):
            if a in rects and b in rects:
                self.assertTrue(rects[a].intersected(rects[b]).isEmpty(), f"{label}: {a} and {b} overlap")
        for name, rect in rects.items():
            self.assertTrue(page.ask_box.rect().contains(rect), f"{label}: {name} sticks out of the panel")

    def test_the_ask_panel_lays_out_apart_at_every_size(self):
        from unittest.mock import PropertyMock, patch
        from sharever_connect.views.help import HelpView
        linked = patch.object(HelpView, "linked", new_callable=PropertyMock, return_value=True)
        linked.start()
        self.addCleanup(linked.stop)
        engine = SlowEngine()
        for width, height in ((1360, 900), (1000, 700), (820, 600), (1920, 1080)):
            with self.subTest(size=(width, height)):
                window, page = self.page(engine)
                window.resize(width, height)
                self.wait(0.3)
                # One field (build18): the follow-up panel opens once there's an answer.
                from sharever_connect.views.help_api import Answer
                page.add_answer(Answer("How do I add a friend?", "Open Friends.", "faq"))
                page.ask_closed = False
                page.refresh()
                page.open_ask()
                self.wait(1.2)   # the panel opens and the page glides to it
                self.assertTrue(page.ask_box.isVisibleTo(page))
                self.assert_apart(page, f"{width}x{height}")
                self.assertGreaterEqual(page.ask_box.height(), page.ask_box.sizeHint().height() - 1)
                page.question.setPlainText("How do I add a friend?")
                self.wait(0.2)
                self.assert_apart(page, f"{width}x{height} typed")
                window.hide()
