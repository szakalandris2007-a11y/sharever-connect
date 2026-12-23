"""Mods that moved on since a save was made (handover, 20 Dec): named on the start card, never blocking Start.
Steam's download tool can't fetch an older Workshop version, so the next host is told, not stopped."""

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import travel

WORLD = "6f1c3f8e-0000-4000-8000-000000000001"


class ChangedModsTests(unittest.TestCase):
    def setUp(self):
        self.install = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.install, True)
        package = SimpleNamespace(world_id=WORLD, server_build="100", host_epoch=3, seq=7, sha256="a" * 64,
                                  files=(("TheIsland.ark", 10, "b" * 64, 0),),
                                  mods=((731604991, "111"), (889745138, "222"), (1404697612, "333")))
        travel.arrived(self.install, package, local_build="100")

    def test_the_mods_whose_version_moved_on_are_named(self):
        now = [{"id": 731604991, "version": "111"}, {"id": 889745138, "version": "999"},
               {"id": 1404697612, "version": "444"}]
        changed = travel.changed_mods(self.install, WORLD, now)
        self.assertEqual(changed, [889745138, 1404697612])
        self.assertEqual(travel.changed_words(changed),
                         "2 mods updated on the Workshop since the last session: 889745138, 1404697612")

    def test_nothing_changed_says_nothing(self):
        same = [{"id": 731604991, "version": "111"}]
        self.assertEqual(travel.changed_mods(self.install, WORLD, same), [])
        self.assertEqual(travel.changed_words([]), "")
        self.assertIn("and 2 more", travel.changed_words(list(range(1, 9))))
        self.assertTrue(travel.changed_words([5]).startswith("1 mod updated"))


if __name__ == "__main__":
    unittest.main()
