"""What a first-time player meets (the walk of 24 Dec): each screen says what happened and what to do next."""

from sharever_connect.views.common import HOME, WORLDS
from tests import test_ui

REASON = "The download from Steam stopped. Check your connection, then try again."


class FirstStepsTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_a_download_that_stopped_says_so_where_the_player_looks(self):
        """It was only said in a notice: Home, its guide and Worlds asked for the download as if nothing happened."""
        window = self.make(test_ui.IDLE, ready=False)
        prep = window.ctx.preparation
        home, worlds, guide = window.views[HOME], window.views[WORLDS], window.guide
        guide.close_guide()
        prep.failed, prep.result = True, REASON
        home.refresh()
        self.assertTrue(home.setup.next_text.isVisibleTo(home.setup))
        self.assertIn("didn’t finish", home.setup.next_text.text())
        home.setup.actions["files"].click()
        self.assertEqual(guide.key, "files")
        self.assertEqual(guide.text.text(), REASON)
        self.assertEqual(guide.primary.text(), "Try again")
        guide.close_guide()
        window.open_view(WORLDS)
        worlds.refresh()
        self.assertEqual(worlds.files_text.text(), "The ARK server files couldn’t be downloaded.")
        self.assertEqual(worlds.files_action.text(), "See why")

        prep.failed, prep.result = False, ""   # a new try
        self.prep.busy = True
        home.refresh()
        self.assertFalse(home.setup.next_text.isVisibleTo(home.setup))
        self.assertEqual(home.setup.actions["files"].text(), "View progress")

    def test_the_first_steps_on_friends_are_whole_on_a_small_laptop(self):
        """At 1366x768 with 125 % they read "Give them your…", "Or type the…" and "They get a req…"."""
        from sharever_connect.views.common import FRIENDS
        from tests.layout_fit import every_problem, small_windows
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.open_view(FRIENDS)
        page = window.views[FRIENDS]
        for part in (page.quiet, page.board):
            part.hide()
        page.friends_panel.show()
        page.empty.show()
        for (width, height), _area in small_windows():
            window.resize(width, height)
            for _ in range(5):
                self.app.processEvents()
            for card in (page.step_copy, page.step_add):
                self.assertTrue(card.isVisible())
                self.assertEqual(every_problem(card), [], (width, height))
