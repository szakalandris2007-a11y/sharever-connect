"""Ctrl+K in the new look (0.5.6): one field over the darkened window. Before typing it offers what you do most and
your worlds; the first result is lit and Enter opens it; a press outside only closes it."""

from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from sharever_connect import overlays
from sharever_connect.views import world_card
from sharever_connect.views.common import FRIENDS, HOME, HOSTING, WORLDS
from tests import test_unsaved


class Palette(test_unsaved.UnsavedCase):
    locals().update({n: None for n in dir(test_unsaved.UnsavedCase) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.window.resize(1360, 900)
        self.window.open_view(HOME)
        self.pump()
        self.drop = self.window.open_search()
        self.addCleanup(self.drop.close_panel, at_once=True)

    def titles(self, kind=None):
        return [row.title_text for row in self.drop.results if kind in (None, row.kind)]

    def look(self, words):
        self.drop.typed.setText(words)
        self.pump()

    def press(self, key):
        QTest.keyClick(self.drop.typed, key)

    def test_before_typing_it_offers_what_you_do_most_and_your_worlds(self):
        self.assertTrue(self.drop.isVisible())
        kinds = [row.kind for row in self.drop.results]
        self.assertEqual(kinds, sorted(kinds, key=["Do", "World"].index), "what to do first")
        self.assertIn("Add a friend", self.titles("Do"))
        self.assertTrue(self.titles("World"))
        self.assertTrue(all(row.title_text.startswith(("Start", "Join", "Add", "Make")) for row in self.drop.results
                            if row.kind == "Do"))

    def test_the_first_is_lit_the_arrows_move_the_light_and_enter_opens_it(self):
        self.assertEqual(self.drop.current, 0)
        self.press(Qt.Key.Key_Down)
        self.assertEqual([row.isChecked() for row in self.drop.results].index(True), 1)
        self.press(Qt.Key.Key_Up)
        self.press(Qt.Key.Key_Up)
        self.assertEqual(self.drop.current, len(self.drop.results) - 1, "round the end")
        self.look("friends")
        self.assertEqual((self.drop.current, self.titles()[0]), (0, "Friends"))
        self.press(Qt.Key.Key_Return)
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), FRIENDS)
        self.assertFalse(self.drop.isVisible())
        self.assertIsNone(self.drop.shade)

    def test_start_is_the_worlds_own_button(self):
        rows = self.drop.results
        start = next(row for row in rows if row.title_text.startswith("Start"))
        with patch.object(world_card, "go") as go:
            self.drop.choose(start)
            self.pump()
        view, key = go.call_args.args
        self.assertIs(view, self.window.views[WORLDS])
        self.assertIn(key, view.rows_by_key())

    def test_a_worlds_name_opens_it_and_never_starts_it(self):
        name = self.titles("World")[0]
        self.look(name)
        self.assertEqual((self.drop.results[0].kind, self.drop.results[0].title_text), ("World", name))
        self.look("start")
        self.assertEqual(self.drop.results[0].kind, "Do")

    def test_a_press_outside_closes_it_and_presses_nothing(self):
        with patch.object(self.window, "open_view") as opened:
            nav = self.window.nav[WORLDS]
            QTest.mouseClick(nav, Qt.MouseButton.LeftButton)
        self.assertFalse(self.drop.isVisible())
        opened.assert_not_called()

    def test_a_press_on_the_top_bars_search_opens_it(self):
        self.drop.close_panel(at_once=True)
        self.pump()
        field = self.window.search_field
        QTest.mouseClick(field, Qt.MouseButton.LeftButton, pos=field.rect().center())
        self.assertTrue(self.drop.isVisible())

    def test_a_worlds_setting_opens_lit_on_its_page_and_says_its_value(self):
        self.look("max players")
        row = next(row for row in self.drop.results if row.kind == "ArkSetting")
        self.assertEqual(row.line_text, "", "not read yet: no value is made up")
        self.drop.choose(row)
        self.pump()
        page = self.window.views[HOSTING]
        self.assertEqual((self.window.stack.currentIndex(), page.tab), (HOSTING, "settings"))
        self.assertEqual(page.settings_tab.picked, ("MaxPlayers",))
        self.window.open_search()
        self.look("max players")
        row = next(row for row in self.drop.results if row.kind == "ArkSetting")
        self.assertTrue(row.line_text.isdigit(), row.line_text)
        headings = [word.full for word in self.drop.list.findChildren(QLabel) if word.objectName() == "searchGroup"]
        self.assertTrue(any(words.startswith("Settings of ") for words in headings))

    def test_a_switch_named_the_other_way_round_says_what_its_row_shows(self):
        from sharever_connect.ark_catalog import catalog
        from sharever_connect.simple_settings import POSITIVE
        for key in POSITIVE:
            item = catalog().setting(key)
            if item is not None and item.type == "boolean":
                self.assertEqual(overlays.setting_value(item, {key: True}), "Off", key)
                self.assertEqual(overlays.setting_value(item, {key: False}), "On", key)

    def test_what_players_look_for_is_found(self):
        for words, title in (("creatures", "Choose a world’s creatures"), ("respawn", "Respawn wild creatures"),
                             ("memory", "Free up memory"), ("admin", "Admins of a world"), ("invite", "Add a friend"),
                             ("settings", "Settings"), ("bug", "Report a problem"), ("new world", "Make a new world")):
            self.look(words)
            self.assertIn(title, self.titles(), words)

    def test_helps_own_answers_are_found_and_open_in_help(self):
        from sharever_connect.views.common import HELP
        for words in ("world won't start", "lag", "mod mismatch"):
            self.look(words)
            answers = self.titles("Answer") + self.titles("Place")
            self.assertTrue(answers, words)
            self.assertEqual(len(answers), len(set(answers)), words)
            self.assertEqual(self.titles()[-1], f"Search Help for “{words}”")
        self.look("lag")
        row = next(row for row in self.drop.results if row.kind == "Answer")
        self.drop.choose(row)
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HELP)
        first = self.window.views[HELP].result_rows[0]
        self.assertEqual((first.article.title, first.expanded), (row.title_text, True))

    def test_every_answer_opens_in_help(self):
        from sharever_connect.help_articles import library
        from sharever_connect.views.common import HELP
        page = self.window.views[HELP]
        for article in library().articles.values():
            overlays.open_answer(self.window, article)
            row = next((row for row in page.result_rows if getattr(row, "article", None) == article), None)
            self.assertTrue(row is not None and row.expanded, article.title)

    def test_every_setting_found_is_in_view_after_a_press(self):
        from sharever_connect.components import SettingRow
        from sharever_connect.views.common import SETTINGS
        settings = self.window.views[SETTINGS]
        titles = {row.title.text() for row in settings.findChildren(SettingRow)}
        self.assertGreater(len(titles), 10)
        for title in sorted(titles):
            for _place, entry in overlays.find_settings(self.window, title):
                if entry[1] != title:
                    continue
                entry[4]()
                self.pump()
                view = self.window.stack.currentWidget().viewport()
                rows = [row for row in settings.findChildren(SettingRow) if row.title.text() == title]
                # Where it stands, not what is painted: the page may still be sliding in.
                self.assertTrue(any(row.isVisibleTo(self.window) and 0 <= row.mapTo(
                    settings, QPoint(0, 0)).y() - self.window.stack.currentWidget().verticalScrollBar().value()
                    < view.height() for row in rows), title)
                self.assertIn(self.window.spotlight_target, rows)

    def test_nothing_found_says_so_with_two_ways_on(self):
        self.look("zzzz")
        self.assertEqual(self.titles(), ["Search Help for “zzzz”", "Report a problem"])

    def test_every_row_fits_and_the_name_goes_before_the_grey_words(self):
        for size in ((900, 640), (1360, 900), (2560, 1080)):
            self.window.resize(*size)
            self.pump()
            for words in ("", "taming", "a"):
                self.look(words)
                host = self.drop.parentWidget()
                self.assertTrue(host.rect().contains(self.drop.geometry()), (size, words))
                for row in self.drop.results:
                    self.assertEqual(row.height(), 46, (size, words, row.title_text))
                    self.assertTrue(self.drop.rect().contains(row.mapTo(self.drop, QPoint(0, 0))))
                    self.assertLessEqual(row.mapTo(self.drop, row.rect().bottomRight()).y(), self.drop.height())
                    if row.line_text:
                        self.assertEqual(row.side.text(), row.line_text, "whole")
                        self.assertLess(row.side.geometry().right(), row.width())

    def test_news_keeps_the_lit_row_lit(self):
        self.press(Qt.Key.Key_Down)
        self.press(Qt.Key.Key_Down)
        lit = self.drop.results[self.drop.current]
        self.drop.shown_keys = None
        self.drop.update_results("", keep=True)
        self.assertIs(self.drop.results[self.drop.current], lit)
        self.assertNotEqual(self.drop.current, 0)

    def test_esc_closes_it_and_the_top_bar_is_as_it_was(self):
        self.look("twin")
        self.press(Qt.Key.Key_Escape)
        self.assertFalse(self.drop.isVisible())
        self.assertEqual(self.window.search_field.text(), "")
        self.window.open_search()
        self.assertEqual(self.drop.typed.text(), "", "a new search starts empty")
