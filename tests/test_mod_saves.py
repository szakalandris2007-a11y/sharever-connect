"""Awesome SpyGlass! keeps its settings in ShooterGame/Saved/SaveGames/AwesomeSpyGlassServerSettingsV2.sav, shared
by every world on the install (20 Dec descriptor). It is world state: kept with the world, put back before it
starts, never deleted silently, and sent to the next host with the save (handover: nothing may be lost)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from sharever_connect import mod_saves, world_handoff, world_saves
from sharever_connect.ark_worlds import World
from tests.test_handover import KEY, WORLD_ID, write_saves

NAME = "AwesomeSpyGlassServerSettingsV2.sav"
OTHER_KEY = "1" * 32


class ModSaveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.a, self.b = self.root / "pc-a", self.root / "pc-b"
        self.world_a = World(KEY, "TheIsland", "Crew Island", str(self.a), studio=True)
        self.world_b = World(KEY, "TheIsland", "Crew Island", str(self.b), studio=True)
        write_saves(self.world_a)
        write_saves(self.world_b, b"older")

    def live(self, install):
        return mod_saves.live_folder(install) / NAME

    def test_the_descriptor_names_the_spyglass_save(self):
        self.assertEqual(mod_saves.names(), {NAME})

    def test_it_travels_a_to_b_with_the_save_and_goes_live_at_the_start(self):
        self.live(self.a).parent.mkdir(parents=True)
        self.live(self.a).write_bytes(b"outline off, set in the game")
        self.assertEqual(mod_saves.keep(self.world_a), [NAME])
        snapshot, _ = world_saves.take(self.world_a, "pre-stop")
        package = world_handoff.export_package(self.world_a, snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4)
        package = world_handoff.read_package(package.path, sha256=package.sha256, size=package.size)
        self.assertEqual(package.mod_saves, ((NAME, b"outline off, set in the game"),))
        world_handoff.install_package(self.world_b, package, latest=True)
        self.assertFalse(self.live(self.b).exists(), "nothing live until B starts the world")
        mod_saves.put_back(self.world_b)
        self.assertEqual(self.live(self.b).read_bytes(), b"outline off, set in the game")

    def test_another_worlds_file_is_moved_aside_never_deleted(self):
        other = World(OTHER_KEY, "TheIsland", "Other", str(self.a), studio=True)
        self.live(self.a).parent.mkdir(parents=True)
        self.live(self.a).write_bytes(b"other world")
        (Path(other.directory)).mkdir(parents=True, exist_ok=True)
        mod_saves.keep(other)
        mod_saves.put_back(self.world_a, now=lambda: 1000)   # this world has no SpyGlass save of its own
        self.assertFalse(self.live(self.a).exists(), "the mod builds this world's from its INI")
        aside = list((self.a / "studio" / "mod-saves-replaced").iterdir())
        self.assertEqual([path.read_bytes() for path in aside], [b"other world"])
        mod_saves.put_back(other)
        self.assertEqual(self.live(self.a).read_bytes(), b"other world", "and it comes back for its own world")

    def test_an_unclaimed_file_stays_it_may_be_this_worlds_from_before(self):
        self.live(self.a).parent.mkdir(parents=True)
        self.live(self.a).write_bytes(b"from before Connect kept it")
        mod_saves.put_back(self.world_a)
        self.assertEqual(self.live(self.a).read_bytes(), b"from before Connect kept it")

    def test_a_damaged_list_is_ignored_and_old_packages_have_none(self):
        self.assertIsNone(mod_saves.clean([{"name": "../x.sav", "sha256": "0" * 64, "data": "eA=="}]))
        self.assertIsNone(mod_saves.clean([{"name": NAME, "sha256": "0" * 64, "data": "eA=="}]))
        snapshot, _ = world_saves.take(self.world_a, "pre-stop")
        package = world_handoff.export_package(self.world_a, snapshot, self.root / "old", world_id=WORLD_ID,
                                               host_epoch=4)
        self.assertIsNone(package.mod_saves)


if __name__ == "__main__":
    unittest.main()
