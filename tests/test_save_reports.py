"""Save reports: the host's source package and the crew's verified copy reach sharever.app, once each."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from sharever_connect.device_protocol import Reply
from sharever_connect.save_reports import RUNNING_GAP, SaveReports

WORLD = "0b6f1f9e-6f7c-4f43-9d55-1b2a3c4d5e6f"
SOURCE_ID = "11111111-2222-4333-8444-555555555555"
SHA_A, SHA_B = "a" * 64, "b" * 64


def fingerprint(sha, epoch=3, size=1234):
    return {"sha256": sha, "sizeBytes": size, "hostEpoch": epoch}


class FakeDevice:
    def __init__(self):
        self.sent, self.callbacks, self.accept = [], [], True

    def report_snapshot(self, payload, callback):
        if not self.accept:
            return False
        self.sent.append(payload)
        self.callbacks.append(callback)
        return True

    def answer(self, reply):
        self.callbacks.pop(0)(reply)


class SaveReportsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clock = [10_000.0]
        self.device = FakeDevice()
        self.changes = []
        self.reports = self.make()

    def make(self):
        return SaveReports(self.device, self.root / "save-reports.json", now=lambda: self.clock[0],
                           on_change=lambda: self.changes.append(1))

    def test_a_source_report_goes_out_and_is_remembered(self):
        self.assertTrue(self.reports.source(WORLD.upper(), fingerprint(SHA_A), final=True))
        self.assertTrue(self.reports.tick())
        self.assertEqual(self.device.sent, [{"contract": 2, "worldId": WORLD, "hostEpoch": 3, "role": "source",
                                             "sha256": SHA_A, "sizeBytes": 1234}])
        self.assertFalse(self.reports.tick())           # one in flight at a time
        self.device.answer(Reply(status=200, body={"snapshotId": SOURCE_ID}, error=None))
        self.assertTrue(self.reports.reported(SHA_A))
        self.assertEqual(self.reports.pending(), [])
        self.assertFalse(self.reports.source(WORLD, fingerprint(SHA_A), final=True))   # never twice
        self.assertTrue(self.changes)

    def test_a_crew_copy_names_the_source_report(self):
        self.assertTrue(self.reports.crew_copy(WORLD, fingerprint(SHA_A), SOURCE_ID.upper()))
        self.assertFalse(self.reports.crew_copy(WORLD, fingerprint(SHA_A), SOURCE_ID))   # deduplicated
        self.assertFalse(self.reports.crew_copy(WORLD, fingerprint(SHA_B), "not-a-uuid"))
        self.assertFalse(self.reports.crew_copy(WORLD, fingerprint(SHA_B), None))
        self.reports.tick()
        self.assertEqual(self.device.sent[0]["role"], "crew_replica")
        self.assertEqual(self.device.sent[0]["sourceSnapshotId"], SOURCE_ID)
        self.device.answer(Reply(status=200, body={"snapshotId": "22222222-2222-4333-8444-555555555555"}, error=None))
        self.assertTrue(self.reports.reported(SHA_A))

    def test_running_saves_are_reported_at_most_every_gap_but_a_final_save_always(self):
        self.assertTrue(self.reports.source(WORLD, fingerprint(SHA_A)))
        self.assertFalse(self.reports.source(WORLD, fingerprint("c" * 64)))          # too soon
        self.assertTrue(self.reports.source(WORLD, fingerprint(SHA_B), final=True))  # the stop's save
        self.assertEqual([item["sha256"] for item in self.reports.pending(WORLD)], [SHA_B])   # replaced the older
        self.clock[0] += RUNNING_GAP
        self.assertTrue(self.reports.source(WORLD, fingerprint("d" * 64)))

    def test_a_failure_waits_longer_each_time_and_keeps_the_report(self):
        self.reports.source(WORLD, fingerprint(SHA_A), final=True)
        self.reports.tick()
        self.device.answer(Reply())                     # connection lost
        self.assertEqual(len(self.reports.pending()), 1)
        self.assertIn("tries again", self.reports.problem)
        self.assertFalse(self.reports.tick())           # waits 10 s
        self.clock[0] += 10
        self.assertTrue(self.reports.tick())
        self.device.answer(Reply(status=503, error="unavailable"))
        self.clock[0] += 29
        self.assertFalse(self.reports.tick())           # then 30 s
        self.clock[0] += 1
        self.assertTrue(self.reports.tick())
        self.device.answer(Reply(status=429, error="rate_limited", retry_after=60))
        self.clock[0] += 599
        self.assertFalse(self.reports.tick())           # sharever.app's limit: at least ten minutes
        self.clock[0] += 1
        self.assertTrue(self.reports.tick())
        self.device.answer(Reply(status=200, body={"snapshotId": SOURCE_ID}, error=None))
        self.assertEqual((self.reports.failures, self.reports.problem), (0, ""))

    def test_a_refused_report_is_dropped_with_a_reason(self):
        self.reports.source(WORLD, fingerprint(SHA_A), final=True)
        self.reports.tick()
        self.device.answer(Reply(status=409, error="conflict"))
        self.assertEqual(self.reports.pending(), [])
        self.assertIn("newer host or save", self.reports.problem)
        self.assertFalse(self.reports.reported(SHA_A))

    def test_a_device_that_cannot_send_now_is_tried_again_shortly(self):
        self.device.accept = False
        self.reports.source(WORLD, fingerprint(SHA_A), final=True)
        self.assertFalse(self.reports.tick())
        self.device.accept = True
        self.assertFalse(self.reports.tick())
        self.clock[0] += 5
        self.assertTrue(self.reports.tick())

    def test_the_queue_and_what_was_reported_survive_a_restart(self):
        self.reports.source(WORLD, fingerprint(SHA_A), final=True)
        self.reports.tick()
        self.device.answer(Reply(status=200, body={"snapshotId": SOURCE_ID}, error=None))
        self.reports.crew_copy(WORLD, fingerprint(SHA_B), SOURCE_ID)
        again = self.make()
        self.assertTrue(again.reported(SHA_A))
        self.assertEqual([item["sha256"] for item in again.pending()], [SHA_B])
        stored = json.loads((self.root / "save-reports.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], 1)

    def test_a_damaged_file_starts_empty(self):
        (self.root / "save-reports.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.make().pending(), [])
        (self.root / "save-reports.json").write_text(json.dumps(
            {"version": 1, "queue": [{"role": "source", "worldId": "x"}], "sources": {}, "copies": {}}), encoding="utf-8")
        self.assertEqual(self.make().pending(), [])


if __name__ == "__main__":
    unittest.main()
