"""build27: Connect is closed in the middle of a mod download. The next start undoes or finishes what was half done,
never says Ready for a mod that isn't whole, and offers to go on: one click, never by itself.

The kills are real: another Python runs the model with the fake SteamCMD (test_b27_download) and is ended the way
Task Manager does it. Temporary folders only."""

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import mod_run
from sharever_connect.client_mods import ARK_OPEN, MISSING, READY, UPDATE, ClientMods, ModInfo
from sharever_connect.client_mods_qt import GAME, ClientModsModel
from sharever_connect.device_session import ConnectionState
from sharever_connect.mod_run import Run, RunNotes
from sharever_connect.mods_api import ModsError
from sharever_connect.views.mods_interrupted import InterruptedCard
from tests import layout_fit
from tests.test_b27_download import A, B, C, Build27Case

REPO = Path(__file__).resolve().parent.parent
LIST = "list:5b0f2a34-6c1d-4e2f-9a7b-0123456789ab"

# Connect in another process: it downloads the list, and stands still where it is told to, so that it can be killed.
CHILD = r"""
import os, sys, threading, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
root, where, ids = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(",")
from PySide6.QtWidgets import QApplication
from sharever_connect import ark_workshop, client_mods, mod_store
from sharever_connect.client_mods import ClientMods, ModInfo
from sharever_connect.client_mods_qt import ClientModsModel
from tests.test_b27_download import fake_steamcmd
tools, game = root / "tools", root / "lib" / "steamapps" / "common" / "ARK"

def stand_still():
    (root / "pid.new").write_text(str(os.getpid()))
    os.replace(root / "pid.new", root / "pid.txt")
    time.sleep(300)

steps, last = [0], ids[-1]
real_move, real_cook, real_record = mod_store.move, mod_store._cook, mod_store.write_record

def move(source, target, cancel=None, seconds=None):
    real_move(source, target, cancel, seconds)
    if where.startswith("move") and "mod-staging-" not in str(source) and (last in str(target) or last in str(source)):
        steps[0] += 1
        if steps[0] == int(where[4:]):
            stand_still()

def cook(source, output, cancel, progress=None):
    size = real_cook(source, output, cancel, progress)
    if where == "unpack" and last in str(source):
        (output / "Dinos" / "big.umap").write_bytes(b"half")
        stand_still()
    return size

def record(path, value):
    real_record(path, value)
    if where == "receipt" and Path(path).name == "mod-%s.json" % last:
        stand_still()

app = QApplication.instance() or QApplication([])
engine = ClientMods(tools, game, ark_open=lambda: False)
model = ClientModsModel(SimpleNamespace(parity=True, call=lambda *a, **k: None), tools, find_game=lambda: game,
                        details=lambda numbers: {}, engine=lambda t, r: engine)
model.details = {n: ModInfo(n, "Mod " + n, 4000, "77" + n) for n in ids}
if where == "download":
    threading.Thread(target=lambda: (time.sleep(0.2), [time.sleep(0.05) for _ in iter(
        lambda: (tools / "steamcmd/steamapps/workshop/downloads/346110" / last / "part.bin").exists(), True)],
        stand_still()), daemon=True).start()
with patch.object(ark_workshop, "_bootstrap"), fake_steamcmd(root / "session.py", str(tools)), \
        patch.object(mod_store, "move", move), patch.object(mod_store, "_cook", cook), \
        patch.object(mod_store, "write_record", record):
    model._engine()
    model.look_for_interrupted()
    model.download_list(sys.argv[4], tuple(ids), "Dino Pack")
    end = time.monotonic() + 60
    while time.monotonic() < end and model.job is not None:
        app.processEvents()
        time.sleep(0.005)
"""


class Case(Build27Case):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, until, timeout=20):
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(until())

    def killed(self, where, ids=(A, B)):
        """Run the list in another process and end it at ``where``; its SteamCMD's pids."""
        (self.root / "pid.txt").unlink(missing_ok=True)
        script = self.root / "child.py"
        script.write_text(CHILD, encoding="utf-8")
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(REPO), PYTHONIOENCODING="utf-8")
        child = subprocess.Popen([sys.executable, str(script), str(self.root), where, ",".join(ids), LIST],
                                 cwd=REPO, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, text=True)
        self.addCleanup(child.stderr.close)
        note = self.root / "pid.txt"
        deadline = time.monotonic() + 60
        while not note.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if not note.exists():
            child.kill()
            self.fail("the run never came to " + where + ": " + child.stderr.read()[-2000:])
        process = psutil.Process(int(note.read_text()))      # the real Python, not the venv's launcher
        process.kill()
        process.wait(10)
        child.wait(10)
        return [int(line.split()[0]) for line in self.sessions()]

    def start(self, answers=None, open=False, sizes=None):
        """Connect starts again: a new model with a new engine, as window.py makes it."""
        self.open = open
        engine = ClientMods(self.tools, self.game, ark_open=lambda: self.open)
        engine.workshop.sleep = lambda seconds: None
        social = SimpleNamespace(parity=True, call=lambda *args, **kwargs: None)
        asked = self.asked = []

        def details(numbers):
            asked.extend(numbers)
            return {number: ModInfo(number, "Mod " + number, 4000, "77" + number) for number in numbers}

        model = ClientModsModel(social, self.tools, find_game=lambda: self.game, details=details,
                                engine=lambda tools, root: engine)
        self.addCleanup(model.close)

        def answer(_id):
            if isinstance(answers, Exception):
                raise answers
            return {}

        model.sync = SimpleNamespace(api=SimpleNamespace(get=answer, host_mods=answer), keep={}, started=lambda job: None,
                                     switches=lambda world: {}, keeping=lambda world: True,
                                     finished=lambda job, problem: problem, scan=None,
                                     scan_work=lambda engine, lists: None, scanned=lambda scan: None)
        self.engine, self.model = engine, model
        model.look_for_interrupted()
        model._run(model.quick, model._engine, lambda _: None)   # as the first look at the Mods folder does
        return model

    def card(self, model):
        hosting = SimpleNamespace(ark_client_open=self.open)
        page = QWidget()
        self.addCleanup(page.deleteLater)
        card = InterruptedCard(SimpleNamespace(client_mods=model, hosting=hosting), page)
        return card, hosting

    def mod_state(self, number):
        return self.engine.states((number,), {number: ModInfo(number, "", 4000, "77" + number)})[0].state

    def notes(self):
        return RunNotes(self.tools).read()

    def note(self, **more):
        values = dict(key=LIST, kind=GAME, name="Dino Pack", mods=(A, B), versions={A: "77" + A, B: "77" + B})
        RunNotes(self.tools).begin(Run(**dict(values, **more)))


class Killed(Case):
    def go_on(self, missing, sessions):
        """The next start offers the rest; nothing starts by itself; Continue downloads only that."""
        model = self.start()
        card, _hosting = self.card(model)
        self.wait(lambda: model.interrupted)
        self.assertFalse(card.isHidden())
        self.assertEqual(card.title.text(), "Your mod download was interrupted")
        left = f"{len(missing)} of 2 mods left"
        self.assertEqual(card.text.text(), f"Dino Pack · {left}")
        self.assertEqual(model.interrupted[0][1], missing)
        for number in missing:
            self.assertNotEqual(self.mod_state(number), READY)
        self.assertIsNone(model.job)
        self.assertEqual(len(self.sessions()), sessions)     # an offer, nothing more
        card.continue_button.click()
        self.assertEqual(card.text.text(), "Looking at what is still missing…")
        self.wait(lambda: model.job is not None)
        self.wait(lambda: model.job is None)
        self.assertEqual(model.errors, {})
        for number in (A, B):
            self.assertTrue(self.here(number))
            self.assertEqual(self.mod_state(number), READY)
            self.assertEqual((self.folder / number / "Dinos" / "big.umap").read_bytes(), number.encode() * 9000)
        self.assertEqual(self.notes(), ())
        self.wait(lambda: card.isHidden())
        self.assertEqual(sorted(path.name for path in self.state_left()), [])
        return " ".join(self.sessions()[sessions:])

    def state_left(self):
        return [path for path in self.state.iterdir()
                if path.name.startswith(("mod-txn-", "mod-staging-", "mod-pending"))]

    def test_during_the_download(self):
        self.mode("half " + B)
        pids = self.killed("download")
        for pid in pids:                                      # Steam's tool never outlives Connect
            psutil.wait_procs([psutil.Process(pid)] if psutil.pid_exists(pid) else [], timeout=10)
            self.assertFalse(psutil.pid_exists(pid))
        self.assertTrue((self.tools / "steamcmd/steamapps/workshop/downloads/346110" / B / "part.bin").exists())
        self.mode("none")
        later = self.go_on((A, B), len(pids))
        self.assertIn(B, later)

    def test_during_unpacking(self):
        pids = self.killed("unpack")
        content = self.tools / "steamcmd/steamapps/workshop/content/346110"
        self.assertEqual([path.name for path in content.iterdir()], [B])   # down: Steam's tool only checks it
        later = self.go_on((B,), len(pids))
        self.assertNotIn(A, later)                            # the finished one isn't downloaded again

    def test_in_the_middle_of_a_first_install(self):
        for point in ("move1", "move2"):                      # the folder in place; the .mod file too, no receipt
            with self.subTest(point):
                pids = self.killed(point)
                self.assertTrue((self.state / "mod-pending.json").exists())
                model = self.start(open=True)                 # ARK is open, so it can't be undone yet
                self.wait(lambda: model.interrupted)
                self.assertTrue((self.folder / B).exists())   # files are there, and still it is no mod
                self.assertEqual(self.mod_state(B), MISSING)
                self.assertIsNone(self.engine.source(B))
                model.close()
                later = self.go_on((B,), len(pids))
                self.assertNotIn(A, later)
                self.clear()

    def test_in_the_middle_of_an_update_the_old_version_comes_back_first(self):
        for point in ("move1", "move2", "move3", "move4"):
            with self.subTest(point):
                self.old_version()
                pids = self.killed(point)
                self.assertTrue((self.state / "mod-pending.json").exists())
                model = self.start(open=True)                 # ARK is open: nothing is moved under it
                self.wait(lambda: model.interrupted)
                self.assertTrue((self.state / "mod-pending.json").exists())
                self.assertNotEqual(self.mod_state(B), READY)
                model.close()
                model = self.start()                          # closed again: whole and old, before any download
                self.wait(lambda: model.interrupted)
                self.assertEqual((self.folder / B / "Dinos" / "big.umap").read_bytes(), b"old")
                self.assertEqual((self.folder / (B + ".mod")).read_bytes(), b"old descriptor")
                self.assertFalse((self.state / "mod-pending.json").exists())
                self.assertEqual(self.mod_state(B), UPDATE)
                model.close()
                self.go_on((B,), len(pids))
                self.clear()

    def test_a_finished_runs_note_goes_also_while_another_program_reads_it(self):
        """24 Dec: read at that very moment (an antivirus does), Windows refused the delete and the note stayed."""
        self.note()
        notes = RunNotes(self.tools)
        self.assertTrue(notes.read())
        reader = open(notes.path, "rb")
        threading.Timer(0.2, reader.close).start()
        notes.end(LIST, GAME)
        self.assertFalse(notes.path.exists())

    def test_right_after_the_receipt_the_mod_counts_as_in(self):
        self.killed("receipt")
        model = self.start()
        self.wait(lambda: self.engine_ready(model))
        self.wait(lambda: not self.notes())                   # nothing is left to do: no offer, no note
        self.assertEqual(model.interrupted, ())
        self.assertEqual((self.mod_state(A), self.mod_state(B)), (READY, READY))
        self.assertFalse((self.state / "mod-pending.json").exists())

    def engine_ready(self, model):
        return model.engine is not None

    def old_version(self):
        """B in the version Connect put there earlier."""
        source = self.root / "old"
        (source / "Dinos").mkdir(parents=True, exist_ok=True)
        (source / "Dinos" / "big.umap").write_bytes(b"old")
        with patch("sharever_connect.mod_store.descriptor", return_value=b"old descriptor"):
            self.mods.workshop.state.mkdir(parents=True, exist_ok=True)
            self.mods.workshop._publish(B, "1", source, threading.Event())

    def clear(self):
        import shutil
        for path in (self.folder, self.state, self.tools / "steamcmd" / "steamapps"):
            shutil.rmtree(path, ignore_errors=True)
        self.folder.mkdir()
        for name in ("sessions.log", "mod-run.json"):
            (self.tools / name).unlink(missing_ok=True)
        (self.root / "pid.txt").unlink(missing_ok=True)
        self.mods = ClientMods(self.tools, self.game, ark_open=lambda: self.open)


class TheOffer(Case):
    def test_not_after_a_normal_finish_a_pause_or_a_cancel(self):
        model = self.start()
        self.wait(lambda: model.engine is not None)
        model.details = {number: ModInfo(number, "Mod", 4000, "77" + number) for number in (A, B, C)}
        seen = []
        model.changed.connect(lambda: seen.append(self.notes()) if model.job is not None else None)
        model.download_list(LIST, (A,), "Dino Pack")
        self.wait(lambda: model.job is None)
        self.assertTrue(any(runs and runs[0].mods == (A,) for runs in seen), "it was noted while it ran")
        self.assertEqual(self.notes(), ())
        self.mode("half " + B)
        model.download_list(LIST, (B,), "Dino Pack")
        self.wait(lambda: self.notes() and self.sessions()[-1].count(B))
        model.cancel_for(LIST)                                # Pause and Cancel both come here
        self.wait(lambda: model.job is None)
        self.assertEqual(self.notes(), ())
        again = self.start()
        self.wait(lambda: again.engine is not None)
        self.quiet(again)
        self.assertEqual(again.interrupted, ())

    def quiet(self, model):
        """Everything the model's worker had to do is done, and its answers are in."""
        done = []
        model._run(model.quick, lambda: 1, done.append)
        self.wait(lambda: done)
        end = time.monotonic() + 0.3
        self.wait(lambda: time.monotonic() > end)

    def test_after_a_failed_run_there_is_an_error_not_an_offer(self):
        model = self.start()
        self.wait(lambda: model.engine is not None)
        self.mode("fail " + A)
        model.download_list(LIST, (A,), "Dino Pack")
        self.wait(lambda: model.job is None)
        self.assertIn((GAME, LIST), model.errors)
        self.assertEqual(self.notes(), ())

    def test_closing_connect_keeps_it_unless_the_player_had_stopped_it(self):
        for stop, left in ((False, 1), (True, 0)):
            model = self.start()
            self.wait(lambda: model.engine is not None)
            before = len(self.sessions())
            self.mode("half " + C)
            model.download_list(LIST, (C,), "Dino Pack")
            self.wait(lambda: len(self.sessions()) > before)
            if stop:
                model.cancel()
            model.close()                                     # the window closed: the run ends with it
            model.slow.shutdown(wait=True)
            model.quick.shutdown(wait=True)
            self.assertEqual(len(self.notes()), left)

    def test_dismiss_forgets_it(self):
        self.note()
        model = self.start()
        card, _hosting = self.card(model)
        self.wait(lambda: not card.isHidden())
        self.assertEqual((card.continue_button.text(), card.dismiss_button.text()), ("Continue", "Dismiss"))
        for control in (card.continue_button, card.dismiss_button):
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        card.dismiss_button.click()
        self.assertTrue(card.isHidden())
        self.wait(lambda: not self.notes())
        self.assertEqual(self.sessions(), [])

    def test_ark_open_holds_continue_and_says_why(self):
        self.note()
        model = self.start(open=True)
        card, hosting = self.card(model)
        self.wait(lambda: not card.isHidden())
        self.assertFalse(card.continue_button.isEnabled())
        self.assertEqual(card.blocked.text(), ARK_OPEN)
        self.assertTrue(card.dismiss_button.isEnabled())
        self.open = hosting.ark_client_open = False
        card.refresh()
        self.assertTrue(card.continue_button.isEnabled())
        self.assertTrue(card.blocked.isHidden())

    def test_a_deleted_list_or_world_isnt_offered(self):
        for key in (LIST, "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"):
            self.note(key=key)
            model = self.start(answers=ModsError("not_found", 404))
            self.wait(lambda: not self.notes())
            self.assertEqual(model.interrupted, ())

    def test_a_list_deleted_after_the_offer_is_said(self):
        self.note()
        model = self.start()
        card, _hosting = self.card(model)
        self.wait(lambda: not card.isHidden())
        with patch.object(model, "_gone", return_value=True):
            card.continue_button.click()
            self.wait(lambda: not model.continuing)
        self.assertEqual(card.text.text(), "“Dino Pack” isn’t there any more, so there is nothing left to continue.")
        self.assertTrue(card.continue_button.isHidden())
        self.assertEqual(self.sessions(), [])
        card.dismiss_button.click()
        self.assertTrue(card.isHidden())

    def test_without_an_answer_it_is_still_offered(self):
        self.note()
        model = self.start(answers=ModsError("network"))
        self.wait(lambda: model.interrupted)
        self.assertEqual(model.interrupted[0][1], (A, B))

    def test_mods_that_arrived_meanwhile_arent_downloaded(self):
        self.note()
        model = self.start()
        self.wait(lambda: model.interrupted)
        self.install(A)                                       # ARK or a Start brought them
        self.install(B)
        sessions = len(self.sessions())
        self.assertTrue(model.continue_interrupted())
        self.wait(lambda: not model.continuing)
        self.assertEqual(model.interrupted, ())
        self.assertIsNone(model.job)
        self.assertEqual(len(self.sessions()), sessions)
        self.wait(lambda: not self.notes())

    def test_a_failure_after_continue_is_shown_on_the_card(self):
        self.note(mods=(A,))
        self.mode("fail " + A)
        model = self.start()
        card, _hosting = self.card(model)
        self.wait(lambda: not card.isHidden())
        self.assertEqual(card.text.text(), "Dino Pack · 1 mod left")
        card.continue_button.click()
        self.wait(lambda: model.job is not None)
        self.assertEqual(card.title.text(), "Your mods are downloading")
        self.assertTrue(card.continue_button.isHidden())
        self.wait(lambda: model.job is None)
        self.assertEqual(card.title.text(), "Your mod download stopped")
        self.assertTrue(card.text.text().startswith("Not all mods for Dino Pack downloaded."))
        card.dismiss_button.click()
        self.assertTrue(card.isHidden())

    def going(self):
        """(model, card, its run) of a list that downloads after Continue; the run ends when the test says so."""
        self.note(mods=(A,))
        model = self.start()
        card, _hosting = self.card(model)
        self.wait(lambda: not card.isHidden())
        job = SimpleNamespace(kind=GAME, world_id=LIST, numbers=(A,), index=0, note=None, short=None, fraction=0.5,
                              stopped=False, paused=False, ended=True, line=lambda: "1 of 1", result=lambda: "Ready")
        model.job, card.following = job, (LIST, GAME)
        model.interrupted = ()
        model.changed.emit()
        self.assertEqual(card.title.text(), "Your mods are downloading")
        return model, card, job

    def test_a_failure_doesnt_wait_for_the_look_at_the_folders(self):
        """30 Dec: the card went on saying that the mods are downloading until that look was done."""
        model, card, job = self.going()
        model.check = lambda *args, **kwargs: None            # a slow drive: the look isn't back
        model._finished(job, "Steam didn't answer.")
        self.assertEqual(card.title.text(), "Your mod download stopped")
        self.assertTrue(card.text.text().endswith("Steam didn't answer."))

    def test_a_look_that_fails_leaves_nothing_downloading(self):
        model, card, job = self.going()
        told = []
        with patch.object(model, "_server", side_effect=OSError("the drive is gone")), \
                self.assertLogs("sharever_connect.client_mods_qt", "ERROR"):
            model._finished(job, None)
            self.wait(card.isHidden)
            model.changed.connect(lambda: told.append(1))
            model.check()
            self.wait(lambda: model.quick.submit(int).result() == 0)
        self.assertEqual((model.errors, told), ({}, []), "a look that keeps failing redraws nothing")


class OnThePages(unittest.TestCase):
    """The card on the real Home and Mods page, narrow and wide: shown, whole, and its words fit."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from tests.test_friends import FakeSocialClient, SocialModel, session
        from tests.test_ui import IDLE, ScreenTests as Screens
        self.social = SocialModel(FakeSocialClient(), session(8, ConnectionState.CONNECTED))
        self.addCleanup(self.social.close)
        screens = Screens("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(IDLE, social=self.social)
        window.friends_feed.stop()
        window.guide.close_guide()
        return window

    def test_the_window_looks_once_when_it_starts(self):
        with patch.object(ClientModsModel, "look_for_interrupted") as look:
            self.assertIsNotNone(self.window().ctx.client_mods)
        look.assert_called_once_with()

    def test_home_and_mods_show_it_also_when_opened_after_the_offer(self):
        from sharever_connect.views.home import HomeView
        from sharever_connect.views.mods_page import ModsView
        window = self.window()
        model = window.ctx.client_mods
        run = Run(LIST, GAME, "Every dinosaur mod my whole crew could possibly want this winter", (A, B, C))
        for View in (HomeView, ModsView):
            for before in (True, False):
                model.interrupted = ((run, (B, C)),) if before else ()
                view = View(window.ctx)
                self.addCleanup(view.deleteLater)
                view.show()
                self.assertEqual(view.interrupted.isVisible(), before)
                model.interrupted = ((run, (B, C)),)
                model.changed.emit()
                card = view.interrupted
                for width in (560, 800, 1200):
                    view.resize(width, 1400)   # a page stands in a scroll area: as tall as it needs
                    for _ in range(5):
                        self.app.processEvents()
                    self.assertTrue(card.isVisible() and card.continue_button.isVisible())
                    self.assertIn("2 of 3 mods left", card.text.text())
                    self.assertEqual(layout_fit.problems(card), [], (View, width))
                    for control in (card.continue_button, card.dismiss_button):
                        self.assertTrue(card.rect().contains(control.mapTo(card, control.rect().bottomRight())))
                model.interrupted = ()
                model.changed.emit()
                self.assertFalse(card.isVisible())
                view.hide()


class TheNote(Case):
    def test_a_damaged_odd_or_old_file_is_ignored(self):
        path = self.tools / mod_run.NAME
        good = {"key": LIST, "kind": GAME, "name": "x", "mods": [A], "versions": {}, "done": [], "keep": True,
                "at": time.time()}
        for text in ("", "{", "[]", "null", '{"version": 1}', '{"version": 1, "runs": 5}', "\x00\x01",
                     json.dumps({"version": 99, "runs": [good]}),
                     json.dumps({"version": 1, "runs": [dict(good, mods=["../../x"])]}),
                     json.dumps({"version": 1, "runs": [dict(good, mods=[])]}),
                     json.dumps({"version": 1, "runs": [dict(good, kind="other")]}),
                     json.dumps({"version": 1, "runs": [dict(good, at=time.time() - 31 * 86400)]}),
                     json.dumps({"version": 1, "runs": [dict(good, at="now")]}),
                     json.dumps({"version": 1, "runs": ["x", None]})):
            path.write_text(text, encoding="utf-8")
            self.assertEqual(self.notes(), (), text)
        path.write_text(json.dumps({"version": 1, "runs": ["x", good]}), encoding="utf-8")
        self.assertEqual([run.mods for run in self.notes()], [(A,)])
        path.write_text("{", encoding="utf-8")
        model = self.start()                                  # and Connect starts as always
        self.wait(lambda: model.engine is not None)
        self.assertEqual(model.interrupted, ())

    def test_it_can_never_stop_a_download(self):
        with patch.object(mod_run, "write_record", side_effect=PermissionError(13, "no")):
            model = self.start()
            self.wait(lambda: model.engine is not None)
            model.details = {A: ModInfo(A, "Mod", 4000, "77" + A)}
            with self.assertLogs("sharever_connect.mod_run", "WARNING"):
                model.download_list(LIST, (A,), "Dino Pack")
                self.wait(lambda: model.job is None)
        self.assertTrue(self.here(A))
        self.assertEqual(model.errors, {})

    def test_what_is_finished_is_written_as_it_goes(self):
        notes = RunNotes(self.tools)
        self.note()
        notes.finished(LIST, GAME, A)
        self.assertEqual(notes.read()[0].done, (A,))
        self.note(key="other")
        self.assertEqual([run.key for run in notes.read()][0], "other")
        notes.end("other", GAME)
        self.assertEqual([run.key for run in notes.read()], [LIST])
        notes.end(LIST, GAME)
        self.assertFalse(notes.path.exists())


if __name__ == "__main__":
    unittest.main()
