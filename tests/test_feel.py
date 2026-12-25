"""Feel and behaviour after build8 (the owner's notes): every frame cheap at 4K, menus that close from their own
button, hover that only fades a background, no keyboard-navigation visuals, busy buttons, sections that fold
ease-in-out with a fade, and "Check for updates" as a card inside the window."""
import re
import time
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from sharever_connect import components, theme
from sharever_connect.components import Emblem, FadeCover, Reveal, Spinner, card, update_busy
from sharever_connect.views.common import HOME, SETTINGS, WORLDS
from tests import test_shell_motion

FRAME_BUDGET_S = test_shell_motion.FRAME_BUDGET_S


class FeelTests(test_shell_motion.ShellMotionTests):
    locals().update({n: None for n in dir(test_shell_motion.ShellMotionTests) if n.startswith("test_")})

    # Page change -------------------------------------------------------------------------------
    def test_a_page_change_whose_clock_stands_still_ends_by_itself(self):
        """The black page (23 Dec): the column must show the page even if nothing ever moves the fade on."""
        backdrop = QWidget()
        stack = QWidget(backdrop)
        fade = theme.ColumnFade(backdrop, stack)
        fade.show()
        fade.tween.active, fade.phase = True, "hold"
        fade.rescue.start(1)
        end = time.monotonic() + 2
        while fade.running and time.monotonic() < end:
            QApplication.processEvents()
        self.assertFalse(fade.running)
        self.assertTrue(fade.isHidden())
        self.assertFalse(fade.rescue.isActive())
        self.assertGreater(theme.COLUMN_RESCUE_MS, 3 * theme.COLUMN_IN_MS)   # never cuts a normal change short
        backdrop.deleteLater()

    def test_the_page_change_is_mossorts_fade_in(self):
        """build11 feedback: the page change felt jumpy; Mossort's is right. Its EnterPage: the old page goes at
        once, the new one fades in over 220 ms and settles 6 px up, on the ease (0.25, 0.1, 0.25, 1)."""
        self.assertEqual((theme.COLUMN_OUT_MS, theme.COLUMN_IN_MS, theme.PAGE_RISE), (0, 220, 6))
        curve = theme._IN_CURVE
        mossort = theme._bezier((0.25, 0.1, 0.25, 1.0))
        for t in (0.1, 0.3, 0.5, 0.8):
            self.assertAlmostEqual(curve.valueForProgress(t), mossort.valueForProgress(t), places=4)
        self.assertEqual(theme.PAGE_SLIDE, 0)
        self.assertEqual(theme.PAGE_MOTION, "column")
        window = self.window()
        window.resize(2560, 1380)   # a maximized 2560 x 1440 screen
        self.pump(6)
        enter = window.page_enter
        started = time.perf_counter()
        window.nav[SETTINGS].click()
        self.assertTrue(enter.isVisible())
        self.assertIsNotNone(enter.old)
        from sharever_connect.pages import ROOMY_MAX   # build13: Home's column grows on a big screen
        self.assertLessEqual(enter.width(), ROOMY_MAX + 2 * theme.COLUMN_PAD, "the content column only")
        seen, slowest = self.column_run(enter)
        self.fade_through(seen, "fade-through")
        self.assertFalse(enter.isVisible())
        self.assertLess(slowest, FRAME_BUDGET_S, f"a fade frame took {slowest * 1000:.1f} ms")
        self.assertLess(time.perf_counter() - started, 5)

    def test_the_arriving_page_is_drawn_a_few_strips_a_frame(self):
        window = self.window()
        enter = window.page_enter
        window.nav[SETTINGS].click()
        self.assertTrue(enter.running)
        self.assertLess(enter.drawn_to, enter.column.height(), "not all of it on the click")
        before = enter.drawn_to
        real = enter.page.render

        def slow(*args, **kwargs):
            time.sleep(0.004)   # a slow PC: every strip takes 4 ms
            return real(*args, **kwargs)

        with patch.object(enter.page, "render", slow):
            enter.draw_strips(theme.STRIP_BUDGET_MS)
        self.assertGreater(enter.drawn_to, before)
        self.assertLess(enter.drawn_to, enter.column.height(), "it stopped at its budget")
        enter.tween.finish()
        self.assertFalse(enter.isVisible())

    # Sections ----------------------------------------------------------------------------------
    def folding(self, window):
        """A folding group on the Settings page (the kind the owner wants back for Settings' groups)."""
        window.open_view(SETTINGS)
        theme_finish(window)
        page = window.views[SETTINGS]
        rows = [components.SettingRow("Row %d" % index, "A setting", QLabel("x")) for index in range(4)]
        group = components.fold("Network", rows)
        page.layout().addWidget(group)
        self.pump(4)
        return group

    def test_sections_fold_ease_in_out_with_a_fade(self):
        curve = components.ease()
        self.assertAlmostEqual(curve.valueForProgress(0.5), 0.5, delta=0.01)   # symmetric: in-out
        self.assertLess(curve.valueForProgress(0.1), 0.05)
        self.assertEqual((components.OPEN_MS, components.CLOSE_MS), (300, 300))   # a close mirrors the open (the owner, build12)
        window = self.window()
        group = self.folding(window)
        was = group.expanded
        group.header.click()
        motion = group.motion
        self.assertTrue(motion.running)
        cover = motion._cover
        self.assertIsInstance(cover, FadeCover, "a section on a card fades with its height")
        levels = []
        while motion.running:
            animation = motion.animation
            animation.setCurrentTime(min(animation.currentTime() + 16, animation.duration()))
            self.pump(1)
            levels.append(cover.level)
        self.assertIsNone(motion._cover, "the cover goes when it lands")
        self.assertNotEqual(group.expanded, was)
        rising = was   # closing: the cover rises to full; opening: it clears
        steps = [b - a for a, b in zip(levels, levels[1:])]
        self.assertTrue(all(step >= -1e-9 for step in steps) if rising else all(step <= 1e-9 for step in steps))

    def test_a_second_click_turns_a_section_round_without_restarting(self):
        window = self.window()
        group = self.folding(window)
        group.header.click()
        animation = group.motion.animation
        animation.setCurrentTime(120)
        self.pump(1)
        midway = group.motion.value
        self.assertTrue(0 < midway < 1)
        group.header.click()   # the second click on the header closes it, from where it is
        self.assertFalse(group.expanded)
        self.assertTrue(group.motion.running)
        self.assertAlmostEqual(group.motion.animation.startValue(), midway, places=3)
        group.motion.finish()
        self.assertTrue(group.body.isHidden())

    def test_a_folding_section_repaints_only_from_its_block_down(self):
        window = self.window()
        group = self.folding(window)
        scroll = window.stack.currentWidget()
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        self.pump(2)
        viewport = scroll.viewport()
        seen = []
        original = viewport.update
        with patch.object(viewport, "update", side_effect=lambda *a: (seen.append(a), original(*a))):
            group.motion._repaint_page()
        self.assertTrue(seen and seen[0], "a rectangle, not the whole page")
        self.assertGreater(seen[0][0].top(), 0)

    # Menus -------------------------------------------------------------------------------------
    def press_on(self, menu, widget):
        point = widget.mapToGlobal(QPoint(widget.width() // 2, widget.height() // 2))
        local = widget.mapFromGlobal(point)
        event = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(local), QPointF(point),
                            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        return menu.eventFilter(widget, event)

    def test_clicking_a_menus_own_button_only_closes_it(self):
        window = self.window()
        for menu, trigger in ((window.more_menu, window.more_button), (window.bell_menu, window.bell),
                              (window.account_menu, window.account)):
            menu.open()
            menu.motion.finish()
            menu.opened_at -= 5
            self.assertTrue(self.press_on(menu, trigger), "the press on its own button is taken")
            self.assertEqual(menu.state, "closing", menu.objectName())
            menu.hide_now()
            menu.open()
            menu.motion.finish()
            menu.opened_at -= 5
            self.assertFalse(self.press_on(menu, window.nav[WORLDS]), "anywhere else: that click goes through")
            self.assertEqual(menu.state, "closing")
            menu.hide_now()

    def test_the_status_pill_opens_only_from_its_own_click(self):
        window = self.window()
        from sharever_connect.views.home import StatusPill
        pill = window.views[HOME].findChildren(StatusPill)[0]
        centre = QPointF(pill.width() / 2, pill.height() / 2)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, centre, pill.mapToGlobal(centre),
                              Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        with patch.object(pill, "open_panel") as opened:
            pill.mouseReleaseEvent(release)   # the release of the click that closed the panel
            opened.assert_not_called()
            press = QMouseEvent(QEvent.Type.MouseButtonPress, centre, pill.mapToGlobal(centre),
                                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            pill.mousePressEvent(press)
            pill.mouseReleaseEvent(release)
            opened.assert_called_once()

    def test_menus_fold_away_ease_in_out(self):
        curve = theme.in_out_ease()
        self.assertAlmostEqual(curve.valueForProgress(0.5), 0.5, delta=0.01)

    # Hover and focus ---------------------------------------------------------------------------
    def test_hover_never_changes_a_border(self):
        sheet = QApplication.instance().styleSheet()
        for rule in re.findall(r"([^{}]*:hover[^{}]*)\{([^}]*)\}", sheet):
            self.assertNotIn("border", rule[1], f"{rule[0].strip()} changes a border on hover")
        button = theme.SoftButton("Save", "glass")
        colours = button.colours()
        self.assertIsNotNone(colours[3])
        import inspect
        self.assertNotIn("mix(border, border_hover", inspect.getsource(theme.SoftButton.paintEvent))

    def test_world_cards_and_topics_fade_their_fill_only(self):
        widget = QWidget()
        fill = components.HoverFill(widget)
        fill.eventFilter(widget, QEvent(QEvent.Type.Enter))
        self.assertTrue(fill.level.running or fill.level.value == 1.0)
        fill.level.finish()
        self.assertEqual(fill.level.value, 1.0)
        fill.eventFilter(widget, QEvent(QEvent.Type.Leave))
        fill.level.finish()
        self.assertEqual(fill.level.value, 0.0)

    def test_no_keyboard_navigation_visuals(self):
        sheet = QApplication.instance().styleSheet()
        for name in ("QComboBox:focus", "QFrame#rowHeader:focus", "QWidget#topic:focus"):
            self.assertNotIn(name, sheet)
        window = self.window()
        self.assertEqual(window.search_field.placeholderText(), "Search")
        self.assertNotIn("Ctrl", window.search_field.toolTip())
        window.open_search()
        panel = window.search_panel
        self.assertFalse(hasattr(panel, "hint"))
        panel.field.setText("settings")
        self.pump(2)
        self.assertTrue(panel.results)
        self.assertEqual([result.isChecked() for result in panel.results].index(True), 0, "Enter opens the lit one")
        with patch.object(panel, "choose") as choose:
            from PySide6.QtGui import QKeyEvent
            panel.eventFilter(panel.field, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                                     Qt.KeyboardModifier.NoModifier))
            choose.assert_called_once_with(panel.results[0])
        panel.close_panel()

    # Buttons -----------------------------------------------------------------------------------
    def test_a_busy_button_shows_a_spinner_inside(self):
        holder = QWidget()
        column = QVBoxLayout(holder)
        control = components.button("Starting…", None, "primary", "Play")
        column.addWidget(control)
        holder.show()
        self.pump(2)
        self.assertIsInstance(getattr(control, "_spinner", None), Spinner)
        self.assertTrue(control._spinner.isVisible())
        self.assertTrue(control.rect().contains(control._spinner.geometry()))
        control.setText("Start")
        update_busy(control)
        self.assertIsNone(control._spinner)
        soft = theme.SoftButton("Saving…", "glass")
        column.addWidget(soft)
        soft.show()
        self.pump(2)
        self.assertTrue(soft.property("busy"))
        holder.close()

    def test_a_press_shows_at_once(self):
        button = theme.SoftButton("Save", "glass")
        button.pressed.emit()
        self.assertEqual(button.press.value, 1.0)
        self.assertFalse(button.press.running)

    # Pictures ----------------------------------------------------------------------------------
    def test_world_pictures_are_drawn_once(self):
        Emblem._pictures.clear()
        first, second = Emblem("The Island"), Emblem("Ragnarok")
        for emblem in (first, second):
            emblem.resize(84, 84)
            emblem.grab()
        self.assertEqual(len(Emblem._pictures), 1, "the same emblem at the same size is one picture")

    # Dialog backdrop ---------------------------------------------------------------------------
    def test_the_dialog_backdrop_fades_over_a_picture_then_goes_live(self):
        window = self.window()
        scrim = theme.Scrim(window.centralWidget())
        self.assertIsNotNone(scrim.shot)
        self.assertTrue(scrim.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
        scrim.level.finish()
        self.assertIsNone(scrim.shot)
        self.assertFalse(scrim.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
        scrim.leave()
        self.assertIsNotNone(scrim.shot)
        scrim.level.finish()
        self.assertTrue(scrim.isHidden())

    # Check for updates -------------------------------------------------------------------------
    def fake_updates(self, **values):
        updates = MagicMock()
        updates.fetch_enabled = True
        updates.current = "0.4.9"
        updates.update = None
        updates.state = "none"
        updates.checked = "checking"
        updates.check_problem = ""
        updates.problem = ""
        updates.progress = 0.0
        updates.received = 0
        updates.last_check = 0.0
        updates.version = None
        for key, value in values.items():
            setattr(updates, key, value)
        return updates

    def update(self, **values):
        update = MagicMock(version="0.5.0", size=86 * 1024 * 1024, notes="", sections=())
        for key, value in values.items():
            setattr(update, key, value)
        return update

    def card_in(self, mode_values):
        window = self.window()
        window.ctx.updates = self.fake_updates(**mode_values)
        return window, window.check_updates()

    def shown(self, card_):
        """What the card shows: the visible parts and the buttons' words, in order."""
        return {"title": card_.title.text(), "detail": card_.detail.text(), "tile": card_.tile.mode,
                "ring": card_.tile.ring.isVisibleTo(card_.tile),
                "notes": card_.notes_box.isVisibleTo(card_.panel),
                "points": [p.text() for p in card_.points if p.isVisibleTo(card_.panel)],
                "progress": card_.progress_box.isVisibleTo(card_.panel),
                "warning": card_.warning_text.text() if card_.warning_box.isVisibleTo(card_.panel) else "",
                "code": card_.code.text() if card_.code_box.isVisibleTo(card_.panel) else "",
                "buttons": [b.text() for b in (card_.secondary, card_.primary) if b.isVisibleTo(card_.panel)],
                "primary_enabled": card_.primary.isEnabled()}

    def test_a_checking_card_turns_a_ring_and_offers_cancel(self):
        window, card_ = self.card_in({})
        window.ctx.updates.check.assert_called_once()
        self.assertIs(card_.parentWidget(), window.centralWidget())
        seen = self.shown(card_)
        self.assertEqual((seen["title"], seen["detail"]), ("Checking for updates…", "This takes a few seconds."))
        self.assertTrue(seen["ring"])
        self.assertEqual(seen["buttons"], ["Cancel"])
        self.assertLess(abs(card_.panel.geometry().center().x() - card_.width() / 2), 2, "centred")
        self.assertEqual(card_.title.objectName(), "updateTitle")
        self.assertIn("QLabel#updateTitle { font-size: 19px; font-weight: 700; }", QApplication.instance().styleSheet())
        card_.secondary.click()
        self.assertEqual(card_.arrival.target, 0.0, "Cancel closes the card; the check finishes on its own")

    def test_up_to_date_says_when_it_checked(self):
        window, card_ = self.card_in({"checked": "current", "last_check": time.monotonic()})
        seen = self.shown(card_)
        self.assertEqual(seen["title"], "You’re up to date")
        self.assertEqual(seen["detail"], "Sharever Connect 0.4.9 is the newest version. Checked just now.")
        self.assertEqual((seen["tile"], seen["ring"], seen["buttons"]), ("current", False, ["Close"]))
        card_.updates.last_check = time.monotonic() - 5 * 60
        card_.refresh()
        self.assertIn("Checked 5 minutes ago.", card_.detail.text())
        card_.primary.click()
        self.assertEqual(card_.arrival.target, 0.0)

    def test_a_new_version_shows_size_and_up_to_three_points_from_the_notes(self):
        update = self.update(sections=(("New", ("Smoother pages", "A card for updates")),
                                       ("Fixed", ("Menus close from their button", "A fourth point"))))
        window, card_ = self.card_in({"update": update, "version": "0.5.0", "state": "available"})
        seen = self.shown(card_)
        self.assertEqual(seen["title"], "Version 0.5.0 is ready")
        self.assertEqual(seen["detail"], "You have 0.4.9. The download is 86 MB.")
        self.assertEqual(seen["points"], ["•  Smoother pages", "•  A card for updates",
                                          "•  Menus close from their button"])
        self.assertEqual(seen["buttons"], ["Later", "Download and install"])
        # No notes: no "What's new" box at all.
        card_.updates.update = self.update()
        card_.refresh()
        self.assertFalse(self.shown(card_)["notes"])
        # Download and install: the model's own download (signed manifest, size and SHA-256 checked there).
        def started():
            card_.updates.state = "downloading"
            return True
        card_.updates.start_download.side_effect = started
        card_.primary.click()
        card_.updates.start_download.assert_called_once()
        self.assertEqual(card_.title.text(), "Downloading 0.5.0…", "the card changes on the click")

    def test_downloading_shows_megabytes_time_left_and_cancel(self):
        update = self.update()
        window, card_ = self.card_in({"update": update, "version": "0.5.0", "state": "downloading",
                                      "received": 0})
        seen = self.shown(card_)
        self.assertEqual(seen["title"], "Downloading 0.5.0…")
        self.assertEqual(seen["detail"], "Your worlds keep running while it downloads.")
        self.assertTrue(seen["progress"])
        self.assertEqual(seen["buttons"], ["Cancel"])
        self.assertFalse(card_.left.isVisibleTo(card_.panel), "no time left until it is known")
        now = time.monotonic()
        card_.samples = [(now - 2.0, 51 * 1024 * 1024)]
        card_.updates.received = 53 * 1024 * 1024
        with patch("sharever_connect.overlays.time.monotonic", return_value=now):
            card_.refresh()
        self.assertEqual(card_.amount.text(), "53 of 86 MB")
        self.assertEqual(card_.left.text(), "About 35 seconds left")   # 1 MB/s, 33 MB to go
        self.assertAlmostEqual(card_.bar.value, 53 / 86, places=3)
        card_.secondary.click()
        card_.updates.cancel.assert_called_once()

    def test_ready_installs_through_the_signed_path_and_never_while_a_world_runs(self):
        from sharever_connect.window import HostActivity
        window, card_ = self.card_in({"update": self.update(), "version": "0.5.0", "state": "ready"})
        with patch.object(window, "activity", return_value=HostActivity.IDLE), \
                patch.object(window, "update_blocked", return_value=""):
            card_.refresh()
            seen = self.shown(card_)
            self.assertEqual(seen["title"], "Ready to install")
            self.assertEqual(seen["detail"], "Connect closes, updates and opens again. It takes about a minute.")
            self.assertEqual((seen["warning"], seen["buttons"], seen["primary_enabled"]),
                             ("", ["Later", "Restart and install"], True))
            with patch.object(window, "install_update", return_value=True) as install:
                card_.primary.click()
                self.assertEqual(card_.primary.text(), "Restarting…", "answers on the click")
                self.assertFalse(card_.primary.isEnabled())
                self.pump(2)
                install.assert_called_once()   # install_after_exit checks the SHA-256, as before
        view = MagicMock()
        view.world_title.return_value = "test5"
        window.ctx.view = view
        with patch.object(window, "activity", return_value=HostActivity.ACTIVE), \
                patch.object(window, "install_update") as install:
            card_.refresh()
            seen = self.shown(card_)
            self.assertEqual(seen["warning"], "test5 is running on this PC. Save and stop it first, or install later.")
            self.assertFalse(seen["primary_enabled"])
            card_.act()
            self.pump(2)
            install.assert_not_called()

    def test_a_failed_check_names_its_code_and_tries_again(self):
        window, card_ = self.card_in({"checked": "failed", "check_problem": "no connection to Sharever"})
        seen = self.shown(card_)
        self.assertEqual(seen["title"], "Couldn’t check for updates")
        self.assertEqual(seen["detail"], "Connect can’t reach the update server. Check your internet connection "
                                         "and try again.")
        self.assertEqual(seen["code"], "Error code: update_offline")
        self.assertEqual((seen["tile"], seen["buttons"]), ("check_failed", ["Close", "Try again"]))
        card_.updates.check.reset_mock()
        def checking():
            card_.updates.checked = "checking"
            return True
        card_.updates.check.side_effect = checking
        card_.primary.click()
        card_.updates.check.assert_called_once()
        self.assertEqual(card_.title.text(), "Checking for updates…")

    def test_download_and_signature_failures_have_their_own_words(self):
        update = self.update()
        for problem, title, code in (
                ("The update download stopped. Check your internet connection and try again.",
                 "Couldn’t download the update", "update_download"),
                ("The downloaded update didn’t match what Sharever published, so Connect didn’t keep it.",
                 "Couldn’t download the update", "update_signature"),
                ("Connect couldn’t save the update. Check that your drive has free space.",
                 "Couldn’t download the update", "update_disk")):
            with self.subTest(code):
                window, card_ = self.card_in({"update": update, "version": "0.5.0", "state": "failed",
                                              "problem": problem})
                seen = self.shown(card_)
                self.assertEqual((seen["title"], seen["code"], seen["buttons"]),
                                 (title, f"Error code: {code}", ["Close", "Try again"]))
        window, card_ = self.card_in({"checked": "failed",
                                      "check_problem": "the update information wasn’t signed by Sharever"})
        self.assertEqual(self.shown(card_)["code"], "Error code: update_signature")

    def test_update_checks_off_says_so_in_the_card(self):
        window, card_ = self.card_in({"fetch_enabled": False})
        self.assertEqual(card_.title.text(), "Update checks are off")
        self.assertEqual(self.shown(card_)["buttons"], ["Close"])


def theme_finish(window):
    window.pill.tween.finish()
    window.page_enter.tween.finish()
