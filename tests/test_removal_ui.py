"""Remove Sharever Connect: the confirm lists, the typed confirmation, progress, done, failed, off-thread."""

import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from sharever_connect.uninstall import Item, StepResult
from sharever_connect.views import removal
from sharever_connect.views.removal import DONE_TEXT, STEP_NAMES, RemovalJob, RemoveDialog, remove_connect

ITEMS = [
    Item("Sharever Connect app", "C:/Program Files/Sharever Connect", "program", 200 * 1024**2, True),
    Item("Connect settings, world list and logs", "C:/Users/x/AppData/Local/Sharever/Connect", "app_data",
         3 * 1024**2, True),
    Item("Device sign-in for this PC", "C:/x/state/device-v2.dpapi", "credentials", 2048, True),
    Item("ARK server files and world saves", "D:/Sharever", "server", 14 * 1024**3, False),
]


class FakeJob(QObject):
    """Stands in for RemovalJob: the dialog only uses these names."""

    planned = Signal(object)
    step = Signal(str, int, int)
    finished = Signal(bool, str)
    failed = Signal(str)

    def __init__(self, items=ITEMS):
        super().__init__()
        self.items = items
        self.started = []
        self.results = []
        self.removed_any = False
        self.measured = 0

    def measure(self):
        self.measured += 1

    def steps(self, keep_worlds):
        return STEP_NAMES

    def start(self, keep_worlds):
        self.started.append(keep_worlds)


def wait_until(app, condition, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def dialog(self, job=None):
        job = job or FakeJob()
        dialog = RemoveDialog(None, job)
        self.addCleanup(dialog.deleteLater)
        return dialog, job

    def confirm(self, dialog):
        dialog.typed.setText("REMOVE")
        dialog.confirm_button.click()


class ConfirmTests(Base):
    def test_lists_what_goes_and_what_stays_with_sizes(self):
        dialog, _ = self.dialog()
        removed = dialog.removed_texts()
        kept = dialog.kept_texts()
        for text in ("Sharever Connect app", "200 MB", "Connect settings, world list and logs",
                     "Device sign-in for this PC", "This PC is signed out of your Sharever account."):
            self.assertTrue(any(text in each for each in removed), (text, removed))
        self.assertFalse(any("server" in each.lower() for each in removed))
        self.assertIn("Worlds, saves, backups and the ARK server install", kept)
        self.assertIn("D:/Sharever", kept)
        self.assertTrue(any("14" in each and "GB" in each for each in kept), kept)
        self.assertEqual(dialog.confirm_button.text(), "Remove")
        self.assertEqual(dialog.confirm_button.property("kind"), "danger")

    def test_nothing_measured_promises_no_freed_space(self):
        from dataclasses import replace
        dialog, _ = self.dialog(FakeJob([replace(item, size_bytes=0) for item in ITEMS]))
        self.assertFalse([each for each in dialog.removed_texts() if "will be freed" in each])
        dialog, _ = self.dialog()
        self.assertTrue([each for each in dialog.removed_texts() if "will be freed" in each])

    def test_the_only_copy_of_a_save_is_never_deleted_and_can_go_to_the_crew_first(self):
        # 0.4.8: TEST2's newest save was on the laptop alone when Connect was removed there.
        sent = []
        job = FakeJob()
        dialog = RemoveDialog(None, job, at_risk=[{"worldId": "w1", "name": "TEST2", "crew": True},
                                                  {"worldId": "w2", "name": "Solo", "crew": False}],
                              send=lambda worlds: sent.append(worlds) or len(worlds))
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.delete_saves.isEnabled())
        self.assertFalse(dialog.delete_saves.isChecked())
        self.assertTrue(dialog.keep_worlds)
        self.assertIn("Only this PC has the newest save of TEST2, Solo", dialog.only_here.text())
        self.assertFalse(dialog.only_here.isHidden())
        self.assertFalse(dialog.send_button.isHidden())
        dialog.send_button.click()
        self.assertEqual(sent, [[{"worldId": "w1", "name": "TEST2", "crew": True}]])
        self.assertFalse(dialog.send_button.isEnabled())
        self.assertIn("until Worlds says your crew has them", dialog.only_here.text())

    def test_without_an_only_copy_the_choice_stays_open(self):
        dialog, _ = self.dialog()
        self.assertTrue(dialog.delete_saves.isEnabled())
        self.assertTrue(dialog.only_here.isHidden())
        self.assertTrue(dialog.send_button.isHidden())

    def test_only_here_asks_the_one_decision_about_every_world_and_every_received_copy(self):
        import uuid
        from sharever_connect import save_guard
        from sharever_connect.save_guard import BACK, HERE, NONE, UNPACKED, UNSURE, Newest
        from sharever_connect.views.removal import only_here, send_to_crew

        ids = {name: str(uuid.uuid4()) for name in ("Shared", "Mine", "Fresh", "Solo", "Sent here")}
        states = {ids["Shared"]: BACK, ids["Mine"]: HERE, ids["Fresh"]: NONE, ids["Solo"]: UNPACKED,
                  ids["Sent here"]: UNSURE}
        on_disk, asked = [], []
        sender = SimpleNamespace(latest={ids["Shared"]: {}, ids["Mine"]: {}}, recovered=True, packed={}, held=set(),
                                 finals={}, send_now=lambda world_id: True)
        store = SimpleNamespace(worlds=lambda: on_disk.append(1) or (ids["Sent here"],),
                                newest=lambda world_id: {"title": "Sent here"})
        engine = SimpleNamespace(run=None, web_deleted=lambda world_id: False, _epoch_retired=lambda *a: False,
                                 worlds={uuid.UUID(ids[name]).hex: SimpleNamespace(title=name, managed_epoch=None)
                                         for name in ("Shared", "Mine", "Fresh", "Solo")})
        jobs = []
        crew = SimpleNamespace(sender=sender, store=store, engine=engine, spawn=lambda work, done: jobs.append((work, done)))
        ctx = SimpleNamespace(hosting=SimpleNamespace(engine=engine), crew=crew)
        found = []
        with patch.object(save_guard, "newest", lambda _crew, world_id, ask: asked.append(ask) or Newest(states[world_id])):
            only_here(ctx, found.append, "now")
            self.assertEqual((found, on_disk), ([], []), "nothing is read on the UI thread")
            while jobs:
                work, done = jobs.pop(0)
                done(work(), None)
        self.assertEqual({item["name"]: item["crew"] for item in found[0]}, {"Mine": True, "Solo": False, "Sent here": False})
        self.assertEqual(set(asked), {"now"})
        self.assertEqual(send_to_crew(ctx, found[0]), 1)

    def test_the_list_comes_later_and_never_holds_the_window(self):
        answers = []
        job = FakeJob()
        dialog = RemoveDialog(None, job, look=lambda then, ask: answers.append((then, ask)))
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.delete_saves.isEnabled(), "not before it is known what would go")
        self.assertEqual(dialog.only_here.text(), removal.CHECKING_SAVES)
        answers.pop()[0]([])
        self.assertTrue(dialog.delete_saves.isEnabled())
        self.assertTrue(dialog.only_here.isHidden())

    def test_the_saves_are_looked_up_again_right_before_it_begins(self):
        answers = []
        job = FakeJob()
        dialog = RemoveDialog(None, job, look=lambda then, ask: answers.append((then, ask)))
        self.addCleanup(dialog.deleteLater)
        answers.pop()[0]([])
        dialog.delete_saves.setChecked(True)
        self.confirm(dialog)
        then, ask = answers.pop()
        self.assertEqual((ask, job.started, dialog.confirm_button.isEnabled()), ("now", [], False))
        then([{"worldId": "w1", "name": "Island", "crew": True, "sure": True}])   # saved again meanwhile
        self.assertEqual(job.started, [], "the player hears of it first")
        self.assertTrue(dialog.keep_worlds)
        self.assertIn("Only this PC has the newest save of Island", dialog.only_here.text())
        dialog.confirm_button.click()
        answers.pop()[0]([{"worldId": "w1", "name": "Island", "crew": True, "sure": True}])
        self.assertEqual(job.started, [True], "and then it is the player's choice, with the saves kept")

    def test_saves_that_cant_be_checked_are_kept_and_cancel_starts_nothing(self):
        answers = []
        job = FakeJob()
        dialog = RemoveDialog(None, job, look=lambda then, ask: answers.append(then))
        self.addCleanup(dialog.deleteLater)
        answers.pop()(None)
        self.assertEqual(dialog.only_here.text(), removal.CANT_CHECK_SAVES)
        self.assertFalse(dialog.delete_saves.isEnabled())
        self.confirm(dialog)
        dialog.reject()
        answers.pop()([])
        self.assertEqual(job.started, [])

    def test_delete_saves_moves_worlds_to_the_removed_list(self):
        dialog, _ = self.dialog()
        self.assertFalse(dialog.delete_saves.isChecked())
        dialog.delete_saves.setChecked(True)
        self.assertIn("ARK server files and world saves", dialog.removed_texts())
        self.assertNotIn("Worlds, saves, backups and the ARK server install", dialog.kept_texts())
        self.assertIn("can’t be recovered", dialog.saves_note.text())

    def test_remove_needs_the_typed_word_and_a_plan(self):
        dialog, job = self.dialog()
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.typed.setText("remov")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.accept()  # Enter with the button disabled does nothing
        self.assertEqual(job.started, [])
        dialog.typed.setText("remove")
        self.assertTrue(dialog.confirm_button.isEnabled())

        empty, _ = self.dialog(FakeJob(items=[]))
        empty.typed.setText("REMOVE")
        self.assertFalse(empty.confirm_button.isEnabled())
        self.assertTrue(any("couldn’t list" in text for text in empty.removed_texts()))

    def test_measures_off_the_ui_thread_when_no_plan_is_known(self):
        job = FakeJob(items=None)
        dialog, _ = self.dialog(job)
        self.assertEqual(job.measured, 1)
        self.assertTrue(any("Checking" in text for text in dialog.removed_texts()))
        dialog.typed.setText("REMOVE")
        self.assertFalse(dialog.confirm_button.isEnabled())
        job.planned.emit(ITEMS)
        self.assertTrue(dialog.confirm_button.isEnabled())


class ProgressTests(Base):
    def test_confirm_switches_to_progress_and_locks_the_dialog(self):
        dialog, job = self.dialog()
        dialog.delete_saves.setChecked(True)
        self.confirm(dialog)
        self.assertEqual(job.started, [False])
        self.assertTrue(dialog.running)
        self.assertEqual(dialog.heading.text(), "Removing Sharever Connect")
        self.assertIn("Don’t turn off your PC", dialog.warning.text())
        self.assertFalse(dialog.cancel_button.isEnabled())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.show()
        dialog.reject()   # Esc
        dialog.close()    # title bar
        self.assertTrue(dialog.isVisible())
        dialog.hide()

    def test_steps_check_off_as_they_finish(self):
        dialog, job = self.dialog()
        self.confirm(dialog)
        job.step.emit("hosting", 0, len(STEP_NAMES))
        self.assertEqual(dialog.step_list.state(), ([], "hosting"))
        job.step.emit("firewall", 2, len(STEP_NAMES))
        self.assertEqual(dialog.step_list.state(), (["hosting", "device"], "firewall"))

    def test_finished_thanks_and_close_exits(self):
        dialog, job = self.dialog()
        self.confirm(dialog)
        job.finished.emit(True, DONE_TEXT)
        self.assertEqual(dialog.heading.text(), "Sharever Connect was removed. Thanks for playing.")
        done, current = dialog.step_list.state()
        self.assertEqual(done, list(STEP_NAMES))
        self.assertIsNone(current)
        self.assertEqual(dialog.confirm_button.text(), "Close")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.exit_after)
        dialog.confirm_button.click()
        self.assertEqual(dialog.result(), RemoveDialog.DialogCode.Accepted)

    def test_failed_shows_the_error_with_copy_details(self):
        dialog, job = self.dialog()
        self.confirm(dialog)
        job.removed_any = True
        job.failed.emit("Not done · Removing firewall rules: the prompt was declined")
        self.assertEqual(dialog.heading.text(), "Removal didn’t finish")
        self.assertIn("prompt was declined", dialog.result_text.text())
        self.assertFalse(dialog.copy_button.isHidden())
        dialog.copy_button.click()
        self.assertIn("prompt was declined", QApplication.clipboard().text())
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.exit_after)   # something was removed: Connect can't carry on as before

    def test_blocked_before_anything_was_removed_keeps_connect_open(self):
        dialog, job = self.dialog()
        self.confirm(dialog)
        job.failed.emit("A world is running. Nothing was removed.")
        self.assertFalse(dialog.exit_after)


class FakeUninstall:
    """uninstall.plan/run stand-ins; run blocks until released, like a slow disk or a UAC prompt."""

    def __init__(self, results=None, error=None):
        self.release = threading.Event()
        self.entered = threading.Event()
        self.thread = None
        self.error = error
        self.results = results or [StepResult(name, True, "ok") for name in STEP_NAMES]

    def plan(self, keep_worlds, env=None):
        return ITEMS

    def run(self, keep_worlds, progress=None, env=None):
        self.thread = threading.current_thread()
        self.entered.set()
        self.release.wait(5)
        if self.error:
            raise self.error
        for result in self.results:
            progress(result)
        return self.results


class RemovalJobTests(Base):
    def job(self, fake):
        job = RemovalJob(fake, MagicMock())
        self.addCleanup(job.wait)
        self.addCleanup(fake.release.set)
        return job

    def test_runs_off_the_ui_thread_and_the_ui_keeps_working(self):
        fake = FakeUninstall()
        job = self.job(fake)
        steps, ends = [], []
        job.step.connect(lambda *args: steps.append(args))
        job.finished.connect(lambda ok, message: ends.append((ok, message)))
        began = time.monotonic()
        job.start(True)
        self.assertLess(time.monotonic() - began, 0.5)   # start() returns while removal is still blocked
        self.assertTrue(fake.entered.wait(5))
        self.assertIsNot(fake.thread, threading.main_thread())
        ticks = []
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, lambda: ticks.append(1))
        self.assertTrue(wait_until(self.app, lambda: ticks))  # the event loop runs during removal
        self.assertTrue(job.running)
        fake.release.set()
        self.assertTrue(wait_until(self.app, lambda: ends))
        self.assertEqual(ends, [(True, DONE_TEXT)])
        self.assertEqual(steps[0], ("hosting", 0, len(STEP_NAMES)))
        self.assertEqual(steps[-1], ("program", len(STEP_NAMES) - 1, len(STEP_NAMES)))
        self.assertFalse(job.running)

    def test_a_not_done_step_reports_failed_with_details(self):
        results = [StepResult("hosting", True, "No world is running."),
                   StepResult("device", True, "Signed out."),
                   StepResult("firewall", False, "Windows didn’t remove Sharever’s firewall rules.")]
        fake = FakeUninstall(results)
        fake.release.set()
        job = self.job(fake)
        failures = []
        job.failed.connect(failures.append)
        job.start(True)
        self.assertTrue(wait_until(self.app, lambda: failures))
        self.assertIn("Not done · Removing firewall rules", failures[0])
        self.assertTrue(job.removed_any)

    def test_a_running_world_blocks_and_nothing_counts_as_removed(self):
        fake = FakeUninstall([StepResult("hosting", False, "A world is running. Nothing was removed.")])
        fake.release.set()
        job = self.job(fake)
        failures = []
        job.failed.connect(failures.append)
        job.start(True)
        self.assertTrue(wait_until(self.app, lambda: failures))
        self.assertFalse(job.removed_any)

    def test_an_exception_is_reported_not_swallowed(self):
        fake = FakeUninstall(error=OSError("disk went away"))
        fake.release.set()
        job = self.job(fake)
        failures = []
        job.failed.connect(failures.append)
        job.start(True)
        self.assertTrue(wait_until(self.app, lambda: failures))
        self.assertIn("disk went away", failures[0])

    def test_measure_runs_off_thread(self):
        fake = FakeUninstall()
        job = self.job(fake)
        got = []
        job.planned.connect(got.append)
        job.measure()
        self.assertTrue(wait_until(self.app, lambda: got))
        self.assertEqual(got[0], ITEMS)

    def test_steps_leave_out_servers_when_there_are_none_to_keep(self):
        job = self.job(FakeUninstall())
        job.items = [item for item in ITEMS if item.kind != "server"]
        self.assertNotIn("servers", job.steps(True))
        self.assertIn("servers", job.steps(False))

    def test_switches_to_the_engine_worker_when_it_exists(self):
        class EngineJob(QObject):
            step = Signal(str, int, int)
            finished = Signal(bool, str)
            failed = Signal(str)

            def __init__(self, keep_worlds, env=None):
                super().__init__()
                self.keep_worlds = keep_worlds
                self.started = False

            def start(self):
                self.started = True

        fake = FakeUninstall()
        fake.RemovalJob = EngineJob
        job = self.job(fake)
        ends, steps = [], []
        job.finished.connect(lambda ok, message: ends.append(ok))
        job.step.connect(lambda *args: steps.append(args))
        job.start(False)
        self.assertTrue(job.engine.started)
        self.assertFalse(job.engine.keep_worlds)
        self.assertIsNone(fake.thread)  # the old uninstall.run wasn't used
        job.engine.step.emit("device", 1, 8)
        job.engine.finished.emit(True, DONE_TEXT)
        self.assertEqual(steps, [("device", 1, 8)])
        self.assertEqual(ends, [True])


class RemoveConnectTests(Base):
    def test_a_running_world_stops_before_any_dialog(self):
        environment = MagicMock()
        environment.hosting_running.return_value = True
        fake = SimpleNamespace(WindowsEnvironment=MagicMock(return_value=environment))
        finish = MagicMock()
        with patch.object(removal.Dialog, "exec", return_value=0) as shown, \
                patch.object(removal, "RemoveDialog") as chooser:
            remove_connect(None, lambda: True, finish, uninstall=fake)
        shown.assert_called_once()
        chooser.assert_not_called()
        finish.assert_not_called()

    def test_exits_only_when_the_dialog_says_so(self):
        environment = MagicMock()
        environment.hosting_running.return_value = False
        fake = SimpleNamespace(WindowsEnvironment=MagicMock(return_value=environment))
        for exit_after in (False, True):
            finish = MagicMock()
            with patch.object(removal, "RemoveDialog") as chooser:
                chooser.return_value.exit_after = exit_after
                remove_connect(None, lambda: False, finish, uninstall=fake, job=FakeJob())
            self.assertEqual(finish.called, exit_after)


if __name__ == "__main__":
    unittest.main()
