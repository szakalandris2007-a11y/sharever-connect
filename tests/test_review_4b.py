"""Mossort step 4 review (4b): Home's one main button, Worlds' cards and tabs, a world's two fact cards,
Settings without repeated "?", and a Support Sharever page that fits a normal window."""

from unittest.mock import patch

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

from sharever_connect.components import IconButton
from sharever_connect.views.common import HOME, HOSTING, SETTINGS, SUPPORT, WORLDS
from sharever_connect.views.setting_rows import Row
from sharever_connect.views import worlds as worlds_module
from tests import test_ui


def click(widget):
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(5, 5), QPointF(5, 5), Qt.MouseButton.LeftButton,
                                                   Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))


class ReviewTests(test_ui.ScreenTests):
    def window(self, state=test_ui.LIVE, width=1360, height=900):
        window = self.make(state)
        window.guide.close_guide()
        window.resize(width, height)
        return window

    def settle(self):
        for _ in range(8):
            self.app.processEvents()

    # Home -------------------------------------------------------------------------------------
    def test_home_has_one_main_button_and_a_plain_meta_line(self):
        window = self.window()
        home = window.views[HOME]
        home.refresh()
        eyebrows = [w.text() for w in home.findChildren(QLabel) if w.property("role") == "eyebrow"]
        self.assertIn("EARLY TEST", [text.upper() for text in eyebrows])
        for gone in ("stop", "save", "open_hosting", "stat_values", "meters"):
            self.assertFalse(hasattr(home, gone), gone)
        self.assertEqual(home.primary.text(), "Join world")
        self.assertEqual(home.primary.property("kind"), "primary")
        self.assertEqual(home.pill.text.text(), "Running")
        self.assertNotIn("Unknown", home.world_meta.text())

    def test_the_status_pill_is_big_and_says_connected(self):
        window = self.window(test_ui.IDLE)
        home = window.views[HOME]
        home.refresh()
        self.assertEqual(home.connection.height(), 42)
        self.assertTrue(home.connection.text.text().startswith("Connected · "))

    def test_home_lists_no_worlds_and_start_a_world_opens_worlds(self):
        """Round 2: worlds live on Worlds. Home's Start a world goes there."""
        window = self.window()
        window.open_view(HOME)
        self.settle()
        home = window.views[HOME]
        lines = [w for w in home.findChildren(QWidget) if getattr(w, "world_key", None) is not None]
        self.assertEqual(lines, [])
        home.welcome.start.click()
        self.settle()
        self.assertEqual(window.stack.currentIndex(), WORLDS)

    def test_the_welcome_hero_stays_and_has_no_copy(self):
        """Round 2: the welcome is Home's hero card, not a bar to close."""
        window = self.window()
        welcome = window.views[HOME].welcome
        self.assertFalse(isinstance(getattr(welcome, "close", None), IconButton))
        self.assertFalse(hasattr(welcome, "copy"))
        self.assertEqual(welcome.start.property("kind"), "primary")
        self.assertEqual(welcome.report.property("kind"), "secondary")

    # Worlds -----------------------------------------------------------------------------------
    def test_the_running_worlds_card_says_join_in_the_accent_colour(self):
        window = self.window()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        self.settle()
        running = window.views[HOSTING].running_key()
        card = view.rows_by_key()[running]
        self.assertEqual(card.action.text(), "Join")
        self.assertEqual(card.action.property("kind"), "primary")
        texts = [button.text() for button in card.line.findChildren(type(card.action))]
        self.assertNotIn("Server details", texts)

    def test_the_four_tabs_stay_and_friends_shows_its_card_when_empty(self):
        window = self.window()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        self.settle()
        self.assertEqual([label for _, label in worlds_module.GROUPS],
                         ["All", "Mine", "Shared with me", "Friends’ worlds"])
        for chip in view.group_buttons.values():
            self.assertFalse(chip.isHidden())
        view.show_group("crew")
        self.assertFalse(view.group_empty.isHidden())
        self.assertTrue(view.list_card.isHidden())
        view.show_group("friends")
        if view.friends is not None:
            self.assertFalse(view.friends.isHidden())
            self.assertTrue(view.group_empty.isHidden())
        view.show_group("all")
        self.assertTrue(view.group_empty.isHidden())
        if view.friends is not None:
            self.assertTrue(view.friends.isHidden())

    # A world's page ---------------------------------------------------------------------------
    def test_a_worlds_page_names_the_game_and_never_says_unknown(self):
        window = self.window()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        self.settle()
        page = window.views[HOSTING]
        other = next(k for k in view.rows_by_key() if k != page.running_key())
        view.select(other)
        self.settle()
        self.assertEqual(page.eyebrow.text(), "ARK: SURVIVAL EVOLVED")
        self.assertNotIn("Unknown", page.meta.text())
        values = [w for w in page.overview.findChildren(QLabel) if w.property("quickFact")]
        self.assertEqual(len(values), 4)   # 0.5.6: four tiles, no folds
        self.assertFalse([w.text() for w in values if w.text() in ("Unknown", "—", "")])
        # Another world runs: Start can't, and one muted line says why.
        self.assertFalse(page.main.isEnabled())
        self.assertEqual(page.main.property("scale"), "large")
        self.assertFalse(page.why.isHidden())
        self.assertTrue(page.why.text())

    # Settings ---------------------------------------------------------------------------------
    def test_settings_rows_have_a_question_mark_or_a_line_never_both(self):
        """0.5.6: a "?" stands beside a name that doesn't say it all; what it says isn't on the page as well."""
        window = self.window()
        settings = window.views[SETTINGS]
        rows = [row for row in settings.findChildren(Row) if row.why_text]
        self.assertGreaterEqual(len(rows), 5)
        for row in rows:
            self.assertEqual(row.mark.text(), "?")
            self.assertTrue(row.mark.tip_text)
            shown = row.detail.text() if row.detail.isVisibleTo(row) else ""
            self.assertNotEqual(shown, row.why_text, row.title.text())
        auto_stop = next(row for row in rows if row.title.text().startswith("Stop when nobody"))
        self.assertIn("Off by default", auto_stop.mark.tip_text)

    # Support Sharever ---------------------------------------------------------------------------
    def test_support_shows_its_promise_and_the_ways_to_help_in_a_normal_window(self):
        """build13 (the owner: free forever): the hero, then support so far beside the ways to help,
        then the folded details. In a 1360 x 900 window the hero and both cards show whole without scrolling;
        the folds below may need a scroll (the round 2 page had no folds and fitted whole)."""
        window = self.window(test_ui.IDLE)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(SUPPORT)
        self.settle()
        page = window.views[SUPPORT]
        self.assertFalse(hasattr(page, "heart"))
        eyebrows = [w.text().upper() for w in page.findChildren(QLabel) if w.property("role") == "eyebrow"]
        self.assertEqual(eyebrows[0], "SUPPORT SHAREVER")
        scroll = page.parentWidget().parentWidget()
        self.assertIsInstance(scroll, QScrollArea)
        self.assertEqual(scroll.verticalScrollBar().value(), 0)
        visible = scroll.viewport().height()
        for part in (page.hero, page.report_card, page.help_card):
            bottom = part.mapTo(scroll.viewport(), part.rect().bottomLeft()).y()
            self.assertLessEqual(bottom, visible, f"{part.objectName() or type(part).__name__} shows whole")
        ways = [page.options[key] for key in ("patreon", "coffee")]
        self.assertEqual([way.first for way in ways], [True, False], "one crimson way, the other quiet")
        self.assertEqual(len({way.y() for way in ways}), 1, "the two ways to chip in on one line")

for _name in dir(test_ui.ScreenTests):
    if _name.startswith("test_") and _name not in ReviewTests.__dict__:
        setattr(ReviewTests, _name, None)   # run only this file's tests here
