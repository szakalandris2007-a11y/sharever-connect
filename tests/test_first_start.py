"""The first start of a web world that was listed before it ever ran ("Not started yet")."""

import json
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from sharever_connect import ark_hosting
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_studio_config import Scope
from sharever_connect.preparation_io import PrepareError

WEB = "313dd61d-1683-4022-a691-4919f2d121f2"


class Reached(Exception):
    """Stands in for taking ports: the folder checks before it all passed."""


class FirstStartTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = ArkHosting(self.root / "host.json", lambda _: None)
        self.enterContext(patch.object(ark_hosting, "take_ports", side_effect=Reached))
        self.enterContext(patch.object(ark_hosting, "check_disk"))

    def listed(self):
        self.assertTrue(self.host.note_web_world(self.root, Scope(WEB, 3, 1), "TheIsland", "New World"))
        return self.host.worlds[uuid.UUID(WEB).hex]

    def launch(self, world):
        with self.assertRaises(Reached):
            self.host._launch(world, self.root / "server.exe")

    def test_a_listed_web_world_gets_its_folder_on_the_first_start(self):
        world = replace(self.listed(), managed_epoch=1)       # as start_studio passes it
        self.assertFalse(world.directory.exists())
        self.launch(world)
        marker = json.loads((world.directory / "sharever-world.json").read_text(encoding="utf-8"))
        self.assertEqual(marker, {"version": 1, "id": world.key, "map": "TheIsland"})
        self.launch(world)                                    # and starts again the same way

    def test_unknown_files_in_its_folder_still_stop_the_start(self):
        world = replace(self.listed(), managed_epoch=1)
        world.directory.mkdir(parents=True)
        (world.directory / "TheIsland.ark").write_bytes(b"someone else's")
        with self.assertRaises(PrepareError):
            self.host._launch(world, self.root / "server.exe")
        self.assertFalse((world.directory / "sharever-world.json").exists())

    def test_a_world_with_a_verified_save_never_gets_a_new_folder(self):
        world = replace(self.listed(), has_verified_save=True)
        self.host.worlds[world.key] = world
        with self.assertRaises(PrepareError):
            self.host._launch(replace(world, managed_epoch=1), self.root / "server.exe")
        self.assertFalse(world.directory.exists())


if __name__ == "__main__":
    unittest.main()
