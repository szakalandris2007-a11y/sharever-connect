"""Round 3 design: the pointer on a world card fills that world's page ahead, so the click only shows it."""

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from sharever_connect.ark_worlds import World
from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.world_page import WorldPage
from tests import test_ui

WORLDS_6 = tuple(World(f"w{n}", "TheIsland", f"Test world {n + 1}", "x", n == 0) for n in range(6))


class WorldPageAheadTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def wait_for(self, check, seconds=2.0):
        ended = time.perf_counter() + seconds
        while not check() and time.perf_counter() < ended:
            QApplication.processEvents()
        return check()

    def worlds(self):
        window = self.make(test_ui.IDLE, worlds=WORLDS_6)
        window.guide.close_guide()
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        QApplication.processEvents()
        view = window.views[WORLDS]
        key = next(iter(view.rows_by_key()))
        return window, view, key, view.rows_by_key()[key]

    def test_the_pointer_on_a_card_fills_its_page_ahead_and_the_click_only_shows_it(self):
        window, view, key, holder = self.worlds()
        QApplication.sendEvent(holder.line, QEvent(QEvent.Type.Enter))
        page = window.views[HOSTING]
        self.assertTrue(self.wait_for(lambda: page.ready_for(key, holder)), "filled ahead")
        with patch.object(WorldPage, "fill", wraps=page.fill) as fill:
            view.select(key)
            self.assertEqual(fill.call_count, 0, "the click didn't fill it again")
        self.assertIs(page.card, holder)

    def test_leaving_the_card_first_fills_nothing(self):
        window, view, key, holder = self.worlds()
        page = window.views[HOSTING]
        QApplication.sendEvent(holder.line, QEvent(QEvent.Type.Enter))
        QApplication.sendEvent(holder.line, QEvent(QEvent.Type.Leave))
        self.wait_for(lambda: False, 0.4)
        self.assertFalse(page.ready_for(key, holder))
        with patch.object(WorldPage, "fill", wraps=page.fill) as fill:
            view.select(key)
            self.assertEqual(fill.call_count, 1, "the click fills it as before")


if __name__ == "__main__":
    unittest.main()
