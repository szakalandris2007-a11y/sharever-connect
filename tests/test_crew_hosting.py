"""Crew hosting (contract 2.7): "Start here" brings the crew copy in first, then claims the host."""

import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import NEWER_AGAIN, NO_PEER, CrewHosting, saved_text
from sharever_connect.handover import MemoryTransport
from sharever_connect.replication import ReplicaStore
from tests.test_handover import KEY, WORLD_ID, write_saves


class FakeSocial:
    available = True
    crew = True

    def __init__(self, engine):
        self.engine, self.calls, self.answer = engine, [], (5, None, None)
        self.answers = []   # answers in turn; then ``answer``

    def claim_host(self, world_id, continue_from_last, callback):
        # What sharever.app sees: the copy must already be this PC's save when it is asked.
        self.calls.append((world_id, continue_from_last, KEY in self.engine.worlds))
        callback(*(self.answers.pop(0) if self.answers else self.answer))
        return True


def run_now(work, done):
    try:
        result, error = work(), None
    except Exception as failure:
        result, error = None, failure
    done(result, error)
    return True


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class StartHereTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        # The host's world, packed as the crew copy this PC received.
        source = World(KEY, "TheIsland", "Crew Island", str(self.root / "host"), has_verified_save=True, studio=True,
                       managed_epoch=4, session_name="Crew Island")
        write_saves(source, b"host-save")
        package = world_handoff.export_package(source, world_saves.take(source, "autosave")[0], self.root / "out",
                                               world_id=WORLD_ID, host_epoch=4)
        self.store = ReplicaStore(self.root / "replicas")
        self.store.accept(WORLD_ID, package.path, package.sha256, package.size)
        self.install = self.root / "here"
        (self.install / "server").mkdir(parents=True)
        (self.root / "state").mkdir()
        self.engine = ArkHosting(self.root / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.social = FakeSocial(self.engine)
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social)
        self.answers = []

    def done(self, *answer):
        self.answers.append(answer)

    def test_the_copy_is_this_pcs_save_before_the_host_is_claimed(self):
        copy, = self.crew.copies()
        self.assertEqual((copy.world_id, copy.title, copy.map, copy.host_epoch), (WORLD_ID, "Crew Island", "TheIsland", 4))
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.social.calls, [(WORLD_ID, False, True)])
        self.assertEqual(self.answers, [(5, None, None)])
        world = self.engine.worlds[KEY]
        self.assertTrue(world.studio and world.has_verified_save)
        self.assertIsNone(world.managed_epoch)                 # the start command sets the new epoch
        self.assertEqual((world.directory / "TheIsland.ark").read_bytes()[:9], b"host-save")
        self.assertIsNone(self.crew.starting)

    def test_a_pc_that_hosted_it_earlier_gets_the_crews_newer_save(self):
        write_saves(World(KEY, "TheIsland", "Crew Island", str(self.install)), b"old-save")
        self.engine.worlds[KEY] = World(KEY, "TheIsland", "Crew Island", str(self.install), has_verified_save=True,
                                        studio=True, managed_epoch=2)
        self.engine.mark_superseded({WORLD_ID: 2})               # the crew moved on from this PC
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.answers[-1], (5, None, None))
        self.assertEqual((self.engine.worlds[KEY].directory / "TheIsland.ark").read_bytes()[:9], b"host-save")
        kept = world_saves.snapshots(self.engine.worlds[KEY])
        self.assertIn("pre-import", [item.reason for item in kept])   # its own older save stays as a backup

    def test_refusals_come_back_as_text_and_code(self):
        self.social.answer = (None, "Your copy isn’t the world’s newest save yet.", "needs_latest_save")
        self.crew.start_here(WORLD_ID, self.done)
        self.assertEqual(self.answers[-1][2], "needs_latest_save")
        self.crew.start_here(WORLD_ID, self.done, continue_from_last=True)
        self.assertEqual(self.social.calls[-1][1], True)

    def test_nothing_starts_without_server_files_or_while_a_world_runs(self):
        self.crew.install = lambda: None
        self.assertFalse(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.answers[-1][2], "not_ready")
        self.crew.install = lambda: self.install
        self.engine.run = object()
        self.assertFalse(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.answers[-1][2], "busy")
        self.assertEqual(self.social.calls, [])

    def test_a_damaged_copy_is_never_claimed(self):
        path = self.store.newest(WORLD_ID)["path"]
        data = bytearray(path.read_bytes())
        data[-40] ^= 1
        path.write_bytes(bytes(data))
        self.crew.start_here(WORLD_ID, self.done)
        self.assertEqual(self.answers[-1][2], "copy")
        self.assertEqual(self.social.calls, [])
        self.assertNotIn(KEY, self.engine.worlds)

    def test_hidden_while_this_pc_hosts_it_or_the_site_doesnt_offer_it(self):
        self.engine.worlds[KEY] = World(KEY, "TheIsland", "Crew Island", str(self.install), studio=True,
                                        managed_epoch=6)
        self.assertEqual(self.crew.copies(), [])               # it is under Worlds already
        self.engine.mark_superseded({WORLD_ID: 6})
        self.assertEqual(len(self.crew.copies()), 1)            # moved on: this PC can continue it again
        self.social.crew = False
        self.assertFalse(self.crew.available)
        self.assertFalse(self.crew.start_here(WORLD_ID, self.done))

    def newer_save(self):
        """The world's latest save: packed by a later host (epoch 5) and offered by a crew PC."""
        source = World(KEY, "TheIsland", "Crew Island", str(self.root / "later"), has_verified_save=True, studio=True,
                       managed_epoch=5, session_name="Crew Island")
        write_saves(source, b"newer-save")
        package = world_handoff.export_package(source, world_saves.take(source, "autosave")[0], self.root / "out5",
                                               world_id=WORLD_ID, host_epoch=5)
        latest = {"sha256": package.sha256, "sizeBytes": package.size, "hostEpoch": 5, "savedAt": package.created_at}
        return package, latest

    def pulling_crew(self, transport):
        clock = [0.0]
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social,
                                transport=transport, spawn=run_now, folder=self.root / "crew",
                                sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds), now=lambda: clock[0])
        return self.crew

    def test_the_latest_save_comes_from_a_crew_pc_before_claiming_again(self):
        package, latest = self.newer_save()
        transport = MemoryTransport()
        transport.peer().offer_file(WORLD_ID, package.path)        # the PC that has it
        self.social.answers = [(None, "not newest", "needs_latest_save", latest), (6, None, None)]
        self.pulling_crew(transport)
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual([call[1] for call in self.social.calls], [False, False])   # never "continue from my copy"
        self.assertEqual(transport.fetches[0][2:], (latest["sha256"], latest["sizeBytes"]))
        self.assertEqual(self.store.newest(WORLD_ID)["hostEpoch"], 5)
        self.assertEqual((self.engine.worlds[KEY].directory / "TheIsland.ark").read_bytes()[:10], b"newer-save")
        self.assertIsNone(self.crew.pulling)
        self.assertEqual([item.name for item in (self.root / "crew" / "pull").iterdir()], [])

    def test_a_save_newer_than_the_one_fetched_says_so(self):
        package, latest = self.newer_save()
        transport = MemoryTransport()
        transport.peer().offer_file(WORLD_ID, package.path)
        self.social.answers = [(None, "not newest", "needs_latest_save", latest),
                               (None, "not newest", "needs_latest_save", latest)]
        self.pulling_crew(transport)
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.answers, [(None, NEWER_AGAIN, "needs_latest_save")])

    def test_when_nobody_online_has_it_the_player_may_continue_from_their_copy(self):
        _, latest = self.newer_save()
        self.social.answers = [(None, "not newest", "needs_latest_save", latest)]
        self.pulling_crew(MemoryTransport())                       # nobody offers it
        self.crew.start_here(WORLD_ID, self.done)
        self.assertEqual(self.answers, [(None, NO_PEER, "needs_latest_save")])
        self.assertEqual(len(self.social.calls), 1)
        self.assertIsNone(self.crew.starting)

    def test_a_pull_that_stops_moving_gives_up(self):
        _, latest = self.newer_save()
        cancelled = []

        class Silent:
            def fetch_file(self, world_id, peer, sha256, size, dest_dir):
                return Path(dest_dir) / sha256                     # never arrives

            def status(self):
                return {"transfers": []}

            def cancel_transfer(self, sha256):
                cancelled.append(sha256)

        self.social.answers = [(None, "not newest", "needs_latest_save", latest)]
        self.pulling_crew(Silent())
        self.crew.start_here(WORLD_ID, self.done)
        self.assertEqual(self.answers[-1][2], "needs_latest_save")
        self.assertEqual(cancelled, [latest["sha256"]])

    def test_a_save_from_another_host_epoch_is_refused(self):
        package, latest = self.newer_save()
        transport = MemoryTransport()
        transport.peer().offer_file(WORLD_ID, package.path)
        self.social.answers = [(None, "not newest", "needs_latest_save", {**latest, "hostEpoch": 9})]
        self.pulling_crew(transport)
        self.crew.start_here(WORLD_ID, self.done)
        self.assertEqual(self.answers[-1][2], "copy")
        self.assertEqual(self.store.newest(WORLD_ID)["hostEpoch"], 4)

    def test_saved_text(self):
        from datetime import datetime

        now = datetime(2026, 12, 8, 18, 0).timestamp()
        self.assertEqual(saved_text(datetime.fromtimestamp(now - 3600).astimezone().isoformat(), now), "from 17:00")
        self.assertEqual(saved_text(datetime.fromtimestamp(now - 2 * 86400).astimezone().isoformat(), now),
                         "from Dec 6, 18:00")
        self.assertEqual(saved_text(None), "")
        self.assertEqual(saved_text("yesterday"), "")

if __name__ == "__main__":
    unittest.main()
