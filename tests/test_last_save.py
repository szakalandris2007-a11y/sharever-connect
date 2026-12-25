"""The last save before a server stops here for good (another PC took the world over, or Windows Firewall no longer
protects it), what a firewall check without an answer does, and admin commands ARK is slow to answer: the real engine
with the fake ARK of test_server_commands."""

import subprocess
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import ark_firewall, ark_hosting, ark_local_protocol, world_saves
from sharever_connect.ark_hosting import UNPROTECTED_SAVED, UNPROTECTED_UNSAVED, ArkHosting, Phase
from sharever_connect.ark_local_protocol import (
    UNANSWERED, AdminAction, AdminCommand, GameQuery, NoReply, Unanswered, execute_admin,
)
from sharever_connect.ark_studio_config import Scope
from sharever_connect.preparation_io import PrepareError
from tests import test_server_commands as fake


class RealEngineCase(fake.EngineCase):
    def setUp(self):
        super().setUp()
        for name in ("_safe_firewall", "observe"):   # the real ones again
            real = getattr(ArkHosting, name)
            self.enterContext(patch.object(self.host, name, lambda *a, _real=real, **k: _real(self.host, *a, **k)))
        for name, value in (("unthrottle", None), ("hide_server_console", None), ("probe_reachability", {}),
                            ("query_game", GameQuery(self.host.run.session, "TheIsland", 0))):
            self.enterContext(patch.object(ark_hosting, name, return_value=value))
        self.ark.answers["ListPlayers"] = b"No Players Connected"
        self.clock = 1000.0
        self.answers = []
        self.check = self.enterContext(patch.object(ark_firewall, "_status", side_effect=self.status))

    def status(self, *_):
        answer = self.answers.pop(0) if self.answers else 0
        if isinstance(answer, Exception):
            raise answer
        return answer

    def later(self):
        """The next look comes when the latest check is old enough to be repeated."""
        self.host.protection_checked -= ark_hosting.FIREWALL_RETRY_SECONDS

    def reasons(self):
        return [copy.reason for copy in world_saves.snapshots(self.world)]


class TakeoverTests(RealEngineCase):
    def setUp(self):
        super().setUp()
        self.world_id = str(uuid.UUID(hex=self.KEY))
        self.world = self.host.worlds[self.KEY] = replace(self.world, studio=True, managed_epoch=4)
        self.host.run = replace(self.host.run, studio_scope=Scope(self.world_id, 1, 4))
        self.host.mark_superseded({self.world_id: 4})

    def test_what_was_played_is_kept_before_the_old_server_stops(self):
        self.host.observe()
        self.assertEqual((self.ark.got, self.reasons()), (["SaveWorld"], ["fork"]))
        self.process.kill.assert_called_once()
        self.assertIsNone(self.host.run)
        self.assertIn("kept on this PC as a separate save", self.host.evidence.message)

    def test_a_copy_that_cant_be_kept_is_never_promised(self):
        with patch.object(world_saves, "take", side_effect=OSError("disk full")):
            self.host.observe()
        self.process.kill.assert_called_once()
        self.assertIn("without a new save", self.host.evidence.message)

    def test_every_other_save_is_still_refused(self):
        with self.assertRaisesRegex(PrepareError, "out of date"):
            self.host._save(self.host.run, self.world)
        self.assertEqual(self.ark.got, [])


class FirewallTests(RealEngineCase):
    def test_three_answers(self):
        for status, answer in ((0, True), (2, False), (3, False), (1, None), (-1073741502, None),
                               (OSError("no memory"), None), (subprocess.TimeoutExpired("powershell", 20), None)):
            self.answers = [status]
            self.assertIs(ark_firewall.check("exe", None), answer, status)
            self.answers = [status]
            self.assertIs(ark_firewall.protected("exe", None), answer is True)

    def test_no_answer_keeps_the_world_and_its_saves_and_is_asked_again_a_minute_later(self):
        self.answers = [subprocess.TimeoutExpired("powershell", 20)] * 2
        self.host.observe()
        self.assertEqual(self.host.evidence.phase, Phase.READY)
        self.host.save()
        self.host.observe()
        self.assertEqual(self.check.call_count, 1, "a check that takes 20 s isn't repeated at every step")
        self.assertIn("SaveWorld", self.ark.got)
        self.assertFalse(self.host.protection_ok, "Diagnostics says private only when it is proven")
        self.later()
        self.host.observe()
        self.assertEqual(self.check.call_count, 2)
        self.process.kill.assert_not_called()
        self.later()
        self.host.observe()
        self.assertTrue(self.host.protection_ok)

    def test_a_certain_loss_saves_first_then_stops(self):
        self.answers = [2, 2]
        self.host.observe()
        self.assertEqual((self.ark.got, self.reasons()), (["SaveWorld"], ["pre-stop"]))
        self.process.kill.assert_called_once()
        self.assertIsNone(self.host.run)
        self.assertEqual((self.host.evidence.phase, self.host.evidence.message), (Phase.CRASHED, UNPROTECTED_SAVED))

    def test_a_certain_loss_stops_also_when_the_save_fails(self):
        self.answers = [3, 3]
        self.ark.close()
        self.host.observe()
        self.process.kill.assert_called_once()
        self.assertEqual((self.reasons(), self.host.evidence.message), ([], UNPROTECTED_UNSAVED))

    def test_off_then_no_answer_waits_for_a_certain_one_and_sends_nothing_meanwhile(self):
        self.answers = [2, OSError("busy"), 2, 2]
        self.host.observe()
        self.process.kill.assert_not_called()
        with self.assertRaisesRegex(PrepareError, "Windows Firewall is off"):
            self.host.save()
        self.assertEqual(self.ark.got, [])
        self.later()
        self.host.observe()
        self.process.kill.assert_called_once()

    def test_a_start_still_needs_proof(self):
        self.answers = [subprocess.TimeoutExpired("powershell", 20)]
        with self.assertRaises(PrepareError):
            ark_firewall.ensure_rules("exe", self.host.run.ports)


class SlowAnswerTests(RealEngineCase):
    SID = "76561190000000001"

    def test_ark_gets_time_and_a_lost_answer_is_not_a_failure(self):
        self.assertGreaterEqual(ark_local_protocol.ANSWER_SECONDS, 8)
        ban = AdminCommand(AdminAction.BAN, self.SID)
        self.ark.answers[f"BanPlayer {self.SID}"] = "close"
        with self.assertRaises(Unanswered) as raised:
            execute_admin(self.ark.port, fake.PASSWORD, ban)
        self.assertEqual(str(raised.exception), UNANSWERED)
        self.assertNotIn(self.SID, repr(raised.exception))
        with self.assertRaises(ark_local_protocol.ObservationError):   # never signed in: it didn't go out
            execute_admin(self.ark.port, "wrong", ban)

    def test_the_wait_is_for_the_answer_and_a_list_only_didnt_answer(self):
        waits = []

        def control(port, password, body, *, reply_seconds=0, sending=lambda: None, **_):
            waits.append(reply_seconds)
            sending()
            raise NoReply("late")

        with patch.object(ark_local_protocol, "_control", control):
            with self.assertRaises(NoReply) as raised:
                execute_admin(1, "x", AdminCommand(AdminAction.PLAYERS))
            self.assertNotIsInstance(raised.exception, Unanswered)
            with self.assertRaises(Unanswered):
                execute_admin(1, "x", AdminCommand(AdminAction.BROADCAST, "Hello"))
        self.assertEqual(waits, [ark_local_protocol.ANSWER_SECONDS] * 2)

    def test_the_ban_list_is_read_on_the_hosting_thread_from_the_worlds_own_file(self):
        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.world_config import BANS, WorldConfigs, world_owner
        WorldConfigs(self.world.install).write_access(world_owner(self.world), BANS, f"{self.SID}\r\n".encode())
        jobs = SimpleNamespace(closed=False, busy=False, engine=self.host, worker=Mock(), assistant_seen=Mock(),
                               has_world_here=lambda key: True, _go_on=Mock(), _lock_wait=Mock())
        jobs._access_step = lambda *args: HostingJobs._access_step(jobs, *args)
        self.assertTrue(HostingJobs.banned_players(jobs, self.KEY, "callback"))
        jobs.assistant_seen.emit.assert_not_called()   # nothing is read on the UI thread
        jobs.worker.submit.call_args.args[0]()
        jobs.assistant_seen.emit.assert_called_once_with("callback", ([self.SID], ""))

    def test_the_hosting_panel_passes_the_words_on(self):
        from sharever_connect.hosting_panel import HostingJobs
        said = []
        for error in (Unanswered(UNANSWERED), NoReply("late")):
            jobs = SimpleNamespace(closed=False, busy=False, engine=Mock(), worker=Mock(), assistant_seen=Mock())
            jobs.engine.local_admin.side_effect = error
            jobs.worker.submit.side_effect = lambda run: run()
            self.assertTrue(HostingJobs.admin(jobs, "command"))
            said.append(jobs.assistant_seen.emit.call_args.args[1])
        self.assertEqual(said, [(None, UNANSWERED), (None, "The server didn’t answer. Try again in a moment.")])
