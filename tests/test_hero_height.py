"""Hero cards are only as tall as their content (build9 feedback: a 550 px Support hero at 2560 x 1440)."""

import unittest

from PySide6.QtWidgets import QWidget

from sharever_connect.views.common import HELP, HOME, SUPPORT, WORLDS
from tests.test_settings_crash import Base

HERO_TYPES = ("HeroCard", "SupportHero", "WelcomeHero")


class HeroHeightTests(Base):
    def test_no_hero_takes_the_spare_height_of_a_tall_window(self):
        for size in ((1360, 900), (2560, 1440)):
            window = self.window()
            window.resize(*size)
            self.pump(4)
            for index in (HOME, WORLDS, SUPPORT, HELP):
                window.open_view(index)
                window.page_enter.tween.finish()
                self.pump(6)
                for card in window.views[index].findChildren(QWidget):
                    if type(card).__name__ not in HERO_TYPES or not card.isVisible():
                        continue
                    layout = card.layout()
                    need = (layout.totalHeightForWidth(card.width()) if layout.hasHeightForWidth()
                            else layout.totalSizeHint().height())
                    allowed = max(need, card.minimumHeight()) + 2
                    with self.subTest(size=size, page=index, card=type(card).__name__):
                        self.assertLessEqual(card.height(), allowed)
            window.hide()


if __name__ == "__main__":
    unittest.main()
