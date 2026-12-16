"""build11: "Something went wrong" over and over on any page while a world's page was open.

Worlds rebuilds its cards when a world changes; the world page kept the old card and read its deleted status
tag on every hosting change (RuntimeError at world_page.sync, 174 times in two minutes on a real PC). The page
now notices a deleted card and takes the new one, or shows the world running here when the world is gone."""

import unittest
from dataclasses import replace

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from sharever_connect import crash_guard
from sharever_connect.views.common import HOSTING, WORLDS
from tests import test_ui


class StaleCardTests(unittest.TestCase):
    def setUp(self):
        self.screens = test_ui.ScreenTests("run")
        self.screens.setUpClass()
        self.app = QApplication.instance()
        self.addCleanup(self.screens.doCleanups)

    def open_page(self):
        window = self.screens.make(test_ui.IDLE)
        self.hosting = self.screens.hosting
        window.guide.close_guide()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        key = next(k for k in view.rows_by_key() if k[0] == "local")
        view.select(key)
        return window, view, key, window.views[HOSTING]

    def rebuild(self, window, view, worlds):
        self.hosting.worlds = worlds
        view.refresh()
        for _ in range(5):
            self.app.processEvents()
        # The old card goes with deleteLater: the event loop deletes it, processEvents alone does not.
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def test_a_rebuilt_card_is_taken_and_no_error_shows(self):
        window, view, key, page = self.open_page()
        old = page.card
        errors = crash_guard.GUARD.errors
        renamed = tuple(replace(world, title=world.title + " II") if ("local", world.key) == key else world
                        for world in self.hosting.worlds)
        self.rebuild(window, view, renamed)
        self.hosting.changed.emit()   # what fired the error: any hosting change while the page was open
        self.app.processEvents()
        self.assertIsNot(page.card, old)
        self.assertIs(page.card, view.rows_by_key()[key])
        self.assertTrue(page.title.text().endswith(" II"))
        self.assertEqual(crash_guard.GUARD.errors, errors)
        page.press_main()   # the main button uses the new card too

    def test_a_world_that_went_leaves_the_page_on_the_world_running_here(self):
        window, view, key, page = self.open_page()
        errors = crash_guard.GUARD.errors
        self.rebuild(window, view, tuple(w for w in self.hosting.worlds if ("local", w.key) != key))
        self.hosting.changed.emit()
        self.app.processEvents()
        self.assertIsNone(page.card)
        self.assertEqual(page.tab, "live")
        self.assertEqual(crash_guard.GUARD.errors, errors)
