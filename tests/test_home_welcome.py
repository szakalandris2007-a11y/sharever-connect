"""Round 2, step 5: Home is a welcome. The hero card, How it works, Get ready to play until it's done for good,
Good to know, and a slim bar for a world running here. No worlds list."""
from unittest.mock import patch

from PySide6.QtWidgets import QLabel, QWidget

from sharever_connect.local import Preferences, valid_preference
from sharever_connect.views import guide, welcome
from sharever_connect.views.common import HOME, WORLDS
from tests import test_ui


class HomeWelcomeTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def home(self, evidence=test_ui.IDLE):
        window = self.make(evidence)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.open_view(HOME)
        window.page_enter.tween.finish()
        for _ in range(4):
            self.app.processEvents()
        return window, window.views[HOME]

    def texts(self, widget):
        return [label.text() for label in widget.findChildren(QLabel)]

    def test_the_hero_card_says_hello_in_andras_words(self):
        window, home = self.home()
        hero = home.welcome
        self.assertEqual(hero.eyebrow.text(), "EARLY TEST")
        self.assertEqual(hero.title.text(), "Hey, welcome to Sharever 🦖")
        self.assertEqual(hero.line.text(), "Play with your friends on your own PCs. No rented servers.")
        self.assertEqual(hero.note.text(), "I'm building Sharever alone, so things might break. When they do, tell "
                                           "me and I'll fix it. Have fun out there!")
        self.assertEqual(hero.note.property("role"), "muted")
        self.assertEqual((hero.start.text(), hero.start.property("kind")), ("Start a world", "primary"))
        self.assertEqual((hero.report.text(), hero.report.property("kind")), ("Report a problem", "secondary"))
        self.assertTrue(hero.art_visible())
        words_right = hero.words_box.x() + hero.words_box.width()
        self.assertLessEqual(words_right, hero.card.width() - welcome.ART_KEEPS + 34, "the right side is the art's")

    def test_start_a_world_opens_worlds_and_report_opens_the_report(self):
        window, home = self.home()
        with patch.object(type(window), "report_problem") as report:   # the real one is a modal dialog
            home.welcome.report.click()
        report.assert_called_once()
        home.welcome.start.click()
        self.assertEqual(window.stack.currentIndex(), WORLDS)

    def test_the_hero_art_fills_the_cards_right_side(self):
        """Design review: the scene 560 px wide on the card's bottom edge, the rex 214 px at right 36 / bottom -6,
        the bronto 104 px at right 250 / bottom 34, and a shade to #2A0A0E across the right half."""
        window, home = self.home()
        card = home.welcome.card
        self.assertEqual(card.accessibleName(), "Hills at sunset")
        self.assertEqual(welcome.SCENE_SIZE, (560, 232))
        self.assertEqual((welcome.REX, welcome.BRONTO), ((36, -6, 214), (250, 34, 104)))
        self.assertEqual(welcome.SHADE, "#2A0A0E")
        self.assertTrue(welcome.HeroCard.scene().isValid())
        for part in ('r="150" fill="url(#sun)"', 'r="44" fill="#E5202E" opacity=".5"', 'fill="#3A0D12"',
                     'fill="#24080B"', 'fill="#140506"', 'stop-opacity=".55"', 'stop-opacity=".16"'):
            self.assertIn(part, welcome.SCENE_SVG)
        image = card.picture().toImage()
        ratio = card.devicePixelRatioF()
        rex = image.pixelColor(int((card.width() - 36 - 107) * ratio), int((card.height() - 60) * ratio))
        self.assertGreater(rex.alpha(), 0, "the rex is drawn in the bottom-right")
        self.assertEqual(image.pixelColor(int(20 * ratio), int(20 * ratio)).alpha(), 0, "nothing under the words")
        card.picture()
        cached = len(welcome.HeroCard._pictures)
        card.picture()
        self.assertEqual(len(welcome.HeroCard._pictures), cached, "drawn once per size, then copied")

    def test_a_narrow_window_puts_the_hills_aside(self):
        window, home = self.home()
        window.resize(820, 760)
        for _ in range(6):
            self.app.processEvents()
        self.assertFalse(home.welcome.art_visible())
        window.resize(1360, 900)
        for _ in range(6):
            self.app.processEvents()
        self.assertTrue(home.welcome.art_visible())

    def test_how_it_works_has_the_status_pill_and_three_steps(self):
        from sharever_connect.views.home import StepPicture
        window, home = self.home()
        self.assertNotEqual(home.how.objectName(), "card", "no outer card")
        self.assertEqual(home.how_title.property("role"), "card-title")
        self.assertEqual(len(home.steps), 3)
        self.assertEqual(len({step.y() for step in home.steps}), 1, "three in a row")
        for step, kind in zip(home.steps, ("globe", "start", "friends")):
            picture = step.findChild(StepPicture)
            self.assertEqual((picture.kind, picture.width()), (kind, 64))   # build11: Mossort-sized
            self.assertFalse(picture.grab().isNull())
            badge = [w for w in step.findChildren(QLabel) if w.property("role") == "step-number"][0]
            self.assertEqual(badge.size().width(), 26)
            self.assertLess(picture.x(), badge.x(), "the picture on the left")
        self.assertTrue(home.how.isAncestorOf(home.connection))
        self.assertTrue(home.connection.text.text().startswith("Connected · "))
        texts = self.texts(home.how)
        self.assertIn("How it works", texts)
        for step in ("Pick a world", "Press Start", "Friends join", "1", "2", "3"):
            self.assertIn(step, texts)

    def test_good_to_know_has_three_items(self):
        window, home = self.home()
        texts = self.texts(home.good)
        self.assertEqual(texts[0], "Good to know")
        for title in ("Closing the window is fine", "Your progress travels with the world", "Private by design"):
            self.assertIn(title, texts)

    def test_home_shows_no_worlds_list(self):
        window, home = self.home(test_ui.LIVE)
        rows = [w for w in home.findChildren(QWidget) if getattr(w, "world_key", None) is not None]
        self.assertEqual(rows, [])

    def test_the_running_bar_shows_only_while_a_world_runs(self):
        window, home = self.home(test_ui.IDLE)
        self.assertFalse(home.hero.isVisibleTo(home))
        self.observe(test_ui.LIVE)
        from sharever_connect import components
        components.Reveal.of(home.hero).finish()
        self.assertTrue(home.hero.isVisibleTo(home))
        self.assertEqual(home.hero.objectName(), "runningBar")
        self.assertLess(home.hero.height(), 90, "a slim bar, not the old hero")
        # One line (design review): picture, "NAME is running" over the facts, then the tag and Join.
        self.assertEqual((home.hero_map.width(), home.hero_map.height()), (40, 40))
        self.assertEqual(home.world_title.text(), "Island Crew is running")
        self.assertEqual(home.world_title.property("role"), "bar-title")
        self.assertEqual(home.pill.text.text(), "Running")
        self.assertEqual(home.world_meta.text().count("playing"), 1, "N playing once")
        self.assertLess(home.world_title.x(), home.pill.x(), "the tag after the name")
        self.assertLess(home.pill.x(), home.primary.x())
        for _ in range(4):
            self.app.processEvents()
        self.assertTrue(home.now_box.isVisibleTo(home))
        self.assertLess(home.now_box.y(), home.welcome.y(), "at the top")

    def test_get_ready_lists_four_steps_with_a_count(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        card = home.setup
        self.assertEqual(card.title.text(), "Get ready to play")
        self.assertEqual([name.text() for _, name in card.items.values()],
                         ["Sign in", "Find your game on this PC", "Get the server files", "Invite a friend"])
        with patch.object(card.progress, "done", side_effect=lambda key: key == "link"):
            card.refresh()
            self.assertEqual(card.count.text(), "1 of 4 done")
            self.assertEqual(card.meter.value, 0.25)

    def test_invite_opens_the_guide_at_the_invite_step(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        self.assertEqual(home.setup.invite.text(), "Invite")
        self.assertIs(home.setup.invite, home.setup.actions["invite"])
        with patch.object(type(window), "open_guide") as opened:
            home.setup.invite.click()
        opened.assert_called_once_with(guide.STEPS.index("invite"))

    def test_all_four_done_hides_it_for_good(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        self.assertTrue(home.setup.isVisibleTo(home))
        with patch.object(home.setup.progress, "done", return_value=True):
            home.refresh()
        self.assertTrue(window.ui.ready_done)
        self.assertFalse(home.setup.isVisibleTo(home))
        home.refresh()   # a step that later reads as undone (ARK moved) doesn't bring it back
        self.assertFalse(home.setup.isVisibleTo(home))
        self.assertFalse(home.show_setup.isVisible())
        again = self.fresh(folder=self.folder)
        again.guide.close_guide()
        again.views[HOME].refresh()
        self.assertFalse(again.views[HOME].setup.isVisibleTo(again.views[HOME]))

    def test_ready_done_is_a_stored_preference(self):
        self.assertFalse(Preferences().ready_done)
        self.assertTrue(valid_preference("ready_done", True))
        self.assertFalse(valid_preference("ready_done", "yes"))

    def test_get_ready_and_good_to_know_sit_side_by_side(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        for _ in range(6):
            self.app.processEvents()
        self.assertEqual(home.setup.y(), home.good.y())
        self.assertEqual(home.good.x() - (home.setup.x() + home.setup.width()), 16)
        self.assertLessEqual(abs(home.setup.width() - home.good.width()), 1)
        window.resize(820, 760)
        for _ in range(6):
            self.app.processEvents()
        self.assertLess(home.setup.y(), home.good.y(), "one under the other when narrow")

    def test_the_checklist_is_quiet_rows_with_a_red_bar(self):
        from sharever_connect.components import divider as _d
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        card = home.setup
        self.assertEqual(card.meter.tone, "accent")
        self.assertEqual({row.height() for row in card.rows} | {row.minimumHeight() for row in card.rows}, {36})
        self.assertFalse([w for w in card.findChildren(QWidget) if w.objectName() == "divider"], "no lines")
        with patch.object(card.progress, "done", side_effect=lambda key: key == "link"):
            card.refresh()
        done = {key: name.property("done") for key, (_, name) in card.items.items()}
        self.assertEqual(done, {"link": True, "ark": False, "files": False, "invite": False})
        # Three states: done filled green, the current one lit with its own button, the rest grey rings.
        marks = {key: mark for key, (mark, _) in card.items.items()}
        self.assertTrue(marks["link"].done and marks["link"].filled)
        self.assertTrue(marks["ark"].current and not marks["ark"].done)
        self.assertFalse(marks["files"].current or marks["files"].done)
        shown = [key for key, action in card.actions.items() if not action.isHidden()]
        self.assertEqual(shown, ["ark"])
        self.assertEqual(card.actions["ark"].text(), "Find")
        self.assertTrue(card.next_text.text().startswith("Next: "))
        self.assertEqual(card.resume.text(), "Open the setup guide")

    def test_report_a_problem_wears_the_bug(self):
        source = (welcome.__file__)
        text = open(source, encoding="utf-8").read()
        self.assertIn('button("Report a problem", report, "secondary", "bug")', text)

    def test_a_new_pc_sees_the_whole_welcome_without_scrolling(self):
        """Design review: nothing running, getting ready, at 1360 x 900 the page fits one screen."""
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HOME)
        window.page_enter.tween.finish()
        for _ in range(8):
            self.app.processEvents()
        self.assertTrue(home.setup.isVisible())
        self.assertFalse(home.now_box.isVisible(), "nothing running: no empty slot above the welcome")
        scroll = window.stack.currentWidget()
        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)

    def test_the_count_next_line_and_pill_tell_the_same_story(self):
        """Design review: one source. Not linked: the pill says so, Sign in is the current step, the count
        leaves it out and Next asks for it. Linked: all three move on together."""
        from sharever_connect.device_session import ConnectionState
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        card = home.setup
        linked = window.ctx.device.connection.state is ConnectionState.CONNECTED
        done = [key for key, _, finished in card.checklist() if finished]
        self.assertEqual(card.count.text(), f"{len(done)} of 4 done")
        self.assertEqual(card.items["link"][0].done, linked)
        self.assertEqual("link" in done, linked)
        if not linked:
            self.assertTrue(home.connection.text.text().startswith("Not signed in"))
            self.assertTrue(card.items["link"][0].current)
            self.assertEqual(card.next_text.text(), "Next: sign in to your Sharever account.")
            self.assertFalse(card.actions["link"].isHidden())
        first_open = next(key for key, _, finished in card.checklist() if not finished)
        self.assertTrue(card.items[first_open][0].current)
        self.assertEqual(sum(1 for mark, _ in card.items.values() if mark.done), len(done), "one check per done step")

    def test_step_pictures_are_in_colour(self):
        from sharever_connect.views import home as home_module
        self.assertEqual((home_module.STEP_GLYPH, home_module.STEP_BACK, home_module.STEP_BADGE),
                         ("#FF5A5F", "#C81723", "#E5202E"))
        self.assertIn(home_module.STEP_BACK, home_module.STEP_SVG["friends"])
        window, home = self.home()
        for step in home.steps[1:]:
            from sharever_connect.views.home import StepPicture
            image = step.findChild(StepPicture).grab().toImage()
            reds = sum(1 for y in range(0, image.height(), 4) for x in range(0, image.width(), 4)
                       if image.pixelColor(x, y).red() > 180)
            self.assertGreater(reds, 20, "a bright glyph, not a dark hole")

    def test_hero_buttons_are_the_big_size(self):
        window, home = self.home()
        for big in (home.welcome.start, home.welcome.report):
            self.assertEqual(big.property("scale"), "hero")
            self.assertEqual(big.height(), 44)
        step_text = [w for w in home.steps[0].findChildren(QLabel) if w.wordWrap()]
        self.assertEqual({w.property("role") for w in step_text}, {"muted"})

    def test_good_to_know_turns_into_three_columns_without_the_checklist(self):
        window, home = self.home(test_ui.LIVE)
        window.ui.set(ready_done=True)
        home.refresh()
        self.assertTrue(home.setup.isHidden())
        self.assertTrue(home.good_rows.isHidden())
        self.assertFalse(home.good_columns.isHidden())
        self.assertFalse([w for w in home.good_columns.findChildren(QWidget) if w.objectName() == "divider"])

    def test_a_running_world_still_fits_one_screen(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.ui.set(ready_done=True)
        home = window.views[HOME]
        home.refresh()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HOME)
        window.page_enter.tween.finish()
        for _ in range(8):
            self.app.processEvents()
        self.assertTrue(home.hero.isVisible())
        self.assertEqual(window.stack.currentWidget().verticalScrollBar().maximum(), 0)

    def test_each_steps_button_fits_its_row_when_current(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        card = home.setup
        order = ["link", "ark", "files", "invite"]
        for index, key in enumerate(order):
            with patch.object(card.progress, "done", side_effect=lambda k, i=index: order.index(k) < i):
                card.refresh()
                for _ in range(4):
                    self.app.processEvents()
                action = card.actions[key]
                self.assertTrue(action.isVisible(), key)
                row = card.rows[index]
                self.assertEqual(action.property("scale"), "small")
                self.assertGreaterEqual(action.y(), 0, key)
                self.assertLessEqual(action.y() + action.height(), row.height(), f"{key}: nothing cut")
                self.assertGreaterEqual(action.height(), action.sizeHint().height(), key)


class FreeForeverTests(HomeWelcomeTests):
    """build13 (András): Home says Sharever is free forever, and a quiet link leads to the detailed story on
    sharever.app once that page exists."""
    locals().update({n: None for n in dir(HomeWelcomeTests) if n.startswith("test_")})

    def test_good_to_know_says_free_forever(self):
        from sharever_connect.views.home import GOOD_TO_KNOW
        self.assertEqual(len(GOOD_TO_KNOW), 4, "an even set")
        self.assertEqual(GOOD_TO_KNOW[-1][1:], ("Free, forever", "No Pro version, no subscription. Support is optional."))
        _window, home = self.home()
        self.assertIn("Free, forever", self.texts(home))

    def test_the_detail_link_hides_while_the_page_does_not_exist(self):
        _window, home = self.home()
        self.assertFalse(home.how_detail.isVisible())
        with patch.object(home.ctx, "open_web") as opened:
            home.open_how_detail()
        opened.assert_not_called()

    def test_the_detail_link_opens_the_page_once_it_exists(self):
        import sharever_connect
        with patch.object(sharever_connect, "HOW_IT_WORKS_PATH", "/how-it-works"):
            _window, home = self.home()
            self.assertTrue(home.how_detail.isVisible())
            self.assertEqual(home.how_detail.text(), "How it works in detail")
            with patch.object(home.ctx, "open_web") as opened:
                home.how_detail.click()
            opened.assert_called_once_with("/how-it-works")
