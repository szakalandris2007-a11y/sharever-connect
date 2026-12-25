"""Mossort step 4: the pages with today's features, and the design review folded into it."""

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QComboBox, QMenu, QVBoxLayout, QWidget

from sharever_connect import components, theme
from sharever_connect.components import AccordionRow, Collapsible, Emblem, SettingRow
from sharever_connect.views.common import HOME, HOSTING, SETTINGS, WORLDS
from tests import test_ui

ROOT = Path(__file__).resolve().parents[1]


class StepFourTests(test_ui.ScreenTests):
    def window(self, state=test_ui.LIVE):
        window = self.make(state)
        window.guide.close_guide()
        return window

    def frames(self, running, step=None):
        """Run a motion to its end; the longest gap between two frames, in ms."""
        gaps, last = [], time.perf_counter()
        for _ in range(100000):
            if not running():
                break
            self.app.processEvents()
            if step is not None:
                step()
            now = time.perf_counter()
            gaps.append(now - last)
            last = now
        return max(gaps or [0]) * 1000

    # ☰ menu ---------------------------------------------------------------------------------
    def test_the_menu_has_the_planned_items_and_the_version_at_the_bottom(self):
        window = self.window()
        window.update_more_menu()
        texts = [action.text() for action in window.more_menu.actions() if action.text() and action.isVisible()]
        # build13 feedback: Save diagnostics, Activity log and Open logs folder are one Diagnostics item.
        self.assertEqual(texts, ["Check for updates", "What's new", "Report a problem", "Diagnostics", "Full screen",
                                 "About", "Quit Sharever"])
        caption = window.version_action.defaultWidget()
        self.assertIn("· Early test", caption.text())
        self.assertIs(window.more_menu.actions()[-1], window.version_action)
        next(a for a in window.more_menu.actions() if a.text() == "Diagnostics").trigger()
        self.assertEqual(window.stack.currentIndex(), 4, "it opens the Diagnostics page")

    def test_menu_icons_sit_in_from_the_edge_with_room_before_the_words(self):
        menu = theme.styled_menu(QMenu())
        action = menu.addAction(components.icon("Alert", "accentHighlight", 16), "Report a problem")
        menu.adjustSize()
        image = menu.grab().toImage()
        box = menu.actionGeometry(action)
        rows = range(box.top() + 2, box.bottom() - 2)

        def first(test, start=0):
            return next(x for x in range(start, image.width()) if any(test(QColor(image.pixel(x, y))) for y in rows))

        glyph = first(lambda c: c.red() > 180 and c.green() < 140 and c.blue() < 160)
        words = first(lambda c: c.lightness() > 200, glyph + 20)
        self.assertGreaterEqual(glyph, 18)          # 6 px menu padding + 12 px item padding (+ the border)
        self.assertGreaterEqual(words - (18 + 16), 11, (glyph, words))   # about 12 px after the 16 px icon box

    def test_help_points_to_save_diagnostics_in_the_menu(self):
        for name in ("views/help.py", "views/support.py", "views/welcome.py"):
            text = (ROOT / "sharever_connect" / name).read_text(encoding="utf-8")
            self.assertNotIn("Help & more", text, name)

    # Home -----------------------------------------------------------------------------------
    def test_home_says_welcome_and_folds_nothing(self):
        window = self.window()
        home = window.views[HOME]
        from sharever_connect.views.welcome import hero_title
        self.assertEqual(home.heading.text(), hero_title(window.ctx))   # a first hello, or Welcome back
        self.assertRegex(home.heading.text(), r"^(Hey, welcome aboard!|Welcome back(, .+)?) 🦖$")
        from sharever_connect.views.welcome import HERO_LINE
        self.assertEqual(home.subtitle.text(), HERO_LINE)   # what Sharever is
        self.assertFalse([c for c in home.findChildren(Collapsible) if c.isVisibleTo(home)])
        self.assertFalse(home.findChildren(AccordionRow))
        panel = home.connection.open_panel()
        panel.motion.finish()
        for tile in (home.account, home.game, home.files):
            self.assertTrue(panel.isAncestorOf(tile))
        panel.hide_now()

    def test_home_shows_one_message_at_a_time(self):
        window = self.window()
        home = window.views[HOME]
        home.welcome.show()
        home.holiday.show()
        home.holiday.key = "test-season"
        home.one_message()
        self.assertTrue(home.holiday.isHidden())
        self.assertIn("test-season", home.belled)

    # Worlds and a world's page ----------------------------------------------------------------
    def test_worlds_are_cards_three_or_four_a_line(self):
        window = self.window()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        # build13 (the owner: use the whole screen): the 1180 px column holds three; a 2560 window's roomy column, four.
        for width, columns in ((1360, 3), (1707, 3), (2560, 4)):
            window.resize(width, 900)
            for _ in range(5):
                self.app.processEvents()
            view.place_rows(view.row_cache, view.row_cache, view.row_order, False)
            self.assertEqual(view.grid_columns(), columns, width)
        cards = view.rows_by_key()
        self.assertTrue(cards)
        for card in cards.values():
            self.assertEqual(card.line.objectName(), "worldCard")
            self.assertIsNone(getattr(card, "details", None))   # no Details toggle: nothing folds out

    def test_a_card_opens_its_worlds_page_with_only_tabs_that_have_something(self):
        window = self.window(test_ui.IDLE)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        key, card = next(iter(view.rows_by_key().items()))
        view.select(key)
        page = window.views[HOSTING]
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertTrue(window.nav[WORLDS].isChecked())
        shown = [k for k, b in page.tab_buttons.items() if not b.isHidden()]
        self.assertNotIn("live", shown)          # nothing runs: no Live tab
        self.assertIn("overview", shown)
        self.assertEqual(page.tab, "overview")
        self.assertGreater(page.overview_layout.count(), 0)   # Overview is never empty
        self.assertEqual(page.title.text(), card.inspect[0])
        if "saves" in shown:
            self.assertGreater(page.saves_layout.count(), 0)
        window.open_view(HOSTING)   # Home's hero, Ctrl+3: the world running here, on Live
        self.assertIsNone(page.key)
        self.assertEqual(page.tab, "live")

    def test_a_worlds_page_has_the_five_tabs_read_only(self):
        """Worlds step 1 (plan rev35): Overview, Settings, Mods, People, Saves for every world; the header's
        state words come from the one state model."""
        from PySide6.QtWidgets import QLabel
        from sharever_connect import world_state
        from sharever_connect.views import world_tabs
        window = self.window(test_ui.IDLE)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        key, card = next(iter(view.rows_by_key().items()))
        view.select(key)
        page = window.views[HOSTING]
        shown = [k for k, b in page.tab_buttons.items() if not b.isHidden()]
        self.assertEqual(shown, ["overview", "settings", "mods", "people", "saves"])
        heading = world_state.header(world_tabs.facts_for(card.source, card.inspect[2]))
        self.assertEqual(page.state.text.text(), heading.label)
        for tab in ("settings", "mods", "people", "saves"):
            page.tab_buttons[tab].click()
            self.assertIs(page.body.currentWidget(), page.panes[tab])
            words = " ".join(item.text() for item in page.panes[tab].findChildren(QLabel))
            self.assertTrue(words.strip(), f"{tab} is never empty")
        settings = " ".join(item.text() for item in page.panes["settings"].findChildren(QLabel))
        self.assertTrue(world_tabs.SETTINGS_READ_ONLY in settings or world_tabs.SETTINGS_UNKNOWN in settings)

    def test_the_running_world_opens_on_live(self):
        window = self.window()
        window.open_view(HOSTING)
        page = window.views[HOSTING]
        self.assertEqual(page.tab, "live")
        self.assertIs(page.body.currentWidget(), page.hosting_view)
        self.assertTrue(page.title.text())
        self.assertIs(page.save, page.hosting_view.save)   # Hosting's controls are where code looks for them

    def test_world_tabs_slide_without_long_frames(self):
        window = self.window(test_ui.IDLE)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        key = next(k for k in view.rows_by_key() if k[0] == "local")
        view.select(key)
        page = window.views[HOSTING]
        if not page.tab_bar.isVisible():
            self.skipTest("one tab only")
        target = "saves" if not page.tab_buttons["saves"].isHidden() else "overview"
        page.tab_buttons[target].click()
        self.assertLess(self.frames(lambda: page.tabs.slide.running), 20)

    def test_every_world_wears_the_rex_emblem(self):
        for size, small in ((84, False), (44, True), (40, True)):
            tile = Emblem("The Island")
            tile.resize(size, size)
            tile.grab()
            self.assertIn((tile.emblem, small), Emblem._renderers)
        for name in ("emblem-rex.svg", "emblem-rex-small.svg"):
            text = (ROOT / "sharever_connect/assets/emblems" / name).read_text(encoding="utf-8")
            self.assertIn('viewBox="0 0 256 256"', text)   # round 2: the deeper reds, in a 256 box
            self.assertIn('aria-label="Dinosaur emblem"', text)
        self.assertEqual((ROOT / "sharever_connect/assets/emblems/emblem-rex.svg").read_text().count("<path"), 24)
        self.assertEqual((ROOT / "sharever_connect/assets/emblems/emblem-rex-small.svg").read_text().count("<path"), 9)

    # Settings ---------------------------------------------------------------------------------
    def test_settings_is_a_few_open_cards_and_the_rest_behind_more_settings(self):
        """0.5.6: what is changed often is on the first page, open; the rest folds under More settings."""
        from sharever_connect.views.setting_rows import OpenCard
        window = self.window()
        settings = window.views[SETTINGS]
        self.assertFalse(settings.findChildren(AccordionRow))
        first = [card.title.text() for card in settings.cards if settings.places[card.title.text()] is None]
        self.assertEqual(first, ["Hosting", "Notifications", "App", "Remove Connect"])
        more = [card for card in settings.cards if settings.places[card.title.text()] == "more"]
        self.assertEqual([card.title.text() for card in more],
                         ["ARK and server files", "Other switches", "Setup and checks", "About Connect"])   # + Mods on this PC where mods work
        for key in settings.section_pages:
            settings.open_section(key)
            self.assertTrue(settings.back_one(), key)
            self.assertIsNone(settings.section)
        self.assertTrue(all(isinstance(card, components.FoldCard) for card in settings.cards))
        self.assertEqual([card.title.text() for card in more if not isinstance(card, OpenCard)], ["About Connect"],
                         "tiles stand open, only the rare ones fold")
        self.assertFalse(more[-1].expanded, "closed on first open")
        settings.open_section("more")
        shown = [card for card in settings.cards if card.isVisibleTo(settings)]
        self.assertEqual(len({card.x() for card in shown}), 1, "one column on a page")

    def test_nothing_from_the_old_settings_is_lost_and_the_search_finds_it(self):
        """Every setting 0.5.5 had, by the name the search finds it under."""
        from sharever_connect import overlays
        window = self.window()
        settings = window.views[SETTINGS]
        rows = {row.title.text() for row in settings.findChildren(SettingRow)}
        for needed in ("Keep running when the window is closed", "Stop when nobody’s playing",
                       "Then shut down this PC", "Steam Family Sharing", "Show the game server window",
                       "ARK: Survival Evolved", "Server storage", "Check server files",
                       "Notifications", "When players join or leave", "Show holiday messages", "Reduce motion",
                       "Setup guide", "Diagnostics", "What's new", "What Connect sends", "Source code",
                       "Support Sharever", "Open-source licenses", "Remove Connect from this PC"):
            with self.subTest(setting=needed):
                self.assertIn(needed, rows)
                self.assertIn(needed, [found[1] for found in overlays.find(window, needed) if found[3] == "Setting"])
        for typed, wanted in (("lid", "Keep running when the lid is closed while hosting"), ("server window", "Show the game server window")):
            if wanted in rows:
                self.assertIn(wanted, [found[1] for found in overlays.find(window, typed)])

    def test_another_part_can_add_its_own_page(self):
        """The card "My game" comes from another part of 0.5.6 through this one call."""
        window = self.window()
        settings = window.views[SETTINGS]
        row = SettingRow("Less grass", "Fewer frames lost")
        settings.add_page("game", "game", "My game", "Only on this PC", [row])
        settings.open_section("game")
        self.assertEqual(settings.section, "game")
        self.assertTrue(row.isVisibleTo(settings))
        self.assertTrue(settings.back_one())
        self.assertFalse(row.isVisibleTo(settings))

    # Review: bell, toasts, dialog, search, selects ----------------------------------------------
    def test_bell_rows_have_a_tile_and_a_crimson_unread_dot(self):
        window = self.window()
        window.toast("World saved", "Island Crew is saved on this PC.", "success")
        window.show_notes()
        panel = window.notes_panel
        row = panel.rows[0]
        self.assertEqual(row.dot.tone, "accent")
        self.assertTrue(row.dot.isVisibleTo(row))
        self.assertTrue(panel.mark.isVisibleTo(panel.holder))
        panel.mark.click()
        self.assertFalse(row.dot.isVisibleTo(row))
        self.assertEqual(panel.log_link.text(), "Open activity log")
        window.bell_menu.hide()

    def test_toasts_share_one_border_and_use_small_buttons(self):
        toast = components.Toast("Your world is ready", "", "success", ("Join world", lambda: None))
        self.assertEqual(toast.action.property("scale"), "small")
        self.assertEqual(toast.action.property("kind"), "secondary")
        sheet = QApplication.instance().styleSheet()
        self.assertNotIn('QFrame#toast[tone="success"]', sheet)

    def test_help_tiles_are_tall_enough_for_their_words(self):
        from sharever_connect.views.common import HELP
        window = self.window()
        window.resize(1360, 900)
        window.open_view(HELP)
        for _ in range(4):
            self.app.processEvents()
        page = window.views[HELP]
        for tile in page.tiles.items + page.around.items:
            self.assertGreaterEqual(tile.height(), tile.layout().minimumSize().height())
            words = tile.line or tile.title
            self.assertLessEqual(words.mapTo(tile, words.rect().bottomLeft()).y(), tile.height() - 8)

    def test_only_a_real_delete_is_dark_red(self):
        window = self.window()
        delete = components.Dialog(window, "Delete Island Crew?", confirm="Delete world", destructive=True)
        stop = components.Dialog(window, "Stop Island Crew?", confirm="Save and stop", destructive=True)
        self.assertEqual(delete.confirm_button.property("kind"), "danger")
        self.assertTrue(hasattr(delete, "tile"))
        self.assertEqual(stop.confirm_button.property("kind"), "primary")
        self.assertTrue(stop.cancel_button.isDefault())
        for dialog in (delete, stop):
            self.assertEqual(dialog.confirm_button.property("scale"), "large")
            dialog.deleteLater()

    def test_search_field_has_its_icon_and_words(self):
        window = self.window()
        window.open_search()
        panel = window.search_panel
        self.assertEqual(panel.field.placeholderText(), "Search")
        self.assertTrue(panel.field.actions())
        self.assertEqual((panel.field.width(), panel.field.height()), (240, 36))
        panel.close_panel()

    def test_a_select_unfolds_like_a_menu(self):
        holder = QWidget()
        combo = theme.Select()
        QVBoxLayout(holder).addWidget(combo)
        combo.addItems(["after 15 min", "after 30 min", "after 60 min"])
        holder.resize(300, 200)
        holder.show()
        for _ in range(3):
            self.app.processEvents()
        combo.showPopup()
        self.app.processEvents()
        menu = combo.popup_list()   # the shared popover (build9 feedback)
        self.assertTrue(menu.motion.running)
        self.assertLess(self.frames(lambda: menu.motion.running), 20)
        combo.hidePopup()
        self.app.processEvents()
        self.assertEqual(menu.state, "closing")
        self.assertLess(self.frames(lambda: menu.motion.running), 20)
        menu.motion.finish()   # frames() gives up after a fixed number of rounds, not a time
        self.assertEqual(menu.state, "closed")
        holder.close()

    def test_the_status_panel_unfolds_without_long_frames(self):
        window = self.window()
        panel = window.views[HOME].connection.open_panel()
        self.assertLess(self.frames(lambda: panel.motion.running), 20)
        panel.hide_now()


# Only this file's own tests: the window helpers come from ScreenTests, its tests run in test_ui.
for _name in dir(test_ui.ScreenTests):
    if _name.startswith("test_") and _name not in StepFourTests.__dict__:
        setattr(StepFourTests, _name, None)
