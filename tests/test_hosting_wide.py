"""The Live tab (0.5.6): how the running world does at a glance, and what can be done in it, side by side where both
fit."""

import time
from dataclasses import replace

from PySide6.QtCore import QPoint

from sharever_connect.ark_local_protocol import AdminAction
from sharever_connect.views.common import HOSTING
from sharever_connect.views.hosting import PAIR
from tests import layout_fit, test_ui


class LiveTabTests(test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def page(self, evidence, width, height, players=()):
        window = self.make(evidence)
        self.hosting.submit = lambda *a, **k: True
        self.hosting.engine.worlds = {world.key: world for world in test_ui.WORLD_LIST}
        self.asked = []

        def admin(command, done):
            self.asked.append(command.action)
            if command.action is AdminAction.PLAYERS:
                done(list(players), "")
            return True

        self.hosting.admin = admin
        window.resize(width, height)
        window.open_view(HOSTING)
        self.hosting.changed.emit()
        self.pump()
        return window, window.views[HOSTING]

    def pump(self, seconds=0.4):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    @staticmethod
    def at(widget, page):
        return widget.mapTo(page, QPoint(0, 0))

    def test_the_tiles_say_who_plays_when_it_was_saved_and_what_it_takes(self):
        # its own save time: the shared LIVE's ages while a long run goes on
        window, page = self.page(replace(test_ui.LIVE, saved_at=time.time() - 240), 1280, 820)
        self.assertIn("3", page.glance.players.value.text())
        self.assertIn("playing", page.glance.players.value.text())
        self.assertIn("4 min ago", page.glance.saved.value.text().replace("\u00a0", " "))
        self.assertIn("memory", page.glance.pc.value.text().lower())

    def test_nobody_playing_is_one_tile_and_no_card(self):
        window, page = self.page(replace(test_ui.LIVE, players=0), 1280, 820)
        self.assertEqual(page.glance.players.value.text(), "Nobody playing")
        self.assertFalse(page.roster.isVisible())
        self.assertNotIn(AdminAction.PLAYERS, self.asked, "nobody to ask about")

    def test_who_plays_comes_by_itself(self):
        players = [{"steamId": f"7656119000000000{n}", "name": name} for n, name in enumerate(("Anna", "Bea", "Csaba"))]
        window, page = self.page(test_ui.LIVE, 1280, 820, players)
        self.assertTrue(page.roster.isVisible())
        self.assertEqual([p["name"] for p in page.roster.players], ["Anna", "Bea", "Csaba"])

    def test_wild_creatures_and_time_of_day_stand_side_by_side_where_both_fit(self):
        window, page = self.page(test_ui.LIVE, 1280, 820)
        self.assertGreaterEqual(page.width(), PAIR)
        wild, sky = page.respawn, page.commands.time
        self.assertTrue(wild.isVisible() and sky.isVisible())
        self.assertEqual(self.at(wild, page).y(), self.at(sky, page).y())
        self.assertGreater(self.at(sky, page).x(), self.at(wild, page).x() + wild.width())
        window.resize(764, 640)
        self.pump(0.2)
        self.assertLess(page.width(), PAIR)
        self.assertEqual(self.at(wild, page).x(), self.at(sky, page).x())
        self.assertGreater(self.at(sky, page).y(), self.at(wild, page).y())
        window.resize(1280, 820)
        self.pump(0.2)
        self.assertEqual(self.at(wild, page).y(), self.at(sky, page).y())

    def test_nothing_is_cut_at_any_width(self):
        window, page = self.page(test_ui.LIVE, 1920, 1080, [{"steamId": "76561190000000001", "name": "Anna"}])
        for width in (1920, 1360, 1000, 900, 764):
            window.resize(width, 700)
            self.pump(0.15)
            self.assertEqual([p for p in layout_fit.problems(page) if p[0] != "spill"], [], width)

    def test_nothing_is_running(self):
        window, page = self.page(test_ui.IDLE, 1920, 1080)
        self.assertTrue(page.idle.isVisible())
        self.assertFalse(page.glance.isVisible())
        self.assertFalse(page.roster.isVisible())
