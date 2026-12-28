"""0.5.8: Recently deleted also lists the worlds kept in a server folder used before.

Recently deleted looked in the worlds' own folders and in the server folder in use. After "Switch" (Settings, Server
storage, with nothing moved) and no world left in the old folder, the worlds deleted there were not listed any more,
though every backup was still there. Settings' file now remembers the last few server folders, and the list looks in
them too. Only names are kept: nothing in those folders is moved, written or deleted.
"""

import json
import os
import shutil
import tempfile
import unittest
import uuid
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import preparation_panel, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import RECORD_LIMIT, World, own_world_directory, read_record, write_record
from sharever_connect.hosting_panel import HostingJobs
from sharever_connect.local import Paths
from sharever_connect.preparation_io import PrepareError
from sharever_connect.preparation_panel import EARLIER_KEPT, FILE_LIMIT, PreparationJobs, remembered
from tests.test_follow_folder import Protection

REMOVED = "413dd61d-1683-4022-a691-4919f2d121f3"


class Remembered(unittest.TestCase):
    def test_the_folder_before_goes_first(self):
        a, b, c = Path("/a"), Path("/b"), Path("/c")
        self.assertEqual(remembered([], a, b), [a])
        self.assertEqual(remembered([a], b, c), [b, a])
        self.assertEqual(remembered([b, a], c, c), [b, a], "nothing changed: nothing to remember")
        self.assertEqual(remembered([b, a], c, a), [c, b], "the one in use is never an earlier one")
        self.assertEqual(remembered([a, a, b], None, c), [a, b])
        many = [Path(f"/{index}") for index in range(20)]
        self.assertEqual(remembered(many, a, b), [a, *many[:EARLIER_KEPT - 1]])


class SettingsFile(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.paths = Paths(self.root / "connect")
        self.paths.create()
        self.file = self.paths.state / "game-folders.json"
        self.first, self.second = (self.root / "c" / "Servers").absolute(), (self.root / "d" / "Servers").absolute()

    def jobs(self):
        jobs = PreparationJobs(self.paths)
        self.addCleanup(jobs.close)
        return jobs

    def stored(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def test_a_file_of_0_5_7_keeps_working(self):
        self.file.write_text(json.dumps({"version": 2, "manual": [str(self.root)], "hosting": str(self.first),
                                         "allowSteamFamilySharing": False}), encoding="utf-8")
        jobs = self.jobs()
        self.assertEqual((jobs.root, jobs.manual, jobs.allow_steam_family_sharing, jobs.earlier),
                         (self.first, [self.root], False, []))
        self.assertEqual(jobs.deleted_roots(), [self.first, self.paths.root / "hosting"],
                         "the folder Connect starts with is looked at as well: most worlds began there")
        jobs.allow_steam_family_sharing = True
        jobs.save_paths()
        self.assertEqual(self.stored()["earlier"], [], "another setting changed: no folder to remember")

    def test_each_change_of_the_server_folder_is_remembered_whoever_made_it(self):
        jobs = self.jobs()
        default = jobs.default_root
        jobs.root = self.first   # the download question, Settings' Change, a move: all end in save_paths
        jobs.save_paths()
        self.assertEqual(self.stored()["earlier"], [str(default)])
        jobs.root = self.second
        jobs.save_paths()
        jobs.save_paths()
        again = self.jobs()
        self.assertEqual((again.root, again.earlier), (self.second, [self.first, default]))
        again.root = self.first   # back to the one before
        again.save_paths()
        self.assertEqual(self.jobs().earlier, [self.second, default])
        self.assertEqual(self.jobs().deleted_roots(), [self.first, self.second, default, default])

    def test_a_write_that_fails_forgets_nothing(self):
        jobs = self.jobs()
        default = jobs.default_root
        jobs.root = self.first
        with patch.object(preparation_panel, "NamedTemporaryFile", side_effect=OSError(13, "denied")):
            with self.assertRaises(OSError):
                jobs.save_paths()
        self.assertEqual(jobs.earlier, [default], "it works until Connect closes, as the folder itself does")
        jobs.root = self.second
        jobs.save_paths()
        self.assertEqual(self.jobs().earlier, [default], "the folder that was never written isn't one that was used")

    def test_a_move_that_is_taken_back_leaves_no_trace(self):
        jobs = self.jobs()
        jobs.root = self.first
        jobs.save_paths()
        old = jobs.root
        jobs.root = self.second   # views/state.move_storage's switch, whose write fails
        with patch.object(preparation_panel, "NamedTemporaryFile", side_effect=OSError(28, "full")):
            with self.assertRaises(OSError):
                jobs.save_paths()
        jobs.root = old
        jobs.save_paths()
        self.assertEqual(self.jobs().earlier, [jobs.default_root])

    def test_only_folders_are_read_back_and_never_too_many(self):
        self.file.write_text(json.dumps({
            "version": 2, "hosting": str(self.first),
            "earlier": [str(self.second), 7, "relative/folder", str(self.first), None,
                        *[str(self.root / str(index)) for index in range(30)]]}), encoding="utf-8")
        earlier = self.jobs().earlier
        self.assertEqual(earlier[0], self.second)
        self.assertLessEqual(len(earlier), EARLIER_KEPT)
        self.assertNotIn(self.first, earlier, "the folder in use")
        self.assertTrue(all(folder.is_absolute() for folder in earlier))
        self.file.write_text(json.dumps({"version": 2, "hosting": str(self.first), "earlier": "C:\\Servers"}),
                             encoding="utf-8")
        self.assertEqual((self.jobs().root, self.jobs().earlier), (self.first, []))

    def test_long_names_never_make_the_file_too_long_to_read_back(self):
        jobs = self.jobs()
        jobs.earlier = [self.root / (chr(0x4E00 + index) * 900) for index in range(EARLIER_KEPT)]
        jobs.root = self.first
        jobs.save_paths()
        self.assertLessEqual(self.file.stat().st_size, FILE_LIMIT)
        again = self.jobs()
        self.assertEqual(again.root, self.first, "the file is still read")
        self.assertTrue(0 < len(again.earlier) < EARLIER_KEPT + 1)
        self.assertEqual(again.earlier[0], jobs.default_root, "the newest names stay")


class HostingRecord(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve() / "worlds.json"

    def test_every_world_with_the_longest_names_can_be_read_back(self):
        """What couldn't be read back stopped hosting on this PC for good."""
        worlds = [asdict(World(f"{index:032x}", "Ragnarok", "\u4e16" * 64, "D:\\" + "\u754c" * 250, studio=True,
                               managed_epoch=2, session_name="\u4e16" * 64)) for index in range(64)]
        write_record(self.path, {"version": 1, "worlds": worlds, "run": None, "last": ""})
        self.assertGreater(self.path.stat().st_size, 64 * 1024, "over the limit of 0.5.8")
        self.assertEqual(read_record(self.path)["worlds"], worlds)

    def test_what_is_too_long_to_read_back_never_takes_the_place_of_a_good_one(self):
        write_record(self.path, {"version": 1})
        with self.assertRaises(ValueError):
            write_record(self.path, {"last": "x" * RECORD_LIMIT})
        self.assertEqual(read_record(self.path), {"version": 1})
        self.assertEqual([item.name for item in self.path.parent.iterdir()], ["worlds.json"])


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class RecentlyDeleted(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        for target, answer in (("uses_executable", False), ("server_build", "1")):
            patcher = patch(f"sharever_connect.ark_hosting.{target}", lambda _, answer=answer: answer)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.paths = Paths(self.root / "connect")
        self.paths.create()
        self.old, self.new = (self.root / "c" / "Servers").absolute(), (self.root / "d" / "Servers").absolute()
        (self.old / "server").mkdir(parents=True)
        self.new.mkdir(parents=True)
        self.jobs = PreparationJobs(self.paths)
        self.addCleanup(self.jobs.close)
        self.jobs.root = self.old
        self.jobs.save_paths()
        self.engine = ArkHosting(self.paths.state / "worlds.json", lambda evidence: None, protection=Protection())
        self.key = uuid.UUID(REMOVED).hex
        world = World(self.key, "Ragnarok", "Removed", str(self.old), has_verified_save=True, studio=True,
                      managed_epoch=2, session_name="Removed")
        own_world_directory(world, allow_create=True)
        (world.directory / "Ragnarok.ark").write_bytes(b"map-1" * 1000)
        self.engine.worlds[world.key] = world
        world_saves.take(world, "pre-stop")
        self.engine._write(run=None)
        self.engine.delete_world(self.key)   # Remove from this PC: its save waits in the old folder

    def hosting(self):
        """HostingJobs' own reading of the list, over the real engine and Settings' real folders."""
        stand_in = SimpleNamespace(engine=self.engine, preparation=self.jobs, worlds=[], web_worlds=[])
        stand_in._installs = lambda: HostingJobs._installs(stand_in)
        stand_in._deleted_roots = lambda: HostingJobs._deleted_roots(stand_in)
        return stand_in

    def listed(self):
        return [(world.title, Path(world.install)) for world, _at, _seq in HostingJobs.deleted_worlds(self.hosting())]

    def switch(self):
        """Settings, Server storage, Change, "Switch": the folder is another one, nothing moves."""
        self.jobs.root = self.new
        self.jobs.save_paths()

    def files(self):
        return sorted((str(path.relative_to(self.old)), path.stat().st_size if path.is_file() else -1)
                      for path in self.old.rglob("*") if path.name != ".prepare.lock")

    def test_a_world_deleted_in_the_folder_before_is_still_listed(self):
        self.assertEqual(self.listed(), [("Removed", self.old)])
        before = self.files()
        self.switch()
        self.assertEqual(self.engine.deleted_worlds(HostingJobs._installs(self.hosting())), [],
                         "0.5.7: not listed, with every backup still on the drive")
        self.assertEqual(self.listed(), [("Removed", self.old)])
        self.assertEqual(self.files(), before, "looked at, nothing written")
        self.assertFalse((self.new / "worlds").exists(), "and nothing made in the new folder")

    def test_it_is_still_listed_after_connect_restarts(self):
        self.switch()
        self.jobs = PreparationJobs(self.paths)
        self.addCleanup(self.jobs.close)
        self.assertEqual(self.listed(), [("Removed", self.old)])

    def test_bring_back_puts_it_where_its_backups_are(self):
        self.switch()
        world, _at, _seq = HostingJobs.deleted_worlds(self.hosting())[0]
        self.engine.restore_deleted(world.install, world.key)
        back = self.engine.worlds[self.key]
        self.assertEqual((Path(back.install), back.has_verified_save), (self.old, True))
        self.assertEqual((back.directory / "Ragnarok.ark").read_bytes(), b"map-1" * 1000)
        self.assertEqual(self.listed(), [])

    def test_listed_again_in_the_new_folder_it_still_comes_back(self):
        """A start request listed the world again before its first start there: that empty record hid the kept save,
        and Bring back said that the world was already on this PC."""
        self.switch()
        self.assertTrue(self.engine.note_web_world(self.new, Scope(REMOVED, 1, 2), "Ragnarok", "Removed"))
        self.assertEqual(self.engine.worlds[self.key].install, str(self.new))
        self.assertEqual(self.listed(), [("Removed", self.old)])
        self.assertFalse(HostingJobs.keeps_save_of(self.hosting(), REMOVED), "and still no save to start from there")
        self.engine.restore_deleted(str(self.old), self.key)
        back = self.engine.worlds[self.key]
        self.assertEqual((Path(back.install), back.has_verified_save), (self.old, True))
        self.assertEqual((back.directory / "Ragnarok.ark").read_bytes(), b"map-1" * 1000)
        self.assertEqual(self.listed(), [])
        with self.assertRaises(PrepareError):
            self.engine.restore_deleted(str(self.old), self.key)   # now it is on this PC

    def test_a_bring_back_that_cant_be_written_leaves_the_list_as_it_was(self):
        self.switch()
        self.engine.note_web_world(self.new, Scope(REMOVED, 1, 2), "Ragnarok", "Removed")
        before = dict(self.engine.worlds)
        with patch.object(self.engine, "_write", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.engine.restore_deleted(str(self.old), self.key)
        self.assertEqual(self.engine.worlds, before)
        self.assertEqual(self.listed(), [("Removed", self.old)])

    def test_a_start_doesnt_count_a_save_in_another_folder_as_its_own(self):
        """keeps_save_of answers for a start, and a start brings a kept save back only from its own server folder: a
        yes for a save elsewhere would let the world begin empty."""
        self.switch()
        self.assertFalse(HostingJobs.keeps_save_of(self.hosting(), REMOVED))
        self.jobs.root = self.old
        self.assertTrue(HostingJobs.keeps_save_of(self.hosting(), REMOVED))

    def test_a_folder_that_is_gone_or_on_a_drive_that_is_away_is_passed_over(self):
        self.switch()
        self.jobs.earlier = [self.root / "no-such" / "Servers", Path("Q:/Servers").absolute(), *self.jobs.earlier]
        self.assertEqual(self.listed(), [("Removed", self.old)])
        shutil.rmtree(self.old)
        self.assertEqual(self.listed(), [])

    def test_a_stand_in_without_the_names_works_as_before(self):
        stand_in = self.hosting()
        stand_in.preparation = SimpleNamespace(root=self.old)
        self.assertEqual([world.title for world, _at, _seq in HostingJobs.deleted_worlds(stand_in)], ["Removed"])


if __name__ == "__main__":
    unittest.main()
