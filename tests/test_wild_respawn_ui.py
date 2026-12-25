"""Respawn wild creatures on screen: the card on Live, the rows on a world's Settings tab, the one notice."""

import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, patch

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QLabel, QWidget

from sharever_connect import components
from sharever_connect.wild_wipe import View
from sharever_connect.wild_wipe_host import NO, SENT, WAITING, Plan
from sharever_connect.views import wild_respawn
from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.wild_respawn import (RespawnCard, RespawnSettings, detail, headline, left_text,
                                                 once_at_next_start)
from tests import test_ui
from tests.layout_fit import problems

if os.name != "nt":
    # The icon font is Windows' own: other systems draw one stand-in, so the pages can be built and measured.
    os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp())

    class _Paths(dict):
        def __missing__(self, _name):
            return self["Info"] if dict.__contains__(self, "Info") else next(iter(self.values()))

    components.ICON_PATHS = _Paths(components.ICON_PATHS)

COUNTING = View("counting", 10_000, hours=6, run="r")
COUNTDOWN = replace(COUNTING, phase="countdown")


class Words(unittest.TestCase):
    def test_the_time_left(self):
        for seconds, words in ((2 * 3600 + 600, "2 h 10 min"), (2 * 3600, "2 h"), (540, "9 min"), (541, "10 min"),
                               (60, "1 min"), (59, "less than a minute"), (-5, "less than a minute")):
            self.assertEqual(left_text(seconds), words)

    def test_the_line_says_what_is_true_now(self):
        self.assertEqual(headline(COUNTING, 10_000 - 7800), "Next respawn in 2 h 10 min")
        self.assertEqual(headline(COUNTING, 10_001), "Next respawn any moment now")
        self.assertEqual(headline(COUNTDOWN, 10_000 - 872), "Respawn in 14:32")
        self.assertEqual(headline(COUNTDOWN, 10_000 - 5), "Respawn in 0:05")
        self.assertEqual(headline(COUNTDOWN, 10_020), "Respawn in 0:00")
        self.assertEqual(headline(replace(COUNTDOWN, phase="saving"), 0), "Saving the world, then the respawn")
        self.assertEqual(headline(View("off", once_next=True), 0), "Next respawn after the next start")

    def test_every_reason_has_its_line(self):
        for reason in ("message", "save", "copy", "answer", "disk", "later", "skipped", "unsure"):
            self.assertEqual(detail(replace(COUNTING, reason=reason)), wild_respawn.REASONS[reason])
        self.assertEqual(detail(COUNTING), wild_respawn.WARNED)
        self.assertEqual(detail(replace(COUNTING, wiped_at=time.time() - 300)), "Last respawn: 5 min ago.")
        self.assertIn("One more after the next start.", detail(replace(COUNTING, reason="later", once_next=True)))

    def test_plain_words_only(self):
        from sharever_connect.views import notify
        texts = [value for value in vars(wild_respawn).values() if isinstance(value, str) and " " in value
                 and not value.startswith("Respawn wild creatures (0")] + list(wild_respawn.REASONS.values())
        for text in texts:
            self.assertNotRegex(text, r"\b(I|we|us|our|team|wipe|dino)\b", text)
            self.assertNotIn("'", text)
        self.assertIn("respawn", notify.CONDITIONS)


class CardTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.asked = []
        self.ctx = MagicMock()
        self.ctx.hosting.ask_respawn = lambda what, view: self.asked.append((what, view))
        self.box = QWidget()
        from PySide6.QtWidgets import QVBoxLayout
        layout = QVBoxLayout(self.box)
        self.card = RespawnCard(self.ctx, clock=lambda: self.now)
        layout.addWidget(self.card)
        layout.addStretch(1)
        self.box.resize(700, 300)
        self.box.show()
        self.addCleanup(self.box.deleteLater)
        self.addCleanup(self.box.hide)

    def show(self, view):
        self.card.refresh(replace(test_ui.LIVE, respawn=view))
        end = time.perf_counter() + 2
        self.app.processEvents()
        while components.Reveal.of(self.card).running and time.perf_counter() < end:
            self.app.processEvents()
        for _ in range(3):   # new words, then the card's new height, then the page around it
            self.app.processEvents()

    def test_hidden_while_nothing_is_planned(self):
        self.show(None)
        self.assertFalse(self.card.isVisible())
        self.assertFalse(self.card.timer.isActive())
        self.show(COUNTING)
        self.assertTrue(self.card.isVisible())
        self.assertEqual(self.card.line.text(), "Next respawn in 2 h 30 min")
        self.show(None)
        self.assertFalse(self.card.isVisible())
        self.assertFalse(self.card.timer.isActive())

    def test_each_second_of_the_countdown_moves_nothing(self):
        self.show(replace(COUNTDOWN, due_at=1900))
        self.assertEqual(self.card.timer.interval(), 1000)
        before = [(w, w.geometry()) for w in self.box.findChildren(QWidget)]
        laid_out = []
        self.card.installEventFilter(self.box)
        with patch.object(self.box, "eventFilter", create=True,
                          side_effect=lambda _w, e: bool(laid_out.append(e.type())) if e.type() ==
                          QEvent.Type.LayoutRequest else False):
            for _ in range(900):
                self.now += 1
                self.card.tick()
            self.app.processEvents()
        self.assertEqual(self.card.line.text(), "Respawn in 0:00")
        self.assertEqual([(w, w.geometry()) for w in self.box.findChildren(QWidget)], before)

    def test_the_clock_stops_off_screen(self):
        self.show(COUNTDOWN)
        self.assertTrue(self.card.timer.isActive())
        self.box.hide()
        self.assertFalse(self.card.timer.isActive())
        self.box.show()
        self.assertTrue(self.card.timer.isActive())
        self.show(replace(COUNTING, due_at=20_000))
        self.assertEqual(self.card.timer.interval(), 15_000)

    def test_the_buttons_ask_once_about_the_one_shown(self):
        self.show(COUNTDOWN)
        self.card.skip.click()
        self.card.skip.click()
        self.card.later.click()
        self.assertEqual(self.asked, [("skip", COUNTDOWN)])
        self.assertFalse(self.card.later.isEnabled())
        self.show(COUNTDOWN)                                   # the engine hasn't answered yet
        self.assertFalse(self.card.skip.isEnabled())
        after = replace(COUNTING, reason="skipped", turn=1, step=1, due_at=22_000)
        self.show(after)
        self.assertTrue(self.card.skip.isEnabled())
        self.assertEqual(self.card.note.text(), wild_respawn.REASONS["skipped"])
        self.card.later.click()
        self.assertEqual(self.asked[-1], ("later", after))

    def test_both_work_while_the_world_is_being_saved_for_it(self):
        self.show(replace(COUNTDOWN, phase="saving"))
        self.assertTrue(self.card.skip.isEnabled())
        self.assertTrue(self.card.later.isEnabled())

    def test_an_answer_that_never_comes_frees_the_buttons(self):
        self.show(COUNTDOWN)
        self.card.skip.click()
        self.now += 61
        self.show(COUNTDOWN)
        self.assertTrue(self.card.skip.isEnabled())

    def test_waiting_for_the_next_start_it_can_only_be_skipped(self):
        self.show(View("off", once_next=True, run="r"))
        self.assertFalse(self.card.later.isVisibleTo(self.card))
        self.card.skip.click()
        test_ui.settle_reads(self.app)
        hosting = self.ctx.hosting                # also a sharever.app world: the engine's own, by its key
        hosting.world_named.assert_called_once_with(hosting.evidence.world)
        hosting.choose_respawn.assert_called_once_with(hosting.world_named.return_value, once=False)
        self.assertEqual(self.asked, [])

    def test_fits_a_narrow_page(self):
        for width in (420, 560, 700, 1100):
            self.box.resize(width, 300)
            for view in (COUNTING, COUNTDOWN, replace(COUNTING, reason="copy", once_next=True),
                         View("off", once_next=True)):
                self.show(view)
                self.assertEqual(problems(self.box), [], (width, view))

    def test_odd_evidence_shows_nothing(self):
        self.card.refresh(MagicMock())
        self.card.refresh(object())
        self.assertIsNone(self.card.view)


class SettingsTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def rows(self, plan=Plan(), world=None, fail=False):
        self.kept, self.toasts = plan, []
        hosting = MagicMock()
        hosting.respawn_plan = lambda world: self.kept

        def choose(_world, *, hours=None, once=None):
            if fail:
                raise OSError("full")
            self.kept = replace(self.kept, **({"hours": hours} if hours is not None else {}),
                                **({"once": WAITING if once else NO} if once is not None else {}))
            return self.kept

        hosting.choose_respawn = MagicMock(side_effect=choose)
        rows = RespawnSettings(hosting, world or test_ui.WORLD_LIST[0], lambda *a: self.toasts.append(a))
        rows.resize(620, 300)
        rows.show()
        self.addCleanup(lambda: shiboken6.isValid(rows) and (rows.hide(), rows.deleteLater()))
        self.assertFalse(rows.isEnabled())                     # nothing to choose before what is kept is known
        test_ui.settle_reads(self.app)
        return rows, hosting.choose_respawn

    def test_shows_what_is_kept_and_keeps_each_change(self):
        rows, choose = self.rows(Plan(hours=12))
        self.assertTrue(rows.isEnabled())
        self.assertEqual(rows.hours.currentText(), "Every 12 hours")
        choose.assert_not_called()                             # showing it is no choice
        rows.hours.choose(1)
        rows.once.setChecked(True)
        test_ui.settle_reads(self.app)
        self.assertEqual((self.kept.hours, self.kept.once), (6, WAITING))
        self.assertEqual(choose.call_count, 2)
        rows.once.setChecked(False)
        rows.hours.choose(0)
        test_ui.settle_reads(self.app)
        self.assertEqual((self.kept.hours, self.kept.once), (0, NO))

    def test_a_respawn_that_happened_meanwhile_shows_when_the_tab_is_opened(self):
        rows, choose = self.rows(Plan(once=WAITING))
        self.assertTrue(rows.once.isChecked())
        rows.hide()
        self.kept = Plan(once=NO)
        rows.show()
        test_ui.settle_reads(self.app)
        self.assertFalse(rows.once.isChecked())
        choose.assert_not_called()

    def test_a_read_never_undoes_a_change_that_is_being_kept(self):
        rows, _choose = self.rows(Plan())
        rows.keeping.add("respawn once")
        rows.setting = True
        rows.once.setChecked(True)
        rows.setting = False
        rows.show_plan(Plan())
        self.assertTrue(rows.once.isChecked())

    def test_a_change_that_was_not_kept_goes_back(self):
        rows, _choose = self.rows(Plan(hours=6), fail=True)
        rows.hours.choose(3)
        test_ui.settle_reads(self.app)
        test_ui.settle_reads(self.app)
        self.assertEqual(rows.hours.currentText(), "Every 6 hours")
        self.assertEqual(self.toasts[0][0], "Couldn’t save this")

    def test_the_last_choice_is_kept_though_the_page_is_gone(self):
        rows, choose = self.rows()
        writing, carry_on, really = threading.Event(), threading.Event(), choose.side_effect

        def slow(world, **choice):
            writing.set()
            carry_on.wait(10)
            return really(world, **choice)

        choose.side_effect = slow
        rows.hours.choose(1)
        self.assertTrue(writing.wait(10))
        rows.hours.choose(0)                                   # Off, while the first one is still being written
        shiboken6.delete(rows)
        carry_on.set()
        test_ui.settle_reads(self.app)
        test_ui.settle_reads(self.app)
        self.assertEqual((choose.call_count, self.kept.hours), (2, 0))

    def test_the_wheel_changes_nothing(self):
        rows, choose = self.rows(Plan(hours=6))
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        self.app.sendEvent(rows.hours, event)
        self.assertEqual(rows.hours.currentIndex(), 1)
        choose.assert_not_called()

    def test_never_mixed_up_with_arks_own_setting(self):
        rows, _choose = self.rows()
        texts = [w.text() for w in rows.findChildren(QLabel)]
        self.assertIn("Respawn all wild creatures", texts)
        self.assertEqual(rows.hours_row.title.mark.tip_text, wild_respawn.HOURS_TEXT)   # behind its "?"
        self.assertFalse([text for text in texts if "creatures after (" in text])

    def test_one_that_was_never_confirmed_is_off_and_says_so(self):
        rows, _choose = self.rows(Plan(once=SENT))
        self.assertFalse(rows.once.isChecked())
        self.assertEqual(rows.once_row.line.text(), wild_respawn.ONCE_SENT)

    def test_fits_narrow(self):
        from sharever_connect.ark_worlds import World
        rows, _choose = self.rows(Plan(once=SENT), World("a" * 32, "TheIsland", "Web", "x", studio=True))
        for width in (420, 560, 800):
            rows.resize(width, rows.heightForWidth(width) if rows.hasHeightForWidth() else 340)
            for _ in range(6):
                self.app.processEvents()
            self.assertEqual([p for p in problems(rows) if p[0] != "spill"], [], width)


class WindowTests(test_ui.ScreenTests):
    """In the real window: Live, the world's Settings tab, the notice and its two buttons."""

    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def settle(self, seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    def page_for(self, evidence, size=(1000, 640)):
        window = self.make(evidence)
        self.hosting.ask_respawn = MagicMock()
        self.hosting.respawn_plan = MagicMock(return_value=Plan(hours=6))
        self.hosting.choose_respawn = MagicMock(return_value=Plan(hours=6))
        window.guide.close_guide()
        window.resize(*size)
        window.show()
        self.addCleanup(window.hide)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.settle()
        view.select(("local", "island"))
        window.page_enter.tween.finish()
        self.settle()
        return window, window.views[HOSTING]

    def test_live_shows_the_card_and_it_fits(self):
        countdown = replace(COUNTDOWN, due_at=round(time.monotonic()) + 600)
        for size in ((1000, 640), (800, 600), (1600, 1000)):
            window, page = self.page_for(replace(test_ui.LIVE, respawn=countdown), size)
            page.show_tab("live")
            self.settle(0.6)
            card = page.hosting_view.respawn
            self.assertTrue(card.isVisible())
            self.assertRegex(card.line.text(), r"^Respawn in (9:\d\d|10:00)$")
            self.assertEqual(problems(card), [], size)
            card.later.click()
            self.hosting.ask_respawn.assert_called_once_with("later", countdown)
            shots = os.environ.get("RESPAWN_SHOTS")
            if shots:
                window.grab().save(os.path.join(shots, f"live-{size[0]}.png"))

    def test_the_rows_sit_on_the_settings_tab_and_stay_the_same_ones(self):
        window, page = self.page_for(test_ui.LIVE)
        page.show_tab("settings")
        test_ui.settle_reads(self.app)
        self.settle()
        rows = page.respawn_place.rows
        self.assertIsInstance(rows, RespawnSettings)
        self.assertTrue(rows.isVisible())
        self.assertEqual(rows.hours.currentText(), "Every 6 hours")
        shots = os.environ.get("RESPAWN_SHOTS")
        if shots:
            window.grab().save(os.path.join(shots, "settings.png"))
        page.fill()                                            # Worlds refreshed under it
        self.settle()
        self.assertIs(page.respawn_place.rows, rows)
        self.assertTrue(rows.isVisible())

    def test_only_the_creator_gets_the_rows(self):
        window, page = self.page_for(test_ui.LIVE)
        with patch.object(type(window.views[WORLDS]), "owns", return_value=False):
            page.fill()
            self.settle()
        self.assertIsNone(page.respawn_place.rows)

    def test_creatures_can_ask_for_the_one_time_respawn_and_nothing_else_changes(self):
        """The Creatures sheet's "Respawn wild creatures at the next start" (views/world_page.py's hook)."""
        window, page = self.page_for(test_ui.LIVE)
        toasts = []
        with patch.object(page.world_menu, "toast", lambda *a: toasts.append(a)):
            respawn = once_at_next_start(page)
        self.hosting.choose_respawn.reset_mock()
        respawn(True)
        test_ui.settle_reads(self.app)
        self.settle()
        self.hosting.choose_respawn.assert_called_once_with(page.local_world(), once=True)   # the hours stay
        self.assertEqual(toasts, [])
        self.hosting.choose_respawn.side_effect = OSError("full")
        respawn(True)
        test_ui.settle_reads(self.app)
        self.settle()
        self.assertEqual([(toast[0], toast[2]) for toast in toasts], [("Couldn’t save this", "warning")])
        with patch.object(type(window.views[WORLDS]), "owns", return_value=False):
            self.assertIsNone(once_at_next_start(page))

    def test_one_notice_at_the_first_warning_with_both_buttons(self):
        window, _page = self.page_for(replace(test_ui.LIVE, respawn=COUNTING))
        self.notes.clear()
        shown = []
        with patch.object(window, "in_front", return_value=True), \
                patch.object(window.toasts, "show", side_effect=lambda *a, **k: shown.append(a)):
            for view in (COUNTDOWN, COUNTDOWN, replace(COUNTDOWN, phase="saving"), COUNTDOWN):
                self.hosting.evidence = replace(test_ui.LIVE, respawn=view)
                window.ctx.notifier.check()
            self.assertEqual([note.kind for note in self.notes], ["respawn"])
            self.assertEqual([text for text, _run in shown[0][3]], ["Skip this one", "1 hour later"])
            shown[0][3][0][1]()
            shown[0][3][1][1]()
            self.assertEqual([c.args for c in self.hosting.ask_respawn.call_args_list],
                             [("skip", COUNTDOWN), ("later", COUNTDOWN)])
            resolved = []
            window.ctx.notifier.resolved.connect(resolved.append)
            self.hosting.evidence = replace(test_ui.LIVE, respawn=replace(COUNTING, reason="later", step=1))
            window.ctx.notifier.check()
            self.assertEqual(resolved, ["respawn"])            # the bell drops its button
            self.hosting.evidence = replace(test_ui.LIVE, respawn=replace(COUNTDOWN, step=1))
            window.ctx.notifier.check()
            self.assertEqual(len(self.notes), 2)               # an hour later it is a new one


if __name__ == "__main__":
    unittest.main()
