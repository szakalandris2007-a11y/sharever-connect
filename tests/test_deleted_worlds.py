"""Worlds deleted on sharever.app: their saves stay here, the website can't run them, they never come back."""

import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect.ark_hosting import DELETED_ON_WEB, ArkHosting, Phase
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World
from sharever_connect.command_journal import CommandJournal
from sharever_connect.device_protocol import ProtocolError, validate
from sharever_connect.preparation_io import PrepareError
from tests.test_commands import PREPARE, WORLD, Device, UnavailableProtection, envelope, iso

GONE = {"worldId": WORLD, "deletedAt": "2026-12-07T10:00:00Z"}


class JournalTests(unittest.TestCase):
    def test_deleted_worlds_are_kept_and_never_forgotten(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands.sqlite3"
        journal = CommandJournal(path, protection=UnavailableProtection())
        journal.mark_deleted([GONE | {"worldId": WORLD.upper()}])
        journal.mark_deleted([GONE | {"deletedAt": "2026-12-08T10:00:00Z"}])   # the first date stays
        self.assertEqual(journal.deleted(), {WORLD: "2026-12-07T10:00:00Z"})
        with self.assertRaises(ProtocolError):
            journal.mark_deleted([{"worldId": "not-a-world", "deletedAt": "x"}])
        journal.close()
        journal = CommandJournal(path, protection=UnavailableProtection())
        self.addCleanup(journal.close)
        self.assertEqual(journal.deleted(), {WORLD: "2026-12-07T10:00:00Z"})
        version, = journal.database.execute("PRAGMA user_version").fetchone()
        self.assertEqual(version, 3)     # an older Connect still opens this journal

    def test_the_heartbeat_answer_may_carry_deleted_worlds(self):
        answer = {"serverTime": iso(0), "pendingCommands": 0, "nextHeartbeatSec": 60,
                  "credentialExpiresAt": iso(3600), "uncertainCommands": [], "supersededWorlds": []}
        validate("HeartbeatResponse", answer)                               # it's optional
        validate("HeartbeatResponse", answer | {"deletedWorlds": [GONE]})
        with self.assertRaises(ProtocolError):
            validate("HeartbeatResponse", answer | {"deletedWorlds": [{"worldId": WORLD}]})


class WorkerTests(unittest.TestCase):
    def test_the_worker_records_deletions_from_the_heartbeat(self):
        from sharever_connect.command_worker import CommandWorker

        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands.sqlite3"
        journal = CommandJournal(path, protection=UnavailableProtection())
        self.addCleanup(journal.close)
        worker = CommandWorker(journal, Device(), lambda work: True, lambda: True, lambda text: None,
                               now=lambda: 25)
        beat = {"serverTime": iso(0), "pendingCommands": 0, "uncertainCommands": [], "supersededWorlds": []}
        worker.heartbeat(beat | {"deletedWorlds": [GONE]})
        self.assertEqual(journal.deleted(), {WORLD: GONE["deletedAt"]})
        worker.heartbeat(beat)                                               # older sites send none
        self.assertEqual(journal.deleted(), {WORLD: GONE["deletedAt"]})


class EngineTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = temporary
        self.host = ArkHosting(Path(temporary) / "host.json", lambda _: None)

    def test_a_deleted_world_is_never_listed_again_or_started(self):
        scope = Scope(WORLD, 3, 1)
        self.assertTrue(self.host.mark_web_deleted({WORLD: GONE["deletedAt"]}))
        self.assertFalse(self.host.mark_web_deleted({WORLD: GONE["deletedAt"]}))   # nothing new
        self.assertTrue(self.host.web_deleted(WORLD))
        self.assertFalse(self.host.note_web_world(self.root, scope, "TheIsland", "Gone"))
        self.assertNotIn(uuid.UUID(WORLD).hex, self.host.worlds)
        with patch.object(self.host, "_need_idle"), self.assertRaises(PrepareError) as raised:
            self.host.start_studio(self.root, scope, {}, "Gone")
        self.assertEqual(str(raised.exception), DELETED_ON_WEB)

    def test_its_saves_stay_and_a_running_copy_is_not_stopped(self):
        key = uuid.UUID(WORLD).hex
        self.host.worlds[key] = World(key, "TheIsland", "Gone", self.root, studio=True, managed_epoch=1)
        self.host.mark_web_deleted({WORLD: GONE["deletedAt"]})
        self.assertIn(key, self.host.worlds)                                 # kept as a local copy
        self.assertFalse(self.host._superseded(Scope(WORLD, 1, 1)))          # not "moved to another PC"


class CommandTests(unittest.TestCase):
    def test_commands_for_a_deleted_world_fail_with_a_clear_reason(self):
        from sharever_connect.command_execution import Execution, Lease, parse_payload
        from sharever_connect.command_worker import Claim

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        host = SimpleNamespace(storage_available=True, worlds={}, _superseded=lambda scope: False,
                               web_deleted=lambda world: world == WORLD, note_web_world=MagicMock(),
                               _need_idle=MagicMock())
        lease = Lease()
        lease.renew(float("inf"))
        base = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1}
        for kind, payload in (("world.prepare", PREPARE), ("world.save", base),
                              ("world.stop", {"hostEpoch": 1, "saveFirst": True})):
            with self.subTest(kind):
                claim = Claim.parse(envelope(kind, idem=kind, payload=payload))
                outcome = Execution(host, root).perform(claim, parse_payload(claim), lease)
                self.assertEqual((outcome.state, outcome.detail), ("failed", DELETED_ON_WEB))
        host.note_web_world.assert_not_called()



    def test_stopping_a_world_that_already_stopped_succeeds(self):
        # The site asked to stop a world closed here earlier: done, not "error" (TestWorlds1, 0.3.7).
        from sharever_connect import command_execution
        from sharever_connect.command_execution import ALREADY_STOPPED, Execution, Lease, parse_payload
        from sharever_connect.command_worker import Claim

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        world = World(uuid.UUID(WORLD).hex, "TheIsland", "Web", str(root), studio=True, managed_epoch=1)
        host = SimpleNamespace(storage_available=True, worlds={world.key: world}, run=None,
                               _superseded=lambda scope: False, web_deleted=lambda world: False,
                               note_web_world=MagicMock(), _need_idle=MagicMock())
        lease = Lease()
        lease.renew(float("inf"))
        claim = Claim.parse(envelope("world.stop", idem="stop", payload={"hostEpoch": 1, "saveFirst": True}))
        with patch.object(command_execution, "uses_executable", return_value=False):
            outcome = Execution(host, root).perform(claim, parse_payload(claim), lease)
        self.assertEqual((outcome.state, outcome.detail), ("succeeded", ALREADY_STOPPED))
        with patch.object(command_execution, "uses_executable", return_value=True):   # an ARK we don't know
            outcome = Execution(host, root).perform(claim, parse_payload(claim), lease)
        self.assertEqual(outcome.state, "failed")
        claim = Claim.parse(envelope("world.save", idem="save", payload={"game": "ark_se", "mapId": "TheIsland",
                                                                        "hostEpoch": 1}))
        with patch.object(command_execution, "uses_executable", return_value=False):
            outcome = Execution(host, root).perform(claim, parse_payload(claim), lease)
        self.assertEqual(outcome.state, "failed")                                     # nothing to save


class ScreenTests(unittest.TestCase):
    def test_a_deleted_web_world_is_not_reported_as_running(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.command_qt import CommandJobs

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world: True
        hosting.web_progress, hosting.web_notice = None, ""
        device = MagicMock()
        device.command_identity = "device-1"
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        hosting.engine.run = SimpleNamespace(studio_scope=Scope(WORLD, 3, 2))
        hosting.evidence = SimpleNamespace(phase=Phase.PLAYING)
        self.assertEqual(jobs.reported_worlds(), {})

    def test_a_new_deletion_redraws_worlds(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.command_qt import CommandJobs

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.mark_web_deleted = MagicMock(return_value=True)
        hosting.web_progress, hosting.web_notice = None, ""
        device = MagicMock()
        device.command_identity = "device-1"
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        hosting.changed.emit.reset_mock()
        jobs.heartbeat({"serverTime": iso(0), "pendingCommands": 0, "uncertainCommands": [],
                        "supersededWorlds": [], "deletedWorlds": [GONE]})
        hosting.engine.mark_web_deleted.assert_called_with({WORLD: GONE["deletedAt"]})
        hosting.changed.emit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
