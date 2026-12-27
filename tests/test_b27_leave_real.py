"""build27: leaving and deleting with the real save copies. ReplicaSender, HandoverLog and world_saves work in temp
folders here; only the network, sharever.app and ARK are fakes. Each test is one way a leave went out while this PC
still had the only newest save (or could have), or one way a choice of the player got lost."""

import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
import zipfile
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import save_guard, world_handoff, world_saves
from sharever_connect.ark_worlds import World, own_world_directory, write_record
from sharever_connect.components import Dialog
from sharever_connect.handover_log import HandoverLog
from sharever_connect.preparation_io import PrepareError
from sharever_connect.replication import FINAL_GIVE_UP, FINAL_RETRY, ReplicaSender, ReplicaStore
from sharever_connect.save_guard import PendingLeaves
from sharever_connect.social import Crew
from sharever_connect.views import save_first, world_menu
from sharever_connect.views.world_menu import WorldMenu
from tests.test_crew_hosting import run_now
from tests.test_damaged_save import evidence
from tests.test_b27_delete_leave import FakeAccount, FakeSite, FakeWorlds, accepted, row, wait_for

APP = QApplication.instance() or QApplication([])

ONE = "313dd61d-1683-4022-a691-4919f2d121f2"
TWO = "413dd61d-1683-4022-a691-4919f2d121f2"
CREW_ID = "c0ffee00-d9cb-469f-a165-70867728950e"
ANNA = {"deviceId": "dev-anna", "name": "Anna", "connected": True, "mayHost": True}
MAP = b"m" * 1000
WORLD_LEAVE, CREW_LEAVE = ("worlds/leave", {"worldId": ONE}), ("crews/leave", {"crewId": CREW_ID})
FRIENDS = {"worldId": ONE, "name": "Island", "role": "player", "status": "stopped", "ownerName": "Bence"}


def key_of(world_id):
    return uuid.UUID(world_id).hex


class Net:
    """Sharever Network: who is online, and what a PC fetches from this one."""

    def __init__(self):
        self.online, self.offered, self.transfers = [], [], []

    def open_world(self, world_id, held=False):
        return True

    def close_world(self, world_id):
        pass

    def wait_ready(self, world_id, timeout=30, cancelled=None):
        return "ready"

    def members(self, world_id):
        return list(self.online)

    def offer_file(self, world_id, path, to=None):
        package = world_handoff.read_package(Path(path))
        self.offered.append((world_id, package.seq, tuple(to or ())))
        return {"sha256": package.sha256, "size": package.size}

    def status(self):
        return {"transfers": self.transfers}


class Later:
    """Work off the UI thread that ends when the test says so."""

    def __init__(self):
        self.jobs = []

    def __call__(self, work, done):
        self.jobs.append((work, done))
        return True

    def run(self):
        jobs, self.jobs = self.jobs, []
        for work, done in jobs:
            run_now(work, done)
        return len(jobs)


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.install = self.root / "install"
        self.at = 1000.0
        self.net, self.site, self.toasts, self.worlds = Net(), FakeSite(), [], {}
        self.cloud = FakeAccount()
        self.account, self.crews = "account-one", [self.crew_of(ONE)]
        self.retired, self.dropped, self.left = set(), [], []
        self.stopped = evidence(False, "STOPPED")
        self.start_connect()

    @staticmethod
    def crew_of(*worlds):
        return Crew(CREW_ID, "Friday crew", "member", (), tuple((w, f"World {w[0]}") for w in worlds))

    def start_connect(self):
        """Connect starts (again): a new sender, log and list of waiting leaves over the same folders."""
        self.engine = SimpleNamespace(run=None, worlds=self.worlds, web_deleted=lambda world_id: False,
                                      _epoch_retired=lambda world_id, epoch: (world_id, epoch) in self.retired)
        self.sender = ReplicaSender(self.engine, self.net, self.root / "out", run_now, now=lambda: self.at)
        self.log = self.sender.log = HandoverLog(self.root / "handover.json")
        self.crew = SimpleNamespace(engine=self.engine, sender=self.sender, log=self.log, spawn=run_now,
                                    install=lambda: self.install, store=ReplicaStore(self.root / "replicas"),
                                    social=self.cloud)
        self.leaving = self.leaves()

    def leaves(self, **more):
        options = dict(now=lambda: self.at, account=lambda: self.account, crews=lambda: self.crews,
                       on_dropped=lambda entry, why: self.dropped.append(why), on_left=self.left.append)
        return PendingLeaves(self.root / "state" / "pending-leaves.json", lambda: self.crew, self.site.call,
                             **{**options, **more})

    def kept(self):
        return json.loads((self.root / "state" / "pending-leaves.json").read_text(encoding="utf-8"))["leaves"]

    def world(self, world_id=ONE, saved=True, **more):
        world = World(key_of(world_id), "TheIsland", "Island", str(self.install), has_verified_save=saved, studio=True,
                      **{"managed_epoch": 4, **more})
        self.worlds[world.key] = world
        return world

    def save(self, world, data=MAP, reason="pre-stop", **more):
        own_world_directory(world, allow_create=True)
        (world.directory / "TheIsland.ark").write_bytes(data)
        return world_saves.take(world, reason, **more)[0]

    def tick(self, rounds=3, leaves=True):
        for _ in range(rounds):
            self.at += 5
            self.sender.tick(self.stopped)
            self.sender.seed_tick()
            if leaves:
                self.leaving.tick()

    def packed_world(self, world_id=ONE, data=MAP):
        """A world whose newest save is packed and that no other PC has."""
        world = self.world(world_id)
        self.save(world, data)
        self.sender.tick(self.stopped)   # after a (re)start: the packages on disk are read back first
        self.sender.want(world_id)
        self.tick(4)
        self.assertEqual(self.sender.packed[world_id][1], world_saves.last_seq(world))
        return world

    def confirm(self, world_id=ONE, **more):
        """Another PC reported having the newest save made here (``more``: what else sharever.app says about it)."""
        sha256 = self.sender.latest[world_id]["sha256"]
        self.cloud.list_copy(world_id, sha256, **more)
        self.sender.confirmed(world_id, sha256)

    def where(self, world_id=ONE):
        return save_guard.newest(self.crew, world_id)

    def ask_leave(self):
        return self.leaving.add("world", ONE, "Island", "Bence", [(ONE, "Island")])

    def still_in(self):
        self.assertEqual(self.site.calls, [], "the leave went out")


# 1. One decision, and "not known" is never "safe" -------------------------------------------------------------
class Decision(Base):
    def test_a_world_this_pc_never_had_a_save_of_can_be_left_at_once(self):
        self.sender.recovered = True
        self.assertEqual(self.where().state, save_guard.NONE)
        self.ask_leave()
        self.leaving.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_only_a_confirmed_save_counts_as_back(self):
        self.packed_world()
        self.assertEqual(self.where().state, save_guard.HERE)
        self.ask_leave()
        self.net.online = [ANNA]
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.assertEqual(self.net.offered[-1][::2], (ONE, ("dev-anna",)))
        self.still_in()
        self.confirm()
        self.assertEqual(self.where().state, save_guard.BACK)
        self.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.assertFalse(self.left[0]["without"])

    def test_after_a_restart_with_a_package_that_cant_be_read_the_save_is_packed_again(self):
        self.packed_world()
        self.ask_leave()
        self.sender.paths[ONE].write_bytes(b"not a package")
        self.start_connect()
        self.sender.tick(self.stopped)   # reads the packages back, and skips this one
        self.assertNotIn(ONE, self.sender.latest)
        self.assertEqual(self.where().state, save_guard.PACKING)
        self.leaving.tick()
        self.still_in()
        self.tick()
        self.assertEqual(self.where().state, save_guard.HERE)
        self.still_in()

    def test_an_unreadable_package_of_a_world_not_on_this_pc_is_never_counted_as_none(self):
        self.packed_world()
        self.sender.paths[ONE].write_bytes(b"not a package")
        shutil.rmtree(self.install)
        self.worlds.clear()
        self.start_connect()
        self.ask_leave()
        self.tick()
        self.assertEqual(self.where().state, save_guard.UNREADABLE)
        self.still_in()

    def test_nothing_is_known_before_the_packages_are_read_back(self):
        self.packed_world()
        self.ask_leave()
        self.start_connect()
        later = self.sender.spawn = Later()
        self.leaving.tick()
        self.sender.tick(self.stopped)   # reading them right now
        self.assertTrue(self.sender.recovered)
        self.assertEqual(self.where().state, save_guard.PACKING)
        self.leaving.tick()
        self.still_in()
        later.run()
        self.assertEqual(self.where().state, save_guard.HERE)

    def test_a_final_save_that_could_not_be_packed_stays_a_reason_to_wait(self):
        world = self.world()
        self.sender.recovered = True
        self.engine.run = SimpleNamespace(world=world.key)
        self.sender.tick(evidence(True, "PLAYING"))
        self.save(world)
        self.engine.run = None
        key = self.ask_leave()
        with patch.object(world_handoff, "export_package", side_effect=OSError(28, "No space left on device")):
            for _ in range(int(FINAL_GIVE_UP / (FINAL_RETRY + 5)) + 3):
                self.at += FINAL_RETRY
                self.tick(1)
                self.sender.final_pending(ONE)
            self.sender._final_gave_up(ONE)
        self.assertEqual(self.sender.finals, {}, "the sender gave up")
        where = self.where()
        self.assertEqual((where.state, where.can_copy), (save_guard.UNPACKED, True))
        self.assertIn("Check free space", where.why)
        self.still_in()
        self.assertTrue(self.leaving.needs_player(key))
        self.assertEqual(self.leaving.words(key)[0], save_guard.STUCK_LINE)
        self.at += save_guard.LOOK_EVERY
        self.tick()   # there is room again: it is packed after all, and has to go back
        self.assertEqual(self.where().state, save_guard.HERE)
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.assertFalse(self.leaving.needs_player(key))
        self.still_in()

    def test_a_newest_save_held_as_damaged_looking_is_never_left_behind_silently(self):
        world = self.packed_world()
        self.confirm()   # the crew has the one before
        self.save(world, b"x", held=True)
        self.ask_leave()
        self.tick()
        where = self.where()
        self.assertEqual((where.state, where.can_copy), (save_guard.HELD, True))
        self.still_in()

    def test_a_held_world_is_known_from_its_files_after_a_restart_too(self):
        world = self.packed_world()
        self.confirm()
        self.save(world, b"x", held=True)
        self.ask_leave()
        self.start_connect()
        self.tick()
        self.assertEqual(self.where().state, save_guard.HELD)
        self.still_in()

    def test_going_back_to_a_save_makes_a_newest_save_that_has_to_go_back(self):
        world = self.packed_world()
        self.confirm()
        self.ask_leave()
        self.save(world, MAP + b"gone back", reason="go-back")   # what Go back to this save keeps
        self.leaving.tick()
        self.still_in()
        self.assertEqual(self.where().state, save_guard.PACKING)
        self.tick()
        self.assertEqual(self.sender.packed[ONE], (4, world_saves.last_seq(world)))
        self.assertEqual(self.where().state, save_guard.HERE)
        self.still_in()

    def test_a_newer_copy_that_cant_be_read_never_hides_behind_an_older_one(self):
        world = self.packed_world()
        self.confirm()
        newest = self.save(world, MAP + b"newer")
        (newest.path / world_saves.MANIFEST).write_text("{broken", encoding="utf-8")
        self.ask_leave()
        self.tick()
        where = self.where()
        self.assertEqual((where.state, where.can_copy), (save_guard.UNREADABLE, False))
        with self.assertRaises(save_guard.CopyFailed):
            save_guard.keep_copy(self.crew, ONE, "Island", self.root)
        self.still_in()

    def test_a_folder_that_cant_be_read_is_not_an_empty_one(self):
        self.packed_world()
        self.confirm()
        self.ask_leave()
        with patch.object(world_saves, "snapshots", side_effect=PrepareError("no")):
            self.tick()
            self.assertEqual(self.where().state, save_guard.UNREADABLE)
            self.assertEqual(self.where().mark, "", "no choice can be kept for a save nobody can name")
        self.still_in()

    def test_files_ark_wrote_after_the_newest_copy_count_as_the_newest_save(self):
        world = self.packed_world()
        self.confirm()
        (world.directory / "TheIsland.ark").write_bytes(MAP + b"played on, then the power went")
        self.ask_leave()
        self.tick()
        where = self.where()
        self.assertEqual((where.state, where.why), (save_guard.UNPACKED, save_guard.NOT_COPIED))
        self.still_in()
        copy = save_guard.keep_copy(self.crew, ONE, "Island", self.root)
        with zipfile.ZipFile(copy) as archive:
            self.assertEqual(archive.read("saves/TheIsland.ark"), MAP + b"played on, then the power went")

    def test_a_world_whose_drive_is_gone_waits(self):
        world = self.world()
        self.sender.recovered = True
        self.assertFalse(world.directory.exists())
        self.ask_leave()
        self.tick()
        self.assertEqual(self.where().why, save_guard.CANT_FIND)
        self.still_in()

    def test_a_package_file_nobody_counted_is_a_reason_to_wait(self):
        self.packed_world()
        self.confirm()
        path = self.sender.paths[ONE]
        path.with_name(path.name.replace("-e4-", "-e9-")).write_bytes(b"newer package")
        self.ask_leave()
        self.tick()
        self.assertEqual(self.where().state, save_guard.UNREADABLE)
        self.still_in()

    def test_an_older_host_epoch_is_packed_again_for_this_one(self):
        self.packed_world()
        self.confirm()
        self.world(managed_epoch=5)
        self.ask_leave()
        self.leaving.tick()
        self.still_in()
        self.tick()
        self.assertEqual(self.sender.packed[ONE][0], 5)

    def test_a_world_another_pc_hosts_now_can_be_left_at_once_when_it_went_on_from_this_save(self):
        self.packed_world()
        self.confirm()
        self.retired.add((ONE, 4))
        self.assertEqual(self.where().state, save_guard.ELSEWHERE)
        self.ask_leave()
        self.leaving.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_a_save_another_pc_sent_here_can_be_left_while_someone_else_has_the_newest(self):
        world = self.world(managed_epoch=None)
        self.save(world, reason="handoff")
        self.sender.recovered = True
        self.assertEqual(self.where().state, save_guard.UNSURE)
        self.cloud.list_copy(ONE, "a" * 64, role="source", ownedByYou=False)
        self.crew.__dict__.pop("copies_listed")
        self.assertTrue(self.where().safe)
        (world.directory / "TheIsland.ark").write_bytes(MAP + b"played on")
        self.assertFalse(self.where().safe)

    def test_a_world_under_recently_deleted_still_counts(self):
        world = self.world()
        self.save(world)
        self.worlds.clear()
        write_record(self.install / "worlds" / world.key / "deleted.json", {
            "version": 1, "world": asdict(world), "deleted_at": "2026-12-20T10:00:00Z", "seq": 1})
        self.sender.recovered = True
        self.ask_leave()
        self.tick()
        where = self.where()
        self.assertEqual((where.why, where.can_copy), (save_guard.REMOVED, True))
        self.still_in()

    def test_hosting_that_isnt_up_knows_nothing(self):
        self.assertTrue(save_guard.must_go_back(None, ONE))
        self.crew = None
        self.ask_leave()
        self.leaving.tick()
        self.still_in()


# The way out of a save that can't go back -------------------------------------------------------------------
class WayOut(Base):
    def setUp(self):
        super().setUp()
        self.held = self.packed_world()
        self.save(self.held, b"x", held=True)

    def run_leave(self, drive):
        page = SimpleNamespace(
            view=None, card=SimpleNamespace(inspect=("x", "", "")), source=lambda: ("web", FRIENDS),
            worlds_view=lambda: None, window=lambda: None,
            ctx=SimpleNamespace(social=self.site, toast=lambda *a: self.toasts.append(a), crew=self.crew,
                                leaving=self.leaving, open_view=lambda *a: None))

        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            drive(dialog)
            return accepted(dialog)

        with patch.object(world_menu.LeaveDialog, "exec", exec_), patch.object(save_first.DecideDialog, "exec", exec_):
            WorldMenu(page).run("leave")

    def keep(self, dialog):
        folder = self.root / "copies"   # made when it is needed
        with patch.object(save_first, "copies_folder", lambda: folder):
            dialog.confirm_button.click()
        self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
        return folder

    def test_one_press_keeps_a_copy_and_leaves(self):
        def drive(dialog):
            dialog.guard.look()
            self.assertEqual(dialog.guard.warning.text(), "This PC may have the only copy of the newest save of Island. "
                             "The saves on this PC stay here.")
            self.assertIn(save_guard.LOOKS_DAMAGED, dialog.guard.status.text())
            self.assertEqual(row(dialog),
                             [save_first.STAY, save_first.WITHOUT_LEAVE, save_first.KEEP_LEAVE])
            folder = self.keep(dialog)
            self.copy, = folder.glob("*.zip")

        self.run_leave(drive)
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.assertIn(("Copy kept and checked", str(self.copy), "success"), self.toasts)
        self.assertTrue(world_saves.snapshots(self.held), "the save stays on this PC")

    def test_leave_without_a_copy_asks_nothing_more(self):
        def drive(dialog):
            dialog.guard.look()
            dialog.without_button.click()
            self.save(self.held, b"yy", held=True)   # even when another save comes right then

        self.run_leave(drive)
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.assertFalse((self.root / "copies").exists())
        self.assertTrue(world_saves.snapshots(self.held), "the save stays on this PC")

    def test_a_copy_that_cant_be_written_offers_another_folder(self):
        def drive(dialog):
            dialog.guard.look()
            (self.root / "copies").write_bytes(b"a file is in the way")
            self.keep(dialog)
            self.assertIn("No copy was kept", dialog.guard.status.text())
            self.assertEqual(dialog.confirm_button.text(), save_first.OTHER_FOLDER)
            self.assertTrue(dialog.without_button.isEnabled())
            other = self.root / "other"
            with patch.object(save_first, "pick_folder", lambda parent: str(other)):
                dialog.confirm_button.click()
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
            self.assertEqual(len(list(other.glob("*.zip"))), 1)

        self.run_leave(drive)
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_a_save_made_while_the_dialog_closes_is_asked_about(self):
        shown = []

        def drive(dialog):
            shown.append(dialog)
            dialog.guard.look()
            if len(shown) == 1:
                self.keep(dialog)
                self.save(self.held, b"yy", held=True)

        self.run_leave(drive)
        self.still_in()
        self.assertEqual((len(shown), len(self.leaving.entries)), (2, 0), "asked again, about the new save")

    def test_it_never_happens_by_itself_and_the_waiting_leave_offers_the_choice(self):
        key = self.ask_leave()
        for _ in range(200):
            self.at += 3600
            self.leaving.tick()
        self.still_in()
        self.assertTrue(self.leaving.needs_player(key))

        def stays_open(dialog):
            self.assertIsInstance(dialog, save_first.DecideDialog)
            dialog.guard.look()
            self.assertEqual(row(dialog),
                             [save_first.STAY_WORLD, save_first.WITHOUT_LEAVE, save_first.KEEP_LEAVE])
            self.keep(dialog)

        self.run_leave(stays_open)
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.assertTrue(self.left[0]["without"], "the player hears it went without its save")

    def test_a_choice_kept_on_disk_holds_for_that_save_only(self):
        key = self.ask_leave()
        self.site.errors["worlds/leave"] = ["Connect couldn’t reach Sharever."]
        self.leaving.leave_without(key, {ONE: self.where()})
        self.assertEqual(len(self.site.calls), 1)
        self.site.calls.clear()
        self.save(self.held, b"yy", held=True)   # a newer one came before the next try
        self.start_connect()
        for _ in range(4):
            self.at += save_guard.BACKOFF[-1]
            self.tick(1)
        self.still_in()

    def test_a_save_that_can_be_sent_is_left_behind_only_when_the_player_says_so(self):
        key = self.ask_leave()
        self.leaving.leave_without(key, {ONE: self.where()})   # said about the held save
        self.site.calls.clear()
        world_saves.set_held(self.held, world_saves.last_seq(self.held), False)
        self.sender.release(self.held.key)
        self.tick()
        where = self.where()
        self.assertEqual(where.state, save_guard.HERE)
        key = self.ask_leave()
        self.tick()
        self.still_in()
        self.leaving.leave_without(key, {ONE: where})
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.assertTrue(self.left[-1]["without"])
        self.assertTrue(world_saves.snapshots(self.held), "the save stays on this PC")


# 2. Every world counts ------------------------------------------------------------------------------------------
class EveryWorld(Base):
    def ask_crew(self, *worlds):
        return self.leaving.add("crew", CREW_ID, "Friday crew", "", [(w, "") for w in worlds])

    def test_a_crew_world_hosted_after_the_leave_was_asked_for_goes_back_too(self):
        self.packed_world(ONE)
        self.ask_crew(ONE)
        self.packed_world(TWO, MAP + b"two")
        self.crews = [self.crew_of(ONE, TWO)]
        self.confirm(ONE)
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.still_in()
        self.confirm(TWO)
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.assertEqual(self.site.calls, [CREW_LEAVE])

    def test_a_crew_leave_waits_while_the_crews_worlds_arent_known(self):
        self.sender.recovered = True
        key, self.crews = self.ask_crew(ONE), None
        self.tick()
        self.still_in()
        self.assertEqual(self.leaving.state(key), ("packing", save_guard.LIST_UNKNOWN))
        self.crews = [self.crew_of(ONE)]
        self.tick()
        self.assertEqual(self.site.calls, [CREW_LEAVE])

    def test_a_world_the_crew_lost_meanwhile_still_counts(self):
        self.packed_world(ONE)
        self.ask_crew(ONE)
        self.crews = [self.crew_of()]
        self.tick()
        self.still_in()

    def test_a_crew_this_account_isnt_in_anymore_is_dropped(self):
        self.sender.recovered = True
        self.ask_crew(ONE)
        self.crews = []
        self.tick()
        self.still_in()
        self.assertEqual((self.leaving.entries, self.dropped), ({}, [save_guard.NOT_LISTED_CREW]))

    def write(self, **changes):
        entry = {"kind": "world", "id": ONE, "name": "Island", "owner": "Bence", "worlds": [{"worldId": ONE}],
                 "account": "account-one", **changes}
        path = self.root / "state" / "pending-leaves.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"version": 1, "leaves": [entry]}), encoding="utf-8")
        self.leaving = self.leaves()

    def test_a_world_entry_without_worlds_still_counts_its_own(self):
        self.packed_world()
        self.write(worlds=[])
        self.tick()
        self.assertEqual(len(self.leaving.entries), 1)
        self.still_in()

    def test_malformed_entries_are_dropped_and_nothing_is_left(self):
        self.sender.recovered = True
        for wrong in ({"id": "not an id"}, {"id": 5}, {"worlds": "x"}, {"worlds": None}, {"worlds": [ONE]},
                      {"worlds": [{"worldId": "x"}]}, {"kind": "all"}):
            self.write(**wrong)
            self.assertEqual(self.leaving.entries, {}, wrong)
            self.tick()
        self.still_in()

    def test_two_worlds_one_stuck_the_other_goes_back_meanwhile(self):
        one, _two = self.packed_world(ONE), self.packed_world(TWO, MAP + b"two")
        self.save(one, b"x", held=True)
        self.crews, self.net.online = [self.crew_of(ONE, TWO)], [ANNA]
        key = self.ask_crew(ONE, TWO)
        self.tick()
        self.assertIn((TWO, ("dev-anna",)), [item[::2] for item in self.net.offered])
        self.confirm(TWO)
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.still_in()
        self.assertTrue(self.leaving.needs_player(key))


# 3. Stay is on disk before it is called done -------------------------------------------------------------------
class Writing(Base):
    def test_a_failed_write_is_said_tried_again_and_then_confirmed(self):
        self.packed_world()
        key, told = self.ask_leave(), []
        with patch.object(save_guard.os, "replace", side_effect=PermissionError("in use")):
            self.assertTrue(self.leaving.cancel(key, told.append))
            self.assertEqual(told, [False])
            self.assertTrue(self.leaving.unwritten)
            self.assertEqual(len(self.kept()), 1, "a restart now would bring the leave back")
            self.at += save_guard.WRITE_EVERY
            self.leaving.tick()
            self.assertEqual(told, [False], "said once")
        self.at += save_guard.WRITE_EVERY
        self.leaving.tick()
        self.assertEqual((told, self.kept(), self.leaving.unwritten), ([False, True], [], False))

    def test_stay_is_confirmed_only_once_it_is_on_disk(self):
        self.packed_world()
        later = Later()
        self.leaving = self.leaves(spawn=later)
        key = self.ask_leave()
        later.run()
        ctx = SimpleNamespace(leaving=self.leaving, crew=self.crew, toast=lambda *a: self.toasts.append(a))
        with patch.object(save_first.DecideDialog, "exec", lambda d: d.cancel_button.click() or accepted(d)):
            self.assertTrue(save_first.stay(None, ctx, key, "Island", save_first.STAY_WORLD))
        self.assertEqual((self.toasts, len(self.kept())), ([], 1))
        with patch.object(save_guard.os, "replace", side_effect=PermissionError("in use")):
            later.run()
        self.assertEqual(self.toasts[-1][0], "Your choice isn’t saved yet")
        self.at += save_guard.WRITE_EVERY
        self.leaving.tick()
        later.run()
        self.assertEqual((self.toasts[-1][0], self.kept()), ("You’re staying", []))

    def test_closing_writes_what_isnt_on_disk_yet(self):
        self.packed_world()
        later = Later()
        self.leaving = self.leaves(spawn=later)
        key = self.ask_leave()
        later.run()
        self.leaving.cancel(key)
        self.assertEqual(len(self.kept()), 1)
        self.assertTrue(self.leaving.close())
        self.assertEqual(self.kept(), [])
        later.run()   # the write that was still waiting ends after it, and changes nothing
        self.assertEqual(self.kept(), [])
        self.leaving = self.leaves(spawn=later)
        self.leaving.cancel(self.ask_leave())   # Stay right after: the write with the leave in it hasn't run yet
        self.leaving.close()
        later.run()
        self.assertEqual(self.kept(), [], "an older list never replaces a newer one")
        self.start_connect()
        self.assertEqual(self.leaving.entries, {})

    def test_closing_connect_writes_it_even_when_another_part_fails_to_close(self):
        from sharever_connect.command_qt import CommandJobs
        self.packed_world()
        self.leaving = self.leaves(spawn=Later())
        self.ask_leave()

        class Bad:
            def __getattr__(self, name):
                raise RuntimeError(name)

        jobs = SimpleNamespace(leaving=self.leaving, shut=False, timer=SimpleNamespace(stop=lambda: None), worker=Bad())
        with self.assertRaises(RuntimeError):
            CommandJobs.close(jobs)
        self.assertEqual(len(self.kept()), 1)

    def test_closing_never_waits_for_long(self):
        self.packed_world()
        self.leaving = self.leaves(spawn=Later())
        self.ask_leave()
        self.leaving._lock.acquire()
        self.assertFalse(self.leaving.close(wait=0.05))

    def test_no_leave_goes_out_once_connect_closes(self):
        self.sender.recovered = True
        self.ask_leave()
        self.leaving.close()
        self.leaving.tick()
        self.still_in()


# 4. A leave belongs to its account --------------------------------------------------------------------------------
class Accounts(Base):
    def test_another_account_never_leaves_with_it(self):
        self.sender.recovered = True
        self.ask_leave()
        self.account = None   # signed out: it waits
        self.tick()
        self.start_connect()
        self.tick()
        self.still_in()
        self.assertEqual(len(self.kept()), 1)
        self.account = "account-two"
        self.assertEqual(self.leaving.for_world(ONE), (None, None), "and doesn't see it")
        self.tick()
        self.still_in()
        self.assertEqual(self.kept(), [], "that sign-in never comes back, so its leave is forgotten")
        self.account = "account-one"
        self.tick()
        self.still_in()

    def test_the_account_changes_while_the_saves_are_looked_up(self):
        self.sender.recovered = True
        later = self.crew.spawn = Later()
        self.ask_leave()
        self.leaving.tick()
        self.account = "account-two"
        self.assertEqual(later.run(), 1)
        self.still_in()

    def test_two_accounts_each_keep_their_own(self):
        self.packed_world()
        first = self.ask_leave()
        self.account = "account-two"
        second = self.ask_leave()
        self.assertNotEqual(first, second)
        self.leaving.cancel(second)
        self.assertEqual([entry["account"] for entry in self.kept()], ["account-one"])

    def test_an_entry_without_an_account_waits_for_the_player(self):
        self.sender.recovered = True
        path = self.root / "state" / "pending-leaves.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"version": 1, "leaves": [
            {"kind": "world", "id": ONE, "name": "Island", "owner": "Bence", "worlds": [{"worldId": ONE}]}]}),
            encoding="utf-8")
        self.leaving = self.leaves()
        self.tick()
        self.still_in()
        key, _entry = self.leaving.for_world(ONE)
        self.assertEqual(self.leaving.words(key)[0], save_guard.CONFIRM_LINE)
        ctx = SimpleNamespace(leaving=self.leaving, crew=self.crew, toast=lambda *a: self.toasts.append(a))

        def keep_leaving(dialog):
            dialog.go_on.click()
            return Dialog.DialogCode.Rejected

        with patch.object(save_first.StayDialog, "exec", keep_leaving):
            save_first.stay(None, ctx, key, "Island", save_first.STAY_WORLD)
        self.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_the_account_is_never_logged(self):
        self.packed_world()
        with self.assertLogs("sharever_connect", "DEBUG") as logs:
            self.ask_leave()
            self.site.errors["worlds/leave"] = ["no"]
            self.confirm()
            self.tick()
            self.leaving._drop(*next(iter(self.leaving.entries.items())), "x")
        self.assertNotIn("account-one", "\n".join(logs.output))


# 5, 7, 8 and 9 -----------------------------------------------------------------------------------------------------
class Sending(Base):
    def test_a_package_that_disappears_during_the_send_isnt_confirmed(self):
        self.packed_world()
        self.net.online = [ANNA]
        self.assertEqual(self.sender.send_to(ONE, ["dev-anna"], ["Anna"]) if self.sender.sending(ONE) is None else "", "")
        self.sender.seed_tick()
        self.assertIn(save_guard.send_progress(self.crew, ONE)[0], ("sending", "sent"))
        self.sender.paths[ONE].unlink()
        self.sender.seed_tick()
        self.assertEqual(save_guard.send_progress(self.crew, ONE), ("stopped", save_guard.SEND_STOPPED))
        self.sender.latest.pop(ONE)
        self.assertEqual(save_guard.send_progress(self.crew, ONE)[0], "stopped")

    def test_a_confirm_of_an_older_save_isnt_one_of_this_save(self):
        world = self.packed_world()
        self.confirm()
        self.assertEqual(save_guard.send_progress(self.crew, ONE)[0], "confirmed")
        before = (self.root / "handover.json").read_bytes()
        self.save(world, MAP + b"newer")
        self.sender.want(ONE)
        self.tick()
        self.assertNotEqual(save_guard.send_progress(self.crew, ONE)[0], "confirmed")
        # Connect ended before the log was written: it still tells of the older save, the package is the newer one.
        (self.root / "handover.json").write_bytes(before)
        self.start_connect()
        self.sender.tick(self.stopped)
        self.assertEqual(self.sender.packed[ONE][1], world_saves.last_seq(world))
        self.assertIn("confirmed", [step["step"] for step in self.log.steps(ONE)])
        self.assertNotEqual(save_guard.send_progress(self.crew, ONE)[0], "confirmed")
        self.assertEqual(self.where().state, save_guard.HERE)

    def test_a_save_that_arrives_while_waiting_goes_back_too(self):
        world = self.packed_world()
        self.net.online = [ANNA]
        self.ask_leave()
        self.tick()
        self.save(world, MAP + b"newer")   # saved again while the older one was on its way
        self.confirm()
        self.tick()
        self.still_in()
        self.assertEqual(self.sender.packed[ONE][1], world_saves.last_seq(world))
        self.confirm()
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_a_leave_refused_for_good_is_dropped_and_said(self):
        self.sender.recovered = True
        for code in ("not_found", "forbidden", "invalid_request"):
            self.dropped.clear()
            asked = []
            self.leaving = self.leaves()
            self.leaving.call = lambda path, body, then, code=code: asked.append(path) or then(None, "No.", code)
            self.ask_leave()
            for _ in range(5):
                self.at += save_guard.BACKOFF[-1]
                self.leaving.tick()
            self.assertEqual((len(asked), self.leaving.entries, self.kept()), (1, {}, []))
            self.assertEqual(self.dropped, [save_guard.FOR_GOOD[code]])

    def test_a_slow_upload_isnt_a_failed_one(self):
        self.packed_world()
        self.net.online = [ANNA]
        key = self.ask_leave()
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.assertEqual(self.leaving.state(key)[0], "sending")
        self.net.transfers = [{"direction": "send", "state": "sending", "sha256": self.sender.latest[ONE]["sha256"]}]
        for _ in range(10):
            self.at += save_guard.CONFIRM_WAIT / 2
            self.leaving.tick()
        self.assertEqual(self.leaving.state(key), ("sending", ""))
        self.net.transfers = []
        self.at += save_guard.CONFIRM_WAIT + 1
        self.leaving.tick()
        self.assertEqual(self.leaving.state(key), ("waiting", save_guard.NOT_CONFIRMED))

    def test_a_tick_reads_no_disk_on_the_ui_thread(self):
        self.packed_world()
        self.ask_leave()
        used, threads = [], []
        main = threading.get_ident()
        real = save_guard.newest

        def on_a_thread(work, done):
            box = []
            worker = threading.Thread(target=lambda: run_now(work, lambda *found: box.append(found)))
            worker.start()
            worker.join()
            done(*box[0])
            return True

        self.crew.spawn = on_a_thread
        ask = self.sender.package_for
        self.sender.package_for = lambda *a: used.append(threading.get_ident()) or ask(*a)
        with patch.object(save_guard, "newest", lambda *a: threads.append(threading.get_ident()) or real(*a)):
            self.at += save_guard.LOOK_EVERY
            self.leaving.tick()
        self.assertTrue(threads and used)
        self.assertNotIn(main, threads + used)

    def test_an_answer_that_was_overtaken_is_never_used(self):
        world = self.packed_world()
        self.confirm()
        later = self.crew.spawn = Later()
        self.ask_leave()
        self.leaving.tick()
        (work, done), = later.jobs
        later.jobs = []
        found = work()
        self.assertTrue(found[ONE].safe, "it was, when the disk was read")
        self.engine.run = SimpleNamespace(world=world.key)   # it starts here before the answer arrives
        done(found, None)
        later.run()
        self.still_in()


# 6. Delete right after Save and stop ---------------------------------------------------------------------------------
class DeleteAfterStop(Base):
    def run_delete(self, drive):
        self.deleted = []
        ctx = SimpleNamespace(crew=self.crew, toast=lambda *a: self.toasts.append(a), hosting=SimpleNamespace(
            busy=False, active=lambda: False, delete_world=lambda key: self.deleted.append(key) or True))
        from sharever_connect.views.worlds import DeleteWorldDialog

        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            drive(dialog)
            return accepted(dialog)

        with patch.object(DeleteWorldDialog, "exec", exec_):
            FakeWorlds(ctx).delete_world(self.worlds[key_of(ONE)])

    def test_it_says_the_save_is_still_being_packed_and_goes_on_once_it_is(self):
        self.packed_world()
        self.confirm()
        self.save(self.worlds[key_of(ONE)], MAP + b"the last hour")
        folder = self.root / "copies"
        folder.mkdir()

        def drive(dialog):
            dialog.guard.look()
            self.assertIn("Still packing the newest save", dialog.guard.status.text())
            self.assertFalse(dialog.first_button.isEnabled())
            self.assertTrue(dialog.confirm_button.isEnabled())
            self.assertEqual(dialog.confirm_button.text(), "Delete anyway")
            early = save_guard.keep_copy(self.crew, ONE, "Island", folder)   # never the older save as if it were this
            with zipfile.ZipFile(early) as archive:
                self.assertIn(MAP + b"the last hour", [archive.read(name) for name in archive.namelist()])
            early.unlink()
            self.tick(leaves=False)
            dialog.guard.poll()
            self.assertEqual(dialog.guard.state, "offline")
            self.assertEqual(dialog.first_button.text(), save_first.KEEP_WORDS)
            self.assertTrue(dialog.first_button.isEnabled())
            with patch.object(save_first, "pick_folder", lambda parent: str(folder)):
                dialog.first_button.click()
            self.assertTrue(dialog.confirm_button.isEnabled())
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))

        self.run_delete(drive)
        self.assertEqual(self.deleted, [key_of(ONE)])
        copy, = folder.glob("*.zip")
        with zipfile.ZipFile(copy) as archive:
            name = next(item for item in archive.namelist() if item.endswith("TheIsland.ark"))
            self.assertEqual(archive.read(name), MAP + b"the last hour")

    def test_the_account_delete_uses_the_same_decision(self):
        self.packed_world()
        self.confirm()
        self.save(self.worlds[key_of(ONE)], MAP + b"the last hour")
        page = SimpleNamespace(source=lambda: ("web", {**FRIENDS, "role": "owner", "ownerName": None}), view=None,
                               worlds_view=lambda: None, window=lambda: None, card=SimpleNamespace(inspect=("x", "", "")),
                               ctx=SimpleNamespace(social=self.site, crew=self.crew, open_view=lambda *a: None,
                                                   toast=lambda *a: self.toasts.append(a)))
        seen = []

        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            dialog.guard.look()
            seen.append(dialog.guard.state)
            return Dialog.DialogCode.Rejected

        with patch.object(world_menu.DeleteWebDialog, "exec", exec_):
            WorldMenu(page).run("delete")
        self.assertEqual(seen, ["packing"])


# The crews and the account as the app gives them ---------------------------------------------------------------------
class CrewPage(Base):
    def leave(self, whole):
        from tests.test_b27_delete_leave import FakeFriends
        self.sender.recovered = True
        view = FakeFriends(SimpleNamespace(crew=self.crew, leaving=self.leaving, toast=lambda *a: None))
        view.feed.social = SimpleNamespace(crews_whole=whole)
        def exec_(dialog):
            self.said = dialog.detail.text()
            dialog.accept()
            return accepted(dialog)

        with patch.object(save_first.LeaveCrewDialog, "exec", exec_):
            view.leave(self.crew_of(ONE))
        self.view = view
        return view.left

    def test_a_crew_with_a_world_connect_couldnt_read_says_so(self):
        self.assertEqual(self.leave(False), [CREW_ID])
        self.assertIn("can’t check all of its saves", self.said)

    def test_a_crew_with_nothing_of_it_here_is_left_in_one_press_with_undo(self):
        self.assertEqual(self.leave(True), [], "Undo first (0.5.6)")
        self.view.later.flush()
        self.assertEqual(self.view.left, [CREW_ID])


class Wiring(unittest.TestCase):
    def setUp(self):
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import FakeSocialClient, session
        self.client, self.at = FakeSocialClient(), 1000.0
        self.session = session()
        self.session.device_id = "device-one"
        self.social = SocialModel(self.client, self.session, now=lambda: self.at)
        self.addCleanup(self.social.close)

    def settle(self):
        self.assertTrue(wait_for(lambda: not self.social.busy))

    def read(self):
        self.social.refresh(force=True)
        self.settle()

    def test_the_crews_are_known_only_fresh_whole_and_for_this_account(self):
        from sharever_connect.social import CrewList
        from sharever_connect.social_qt import CREWS_FRESH
        self.assertIsNone(self.social.known_crews(), "not read yet")
        self.read()
        self.assertEqual(self.social.known_crews(), self.client.crew_list)
        self.at += CREWS_FRESH + 1
        self.assertIsNone(self.social.known_crews(), "too old")
        self.read()
        self.session.device_id = "device-two"
        self.assertIsNone(self.social.known_crews(), "another account's")
        self.session.device_id = "device-one"
        self.assertIsNotNone(self.social.known_crews())
        self.client.crew_list = CrewList(self.client.crew_list)
        self.client.crew_list.whole = False   # a world of it couldn't be read
        self.read()
        self.assertIsNone(self.social.known_crews())
        self.assertTrue(self.social.crews, "the Friends page still shows them")

    def test_an_answer_with_an_unreadable_world_is_not_whole(self):
        import io
        from sharever_connect.social import SocialClient
        crew = {"crewId": CREW_ID, "name": "Friday crew", "role": "member", "members": [],
                "worlds": [{"worldId": ONE, "name": "Island"}]}

        class Answer(io.BytesIO):
            status = 200

        def client(doc):
            return SocialClient("https://example.test", lambda: "token",
                                lambda request, timeout: Answer(json.dumps(doc).encode("utf-8")))

        self.assertTrue(client({"crews": [crew]}).crews().whole)
        odd = client({"crews": [{**crew, "worlds": [*crew["worlds"], {"worldId": 5}]}]}).crews()
        self.assertEqual((odd.whole, len(odd[0].worlds)), (False, 1))

    def test_a_leave_isnt_sent_once_another_account_is_signed_in(self):
        from sharever_connect.command_qt import CommandJobs
        device = SimpleNamespace(device_id="device-one")
        jobs = SimpleNamespace(worker=SimpleNamespace(device=device),
                               window=SimpleNamespace(ctx=SimpleNamespace(social=self.social)))
        jobs._account = lambda: CommandJobs._account(jobs)
        gate, answers = threading.Event(), []
        self.social.worker.submit(gate.wait)   # the worker is busy when the leave is asked for
        CommandJobs._leave_call(jobs, "crews/leave", {"crewId": CREW_ID}, lambda *answer: answers.append(answer))
        device.device_id = "device-two"
        gate.set()
        self.settle()
        self.assertEqual([call for call in self.client.calls if "crews/leave" in call], [])
        self.assertEqual(answers[0][2], "not_asked")
        device.device_id = None
        self.assertIs(CommandJobs._leave_call(jobs, "crews/leave", {"crewId": CREW_ID}, answers.append), False)
        device.device_id = "device-one"
        CommandJobs._leave_call(jobs, "crews/leave", {"crewId": CREW_ID}, lambda *answer: answers.append(answer))
        self.settle()
        self.assertEqual(len([call for call in self.client.calls if "crews/leave" in call]), 1)


if __name__ == "__main__":
    unittest.main()
