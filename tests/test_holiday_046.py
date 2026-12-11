"""0.4.6: the holiday message on Home, on the website's days, closable per season."""

import unittest
from datetime import date
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from sharever_connect.local import valid_preference
from sharever_connect.views.holiday import CHRISTMAS, NEW_YEAR, TEASER, HolidayCard, season


class SeasonTests(unittest.TestCase):
    def test_the_days(self):
        self.assertIsNone(season(date(2026, 12, 7)))
        self.assertEqual(season(date(2026, 12, 8)), ("teaser-2026", *TEASER))
        self.assertEqual(season(date(2026, 12, 23))[0], "teaser-2026")
        self.assertEqual(season(date(2026, 12, 24)), ("christmas-2026", *CHRISTMAS))
        self.assertEqual(season(date(2026, 12, 26))[0], "christmas-2026")
        self.assertEqual(season(date(2026, 12, 27)), ("winter-2026", *TEASER))
        self.assertEqual(season(date(2026, 12, 31))[0], "winter-2026")
        self.assertEqual(season(date(2027, 1, 1)), ("newyear-2027", *NEW_YEAR))
        self.assertEqual(season(date(2027, 1, 3))[0], "newyear-2027")
        self.assertIsNone(season(date(2027, 1, 4)))

    def test_the_2026_teaser_never_comes_back(self):
        self.assertIsNone(season(date(2027, 12, 10)))
        self.assertIsNone(season(date(2027, 12, 28)))
        self.assertEqual(season(date(2027, 12, 25))[0], "christmas-2027")
        self.assertEqual(season(date(2028, 1, 2))[0], "newyear-2028")

    def test_the_preference(self):
        self.assertTrue(valid_preference("holiday_dismissed", ("teaser-2026",)))
        self.assertFalse(valid_preference("holiday_dismissed", ("Teaser 2026",)))
        self.assertTrue(valid_preference("holiday_messages", False))


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, day, **ui):
        state = SimpleNamespace(holiday_messages=True, holiday_dismissed=(), **ui)
        state.set = lambda **changes: [setattr(state, key, value) for key, value in changes.items()]
        opened = []
        ctx = SimpleNamespace(ui=state, open_web=opened.append)
        holder = QWidget()                 # in a window, as on Home: a parentless card never shows by itself
        card = HolidayCard(ctx, today=lambda: day)
        QVBoxLayout(holder).addWidget(card)
        self.addCleanup(holder.deleteLater)
        return card, state, opened

    def test_shows_links_and_closes_for_the_season(self):
        card, state, opened = self.make(date(2026, 12, 8))
        self.assertFalse(card.isHidden())
        self.assertIn("preparing a little something", card.text.text())
        self.assertEqual(card.link.text(), "See what’s coming")
        card.link.click()
        self.assertEqual(opened, ["/#holiday-drop"])
        card.dismiss()
        self.assertEqual(state.holiday_dismissed, ("teaser-2026",))
        card.refresh()
        self.assertTrue(card.isHidden())
        card.today = lambda: date(2026, 12, 24)     # a new season shows again
        card.refresh()
        self.assertFalse(card.isHidden())
        self.assertTrue(card.link.isHidden())       # Christmas has no link

    def test_off_in_settings_and_outside_the_seasons(self):
        card, _, _ = self.make(date(2026, 12, 9))
        card.ctx.ui.holiday_messages = False
        card.refresh()
        self.assertTrue(card.isHidden())
        self.assertTrue(self.make(date(2027, 2, 1))[0].isHidden())


if __name__ == "__main__":
    unittest.main()
