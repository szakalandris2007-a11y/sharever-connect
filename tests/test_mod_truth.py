"""0.5.6: "Ready to join" has to be true. Every way a mod can differ between the host, the player's Steam and the
player's ARK, with files as Steam and ARK really write them (seen on 25 December: ARK gives each file the time it
unpacked it, and writes <id>.mod last)."""

import os
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication

from sharever_connect import ark_copy, client_mods
from sharever_connect.client_mods import (BY_STEAM, DOWNLOAD, INSTALL, MISSING, READY, REPAIR, UPDATE, ClientMods,
                                          ModInfo, ModState, SteamItem, fetch_details, steam_items)
from sharever_connect.mod_sync import (GET, HELD, READY as NOTHING, RESTART, UPDATE as NEWER, loaded_only_there,
                                       plan_steam)
from sharever_connect.preparation_io import PrepareError
from sharever_connect.views.join_check import look_again, waiting_words
from sharever_connect.views.mods_ready import names_text

A, B, C = "731604991", "839162288", "1404697612"
WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
THEN, LATER, LAST = 1_700_000_000, 1_700_001_000, 1_700_002_000


def packed(data, chunk=128 * 1024):
    """``data`` as a Workshop .z file."""
    pieces = [data[i:i + chunk] for i in range(0, len(data), chunk)]
    small = [zlib.compress(piece) for piece in pieces]
    head = struct.pack("<4Q", 0x9E2A83C1, chunk, sum(map(len, small)), len(data))
    return head + b"".join(struct.pack("<2Q", len(s), len(p)) for s, p in zip(small, pieces)) + b"".join(small)


class Library:
    """A Steam library with ARK: Steam's packed mods, ARK's unpacked ones and Steam's record."""

    def __init__(self, root):
        self.game = Path(root) / "steamapps" / "common" / "ARK"
        self.mods = self.game / "ShooterGame" / "Content" / "Mods"
        self.mods.mkdir(parents=True)
        self.workshop = Path(root) / "steamapps" / "workshop"
        self.record = {}

    def _write(self, path, data, when):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (when, when))

    def steam(self, number, files, when=THEN):
        root = self.workshop / "content" / "346110" / number
        self._write(root / "preview.jpg", b"picture", when)
        self._write(root / "LinuxNoEditor" / "Other.uasset.z", packed(b"linux"), when)
        for name, data in files.items():
            whole = name.endswith(".info")
            self._write(root / "WindowsNoEditor" / (name if whole else name + ".z"), data if whole else packed(data),
                        when)
            if not whole:
                self._write(root / "WindowsNoEditor" / (name + ".z.uncompressed_size"), b"1", when)

    def ark(self, number, files, when=LATER, finished=True):
        for name, data in files.items():
            self._write(self.mods / number / name, data, when)
        if finished:
            self._write(self.mods / f"{number}.mod", b"m", when)

    def note(self, number, version="1", latest=None, updated=THEN, installed=True):
        self.record[number] = (version, latest or version, updated, installed)
        here = "".join(f'"{n}" {{ "manifest" "{v}" "timeupdated" "{t}" }}\n'
                       for n, (v, _, t, on) in self.record.items() if on)
        more = "".join(f'"{n}" {{ "manifest" "{v}" "latest_manifest" "{late}" "subscribedby" "1" }}\n'
                       for n, (v, late, _, _) in self.record.items())
        self.workshop.mkdir(parents=True, exist_ok=True)
        (self.workshop / "appworkshop_346110.acf").write_text(
            f'"AppWorkshop"\n{{ "appid" "346110"\n"WorkshopItemsInstalled" {{ {here} }}\n'
            f'"WorkshopItemDetails" {{ {more} }} }}', encoding="utf-8")


FILES = {"mod.info": b"info", "Main.umap": b"map" * 10, "Dinos/Rex.uasset": bytes(range(256)) * 2000}


class TruthCase(unittest.TestCase):
    def setUp(self):
        self.library = Library(self.enterContext(tempfile.TemporaryDirectory()))
        self.open = False
        self.engine = ClientMods(self.library.game / "tools", self.library.game, ark_open=lambda: self.open,
                                 through_steam=True)

    def state(self, number=A, **info):
        found = self.engine.states([number], {number: ModInfo(number, "S+", 5, **info)} if info else {})[0]
        return found.state, found.why

    def ready(self, number=A):
        self.library.steam(number, FILES)
        self.library.ark(number, FILES)
        self.library.note(number)


class CopyTests(TruthCase):
    def test_the_same_files_are_ready(self):
        self.ready()
        self.assertEqual(self.state(), (READY, ""))
        self.assertTrue(self.engine.settle([A]))
        self.assertEqual(self.state(), (READY, ""))
        self.assertFalse(self.engine.settle([A]), "read once, until a file changes")

    def test_steam_has_it_and_ark_never_unpacked_it(self):
        self.library.steam(A, FILES)
        self.library.note(A)
        self.assertEqual(self.state(), (MISSING, INSTALL))
        (self.library.mods / A).mkdir()                                  # an empty folder counted as ready until 0.5.5
        (self.library.mods / f"{A}.mod").write_bytes(b"m")
        os.utime(self.library.mods / f"{A}.mod", (THEN - 9, THEN - 9))
        self.assertEqual(self.state(), (MISSING, INSTALL))

    def test_ark_is_in_the_middle_of_unpacking(self):
        self.library.steam(A, FILES)
        self.library.note(A)
        self.library.ark(A, FILES, finished=False)
        self.assertEqual(self.state(), (MISSING, INSTALL))

    def test_steam_downloaded_a_newer_version_ark_still_has_the_old_one(self):
        self.ready()
        self.library.steam(A, FILES | {"Main.umap": b"new" * 10}, when=LAST)
        self.assertEqual(self.state(), (MISSING, INSTALL))
        self.engine.settle([A])
        self.assertEqual(self.state(), (MISSING, INSTALL), "same size, other contents")
        self.library.ark(A, FILES | {"Main.umap": b"new" * 10}, when=LAST + 5)
        self.assertEqual(self.state(), (READY, ""))

    def test_steam_wrote_the_same_files_again(self):
        self.ready()
        self.library.steam(A, FILES, when=LAST)
        self.engine.settle([A])
        self.assertEqual(self.state(), (READY, ""), "nothing to wait for: ARK wouldn't unpack it again")

    def test_a_damaged_copy_is_named_and_repaired_only_with_ark_closed(self):
        self.ready()
        (self.library.mods / A / "Dinos" / "Rex.uasset").unlink()
        self.assertEqual(self.state(), (MISSING, REPAIR))
        self.open = True
        with self.assertRaises(PrepareError):
            self.engine.repair(A)
        self.open = False
        self.assertTrue(self.engine.repair(A))
        self.assertFalse((self.library.mods / A).exists())
        self.assertEqual(self.state(), (MISSING, INSTALL))
        self.assertTrue((self.library.workshop / "content" / "346110" / A).is_dir(), "Steam's files are never touched")

    def test_a_cut_off_file_is_found_by_its_size(self):
        self.ready()
        path = self.library.mods / A / "Dinos" / "Rex.uasset"
        path.write_bytes(b"cut")
        os.utime(path, (LATER, LATER))
        self.engine.settle([A])
        self.assertEqual(self.state(), (MISSING, REPAIR))

    def test_a_good_copy_is_never_removed(self):
        self.ready()
        self.assertFalse(self.engine.repair(A))
        self.assertTrue((self.library.mods / f"{A}.mod").is_file())

    def test_steams_files_not_there_to_compare_with(self):
        self.library.ark(A, FILES)
        self.library.note(A)
        self.assertEqual(self.state(), (READY, ""))

    def test_closing_connect_stops_the_reading(self):
        self.ready()
        stop = threading.Event()
        stop.set()
        self.assertFalse(self.engine.settle([A], stop))


class SteamRecordTests(TruthCase):
    def test_a_newer_version_steam_knows_of(self):
        self.ready()
        self.library.note(A, "1", latest="2")
        self.assertEqual(self.state(), (UPDATE, DOWNLOAD))

    def test_the_workshop_knows_it_before_steam_does(self):
        self.ready()
        self.assertEqual(self.state(version="2", updated=THEN + 5), (UPDATE, DOWNLOAD))

    def test_an_older_answer_from_the_workshop_is_no_update(self):
        self.ready()
        self.library.note(A, "2", updated=THEN + 50)
        self.assertEqual(self.state(version="1", updated=THEN), (READY, ""))

    def test_subscribed_but_not_downloaded(self):
        self.library.note(A, installed=False)
        self.assertEqual(self.state(), (MISSING, DOWNLOAD))
        self.assertIsNone(self.engine.states([B], {})[0].source)

    def test_a_record_steam_is_writing_keeps_the_last_answer(self):
        self.ready()
        self.state()
        (self.library.workshop / "appworkshop_346110.acf").write_text('"AppWorkshop" { "app', encoding="utf-8")
        self.assertIsNone(steam_items(self.library.game))
        self.assertEqual(self.state(), (READY, ""))

    def test_more_than_100_mods_are_all_asked_for(self):
        numbers = [str(100000 + i) for i in range(230)]
        asked = []

        def batch(part, _opener, _timeout):
            asked.append(len(part))
            return {number: ModInfo(number) for number in part}

        with patch.object(client_mods, "_fetch_batch", batch):
            self.assertEqual(len(fetch_details(numbers, opener=object())), 230)
        self.assertEqual(asked, [100, 100, 30])
        with patch.object(client_mods, "_fetch_batch", lambda part, *_: None):
            self.assertEqual(fetch_details(numbers, opener=object()), {})


def host(*mods, current=True):
    return NS(current=current, mods=tuple(NS(id=i, version=v, state=s) for i, v, s in mods))


class PlanTests(unittest.TestCase):
    def action(self, state=READY, why="", mine="1", latest=None, runs="1", web=None, ark_open=False, current=True):
        states = [ModState(A, "S+", 5, state, BY_STEAM, why)]
        found = plan_steam(states, host((A, runs, "active"), current=current) if runs else None,
                           {A: ModInfo(A, "S+", 5, web)} if web else {}, {A: SteamItem(mine, latest or mine)}, ark_open)
        return found[0].action

    def test_every_pair_of_versions(self):
        self.assertEqual(self.action(), NOTHING)
        self.assertEqual(self.action(UPDATE, DOWNLOAD, latest="2", runs="2"), NEWER, "the host is ahead of this PC")
        self.assertEqual(self.action(MISSING, INSTALL), GET)
        self.assertEqual(self.action(mine="2", runs="1"), RESTART, "this PC is ahead of the host")
        self.assertEqual(self.action(UPDATE, DOWNLOAD, latest="2"), RESTART,
                         "both have the old one, but Steam updates this PC before ARK opens")
        self.assertEqual(self.action(UPDATE, DOWNLOAD, latest="2", ark_open=True), HELD)
        self.assertEqual(self.action(MISSING, INSTALL, mine="2", runs="1"), RESTART)

    def test_without_the_hosts_report_it_goes_by_steam(self):
        self.assertEqual(self.action(runs=None), NOTHING)
        self.assertEqual(self.action(UPDATE, DOWNLOAD, latest="2", runs=None), NEWER)
        self.assertEqual(self.action(mine="2", runs="1", current=False), NOTHING)

    def test_the_running_server_decides_which_mods_count(self):
        states = [ModState(A, "S+", 5, READY, BY_STEAM), ModState(B, "PF", 5, MISSING, None)]
        steps = plan_steam(states, host((A, "1", "active")), {}, {A: SteamItem("1", "1")})
        self.assertEqual([step.action for step in steps], [NOTHING, NOTHING], "PF comes with the next start")
        there = host((A, "1", "active"), (B, "1", "active"), (C, "1", "installed"))
        self.assertEqual(loaded_only_there(there, (A,)), (B,), "C is switched off")
        self.assertEqual(loaded_only_there(host((B, "1", "active"), current=False), (A,)), ())
        self.assertEqual(loaded_only_there(None, (A,)), ())


class WordTests(unittest.TestCase):
    def words(self, *steps):
        return waiting_words([NS(id=A, title=title, action=action, why=why) for title, action, why in steps], names_text)

    def test_the_first_thing_to_do_is_the_one_that_is_said(self):
        pill, words, _, repair = self.words(("S+", GET, REPAIR), ("PF", GET, INSTALL))
        self.assertEqual((pill, repair), ("1 mod to repair", True))
        self.assertIn("S+ is damaged", words)
        pill, words, _, repair = self.words(("S+", GET, INSTALL), ("PF", NEWER, DOWNLOAD))
        self.assertEqual((pill, repair), ("Steam has 1 mod to download", False))
        self.assertIn("newer version of PF", words)
        self.assertEqual(self.words(("S+", GET, INSTALL), ("PF", GET, INSTALL))[0], "ARK has 2 mods to install")


class LookAgainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_join_waits_for_the_answers_but_never_for_ever(self):
        def later(_world, done):
            QTimer.singleShot(20, done)
            return True

        def at_once(_world, done):
            done()
            return True

        for ask, expected in ((later, True), (at_once, True), (lambda *_: True, False), (lambda *_: False, False)):
            ctx = NS(client_mods=NS(look_for_join=ask, through_steam=True))
            self.assertIs(look_again(ctx, WORLD, wait=80), expected)
        self.assertIs(look_again(NS(client_mods=None), WORLD), False)
        self.assertIsNone(QApplication.overrideCursor())


class ModelTests(TruthCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def settle(self, until, timeout=5):
        import time
        end = time.monotonic() + timeout
        while not until():
            self.assertLess(time.monotonic(), end, "nothing came")
            QCoreApplication.processEvents()
            time.sleep(0.005)

    def test_join_sees_what_changed_a_moment_ago(self):
        from sharever_connect.client_mods_qt import ClientModsModel
        self.ready()
        mods, versions = [A], {A: "1", B: "1"}

        class Social:
            parity = True

            def call(self, path, body, callback, action=""):
                QTimer.singleShot(1, lambda: callback({"mods": [{"id": i, "enabled": True} for i in mods]}, None, None))

        details = lambda ids: {i: ModInfo(i, "", 5, versions[i], LAST) for i in ids if i in versions}   # noqa: E731
        model = ClientModsModel(Social(), self.library.game / "tools", lambda: self.library.game, details=details)
        self.addCleanup(model.close)
        model.track([(WORLD, "Ragnarok", (1,))])
        self.settle(lambda: WORLD in model.states)
        self.assertTrue(model.world(WORLD).ready)
        mods.append(B)                      # the owner added a mod, and the other one was updated on Steam
        versions[A] = "2"
        answers = []
        self.assertTrue(model.look_for_join(WORLD, lambda: answers.append(
            [(item.id, item.state) for item in model.world(WORLD).needed])))
        self.settle(lambda: answers)
        self.assertEqual(answers, [[(A, UPDATE), (B, MISSING)]])


if __name__ == "__main__":
    unittest.main()
