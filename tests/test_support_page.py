"""build13 (the owner): Sharever is free, forever; only voluntary support, all of it keeping Sharever running
(19 Dec: nothing set aside for causes for now). The Support page: the promise, a ring with support so far, the ways to help (always in view), the
details under folds, and a thank-you. No memberships anywhere, no invented numbers."""
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel

from sharever_connect import support_data, theme
from sharever_connect.components import FoldCard
from sharever_connect.views import support
from sharever_connect.views.common import SUPPORT
from tests import test_ui

REPORTED = support_data.parse({
    "currency": "EUR", "totals": {"received": 500, "this_month": 56.25, "as_of": "2027-01-31"},
    "costs": [{"name": "Claude Max", "monthly": 100}, {"name": "Relay server", "monthly": 12.5}],
    "supporters": [{"name": "Ana"}, {"name": "Bo"}],
})


class SupportPageTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def page(self, size=(1360, 900)):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(*size)
        window.open_view(SUPPORT)
        window.page_enter.tween.finish()
        for _ in range(4):
            self.app.processEvents()
        return window, window.views[SUPPORT]

    def texts(self, widget):
        return " ".join(w.text() for w in widget.findChildren(QLabel))

    def test_the_nav_item_is_support_sharever_with_a_heart(self):
        window, _ = self.page()
        item = window.nav[SUPPORT]
        self.assertEqual(item.label, "Support Sharever")
        self.assertEqual(item.accessibleName(), "Support Sharever")
        self.assertEqual(theme.filled_name("Support"), "heart")

    def test_the_hero_promises_free_forever_in_owner_words(self):
        _, page = self.page()
        self.assertEqual(page.heading.text(), "Sharever is free. Forever.")
        self.assertEqual(page.subtitle.text(), "No Pro version, no subscription, no premium dinos. If you want to "
                                               "help keep the lights on, here's how.")
        self.assertEqual(page.heading.property("role"), "support-hero")

    def test_no_memberships_anywhere(self):
        _, page = self.page()
        text = self.texts(page).lower()
        for word in ("membership", "coming later", "premium tier", "pro plan", "unlock"):
            self.assertNotIn(word, text)

    def test_the_essentials_are_always_in_view_and_the_details_fold(self):
        _, page = self.page()
        self.assertTrue(page.report_card.isVisible())
        self.assertTrue(page.help_card.isVisible())
        self.assertEqual([f.title.text() for f in page.folds],
                         ["Where the money goes", "Supporters", "Why free forever?"])
        self.assertTrue(all(isinstance(f, FoldCard) and not f.expanded for f in page.folds), "closed at first")
        self.assertLess(page.hero.y(), page.report_card.y())
        self.assertEqual(page.report_card.y(), page.help_card.y(), "the ring beside the ways to help")
        self.assertEqual(page.thanks.text(), support.THANKS)
        self.assertEqual(page.thanks.alignment() & Qt.AlignmentFlag.AlignHCenter, Qt.AlignmentFlag.AlignHCenter)

    def test_before_any_report_the_ring_is_empty_with_no_numbers(self):
        _, page = self.page()
        self.assertFalse(page.data.reported, "the bundled file has no figures yet")
        self.assertEqual(page.ring.accessibleName(), "First report coming soon")
        self.assertIsNone(page.received)
        self.assertNotRegex(self.texts(page.report_card), r"[€$£]|\d")
        self.assertIn("First report coming soon", self.texts(page.report_card))

    def test_with_a_report_the_ring_shows_how_much_of_the_costs_support_covers(self):
        view = support.SupportView(None, open_url=lambda url: None, data=REPORTED)
        self.addCleanup(view.deleteLater)
        self.assertEqual(view.received.text(), "500 EUR")
        self.assertEqual(view.month.text(), "56.25 EUR")
        self.assertAlmostEqual(view.ring.share(), 0.5)
        self.assertEqual(view.ring.accessibleName(), "500 EUR received, 50% of this month's costs covered")
        text = self.texts(view)
        for words in ("This month, of 112.5 EUR in costs", "As of 2027-01-31", "112.5 EUR", "Ana", "Bo", "2 names"):
            self.assertIn(words, text)
        self.assertNotIn(support.SUPPORTERS_EMPTY, text)

    def test_no_word_of_charity_anywhere(self):
        """19 Dec (the owner): support goes only to keeping Sharever running, for now."""
        for view in (self.page()[1], support.SupportView(None, open_url=lambda url: None, data=REPORTED)):
            text = self.texts(view).lower()
            for word in ("charit", "nature", "for good", "receipt", "donat", "10%", "planet"):
                self.assertNotIn(word, text)

    def test_the_costs_list_names_with_amounts_to_come(self):
        _, page = self.page()
        text = self.texts(page.costs)
        for name in ("Claude Max", "ChatGPT Plus", "Lovable", "Relay server", "Total each month"):
            self.assertIn(name, text)
        self.assertIn("amount coming", text)
        self.assertIn(support.SUPPORTERS_EMPTY, self.texts(page.supporters))

    def test_money_links_are_patreon_and_buy_me_a_coffee_only(self):
        _, page = self.page()
        self.assertEqual(list(page.options), ["patreon", "coffee"])
        self.assertEqual(page.options["patreon"].button.property("kind"), "primary", "one crimson button")
        self.assertEqual(page.options["coffee"].button.property("kind"), "secondary")
        with patch("sharever_connect.views.support.QDesktopServices.openUrl", return_value=True) as browser:
            page.options["patreon"].button.click()
            page.options["coffee"].button.click()
            page.star.click()
        self.assertEqual([c.args[0].toString() for c in browser.call_args_list],
                         [support.SUPPORT_LINKS["patreon"], support.SUPPORT_LINKS["coffee"], support.SOURCE_URL])

    def test_the_other_ways_copy_report_and_tell(self):
        window, page = self.page()
        page.tell.click()
        self.assertEqual(QGuiApplication.clipboard().text(), "https://sharever.app")
        self.assertEqual(page.tell.text(), "Link copied")
        page.discord.click()
        self.assertEqual(QGuiApplication.clipboard().text(), "uborka.a")
        with patch.object(type(window), "report_problem") as report:   # the real one is a modal dialog
            page.report.click()
        report.assert_called_once()

    def test_without_a_discord_name_there_is_no_discord_button(self):
        _, page = self.page()
        self.assertTrue(support.discord_button(page, discord="").isHidden())

    def test_the_hero_text_is_never_clipped(self):
        window, page = self.page()
        for width in (800, 1360, 2560):
            window.resize(width, 900)
            for _ in range(6):
                self.app.processEvents()
            text = page.subtitle
            self.assertGreaterEqual(text.height(), text.heightForWidth(text.width()), width)
            self.assertLessEqual(text.y() + text.height(), page.hero.height() - 20, width)

    def test_the_hero_art_is_drawn_once(self):
        _, page = self.page()
        page.hero.picture()
        cached = len(support.SupportHero._pictures)
        page.hero.picture()
        self.assertEqual(len(support.SupportHero._pictures), cached)
