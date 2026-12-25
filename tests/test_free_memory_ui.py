"""The Free up memory dialog (0.5.4): nothing closes without a tick and a press, rows never move, and the words say
what is true now. A made-up list and clock; no process is touched."""

import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import shiboken6
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import components, free_memory
from sharever_connect.components import Dialog, apply_theme
from sharever_connect.free_memory import CLOSED, IN_BACKGROUND, LEFT_ALONE, OPEN, Closing, Program, Reading, Target
from sharever_connect.views import free_memory as view
from tests.layout_fit import problems

APP = QApplication.instance() or QApplication([])
GIB = 2**30


def program(name, gib, pid=100, window=1, count=1):
    return Program(f"c:\\{name}.exe".casefold(), f"C:\\{name}.exe", name, int(gib * GIB), (Target(window, pid, 7),), count)


class Model:
    system = NS()

    def __init__(self, *programs, free=5.1):
        self.programs, self.free, self.closed, self.states = list(programs), free, [], {}
        self.reads, self.error, self.close_error = 0, None, None
        self.allowed = None

    def read(self):
        self.reads += 1
        if self.error:
            raise self.error
        allowed = tuple(self.programs if self.allowed is None else self.allowed)
        return Reading(tuple(self.programs[:free_memory.MOST]), allowed, int(self.free * GIB), 16 * GIB)

    def memory(self):
        return int(self.free * GIB), 16 * GIB

    def close(self, selection):
        if self.close_error:
            raise self.close_error
        self.closed.append([item.name for item in selection])
        return Closing(tuple(selection), frozenset(item.key for item in selection))

    def status(self, closing):
        return {item.key: self.states.get(item.name, OPEN) for item in closing.programs}


class DialogCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def setUp(self):
        self.now = 1000.0
        self.host = QWidget()
        self.host.resize(1000, 640)
        self.host.show()
        self.addCleanup(self.host.deleteLater)

    def open(self, model):
        self.model = model
        dialog = view.FreeMemoryDialog(self.host, model, clock=lambda: self.now)
        dialog.timer.setInterval(10**8)       # the tests tick it themselves
        self.addCleanup(lambda: shiboken6.isValid(dialog) and dialog.deleteLater())
        dialog.show()
        self.dialog = dialog
        self.until(lambda: dialog.total or model.error)
        self.settle()
        return dialog

    def until(self, true, most=5):
        end = time.monotonic() + most
        while not true() and time.monotonic() < end:
            QTest.qWait(5)
        self.assertTrue(true())

    def settle(self):
        """Every background read has arrived."""
        from sharever_connect import background
        for _ in range(3):      # one that arrives may ask for the next
            self.until(lambda: not background._running and not background.moving())
            QTest.qWait(2)

    def row(self, name):
        return next(row for row in self.dialog.rows.values() if row.program.name == name)

    def look(self):
        self.dialog.look()
        self.settle()

    def follow(self):
        self.dialog.follow()
        self.settle()


class FreeMemoryDialogTests(DialogCase):
    def test_nothing_is_ticked_and_nothing_can_be_closed_without_a_tick(self):
        dialog = self.open(Model(program("Chrome", 3), program("Discord", 1, 101)))
        self.assertEqual([row.name.text() for row in dialog.rows.values()], ["Chrome", "Discord"])
        self.assertEqual([row.memory.text() for row in dialog.rows.values()], ["3.0 GB", "1.0 GB"])
        self.assertFalse(any(row.tick.isChecked() for row in dialog.rows.values()))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.confirm_button.text(), "Close programs")
        dialog.confirm_button.click()
        QTest.keyClick(dialog, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        dialog.accept()                                              # even called straight
        self.settle()
        self.assertEqual(self.model.closed, [])
        self.assertTrue(dialog.isVisible())

    def test_the_button_counts_and_closes_exactly_what_is_ticked(self):
        dialog = self.open(Model(program("Chrome", 3), program("Discord", 1, 101), program("Word", .5, 102)))
        self.row("Discord").tick.setChecked(True)
        self.assertEqual((dialog.confirm_button.text(), dialog.confirm_button.isEnabled()), ("Close 1 program", True))
        self.row("Word").tick.setChecked(True)
        self.assertEqual(dialog.confirm_button.text(), "Close 2 programs")
        self.row("Word").tick.setChecked(False)
        dialog.confirm_button.click()
        dialog.confirm_button.click()                                # a second press finds nothing ticked
        dialog.accept()
        self.settle()
        self.assertEqual(self.model.closed, [["Discord"]])
        self.assertTrue(dialog.isVisible(), "it stays open and shows how it goes")
        self.assertFalse(dialog.confirm_button.isEnabled())

    def test_a_press_anywhere_on_the_row_ticks_it(self):
        self.open(Model(program("Chrome", 3)))
        row = self.row("Chrome")
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=QPoint(200, 20))
        self.assertTrue(row.ticked())
        QTest.mouseClick(row, Qt.MouseButton.RightButton, pos=QPoint(200, 20))
        self.assertTrue(row.ticked())
        QTest.mouseClick(row.tick, Qt.MouseButton.LeftButton, pos=QPoint(8, row.tick.height() // 2))
        self.assertFalse(row.ticked(), "the box itself counts once")

    def test_enter_never_closes_a_program(self):
        dialog = self.open(Model(program("Chrome", 3)))
        self.row("Chrome").tick.setChecked(True)
        APP.sendEvent(dialog, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
        self.settle()
        self.assertEqual(self.model.closed, [])

    def test_closing_the_dialog_closes_nothing(self):
        dialog = self.open(Model(program("Chrome", 3)))
        self.row("Chrome").tick.setChecked(True)
        dialog.cancel_button.click()
        self.settle()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog.timer.isActive())
        self.assertEqual(self.model.closed, [])

    def test_rows_say_what_became_of_them(self):
        names = ("Closes", "Asks", "Tray", "Busy")
        dialog = self.open(Model(*(program(name, 2, 100 + n) for n, name in enumerate(names))))
        for name in names:
            self.row(name).tick.setChecked(True)
        self.model.states = {"Closes": CLOSED, "Asks": OPEN, "Tray": IN_BACKGROUND, "Busy": LEFT_ALONE}
        self.model.free = 7.4
        dialog.confirm_button.click()
        self.assertEqual({row.note.text() for row in dialog.rows.values()}, {"Closing…"})
        self.settle()
        words = lambda: [self.row(name).note.text() for name in names]   # noqa: E731
        self.assertEqual(words(), ["Closed", "Closing…", "Closing…", view.WORDS[LEFT_ALONE]])
        self.now += 14.9
        self.follow()
        self.assertEqual(words()[1], "Closing…")
        self.now += 0.2
        self.follow()
        self.assertEqual(words(), ["Closed", "Still open. It may be asking you to save.",
                                   "Window closed. It still runs in the background.",
                                   "Left open. It may be busy or have a question for you."])
        self.assertFalse(any(row.tick.isEnabled() for row in dialog.rows.values()))
        self.model.states["Asks"] = CLOSED                            # the player saved: true again
        self.follow()
        self.assertEqual(words()[1], "Closed")

    def test_one_that_stayed_open_can_be_ticked_again(self):
        dialog = self.open(Model(program("Asks", 2, 1), program("Busy", 2, 2)))
        for name in ("Asks", "Busy"):
            self.row(name).tick.setChecked(True)
        self.model.states = {"Asks": OPEN, "Busy": LEFT_ALONE}
        dialog.confirm_button.click()
        self.settle()
        self.now += 20
        self.follow()
        self.look()
        for name, words in (("Asks", view.STILL_OPEN), ("Busy", view.WORDS[LEFT_ALONE])):
            self.assertTrue(self.row(name).tick.isEnabled())
            self.assertFalse(self.row(name).tick.isChecked())
            self.assertEqual(self.row(name).note.text(), words)
        self.row("Asks").tick.setChecked(True)
        dialog.confirm_button.click()
        self.settle()
        self.assertEqual(self.model.closed[-1], ["Asks"])
        self.model.states["Asks"] = CLOSED
        self.follow()
        self.assertEqual(self.row("Asks").note.text(), "Closed")

    def test_the_measured_difference_not_a_promise(self):
        dialog = self.open(Model(program("Chrome", 3), free=5.1))
        self.assertEqual(dialog.amount.text(), "5.1 GB of 16 GB is free now.")
        self.row("Chrome").tick.setChecked(True)
        dialog.confirm_button.click()
        self.settle()
        self.model.states, self.model.free = {"Chrome": CLOSED}, 7.4
        self.follow()
        self.assertEqual(dialog.amount.text(), "7.4 GB of 16 GB is free now, 2.3 GB more than before.")
        self.model.free = 4.0                                          # another program took more: no "more"
        self.look()
        self.assertEqual(dialog.amount.text(), "4.0 GB of 16 GB is free now.")

    def test_nothing_found(self):
        dialog = self.open(Model())
        self.assertIn("Nothing big is open that Connect may close.", dialog.amount.text())
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertFalse(dialog.scroll.isVisible())

    def test_a_list_that_cannot_be_read(self):
        model = Model()
        model.error = OSError("no")
        dialog = self.open(model)
        self.assertEqual(dialog.amount.text(), view.NOT_READ)

    def test_a_close_that_fails_says_so_and_gives_the_rows_back(self):
        dialog = self.open(Model(program("Chrome", 3)))
        self.model.close_error = OSError("no")
        self.row("Chrome").tick.setChecked(True)
        dialog.confirm_button.click()
        self.settle()
        self.assertEqual((dialog.note.text(), dialog.note.isVisible()), (view.NOT_ASKED, True))
        self.assertTrue(self.row("Chrome").tick.isEnabled())
        self.assertFalse(self.row("Chrome").tick.isChecked())


class ListChangesTests(DialogCase):
    def test_rows_keep_their_place_and_new_ones_come_last(self):
        dialog = self.open(Model(program("Chrome", 3), program("Discord", 1, 101)))
        self.row("Discord").tick.setChecked(True)
        self.model.programs = [program("Game", 9, 102), program("Discord", 4, 101), program("Chrome", 2)]
        self.look()
        self.assertEqual([row.name.text() for row in dialog.rows.values()], ["Chrome", "Discord", "Game"])
        self.assertEqual(self.row("Discord").memory.text(), "4.0 GB")
        self.assertTrue(self.row("Discord").tick.isChecked())
        self.assertFalse(self.row("Game").tick.isChecked())

    def test_never_more_than_twelve(self):
        self.open(Model(*(program(f"A{n}", 2, 100 + n) for n in range(12))))
        self.model.programs = [program("New", 9, 300)] + self.model.programs
        self.look()
        self.assertEqual(len(self.dialog.rows), 12)

    def test_one_that_closed_by_itself_loses_its_tick(self):
        dialog = self.open(Model(program("Chrome", 3), program("Discord", 1, 101)))
        self.row("Chrome").tick.setChecked(True)
        self.model.programs = self.model.programs[1:]
        self.model.states = {"Chrome": CLOSED}
        self.look()
        row = self.row("Chrome")
        self.assertEqual((row.note.text(), row.tick.isChecked(), row.tick.isEnabled()), ("Closed", False, False))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.model.programs.insert(0, program("Chrome", 1, 555, window=9))     # opened again
        self.look()
        self.assertEqual((row.note.text(), row.tick.isChecked(), row.tick.isEnabled()), ("", False, True))
        self.assertEqual(row.program.targets[0].pid, 555)

    def test_a_tray_program_whose_window_opens_again_can_be_picked_again(self):
        dialog = self.open(Model(program("Chat", 3)))
        self.row("Chat").tick.setChecked(True)
        self.model.states = {"Chat": IN_BACKGROUND}
        dialog.confirm_button.click()
        self.settle()
        self.now += 16
        self.follow()
        self.assertEqual(self.row("Chat").note.text(), view.WORDS[IN_BACKGROUND])
        self.model.states = {"Chat": OPEN}
        self.follow()
        self.assertNotIn("save", self.row("Chat").note.text())
        self.model.programs = [program("Chat", 3, window=8)]
        self.look()
        row = self.row("Chat")
        self.assertEqual((row.note.text(), row.tick.isEnabled(), row.ticked()), ("", True, False))

    def test_another_process_behind_the_same_name_takes_the_tick_away(self):
        self.open(Model(program("Chrome", 3)))
        self.row("Chrome").tick.setChecked(True)
        self.model.programs = [program("Chrome", 3, 777, window=5)]
        self.look()
        self.assertFalse(self.row("Chrome").tick.isChecked())

    def test_one_a_rule_keeps_out_by_now(self):
        self.open(Model(program("Editor", 3)))
        self.row("Editor").tick.setChecked(True)
        self.model.programs = []
        self.look()
        row = self.row("Editor")
        self.assertEqual((row.note.text(), row.tick.isEnabled(), row.ticked()), (view.NOT_NOW, False, False))

    def test_one_that_only_shrank_stays(self):
        self.open(Model(program("Chrome", 3)))
        self.row("Chrome").tick.setChecked(True)
        self.model.allowed, self.model.programs = [program("Chrome", .05)], []
        self.look()
        self.assertTrue(self.row("Chrome").ticked())

    def test_the_clock_reads_again_and_follows_only_what_was_asked(self):
        dialog = self.open(Model(program("Chrome", 3)))
        reads = self.model.reads
        with mock.patch.object(dialog, "follow") as follow:
            for _ in range(view.READ_EVERY):
                dialog.tick()
            self.settle()
            follow.assert_not_called()
        self.assertEqual(self.model.reads, reads + 1)

    def test_a_dialog_that_is_gone_hears_nothing(self):
        dialog = self.open(Model(program("Chrome", 3)))
        dialog.look()
        dialog.close()
        dialog.deleteLater()
        self.settle()


class LookTests(DialogCase):
    def test_it_fits_a_small_window_and_cuts_long_names(self):
        long = "A program whose maker gave it a name that goes on and on and never seems to end at all"
        dialog = self.open(Model(program(long, 3), *(program(f"App {n}", 2, 101 + n) for n in range(11))))
        self.assertLessEqual(dialog.height(), 560)
        self.assertLessEqual(dialog.width(), 560)
        self.assertEqual(problems(dialog), [])
        self.assertTrue(self.row(long).name.shown_text().endswith("…"))
        self.assertEqual(dialog.heading.mark.tip_text, "Connect closes only what you tick, the same way as the X in the corner.")

    def test_every_state_fits(self):
        dialog = self.open(Model(*(program(f"App {n}", 2, 100 + n) for n in range(5))))
        for row, words in zip(dialog.rows.values(), (*view.WORDS.values(), view.NOT_NOW)):
            height = row.height()
            row.set_state(OPEN, words)
            QTest.qWait(1)
            self.assertEqual((row.height(), row.note.shown_text()), (height, words))
        self.assertEqual(problems(dialog), [])

    def test_a_full_list_costs_little_on_the_ui_thread(self):
        dialog = self.open(Model(*(program(f"App {n}", 2, 100 + n) for n in range(12))))
        result = (self.model.read(), {})
        best = min(self.cost(lambda: dialog.show_reading(result)) for _ in range(5))
        self.assertLess(best, 8, "ms, one frame's budget")

    @staticmethod
    def cost(work):
        started = time.perf_counter()
        work()
        return (time.perf_counter() - started) * 1000

    def test_reading_and_closing_never_run_on_the_ui_thread(self):
        import threading
        seen = []
        model = Model(program("Chrome", 3))
        for name in ("read", "close", "status", "memory"):
            work = getattr(model, name)
            setattr(model, name, lambda *given, work=work: seen.append(threading.current_thread()) or work(*given))
        dialog = self.open(model)
        self.row("Chrome").tick.setChecked(True)
        dialog.confirm_button.click()
        self.settle()
        self.follow()
        self.assertGreaterEqual(len(seen), 5)
        self.assertNotIn(threading.main_thread(), seen)


class BeforeStartTests(DialogCase):
    CHECK = ("Little free memory", "words")

    def start(self, answers, again=None, supported=True):
        """``answers``: what the player presses in turn. Gives (starts, times the dialog opened)."""
        opened, asked = [], []

        def ask(parent, title, detail, action, recommend=None):
            asked.append((action, recommend and recommend[0]))
            answer = answers.pop(0)
            if answer == "free":
                recommend[1]()
            return answer == "start"

        with mock.patch.object(free_memory.FreeMemory, "supported", return_value=supported):
            result = view.may_start(None, self.CHECK, again or (lambda: self.CHECK), ask,
                                    free_up=lambda: opened.append(1))
        self.asked = asked
        return result, len(opened)

    def test_enough_memory_starts_without_a_question(self):
        self.assertTrue(view.may_start(None, None, None, mock.Mock(side_effect=AssertionError)))

    def test_start_anyway_and_cancel(self):
        self.assertEqual(self.start(["start"]), (True, 0))
        self.assertEqual(self.asked, [("Start anyway", "Free up memory")])
        self.assertEqual(self.start(["cancel"]), (False, 0))

    def test_after_freeing_the_check_runs_again_by_itself(self):
        self.assertEqual(self.start(["free"], again=lambda: None), (True, 1))
        self.assertEqual(self.start(["free", "cancel"]), (False, 1))
        self.assertEqual(self.start(["free", "free", "start"]), (True, 2))

    def test_elsewhere_the_question_is_as_before(self):
        self.assertEqual(self.start(["cancel"], supported=False), (False, 0))
        self.assertEqual(self.asked, [("Start anyway", None)])

    def test_the_question_recommends_and_never_starts_by_that_button(self):
        for press, expected, picked in (("Free up memory", False, 1), ("Start anyway", True, 0), ("Cancel", False, 0)):
            chosen, shown = [], []

            def answer(dialog):
                buttons = {b.text(): b for b in dialog.findChildren(components.QPushButton)}
                shown.append((buttons["Free up memory"].property("kind"), buttons["Start anyway"].property("kind"),
                              buttons["Free up memory"].isDefault()))
                buttons[press].click()
                return dialog.result()

            with mock.patch.object(Dialog, "exec", answer):
                said = components.confirm(self.host, "t", "d", "Start anyway",
                                          recommend=("Free up memory", lambda: chosen.append(1)))
            self.assertEqual((said, len(chosen), shown), (expected, picked, [("primary", "secondary", True)]))

    def test_the_server_folder_is_kept_out(self):
        ctx = NS(preparation=NS(jobs=NS(root="D:\\Ark")))
        self.assertEqual(view.server_folders(ctx), ("D:\\Ark",))
        self.assertEqual(view.server_folders(NS(preparation=None)), ())


if __name__ == "__main__":
    unittest.main()
