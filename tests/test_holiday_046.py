"""The holiday message on Home: a short greeting on its days, closable per season, with no gift, drop or link
(the owner, 19 Dec)."""

import unittest
from datetime import date
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from sharever_connect.local import valid_preference
from sharever_connect.views import holiday
from sharever_connect.views.holiday import HOLIDAYS, NEW_YEAR, HolidayCard, season


class SeasonTests(unittest.TestCase):
    def test_the_days(self):
        self.assertIsNone(season(date(2026, 12, 19)))
        self.assertEqual(season(date(2026, 12, 20)), ("holidays-2026", HOLIDAYS))
        self.assertEqual(season(date(2026, 12, 31))[0], "holidays-2026")
        self.assertEqual(season(date(2027, 1, 1)), ("newyear-2027", NEW_YEAR))
        self.assertEqual(season(date(2027, 1, 3))[0], "newyear-2027")
        self.assertIsNone(season(date(2027, 1, 4)))
        self.assertEqual(season(date(2027, 12, 25))[0], "holidays-2027", "every year")

    def test_no_gift_drop_or_link_anywhere(self):
        words = " ".join(text for _name, _first, _last, text in holiday.SEASONS).lower()
        for word in ("gift", "drop", "present", "something for you", "coming", "reward", "giveaway"):
            self.assertNotIn(word, words)
        self.assertFalse(hasattr(holiday, "DROP_PATH"))

    def test_the_preference(self):
        self.assertTrue(valid_preference("holiday_dismissed", ("holidays-2026",)))
        self.assertFalse(valid_preference("holiday_dismissed", ("Holidays 2026",)))
        self.assertTrue(valid_preference("holiday_messages", False))


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, day, **ui):
        state = SimpleNamespace(holiday_messages=True, holiday_dismissed=(), **ui)
        state.set = lambda **changes: [setattr(state, key, value) for key, value in changes.items()]
        ctx = SimpleNamespace(ui=state)
        holder = QWidget()                 # in a window, as on Home: a parentless card never shows by itself
        card = HolidayCard(ctx, today=lambda: day)
        QVBoxLayout(holder).addWidget(card)
        self.addCleanup(holder.deleteLater)
        return card, state

    def test_shows_and_closes_for_the_season(self):
        card, state = self.make(date(2026, 12, 24))
        self.assertFalse(card.isHidden())
        self.assertEqual(card.text.text(), HOLIDAYS)
        self.assertEqual([b.accessibleName() for b in card.findChildren(QPushButton)], ["Close the holiday message"],
                         "Close is the only button: no link")
        card.dismiss()
        self.assertEqual(state.holiday_dismissed, ("holidays-2026",))
        card.refresh()
        self.assertTrue(card.isHidden())
        card.today = lambda: date(2027, 1, 1)     # a new season shows again
        card.refresh()
        self.assertFalse(card.isHidden())

    def test_off_in_settings_and_outside_the_seasons(self):
        card, _ = self.make(date(2026, 12, 21))
        card.ctx.ui.holiday_messages = False
        card.refresh()
        self.assertTrue(card.isHidden())
        self.assertTrue(self.make(date(2027, 2, 1))[0].isHidden())


if __name__ == "__main__":
    unittest.main()
