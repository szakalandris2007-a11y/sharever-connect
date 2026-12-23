"""Hosting (redesign phase 4): the running world as one sentence, and the live numbers beside the server's state
in a wide window."""
import time
from dataclasses import replace

from sharever_connect.pages import WIDE_PAGE
from sharever_connect.views.common import HOSTING
from tests import test_ui


class HostingPageTests(test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def page(self, evidence, width, height):
        window = self.make(evidence)
        window.resize(width, height)
        window.open_view(HOSTING)
        for _ in range(6):
            self.app.processEvents()
        return window, window.views[HOSTING]

    def test_the_subtitle_reads_as_one_sentence(self):
        # its own save time: the shared LIVE's ages while a long run goes on
        window, page = self.page(replace(test_ui.LIVE, saved_at=time.time() - 240), 1280, 820)
        self.assertEqual(page.subtitle.text(), "The Island · Running on this PC · 3 players · saved 4 min ago")
        self.assertEqual(page.last_save.text(), "")   # said once, in the subtitle

    def test_live_numbers_sit_beside_the_state_in_a_wide_window(self):
        window, page = self.page(test_ui.LIVE, 1280, 820)
        self.assertLess(page.width(), WIDE_PAGE)
        self.assertFalse(page.right.isVisible())
        self.assertTrue(page.live.isVisible())
        self.assertIs(page.players_card.parentWidget(), page.live)
        window.resize(1920, 1080)
        for _ in range(6):
            self.app.processEvents()
        self.assertTrue(page.wide)
        self.assertTrue(page.right.isVisible())
        self.assertFalse(page.live.isVisible())
        self.assertIs(page.players_card.parentWidget(), page.right)
        self.assertIs(page.resources.parentWidget(), page.right)
        self.assertGreater(page.right.x(), page.state_card.width())
        self.assertEqual(page.players_card.mapTo(page, page.players_card.rect().topLeft()).y(),
                         page.state_card.mapTo(page, page.state_card.rect().topLeft()).y())
        self.assertEqual(page.players.text(), "3")
        window.resize(1280, 820)
        for _ in range(6):
            self.app.processEvents()
        self.assertFalse(page.right.isVisible())
        self.assertIs(page.resources.parentWidget(), page.live)
        self.assertTrue(page.live.isVisible())

    def test_nothing_beside_an_idle_page(self):
        window, page = self.page(test_ui.IDLE, 1920, 1080)
        self.assertTrue(page.wide)
        self.assertFalse(page.right.isVisible())   # the idle card keeps the full width
