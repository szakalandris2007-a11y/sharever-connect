"""Crew hosting (contract 2.7): "Start here" brings the crew copy in first, then claims the host."""

import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import NEWER_AGAIN, CrewHosting, offline_text, saved_text
from sharever_connect.handover import MemoryTransport
from sharever_connect.replication import ReplicaStore
from tests.test_handover import KEY, WORLD_ID, write_saves

NO_PEER = offline_text(None)
from sharever_connect.crew_hosting import connecting_text  # noqa: E402
NOT_REACHED = connecting_text(None)   # final8: not known to be offline, so never "isn't online"


class FakeSocial:
    available = True
    crew = True

    def __init__(self, engine):
        self.engine, self.calls, self.answer = engine, [], (5, None, None)
        self.answers = []   # answers in turn; then ``answer``

    def claim_host(self, world_id, continue_from_last, callback, **extra):
        # What sharever.app sees: the copy must already be this PC's save when it is asked.
        self.holds = extra.get("holds")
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

    def test_a_refused_copy_says_its_own_reason_and_only_a_full_drive_asks_for_free_space(self):
        """25 Dec, a friend's start: "Check free space" on the screen; the refusal's own words were dropped. 26 Dec: the
        same words with 180 GB free."""
        from sharever_connect.preparation_io import PrepareError
        start = "Connect couldn’t use your copy of this world. "
        for failure, words in ((PrepareError("That world is running on this PC."), "That world is running on this PC."),
                               (OSError(28, "full"), start + "Check free space and try again."),
                               (PermissionError(13, "denied"), start + "Another program, often an antivirus, is using its "
                                                                       "files. Try again in a minute."),
                               (FileNotFoundError(2, "gone"), start + "A file or folder it needs isn’t there. Check that its drive "
                                                                    "is connected, then try again."),
                               (KeyError("x"), start + "Try again. If it stays, press F8 to report it.")):
            with patch.object(self.engine, "import_handover", side_effect=failure), \
                    self.assertLogs("sharever_connect", "WARNING") as logged:
                self.crew.start_here(WORLD_ID, self.done)
            self.assertEqual(self.answers[-1][1:], (words, "copy"))
            self.assertIn(failure, [record.exc_info[1] for record in logged.records if record.exc_info],
                          "the log says where it came from")
        self.assertEqual(self.social.calls, [])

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

    def test_get_latest_save_fetches_it_ahead_of_start_without_claiming(self):
        package, latest = self.newer_save()
        transport = MemoryTransport()
        transport.peer().offer_file(WORLD_ID, package.path)
        self.pulling_crew(transport)
        got = []
        self.assertTrue(self.crew.fetch_latest(WORLD_ID, latest, lambda error, code: got.append((error, code))))
        self.assertEqual(got, [(None, "fetched")])
        self.assertEqual(self.social.calls, [])                   # sharever.app isn't asked to make this PC host
        self.assertTrue(self.crew.has_save(WORLD_ID, latest["sha256"]))
        self.assertIsNone(self.crew.starting)
        self.crew.fetch_latest(WORLD_ID, latest, lambda error, code: got.append((error, code)))
        self.assertEqual(got[-1], (None, "here"))                 # already here: nothing moves

    def test_get_latest_save_says_when_no_crew_pc_has_it(self):
        _, latest = self.newer_save()
        self.pulling_crew(MemoryTransport())
        got = []
        self.crew.fetch_latest(WORLD_ID, latest, lambda error, code: got.append((error, code)))
        self.assertEqual(got, [(NOT_REACHED, "no_peer")])
        self.assertIsNone(self.crew.pulling)
        self.crew.remember(WORLD_ID, latest, None, online=False)   # sharever.app: its heartbeat is stale
        self.crew.fetch_latest(WORLD_ID, latest, lambda error, code: got.append((error, code)))
        self.assertEqual(got[-1], (NO_PEER, "no_peer"))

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
        self.assertEqual(self.answers, [(None, NOT_REACHED, "needs_latest_save")])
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


class ServerRootTest(unittest.TestCase):
    """0.4.4 regression: Start here always said "Get this PC ready to host first", because it asked
    PreparationJobs for a ``ready`` it doesn't have. Readiness is the server files' receipt."""

    def test_the_server_folder_counts_once_its_receipt_is_there(self):
        from types import SimpleNamespace
        from sharever_connect.command_qt import CommandJobs
        from sharever_connect.server_preparation import RECEIPT
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        jobs = SimpleNamespace(preparation=SimpleNamespace(root=root))
        self.assertIsNone(CommandJobs._server_root(jobs))
        (root / RECEIPT).parent.mkdir(parents=True, exist_ok=True)
        (root / RECEIPT).write_text("{}", encoding="utf-8")
        self.assertEqual(CommandJobs._server_root(jobs), root)

if __name__ == "__main__":
    unittest.main()
