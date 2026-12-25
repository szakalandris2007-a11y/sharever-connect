"""Two ways a world got stuck on one PC for good (found by the review of the final 0.5.6, 25 Dec).

1. "Remove from this PC" on the PC that is still the world's host, then Start on its card: sharever.app sends the
   start to this PC (web_worlds.start_plan "request"), and the engine refused it with "The world folder could not be
   verified", every time. The first try also listed the world again as "Not started yet", which took it off Recently
   deleted and made Bring back say "That world is already on this PC".
2. A world listed here before its first start (world.prepare or applyConfig reached this PC, the start didn't), that
   was then first played on another PC: its save could never come in here, with the same refusal.
"""

import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import ark_hosting, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.preparation_io import PrepareError

WORLD_ID = "313dd61d-1683-4022-a691-4919f2d121f2"
KEY = uuid.UUID(WORLD_ID).hex


class Protection:
    def protect(self, data):
        return data[::-1]

    def unprotect(self, data):
        return data[::-1]


class Reached(Exception):
    """Stands in for the rest of the start: every check of the world's files before it passed."""


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class Engine(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.enterContext(patch.object(ark_hosting, "uses_executable", lambda executable: False))
        self.enterContext(patch.object(ark_hosting, "server_build", lambda install: "1"))

    def pc(self, name):
        install = self.root / name / "hosting"
        (install / "server").mkdir(parents=True)
        (self.root / name / "state").mkdir()
        return install, ArkHosting(self.root / name / "state" / "ark-local-worlds.json", lambda evidence: None,
                                   protection=Protection())

    def hosted(self, install, host, epoch=3):
        world = World(KEY, "TheIsland", "Crew Island", str(install), has_verified_save=True, studio=True,
                      managed_epoch=epoch, session_name="Crew Island")
        own_world_directory(world, allow_create=True)
        (world.directory / "TheIsland.ark").write_bytes(b"map-1" * 1000)
        (world.directory / "12345.arkprofile").write_bytes(b"profile" * 100)
        host.worlds[KEY] = world
        host._write(run=None)
        return world

    def start(self, install, host, epoch=3):
        """start_studio up to the point where the world's files have passed every check."""
        request = SimpleNamespace(preparation=SimpleNamespace(map_id="TheIsland", scope=Scope(WORLD_ID, 1, epoch)))
        with (patch.object(ark_hosting, "Start", SimpleNamespace(parse=lambda scope, payload: request)),
              patch.object(ark_hosting, "windows_supported", lambda: True),
              patch.object(ark_hosting, "check_install", lambda *args, **kwargs: Path(install) / "server.exe"),
              patch("sharever_connect.travel.prove", side_effect=Reached)):
            host.start_studio(install, Scope(WORLD_ID, 1, epoch), {}, "Crew Island")


class RemovedFromTheHostPcTests(Engine):
    def setUp(self):
        super().setUp()
        self.install, self.host = self.pc("a")
        self.world = self.hosted(self.install, self.host)
        self.assertTrue(self.host.delete_world(KEY))           # Remove from this PC: the save is kept first
        self.assertFalse(self.world.directory.exists())

    def test_its_start_goes_on_from_the_kept_save(self):
        with self.assertRaises(Reached):
            self.start(self.install, self.host)
        world = self.host.worlds[KEY]
        self.assertTrue(world.has_verified_save)
        self.assertEqual((world.directory / "TheIsland.ark").read_bytes(), b"map-1" * 1000)
        self.assertEqual(self.host.deleted_worlds([str(self.install)]), [])

    def test_preparing_it_never_hides_it_from_recently_deleted(self):
        self.assertFalse(self.host.note_web_world(self.install, Scope(WORLD_ID, 1, 3), "TheIsland", "Crew Island"))
        self.assertNotIn(KEY, self.host.worlds)
        self.assertEqual([world.key for world, _, _ in self.host.deleted_worlds([str(self.install)])], [KEY])
        self.host.restore_deleted(str(self.install), KEY)       # Bring back still works
        self.assertTrue(self.host.worlds[KEY].has_verified_save)

    def test_a_pc_that_already_listed_it_again_gets_out_too(self):
        # What 316259b left behind after one refused start: an empty record over the kept save.
        self.host.worlds[KEY] = World(KEY, "TheIsland", "Crew Island", str(self.install), studio=True)
        self.host._write(run=None)
        with self.assertRaises(Reached):
            self.start(self.install, self.host)
        self.assertTrue(self.host.worlds[KEY].has_verified_save)
        self.assertTrue((self.host.worlds[KEY].directory / "TheIsland.ark").is_file())

    def test_whether_a_start_here_has_a_save_to_go_on_from(self):
        installs = [str(self.install)]
        self.assertTrue(self.host.keeps_save_of(WORLD_ID, installs), "removed, its save kept")
        self.host.purge_deleted(str(self.install), KEY)          # Delete forever
        self.assertFalse(self.host.keeps_save_of(WORLD_ID, installs))
        self.host.note_web_world(self.install, Scope(WORLD_ID, 1, 3), "TheIsland", "Crew Island")
        self.assertFalse(self.host.keeps_save_of(WORLD_ID, installs), "listed again, still nothing here")

    def test_a_world_that_isnt_this_one_is_still_refused(self):
        with self.assertRaises(PrepareError):
            self.start(self.install, self.host, epoch=9)        # another host epoch than the kept save's
        self.assertEqual(self.host.worlds[KEY].managed_epoch, 3)                 # its save is back all the same


class ListedBeforeItsFirstStartTests(Engine):
    def package(self):
        install, host = self.pc("a")
        world = self.hosted(install, host, epoch=1)
        world_saves.take(world, "pre-stop")
        out = self.root / "out"
        out.mkdir()
        return host.export_handover(KEY, out, world_id=WORLD_ID, host_epoch=1)

    def test_its_first_save_from_another_pc_comes_in(self):
        package = self.package()
        install, host = self.pc("b")
        self.assertTrue(host.note_web_world(install, Scope(WORLD_ID, 1, 1), "TheIsland", "Crew Island"))
        self.assertFalse(host.worlds[KEY].directory.exists())
        world = host.import_handover(install, package, latest=True)
        self.assertTrue(world.has_verified_save)
        self.assertEqual((world.directory / "TheIsland.ark").read_bytes(), b"map-1" * 1000)

    def test_unknown_files_in_its_folder_still_refuse_the_save(self):
        package = self.package()
        install, host = self.pc("b")
        host.note_web_world(install, Scope(WORLD_ID, 1, 1), "TheIsland", "Crew Island")
        folder = host.worlds[KEY].directory
        folder.mkdir(parents=True)
        (folder / "TheIsland.ark").write_bytes(b"someone else's")
        with self.assertRaises(PrepareError):
            host.import_handover(install, package, latest=True)
        self.assertEqual((folder / "TheIsland.ark").read_bytes(), b"someone else's")


if __name__ == "__main__":
    unittest.main()
