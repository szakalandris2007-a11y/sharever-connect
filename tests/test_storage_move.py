"""Another drive for the server folder, and the ARK server files deleted from it. A save is never at risk: the old folder
stays whole until the copy is checked and in use. Temporary folders only; the real folder lock is Windows' own."""

import json
import os
import threading
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect import preparation_panel, storage_move
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_worlds import World
from sharever_connect.components import apply_theme
from sharever_connect.game_discovery import Discovery
from sharever_connect.local import Paths
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from sharever_connect.server_preparation import APPS, ASE_SERVER, GIB, RECEIPT
from sharever_connect.storage_move import (COPIED, MOVING, Move, Note, clean_up, delete_server_files, left_over,
                                           move_storage)
from sharever_connect.views import state
from sharever_connect.views.notify import Notifier
from tests import test_ui
from tests.test_b27_stuck import contents, mark, pump

APP = QApplication.instance() or QApplication([])
KEY, GONE = "a" * 32, "b" * 32
SAVE = f"server/ShooterGame/Saved/Sharever-{KEY}/TheIsland.ark"


@contextmanager
def no_lock(_root):
    yield


def fill(root):
    """A server folder as Connect leaves it: the server, a mod, a world with a save and restore points."""
    mark(root)
    files = {APPS[ASE_SERVER][1]: b"MZ server", f"steamapps/appmanifest_{ASE_SERVER}.acf": b"manifest",
             "ShooterGame/Content/Maps/TheIsland.umap": b"map" * 900, "ShooterGame/Content/Mods/1/mod.info": b"mod"}
    for name, data in {**{f"server/{name}": data for name, data in files.items()},
                       SAVE: b"a world" * 5000, f"server/ShooterGame/Saved/Sharever-{KEY}/1.arkprofile": b"me",
                       "server/ShooterGame/Saved/Config/WindowsServer/Game.ini": b"[a]",
                       f"worlds/{KEY}/snapshots/1/TheIsland.ark": b"older", "configs/active.json": b"{}",
                       "studio/applied.json": b"{}", "steamcmd/steamcmd.exe": b"MZ tool",
                       "steamcmd/steamapps/libraryfolders.vdf": b"old place"}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000 + len(data) * 100))
    note = root / "worlds" / GONE / "deleted.json"
    note.parent.mkdir(parents=True)
    note.write_text(json.dumps({"version": 1, "world": {"key": GONE, "install": str(root)}, "seq": 1}), encoding="utf-8")
    return root


class MoveCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.base / "state").mkdir()
        self.old, self.new = fill(self.base / "c"), self.base / "d" / "Sharever Connect Servers"
        self.new.parent.mkdir()
        self.before = contents(self.old)
        self.note = Note(self.base / "state" / "storage-move.json")
        self.root, self.cancel, self.said = self.old, threading.Event(), []
        self.enterContext(patch.object(storage_move, "install_lock", no_lock))
        self.in_use = self.enterContext(patch.object(storage_move, "_in_use", return_value=False))
        self.enterContext(patch.object(storage_move, "ROOM", 0))

    def switch(self, folder):
        self.root = folder

    def used(self, folder):
        return folder == self.root

    def move(self, **more):
        return move_storage(self.old, self.new, **{
            "switch": self.switch, "used": self.used, "note": self.note, "cancel": self.cancel,
            "report": self.said.append, **more})

    def untouched(self):
        """Nothing happened: the old folder as it was and in use, no copy, no note."""
        self.assertEqual((contents(self.old), self.root), (self.before, self.old))
        self.assertFalse(self.new.exists())
        self.assertIsNone(self.note.read())


class MoveTests(MoveCase):
    def test_everything_is_in_the_new_folder_and_the_old_one_is_gone(self):
        times = {name: (self.old / name).stat().st_mtime_ns for name in self.before}
        self.assertEqual(self.move(), "")
        found = contents(self.new)
        gone = {str(Path("steamcmd/steamapps/libraryfolders.vdf"))}
        self.assertEqual(found.keys(), self.before.keys() - gone)
        note = str(Path(f"worlds/{GONE}/deleted.json"))
        self.assertEqual({name: data for name, data in found.items() if name != note},
                         {name: data for name, data in self.before.items() if name not in {note, *gone}})
        self.assertEqual(json.loads(found[note])["world"]["install"], str(self.new))
        self.assertEqual((self.new / SAVE).stat().st_mtime_ns, times[str(Path(SAVE))], "a save keeps its time")
        self.assertEqual((self.root, self.old.exists(), self.note.read()), (self.new, False, None))
        self.assertEqual(self.said[-1].stage, storage_move.CLEAN)
        measured = [step for step in self.said if step.total]
        self.assertEqual(measured[-1].done, measured[-1].total)

    def test_connects_mark_comes_only_after_the_check_and_before_the_switch(self):
        def switch(folder):
            self.assertTrue(storage_move.managed_marker_matches(self.new))
            self.assertFalse((self.new / RECEIPT).exists(), "with power lost here the server files are checked again")
            self.assertFalse((self.new / MOVING).exists())
            self.assertEqual(contents(self.old), self.before, "nothing is gone before the switch")
            self.switch(folder)

        real = storage_move._sha

        def sha(path, cancel):
            self.assertFalse(storage_move.managed_marker_matches(self.new))
            return real(path, cancel)

        with patch.object(storage_move, "_sha", sha):
            self.move(switch=switch)

    def test_cancel_leaves_everything_as_it_was(self):
        def report(step):
            if step.done:
                self.cancel.set()

        with self.assertRaises(PrepareCancelled):
            self.move(report=report)
        self.untouched()

    def test_a_copy_that_differs_is_never_used(self):
        for part, words in (("_sha", "A save didn’t copy correctly"), ("_copy", "isn’t complete")):
            with self.subTest(part):
                real = getattr(storage_move, part)

                def wrong(source, *rest, real=real, part=part):
                    if part == "_sha":
                        return "0"
                    size = real(source, *rest)
                    if source.name == "TheIsland.umap":
                        rest[0].write_bytes(b"half")
                    return size

                with patch.object(storage_move, part, wrong), self.assertRaisesRegex(PrepareError, words):
                    self.move()
                self.untouched()

    def test_what_changes_during_the_copy_is_copied_again(self):
        real, late = storage_move._copy, []

        def copy(source, *rest):
            size = real(source, *rest)
            if source.name == "active.json" and not late:
                late.append(True)
                (self.old / SAVE).write_bytes(b"a newer world")
                (self.old / f"worlds/{KEY}/new.json").write_bytes(b"new")
                (self.old / "studio/applied.json").unlink()
            return size

        with patch.object(storage_move, "_copy", copy):
            self.move()
        self.assertEqual((self.new / SAVE).read_bytes(), b"a newer world")
        self.assertEqual((self.new / f"worlds/{KEY}/new.json").read_bytes(), b"new")
        self.assertFalse((self.new / "studio/applied.json").exists())

    def test_what_is_written_during_the_check_comes_along_too(self):
        real, late = storage_move._sha, []

        def sha(path, cancel):
            if not late:
                late.append(True)
                (self.old / "server/ShooterGame/Saved/late.ark").write_bytes(b"late")
            return real(path, cancel)

        with patch.object(storage_move, "_sha", sha):
            self.move()
        self.assertEqual((self.new / "server/ShooterGame/Saved/late.ark").read_bytes(), b"late")

    def test_a_save_made_after_the_copy_keeps_the_old_folder(self):
        def switch(folder):
            self.switch(folder)
            (self.old / SAVE).write_bytes(b"played on")

        self.assertIn("changed after it was copied", self.move(switch=switch))
        self.assertEqual(((self.old / SAVE).read_bytes(), self.note.read()), (b"played on", None))
        self.assertTrue((self.new / RECEIPT).is_file())

    def test_what_keeps_changing_is_not_moved(self):
        real, count = storage_move._sha, iter(range(10_000))

        def sha(path, cancel):
            (self.old / SAVE).write_bytes(b"x" * next(count))
            return real(path, cancel)

        with patch.object(storage_move, "_sha", sha), self.assertRaisesRegex(PrepareError, "kept changing"):
            self.move()
        self.assertEqual((self.root, self.new.exists(), self.note.read()), (self.old, False, None))

    def test_a_folder_directly_on_a_drive_goes_too(self):
        """The uninstaller's remove_tree refuses such a folder, and "D:/Sharever Connect Servers" is the usual one."""
        real = storage_move.remove_tree

        def remove_tree(path, roots):
            self.assertNotIn(path, (self.old, self.new))
            return real(path, roots)

        with patch.object(storage_move, "remove_tree", remove_tree):
            with self.assertRaises(OSError):
                self.move(switch=Mock(side_effect=OSError))
            self.untouched()
            self.assertEqual((self.move(), self.old.exists()), ("", False))

    def test_a_file_in_use_is_named_as_such(self):
        real = Path.open

        def refused(path, *mode, **more):
            if path.name == "Game.ini" and path.is_relative_to(self.old):
                raise PermissionError
            return real(path, *mode, **more)

        with patch.object(Path, "open", refused), self.assertRaisesRegex(PrepareError, "in use"):
            self.move()
        self.untouched()

    def test_an_empty_folder_comes_along(self):
        (self.old / "worlds" / "empty").mkdir()
        self.move()
        self.assertTrue((self.new / "worlds" / "empty").is_dir())

    def test_a_switch_that_fails_keeps_the_old_folder(self):
        with self.assertRaises(OSError):
            self.move(switch=Mock(side_effect=OSError))
        self.untouched()

    def test_no_room_a_running_world_a_shortcut_or_a_full_folder(self):
        with patch.object(storage_move.shutil, "disk_usage", return_value=SimpleNamespace(free=10)), \
                self.assertRaisesRegex(PrepareError, "is needed"):
            self.move()
        self.untouched()
        self.in_use.return_value = True
        with self.assertRaisesRegex(PrepareError, "Save and stop"):
            self.move()
        self.in_use.return_value = False
        self.untouched()
        for inside in (self.old / "new", self.base):
            with self.assertRaisesRegex(PrepareError, "isn’t inside"):
                move_storage(self.old, inside, switch=self.switch, used=self.used, note=self.note, cancel=self.cancel,
                             report=self.said.append)
        self.new.mkdir()
        (self.new / "mine.txt").write_text("mine")
        with self.assertRaisesRegex(PrepareError, "isn’t empty"):
            self.move()
        self.assertEqual((contents(self.new), contents(self.old)), ({"mine.txt": b"mine"}, self.before))

    @unittest.skipIf(os.name == "nt", "a symlink needs a right of its own on Windows")
    def test_a_shortcut_is_never_followed(self):
        (self.old / "worlds" / "link").symlink_to(self.base / "state", target_is_directory=True)
        with self.assertRaisesRegex(PrepareError, "shortcut"):
            self.move()
        self.assertFalse(self.new.exists())

    def test_a_half_copy_from_before_is_replaced(self):
        self.new.mkdir()
        (self.new / MOVING).write_text("{}")
        (self.new / "half").write_text("half")
        self.move()
        self.assertFalse((self.new / "half").exists())

    def test_an_old_copy_in_use_is_said_and_goes_next_time(self):
        with patch.object(storage_move, "remove_tree", return_value=[Path("x")]):
            self.assertIn("starts next time", self.move())
        self.assertEqual((self.root, self.note.read()), (self.new, Move(self.old, self.new, True)))
        self.assertTrue((self.new / RECEIPT).is_file())
        with self.assertRaisesRegex(PrepareError, "last move"), \
                patch.object(storage_move, "remove_tree", return_value=[Path("x")]):
            move_storage(self.new, self.base / "third", switch=self.switch, used=self.used, note=self.note,
                         cancel=self.cancel, report=self.said.append)
        self.assertEqual(clean_up(self.note, self.used), "")
        self.assertEqual((self.old.exists(), (self.new / SAVE).is_file()), (False, True))
        self.assertFalse((self.new / COPIED).exists())

    def test_the_new_folder_stays_when_the_old_one_is_picked_again(self):
        """A drill on Windows, 25 Dec: the old one was still in use, was picked again, and no world was listed in the new one."""
        self.note.write(self.old, self.new)
        with patch.object(storage_move, "remove_tree", return_value=[Path("x")]):
            self.move()
        self.root = self.old
        self.assertEqual(clean_up(self.note, self.used), "")
        self.assertEqual(((self.new / SAVE).read_bytes(), self.note.read()), (b"a world" * 5000, None))
        self.assertTrue((self.old / SAVE).is_file())

    def ended_in_the_switch(self, note_can_be_written):
        """The same drill: Connect ended before the note said "switched", the next start got only half of the old folder,
        and that was picked again."""
        real, switches = self.note.write, []

        def write(old, new, switched=False):
            if switched:
                switches.append(new)
                if len(switches) == 1 or not note_can_be_written:
                    raise OSError("the note can't be written")
            real(old, new, switched)

        with patch.object(self.note, "write", write), \
                patch.object(storage_move, "remove_tree", return_value=[Path("x")]) as removed:
            self.assertIn("starts next time", self.move())
        self.assertEqual((self.note.read().switched, removed.called), (note_can_be_written, note_can_be_written))
        self.root = self.old
        clean_up(self.note, self.used)

    def test_a_move_that_ended_in_the_switch_never_costs_the_new_folder(self):
        self.ended_in_the_switch(True)
        self.assertTrue((self.new / SAVE).is_file())

    def test_nothing_goes_before_the_note_is_written(self):
        self.ended_in_the_switch(False)
        self.assertEqual(contents(self.old), self.before)


class LeftOverTests(MoveCase):
    """This PC lost power: what the next start deletes, and what it never touches."""

    def left(self, *used):
        return left_over(self.note, lambda folder: folder in used)

    def test_only_the_folder_that_is_not_used(self):
        self.assertIsNone(self.left(self.old))
        self.note.write(self.old, self.new, switched=True)
        self.assertEqual([self.left(self.new), self.left()], [self.old, self.old])
        self.assertIsNone(self.left(self.old), "never the new one")
        self.assertIsNone(self.left(self.old, self.new))
        self.note.write(self.old, self.new)
        self.assertEqual(self.left(self.old), self.new)               # before the switch
        self.assertIsNone(self.left(self.old, self.new))              # in the middle of it: nothing
        self.assertEqual(self.left(self.new), self.old)               # after it, the note not written yet
        self.assertIsNone(self.left())                                # neither: a third folder is used
        self.new.mkdir()
        (self.new / MOVING).write_text("{}")
        for used in ((), (self.new,), (self.old, self.new)):
            self.assertEqual(self.left(*used), self.new, "a half copy is of no use to anyone")

    def test_a_folder_that_is_not_connects_stays(self):
        self.new.mkdir()
        (self.new / "mine.txt").write_text("mine")
        self.note.write(self.old, self.new)
        self.assertEqual(clean_up(self.note, self.used), "")
        self.assertTrue((self.new / "mine.txt").is_file())
        self.assertIsNone(self.note.read())

    def test_a_running_server_or_a_drive_that_is_away_waits(self):
        self.root = self.new
        self.note.write(self.old, self.new, switched=True)
        self.assertTrue(clean_up(self.note, self.used), "the new drive is away: its copy can't be seen")
        self.assertEqual(contents(self.old), self.before)
        mark(self.new)
        self.in_use.return_value = True
        self.assertIn("in use", clean_up(self.note, self.used))
        self.assertEqual(contents(self.old), self.before)
        self.assertIsNotNone(self.note.read())

    def test_without_the_list_of_what_was_copied_the_old_folder_stays(self):
        self.root = mark(self.new)
        self.note.write(self.old, self.new, switched=True)
        self.assertIn("left that folder as it is", clean_up(self.note, self.used))
        self.assertEqual((contents(self.old), self.note.read()), (self.before, None))

    def test_a_note_nobody_can_read_deletes_nothing(self):
        self.note.path.write_text("{", encoding="utf-8")
        self.assertEqual(clean_up(self.note, self.used), "")
        self.assertEqual(contents(self.old), self.before)


class DeleteTests(MoveCase):
    def test_worlds_saves_and_settings_stay_and_the_rest_goes(self):
        frees = storage_move.server_size(self.old)
        delete_server_files(self.old, self.said.append)
        kept = {name: data for name, data in self.before.items()
                if storage_move.kept(Path(name).as_posix()) or name == storage_move.MANAGED_MARKER}
        self.assertEqual(contents(self.old), kept)
        self.assertIn(str(Path(SAVE)), kept)
        self.assertEqual(frees, sum(len(data) for name, data in self.before.items()
                                    if name not in kept and name != RECEIPT))
        self.assertFalse(state.installed_here(self.old))

    def test_never_in_a_folder_that_is_not_connects_or_under_a_running_world(self):
        self.in_use.return_value = True
        with self.assertRaises(PrepareError):
            delete_server_files(self.old, self.said.append)
        (self.old / storage_move.MANAGED_MARKER).unlink()
        self.before.pop(storage_move.MANAGED_MARKER)
        self.in_use.return_value = False
        with self.assertRaisesRegex(PrepareError, "nothing was deleted"):
            delete_server_files(self.old, self.said.append)
        self.assertEqual(contents(self.old), self.before)


class EngineTests(unittest.TestCase):
    def test_only_the_worlds_of_that_folder_move_and_a_failed_write_changes_nothing(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        old, new, other = base / "old", base / "new", base / "other"
        world = World(KEY, "TheIsland", "Mine", str(old), has_verified_save=True)
        engine = ArkHosting.__new__(ArkHosting)
        engine.worlds = {KEY: world, GONE: replace(world, key=GONE, install=str(other))}
        engine.path, engine.run, engine.last, engine.storage_available = base / "worlds.json", None, "", True
        engine.ended_world, engine._expected = None, {str(old): 1}
        engine.relocate(old, new)
        self.assertEqual([w.install for w in engine.worlds.values()], [str(new), str(other)])
        self.assertEqual([w["install"] for w in json.loads(engine.path.read_text())["worlds"]], [str(new), str(other)])
        self.assertTrue(engine.worlds[KEY].has_verified_save)
        with patch.object(ArkHosting, "_write", side_effect=OSError), self.assertRaises(OSError):
            engine.relocate(new, old)
        self.assertEqual(engine.worlds[KEY].install, str(new))
        engine.run = object()
        with self.assertRaises(PrepareError):
            engine.relocate(new, old)


class WholeWayTests(MoveCase):
    """From the button to the end, with a step of hosting that runs at once."""

    def setUp(self):
        super().setUp()
        apply_theme(APP)
        paths = Paths(self.base / "connect")
        paths.create()
        self.jobs = preparation_panel.PreparationJobs(paths)
        self.addCleanup(self.jobs.close)
        self.jobs.inventory, self.jobs.refresh, self.jobs.root = Discovery((), (), ()), Mock(), self.old
        self.enterContext(patch.object(state, "windows_supported", return_value=True))
        self.model = state.PreparationModel(self.jobs)
        self.addCleanup(self.model.deleteLater)
        pump(lambda: False, 0.02)
        self.engine = ArkHosting.__new__(ArkHosting)
        self.engine.worlds = {KEY: World(KEY, "TheIsland", "Mine", str(self.old))}
        self.engine.path, self.engine.run, self.engine.last = paths.state / "ark-local-worlds.json", None, ""
        self.engine.storage_available, self.engine.ended_world, self.engine._expected = True, None, {}
        self.hosting = SimpleNamespace(engine=self.engine, active=lambda: False, busy=False,
                                       submit=lambda run, action=False: (run(), True)[1])
        self.asked = []

    def answers(self, *answers):
        left = list(answers)

        def run(dialog):
            self.asked.append(dialog.heading.text())
            answer = left.pop(0)
            if isinstance(answer, str):
                buttons = lambda: [b for b in dialog.findChildren(QPushButton)   # noqa: E731
                                   if b.text().startswith(answer) and b.isEnabled()]
                self.assertTrue(pump(buttons), answer)
                buttons()[0].click()
                return dialog.result()
            return dialog.DialogCode.Accepted if answer else dialog.DialogCode.Rejected

        self.enterContext(patch.object(state.Dialog, "exec", run))
        self.enterContext(patch.object(self.model, "drive_choices", return_value=[(self.new, 400 * GIB, True)]))

    def press(self):
        self.model.choose_storage(None, self.hosting)
        pump(lambda: not self.jobs.busy)

    def test_move(self):
        self.answers("Use ", "Move")
        self.press()
        self.assertEqual(self.asked[1][:19], "Move everything to ")
        self.assertEqual((self.model.failed, self.model.result, self.model.work), (False, "", "move"))
        self.assertEqual((self.jobs.root, self.engine.worlds[KEY].install), (self.new, str(self.new)))
        self.assertIn("Sharever Connect Servers", self.jobs.settings_path.read_text(encoding="utf-8"))
        self.assertEqual(((self.new / SAVE).read_bytes(), self.old.exists()), (b"a world" * 5000, False))

    def test_switch_without_moving_and_cancel(self):
        self.answers("Use ", False, "Use ", "Switch without moving")
        self.press()
        self.assertEqual(self.jobs.root, self.old)
        self.press()
        self.assertEqual((self.jobs.root, contents(self.old)), (self.new, self.before))
        self.assertEqual(self.engine.worlds[KEY].install, str(self.old), "the world stays where its save is")

    def test_settings_that_cannot_be_kept_take_the_move_back(self):
        self.answers("Use ", "Move")
        with patch.object(self.jobs, "save_paths", side_effect=OSError):
            self.press()
        self.assertTrue(self.model.failed)
        self.assertEqual((self.jobs.root, self.engine.worlds[KEY].install), (self.old, str(self.old)))
        self.assertEqual(contents(self.old), self.before)
        self.assertFalse(self.new.exists())

    def test_a_move_that_cannot_be_taken_back_keeps_both_folders(self):
        self.answers("Use ", "Move")
        real = self.engine.relocate

        def relocate(old, new):
            if new == self.old:
                raise OSError
            real(old, new)

        with patch.object(self.jobs, "save_paths", side_effect=OSError), patch.object(self.engine, "relocate", relocate):
            self.press()
        self.assertEqual(self.engine.worlds[KEY].install, str(self.new))
        self.assertEqual(((self.new / SAVE).read_bytes(), contents(self.old)), (b"a world" * 5000, self.before))

    def test_connects_own_folder_there_is_only_switched_to(self):
        mark(self.new)
        self.answers("Use ")
        self.press()
        self.assertEqual((self.jobs.root, len(self.asked)), (self.new, 1), "two folders are never put together")
        self.assertEqual(contents(self.old), self.before)

    def test_an_old_copy_that_is_still_being_deleted_is_not_picked(self):
        self.jobs.move_note.write(self.old, mark(self.new), switched=True)
        self.jobs.root = self.new
        self.engine.worlds = {KEY: World(KEY, "TheIsland", "Mine", str(self.new))}
        self.answers("Use ", True)
        with patch.object(self.model, "drive_choices", return_value=[(self.old, 400 * GIB, True)]):
            self.press()
        self.assertEqual((self.asked[1:], self.jobs.root), (["The old copy is still there"], self.new))

    def test_an_unfinished_download_can_go(self):
        half = self.base / "half"
        mark(half, receipt=False)
        (half / "server/steamapps/downloading" / ASE_SERVER).mkdir(parents=True)
        (half / "server/steamapps/downloading" / ASE_SERVER / "part").write_bytes(b"part")
        self.jobs.root = half
        self.engine.worlds.clear()
        self.answers("Use ", True)
        self.press()
        self.assertEqual(self.asked[1], "Delete the unfinished download?")
        self.assertEqual((self.jobs.root, list(contents(half))), (self.new, [storage_move.MANAGED_MARKER]))

    def test_delete_asks_and_never_while_a_world_runs(self):
        self.answers(True, True)
        self.hosting.active = lambda: True
        self.model.ask_delete(None, self.hosting)
        self.assertEqual((self.asked, contents(self.old)), (["Not right now"], self.before))
        self.hosting.active = lambda: False
        self.model.ask_delete(None, self.hosting)
        pump(lambda: not self.jobs.busy)
        self.assertEqual(self.asked[1], "Delete the ARK server files?")
        self.assertEqual(((self.old / SAVE).is_file(), self.model.installed, self.model.failed), (True, False, False))

    def test_a_start_deletes_what_a_lost_power_left(self):
        half = mark(self.new)
        self.jobs.move_note.write(self.old, half)
        self.engine.storage_available = False
        self.model.tidy(self.hosting)
        self.assertTrue(half.exists(), "the worlds' record can't be read: nothing is deleted")
        self.engine.storage_available = True
        self.model.tidy(self.hosting)
        self.assertEqual((half.exists(), contents(self.old)), (False, self.before))


class NoteTests(unittest.TestCase):
    """What Connect says while it runs, and when it is over."""

    def test_the_hosting_page_says_what_is_done(self):
        for doing, words in (("Downloading", "Downloading and checking"), ("Checking", "Checking the ARK server files."),
                             ("Moving", "Moving the server files to another drive."), ("Deleting", "saves stay")):
            jobs = SimpleNamespace(evidence=SimpleNamespace(message="", phase=None, process_running=False))
            view = state.HostingView(jobs, SimpleNamespace(busy=True, doing=lambda doing=doing: doing))
            self.assertIn(words, view.message())

    def test_in_the_window_too(self):
        """On Windows, 25 Dec: the window's own Hosting page still said "Downloading" while the files moved."""
        case = test_ui.ScreenTests("run")
        case.app = APP
        self.addCleanup(case.doCleanups)
        window = case.make(test_ui.IDLE)
        case.prep.busy, window.ctx.preparation.work = True, "move"
        self.assertEqual(window.ctx.view.message(), "Moving the server files to another drive.")

    def said(self, work, failed=False, result="", cancelled=False):
        cancel = threading.Event()
        if cancelled:
            cancel.set()
        notes = []
        notifier = SimpleNamespace(emit=notes.append, go=None)
        Notifier.stored_files(notifier, SimpleNamespace(
            work=work, failed=failed, result=result, jobs=SimpleNamespace(root=Path("/d/new"), cancel=cancel)))
        return [(note.title, note.body) for note in notes]

    def test_the_words(self):
        (title, detail), = self.said("move", result="The old copy goes later.")
        self.assertEqual(title, "Server files moved")
        self.assertTrue(detail.startswith(f"Everything is in {Path('/d/new')} now.") and detail.endswith("goes later."))
        self.assertEqual(self.said("delete"), [("Server files deleted", "Your worlds and their saves are still here.")])
        self.assertEqual(self.said("move", True, "Why."), [("The server files weren’t moved", "Why.")])
        self.assertEqual(self.said("move", True, "Cancelled.", cancelled=True), [], "their own Cancel is no news")


if __name__ == "__main__":
    unittest.main()
