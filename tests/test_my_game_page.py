"""My game sits on Settings, right under the account, and the search finds each of its choices."""

from sharever_connect import overlays
from sharever_connect.views.common import SETTINGS
from sharever_connect.views.my_game import MyGame
from tests import test_ui


class MyGamePageTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_the_card_opens_the_page_and_back(self):
        window = self.make(test_ui.IDLE)
        window.open_view(SETTINGS)
        settings = window.views[SETTINGS]
        self.assertIsInstance(settings.game_page, MyGame)
        self.assertEqual(settings.links.count(), 1)
        settings.links.itemAt(0).widget().clicked.emit()
        self.assertEqual(settings.section, "game")
        self.assertTrue(settings.game_page.isVisibleTo(settings))
        self.assertTrue(settings.back_one())
        self.assertFalse(settings.game_page.isVisibleTo(settings))

    def test_the_search_finds_every_choice_and_opens_it(self):
        window = self.make(test_ui.IDLE)
        settings = window.views[SETTINGS]
        self.assertGreaterEqual(len(settings.game_page.tiles), 20)
        for tile in settings.game_page.tiles:
            with self.subTest(choice=tile.row.label):
                found = [entry for entry in overlays.find_settings(window, tile.row.label.lower())
                         if entry[1][1] == tile.row.label]
                self.assertTrue(found)
        found[0][1][4]()
        self.assertEqual((window.stack.currentIndex(), settings.section), (SETTINGS, "game"))
        self.assertIs(window.spotlight_target, tile)
