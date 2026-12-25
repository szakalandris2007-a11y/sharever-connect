"""The page that went on far below its content, black and empty (23 Dec, the owner): a world's tabs."""

import time
import unittest

from PySide6.QtWidgets import QScrollArea, QWidget

from sharever_connect import theme
from tests import test_start_state


class WorldTabs(test_start_state.StartStateTests):
    locals().update({n: None for n in dir(test_start_state.StartStateTests) if n.startswith("test_")})

    def spin(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.002)

    def test_a_short_tab_is_never_as_tall_as_the_long_one_before_it(self):
        from tests.test_every_fold import EDITABLE
        self.open(kept=False)
        self.site.answers["worlds/get"] = dict(EDITABLE)
        self.show(self.key)
        page = self.page
        area = next(a for a in self.window.findChildren(QScrollArea) if a.isAncestorOf(page))
        page.show_tab("settings")
        page.settings_tab.show_view("all")
        self.spin(0.3)
        self.assertGreater(area.verticalScrollBar().maximum(), 200, "a long tab first")
        for width in (1360, 1000, 1900):
            self.window.resize(width, 900)
            for tab in ("saves", "overview", "settings", "people", "settings", "mods", "saves"):
                with self.subTest(width=width, tab=tab):
                    page.show_tab(tab)
                    self.spin(0.2)
                    pane = page.body.currentWidget()
                    wanted = pane.heightForWidth(pane.width()) if pane.hasHeightForWidth() else pane.sizeHint().height()
                    self.assertGreaterEqual(page.body.height(), wanted - 1, "nothing is cut")
                    room = area.viewport().height()
                    self.assertTrue(page.body.height() <= wanted + 1 or area.widget().height() <= room,
                                    f"{page.body.height()} px for {wanted}")

    def test_a_sharever_world_opens_after_the_people_of_one_only_here(self):
        """That world's People tab has no sharever.app world of its own: the next page wasn't filled at all."""
        self.open(kept=False)
        self.show(self.key)
        for key in ("people", "settings"):
            tab = getattr(self.page, f"{key}_tab", None)
            with self.subTest(tab=key):
                setattr(self.page, f"{key}_tab", QWidget())
                self.page.keep_edit_tabs()
                self.assertNotIn(key, self.page._kept_tabs)
                setattr(self.page, f"{key}_tab", tab)


class PageChange(unittest.TestCase):
    def test_the_change_at_150_percent_ends_by_itself_too(self):
        from unittest.mock import patch
        from tests.test_ui import QApplication
        app = QApplication.instance() or QApplication([])
        backdrop = QWidget()
        stack = QWidget(backdrop)
        page = QWidget(stack)
        for widget in (backdrop, stack, page):
            widget.resize(400, 300)
        fade = theme.ColumnFade(backdrop, stack)
        fade.rescue.setInterval(1)
        with patch.object(fade, "column_of", return_value=page.rect()), patch.object(fade, "background"), \
                patch("sharever_connect.frame_clock.clock"):   # a clock that never moves it on
            fade.play_cover(page)
            self.assertTrue(fade.rescue.isActive())
            end = time.monotonic() + 2
            while fade.running and time.monotonic() < end:
                app.sendPostedEvents()
                fade.setUpdatesEnabled(False)
                app.processEvents()
        self.assertFalse(fade.running)
        self.assertTrue(fade.isHidden())
        backdrop.deleteLater()


if __name__ == "__main__":
    unittest.main()
