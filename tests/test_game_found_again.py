"""ARK's own folder is looked for again while it isn't where Connect last found it.

Connect stays open for days. ARK installed after Connect started, moved to another Steam library, or on a drive that
came later was never noticed: the Mods page said ARK isn't on this PC, or looked in the folder ARK had left, until
Connect was started again. An ARK found only through Settings' Locate… was found by Settings alone.
"""

import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import client_mods_qt, mod_copies
from sharever_connect.client_mods_qt import LOOK_AGAIN, ClientModsModel


class Engine:
    made = []

    def __init__(self, tools, game):
        self.game = game
        Engine.made.append(game)


class FoundAgainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clock, self.found, self.looks = [1000.0], [None], []
        Engine.made = []

        def find():
            self.looks.append(self.found[0])
            return self.found[0]

        self.model = ClientModsModel(SimpleNamespace(), self.root / "tools", find_game=find, engine=Engine,
                                     now=lambda: self.clock[0])
        self.addCleanup(self.model.close)

    def game(self, name):
        folder = self.root / name / "steamapps" / "common" / "ARK"
        (folder / "ShooterGame").mkdir(parents=True)
        return folder

    def test_ark_installed_while_connect_is_open_is_found(self):
        self.assertIsNone(self.model._engine())
        self.assertIsNone(self.model._engine())
        self.assertEqual(len(self.looks), 1, "not at every look: at most once in LOOK_AGAIN seconds")
        self.found[0] = self.game("lib")
        self.clock[0] += LOOK_AGAIN
        self.assertEqual(self.model._engine().game, self.found[0])

    def test_ark_moved_to_another_library_is_followed(self):
        first = self.found[0] = self.game("lib-c")
        engine = self.model._engine()
        self.clock[0] += 10 * LOOK_AGAIN
        self.assertIs(self.model._engine(), engine, "while ARK is where it was, nothing is looked for")
        self.assertEqual(len(self.looks), 1)
        second = self.found[0] = self.game("lib-d")
        (first / "ShooterGame").rmdir()
        self.clock[0] += LOOK_AGAIN
        self.assertEqual(self.model._engine().game, second)
        self.assertEqual(Engine.made, [first, second])

    def test_a_drive_that_went_away_keeps_the_engine_until_ark_is_found_elsewhere(self):
        first = self.found[0] = self.game("lib")
        engine = self.model._engine()
        (first / "ShooterGame").rmdir()   # looked for again, found where it was: the same engine goes on
        self.clock[0] += LOOK_AGAIN
        self.assertIs(self.model._engine(), engine)
        self.assertEqual(Engine.made, [first])

    def test_never_in_the_middle_of_a_download(self):
        self.assertIsNone(self.model._engine())
        self.found[0] = self.game("lib")
        self.clock[0] += LOOK_AGAIN
        self.model.job = object()
        self.assertIsNone(self.model._engine())
        self.model.job = None
        self.assertIsNotNone(self.model._engine())

    def test_an_ark_located_by_hand_counts(self):
        seen = []
        with patch("sharever_connect.game_discovery.discover",
                   side_effect=lambda **given: seen.append(given) or SimpleNamespace(installations=())):
            mod_copies.find_game((Path("D:/Portable/Steam"),))
        self.assertEqual(seen, [{"manual": (Path("D:/Portable/Steam"),)}])
        from sharever_connect import hosting_panel, window
        self.assertEqual(inspect.getsource(hosting_panel).count("discover()"), 0, "the Join check: the same folders")
        panel = SimpleNamespace(preparation=SimpleNamespace(manual=[Path("D:/Portable/Steam")]))
        self.assertEqual(hosting_panel.HostingJobs._located(panel), (Path("D:/Portable/Steam"),))
        self.assertEqual(hosting_panel.HostingJobs._located(SimpleNamespace(preparation=None)), ())
        self.assertIn("find_game(tuple(prep.jobs.manual))", inspect.getsource(window))


if __name__ == "__main__":
    unittest.main()
