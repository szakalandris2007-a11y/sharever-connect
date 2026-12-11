"""A save of a sharever.app world found on this PC after Connect was installed again (0.4.8: TEST2)."""

import json
import unittest
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect import found_saves

def make_slot(install, world_id, map_id="TheIsland", marker=True, save=b"world"):
    key = uuid.UUID(world_id).hex
    folder = Path(install) / "server/ShooterGame/Saved" / f"Sharever-{key}"
    folder.mkdir(parents=True)
    if marker:
        (folder / "sharever-world.json").write_text(json.dumps({"version": 1, "id": key, "map": map_id}),
                                                    encoding="utf-8")
    if save is not None:
        (folder / f"{map_id}.ark").write_bytes(save)
    (folder / "123.arkprofile").write_bytes(b"p")
    return key


class ScanTests(unittest.TestCase):
    def test_finds_marked_world_folders_with_a_save_only(self):
        with TemporaryDirectory() as install:
            found_id = str(uuid.uuid4())
            make_slot(install, found_id)
            known = make_slot(install, str(uuid.uuid4()))
            make_slot(install, str(uuid.uuid4()), marker=False)       # not Connect's: never offered
            make_slot(install, str(uuid.uuid4()), save=None)         # no map save
            (Path(install) / "server/ShooterGame/Saved/SavedArks").mkdir()
            found = found_saves.scan(install, known=(known,))
            self.assertEqual(list(found), [found_id])
            self.assertEqual(found[found_id]["map"], "TheIsland")
            self.assertGreater(found[found_id]["size"], len(b"world"))
            self.assertIn("MB", found_saves.describe(found[found_id]))

    def test_a_marker_for_another_world_is_not_trusted(self):
        with TemporaryDirectory() as install:
            world_id = str(uuid.uuid4())
            key = make_slot(install, world_id)
            marker = Path(install) / "server/ShooterGame/Saved" / f"Sharever-{key}" / "sharever-world.json"
            marker.write_text(json.dumps({"version": 1, "id": uuid.uuid4().hex, "map": "TheIsland"}), encoding="utf-8")
            self.assertEqual(found_saves.scan(install), {})

    def test_no_server_files_finds_nothing(self):
        self.assertEqual(found_saves.scan(None), {})
        self.assertEqual(found_saves.scan("Z:/nowhere"), {})


if __name__ == "__main__":
    unittest.main()
