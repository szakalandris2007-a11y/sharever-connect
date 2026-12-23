"""Round 2, step 5: Home is a welcome. The hero card, How it works, Get ready to play until it's done for good,
Good to know, and a slim bar for a world running here. No worlds list."""
from unittest.mock import patch

from PySide6.QtCore import QPoint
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

    def test_welcome_back_once_this_pc_has_played(self):
        from types import SimpleNamespace as NS
        from sharever_connect.views.welcome import BACK_TITLE, HERO_TITLE, hero_title
        self.assertEqual(hero_title(NS(ui=NS(hosted=False, invited=False), device=None)), HERO_TITLE)
        self.assertEqual(hero_title(NS(ui=NS(hosted=True, invited=False), device=None)), BACK_TITLE)
        self.assertEqual(hero_title(NS(ui=NS(hosted=False, invited=True), device=NS(account_name="  Bea \n K "))),
                         "Welcome back, Bea K 🦖")
        self.assertEqual(hero_title(NS(ui=None, device=None)), HERO_TITLE)

    def test_the_hero_card_says_hello_in_owner_words(self):
        window, home = self.home()
        hero = home.welcome
        self.assertEqual(hero.eyebrow.text(), "EARLY TEST")
        self.assertEqual(hero.title.text(), "Hey, welcome aboard! 🦖")
        self.assertEqual(hero.line.text(), "Play with your friends on your own PCs. No rented servers, no worries.")
        self.assertEqual(hero.note.text(), welcome.HERO_NOTE)
        self.assertEqual(hero.note.text(), "Early test, made by me alone. If something breaks, tell me and I'll "
                                           "try to fix it.")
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

    def test_this_pcs_status_pill_sits_above_the_tour_not_in_it(self):
        """build13 plan: the Sharever tour replaced How it works and Good to know; the pill the owner liked stays,
        on its own line between the welcome and the tour (21 Dec: in the tour's card it looked like the tour's)."""
        window, home = self.home()
        self.assertFalse(home.tour.isAncestorOf(home.connection))
        self.assertTrue(home.status_row.isAncestorOf(home.connection))
        pill = home.connection.mapTo(home, QPoint(0, 0))
        tour = home.tour.mapTo(home, QPoint(0, 0))
        self.assertLess(pill.y() + home.connection.height(), tour.y(), "above the tour card")
        self.assertEqual(pill.x() + home.connection.width(), tour.x() + home.tour.width(), "at the page's right edge")
        self.assertTrue(home.connection.text.text().startswith("Connected · "))
        texts = self.texts(home)
        self.assertIn("Take the Sharever tour", texts)
        for gone in ("How it works", "Good to know", "Pick a world", "Closing the window is fine"):
            self.assertNotIn(gone, texts)
        self.assertLess(home.welcome.y(), home.tour.y())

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

    def test_get_ready_and_whats_coming_sit_side_by_side(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        for _ in range(6):
            self.app.processEvents()
        self.assertEqual(home.setup.y(), home.roadmap.y())
        self.assertEqual(home.roadmap.x() - (home.setup.x() + home.setup.width()), 16)
        self.assertLessEqual(abs(home.setup.width() - home.roadmap.width()), 1)
        window.resize(820, 760)
        for _ in range(6):
            self.app.processEvents()
        self.assertLess(home.setup.y(), home.roadmap.y(), "one under the other when narrow")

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
        self.assertTrue(card.next_text.isHidden(), "no Next line: the arrow marks the step (21 Dec)")
        arrows = {key: arrow for key, arrow in card.arrows.items() if not arrow.isHidden()}
        self.assertEqual(list(arrows), ["ark"], "one arrow, on the current step")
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
            self.assertFalse(card.arrows["link"].isHidden())
            self.assertFalse(card.actions["link"].isHidden())
        first_open = next(key for key, _, finished in card.checklist() if not finished)
        self.assertTrue(card.items[first_open][0].current)
        self.assertEqual(sum(1 for mark, _ in card.items.values() if mark.done), len(done), "one check per done step")

    def test_hero_buttons_are_the_big_size(self):
        window, home = self.home()
        for big in (home.welcome.start, home.welcome.report):
            self.assertEqual(big.property("scale"), "hero")
            self.assertEqual(big.height(), 44)

    def test_whats_coming_takes_the_row_without_the_checklist(self):
        window, home = self.home(test_ui.IDLE)
        window.ui.set(ready_done=True)
        home.refresh()
        self.assertTrue(home.setup.isHidden())
        self.assertFalse(home.roadmap.isHidden())

    def test_whats_coming_takes_the_ready_cards_place_and_fits(self):
        """build13 plan: the roadmap shows once getting ready is done, and Home still fits 1360 x 900."""
        window = self.make(test_ui.IDLE)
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
        self.assertTrue(home.setup.isHidden())
        self.assertTrue(home.roadmap.isVisible())
        self.assertEqual(window.stack.currentWidget().verticalScrollBar().maximum(), 0)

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
        self.assertTrue(home.roadmap.isHidden(), "the running world's bar takes its room")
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
    """build13 (the owner): Home says Sharever is free forever, and a quiet link leads to the detailed story on
    sharever.app once that page exists."""
    locals().update({n: None for n in dir(HomeWelcomeTests) if n.startswith("test_")})

    def test_the_welcome_says_ill_try_to_fix_it_and_no_free_promise(self):
        # the owner (20 Dec): no "free…" on Home, and an honest "I'll try to fix it"; Discord for direct help.
        _window, home = self.home()
        self.assertIn("I'll try to fix it", home.welcome.note.text())
        self.assertNotIn("Free", home.welcome.note.text())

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
