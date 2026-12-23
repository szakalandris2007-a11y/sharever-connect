"""Mods part D: the old-version store and safe swaps in ARK's Mods folder. Real files in temp folders only:
nothing runs SteamCMD and nothing touches a real ARK folder."""

import json
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from sharever_connect import mod_store
from sharever_connect.ark_workshop import fingerprint
from sharever_connect.ark_worlds import write_record
from sharever_connect.client_mods import ARK_OPEN, ClientMods
from sharever_connect.mod_store import GIB, LIMIT, ModStore
from sharever_connect.preparation_io import PrepareCancelled, PrepareError

PRIMAL, STRUCT = "839162288", "731604991"
WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
OTHER = "5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


def ustr(text):
    data = text.encode("utf-8") + b"\0"
    return struct.pack("<i", len(data)) + data


def workshop_item(root, payload):
    """A downloaded Workshop item the way SteamCMD leaves it (uncompressed): mod.info, modmeta.info, assets."""
    root.mkdir(parents=True)
    (root / "mod.info").write_bytes(ustr("TestMod") + struct.pack("<I", 1) + ustr("TestMap"))
    (root / "modmeta.info").write_bytes(struct.pack("<I", 1) + ustr("ModType") + ustr("1"))
    (root / "Content").mkdir()
    (root / "Content" / "Test.uasset").write_bytes(payload)
    return root


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.game = self.root / "lib" / "steamapps" / "common" / "ARK"
        (self.game / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
        (self.game / "ShooterGame" / "Saved").mkdir(parents=True)
        self.open = False
        self.mods = ClientMods(self.root / "tools", self.game, ark_open=lambda: self.open)
        self.workshop = self.mods.workshop
        self.workshop.guard = self.mods.guard
        self.workshop.state.mkdir(parents=True)
        self.store = self.workshop.store
        self.cancel = threading.Event()
        self.items = 0

    def publish(self, number, version, payload):
        self.items += 1
        source = workshop_item(self.root / "downloads" / str(self.items), payload)
        receipt = self.workshop._publish(number, version, source, self.cancel)
        self.mods.clean()
        return receipt

    def installed_bytes(self, number):
        return (self.workshop.content / number / "Content" / "Test.uasset").read_bytes()

    def receipt(self, number):
        return json.loads(self.workshop._receipt(number).read_text(encoding="utf-8"))

    def leftovers(self):
        return sorted(path.name for path in self.workshop.state.iterdir()
                      if path.name.startswith(("mod-txn-", "mod-staging-")) or path.name == "mod-pending.json")


class KeepTests(Case):
    def test_an_update_keeps_the_version_it_replaces(self):
        first = self.publish(PRIMAL, "100", b"old primal")
        self.assertEqual(self.store.entries(), [])                      # nothing replaced yet
        second = self.publish(PRIMAL, "200", b"new primal")
        self.assertEqual(self.installed_bytes(PRIMAL), b"new primal")
        self.assertEqual(self.receipt(PRIMAL)["version"], "200")
        kept = self.store.get(PRIMAL, "100")
        self.assertIsNotNone(kept)
        self.assertEqual(kept.sha, first["sha"])                       # the fingerprint taken at install
        self.assertEqual(fingerprint(kept.path / "content", kept.path / "descriptor"), first["sha"])
        self.assertNotEqual(second["sha"], first["sha"])
        self.assertGreater(self.store.used(), 0)
        self.assertEqual(self.leftovers(), [])

    def test_one_old_version_per_mod_the_newest_replaced_one(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.publish(PRIMAL, "300", b"v3")
        self.assertEqual([(kept.id, kept.version) for kept in self.store.entries()], [(PRIMAL, "200")])

    def test_without_keeping_the_old_files_go(self):
        self.publish(PRIMAL, "100", b"v1")
        self.workshop.keep_old = False
        self.publish(PRIMAL, "200", b"v2")
        self.assertEqual(self.store.entries(), [])
        self.assertEqual(self.leftovers(), [])

    def test_files_changed_by_hand_are_not_kept(self):
        self.publish(PRIMAL, "100", b"v1")
        (self.workshop.content / PRIMAL / "Content" / "Test.uasset").write_bytes(b"edited by hand")
        self.workshop.verified.clear()
        self.publish(PRIMAL, "200", b"v2")
        self.assertEqual(self.store.entries(), [])                      # unknown files are never kept
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")

    def test_ark_opening_while_staging_moves_nothing(self):
        self.publish(PRIMAL, "100", b"v1")
        calls = []

        def guard():
            calls.append(1)
            if len(calls) > 1:   # open by the time the files are staged
                raise PrepareError(ARK_OPEN)

        self.workshop.guard = guard
        with self.assertRaises(PrepareError):
            self.publish(PRIMAL, "200", b"v2")
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v1")
        self.assertEqual(self.receipt(PRIMAL)["version"], "100")
        self.mods.clean()
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.store.entries(), [])

    def test_the_projection_counts_replacements_and_switches(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        used = self.store.used()
        self.assertEqual(self.store.projected(), used)
        self.assertEqual(self.store.projected(keep=[(PRIMAL, "300", 5)]), 5)        # replaces the kept 100
        self.assertEqual(self.store.projected(keep=[(STRUCT, "7", 5)]), used + 5)
        self.assertEqual(self.store.projected(take=[(PRIMAL, "100")], keep=[(PRIMAL, "200", 9)]), 9)
        self.assertEqual(self.store.projected(keep=[(PRIMAL, "100", 99)]), used)     # kept already

    def test_the_limit_is_10_gb_until_the_player_raises_it(self):
        self.assertEqual(self.store.limit, LIMIT)
        self.assertEqual(LIMIT, 10 * GIB)
        self.store.set_limit(15 * GIB)
        self.assertEqual(ModStore(self.workshop.state).limit, 15 * GIB)
        for wrong in (5 * GIB, -1, 1.5, True, 10**20):
            with self.assertRaises(ValueError):
                self.store.set_limit(wrong)
        self.store.settings.write_text('{"limit": 1}', encoding="utf-8")   # never below 10 GB
        self.assertEqual(self.store.limit, LIMIT)

    def test_the_store_never_grows_past_its_limit_by_itself(self):
        self.publish(PRIMAL, "100", b"v1")
        with patch.object(mod_store, "LIMIT", 4):    # smaller than the old version
            self.publish(PRIMAL, "200", b"v2")
        self.assertEqual(self.store.entries(), [])
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertEqual(self.leftovers(), [])

    def test_clear_removes_every_kept_version(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.store.clear()
        self.assertEqual(self.store.entries(), [])
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")


class SwitchTests(Case):
    def setUp(self):
        super().setUp()
        self.v1 = self.publish(PRIMAL, "100", b"v1")
        self.v2 = self.publish(PRIMAL, "200", b"v2")

    def test_switching_back_needs_no_download_and_keeps_the_newer_files(self):
        receipt = self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertEqual(receipt["version"], "100")
        self.assertEqual(receipt["sha"], self.v1["sha"])
        self.assertEqual(self.installed_bytes(PRIMAL), b"v1")
        self.assertEqual(self.receipt(PRIMAL), receipt)
        self.assertEqual(self.workshop.installed(PRIMAL), receipt)
        self.assertEqual([(kept.id, kept.version) for kept in self.store.entries()], [(PRIMAL, "200")])
        again = self.mods.restore(PRIMAL, "200", self.cancel)       # and forward again, just as quick
        self.assertEqual(again["sha"], self.v2["sha"])
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertEqual([kept.version for kept in self.store.entries()], ["100"])
        self.assertEqual(self.leftovers(), [])

    def test_a_kept_copy_that_changed_is_never_used(self):
        kept = self.store.get(PRIMAL, "100")
        (kept.path / "content" / "Content" / "Test.uasset").write_bytes(b"bit rot")
        with self.assertRaises(PrepareError) as caught, self.assertLogs("sharever_connect.mod_store", "WARNING"):
            self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertIn("Nothing in ARK’s Mods folder changed", str(caught.exception))
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertEqual(self.receipt(PRIMAL)["version"], "200")
        self.assertIsNone(self.store.get(PRIMAL, "100"))
        self.assertEqual(self.leftovers(), [])

    def test_nothing_moves_while_ark_is_open(self):
        self.open = True
        with self.assertRaises(PrepareError) as caught:
            self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertEqual(str(caught.exception), ARK_OPEN)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertIsNotNone(self.store.get(PRIMAL, "100"))

    def test_ark_opening_during_the_check_puts_the_kept_copy_back(self):
        real = mod_store.fingerprint

        def check_then_open(*args, **kwargs):
            result = real(*args, **kwargs)
            self.open = True        # ARK starts while the kept files are being checked
            return result

        with patch.object(mod_store, "fingerprint", side_effect=check_then_open):
            with self.assertRaises(PrepareError) as caught:
                self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertEqual(str(caught.exception), ARK_OPEN)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertEqual(self.receipt(PRIMAL)["version"], "200")
        self.assertIsNotNone(self.store.get(PRIMAL, "100"))
        self.assertEqual(self.leftovers(), [])

    def test_cancel_during_the_check_changes_nothing(self):
        self.cancel.set()
        with self.assertRaises(PrepareCancelled):
            self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertIsNotNone(self.store.get(PRIMAL, "100"))
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_check_after_the_move_rolls_back(self):
        real = mod_store.fingerprint
        calls = []

        def second_check_fails(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:      # the check of the files in place
                raise PrepareError("disk error")
            return real(*args, **kwargs)

        with patch.object(mod_store, "fingerprint", side_effect=second_check_fails):
            with self.assertRaises(PrepareError):
                self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")
        self.assertEqual(self.receipt(PRIMAL)["version"], "200")
        self.assertEqual(self.workshop.installed(PRIMAL)["sha"], self.v2["sha"])
        self.assertIsNotNone(self.store.get(PRIMAL, "100"))
        self.assertFalse(self.workshop.intent.exists())
        self.assertEqual(self.leftovers(), [])

    def test_a_crash_half_way_is_rolled_back_at_the_next_job(self):
        real = mod_store.fingerprint
        calls = []

        def crash_after_the_move(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise SystemExit("the PC lost power")   # nothing after this runs in a real crash
            return real(*args, **kwargs)

        with (patch.object(mod_store, "fingerprint", side_effect=crash_after_the_move),
              patch.object(self.workshop, "recover"), patch.object(self.mods, "clean")):
            with self.assertRaises(SystemExit):
                mod_store.restore(self.workshop, self.store, PRIMAL, "100", self.cancel, self.mods.guard)
        self.assertTrue(self.workshop.intent.exists())                  # what a crash leaves
        self.assertEqual(self.installed_bytes(PRIMAL), b"v1")           # half way: moved, not committed
        self.assertIsNone(self.store.get(PRIMAL, "100"))
        restarted = ClientMods(self.root / "tools", self.game, ark_open=lambda: False)
        restarted.tidy()
        self.assertFalse(restarted.workshop.intent.exists())
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")           # rolled back
        self.assertEqual(restarted.receipt(PRIMAL)["version"], "200")
        self.assertEqual(restarted.workshop.installed(PRIMAL)["sha"], self.v2["sha"])
        self.assertIsNotNone(restarted.workshop.store.get(PRIMAL, "100"))   # the kept copy is back
        restarted.clean()
        self.assertEqual(self.leftovers(), [])

    def test_a_crash_after_the_commit_still_keeps_the_replaced_files(self):
        with patch.object(mod_store, "_settle_now"):    # the app stopped right after the receipt
            mod_store.restore(self.workshop, self.store, PRIMAL, "100", self.cancel, self.mods.guard)
        self.assertEqual(self.store.entries(), [])
        self.mods.tidy()
        self.assertEqual([kept.version for kept in self.store.entries()], ["200"])
        self.assertEqual(self.receipt(PRIMAL)["version"], "100")
        self.mods.clean()
        self.assertEqual(self.leftovers(), [])

    def test_a_crash_after_a_committed_switch_puts_nothing_back_into_the_store(self):
        # 22 Dec review: the switch committed, the app stopped before the job folder's entry.json went
        stages = []
        real = mod_store._settle_now
        with patch.object(mod_store, "_settle_now", lambda workshop, store, stage: stages.append(stage)):
            mod_store.restore(self.workshop, self.store, PRIMAL, "100", self.cancel, self.mods.guard, keep_old=False)
        stage = stages[0]
        write_record(stage / mod_store.ENTRY, {"id": PRIMAL, "version": "100", "sha": self.v1["sha"], "size": 1,
                                               "keptAt": 1})
        self.store.recover(self.workshop)
        self.assertEqual(self.store.entries(), [], "the version now in ARK's Mods folder is not also 'kept'")
        self.assertFalse((stage / mod_store.ENTRY).exists())
        self.assertEqual(self.installed_bytes(PRIMAL), b"v1")
        self.assertIsNotNone(real)

    def test_clear_waits_for_a_keep_under_way(self):
        import time as _time
        inside, order = threading.Event(), []
        real_place = ModStore._place
        def slow_place(store, *args):
            inside.set()
            _time.sleep(0.2)
            order.append("placed")
            return real_place(store, *args)
        with patch.object(ModStore, "_place", slow_place):
            worker = threading.Thread(target=lambda: self.mods.restore(PRIMAL, "100", self.cancel))
            worker.start()
            self.assertTrue(inside.wait(5))
            ModStore(self.workshop.state).clear()
            order.append("cleared")
            worker.join(5)
        self.assertEqual(order, ["placed", "cleared"])
        self.assertEqual(self.store.entries(), [], "cleared after the keep, not half way through it")
        self.assertEqual(self.installed_bytes(PRIMAL), b"v1")

    def test_an_unknown_version_is_refused(self):
        with self.assertRaises(PrepareError):
            self.mods.restore(PRIMAL, "999", self.cancel)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v2")


class ProtectTests(Case):
    """The versions a world last ran well with (History.proven's moment) are never deleted by Connect on its own."""

    def kept(self):
        return [(kept.id, kept.version) for kept in self.store.entries()]

    def test_the_kept_for_records_are_read_once_an_operation(self):
        """protected() reads every kept-for file: keeping a version, and deciding what an update replaces,
        read them once each (22 Dec review: three times and more)."""
        self.publish(PRIMAL, "100", b"v1")
        self.store.protect(WORLD, {PRIMAL: "100"})
        self.publish(PRIMAL, "200", b"v2")
        reads = []
        real = mod_store.ModStore.protected

        def counted(store):
            reads.append(1)
            return real(store)
        with patch.object(mod_store.ModStore, "protected", counted):
            self.workshop.keep_old = False
            old = mod_store._replaced(self.workshop, self.store, PRIMAL, self.cancel, keep_old=False)
            self.assertIsNone(old, "200 isn't protected: not kept without keeping old files")
            self.assertEqual(len(reads), 1, "deciding what an update replaces")
            del reads[:]
            self.workshop.keep_old = True
            self.publish(PRIMAL, "300", b"v3")   # keeps 200: one read for keep(), none more for its placing
        self.assertEqual(len(reads), 1, "keeping a version and placing it")
        self.assertEqual(sorted(self.kept()), [(PRIMAL, "100"), (PRIMAL, "200")])

    def test_a_newer_kept_version_never_replaces_a_protected_one(self):
        self.publish(PRIMAL, "100", b"v1")
        self.store.protect(WORLD, {PRIMAL: "100"})   # the world last ran well on v1
        self.publish(PRIMAL, "200", b"v2")
        self.publish(PRIMAL, "300", b"v3")
        self.assertEqual(sorted(self.kept()), [(PRIMAL, "100"), (PRIMAL, "200")])
        self.publish(PRIMAL, "400", b"v4")           # the unprotected one is still replaced as before
        self.assertEqual(sorted(self.kept()), [(PRIMAL, "100"), (PRIMAL, "300")])
        self.assertEqual(self.store.projected(keep=[(PRIMAL, "500", 5)]),
                         self.store.get(PRIMAL, "100").size + 5)

    def test_a_protected_version_is_kept_over_the_limit_the_others_are_not(self):
        self.publish(PRIMAL, "100", b"v1")
        self.store.protect(WORLD, {PRIMAL: "100"})
        with patch.object(mod_store, "LIMIT", 4), self.assertLogs("sharever_connect.mod_store", "INFO") as logs:
            self.publish(PRIMAL, "200", b"v2")
            self.publish(PRIMAL, "300", b"v3")
        self.assertEqual(self.kept(), [(PRIMAL, "100")])
        self.assertTrue(any("M35" in line for line in logs.output))
        self.assertTrue(any("M34" in line for line in logs.output), "v2 didn't fit and wasn't protected")
        self.assertEqual(self.leftovers(), [])

    def test_update_without_keeping_still_keeps_a_protected_version(self):
        self.publish(PRIMAL, "100", b"v1")
        self.store.protect(WORLD, {PRIMAL: "100"})
        self.workshop.keep_old = False
        self.publish(PRIMAL, "200", b"v2")
        self.assertEqual(self.kept(), [(PRIMAL, "100")])
        self.publish(PRIMAL, "300", b"v3")           # v2 isn't protected: it goes
        self.assertEqual(self.kept(), [(PRIMAL, "100")])
        self.assertEqual(self.installed_bytes(PRIMAL), b"v3")
        self.assertEqual(self.leftovers(), [])

    def test_switching_away_from_a_protected_version_without_keeping_keeps_it(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.store.protect(WORLD, {PRIMAL: "200"})
        self.mods.restore(PRIMAL, "100", self.cancel, keep=False)
        self.assertEqual(self.installed_bytes(PRIMAL), b"v1")
        self.assertEqual(self.kept(), [(PRIMAL, "200")])

    def test_protection_is_per_world_survives_a_restart_and_moves_with_the_next_good_run(self):
        self.publish(PRIMAL, "100", b"v1")
        self.store.protect(WORLD, {PRIMAL: "100", STRUCT: "7", "junk": "1", PRIMAL + "0": "x"})
        self.store.protect(OTHER, {PRIMAL: "100"})
        again = ModStore(self.workshop.state)        # Connect started again
        self.assertEqual(again.protected(), {(PRIMAL, "100"): (WORLD, OTHER), (STRUCT, "7"): (WORLD,)})
        self.store.protect(WORLD, {PRIMAL: "200"})
        self.assertEqual(again.protected(), {(PRIMAL, "100"): (OTHER,), (PRIMAL, "200"): (WORLD,)})
        with self.assertRaises(ValueError):
            self.store.protect("../escape", {PRIMAL: "100"})
        (self.workshop.state / mod_store.KEPT_FOR / f"{OTHER}.json").write_text("{not json", encoding="utf-8")
        (self.workshop.state / mod_store.KEPT_FOR / "notes.json").write_text("{}", encoding="utf-8")
        self.assertEqual(again.protected(), {(PRIMAL, "200"): (WORLD,)})

    def test_a_crash_while_writing_leaves_the_last_record(self):
        self.store.protect(WORLD, {PRIMAL: "100"})
        real = mod_store.write_record

        def crash(path, data):
            path.with_name(path.name + ".tmp").write_text('{"worldId": "half', encoding="utf-8")
            raise KeyboardInterrupt   # the process dies before the record is replaced
        with patch.object(mod_store, "write_record", side_effect=crash), self.assertRaises(KeyboardInterrupt):
            self.store.protect(WORLD, {PRIMAL: "200"})
        self.assertEqual(self.store.protected(), {(PRIMAL, "100"): (WORLD,)})
        self.assertIsNotNone(real)

    def test_an_interrupted_keep_finished_after_a_crash_spares_protected_versions(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.store.protect(WORLD, {PRIMAL: "100"})
        with patch.object(mod_store, "_settle_now"):    # the app stopped right after the receipt
            mod_store.publish(self.workshop, self.store, PRIMAL, "300", workshop_item(self.root / "late", b"v3"),
                              self.cancel, self.mods.guard)
        self.mods.tidy()
        self.assertEqual(sorted(self.kept()), [(PRIMAL, "100"), (PRIMAL, "200")])
        self.assertEqual(self.installed_bytes(PRIMAL), b"v3")

    def test_forgetting_a_gone_world_makes_its_versions_ordinary_again(self):
        self.publish(PRIMAL, "100", b"v1")
        self.store.protect(WORLD, {PRIMAL: "100"})
        self.store.protect(OTHER, {STRUCT: "7"})
        self.assertEqual(self.store.protected_worlds(), {WORLD, OTHER})
        self.assertTrue(self.store.forget(WORLD))
        self.assertFalse(self.store.forget(WORLD))
        self.assertFalse(self.store.forget("../" + OTHER))
        self.assertEqual(self.store.protected(), {(STRUCT, "7"): (OTHER,)})
        self.publish(PRIMAL, "200", b"v2")
        self.publish(PRIMAL, "300", b"v3")           # 100 is replaced like any old version now
        self.assertEqual(self.kept(), [(PRIMAL, "200")])

    def test_clear_spares_protected_versions(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.publish(STRUCT, "7", b"s7")
        self.publish(STRUCT, "8", b"s8")
        self.store.protect(WORLD, {PRIMAL: "100"})
        self.store.clear()
        self.assertEqual(self.kept(), [(PRIMAL, "100")])

    def test_a_protected_copy_that_failed_its_check_is_noted_until_the_next_good_run(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.store.protect(WORLD, {PRIMAL: "100"})
        kept = self.store.get(PRIMAL, "100")
        (kept.path / "content" / "Content" / "Test.uasset").write_bytes(b"bit rot")
        with self.assertRaises(PrepareError), self.assertLogs("sharever_connect.mod_store", "WARNING") as logs:
            self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertTrue(any("M36" in line for line in logs.output))
        self.assertEqual([(item["id"], item["version"], item["worlds"]) for item in self.store.lost()],
                         [(PRIMAL, "100", [WORLD])])
        self.assertEqual(ModStore(self.workshop.state).lost()[0]["worlds"], [WORLD], "it survives a restart")
        self.store.protect(WORLD, {PRIMAL: "200"})   # it ran well again
        self.assertEqual(self.store.lost(), [])

    def test_an_unprotected_copy_that_failed_its_check_is_not_noted(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        kept = self.store.get(PRIMAL, "100")
        (kept.path / "content" / "Content" / "Test.uasset").write_bytes(b"bit rot")
        with self.assertRaises(PrepareError), self.assertLogs("sharever_connect.mod_store", "WARNING"):
            self.mods.restore(PRIMAL, "100", self.cancel)
        self.assertEqual(self.store.lost(), [])

    def test_drop_spares_protected_versions(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        self.publish(STRUCT, "7", b"s7")
        self.publish(STRUCT, "8", b"s8")
        self.store.protect(WORLD, {PRIMAL: "100"})
        self.store.drop(PRIMAL)
        self.store.drop(STRUCT)
        self.assertEqual(self.kept(), [(PRIMAL, "100")])


class RecoverTests(Case):
    def test_an_interrupted_keep_is_finished_or_dropped(self):
        self.publish(PRIMAL, "100", b"v1")
        self.publish(PRIMAL, "200", b"v2")
        kept = self.store.get(PRIMAL, "100")
        incoming = self.store.root / mod_store.INCOMING / ("a" * 32)
        incoming.parent.mkdir(parents=True, exist_ok=True)
        kept.path.replace(incoming)                    # complete, not yet in place
        broken = self.store.root / mod_store.INCOMING / ("b" * 32)
        (broken / "content").mkdir(parents=True)       # crashed before its record
        self.store.recover(self.workshop)
        self.assertIsNotNone(self.store.get(PRIMAL, "100"))
        self.assertFalse(broken.exists())
        self.assertFalse(incoming.exists())

    def test_job_folders_of_an_unfinished_install_are_left_alone(self):
        stage = self.workshop.state / ("mod-txn-" + "c" * 32)
        (stage / "content").mkdir(parents=True)
        write_record(self.workshop.intent, {"job": stage.name, "id": PRIMAL, "had": [False, False]})
        self.store.recover(self.workshop)
        self.assertTrue((stage / "content").is_dir())

    def test_a_linked_incoming_folder_is_never_emptied(self):
        import subprocess
        elsewhere = self.root / "elsewhere"
        (elsewhere / ("d" * 32) / "content").mkdir(parents=True)
        incoming = self.store.root / mod_store.INCOMING
        incoming.parent.mkdir(parents=True, exist_ok=True)
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(incoming), str(elsewhere)], capture_output=True)
        if made.returncode != 0:
            self.skipTest("no junctions here")
        self.store.recover(self.workshop)
        self.assertTrue((elsewhere / ("d" * 32) / "content").is_dir())

    def test_bad_records_are_ignored(self):
        folder = self.store.root / PRIMAL / "100"
        (folder / "content").mkdir(parents=True)
        (folder / "descriptor").write_bytes(b"d")
        for record in ("not json", json.dumps({"id": STRUCT, "version": "100", "sha": "0" * 64, "size": 1,
                                                "keptAt": 1}), json.dumps({"id": PRIMAL, "version": "100"})):
            (folder / mod_store.ENTRY).write_text(record, encoding="utf-8")
            self.assertEqual(self.store.entries(), [])
            self.assertFalse(self.store.has(PRIMAL, "100"))


if __name__ == "__main__":
    unittest.main()
