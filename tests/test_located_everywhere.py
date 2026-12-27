"""0.5.8: an ARK pointed at with Locate… in Settings counts for the map check and for the mods in Steam too.

0.5.8 already uses those folders for the join check and the Mods page. Two looks for ARK were left without them: the
map check before Join and Start (map_access.find_client), which said "can't check" for the very ARK Settings showed,
and the copies of mods in the player's own Steam (mod_copies), which were downloaded again instead of copied.

tests/__init__ replaces both looks for every test, so no test reads this PC's real Steam. These tests load the two
modules as Connect runs them, under another name, and give them a made-up Steam.
"""

import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sharever_connect import game_discovery
from sharever_connect.game_discovery import ASE_CLIENT, Discovery, Installation, located, set_located

SOURCE = Path(__file__).resolve().parents[1] / "sharever_connect"


def as_shipped(case, name):
    """``sharever_connect.<name>`` read from its file again: the functions tests/__init__ put stand-ins over."""
    spec = importlib.util.spec_from_file_location(f"sharever_connect._{name}_as_shipped", SOURCE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    case.addCleanup(sys.modules.pop, spec.name, None)
    spec.loader.exec_module(module)
    return module


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(set_located, game_discovery._located)
        self.library = self.root / "OtherDrive" / "Games"
        self.ark = self.library / "steamapps" / "common" / "ARK"
        self.ark.mkdir(parents=True)
        self.asked = []

        def discover(*, manual=(), managed=None, steam_roots=None, drives=None):
            """A PC whose Steam doesn't know this ARK: only the folder pointed at leads to it."""
            self.asked.append(tuple(manual))
            found = self.library in manual
            client = Installation("ARK: Survival Evolved", self.ark, self.ark / "ShooterGame.exe", "client",
                                  ASE_CLIENT, branch="public")
            return Discovery((), (self.library,) if found else (), (client,) if found else ())

        patcher = patch.object(game_discovery, "discover", discover)
        patcher.start()
        self.addCleanup(patcher.stop)


class TheFolders(Case):
    def test_none_until_the_window_says_where_they_are(self):
        set_located(None)
        self.assertEqual(located(), ())

    def test_they_are_read_each_time(self):
        chosen = []
        set_located(lambda: chosen)
        self.assertEqual(located(), ())
        chosen.append(str(self.library))
        self.assertEqual(located(), (self.library,), "Locate… pressed while Connect runs counts at once")

    def test_a_look_for_ark_is_never_stopped_by_them(self):
        for provider in (lambda: None, lambda: 1 / 0, lambda: 7, "not a function"):
            set_located(provider)
            self.assertEqual(located(), ())

    def test_the_window_gives_them_from_settings(self):
        source = (SOURCE / "window.py").read_text(encoding="utf-8")
        self.assertEqual(source.count('set_located(lambda: getattr(preparation, "manual", None))'), 1)


class TheMapCheck(Case):
    def setUp(self):
        super().setUp()
        self.map_access = as_shipped(self, "map_access")
        patcher = patch.object(game_discovery, "read_manifest",
                               lambda library, app: {"stateflags": "4", "library": str(library), "app": app})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_ark_only_settings_knows_is_found(self):
        set_located(None)
        self.assertEqual(self.map_access.find_client(), (None, None), "0.5.7: can't check")
        set_located(lambda: [self.library])
        root, manifest = self.map_access.find_client()
        self.assertEqual(root, self.ark)
        self.assertEqual(manifest, {"stateflags": "4", "library": str(self.library / "steamapps"), "app": ASE_CLIENT})
        self.assertEqual(self.asked, [(), (self.library,)])

    def test_the_check_before_join_reads_that_ark(self):
        access = self.map_access
        set_located(None)
        self.assertEqual(access.check_map("Ragnarok", "Island")[0], access.UNKNOWN, "0.5.7: no ARK, so no answer")
        set_located(lambda: [self.library])
        state, words = access.check_map("Ragnarok", "Island")
        self.assertEqual(state, access.MISSING, "that ARK is installed and has no Ragnarok")
        self.assertIn("a free ARK map that isn’t installed here", words)
        package = self.ark / "ShooterGame" / "Content" / access._MAP_PACKAGES["Ragnarok"]
        package.parent.mkdir(parents=True)
        package.write_bytes(b"map")
        self.assertEqual(access.check_map("Ragnarok", "Island"), (access.HAS, ""))
        self.assertEqual(self.asked, [(), (self.library,), (self.library,)])


class TheModsInSteam(Case):
    def setUp(self):
        super().setUp()
        self.mod_copies = as_shipped(self, "mod_copies")
        self.workshop = self.library / "steamapps" / "workshop"
        mod = self.workshop / "content" / ASE_CLIENT / "731604991"
        mod.mkdir(parents=True)
        (mod / "mod.info").write_bytes(b"m" * 120)
        (self.workshop / f"appworkshop_{ASE_CLIENT}.acf").write_text(
            '"AppWorkshop"\n{\n\t"appid"\t\t"%s"\n\t"WorkshopItemsInstalled"\n\t{\n\t\t"731604991"\n\t\t{\n'
            '\t\t\t"size"\t\t"120"\n\t\t\t"manifest"\t\t"4455667788990011223"\n\t\t}\n\t}\n}\n' % ASE_CLIENT,
            encoding="utf-8")

    def test_the_workshop_of_an_ark_only_settings_knows(self):
        set_located(None)
        self.assertIsNone(self.mod_copies.find_workshop(), "0.5.7: every mod downloaded again")
        set_located(lambda: [self.library])
        self.assertEqual(self.mod_copies.find_workshop(), self.workshop)
        self.assertEqual(self.asked, [(), (self.library,)])

    def test_a_mod_that_ark_has_is_a_copy_this_pc_has(self):
        set_located(lambda: [self.library])
        copies = self.mod_copies.SteamCopies()
        self.assertEqual(copies.workshop(), self.workshop)
        self.assertEqual(copies.listed("731604991"), ("4455667788990011223", 120))
        found = copies.find("731604991")
        self.assertEqual((found.folder, found.version, found.size),
                         (self.workshop / "content" / ASE_CLIENT / "731604991", "4455667788990011223", 120))

    def test_a_folder_given_by_a_caller_still_wins(self):
        set_located(lambda: [self.root / "elsewhere"])
        self.assertEqual(self.mod_copies.find_game((self.library,)), self.ark)
        self.assertEqual(self.asked, [(self.library,)])


if __name__ == "__main__":
    unittest.main()
