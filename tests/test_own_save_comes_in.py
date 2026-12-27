"""The world's folder is gone and this PC keeps only the save it packed as host: Start here brings that one in.

The state of the friend's PC on 26 December, one step on: the record names a server folder that is gone (C:), the
server files are on D: now, where an old copy of the world may lie (follow_folder and note_web_world leave it
alone), and the newest save is this PC's own package under replicas-out.

* sharever.app names that package the latest save: it comes in before the claim, the old copy is kept first.
* sharever.app names no save (its list is empty: the report of that package never arrived): the claim of the PC
  that hosted last is accepted all the same, and the start went on "from what is here", which is nothing. It was
  refused, and so was every later one. After sharever.app's yes the own package comes in now.
* Never before the yes, and never over a save this PC has in the world's folder.
"""

import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import replication, world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.crew_hosting import CrewHosting
from sharever_connect.handover import MemoryTransport
from sharever_connect.replication import ReplicaSender, ReplicaStore

WORLD_ID = "313dd61d-1683-4022-a691-4919f2d121f2"
KEY = uuid.UUID(WORLD_ID).hex
STOPPED = SimpleNamespace(process_running=False, phase=Phase.STOPPED)
OLD, NEW = b"map-1" * 1000, b"map-2" * 1000


class Protection:
    def protect(self, data):
        return data[::-1]

    def unprotect(self, data):
        return data[::-1]


def run_now(work, done):
    try:
        result, error = work(), None
    except Exception as failure:   # noqa: BLE001
        result, error = None, failure
    done(result, error)
    return True


class Site:
    """sharever.app: the PC that hosted last may start again whatever it holds; ``no`` refuses."""

    available = True
    crew = True

    def __init__(self):
        self.claims, self.no, self.epoch = [], None, 2

    def claim_host(self, world_id, continue_from_last, callback, holds=None, **_):
        self.claims.append((holds or {}).get("sha256"))
        if self.no:
            callback(None, "Someone else is starting it.", self.no)
        else:
            callback(self.epoch, None, None)
        return True


class OwnSaveComesIn(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        for target, answer in (("uses_executable", False), ("server_build", "1")):
            patcher = patch(f"sharever_connect.ark_hosting.{target}", lambda _, answer=answer: answer)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.c, self.d = self.root / "c" / "Servers", self.root / "d" / "Servers"
        self.state = self.root / "state"
        self.handover = self.state / "handover"
        (self.c / "server").mkdir(parents=True)
        (self.root / "d").mkdir()
        self.state.mkdir()
        self.site = Site()

    def connect(self):
        """Connect starts: the hosting record and this PC's packed saves are read back."""
        engine = ArkHosting(self.state / "ark-local-worlds.json", lambda evidence: None, protection=Protection())
        engine.restore()
        engine.kept_saves = lambda world_id: replication.kept_saves(self.handover, world_id)
        sender = ReplicaSender(engine, MemoryTransport(), self.handover / "replicas-out", run_now, now=lambda: 1000.0)
        sender.tick(STOPPED)
        return engine, sender

    def hosted(self, *, old_copy):
        """The world was hosted from C: and packed at its stop; an old copy of the server folder went to D: before the
        last week of play. Returns the engine and sender of the next run of Connect."""
        engine, sender = self.connect()
        world = World(KEY, "Ragnarok", "Ours", str(self.c), has_verified_save=True, studio=True, managed_epoch=2,
                      session_name="Ours")
        own_world_directory(world, allow_create=True)
        (world.directory / "Ragnarok.ark").write_bytes(OLD)
        engine.worlds[KEY] = world
        world_saves.take(world, "pre-stop")
        engine._write(run=None)
        if old_copy:
            shutil.copytree(self.c, self.d)
        else:
            (self.d / "server").mkdir(parents=True)
        (world.directory / "Ragnarok.ark").write_bytes(NEW)
        world_saves.take(world, "pre-stop")
        sender.want(WORLD_ID)
        for _ in range(4):
            sender.tick(STOPPED)
            sender.seed_tick()
        self.own = dict(sender.latest[WORLD_ID])
        return self.connect()

    def crew(self, engine, sender, install):
        crew = CrewHosting(engine, ReplicaStore(self.handover / "replicas"), lambda: install, run_now, self.site,
                           spawn=run_now, folder=self.state / "crew", sleep=lambda seconds: None, now=lambda: 0.0)
        crew.sender = sender
        return crew

    def start(self, engine, sender, install, latest):
        answers = []
        started = self.crew(engine, sender, install).start_here(
            WORLD_ID, lambda *answer: answers.append(answer), need_copy=False, latest=latest)
        self.assertTrue(started)
        self.assertEqual(len(answers), 1)
        return answers[0]

    def at(self, install):
        return World(KEY, "Ragnarok", "Ours", str(install), studio=True)

    def kept(self, install):
        return [item.reason for item in world_saves.snapshots(self.at(install))]

    def moved_to_d(self, *, old_copy):
        engine, sender = self.hosted(old_copy=old_copy)
        shutil.rmtree(self.c)                       # the old server folder is deleted, D: is the one in Settings
        engine, sender = self.connect()
        self.assertEqual(sender.latest[WORLD_ID]["sha256"], self.own["sha256"])   # read back from replicas-out
        self.assertFalse(engine.follow_folder(self.d))
        listed = engine.note_web_world(self.d, Scope(WORLD_ID, 2, 1), "Ragnarok", "Ours")
        self.assertEqual(listed, not old_copy)      # never over an old copy; into an empty folder as before
        self.assertFalse(engine.keeps_save_of(WORLD_ID, [str(self.d)]))
        return engine, sender

    def assert_own_save_is_the_world(self, engine):
        world = engine.worlds[KEY]
        self.assertEqual(Path(world.install), self.d)
        self.assertTrue(world.has_verified_save)
        self.assertIsNone(world.managed_epoch)      # the start that follows sets it (start_studio)
        self.assertEqual((world.directory / "Ragnarok.ark").read_bytes(), NEW)
        self.assertIsNone(engine.expected_save(WORLD_ID))
        self.assertTrue(engine.keeps_save_of(WORLD_ID, [str(self.d)]))

    def assert_old_copy_is_kept(self):
        """The old copy's files were its own last kept save already, so no second copy of them is made."""
        self.assertEqual(self.kept(self.d), ["pre-stop", "handoff"])
        old = world_saves.snapshots(self.at(self.d))[0]
        self.assertEqual((old.path / "Ragnarok.ark").read_bytes(), OLD)

    def test_named_the_latest_it_comes_in_before_the_claim_and_the_old_copy_is_kept(self):
        engine, sender = self.moved_to_d(old_copy=True)
        answer = self.start(engine, sender, self.d, sender.latest_save(WORLD_ID, 2))
        self.assertEqual(answer, (2, None, None))
        self.assertEqual(self.site.claims, [self.own["sha256"]])
        self.assert_own_save_is_the_world(engine)
        self.assert_old_copy_is_kept()

    def test_not_named_by_sharever_it_comes_in_after_the_yes_over_an_old_copy(self):
        engine, sender = self.moved_to_d(old_copy=True)
        answer = self.start(engine, sender, self.d, None)
        self.assertEqual(answer, (2, None, None))
        self.assertEqual(self.site.claims, [self.own["sha256"]])
        self.assert_own_save_is_the_world(engine)
        self.assert_old_copy_is_kept()

    def changed_old_copy(self, *, named):
        engine, sender = self.hosted(old_copy=True)
        (self.at(self.d).directory / "Ragnarok.ark").write_bytes(b"other" * 1000)   # not one of its kept saves
        shutil.rmtree(self.c)
        engine, sender = self.connect()
        self.assertFalse(engine.follow_folder(self.d))
        self.start(engine, sender, self.d, sender.latest_save(WORLD_ID, 2) if named else None)
        self.assert_own_save_is_the_world(engine)
        self.assertEqual(self.kept(self.d), ["pre-stop", "pre-import", "handoff"])
        kept = world_saves.snapshots(self.at(self.d))[1]
        self.assertEqual((kept.path / "Ragnarok.ark").read_bytes(), b"other" * 1000)

    def test_an_old_copy_changed_since_is_kept_first_when_the_save_is_named(self):
        self.changed_old_copy(named=True)

    def test_an_old_copy_changed_since_is_kept_first_when_the_save_is_not_named(self):
        self.changed_old_copy(named=False)

    def test_not_named_by_sharever_it_comes_in_after_the_yes_into_an_empty_folder(self):
        engine, sender = self.moved_to_d(old_copy=False)
        answer = self.start(engine, sender, self.d, None)
        self.assertEqual(answer, (2, None, None))
        self.assert_own_save_is_the_world(engine)
        self.assertEqual(self.kept(self.d), ["handoff"])

    def test_a_no_from_sharever_brings_nothing_in(self):
        engine, sender = self.moved_to_d(old_copy=True)
        self.site.no = "conflict"
        answer = self.start(engine, sender, self.d, None)
        self.assertEqual(answer[0], None)
        self.assertEqual(answer[2], "conflict")
        self.assertEqual(Path(engine.worlds[KEY].install), self.c)
        self.assertEqual(self.kept(self.d), ["pre-stop"])
        live = self.at(self.d).directory / "Ragnarok.ark"
        self.assertEqual(live.read_bytes(), OLD)    # the old copy lies as it was: nothing started from it either
        self.assertFalse(engine.keeps_save_of(WORLD_ID, [str(self.d)]))

    def test_a_pc_with_the_world_in_its_folder_goes_on_from_what_is_here(self):
        engine, sender = self.hosted(old_copy=False)
        world = engine.worlds[KEY]
        (world.directory / "Ragnarok.ark").write_bytes(b"map-3" * 1000)   # played on since the package: never undone
        before = self.kept(self.c)
        answer = self.start(engine, sender, self.c, None)
        self.assertEqual(answer, (2, None, None))
        self.assertEqual(self.kept(self.c), before)
        self.assertEqual((world.directory / "Ragnarok.ark").read_bytes(), b"map-3" * 1000)
        self.assertEqual(engine.worlds[KEY].managed_epoch, 2)
        self.assertEqual(Path(engine.worlds[KEY].install), self.c)


if __name__ == "__main__":
    unittest.main()
