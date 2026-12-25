"""build27: waits and refusals that must have a way on. A world whose save is in another server folder than the one in
Settings, a mod download that only a start may end, and steps that wait for the server folder while Connect closes.
Temporary folders only; no download runs."""

import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import command_execution, command_qt, preparation_panel, server_preparation
from sharever_connect.client_mods import SERVER_RUNNING, ServerMods
from sharever_connect.client_mods_qt import Job
from sharever_connect.command_execution import OTHER_FOLDER, Execution, for_start
from sharever_connect.command_qt import CommandJobs
from sharever_connect.components import apply_theme
from sharever_connect.game_discovery import MANAGED_MARK, MANAGED_MARKER, Discovery
from sharever_connect.hosting_panel import HostingJobs
from sharever_connect.local import Paths
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from sharever_connect.server_preparation import GIB, RECEIPT, install_lock, lock_policy
from sharever_connect.views import state
from sharever_connect.views.mods_interrupted import InterruptedCard

APP = QApplication.instance() or QApplication([])
WORLD = "0b6d5d3e-3c0e-4a34-9a53-6d5b0b6c1f11"
WAITING = "Waiting for the server mod download to finish…"


def pump(ready, seconds=5):
    end = time.monotonic() + seconds
    while not ready() and time.monotonic() < end:
        APP.processEvents()
        time.sleep(0.003)
    APP.processEvents()
    return ready()


def mark(folder, receipt=True):
    """``folder`` as Connect's own server folder."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MANAGED_MARKER).write_text(json.dumps(MANAGED_MARK), encoding="utf-8")
    if receipt:
        (folder / RECEIPT).write_text("{}", encoding="utf-8")
    return folder


def contents(folder):
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


class FolderCase(unittest.TestCase):
    """Server storage was moved from the default folder to another drive; a world's save stayed in the default one."""

    def setUp(self):
        apply_theme(APP)
        base = Path(self.enterContext(TemporaryDirectory()))
        paths = Paths(base / "connect")
        paths.create()
        self.jobs = preparation_panel.PreparationJobs(paths)
        self.addCleanup(self.jobs.close)
        self.jobs.inventory = Discovery((), (), ())
        self.jobs.refresh = Mock()
        self.home = mark(self.jobs.root)
        self.save = self.home / "server/ShooterGame/Saved/world/TheIsland.ark"
        self.save.parent.mkdir(parents=True)
        self.save.write_bytes(b"a world" * 50)
        self.drive = base / "d"
        self.drive.mkdir()
        self.enterContext(patch.object(state, "windows_supported", return_value=True))
        self.enterContext(patch.object(state, "free_at", return_value=400 * GIB))
        self.model = state.PreparationModel(self.jobs)
        self.addCleanup(self.model.deleteLater)
        self.choose(self.drive)

    def choose(self, folder):
        """Settings: Server storage, Change…, then Choose folder…."""
        with patch.object(state.Dialog, "exec", return_value=state.Dialog.DialogCode.Accepted), \
                patch.object(self.model, "drive_choices", return_value=[]), \
                patch.object(state.QFileDialog, "getExistingDirectory", return_value=str(folder)):
            self.model.choose_storage(None)

    def question(self, saves_in):
        question = state.DownloadQuestion(None, self.model, self.model.free_bytes(), saves_in=saves_in)
        self.addCleanup(question.deleteLater)
        return question


class OwnFolderTests(FolderCase):
    def test_settings_takes_the_default_folder_back_as_it_is(self):
        self.assertEqual(self.jobs.root, self.drive / state.SERVERS_FOLDER)
        self.choose(self.home)
        self.assertEqual(self.jobs.root, self.home)
        self.choose(self.drive)
        (self.home / MANAGED_MARKER).unlink()           # the default folder, also before anything is in it
        self.choose(self.home)
        self.assertEqual(self.jobs.root, self.home)

    def test_a_folder_with_connects_mark_is_never_nested(self):
        other = mark(self.drive / "ark servers")
        self.choose(other)
        self.assertEqual(self.jobs.root, other)
        self.choose(self.drive / "empty")
        self.assertEqual(self.jobs.root, self.drive / "empty" / state.SERVERS_FOLDER)

    def test_the_folder_window_takes_it_too(self):
        with patch.object(state.Dialog, "exec", return_value=state.Dialog.DialogCode.Accepted), \
                patch.object(self.model, "drive_choices", return_value=[]), \
                patch.object(state.QFileDialog, "getExistingDirectory", return_value=str(self.home)):
            self.assertEqual(self.model.pick_folder(None, "Title", "Detail", GIB), self.home)

    def test_a_drives_button_uses_connects_folder_on_that_drive(self):
        drive = Path(self.home.anchor)
        usual = drive / state.SERVERS_FOLDER
        ours = {self.home}
        with patch("sharever_connect.game_discovery.local_drives", return_value=(drive,)), \
                patch.object(state, "managed_marker_matches", side_effect=lambda folder: folder in ours):
            self.assertEqual([folder for folder, _, _ in self.model.drive_choices(GIB)], [self.home])
            ours.add(usual)                             # one of the usual name is there: that one, as before
            self.assertEqual([folder for folder, _, _ in self.model.drive_choices(GIB)], [usual])
            ours.clear()                                # nothing of Connect's on that drive yet
            self.assertEqual([folder for folder, _, _ in self.model.drive_choices(GIB)], [usual])


class WayBackTests(FolderCase):
    def test_one_button_goes_back_to_the_save_and_the_question_is_answered(self):
        question = self.question(self.home)
        self.assertTrue(question.change.isHidden(), "another folder is no way on for this world")
        self.assertFalse(question.home.isHidden())
        self.assertTrue(question.confirm_button.isHidden())
        self.assertIn(str(self.home), question.space.text())
        self.assertIn(f"Server storage now: {self.jobs.root}", question.where.text())
        words = question.home.fontMetrics().horizontalAdvance(question.home.text())
        self.assertGreater(question.home.maximumWidth(), words, "all its words show")
        question.home.click()
        self.assertTrue(pump(lambda: question.result() == question.DialogCode.Accepted))
        self.assertEqual(question.folder, self.home)

    def test_without_server_files_there_the_download_is_still_asked_for(self):
        (self.home / RECEIPT).unlink()
        question = self.question(self.home)
        question.home.click()
        self.assertTrue(pump(lambda: question.confirm_button.isEnabled()))
        self.assertEqual(question.result(), 0)
        self.assertIn("have to be downloaded there", question.space.text())
        self.assertIn(state.size_text(self.model.needed_bytes(self.home)), question.space.text())
        self.assertEqual((question.confirm_button.isHidden(), question.home.isHidden()), (False, True))

    def test_a_drive_that_is_away_is_said_and_looked_for_again(self):
        away = {self.home}
        with patch.object(state, "drive_away", side_effect=lambda folder: folder in away):
            question = self.question(self.home)
            question.home.click()
            self.assertTrue(pump(lambda: "isn’t connected" in question.space.text()))
            self.assertEqual(question.home.text(), "Look again")
            self.assertTrue(question.confirm_button.isHidden(), "no download to a drive that isn't there")
            question.home.click()
            self.assertTrue(pump(lambda: "Checking" not in question.space.text()))
            self.assertEqual(question.result(), 0)
            away.clear()                                # plugged in again
            question.home.click()
            self.assertTrue(pump(lambda: question.result() == question.DialogCode.Accepted))

    def test_a_missing_drive_is_said_at_once_when_it_is_the_one_in_settings(self):
        self.choose(self.home)
        with patch.object(state, "drive_away", return_value=True), patch.object(state, "free_at", return_value=None):
            question = self.question(self.home)
            self.assertIn("isn’t connected", question.space.text())
            self.assertEqual((question.home.isHidden(), question.confirm_button.isHidden()), (False, True))
            first = state.DownloadQuestion(None, self.model, None)      # no world: another drive is a way on
            self.addCleanup(first.deleteLater)
            self.assertIn("press Change…", first.space.text())
            self.assertEqual((first.change.isHidden(), first.confirm_button.isHidden()), (False, True))


class WholeWayTests(FolderCase):
    """Start on a world whose save stayed in the default folder, through the real question and the real step."""

    def setUp(self):
        super().setUp()
        self.engine = SimpleNamespace(
            storage_available=True, _superseded=lambda scope: False, web_deleted=lambda world: False,
            _need_idle=lambda: None, note_web_world=Mock(), web_world_folder=lambda world: self.home,
            mark_superseded=Mock())
        jobs = self.command = CommandJobs.__new__(CommandJobs)
        window = QWidget()
        self.addCleanup(window.deleteLater)
        window.restore_window, window.open_view = Mock(), Mock()
        window.ctx = SimpleNamespace(preparation=self.model)
        hosting = SimpleNamespace(engine=self.engine, active=lambda: False, closed=False, busy=False,
                                  evidence=SimpleNamespace(process_running=False),
                                  submit=lambda run, action=False, start=False: (self.started.append(start), run()))
        self.started, self.ended = [], []
        self.lease = SimpleNamespace(is_set=lambda: False, progress=lambda words: None)
        values = dict(available=lambda: True, journal=Mock(), preparation=self.jobs, warning=lambda text: None,
                      hosting=hosting, window=window, folder_changed=False, install_prompt=None,
                      finished=SimpleNamespace(emit=lambda work, outcome: self.ended.append(outcome)),
                      _finish=lambda work, outcome: self.ended.append(outcome))
        for name, value in values.items():
            setattr(jobs, name, value)
        self.claim = SimpleNamespace(kind="world.prepare", scope=SimpleNamespace(world_id=WORLD), world_name="Ours",
                                     command_id="c", payload={})
        self.work = SimpleNamespace(claim=self.claim, lease=self.lease, device="pc",
                                    payload=SimpleNamespace(map_id="TheIsland", active_mods=()))
        jobs.worker = SimpleNamespace(closed=False, work=self.work, device=SimpleNamespace(command_identity="pc"))
        self.enterContext(patch.object(command_execution, "check_install"))
        self.enterContext(patch.object(command_execution, "Configuration"))
        self.enterContext(patch.object(command_execution.StudioEngine, "prepare", return_value={}))
        self.enterContext(patch.object(Execution, "_report", staticmethod(lambda *args: None)))
        self.download = self.enterContext(patch.object(command_execution, "prepare_server"))

    def start(self):
        self.command.dispatch(self.work)
        prompt = self.command.install_prompt
        return prompt[0] if prompt is not None else None

    def test_moved_refused_back_with_the_button_and_the_start_goes_on(self):
        before = contents(self.home)
        for files_there in (False, True):               # the new drive without server files, and with them
            with self.subTest(files_there=files_there):
                self.choose(self.drive)
                if files_there:
                    mark(self.jobs.root)
                with self.assertRaises(PrepareError) as refused:
                    Execution(self.engine, self.jobs.root)._perform(self.claim, self.work.payload, self.lease,
                                                                    allow_install=True)
                self.assertEqual(str(refused.exception), OTHER_FOLDER)
                self.ended.clear()
                question = self.start()
                self.assertIsNotNone(question, "Start asks instead of ending with nothing to press")
                self.assertEqual(question.saves_in, self.home)
                question.home.click()
                self.assertTrue(pump(lambda: self.ended))
                self.assertEqual([outcome.state for outcome in self.ended], ["succeeded"], self.ended)
                self.assertEqual(self.jobs.root, self.home)
                self.assertEqual(json.loads(self.jobs.settings_path.read_text(encoding="utf-8"))["hosting"],
                                 str(self.home))
        self.assertEqual(self.started, [True, True])
        self.download.assert_not_called()
        self.assertEqual({name: data for name, data in contents(self.home).items() if name in before}, before)

    def test_cancel_says_why_nothing_started(self):
        question = self.start()
        question.reject()
        self.assertTrue(pump(lambda: self.ended))
        self.assertEqual(self.ended[0].detail, command_qt.SAVE_ELSEWHERE)
        self.assertEqual(self.jobs.root, self.drive / state.SERVERS_FOLDER)
        self.ended.clear()
        with patch.object(state, "drive_away", return_value=True):
            question = self.start()
            question.home.click()
            self.assertTrue(pump(lambda: question.there == "away"))
            question.reject()
            self.assertTrue(pump(lambda: self.ended))
        self.assertEqual(self.ended[0].detail, command_qt.DRIVE_AWAY)

    def test_a_world_in_the_folder_of_settings_is_not_asked_about(self):
        self.choose(self.home)
        self.assertIsNone(self.start())
        self.assertEqual([outcome.state for outcome in self.ended], ["succeeded"])


class LockCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.release, self.cancel = threading.Event(), threading.Event()
        self.ended = []

    def hold(self, what="the server mod download", start=False):
        """Another thread has the server folder, as a mod download has it: ``cancel`` ends it."""
        held = threading.Event()

        def run():
            with lock_policy(what, yields=self.cancel, start=start), install_lock(self.root):
                held.set()
                while not self.release.wait(0.02) and not self.cancel.is_set():
                    pass
                self.ended.append("done" if self.release.is_set() else "cancelled")

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.assertTrue(held.wait(5))
        self.addCleanup(lambda: (self.release.set(), thread.join(5)))
        return thread


class OnlyAStartTests(LockCase):
    def wait_for_it(self, **policy):
        """Another step wants the folder; ``release`` once it said so. What it said."""
        said = []

        def report(words):
            said.append(words)
            if len(said) == 2:                          # it had time to end the download by then
                self.release.set()

        with lock_policy("another step", wait=True, report=report, timeout=5, **policy), install_lock(self.root):
            pass
        return said

    def test_any_other_step_waits_and_the_download_goes_on_to_its_end(self):
        self.hold()
        self.assertIn(WAITING, self.wait_for_it())
        self.assertEqual(self.ended, ["done"])
        self.assertFalse(server_preparation.start_waiting(self.root))

    def test_a_start_still_ends_it(self):
        self.hold()
        self.wait_for_it(start=True)
        self.assertEqual(self.ended, ["cancelled"])

    def test_which_commands_are_a_start(self):
        kinds = {kind: for_start(SimpleNamespace(kind=kind, payload={})) for kind in command_execution.LOCK_WHAT}
        self.assertEqual({kind for kind, start in kinds.items() if start},
                         {"world.prepare", "world.applyConfig", "world.start"})
        self.assertTrue(for_start(SimpleNamespace(kind="world.admins", payload={"beforeStart": True})))

    def test_a_check_of_the_server_files_lets_it_finish(self):
        paths = Paths(self.root / "connect")
        paths.create()
        jobs = preparation_panel.PreparationJobs(paths)
        self.addCleanup(jobs.close)
        jobs.root, jobs.inventory = self.root, Discovery((), (), ())
        said, checked = [], []
        jobs.updated.connect(lambda progress: said.append(progress.stage))

        def prepare(root, **_more):
            with install_lock(root):
                checked.append(list(self.ended))

        self.hold()
        with patch.object(preparation_panel, "prepare_server", side_effect=prepare):
            jobs.start(check=True)
            self.assertTrue(pump(lambda: WAITING in said))
            self.assertFalse(self.cancel.is_set())
            self.release.set()
            jobs.running.result(5)
        self.assertEqual(checked, [["done"]])

    def test_a_mod_download_waits_for_a_check_and_goes_on(self):
        self.hold("the check of the server files")
        job = Job("w", ("731604991",), title="S+")
        job.next_mod(0, "S+", 100)
        mods = ServerMods(self.root, server_running=lambda: False)
        mods.workshop.acquire = Mock(return_value={"id": "731604991"})
        lines = []

        def report(progress):
            job.hear(progress)
            lines.append(job.line())
            if len(lines) == 2:
                self.release.set()

        self.assertEqual(mods.install("731604991", threading.Event(), report), {"id": "731604991"})
        self.assertEqual(lines[0], "Waiting for the check of the server files to finish…")
        self.assertNotIn("Waiting for", lines[-1])
        self.assertEqual(self.ended, ["done"])

    def test_its_wait_ends_with_cancel_with_a_start_and_when_the_world_runs(self):
        self.hold("the check of the server files")
        mods = ServerMods(self.root, server_running=lambda: self.release.is_set())
        cancel = threading.Event()
        with self.assertRaises(PrepareCancelled):
            mods.install("731604991", cancel, lambda progress: cancel.set())
        with self.assertRaises(PrepareError) as running:
            mods.install("731604991", threading.Event(), lambda progress: self.release.set())
        self.assertEqual(str(running.exception), SERVER_RUNNING)

    def test_a_download_leaves_the_folder_to_a_start_that_has_it(self):
        self.hold("the world’s start", start=True)
        with self.assertRaises(PrepareCancelled):
            ServerMods(self.root, server_running=lambda: False).install("731604991", threading.Event(), Mock())


class HostingStepTests(LockCase):
    def setUp(self):
        super().setUp()
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        self.jobs = HostingJobs(paths, SimpleNamespace(root=self.root, busy=False), APP)
        self.jobs.timer.stop()
        APP.processEvents()
        self.jobs.worker.submit(lambda: None).result(20)   # after its first look at this PC's worlds
        APP.processEvents()
        self.jobs.engine.observe = lambda: None
        self.closed = False
        self.addCleanup(self.jobs.deleteLater)
        self.addCleanup(lambda: self.closed or self.jobs.close())
        self.jobs.has_world_here = lambda world: True
        self.jobs.engine.worlds[WORLD.replace("-", "")] = SimpleNamespace(install=str(self.root), studio=True)
        self.wrote, self.answers = [], []

    def change(self, waiting=WAITING):
        """An admin change on People."""
        def step(world):
            with install_lock(self.root):
                self.wrote.append(list(self.ended))
                return ()

        self.assertTrue(self.jobs._access_step(WORLD, lambda rows, problem: self.answers.append(problem), step))
        self.assertTrue(pump(lambda: self.jobs.lock_waiting == waiting))

    def close(self):
        began = time.monotonic()
        self.closed = True
        late = threading.Timer(4, self.release.set)     # a close that waits for the other step fails, never hangs
        late.start()
        self.addCleanup(late.cancel)
        self.jobs.close()
        return time.monotonic() - began

    def test_an_admin_change_says_what_it_waits_for_and_the_download_ends_by_itself(self):
        self.hold()
        self.change()
        time.sleep(0.4)
        self.assertFalse(self.cancel.is_set())
        self.release.set()
        self.assertTrue(pump(lambda: self.answers))
        self.assertEqual((self.wrote, self.answers, self.jobs.lock_waiting), ([["done"]], [""], ""))

    def test_a_start_behind_an_admin_change_doesnt_wait_for_the_download(self):
        self.hold()
        self.change()
        ran = []
        self.assertTrue(self.jobs.submit(lambda: ran.append(True), action=True, start=True))
        self.assertTrue(pump(lambda: ran))
        self.assertEqual((self.ended, self.wrote), (["cancelled"], [["cancelled"]]))
        self.assertTrue(pump(lambda: not self.jobs.busy))
        self.assertFalse(self.jobs.start_queued)

    def test_a_start_behind_a_delete_or_a_backup_doesnt_wait_for_the_download_either(self):
        """Those keep the queue busy, so sharever.app's start isn't even handed over until they are done."""
        def step():
            with install_lock(self.root):
                self.wrote.append(list(self.ended))

        work = SimpleNamespace(claim=SimpleNamespace(kind="world.start", payload={}))
        commands = SimpleNamespace(available=lambda: not self.jobs.busy, hosting=self.jobs)
        self.hold()
        self.assertTrue(self.jobs.submit(step, action=True))
        self.assertTrue(pump(lambda: self.jobs.lock_waiting == WAITING))
        time.sleep(0.3)
        self.assertFalse(self.cancel.is_set(), "by itself it lets the download go on")
        self.assertFalse(CommandJobs.dispatch(commands, work))
        self.assertTrue(pump(lambda: not self.jobs.busy))
        self.assertEqual((self.ended, self.wrote), (["cancelled"], [["cancelled"]]))
        self.assertFalse(self.jobs.start_queued)

    def test_closing_ends_an_admin_change_that_waits(self):
        self.hold("the check of the server files")
        self.change("Waiting for the check of the server files to finish…")
        self.assertLess(self.close(), 3)
        self.assertEqual(self.wrote, [])

    def test_closing_ends_a_step_within_a_step_too(self):
        def bring_in():                                 # as crew_hosting does: its own words, no cancel of its own
            with lock_policy("bringing in the save", wait=True, report=lambda words: said.append(words)):
                with install_lock(self.root):
                    self.wrote.append(True)

        said = []
        self.hold()
        self.assertTrue(self.jobs.submit(bring_in, action=True))
        self.assertTrue(pump(lambda: said))
        self.assertLess(self.close(), 3)
        self.assertEqual(self.wrote, [])

    def test_a_step_within_a_start_counts_as_one(self):
        def bring_in():
            with lock_policy("bringing in the save", wait=True), install_lock(self.root):
                self.wrote.append(list(self.ended))

        self.hold()
        self.assertTrue(self.jobs.submit(bring_in, action=True, start=True))
        self.assertTrue(pump(lambda: self.wrote))
        self.assertEqual(self.wrote, [["cancelled"]])

    def test_the_wait_is_said_once(self):
        from sharever_connect.views.notify import Notifier
        notes = []
        ctx = SimpleNamespace(hosting=self.jobs, preparation=None, view=None)
        notifier = Notifier(ctx, SimpleNamespace(notifications=False))
        self.addCleanup(notifier.deleteLater)
        notifier.noted.connect(notes.append)
        self.jobs.lock_waiting = WAITING
        notifier.check_lock()
        notifier.check_lock()
        self.jobs.lock_waiting = ""
        notifier.check_lock()
        self.assertEqual([note.body for note in notes], [f"{WAITING} Then it goes on by itself."])


class ContinueCardTests(unittest.TestCase):
    def test_the_card_stays_while_continue_looks_and_then_shows_the_run(self):
        run = SimpleNamespace(key="list:1", kind="game", name="Dino Pack", mods=("1", "2"), paused=False)
        model = SimpleNamespace(interrupted=((run, ("2",)),), continuing=False, interrupted_note="", job=None,
                                queued=lambda key, kind: False, errors={}, names={"list:1": "Dino Pack"})

        def go_on():
            model.continuing = True
            return True

        model.continue_interrupted = go_on
        page = QWidget()
        self.addCleanup(page.deleteLater)
        card = InterruptedCard(SimpleNamespace(client_mods=model, hosting=None), page)
        card.go_on()
        card.refresh()                                  # anything moved while it still looks
        self.assertFalse(card.isHidden())
        model.continuing, model.interrupted = False, ()
        model.job = SimpleNamespace(world_id="list:1", kind="game", line=lambda: "Downloading", fraction=0.5)
        card.refresh()
        self.assertFalse(card.isHidden())
        self.assertIn("Downloading", card.text.text())
        model.job, model.errors = None, {("game", "list:1"): "It stopped."}
        card.refresh()
        self.assertEqual(card.text.text(), "It stopped.")


if __name__ == "__main__":
    unittest.main()
