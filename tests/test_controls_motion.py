"""Mossort's controls and feedback (redesign plan step 3): what they do, and every motion frame by frame.

Each motion is stopped and stepped 16 ms at a time (one 60 Hz frame): it moves one way only, no frame jumps,
it lands exactly where it was heading, and no frame costs more than 20 ms.
"""
import time
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QPoint, QPointF, QVariantAnimation
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QMenu

from sharever_connect import components, overlays, theme
from sharever_connect.views.common import HELP, HOSTING, SETTINGS, WORLDS
from tests import test_ui

FRAME_MS = 16
FRAME_BUDGET_S = 0.020


class ControlTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def pump(self, times=4):
        for _ in range(times):
            self.app.processEvents()

    def window(self, evidence=test_ui.LIVE):
        window = self.make(evidence)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.pill.tween.finish()
        window.page_enter.tween.finish()
        self.pump(6)
        return window

    def run_frames(self, animation_of, measure):
        """Step the animation ``animation_of()`` returns until it ends; (values, slowest frame in seconds)."""
        animation = animation_of()
        self.assertIsNotNone(animation, "it should animate")
        animation.pause()
        self.pump(1)
        seen, slowest = [measure()], 0.0
        while animation_of() is animation and animation.state() != QVariantAnimation.State.Stopped:
            started = time.perf_counter()
            animation.setCurrentTime(min(animation.currentTime() + FRAME_MS, animation.duration()))
            self.pump(1)
            slowest = max(slowest, time.perf_counter() - started)
            seen.append(measure())
        self.pump(2)
        seen.append(measure())
        self.assertLess(slowest, FRAME_BUDGET_S, f"a frame took {slowest * 1000:.1f} ms")
        return seen

    def smooth(self, values, name, share=0.2):
        values = [round(value * 1000) if isinstance(value, float) else value for value in values]
        distance = abs(values[-1] - values[0])
        self.assertGreater(distance, 0, name)
        steps = [b - a for a, b in zip(values, values[1:])]
        rising = values[-1] > values[0]
        for step in steps:
            self.assertTrue(step >= 0 if rising else step <= 0, f"{name}: went back {values}")
        limit = distance * share + 2
        for step in steps:
            self.assertLessEqual(abs(step), limit, f"{name}: a frame jumped {step}: {values}")
        self.assertLessEqual(abs(steps[-1]), limit / 2 + 1, f"{name}: it snapped at the end {values}")

    # Switch and tabs ----------------------------------------------------------------------------
    def test_switch_knob_glides(self):
        window = self.window()
        switch = components.Toggle("Test switch")
        switch.setParent(window.views[HOME_PAGE])
        switch.show()
        self.pump(2)
        self.assertEqual((switch.knob.value, switch.isChecked()), (0.0, False))
        switch.click()
        seen = self.run_frames(lambda: switch.knob.animation, lambda: switch.knob.value)
        self.smooth(seen, "switch")
        self.assertEqual(switch.knob.value, 1.0)

    def test_tab_background_slides(self):
        window = self.window()
        strip = theme.TabStrip()
        strip.setParent(window.views[HOME_PAGE])
        for key in ("all", "mine", "crew"):
            strip.add(key, key.title(), lambda: None)
        strip.select("all")
        strip.show()
        strip.adjustSize()
        self.pump(3)
        strip.follow()
        self.assertEqual(strip.rect_at(1.0), strip.selected_rect())
        strip.select("crew")
        seen = self.run_frames(lambda: strip.slide.animation, lambda: round(strip.rect_at(strip.slide.value).x()))
        self.smooth(seen, "tabs", 0.16)
        self.assertEqual(strip.rect_at(strip.slide.value), strip.selected_rect())

    # Menus -------------------------------------------------------------------------------------
    def test_menu_unfolds_and_folds_away(self):
        """The shared popover (build9 feedback): fades in growing from 0.96, fades out shrinking to 0.98."""
        from sharever_connect import popover
        window = self.window()
        menu = window.more_menu
        window.show_more_menu()
        self.assertEqual(menu.state, "opening")
        scales = []

        def shown():
            scales.append(menu.scale())
            return round(menu.motion.value * 1000)

        seen = self.run_frames(lambda: menu.motion.animation, shown)
        self.smooth(seen, "menu opening", 0.32)   # ease-out: its first 16 ms frame alone covers about 22 %
        self.assertAlmostEqual(scales[0], popover.OPEN_FROM, delta=0.02)
        self.assertEqual(menu.state, "open")
        menu.close_popup()
        self.assertEqual(menu.state, "closing")
        self.run_frames(lambda: menu.motion.animation, shown)
        self.pump(2)
        self.assertEqual(menu.state, "closed")
        self.assertFalse(menu.isVisible())
        window.show_more_menu()   # again, after the close
        menu.motion.finish()
        self.assertEqual(menu.state, "open")
        menu.hide_now()

    def test_menus_use_the_popup_surface(self):
        from sharever_connect.popover import Popover
        window = self.window()
        for menu in (window.more_menu, window.account_menu, window.bell_menu):
            self.assertIsInstance(menu, Popover)

    # Dialog ------------------------------------------------------------------------------------
    def test_dialog_arrives_over_a_dimmed_window(self):
        window = self.window()
        dialog = components.Dialog(window, "Stop Island Crew?", "Everyone playing will be disconnected.",
                                   confirm="End server", destructive=True)
        dialog.show()
        self.assertEqual(dialog.width(), components.Dialog.WIDTH)
        self.assertIsNone(dialog.scrim, "a picture of the whole window, taken in the press")
        self.app.processEvents()
        self.assertIsNotNone(dialog.scrim)
        self.assertTrue(dialog.cancel_button.isDefault(), "the safe button is the default")
        self.assertFalse(dialog.confirm_button.isDefault())
        scrim = dialog.scrim
        seen = self.run_frames(lambda: dialog.arrival.animation, lambda: dialog.y())
        self.smooth(seen, "dialog", 0.3)
        self.assertEqual(dialog.pos(), dialog.target)
        scrim.level.finish()   # it runs beside the dialog on the same 220 ms
        self.assertEqual(scrim.level.value, 1.0)
        dialog.reject()
        self.assertTrue(scrim.level.running or scrim.level.value == 0.0)
        scrim.level.finish()
        self.pump(2)

    def test_a_dialog_closed_at_once_leaves_the_window_bright(self):
        from sharever_connect.theme import Scrim
        window = self.window()
        dialog = components.Dialog(window, "Stop Island Crew?", "", confirm="End server")
        dialog.show()
        dialog.reject()
        self.pump(3)
        self.assertIsNone(dialog.scrim)
        self.assertEqual([one for one in window.findChildren(Scrim) if one.isVisible()], [])

    # Warning bar -------------------------------------------------------------------------------
    def test_warning_bar_shows_a_code_and_unfolds_like_every_section(self):
        window = self.window(test_ui.LIVE)
        window.open_view(HOSTING)
        self.pump(4)
        page = window.views[HOSTING]
        bar = page.problem_box
        self.assertIsInstance(bar, components.WarningBar)
        self.assertFalse(hasattr(bar, "reveal_ms"), "300 ms open and close, like every section")
        page.hosting_view.error = "The server stopped answering."   # the world page's Live tab (Mossort step 4)
        page.refresh()
        self.assertEqual(bar.code.text(), "Code: hosting_error")
        self.assertEqual(bar.next.text(), "Get help")
        motion = components.Reveal.of(bar)
        if motion.running:
            self.assertEqual(motion.animation.duration(), components.OPEN_MS)
        motion.finish()
        page.hosting_view.error = None

    # Toasts ------------------------------------------------------------------------------------
    def test_toasts_follow_mossort(self):
        window = self.window()
        short = window.toasts.show("Copied")
        self.assertEqual(short.timer.interval(), components.Toast.SHORT_MS)
        long = window.toasts.show("World saved", "Island Crew is saved on this PC.")
        self.assertEqual(long.timer.interval(), components.Toast.LIFETIME_MS)
        both = window.toasts.show("A friend wants to join", "", "info",
                                  [("Open", lambda: None), ("Later", lambda: None), ("Third", lambda: None)])
        self.assertEqual(len(both.actions), 2, "at most two buttons")
        self.assertEqual(both.width(), 340)
        window.toasts.show("One more")
        self.assertEqual(len(window.toasts.toasts), 2, "at most two (build13 feedback); the rest are in the bell")
        self.assertEqual(components.Toast.LIFETIME_MS, 4000)
        self.assertIsNone(window.toasts.show("One more"), "the same words twice show once")

    def test_toast_rises_in_and_fades_out(self):
        window = self.window()
        toast = window.toasts.show("World saved", "Island Crew is saved on this PC.")
        seen = self.run_frames(lambda: toast.timeline.animation,
                               lambda: toast.y())
        self.smooth(seen, "toast in", 0.3)
        toast.dismiss()
        effect = toast.graphicsEffect()
        fades = self.run_frames(lambda: toast.timeline.animation,
                                lambda: round(effect.opacity() * 1000) if toast.graphicsEffect() else 0)
        self.assertEqual(fades[0] >= fades[-2], True)

    # Bell --------------------------------------------------------------------------------------
    def test_bell_panel_lists_notes_with_their_buttons_and_activity(self):
        window = self.window()
        window.notes.clear()   # a holiday note waiting behind the welcome may be there already
        ran = []
        window.toast("World saved", "Island Crew is saved on this PC.", "success")
        window.toast("Your world is ready", "", "success", ("Join world", lambda: ran.append(1)))
        window.show_notes()
        panel = window.notes_panel
        self.assertEqual(panel.holder.width(), overlays.PANEL_WIDTH - 14)
        rows = panel.holder.findChildren(overlays.NoteRow)
        self.assertEqual([row.title.text() for row in rows], ["Your world is ready", "World saved"])
        self.assertTrue(all(row.unread for row in rows))
        join = [b for b in rows[0].findChildren(components.QPushButton) if b.text() == "Join world"]
        self.assertEqual(len(join), 1)
        join[0].click()
        self.assertEqual(ran, [1])
        self.assertEqual(panel.log_link.text(), "Open activity log")   # Mossort review: one link, no list
        self.assertEqual(window.notes_seen, len(window.notes))
        window.bell_menu.hide()

    def test_windows_notices_never_pop_over_a_game(self):
        window = self.window()
        window.tray.showMessage = MagicMock()
        note = MagicMock(kind="world_ready", title="Your world is ready", body="", tone="success", action="",
                         run=None, page=None, lifetime=None)
        with patch.object(window, "in_front", return_value=False), \
                patch.object(window, "tray_available", return_value=True), \
                patch("sharever_connect.window.game_in_front", return_value=True):
            window.deliver(note)
        window.tray.showMessage.assert_not_called()
        self.assertEqual(window.notes[0][1], "Your world is ready", "it waits in the bell")
        with patch.object(window, "in_front", return_value=False), \
                patch.object(window, "tray_available", return_value=True), \
                patch("sharever_connect.window.game_in_front", return_value=False):
            window.deliver(note)
        window.tray.showMessage.assert_called_once()

    # Ctrl+K ------------------------------------------------------------------------------------
    def test_search_finds_worlds_settings_places_and_codes(self):
        window = self.window()
        window.open_search()
        panel = window.search_panel
        self.assertIs(panel.field, window.search_field)
        self.assertTrue(panel.isVisible(), "what you do most, before anything is typed")
        panel.field.setText("notif")
        self.assertTrue(panel.isVisible())
        self.assertIn("Setting", [r.kind for r in panel.results])
        panel.field.setText("hosting_error")
        self.assertEqual(panel.results[0].kind, "Code")
        self.pump(2)
        rows = len(panel.results)
        self.assertGreaterEqual(panel.height(), rows * 46, "every result has its full height")
        for result in panel.results:
            self.assertEqual(result.height(), 46)
        shown = [r for r in panel.list.findChildren(overlays.Result) if r.isVisible()]
        self.assertEqual(len(shown), rows, "the last query's rows are gone at once")
        panel.field.setText("island")
        self.assertIn("World", [r.kind for r in panel.results])
        panel.field.setText("notifications")
        setting = next(r for r in panel.results if r.kind == "Setting")
        panel.choose(setting)
        self.pump(3)
        self.assertFalse(panel.isVisible())
        self.assertEqual(window.stack.currentIndex(), SETTINGS)

    def test_reduced_motion_makes_it_all_instant(self):
        window = self.window()
        with patch("sharever_connect.components.reduces_motion", return_value=True):
            window.show_more_menu()
            self.assertFalse(theme.MenuMotion.of(window.more_menu).running)
            window.more_menu.hide()
            dialog = components.Dialog(window, "Note", "Words.", cancel=None)
            dialog.show()
            self.assertFalse(dialog.arrival.running)
            dialog.accept()
            window.open_search()
            window.search_field.setText("update")
            self.assertTrue(window.search_panel.isVisible(), "the results show at once")
            window.search_panel.close_panel(clear=True)


HOME_PAGE = 0
