"""Help (0.5.6): one search that answers from Connect's own articles, four big tiles, what is asked most, a way to be
shown around, a check of this PC, and Still stuck."""
import json
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QPushButton

from sharever_connect.help_articles import library, short_codes
from sharever_connect.views import help as help_view, help_answers
from sharever_connect.views.common import DIAGNOSTICS, GAMES, HELP, SETTINGS, WORLDS
from tests import test_ui


def titles(found):
    return [article.title for article in found]


class AnswerSearchTests(test_ui.unittest.TestCase):
    """help_answers.find: the articles in Connect, without the internet."""

    def first(self, question):
        found = help_answers.find(question)
        self.assertTrue(found, question)
        return found[0].slug

    def test_what_players_type_finds_its_article(self):
        for question, slug in (
                ("friends can't join", "friends-cant-see-my-world"), ("Friends can’t join", "friends-cant-see-my-world"),
                ("how do I restore a backup?", "restore-a-backup"), ("lost progress", "restore-a-backup"),
                ("lag", "connection-slow-relay"), ("mods", "add-mods"), ("mod mismatch", "mod-mismatch"),
                ("my world won't start", "my-world-wont-start"), ("server doesn't start", "my-world-wont-start"),
                ("uninstall", "remove-connect"), ("password", "world-password"), ("forgot password", "i-cant-sign-in"),
                ("username", "change-my-name"), ("new computer", "add-a-pc"), ("dino wipe", "respawn-wild-creatures"),
                ("ram", "not-enough-memory"), ("disk full", "not-enough-disk-space"), ("invite a friend", "invite-friends"),
                ("respa", "respawn-wild-creatures"), ("privacy", "what-does-connect-send"), ("vpn", "vpns-and-sharever")):
            with self.subTest(question=question):
                self.assertEqual(self.first(question), slug)

    def test_an_error_code_finds_its_article(self):
        for typed in ("SV-WORLD-050", "sv world 50", "world 50", "World-50"):
            self.assertEqual([a.slug for a in help_answers.find(typed)], ["connect-cant-reach-sharever"], typed)

    def test_a_short_code_says_what_it_means_and_what_to_do(self):
        for typed in ("s05", "S05", "code S05", "S-05", "it says Try again. (code S05)", "mi az az s05?"):
            with self.subTest(typed=typed):
                self.assertEqual([a.slug for a in help_answers.find(typed)][:2], ["code-S05", "my-world-wont-start"])
                self.assertEqual(help_view.answers(typed)[0].title, "Code S05")
        meaning = help_answers.find("s05")[0]
        self.assertIn("save", meaning.short)
        self.assertTrue(meaning.steps)
        self.assertEqual(help_answers.find("why SV-WORLD-050")[0].slug, "connect-cant-reach-sharever")
        self.assertEqual([a.slug for a in help_answers.find("s05 then f01")][:2], ["code-S05", "code-F01"])
        for typed in ("c4", "s99", "i have 21 mods"):   # no code of Connect's
            self.assertFalse([a for a in help_answers.find(typed) if a.slug.startswith("code-")], typed)

    def test_whole_questions_mistakes_and_hungarian_find_the_answer(self):
        for question, slug in (
                ("stuck on starting", "starting-takes-long"), ("how do I save", "save-and-stop"),
                ("kicked from server", "kicked-by-battleye"), ("how to become admin", "admin-in-ark"),
                ("unban", "kick-or-ban"), ("lost my character", "restore-a-backup"), ("virus", "windows-warns-about-connect"),
                ("import my singleplayer world", "old-ark-saves"), ("minecraft", "which-games-work"),
                ("transfer dino between maps", "move-between-worlds"), ("24/7 server", "play-while-host-is-offline"),
                ("turn off notifications", "turn-off-notifications"), ("ragnarok", "which-map"),
                ("does my friend need the mods", "mod-mismatch"), ("change map", "which-map"), ("uninstal", "remove-connect"),
                ("sevrer wont strat", "my-world-wont-start"), ("restroe backup", "restore-a-backup"),
                ("nem indul a szerver", "my-world-wont-start"), ("mentés visszaállítása", "restore-a-backup"),
                ("jelszó", "world-password"), ("meghívás", "invite-friends"), ("lassú", "connection-slow-relay")):
            with self.subTest(question=question):
                self.assertEqual(self.first(question), slug)

    def test_a_question_about_a_setting_names_the_setting(self):
        for question, words in (("how do I change the taming speed?", "Taming speed"), ("max wild dino level", "creature level"),
                                ("decay", "Buildings stay forever"), ("harvest multiplier", "Harvest amount")):
            with self.subTest(question=question):
                answer = help_view.answers(question)[0]
                self.assertIn(words, answer.title)
                self.assertIsNotNone(help_view.article_place(answer))
        for question in ("how many players", "change map", "pvp", "is it free", "join a friend"):
            self.assertFalse([a for a in help_view.answers(question) if getattr(a, "slug", "").startswith("setting-")], question)

    def test_every_short_code_has_words_and_an_article(self):
        codes = short_codes()
        self.assertGreater(len(codes), 70)
        for code, article in codes.items():
            with self.subTest(code=code):
                self.assertTrue(article.short.endswith("."))
                self.assertIsNotNone(library().article(article.footer))
                self.assertNotEqual(len(article.steps), 1)   # Answer shows a list only from two steps on

    def test_every_code_a_player_can_see_is_explained(self):
        """"(code X00)" in a message that isn't a log line has its words in short-codes-v1.json."""
        import ast
        import re
        missing = {}
        for path in Path(help_view.__file__).resolve().parents[1].rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            quiet = {id(inner) for node in ast.walk(tree) if isinstance(node, (ast.Call, ast.Expr))
                     and (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                          or isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                          and node.func.attr in ("debug", "info", "warning", "error", "exception", "log", "critical"))
                     for inner in ast.walk(node)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in quiet:
                    for code in re.findall(r"\(code ([A-Z]\d{2})\)", node.value):
                        if code not in short_codes():
                            missing.setdefault(code, path.name)
        self.assertEqual(missing, {})

    def test_every_article_is_found_by_its_own_title(self):
        for article in library().articles.values():
            with self.subTest(title=article.title):
                self.assertIn(article, help_answers.find(article.title))

    def test_nothing_is_said_when_nothing_fits(self):
        for question in ("zzzzqqq", "", "a", "how do I", "?!"):
            self.assertEqual(help_answers.find(question), [], question)

    def test_the_tiles_hold_every_article(self):
        held = [article.slug for index in range(len(help_answers.TILES)) for article in help_answers.tile_articles(index)]
        self.assertEqual(sorted(set(held)), sorted(library().articles))
        self.assertEqual(len(help_answers.often()), len(help_answers.OFTEN))

    def test_every_way_to_a_place_names_a_real_article_and_place(self):
        self.assertLessEqual(set(help_answers.PLACES) | set(help_answers.ALSO), set(library().articles))
        for slug in help_answers.PLACES:
            self.assertIsNotNone(help_view.article_place(library().article(slug)), slug)

    def test_the_articles_never_speak_as_i_and_name_todays_settings(self):
        import re
        path = Path(help_view.__file__).resolve().parents[1] / "assets" / "help-articles-v1.json"
        for article in json.loads(path.read_text(encoding="utf-8"))["articles"]:
            words = " ".join([article["short"], article["more"], article["why"], *article["steps"]])
            self.assertIsNone(re.search(r"(?<![\w'’])(I|I'll|I'm|me|my side|we|our)(?![\w'’])", words), article["slug"])
            self.assertNotIn("Worlds and hosting", words)
            self.assertNotIn("choose Network", words)


class HelpPageTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def page(self, width=1360, height=900):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(width, height)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HELP)
        window.page_enter.tween.finish()
        self.pump()
        return window, window.views[HELP]

    def pump(self, times=6):
        for _ in range(times):
            self.app.processEvents()

    def search(self, page, words):
        page.search.setText(words)
        page.run_search()
        self.pump()

    def test_the_search_is_first_and_the_tiles_come_after(self):
        for width, columns in ((1360, 4), (2560, 4), (900, 2)):
            _, page = self.page(width, 900 if width > 900 else 640)
            self.assertEqual(page.heading.text(), "What do you need?")
            self.assertEqual(page.search.placeholderText(), "Friends can’t join")
            self.assertEqual(page.search.height(), 56)
            self.assertLessEqual(page.search.width(), 680)
            self.assertEqual(page.tiles.columns, columns, width)
            self.assertEqual(page.around.columns, columns, width)
            for tile in page.tiles.items + page.around.items:
                self.assertEqual(tile.title.text(), tile.title.fontMetrics().elidedText(
                    tile.title.text(), test_ui.Qt.TextElideMode.ElideRight, tile.title.width()), "never cut")
            self.assertLess(page.search.mapTo(page, page.search.rect().bottomLeft()).y(),
                            page.tiles.mapTo(page, page.tiles.rect().topLeft()).y())
            self.doCleanups()

    def test_a_tile_puts_its_answers_in_the_list_and_back(self):
        _, page = self.page()
        self.assertEqual(page.list_title.text(), "Asked most often")
        often = [row.article.title for row in page.answers.rows]
        page.tiles.items[1].click()
        self.assertEqual(page.list_title.text(), page.tiles.items[1].title.text())
        self.assertTrue(page.tiles.items[1].property("chosen"))
        self.assertEqual(len(page.answers.rows), help_answers.SHORT_LIST)
        self.assertTrue(page.answers.foot.isVisibleTo(page))
        page.answers.all.click()
        self.assertEqual(len(page.answers.rows), len(help_answers.tile_articles(1)))
        self.assertFalse(page.answers.foot.isVisibleTo(page))
        page.tiles.items[2].click()
        self.assertFalse(page.tiles.items[1].property("chosen"))
        page.tiles.items[2].click()
        self.assertEqual([row.article.title for row in page.answers.rows], often)

    def test_an_answer_opens_in_place_with_its_steps_and_its_way_there(self):
        window, page = self.page()
        row = next(r for r in page.answers.rows if r.article.slug == "restore-a-backup")
        self.assertFalse(row.expanded)
        row.set_expanded(True, animate=False)
        self.assertEqual([s.text() for s in row.steps], list(map(help_answers.step_words, row.article.steps)))
        with patch.object(type(window), "take_me_there") as went:
            row.there.click()
        self.assertEqual(went.call_args.args, (WORLDS, "world-card"))
        self.assertEqual(help_answers.step_words("Open Settings and find Hosting. [Open Settings]"),
                         "Open Settings and find Hosting.")

    def test_the_best_answer_is_open_and_the_site_is_not_asked(self):
        _, page = self.page()
        with patch.object(page.backend, "search") as asked:
            self.search(page, "friends can't join")
        asked.assert_not_called()
        self.assertFalse(page.front.isVisibleTo(page))
        self.assertTrue(page.result_rows[0].expanded)
        self.assertFalse(any(row.expanded for row in page.result_rows[1:]))
        for row in page.result_rows:
            self.assertGreaterEqual(row.height(), row.minimumSizeHint().height())
        same = list(page.result_rows)
        page.run_search()
        self.assertEqual(page.result_rows, same, "the same words: the rows stay as they are")
        self.search(page, "")
        self.assertTrue(page.front.isVisibleTo(page))
        self.assertFalse(page.results_card.isVisibleTo(page))
        self.assertFalse(page.ask_row.isVisibleTo(page))

    def test_a_place_no_article_is_about_is_found_too(self):
        window, page = self.page()
        self.search(page, "tour")
        self.assertIsInstance(page.result_rows[0], help_view.PlaceRow)
        with patch.object(type(window), "open_tour") as opened:
            page.result_rows[0].open.click()
        opened.assert_called_once_with(0)

    def test_the_help_site_is_asked_only_without_an_answer_of_its_own(self):
        from sharever_connect.views.help_api import SearchResult
        _, page = self.page()

        def busy(query):
            page.backend.query, page.backend.search_state = query, "busy"
        with patch.object(page.backend, "search", side_effect=busy) as asked:
            self.search(page, "zzzzqqq")
        asked.assert_called_once_with("zzzzqqq")
        self.assertEqual(page.empty.text(), help_view.LOOKING)
        page.backend.results = [SearchResult(str(i), f"Answer {i}", "Words.", "https://sharever.app/help/x")
                                for i in range(3)]
        page.backend.search_state = "done"
        page.update_from_backend()
        self.pump(10)
        self.assertEqual(len(page.result_rows), 3)
        self.assertFalse(page.empty.isVisibleTo(page))
        for row in page.result_rows:
            for part in row.findChildren(QLabel):
                if part.isVisibleTo(row):
                    self.assertGreaterEqual(part.height(), part.fontMetrics().height(), part.text())

    def test_the_tour_is_always_there(self):
        window, page = self.page()
        for done, line in ((False, help_view.TOUR_LINE), (True, "Take it again any time")):
            window.ui.set(tour_done=done)
            page.refresh_guides()
            self.assertTrue(page.tour_tile.isVisible())
            self.assertEqual(page.tour_tile.line.text(), line)
            self.assertEqual(page.tour_tile.check.isVisibleTo(page.tour_tile), done)
            with patch.object(type(window), "open_tour") as opened:
                page.tour_tile.click()
            opened.assert_called_once_with(0)

    def test_the_guides_walk_the_steps_left_on_this_pc(self):
        from sharever_connect.views import guides
        window, page = self.page()
        found = guides.guides(window.ctx, window.ui)
        self.assertEqual([tile.title.text() for tile in page.guide_cards], [guide.title for guide in found])
        for tile, guide in zip(page.guide_cards, found):
            self.assertEqual(tile.line.text(), "Done" if guide.done else guide.tag.removeprefix("Guide · "))
            self.assertEqual(tile.check.isVisibleTo(tile), guide.done)
        with patch.object(type(window.tour), "open_walk") as walked:
            for tile in page.guide_cards:
                tile.click()
        self.assertEqual([call.args[0] for call in walked.call_args_list], [guide.title for guide in found])

    def test_check_now_says_what_it_found_here(self):
        window, page = self.page()
        diagnostics = window.views[DIAGNOSTICS]
        with patch.object(diagnostics, "problem", return_value=("ARK: Not found.", "diagnostics_ark")):
            page.check.click()
        self.assertEqual(page.check_title.text(), diagnostics.headline.text())
        self.assertEqual(page.check_line.text(), "ARK: Not found.")
        self.assertEqual(page.check.text(), "Check again")
        page.check_details.click()
        self.assertEqual(window.stack.currentIndex(), DIAGNOSTICS)

    def test_one_field_and_the_ai_warning_only_on_ai_answers(self):
        # build18 (the owner, card "Egy mező mindenre"): one field searches and asks; "can be wrong" sits on the
        # AI answer's chip only, never on the page before.
        from sharever_connect.views.help_api import Answer
        _window, page = self.page()
        self.assertFalse(page.ask_box.isVisibleTo(page), "no second field before an answer")
        shown = " ".join(w.text() for w in page.findChildren(QLabel) if w.isVisibleTo(page))
        self.assertNotIn("can be wrong", shown)
        self.assertNotIn(" AI", f" {shown} ".replace("no AI", ""))
        page.add_answer(Answer("Why?", "1. One\n2. Two", "ai"))
        page.add_answer(Answer("How?", "Ready.", "faq"))
        self.assertEqual([c.source.text() for c in page.cards], ["AI answer · can be wrong", "Ready answer · no AI"])
        self.assertEqual([c.chip.property("tone") for c in page.cards], ["warning", "success"])

    def test_still_stuck_offers_discord_and_a_report(self):
        window, page = self.page()
        self.assertIn("Still stuck?", [w.text() for w in page.stuck.findChildren(QLabel)])
        self.assertEqual(page.discord.text(), "uborka.a")
        page.discord.click()
        self.assertEqual(QGuiApplication.clipboard().text(), "uborka.a")
        with patch.object(type(window), "report_problem") as report:
            page.report.click()
        report.assert_called_once()
        self.search(page, "zzzzqqq")
        self.assertTrue(page.stuck.isVisibleTo(page), "there while searching too")
        page.games.clicked.emit()
        self.assertEqual(window.stack.currentIndex(), GAMES)

    def test_asking_comes_under_what_was_found(self):
        _window, page = self.page()
        with patch.object(type(page), "linked", new=property(lambda self: False)):
            self.search(page, "friend")
            page.refresh()
            self.assertTrue(page.ask_row.isVisible())
            self.assertTrue(page.unlinked.isVisible())
            self.assertFalse(page.ask_top.isVisible())
            self.assertFalse(page.include.isVisible())
            self.assertIn("Sign in to ask a question.", [w.text() for w in page.unlinked.findChildren(QLabel)])
        with patch.object(type(page), "linked", new=property(lambda self: True)):
            page.refresh()
            self.assertFalse(page.unlinked.isVisible())
            self.assertTrue(page.ask_top.isVisible())
            self.assertTrue(page.include.isVisible())
            self.assertFalse(page.include.isChecked())

    def test_nothing_takes_the_keyboard_but_the_fields(self):
        _window, page = self.page()
        for widget in page.findChildren(QPushButton):
            if widget.isVisible():
                self.assertEqual(widget.focusPolicy() & test_ui.Qt.FocusPolicy.TabFocus,
                                 test_ui.Qt.FocusPolicy.NoFocus, widget.accessibleName() or widget.text())

    def test_a_setting_an_answer_is_about_is_named_as_it_is(self):
        """Each "setting:" way there is a row that Settings has."""
        import re
        source = "".join((Path(help_view.__file__).parent / name).read_text(encoding="utf-8")
                         for name in ("settings.py", "account.py"))
        for place in help_answers.PLACES.values():
            if not isinstance(place, str) and place[1].startswith("setting:"):
                self.assertEqual(place[0], SETTINGS)
                self.assertTrue(re.search(re.escape(f'"{place[1][8:]}"'), source), place[1])
