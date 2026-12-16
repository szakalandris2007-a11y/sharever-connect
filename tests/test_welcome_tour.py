"""build13 (András): the whole first-run guide can be played again from Help, from its very first screen. It is a
walk-through: it never links, downloads, starts, copies or remembers anything, and closing it goes back to Help."""

from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect.views import guide
from sharever_connect.views.common import HELP
from tests import test_ui


class WelcomeTourTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def help_page(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.open_view(HELP)
        window.page_enter.tween.finish()
        for _ in range(4):
            self.app.processEvents()
        return window, window.views[HELP]

    def test_help_replays_every_screen_from_the_first_and_changes_nothing(self):
        window, page = self.help_page()
        stored = []
        clipboard = QApplication.clipboard().text()
        with patch.object(type(window.ui), "set", lambda self, **kw: stored.append(kw)), \
                patch.object(type(window), "open_guide") as real_guide:
            page.open_guide("tour")
            g = window.guide
            self.assertTrue(g.isVisible())
            self.assertTrue(g.replay)
            self.assertEqual(g.key, "welcome", "from the very first screen")
            seen = []
            for _ in range(len(guide.STEPS) + 2):
                if not g.isVisible():
                    break
                seen.append(g.key)
                self.assertTrue(g.primary.isEnabled(), g.key)
                self.assertFalse(g.skip.isVisible(), g.key)
                if g.key == "link":
                    self.assertFalse(g.code.isVisible())
                    self.assertFalse(g.link_web.isVisible())
                if g.key == "world":
                    self.assertFalse(g.choices.isVisible())
                g.primary.click()
                self.app.processEvents()
        self.assertEqual(seen, list(guide.STEPS), "every screen, in order")
        self.assertFalse(g.isVisible(), "the last one closes it")
        self.assertFalse(g.replay)
        self.assertEqual(stored, [], "nothing remembered")
        real_guide.assert_not_called()
        self.assertEqual(QApplication.clipboard().text(), clipboard, "nothing copied")

    def test_closing_the_tour_leaves_the_real_guide_where_it_was(self):
        window, page = self.help_page()
        step = window.ui.guide_step
        page.open_guide("tour")
        window.guide.primary.click()
        window.guide.primary.click()
        window.guide.close_guide()
        self.assertEqual(window.ui.guide_step, step)
        window.guide.open(guide.STEPS.index("link"))
        self.assertFalse(window.guide.replay)
        self.assertEqual(window.guide.key, "link")
        window.guide.close_guide()

    def test_the_tour_is_the_first_guide_card(self):
        _window, page = self.help_page()
        from sharever_connect.views.help import GUIDES
        self.assertEqual(GUIDES[0][1], "Replay the welcome tour")
        self.assertEqual(GUIDES[0][3], "tour")
