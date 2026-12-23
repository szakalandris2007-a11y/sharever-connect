"""build13 plan: Help's first guide card is the Sharever tour, the same one Home offers, from its very first step.
It is a walk-through: it opens pages and lights up controls, but never links, downloads, starts or copies anything,
and it leaves the setup guide's own progress as it was."""

from PySide6.QtWidgets import QApplication

from sharever_connect.views.common import HELP, HOME
from sharever_connect.views.tour import STEPS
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

    def test_help_takes_the_whole_tour_from_the_first_step_and_changes_nothing(self):
        window, page = self.help_page()
        clipboard = QApplication.clipboard().text()
        guide_step = window.ui.guide_step
        window.ui.set(tour_step=5)
        page.open_guide("tour")
        tour = window.tour
        self.assertTrue(tour.isVisible())
        self.assertEqual(tour.index, 0, "from the very first step")
        seen = []
        for _ in range(len(STEPS) + 2):
            if not tour.isVisible():
                break
            seen.append(tour.step.key)
            tour.next.click()
            self.app.processEvents()
        self.assertEqual(seen, [step.key for step in STEPS], "every step, in order")
        self.assertFalse(tour.isVisible(), "the last one closes it")
        self.assertFalse(window.guide.isVisible())
        self.assertEqual(window.ui.guide_step, guide_step, "the setup guide is where it was")
        self.assertEqual(QApplication.clipboard().text(), clipboard, "nothing copied")

    def test_help_starts_with_its_search_and_finds_the_tour_on_home(self):
        # the owner (21 Dec): the tour card on Home is enough; Help starts with its search, right under the title.
        window, page = self.help_page()
        from sharever_connect.views import help as help_view
        from sharever_connect.views.home import TourCard
        self.assertFalse(page.findChildren(TourCard), "no tour card on Help")
        self.assertFalse(hasattr(page, "tour"))
        self.assertNotIn("tour", [step for *_, step in help_view.GUIDES])
        layout = page.search_row.parentWidget().layout() if hasattr(page.search_row, "parentWidget") else None
        layout = layout or page.heading.parentWidget().layout()
        items = [layout.itemAt(i).widget() or layout.itemAt(i).layout() for i in range(layout.count())]
        self.assertEqual(items.index(page.search_row), 1, "the search right after the header")
        found = [title for title, _line, _page in help_view.in_app("tour")]
        self.assertEqual(found[0], "Take the Sharever tour")
        spot = window.take_me_there(HOME, help_view.TARGETS["Take the Sharever tour"])
        self.assertEqual(window.stack.currentIndex(), HOME)
        self.assertIs(spot, window.views[HOME].tour, "Home's tour card is lit")
