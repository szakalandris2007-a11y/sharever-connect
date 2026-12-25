"""build13 plan, step 5: Games shows ARK on one big card, and Help's answers take you to the exact place."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QLabel, QPushButton

from sharever_connect.components import SettingRow
from sharever_connect.views import games, help as help_view, help_answers
from sharever_connect.views.common import DIAGNOSTICS, GAMES, HELP, HOME, SETTINGS
from tests import test_ui


class GamesTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_games_is_a_page_with_one_big_ark_card(self):
        window = self.make(test_ui.IDLE)
        self.assertNotIn(GAMES, window.nav, "one game: no page of its own in the sidebar (0.5.6); Help opens it")
        window.open_view(GAMES)
        view = window.views[GAMES]
        words = [w.text() for w in view.findChildren(QLabel)]
        self.assertIn(games.GAME, words)
        self.assertIn(games.MORE, words)
        self.assertEqual(view.steam_only.tip_text, games.STEAM_ONLY)   # the owner, 25 Dec: the why is behind "?"
        self.assertTrue(view.steam_pill.isVisibleTo(view))
        self.assertEqual(view.steam_pill.text.text(), "Steam only")
        self.assertEqual(len(games.DOES), 3)
        self.assertEqual(len(games.NEEDS), 3)
        self.assertIn(view.status.text.text(), ("Ready", "Found in Steam", "Checking…", "Not found", "Not checked"))

    def test_the_settings_button_never_covers_the_name_in_a_small_window(self):
        window = self.make(test_ui.IDLE)
        window.resize(966, 527)
        window.show()
        window.open_view(GAMES)
        for _ in range(4):
            self.app.processEvents()
        view = window.views[GAMES]
        place = lambda widget: QRect(widget.mapTo(view, QPoint(0, 0)), widget.size())
        for part in (view.title, view.status, view.steam_pill, view.steam_only):
            self.assertFalse(place(part).intersects(place(view.settings_button)))

    def test_more_about_ark_opens_in_folds(self):
        window = self.make(test_ui.IDLE)
        window.open_view(GAMES)
        view = window.views[GAMES]
        self.assertEqual([fold.title.text() for fold in view.details],
                         ["Maps", "Mods", "Saves and backups", "Hosting on your PC", "Playing together"])
        fold = view.details[0]
        self.assertFalse(fold.expanded)
        fold.header.clicked.emit()
        self.assertTrue(fold.expanded)

    def test_the_game_card_folds_with_everything_about_it_inside(self):
        # the owner (21 Dec): the ARK card folds like the others, and Maps, Mods, saves, hosting and playing together
        # live inside it and fold away with it. Open while it is the only game; this PC remembers a fold.
        from sharever_connect.components import FoldCard
        window = self.make(test_ui.IDLE)
        window.resize(1360, 900)
        window.show()
        window.open_view(GAMES)
        view = window.views[GAMES]
        self.assertIsInstance(view.card, FoldCard)
        self.assertTrue(view.card.expanded, "open: the only game")
        for fold in view.details:
            self.assertTrue(view.card.body.isAncestorOf(fold), fold.title.text())
        self.assertTrue(view.card.header.isAncestorOf(view.settings_button))
        self.assertIs(view.card.title, view.title)
        view.card.header.clicked.emit()
        self.assertFalse(view.card.expanded)
        self.assertIn("ark", window.ui.folded_games)
        for _ in range(60):
            self.app.processEvents()
            if not view.card.motion.running:
                break
        import time
        end = time.monotonic() + 1.0
        while time.monotonic() < end and view.details[0].isVisible():
            self.app.processEvents()
        self.assertFalse(view.details[0].isVisible(), "folded away with the card")
        again = self.make(test_ui.IDLE, folder=self.folder)
        self.assertFalse(again.views[GAMES].card.expanded, "remembered on this PC")
        view.card.header.clicked.emit()
        self.assertNotIn("ark", window.ui.folded_games)

    def test_no_future_game_is_named(self):
        text = " ".join([games.TITLE, games.MORE, games.STEAM_ONLY, *games.DOES,
                         *games.NEEDS, *(" ".join((t, s, *lines)) for _g, t, s, lines in games.DETAILS)])
        for name in ("Rust", "Valheim", "Minecraft", "Palworld", "Ascended", "Conan", "7 Days"):
            self.assertNotIn(name, text)

    def test_see_the_roadmap_opens_home_on_its_games_tab(self):
        """22 Dec, the owner: Games offers the vote itself. "Vote for the next game" opens Home with What's coming
        unfolded (a remembered fold too) on its Games tab, scrolled to the vote tiles, which glow a moment."""
        window = self.make(test_ui.IDLE)
        window.ui.set(ready_done=True)
        window.resize(1360, 900)
        home = window.views[HOME]
        home.refresh()
        roadmap = home.roadmap
        roadmap.set_expanded(False, animate=False)
        roadmap.show_part("features", animate=False)
        self.assertTrue(window.ui.roadmap_folded)
        window.open_view(GAMES)
        vote = window.views[GAMES].vote
        self.assertEqual(vote.text(), games.VOTE)
        self.assertEqual(vote.text(), "Vote for the next game")
        self.assertFalse(vote.icon().isNull(), "a thumbs-up and the words")
        from PySide6.QtCore import Qt
        self.assertEqual(vote.focusPolicy(), Qt.FocusPolicy.NoFocus)
        lit = []
        with patch.object(type(roadmap), "light_votes", lambda card: lit.append(card)):
            vote.click()
            self.assertEqual(window.stack.currentIndex(), HOME)
            self.assertTrue(roadmap.expanded)
            self.assertFalse(window.ui.roadmap_folded, "opened for good, as if clicked")
            self.assertEqual(roadmap.current, "games")
            self.assertIs(roadmap.pages.currentWidget(), roadmap.parts["games"])
            window.page_enter.tween.finish()
            for _ in range(6):
                self.app.processEvents()
        self.assertEqual(lit, [roadmap])
        box = roadmap.vote_box
        self.assertTrue(box.isVisible())
        scroll = window.stack.currentWidget()
        top = box.mapTo(scroll.viewport(), box.rect().topLeft()).y()
        self.assertGreaterEqual(top, 0, "the vote tiles in view")
        self.assertLessEqual(top + box.height(), scroll.viewport().height())

    def test_home_remembers_whats_coming_folded(self):
        window = self.make(test_ui.IDLE)
        window.views[HOME].roadmap.fold.header.clicked.emit()
        self.assertTrue(window.ui.roadmap_folded)
        again = self.make(test_ui.IDLE, folder=self.folder)
        self.assertFalse(again.views[HOME].roadmap.expanded, "remembered on this PC")

    def test_home_still_fits_with_the_votes_open(self):
        """The vote buttons, counts and Top badge make the tiles taller: Home still fits 1360 x 900, beside Get
        ready to play and alone in its row."""
        from tests.test_server_routes import FakeSocial, listing
        for done in (False, True):
            window = self.make(test_ui.IDLE)
            window.guide.close_guide()
            window.ui.set(ready_done=done)
            home = window.views[HOME]
            home.refresh()
            window.resize(1360, 900)
            window.show()
            window.open_view(HOME)
            window.page_enter.tween.finish()
            doc = listing(minecraft_java=True, minecraft_java_votes=3, valheim_votes=1, palworld_votes=0,
                          terraria_votes=2)
            doc["voters"] = 4
            home.roadmap.votes_live(FakeSocial([doc]))
            for _ in range(8):
                self.app.processEvents()
            self.assertTrue(home.roadmap.isVisible())
            self.assertFalse(home.roadmap.tiles["Minecraft"].top_badge.isHidden())
            self.assertEqual(window.stack.currentWidget().verticalScrollBar().maximum(), 0, done)
            window.hide()

    def test_games_offers_the_vote_and_names_no_game(self):
        window = self.make(test_ui.IDLE)
        window.open_view(GAMES)
        view = window.views[GAMES]
        words = " ".join(w.text() for w in view.findChildren(QLabel)) + " ".join(
            b.text() for b in view.findChildren(QPushButton))
        self.assertIn("Pick the next game.", words)
        self.assertEqual(view.pick.text(), games.PICK)
        self.assertEqual(view.discord.text(), "Copy", "the Discord name stays a small Copy, never a link")
        self.assertNotIn("Suggest the next game on Discord", words)
        self.assertNotIn("See the roadmap", words)
        for name in ("Valheim", "Minecraft", "Palworld", "Terraria"):
            self.assertNotIn(name, words + games.VOTE)


class TakeMeThereTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_what_is_asked_most_shows_the_way_there(self):
        window = self.make(test_ui.IDLE)
        page = window.views[HELP]
        for row in page.answers.rows:
            if row.article.slug in help_answers.PLACES:
                self.assertEqual(row.there.text(), help_view.TAKE_ME_THERE)
        self.assertGreaterEqual(sum(row.there is not None for row in page.answers.rows), 3)

    def test_every_help_target_lights_a_visible_control(self):
        # Coordinator check of the owner's ask (20 Dec): every Take me there and popular topic goes to the exact
        # control and lights it, never just a page.
        window = self.make(test_ui.IDLE)
        window.resize(1360, 900)
        window.show()
        pages = {title: page for _, title, _, page in help_view.IN_APP}
        with patch.object(type(window), "report_problem") as reported:
            for title in pages:
                window.open_view(HELP)
                spot = window.take_me_there(pages[title], help_view.TARGETS.get(title))
                self.app.processEvents()
                if help_view.TARGETS.get(title) == "tour":
                    continue   # the tour itself opens (tests/test_help_page.py)
                if help_view.TARGETS.get(title) == "report":
                    self.assertTrue(reported.called, title)
                    continue
                self.assertIsNotNone(spot, title)
                self.assertTrue(spot.isVisible(), title)
                self.assertIs(window.spotlight_target, spot, title)
        # Finding out what's wrong lands on the checks themselves, not on saving a file.
        spot = window.take_me_there(DIAGNOSTICS, "diagnostics")
        self.assertIs(spot, window.views[DIAGNOSTICS].status_card)

    def test_a_setting_answer_opens_its_settings_page_and_lights_the_row(self):
        window = self.make(test_ui.IDLE)
        window.resize(1360, 900)
        spot = window.take_me_there(SETTINGS, "setting:When players join or leave")
        self.assertIsInstance(spot, SettingRow)
        self.assertEqual(window.stack.currentIndex(), SETTINGS)
        self.assertIsNone(window.views[SETTINGS].section, "on the first page")
        self.assertTrue(window.views[SETTINGS].groups["Notifications"].expanded)
        self.app.processEvents()

    def test_check_for_updates_lights_the_button(self):
        window = self.make(test_ui.IDLE)
        spot = window.take_me_there(SETTINGS, "check-updates")
        self.assertIs(spot, window.views[SETTINGS].check_button)
        self.assertIsNone(window.views[SETTINGS].section)

    def test_diagnostics_and_account(self):
        window = self.make(test_ui.IDLE)
        window.take_me_there(HOME, "diagnostics")
        self.assertEqual(window.stack.currentIndex(), DIAGNOSTICS)
        self.assertIs(window.take_me_there(HOME, "account"), window.account)

    def test_the_ask_form_closes_with_back_or_esc_and_sends_nothing(self):
        window = self.make(test_ui.IDLE)
        window.open_view(HELP)
        page = window.views[HELP]
        with patch.object(type(page), "linked", new=property(lambda self: True)):
            page.dark = False
            # One field (build18): the form is the follow-up box, there once an answer is.
            from sharever_connect.views.help_api import Answer
            page.add_answer(Answer("Why?", "Because.", "faq"))
            page.open_ask()
            page.ask_box.motion.finish() if hasattr(page.ask_box, "motion") else None
            self.app.processEvents()
            with patch.object(page.backend, "ask") as asked:
                self.assertTrue(page.back_one())
                asked.assert_not_called()
            self.assertTrue(page.ask_closed)


if __name__ == "__main__":
    unittest.main()
