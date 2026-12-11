"""Host handover end to end, on two simulated PCs: save, send, pull, verify, claim and start.

The laptop hosts a crew world and saves it during play; Save and stop makes the final save, packs it
and offers it to the crew from a guest session of the world (its host session ends with the run). The
PC presses Start once: the newest save comes over, is verified and brought in, and only then is the
host claimed. sharever.app (FakeSite) knows the latest save from the laptop's heartbeat and the crew
copies from the PC's heartbeat, and the laptop stops offering once it sees the PC's copy.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import CrewHosting, offline_text
from sharever_connect.handover import MemoryTransport
from sharever_connect.replication import ReplicaSender, ReplicaStore
from sharever_connect.views.web_worlds import crew_copies, newest_save
from tests.test_handover import KEY, WORLD_ID, write_saves


def run_now(work, done):
    try:
        result, error = work(), None
    except Exception as failure:
        result, error = None, failure
    done(result, error)
    return True


class FakeSite:
    """sharever.app for both PCs: host epoch, the latest save (laptop heartbeat), crew copies (PC heartbeat)."""

    available = True
    crew = True

    def __init__(self):
        self.epoch = 2
        self.latest = None
        self.copies = {}
        self.claims = []
        self.crew_pc = None     # (engine, store) of the PC that claims

    def snapshots(self):
        items = []
        if self.latest is not None:
            items.append({"snapshotId": "s1", "role": "source", "createdAt": self.latest["savedAt"],
                          **{key: self.latest[key] for key in ("sha256", "sizeBytes", "hostEpoch")}})
        for number, item in enumerate(self.copies.values()):
            items.append({"snapshotId": f"c{number}", "role": "crew_replica", "createdAt": item["savedAt"],
                          **{key: item[key] for key in ("sha256", "sizeBytes", "hostEpoch")}})
        return {"snapshots": items}

    def claim_host(self, world_id, continue_from_last, callback, **_):
        _, store = self.crew_pc
        self.copies = store.fingerprints()          # the claiming PC's heartbeat
        here = self.copies.get(world_id)
        self.claims.append((world_id, continue_from_last))
        if not continue_from_last and self.latest is not None and (here or {}).get("sha256") != self.latest["sha256"]:
            callback(None, "Your copy isn’t the world’s newest save yet.", "needs_latest_save", dict(self.latest))
            return True
        self.epoch += 1
        callback(self.epoch, None, None)
        return True


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class TwoPcHandoverTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clock = [1000.0]
        self.site = FakeSite()
        self.network = MemoryTransport()

        # The laptop: hosts the world at epoch 2.
        laptop = self.root / "laptop"
        (laptop / "state").mkdir(parents=True)
        (laptop / "hosting" / "server").mkdir(parents=True)
        self.host_engine = ArkHosting(laptop / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.world = World(KEY, "TheIsland", "Crew Island", str(laptop / "hosting"), has_verified_save=True,
                           studio=True, managed_epoch=2, session_name="Crew Island")
        write_saves(self.world, b"first")
        self.host_engine.worlds[KEY] = self.world
        self.host_engine.run = SimpleNamespace(world=KEY, studio_scope=None)
        self.sender = ReplicaSender(self.host_engine, self.network, laptop / "out", run_now,
                                    now=lambda: self.clock[0], clock=lambda: 5555.0)
        self.sender.recovered = True
        self.host_crew = CrewHosting(self.host_engine, ReplicaStore(laptop / "replicas"), lambda: laptop / "hosting",
                                     run_now, self.site)
        self.host_crew.sender = self.sender

        # The PC: a crew member's PC with its own server files and no copy yet.
        pc = self.root / "pc"
        (pc / "state").mkdir(parents=True)
        (pc / "hosting" / "server").mkdir(parents=True)
        self.pc_engine = ArkHosting(pc / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.pc_store = ReplicaStore(pc / "replicas")
        self.pc_transport = self.network.peer()
        pc_clock = [0.0]
        self.pc_crew = CrewHosting(self.pc_engine, self.pc_store, lambda: pc / "hosting", run_now, self.site,
                                   transport=self.pc_transport, spawn=run_now, folder=pc / "crew",
                                   sleep=lambda seconds: pc_clock.__setitem__(0, pc_clock[0] + seconds),
                                   now=lambda: pc_clock[0])
        self.site.crew_pc = (self.pc_engine, self.pc_store)
        self.answers = []

    def save(self, content, reason):
        (self.world.directory / "TheIsland.ark").write_bytes(content * 1000)
        return world_saves.take(self.world, reason)[0]

    def heartbeat(self):
        """The laptop reports its latest save; sharever.app keeps it."""
        self.site.latest = self.sender.latest_save(WORLD_ID, 2)

    def test_save_send_pull_verify_claim_and_start(self):
        playing = SimpleNamespace(process_running=True, phase=Phase.PLAYING)
        # 1. During play nothing is copied in the background (final8): saves stay on the host.
        self.save(b"play-1", "automatic")
        self.sender.tick(playing)
        self.save(b"play-2", "automatic")
        self.clock[0] += 121
        self.sender.tick(playing)
        self.assertEqual(len(self.network.offers), 0)
        self.assertIn("your crew gets the save at Save and stop", self.host_crew.status(WORLD_ID))

        # 2. Save and stop: the final save is packed after the run ended and offered from a guest session.
        self.host_engine.run = None
        self.save(b"final", "pre-stop")
        stopped = SimpleNamespace(process_running=False, phase=Phase.STOPPED)
        self.sender.tick(stopped)
        self.sender.seed_tick()
        self.assertEqual(self.network.sessions, [("open", WORLD_ID)])
        self.assertEqual(len(self.network.offers), 1)   # the one send at Save and stop, to every crew PC
        # Offered, nobody fetching yet: it says it waits for a crew PC, never "sending…" for hours (Test3).
        self.assertIn("offered, waiting for a crew PC to take it", self.host_crew.status(WORLD_ID))
        self.heartbeat()
        latest = newest_save(self.site.snapshots())
        self.assertEqual(latest["sha256"], self.site.latest["sha256"])

        # 3. The PC knows a newer save is on the laptop.
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.assertIn("Newer save on Laptop", self.pc_crew.status(WORLD_ID))
        self.assertIn("not here yet", self.pc_crew.status(WORLD_ID))   # nothing pulls in the background

        # 4. One click on the PC: pull, verify, bring in, claim. sharever.app is asked once and agrees.
        self.assertTrue(self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer),
                                                need_copy=False, latest=latest))
        self.assertEqual(self.answers, [(3, None, None)])
        self.assertEqual(self.site.claims, [(WORLD_ID, False)])
        self.assertEqual(self.pc_transport.fetches[0][2:], (latest["sha256"], latest["sizeBytes"]))
        here = self.pc_engine.worlds[KEY]
        self.assertTrue(here.studio and here.has_verified_save)
        self.assertEqual((here.directory / "TheIsland.ark").read_bytes()[:5], b"final")   # the newest save, not an older one
        self.assertTrue(self.pc_crew.has_save(WORLD_ID, latest["sha256"]))
        self.assertIsNone(self.pc_crew.starting)
        self.assertIn("Latest save on this PC ✓", self.pc_crew.status(WORLD_ID))

        # 5. The laptop sees the PC's copy on sharever.app: the offer narrows to PCs that ask with Start.
        reply = self.site.snapshots()
        self.assertIn(latest["sha256"], crew_copies(reply))
        self.sender.confirmed(WORLD_ID, latest["sha256"])
        self.sender.seed_tick()
        self.assertEqual(self.network.shared["to"][WORLD_ID], [])
        self.assertIn("crew has a copy ✓", self.host_crew.status(WORLD_ID))

        # 6. The laptop is fenced: it never sends that world again.
        self.host_engine.mark_superseded({WORLD_ID: 2})
        self.assertFalse(self.host_crew.hosts(WORLD_ID))
        self.save(b"stale", "automatic")
        self.sender.tick(stopped)
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds, {})          # dropped: another PC hosts it now
        self.assertEqual(len(self.network.offers), 2)

    def stop_with_final_save(self):
        self.save(b"play", "automatic")
        self.sender.tick(SimpleNamespace(process_running=True, phase=Phase.PLAYING))
        self.clock[0] += 121
        self.host_engine.run = None
        self.save(b"final", "pre-stop")
        self.sender.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPED))
        self.heartbeat()
        return dict(self.site.latest)

    def test_host_offline_with_the_newest_save_says_so(self):
        latest = self.stop_with_final_save()      # packed, but the laptop went offline before offering it
        self.network.files.clear()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=False)   # sharever.app: its heartbeat is stale
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers, [(None, offline_text("Laptop"), "host_offline")])
        self.assertEqual(self.pc_transport.fetches, [])   # it asked, nobody sent it: nothing starts halfway
        self.assertEqual(self.site.claims, [])     # nothing is claimed without the newest save
        self.assertIn("not here yet", self.pc_crew.status(WORLD_ID))

    def test_online_host_that_doesnt_send_is_never_called_offline(self):
        """0.4.8: the laptop said "isn't online" while the PC was online. Only a stale heartbeat says that."""
        from sharever_connect.crew_hosting import ask_send_text, connecting_text
        latest = self.stop_with_final_save()
        self.network.files.clear()                # nothing offered
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1][1], ask_send_text("Laptop"))
        self.assertNotIn("isn’t online", self.answers[-1][1])
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=None)   # not known yet
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1][1], connecting_text("Laptop"))
        self.pc_transport.not_ready = True      # Sharever Network didn't join in time: never "isn't online"
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1][1], connecting_text("Laptop"))
        self.assertEqual(self.site.claims, [])

    def test_start_asks_the_pc_with_the_save_and_it_sends_it(self):
        """Fetch on Start: the held save goes to the PC that asks, and only to it."""
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.clock[0] += 11 * 60                 # the one send at Save and stop is over: held for requests
        self.sender.seed_tick()
        self.sender.seed_tick()
        self.assertEqual(self.network.shared["to"][WORLD_ID], [])
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)

        sender = self.sender

        class Answering:
            """The PC's transport; the laptop answers a request between two probes, as it does live."""

            def __init__(self, inner):
                self.inner = inner

            def __getattr__(self, name):
                return getattr(self.inner, name)

            def probe(self, world_id, sha256, request=False):
                found = self.inner.probe(world_id, sha256, request)
                if not found:
                    sender.seed_tick()           # the laptop sees the request and offers it to this PC
                return found

        self.pc_crew.transport = Answering(self.pc_transport)
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers, [(3, None, None)])
        self.assertEqual(self.network.shared["to"][WORLD_ID], ["peer"])   # to this PC only

    def test_an_interrupted_copy_says_where_it_stopped_and_resumes_on_the_next_try(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()

        class Stalling:
            """Half the file arrives, then nothing more."""

            def __init__(self, inner):
                self.inner, self.cancelled, self.tries = inner, [], 0

            def open_world(self, world_id):
                return True

            def close_world(self, world_id):
                pass

            def fetch_file(self, world_id, peer, sha256, size, dest_dir):
                self.tries += 1
                if self.tries > 1:
                    return self.inner.fetch_file(world_id, peer, sha256, size, dest_dir)
                return Path(dest_dir) / sha256

            def status(self):
                return {"transfers": [{"sha256": latest["sha256"], "worldId": WORLD_ID, "direction": "receive",
                                       "bytes": latest["sizeBytes"] // 2, "size": latest["sizeBytes"],
                                       "state": "running"}]}

            def cancel_transfer(self, sha256):
                self.cancelled.append(sha256)

        stalling = Stalling(self.pc_transport)
        self.pc_crew.transport = stalling
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        error, code = self.answers[-1][1:]
        self.assertEqual(code, "interrupted")
        self.assertRegex(error, r"^The copy from Laptop stopped at (49|50)%\. Press Start again")
        self.assertEqual(self.site.claims, [])
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1], (3, None, None))   # Try again: it arrives and the world starts here

    def test_a_pc_visiting_another_world_holds_the_save_once_it_leaves(self):
        from sharever_connect.replication import NOT_SENT
        self.network.busy_elsewhere = True
        self.stop_with_final_save()
        self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID), ("held", ""))   # calm: nothing failed (F1, 0.4.9)
        self.assertNotIn("Not sent to your crew", self.host_crew.status(WORLD_ID))
        self.assertNotIn("T10", NOT_SENT)
        self.network.busy_elsewhere = False
        self.sender.seed_tick()
        self.assertEqual(len(self.network.offers), 0)     # nothing on a timer…
        self.clock[0] += 121
        self.sender.seed_tick()                           # …but it rejoins quietly, to answer a Start
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "held")
        self.assertEqual(self.network.shared["to"][WORLD_ID], [])

    def test_after_a_restart_the_last_save_is_held_for_the_crew(self):
        latest = self.stop_with_final_save()
        again = ReplicaSender(self.host_engine, self.network, self.root / "laptop" / "out", run_now,
                              now=lambda: self.clock[0], clock=lambda: 5555.0)
        again.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPED))   # reads the package back
        again.seed_tick()
        self.assertEqual(again.copy_state(WORLD_ID)[0], "held")    # after a restart it isn't pushed again
        self.assertEqual(self.network.shared["to"][WORLD_ID], [])
        self.assertEqual(self.network.offers[-1][0], WORLD_ID)
        again.confirmed(WORLD_ID, latest["sha256"])
        self.assertEqual(again.copy_state(WORLD_ID)[0], "confirmed")

    def test_a_world_starting_here_again_ends_the_seed(self):
        self.stop_with_final_save()
        self.sender.seed_tick()
        self.sender.seed_tick(running_world=KEY)
        self.assertEqual(self.sender.seeds, {})
        self.assertEqual(self.network.sessions[-1], ("close", WORLD_ID))

    def test_reports_make_the_newest_save_known_and_tell_the_host_its_crew_has_it(self):
        """The 0.4.5 gap: without snapshots/report sharever.app never listed the save, so no crew PC fetched it."""
        import uuid
        from sharever_connect.device_protocol import Reply
        from sharever_connect.save_reports import SaveReports

        class ReportingSite:
            """snapshots/report and worlds/snapshots as sharever.app keeps them."""

            def __init__(self):
                self.rows = []

            def report_snapshot(self, payload, callback):
                if payload["role"] == "crew_replica":
                    source = [row for row in self.rows if row["snapshotId"] == payload["sourceSnapshotId"]]
                    if not source or source[0]["sha256"] != payload["sha256"]:
                        callback(Reply(409, None, "conflict"))
                        return True
                row = {"snapshotId": str(uuid.uuid4()), "createdAt": f"2026-12-08T20:{len(self.rows):02d}:00Z",
                       **{key: payload[key] for key in ("role", "sha256", "sizeBytes", "hostEpoch")}}
                self.rows.append(row)
                callback(Reply(201, {"snapshotId": row["snapshotId"]}, None))
                return True

            def snapshots(self):
                return {"snapshots": list(self.rows)}

        web = ReportingSite()
        self.sender.reports = SaveReports(web, now=lambda: self.clock[0])
        self.pc_crew.reports = SaveReports(web, now=lambda: 0.0)

        self.stop_with_final_save()
        self.sender.seed_tick()
        self.assertIsNone(newest_save(web.snapshots()))         # nothing listed before the report goes out
        self.sender.reports.tick()
        latest = newest_save(web.snapshots())
        self.assertEqual(latest["sha256"], self.sender.latest[WORLD_ID]["sha256"])
        self.assertTrue(latest["snapshotId"])

        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers, [(3, None, None)])
        self.pc_crew.reports.tick()
        self.assertEqual([row["role"] for row in web.rows], ["source", "crew_replica"])
        self.assertIn(latest["sha256"], crew_copies(web.snapshots()))
        self.assertFalse(self.pc_crew.copied(WORLD_ID, latest))  # only once

        self.sender.confirmed(WORLD_ID, latest["sha256"])
        self.assertIn("crew has a copy ✓", self.host_crew.status(WORLD_ID))

    def test_save_line_when_nothing_was_saved_anywhere(self):
        self.pc_crew.remember(WORLD_ID, None, "Laptop", saved=False)
        self.assertEqual(self.pc_crew.status(WORLD_ID), "Not saved yet anywhere")

    def test_save_line_when_the_host_saved_but_sent_no_crew_copy_yet(self):
        # A host on 0.4.4: it saved, but its last save never reached the crew, so no copy is listed.
        from sharever_connect.views.web_worlds import ever_saved
        world = {"worldId": WORLD_ID, "status": "stopped", "hostName": "Laptop"}
        self.assertTrue(ever_saved({"snapshots": []}, world))
        self.assertTrue(ever_saved({"snapshots": [{"snapshotId": "1", "createdAt": "x"}]}, {"status": "not_started"}))
        self.assertFalse(ever_saved({"snapshots": []}, {"status": "not_started"}))
        self.pc_crew.remember(WORLD_ID, None, "Laptop", saved=True)
        self.assertEqual(self.pc_crew.status(WORLD_ID), "Saved on Laptop · no copy for your crew yet")


if __name__ == "__main__":
    unittest.main()
