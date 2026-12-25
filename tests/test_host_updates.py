"""Mods part E: safe updates of the server mods of the worlds this PC hosts (boards 18 and 19).

Real files in temp folders: a fake Steam makes each "download" on the spot and the real staging, swap, receipts
and old-version store do the rest. Nothing runs SteamCMD or ARK, and nothing touches a real ARK folder."""

import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from sharever_connect import host_updates, mod_store
from sharever_connect.ark_worlds import read_record, write_record
from sharever_connect.client_mods import SERVER_RUNNING, ModInfo
from sharever_connect.host_updates import (ASK, AUTO, Choices, HostWorkshop, changes, guard_for, kept_as_installed,
                                           refresh_prepared, roll_back, room_for, space_for, update, world_report)
from sharever_connect.mod_store import GIB, LIMIT
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from tests.test_mod_store import workshop_item

WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
OTHER = "5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PRIMAL, STRUCT = "839162288", "731604991"
TITLES = {PRIMAL: "Primal Fear", STRUCT: "Super Structures"}


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.install = self.root / "hosting"
        (self.install / "server" / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
        self.workshop = HostWorkshop(self.install)
        self.workshop.state.mkdir(parents=True)
        self.cancel = threading.Event()
        self.running = False
        self.steam = {PRIMAL: "200", STRUCT: "7"}
        self.fetched = []
        self.items = 0

        def acquire(number, cancel, report):   # Steam's newest, made on the spot
            self.fetched.append(number)
            return self.workshop._publish(number, self.steam[number], self.item(f"{number}@{self.steam[number]}"),
                                          cancel)
        self.acquire = patch.object(self.workshop, "acquire", side_effect=acquire)
        self.acquire.start()
        self.addCleanup(self.acquire.stop)

    def item(self, payload):
        self.items += 1
        return workshop_item(self.root / "downloads" / str(self.items), payload.encode())

    def put(self, number, version):
        receipt = self.workshop._publish(number, version, self.item(f"{number}@{version}"), self.cancel)
        self.workshop.clean()
        return receipt

    def installed(self, number):
        return (self.workshop.content / number / "Content" / "Test.uasset").read_bytes().decode()

    def details(self):
        return {number: ModInfo(number, TITLES[number], 100 * 1024**2, version, 1766300000)
                for number, version in self.steam.items()}

    def found(self, *numbers):
        return changes(self.workshop, numbers or (PRIMAL, STRUCT), self.details())

    def guard(self, starting=lambda: False):
        return guard_for(lambda: self.running, starting)

    def update(self, found=None, keep_old=True, steps=None, starting=lambda: False):
        changed = []
        update(self.workshop, self.found() if found is None else found, self.cancel,
               (lambda index, item: steps.append(item.id)) if steps is not None else (lambda *_: None),
               guard=self.guard(starting), changed=changed, keep_old=keep_old)
        return changed

    def prepared(self, world_id, *numbers):
        receipts = [read_record(self.workshop._receipt(number)) for number in numbers]
        write_record(self.workshop.state / f"prepared-{world_id}.json",
                     {"version": 1, "plan": {"scope": [world_id, 7, 5], "map": "TheIsland", "branch": "public",
                                             "build": "1", "depot": "2", "order": list(numbers)},
                      "mods": receipts, "checkedAt": 1766000000})


class UpdateTests(Case):
    def test_what_has_a_newer_version_on_steam(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        found = self.found(PRIMAL, STRUCT, "1404697612")   # the last one isn't here: a start gets it
        self.assertEqual([(item.id, item.old, item.new, item.title) for item in found],
                         [(PRIMAL, "100", "200", "Primal Fear")])
        self.assertGreater(found[0].files, 0)
        self.assertIsNotNone(found[0].old_at)

    def test_an_update_keeps_the_old_files_and_notes_the_change(self):
        self.put(PRIMAL, "100")
        steps = []
        self.assertEqual(self.update(steps=steps), [(PRIMAL, "100", "200")])
        self.assertEqual(steps, [PRIMAL])
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertTrue(self.workshop.store.has(PRIMAL, "100"))
        entry = self.workshop.history.get(PRIMAL)
        self.assertEqual((entry["from"], entry["to"], entry["kept"], entry["back"], entry["proven"]),
                         ("100", "200", True, False, False))
        self.assertFalse(self.workshop.intent.exists())
        self.assertEqual(list(self.workshop.state.glob("mod-txn-*")), [], "no job folder is left behind")

    def test_without_keeping_the_old_files_go(self):
        self.put(PRIMAL, "100")
        self.update(keep_old=False)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertEqual(self.workshop.store.entries(), [])
        self.assertFalse(self.workshop.history.get(PRIMAL)["kept"])
        self.assertTrue(self.workshop.keep_old, "the next update keeps old files again")

    def test_nothing_moves_while_a_server_runs(self):
        self.put(PRIMAL, "100")
        self.running = True
        with self.assertRaises(PrepareError) as caught:
            self.update()
        self.assertEqual(str(caught.exception), SERVER_RUNNING)
        self.assertEqual(self.fetched, [])
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")

    def test_a_server_that_starts_during_the_download_stops_the_swap(self):
        self.put(PRIMAL, "100")
        real = self.workshop._publish

        def started_meanwhile(*args):
            self.running = True    # ARK started while Steam downloaded: the guard runs before any file moves
            return real(*args)
        with patch.object(self.workshop, "_publish", side_effect=started_meanwhile), self.assertRaises(PrepareError):
            self.update()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertEqual(read_record(self.workshop._receipt(PRIMAL))["version"], "100")
        self.assertFalse(self.workshop.intent.exists())

    def test_a_start_that_needs_the_files_makes_it_stop_between_mods(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "6")
        self.prepared(WORLD, PRIMAL, STRUCT)
        waiting = iter([False, False, True])
        with patch.object(host_updates, "start_waiting", side_effect=lambda _root: next(waiting, True)):
            changed = []
            with self.assertRaises(PrepareCancelled):
                update(self.workshop, self.found(), self.cancel, lambda *_: None, guard=self.guard(), changed=changed)
        self.assertEqual(changed, [(PRIMAL, "100", "200")])
        self.assertEqual(self.installed(STRUCT), f"{STRUCT}@6", "the second mod waits for the next stop")
        receipt = read_record(self.workshop.state / f"prepared-{WORLD}.json")
        self.assertEqual([item["version"] for item in receipt["mods"]], ["200", "6"])

    def test_a_start_seen_by_connect_stops_it_before_files_move(self):
        self.put(PRIMAL, "100")
        with self.assertRaises(PrepareCancelled):
            self.update(starting=lambda: True)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")

    def test_files_that_fail_their_check_change_nothing(self):
        self.put(PRIMAL, "100")
        real, calls = mod_store.fingerprint, []

        def wrong_after_the_swap(*paths, cancel=None):
            calls.append(paths)
            return "0" * 64 if len(calls) == 2 else real(*paths, cancel=cancel)
        with patch.object(mod_store, "fingerprint", side_effect=wrong_after_the_swap), \
                self.assertRaises(PrepareError):
            self.update()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertEqual(read_record(self.workshop._receipt(PRIMAL))["version"], "100")
        self.assertFalse(self.workshop.intent.exists())
        self.assertEqual(self.workshop.store.entries(), [])
        self.assertIsNone(self.workshop.history.get(PRIMAL))

    def test_a_crash_half_way_is_rolled_back_by_the_next_job(self):
        self.put(PRIMAL, "100")
        real = mod_store.write_record

        def crash(path, data):
            if path == self.workshop._receipt(PRIMAL):
                raise KeyboardInterrupt   # the process dies right after the files moved
            return real(path, data)
        with patch.object(mod_store, "write_record", side_effect=crash), \
                patch.object(self.workshop, "recover"), self.assertRaises(KeyboardInterrupt):
            self.update()
        self.assertTrue(self.workshop.intent.exists(), "the crash left its intent record")
        self.assertEqual(self.update(), [(PRIMAL, "100", "200")])   # tidy() rolled it back first, then updated
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertTrue(self.workshop.store.has(PRIMAL, "100"))
        self.assertFalse(self.workshop.intent.exists())

    def test_roll_back_needs_no_download_and_apply_brings_the_new_one_back_the_same_way(self):
        self.put(PRIMAL, "100")
        self.update()
        fetched = list(self.fetched)
        changed = []
        roll_back(self.workshop, {PRIMAL: "100"}, self.cancel, lambda *_: None, guard=self.guard(), changed=changed)
        self.assertEqual(changed, [(PRIMAL, "200", "100")])
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertTrue(self.workshop.store.has(PRIMAL, "200"), "the newer files are kept in turn")
        entry = self.workshop.history.get(PRIMAL)
        self.assertEqual((entry["from"], entry["to"], entry["back"]), ("200", "100", True))
        self.assertEqual(self.update(), [(PRIMAL, "100", "200")])
        self.assertEqual(self.fetched, fetched, "both ways without Steam")
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")

    def test_a_kept_copy_that_changed_on_disk_is_not_used(self):
        self.put(PRIMAL, "100")
        self.update()
        kept = self.workshop.store.get(PRIMAL, "100")
        (kept.path / "content" / "Content" / "Test.uasset").write_bytes(b"changed")
        with self.assertRaises(PrepareError):
            roll_back(self.workshop, {PRIMAL: "100"}, self.cancel, lambda *_: None, guard=self.guard(), changed=[])
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertFalse(self.workshop.store.has(PRIMAL, "100"))

    def test_the_store_limit_is_never_raised_without_the_host(self):
        self.put(PRIMAL, "100")
        found = self.found(PRIMAL)
        self.assertIsNone(room_for(self.workshop.store, found))
        big = [host_updates.Change(PRIMAL, "Primal Fear", "100", "200", 3 * GIB, None, None, LIMIT + GIB)]
        room = room_for(self.workshop.store, big)
        self.assertEqual((room.needed, room.limit, room.titles), (LIMIT + GIB, LIMIT, ("Primal Fear",)))
        self.assertEqual(room.raise_to, 15 * GIB)
        self.assertEqual(self.workshop.store.limit, LIMIT)

    def test_free_space_for_the_downloads(self):
        self.put(PRIMAL, "100")
        found = self.found(PRIMAL)
        with patch.object(host_updates, "free_space", return_value=("D:", GIB)):
            short = space_for(self.install, self.workshop.store, found)
        self.assertEqual((short.drive, short.free), ("D:", GIB))
        self.assertEqual(short.need, int(100 * 1024**2 * 3.5) + GIB)
        with patch.object(host_updates, "free_space", return_value=("D:", 100 * GIB)):
            self.assertIsNone(space_for(self.install, self.workshop.store, found))


class ReceiptTests(Case):
    def test_prepared_receipts_name_the_new_files_so_the_next_start_is_quick(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        self.prepared(WORLD, PRIMAL, STRUCT)
        self.prepared(OTHER, STRUCT)
        self.update()
        mods = read_record(self.workshop.state / f"prepared-{WORLD}.json")["mods"]
        self.assertEqual(mods, [read_record(self.workshop._receipt(PRIMAL)), read_record(self.workshop._receipt(STRUCT))])
        self.assertEqual(mods[0]["version"], "200")
        self.assertEqual(read_record(self.workshop.state / f"prepared-{OTHER}.json")["mods"][0]["version"], "7")

    def test_a_receipt_whose_other_mods_changed_stays_for_the_start_to_check(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        self.prepared(WORLD, PRIMAL, STRUCT)
        self.put(STRUCT, "8")            # changed outside this receipt meanwhile
        before = read_record(self.workshop.state / f"prepared-{WORLD}.json")
        self.assertEqual(refresh_prepared(self.workshop, [PRIMAL]), [])
        self.assertEqual(read_record(self.workshop.state / f"prepared-{WORLD}.json"), before)

    def test_the_report_for_players_names_the_versions_in_place(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        self.prepared(WORLD, PRIMAL, STRUCT)
        self.update()
        report, scope = world_report(self.install, WORLD)
        self.assertEqual((scope.world_id, scope.revision, scope.epoch), (WORLD, 7, 5))
        self.assertEqual(report["worldId"], WORLD)
        self.assertEqual(report["mods"], [{"id": PRIMAL, "state": "installed", "version": "200"},
                                          {"id": STRUCT, "state": "installed", "version": "7"}])
        self.assertIsNone(world_report(self.install, OTHER))
        self.assertIsNone(world_report(self.install, "not-a-world"))


class ChoiceTests(Case):
    def test_update_between_sessions_is_the_default_and_needs_no_record(self):
        choices = Choices(self.install)
        self.assertEqual(choices.mode(WORLD), AUTO)
        choices.set_mode(WORLD, ASK)
        self.assertEqual(choices.mode(WORLD), ASK)
        choices.set_mode(WORLD, AUTO)
        self.assertEqual(json.loads(choices.path.read_text())["worlds"], {})
        with self.assertRaises(ValueError):
            choices.set_mode("not-a-world", ASK)
        with self.assertRaises(ValueError):
            choices.set_mode(WORLD, "sometimes")

    def test_ask_first_and_held_mods_stay_as_installed_for_every_world_here(self):
        choices = Choices(self.install)
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        self.prepared(OTHER, STRUCT)
        self.assertEqual(kept_as_installed(self.install, WORLD, (PRIMAL,)), frozenset())
        choices.set_mode(WORLD, ASK)
        self.assertEqual(kept_as_installed(self.install, WORLD, (PRIMAL,)), {PRIMAL})
        choices.set_mode(OTHER, ASK)   # the files are shared: another world's Ask first holds its mods here too
        self.assertEqual(kept_as_installed(self.install, WORLD, (PRIMAL,)), {PRIMAL, STRUCT})
        choices.set_mode(WORLD, AUTO)
        choices.set_mode(OTHER, AUTO)
        choices.hold(OTHER, {PRIMAL: "100", "junk": "1"})
        self.assertEqual(choices.held(OTHER), {PRIMAL: "100"})
        self.assertEqual(kept_as_installed(self.install, WORLD, ()), {PRIMAL})
        choices.release([PRIMAL])
        self.assertEqual(kept_as_installed(self.install, WORLD, ()), frozenset())

    def test_a_broken_record_holds_nothing_back(self):
        (self.workshop.state / host_updates.SETTINGS).write_text("{not json", encoding="utf-8")
        self.assertEqual(kept_as_installed(self.install, WORLD, (PRIMAL,)), frozenset())
        self.assertEqual(Choices(self.install).mode(WORLD), AUTO)

    def test_history_is_proven_once_the_world_ran(self):
        self.put(PRIMAL, "100")
        self.update()
        self.workshop.history.prove([PRIMAL, STRUCT])
        self.assertTrue(self.workshop.history.get(PRIMAL)["proven"])

    def test_a_good_run_protects_the_versions_in_place_for_that_world(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        self.workshop.ran_fine(WORLD, [PRIMAL, STRUCT, "1404697612"])   # the last one isn't here
        self.assertEqual(self.workshop.store.protected(), {(PRIMAL, "100"): (WORLD,), (STRUCT, "7"): (WORLD,)})
        self.update(keep_old=False)              # "Update without keeping old files"
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertTrue(self.workshop.store.has(PRIMAL, "100"), "the last known good version stays")
        self.assertTrue(self.workshop.history.get(PRIMAL)["kept"])
        self.workshop.ran_fine(WORLD, [PRIMAL, STRUCT])   # it ran well on 200 too: 100 is an ordinary old version
        self.assertEqual(self.workshop.store.protected(), {(PRIMAL, "200"): (WORLD,), (STRUCT, "7"): (WORLD,)})
        self.assertTrue(self.workshop.history.get(PRIMAL)["proven"])

    def test_room_only_asks_when_the_host_has_a_real_choice(self):
        self.put(PRIMAL, "100")
        self.put(STRUCT, "6")
        self.workshop.ran_fine(WORLD, [PRIMAL])
        protected_only = [host_updates.Change(PRIMAL, "Primal Fear", "100", "200", GIB, None, None, LIMIT + GIB)]
        self.assertIsNone(room_for(self.workshop.store, protected_only), "kept anyway: nothing to ask")
        both = protected_only + [host_updates.Change(STRUCT, "Super Structures", "6", "7", GIB, None, None, GIB)]
        room = room_for(self.workshop.store, both)
        self.assertEqual(room.titles, ("Primal Fear", "Super Structures"))
        self.assertEqual(room.kept_anyway, ("Primal Fear",))
        self.assertEqual(room.needed, LIMIT + 2 * GIB)


class StartKeepsHeldModsTests(unittest.TestCase):
    """A start whose plan changed asks Steam for every mod, except the ones Ask first or a roll back hold."""

    def setUp(self):
        from sharever_connect.ark_studio import StudioEngine
        from sharever_connect.server_preparation import SteamBuild

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = StudioEngine(self.root)
        build = SteamBuild("21291776", "1100426918788335118", 0, 0)
        self.enterContext(patch("sharever_connect.ark_studio.check_install", return_value=self.root / "ARK.exe"))
        self.enterContext(patch("sharever_connect.ark_studio.prepared_build", return_value=build))
        self.enterContext(patch("sharever_connect.ark_studio.install_lock", side_effect=lambda _: nullcontext()))
        self.enterContext(patch("sharever_connect.ark_studio.uses_executable", return_value=False))
        self.enterContext(patch("sharever_connect.ark_studio._require_space"))
        self.installed = {PRIMAL: {"id": PRIMAL, "version": "100", "sha": "f" * 64, "job": "x"},
                          STRUCT: {"id": STRUCT, "version": "7", "sha": "e" * 64, "job": "y"}}
        self.acquire = self.enterContext(patch.object(
            self.engine.workshop, "acquire", side_effect=lambda number, *_: {"id": number, "version": "999"}))
        self.enterContext(patch.object(self.engine.workshop, "installed",
                                       side_effect=lambda number, *_: self.installed.get(number)))

    def preparation(self):
        from sharever_connect.ark_studio_config import Configuration, Scope
        mods = (PRIMAL, STRUCT)
        return Configuration.parse(Scope(WORLD, 7, 5), {
            "game": "ark_se", "mapId": "TheIsland", "hostEpoch": 5, "catalogVersion": 2,
            "launch": {"branch": "public", "flags": []}, "settings": {}, "iniOverrides": "",
            "gameIniOverrides": "", "activeMods": list(mods),
            "mods": [{"id": number, "enabled": True} for number in mods]}).preparation

    def prepare(self):
        return self.engine.prepare(self.preparation(), threading.Event(), lambda _: None, reuse_verified=True)

    def test_the_workshop_keeps_old_versions(self):
        self.assertIsInstance(self.engine.workshop, HostWorkshop)

    def test_update_between_sessions_asks_steam_as_before(self):
        receipt = self.prepare()
        self.assertEqual([call.args[0] for call in self.acquire.call_args_list], [PRIMAL, STRUCT])
        self.assertEqual([item["version"] for item in receipt["mods"]], ["999", "999"])

    def test_a_restart_brings_the_version_steam_has_now_and_asks_only_for_that_mod(self):
        self.prepare()
        self.installed = {PRIMAL: {"id": PRIMAL, "version": "999"}, STRUCT: {"id": STRUCT, "version": "999"}}
        self.acquire.reset_mock()
        self.prepare()
        self.acquire.assert_not_called()          # same plan, and nobody can say what is newest: as it was
        self.engine.newest = lambda numbers: {PRIMAL: "1000", STRUCT: "999"}
        self.acquire.side_effect = lambda number, *_: {"id": number, "version": "1000"}
        receipt = self.prepare()
        self.assertEqual([call.args[0] for call in self.acquire.call_args_list], [PRIMAL])
        self.assertEqual([item["version"] for item in receipt["mods"]], ["1000", "999"])

    def test_the_world_still_starts_when_the_newer_version_doesnt_arrive(self):
        self.prepare()
        self.installed = {PRIMAL: {"id": PRIMAL, "version": "999"}, STRUCT: {"id": STRUCT, "version": "999"}}
        self.engine.newest = lambda numbers: {PRIMAL: "1000", STRUCT: "999"}
        self.acquire.side_effect = PrepareError("Steam is busy")
        self.assertEqual([item["version"] for item in self.prepare()["mods"]], ["999", "999"])
        self.engine.newest = lambda numbers: 1 / 0
        self.assertEqual([item["version"] for item in self.prepare()["mods"]], ["999", "999"])

    def test_a_held_mod_isnt_updated_by_a_restart(self):
        self.prepare()
        self.installed = {PRIMAL: {"id": PRIMAL, "version": "999"}, STRUCT: {"id": STRUCT, "version": "999"}}
        Choices(self.root).set_mode(WORLD, ASK)
        asked = []
        self.engine.newest = lambda numbers: asked.append(numbers) or {PRIMAL: "1000"}
        self.acquire.reset_mock()
        self.prepare()
        self.acquire.assert_not_called()
        self.assertEqual(asked, [])

    def test_ask_first_keeps_every_installed_mod(self):
        Choices(self.root).set_mode(WORLD, ASK)
        receipt = self.prepare()
        self.acquire.assert_not_called()
        self.assertEqual([item["version"] for item in receipt["mods"]], ["100", "7"])

    def test_a_roll_back_holds_its_mod_and_a_missing_mod_still_downloads(self):
        Choices(self.root).hold(OTHER, {PRIMAL: "100"})
        del self.installed[STRUCT]
        receipt = self.prepare()
        self.assertEqual([call.args[0] for call in self.acquire.call_args_list], [STRUCT])
        self.assertEqual([item["version"] for item in receipt["mods"]], ["100", "999"])

    def test_a_held_mod_whose_files_changed_is_downloaded_again(self):
        Choices(self.root).set_mode(WORLD, ASK)
        del self.installed[PRIMAL]   # its files no longer match the receipt
        self.prepare()
        self.assertEqual([call.args[0] for call in self.acquire.call_args_list], [PRIMAL])


if __name__ == "__main__":
    unittest.main()
