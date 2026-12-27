"""0.5.8: "…so it didn’t start the world" is said only when a world was being started.

own_world_directory refuses a world folder without the world's own marker. Its one sentence ended with "so it didn’t
start the world", and Send save, Remove from this PC, the Saves list and a save coming in showed it too, with nothing
being started. The sentence is plain now; the two starts add their ending themselves.
"""

import inspect
import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from sharever_connect import world_saves
from sharever_connect.ark_hosting import ArkHosting, says_not_started
from sharever_connect.ark_worlds import FOLDER_UNCHECKED, NOT_STARTED, World, own_world_directory, save_stamp
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from tests.test_follow_folder import Protection

WORLD_ID = "313dd61d-1683-4022-a691-4919f2d121f2"


class Sentences(unittest.TestCase):
    def test_the_plain_one_is_the_start_of_the_other(self):
        self.assertEqual(FOLDER_UNCHECKED, "Connect couldn’t check the world’s folder.")
        self.assertEqual(NOT_STARTED, FOLDER_UNCHECKED[:-1] + ", so it didn’t start the world.")

    def test_only_a_start_adds_its_ending(self):
        def refuse(error):
            raise error

        with self.assertRaises(PrepareError) as caught:
            says_not_started(refuse)(PrepareError(FOLDER_UNCHECKED))
        self.assertEqual(str(caught.exception), NOT_STARTED)
        self.assertEqual(str(caught.exception.__cause__), FOLDER_UNCHECKED, "the log keeps where it came from")
        for other in (PrepareError("Your world’s last save is missing. Restore it before starting."),
                      PrepareCancelled(FOLDER_UNCHECKED), OSError(5, "Access is denied")):
            with self.assertRaises(type(other)) as caught:
                says_not_started(refuse)(other)
            self.assertIs(caught.exception, other, "every other error leaves as it came")
        self.assertEqual(says_not_started(lambda *a, **k: (a, k))(1, b=2), ((1,), {"b": 2}))

    def test_both_starts_and_nothing_else_say_it(self):
        wrapped = sorted(name for name, member in vars(ArkHosting).items()
                         if inspect.isfunction(member) and hasattr(member, "__wrapped__"))
        self.assertEqual(wrapped, ["start", "start_studio"])
        source = Path(__file__).resolve().parents[1] / "sharever_connect"
        said = [path.name for path in sorted(source.rglob("*.py"))
                if "so it didn’t start the world" in path.read_text(encoding="utf-8")]
        self.assertEqual(said, ["ark_worlds.py"], "the words live in one place")


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class AFolderThatIsntTheWorlds(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        for target, answer in (("uses_executable", False), ("server_build", "1")):
            patcher = patch(f"sharever_connect.ark_hosting.{target}", lambda _, answer=answer: answer)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.install, self.state = self.root / "Servers", self.root / "state"
        (self.install / "server").mkdir(parents=True)
        self.state.mkdir()
        self.said = []
        self.engine = ArkHosting(self.state / "worlds.json", self.said.append, protection=Protection())
        self.key = uuid.UUID(WORLD_ID).hex
        self.world = World(self.key, "Ragnarok", "Ours", str(self.install), has_verified_save=True, studio=False,
                           session_name="Ours")
        own_world_directory(self.world, allow_create=True)
        (self.world.directory / "Ragnarok.ark").write_bytes(b"map-1" * 1000)
        self.engine.worlds[self.key] = self.world
        world_saves.take(self.world, "pre-stop")
        self.engine._write(run=None)
        (self.world.directory / "sharever-world.json").unlink()   # the folder is no longer marked as this world's

    def words(self, action, *args, **kwargs):
        with self.assertRaises(PrepareError) as caught:
            action(*args, **kwargs)
        return str(caught.exception)

    def test_what_isnt_a_start_says_only_what_happened(self):
        self.assertEqual(self.words(own_world_directory, self.world, allow_create=False), FOLDER_UNCHECKED)
        self.assertEqual(self.words(save_stamp, self.world), FOLDER_UNCHECKED)
        self.assertEqual(self.words(world_saves.live_files, self.world), FOLDER_UNCHECKED)
        self.assertEqual(self.words(self.engine.export_handover, self.key, self.root / "out", world_id=WORLD_ID,
                                    host_epoch=1), FOLDER_UNCHECKED, "Send save to…")
        self.assertEqual(self.words(self.engine.restore_snapshot, self.key, 1), FOLDER_UNCHECKED, "Go back to a save")
        self.assertEqual(self.words(self.engine.delete_world, self.key), FOLDER_UNCHECKED, "Remove from this PC")
        self.assertIn(self.key, self.engine.worlds, "and it stays listed")

    def test_a_start_says_that_it_didnt_start(self):
        executable = self.install / "server" / "ShooterGameServer.exe"
        with patch("sharever_connect.ark_hosting.windows_supported", lambda: True), \
                patch("sharever_connect.ark_hosting.check_install", lambda *a, **k: executable):
            self.assertEqual(self.words(self.engine.start, str(self.install), self.key), NOT_STARTED)
        self.assertIsNone(self.engine.run)


if __name__ == "__main__":
    unittest.main()
