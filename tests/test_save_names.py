"""Security review L2: a world copy holds only ARK save files with plain Windows names. A package or a received
save naming anything else (a device name, a program, a trailing dot) is refused whole, before anything is
written, with code R26 in the log; and this PC never packs such a name."""

import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_handoff import HandoffError

DEVICES = ["CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(10)), *(f"LPT{n}" for n in range(10)),
           "COM\u00b9", "COM\u00b2", "COM\u00b3", "LPT\u00b9", "LPT\u00b2", "LPT\u00b3", "CONIN$", "CONOUT$"]
GOOD = ["TheIsland.ark", "Ragnarok.ARK", "1234567.arkprofile", "LocalPlayer.arkprofile", "1234.arktribe",
        "Console.ark", "Nullity.arktribe", "COM10.ark"]


class NameRuleTests(unittest.TestCase):
    def test_save_files_pass(self):
        for name in GOOD:
            with self.subTest(name):
                self.assertTrue(world_saves._plain_name(name))

    def test_device_names_never_pass_in_any_case_or_with_any_extension(self):
        for device in DEVICES:
            for name in (device, device.lower(), device.title(), f"{device}.ark", f"{device.lower()}.arkprofile",
                         f"{device}.arktribe", f"{device}.txt.ark", f"{device} .ark"):
                with self.subTest(name):
                    self.assertFalse(world_saves._plain_name(name))

    def test_odd_names_never_pass(self):
        for name in ("TheIsland.ark.", "TheIsland.ark ", "TheIsland.ark. ", "a:b.ark", "TheIsland.ark:stream",
                     "a\x00.ark", "a\x1f.ark", "a\x7f.ark", "", ".ark", " .ark", "..ark", "sub/x.ark", "sub\\x.ark",
                     "../TheIsland.ark", "a<b.ark", 'a"b.ark', "a|b.ark", "a?.ark", "a*.ark", "x" * 197 + ".ark",
                     None, 7, b"TheIsland.ark"):
            with self.subTest(repr(name)):
                self.assertFalse(world_saves._plain_name(name))

    def test_programs_and_other_kinds_never_pass(self):
        for name in ("x.exe", "x.dll", "x.bat", "x.lnk", "x.cmd", "x.ps1", "x.scr", "x.ark.exe", "TheIsland.bak",
                     "1234.profilebak", "sharever-world.json", "TheIsland", "x.ark.lnk"):
            with self.subTest(name):
                self.assertFalse(world_saves._plain_name(name))


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = World("a" * 32, "TheIsland", "The Island", str(self.root / "install"))
        own_world_directory(self.world, allow_create=True)

    def receive(self, contents):
        files = [(name, len(data), digest(data), 1_700_000_000_000_000_000) for name, data in contents.items()]
        return world_saves.receive(self.world, 5, files, lambda name: io.BytesIO(contents[name]))

    def test_a_copy_with_every_kind_of_save_file_is_kept(self):
        snapshot = self.receive({"TheIsland.ark": b"map", "1234567.arkprofile": b"player",
                                 "1234.arktribe": b"tribe"})
        self.assertEqual({name for name, *_ in snapshot.files}, {"TheIsland.ark", "1234567.arkprofile",
                                                                  "1234.arktribe"})

    def test_a_mixed_copy_is_refused_whole_before_anything_is_written(self):
        for bad in ("x.exe", "x.dll", "x.bat", "x.lnk", "CON.ark", "nul.arkprofile", "COM\u00b9.arktribe",
                    "TheIsland.arkprofile.", "player.arkprofile "):
            with self.subTest(bad):
                with self.assertLogs("sharever_connect.world_saves", "WARNING") as logged, \
                        self.assertRaises(PrepareError) as refused:
                    self.receive({"TheIsland.ark": b"map", "1234567.arkprofile": b"player", bad: b"x"})
                self.assertIn("code R26", str(refused.exception))
                self.assertIn("code R26", "\n".join(logged.output))
                self.assertFalse(world_saves.root(self.world).exists(), "nothing written, not even a folder")

    def test_this_pc_never_packs_such_a_name(self):
        (self.world.directory / "TheIsland.ark").write_bytes(b"map")
        stamp = ((("TheIsland.ark", 3, 1, 0)), ("AUX.arkprofile", 3, 1, 0))
        with self.assertRaises(PrepareError) as refused:
            world_saves.take(self.world, "manual", stamp=stamp)
        self.assertIn("code R26", str(refused.exception))


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class PackageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = "313dd61d16834022a6914919f2d121f2"
        self.world = World(key, "TheIsland", "Crew Island", str(self.root / "hosting"), session_name="Crew Island",
                           allow_steam_family_sharing=True)
        own_world_directory(self.world, allow_create=True)
        (self.world.directory / "TheIsland.ark").write_bytes(b"map" * 100)
        (self.world.directory / "12345.arkprofile").write_bytes(b"player" * 50)
        (self.world.directory / "678.arktribe").write_bytes(b"tribe" * 50)
        snapshot, _ = world_saves.take(self.world, "pre-stop")
        self.package = world_handoff.export_package(self.world, snapshot, self.root / "out",
                                                    world_id="313dd61d-1683-4022-a691-4919f2d121f2", host_epoch=4)

    def with_extra(self, name, data=b"x"):
        """The package with one more file listed in its metadata and stored under saves/."""
        source = zipfile.ZipFile(self.package.path)
        metadata = json.loads(source.read("handoff.json"))
        metadata["files"].append({"name": name, "size": len(data), "sha256": digest(data), "mtimeNs": 1})
        path = self.root / f"extra-{len(os.listdir(self.root))}.sharever-world"
        with zipfile.ZipFile(path, "w") as target:
            target.writestr("handoff.json", json.dumps(metadata))
            for item in source.infolist():
                if item.filename != "handoff.json":
                    target.writestr(item.filename, source.read(item))
            target.writestr("saves/" + name, data)
        source.close()
        return path

    def test_a_good_package_with_every_kind_reads(self):
        package = world_handoff.read_package(self.package.path)
        self.assertEqual({name for name, *_ in package.files}, {"TheIsland.ark", "12345.arkprofile", "678.arktribe"})

    def test_a_package_naming_anything_else_is_refused_whole(self):
        for bad in ("evil.exe", "evil.dll", "run.bat", "open.lnk", "CON.ark", "lpt1.arktribe", "COM\u00b2.ark",
                    "player.arkprofile.", "player.arkprofile ", "TheIsland.bak"):
            with self.subTest(bad):
                path = self.with_extra(bad)
                with self.assertLogs("sharever_connect.world_handoff", "WARNING") as logged, \
                        self.assertRaises(HandoffError) as refused:
                    world_handoff.read_package(path)
                self.assertIn("code R26", str(refused.exception))
                self.assertIn("code R26", "\n".join(logged.output))


if __name__ == "__main__":
    unittest.main()
