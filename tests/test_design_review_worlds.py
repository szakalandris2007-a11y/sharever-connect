"""Design review of round3 (15 Dec): the Worlds cards' meta lines, bordered state pill and counted eyebrow, and
the sidebar footer's username."""

from PySide6.QtWidgets import QLabel

from sharever_connect.components import Pill
from sharever_connect.views.common import WORLDS
from tests import test_friends, test_ui   # modules, so their own test classes don't run again here

IDLE = test_ui.IDLE


class WorldsReviewTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def cards(self, window):
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        self.app.processEvents()
        return view, [w for w in view.findChildren(QLabel) if w.isVisibleTo(view)]

    def test_the_first_tab_counts_the_worlds(self):
        window = self.make(IDLE)
        view, _ = self.cards(window)
        self.assertEqual(view.group_buttons["all"].text(), "All · 2")

    def test_a_card_shows_its_map_and_play_style_on_one_line(self):
        window = self.make(IDLE)
        self.hosting.play_style = lambda world: (True, False, False)
        view = window.views[WORLDS]
        view.signature = None
        view.refresh()
        self.app.processEvents()
        texts = [w.text() for w in view.findChildren(QLabel)]
        self.assertTrue(any(t.startswith("The Island · PvE") for t in texts), texts)
        self.assertTrue(any(t.startswith("Scorched Earth · PvE") for t in texts), texts)

    def test_a_stopped_world_has_a_plain_bordered_pill_and_no_dot(self):
        window = self.make(IDLE)
        view, _ = self.cards(window)
        pills = [p for p in view.findChildren(Pill) if p.property("card")]
        for pill in pills:
            self.assertEqual(pill.dot.isVisibleTo(pill), pill.property("tone") != "neutral")



class FooterTests(test_friends.ScreenTests):
    locals().update({n: None for n in dir(test_friends.ScreenTests) if n.startswith("test_")})

    def test_the_footer_shows_the_username_from_the_profile(self):
        window = self.make_window()
        self.settle()
        self.feed.profile = {"handle": "mazsolka1234", "displayName": "Mazsolka"}
        self.feed.changed.emit()
        self.app.processEvents()
        self.assertEqual(window.account_title.text(), "mazsolka1234")
