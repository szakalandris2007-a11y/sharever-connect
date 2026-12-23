"""A world with many mods becomes Ready (23 Dec, Ragnarok with 16 mods): ARK named only the first 4 of them, so
Connect said "Needs attention" for good, kept waiting, and offered neither Join nor Save and stop."""
import struct
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from sharever_connect import ark_hosting, command_execution
from sharever_connect.ark_hosting import LOADED, MODS_DIFFER, ArkHosting, Phase, Ports, Run, mods_named
from sharever_connect.ark_join import JoinTarget
from sharever_connect.ark_local_protocol import GameQuery, LocalOperation, ObservationError, parse_mod_rules
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World
from sharever_connect.preparation_io import PrepareError
from sharever_connect.views.common import HOSTING
from tests import test_ui

WORLD = "22222222-2222-4222-8222-222222222222"
# The pack as the server was started with it, and the four mods it named (its real answer, hashes made up).
PACK = ("839162288", "1315573129", "1681125667", "2200048898", "899987403", "2845758764", "3530809979", "2228125546",
        "1999447172", "1404697612", "889745138", "1609138312", "1428596566", "2863707757", "1814953878", "821530042")


def answer(mods):
    """ARK's rules answer with ``mods`` in it, as Connect reads it off the wire."""
    fields = [b"ALLOWDOWNLOADCHARS_i", b"1", b"HASACTIVEMODS_i", b"1" if mods else b"0"]
    for index, number in enumerate(mods):
        fields += [b"MOD%d_s" % index, number.encode() + b":" + b"%032X" % (index + 1)]
    return parse_mod_rules(b"\xff\xff\xff\xffE" + struct.pack("<H", len(fields) // 2) + b"\0".join(fields) + b"\0")


class HostCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.world = World(WORLD.replace("-", ""), "Ragnarok", "Ragnarok", str(self.root / "install"), studio=True)
        self.scope = Scope(WORLD, 3, 1)
        self.seen = []
        self.host = ArkHosting(self.root / "host.json", self.seen.append)
        self.host.worlds[self.world.key] = self.world
        self.host._write(run=self.new_run(PACK))
        self.process = Mock(pid=481)
        self.rules = answer(PACK[:4])
        self.command = Mock(return_value=0)
        self.query = Mock(return_value=GameQuery(self.host.run.session, "Ragnarok", 0))
        for target, value in (("_process", Mock(return_value=self.process)),
                              ("_safe_firewall", Mock(return_value=True)), ("_command", self.command),
                              ("_automatic", Mock()), ("_reachability", Mock(return_value={}))):
            self.enterContext(patch.object(self.host, target, value))
        for target, value in (("hide_server_console", Mock()), ("unthrottle", Mock(return_value=(True, True))),
                              ("sockets_owned", Mock(return_value=True)), ("query_game", self.query),
                              ("query_mod_rules", lambda _port: self.named())):
            self.enterContext(patch("sharever_connect.ark_hosting." + target, value))

    def named(self):
        if isinstance(self.rules, Exception):
            raise self.rules
        return self.rules

    def new_run(self, mods):
        return Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), time.time() - 200, "protected", 481, 123.0,
                   studio_scope=self.scope, mods=tuple(mods), ready=False, log=True, console=True)

    def look(self):
        self.host.observe()
        return self.host.evidence


class ManyModsTests(HostCase):
    def test_his_answer_makes_the_world_ready(self):
        evidence = self.look()
        self.assertIs(evidence.phase, Phase.READY)
        self.assertEqual(evidence.message, "")
        self.assertIsNotNone(evidence.join_target)
        self.assertFalse(evidence.loading, "Save and stop, not Cancel start")
        self.assertEqual(evidence.studio_mods.mods, PACK)
        self.assertTrue(self.host._automatic.called, "timed saves run")

    def test_every_size_of_pack_and_answer(self):
        for size in (0, 1, 4, 5, 16):
            for count in sorted({0, 1, 4, 5, 16, size}):
                if count > size:
                    continue
                with self.subTest(pack=size, named=count):
                    self.host._write(run=self.new_run(PACK[:size]))
                    self.rules = answer(PACK[:count])
                    evidence = self.look()
                    self.assertIs(evidence.phase, Phase.READY)
                    self.assertIsNotNone(evidence.join_target)
                    self.assertEqual(evidence.message, MODS_DIFFER if size and not count else "")

    def test_other_mods_are_a_note_and_never_a_stop(self):
        for named in (PACK[1:4], (PACK[1], PACK[0]), ("111111111",), PACK + ("111111111",)):
            with self.subTest(named=named):
                self.rules = answer(named)
                evidence = self.look()
                self.assertIs(evidence.phase, Phase.READY)
                self.assertEqual(evidence.message, MODS_DIFFER)
                self.assertEqual(evidence.studio_mods.mods, named, "sharever.app hears what ARK said")

    def test_no_answer_about_mods_is_no_problem(self):
        for error in (ObservationError("cut"), TimeoutError(), ConnectionResetError()):
            self.rules = error
            evidence = self.look()
            self.assertIs(evidence.phase, Phase.READY)
            self.assertEqual(evidence.message, "")
            self.assertIsNotNone(evidence.studio_mods, "still a sharever.app world: joining asks for its access")

    def test_a_join_is_not_refused_for_the_mods(self):
        self.look()
        target = self.host.evidence.join_target
        self.assertIsInstance(target, JoinTarget)
        for rules in (answer(PACK[:4]), answer(("111111111",)), TimeoutError()):
            self.rules = rules
            self.look()
            self.assertIsNone(self.host.check_join_target(target))

    def test_the_rule(self):
        self.assertFalse(mods_named(None, PACK))
        self.assertFalse(mods_named((), PACK))
        self.assertTrue(mods_named((), ()))
        self.assertFalse(mods_named(PACK[:1], ()))


class RunningIsRunningTests(HostCase):
    """The server runs and answers: Connect takes it as running, whatever a side check says."""

    def running(self):
        evidence = self.look()
        self.assertIn(evidence.phase, (Phase.READY, Phase.PLAYING))
        self.assertFalse(evidence.loading)
        self.assertIsInstance(evidence.join_target, JoinTarget)
        self.assertIsNone(self.host.check_join_target(evidence.join_target))
        self.assertIs(self.host.run.ready, True)
        self.host._automatic.assert_called()      # timed saves
        return evidence

    def test_every_outcome_of_the_mod_check(self):
        wrong = ("111111111", "222222222")
        for name, rules, note in (
                ("partial", answer(PACK[:4]), ""), ("complete", answer(PACK), ""), ("empty", answer(()), MODS_DIFFER),
                ("wrong", answer(wrong), MODS_DIFFER), ("reordered", answer(PACK[3::-1]), MODS_DIFFER),
                ("no answer", TimeoutError(), ""), ("unreadable", ObservationError("cut"), "")):
            with self.subTest(name):
                self.host._write(run=self.new_run(PACK))
                self.query.return_value = GameQuery(self.host.run.session, "Ragnarok", 0)
                self.rules = rules
                self.assertEqual(self.running().message, note)

    def test_a_late_answer(self):
        self.rules = TimeoutError()
        self.assertEqual(self.running().message, "")
        self.rules = answer(PACK[:4])
        self.assertEqual(self.running().message, "")

    def test_a_silent_or_odd_server_list_port(self):
        for reply in (TimeoutError(), ObservationError("cut"), GameQuery("Another name", "Ragnarok", 0)):
            for players in (0, 3):
                with self.subTest(reply=reply, players=players):
                    self.host._write(run=self.new_run(PACK))
                    self.query.side_effect = reply if isinstance(reply, Exception) else None
                    self.query.return_value = reply
                    self.command.return_value = players
                    evidence = self.running()
                    self.assertEqual(evidence.players, players)

    def test_a_world_that_runs_when_connect_starts(self):
        """Also one that an older Connect started and left on "Needs attention" (ready False on disk)."""
        for ready in (False, None, True):
            with self.subTest(ready=ready):
                self.host._write(run=replace(self.new_run(PACK), ready=ready))
                self.query.return_value = GameQuery(self.host.run.session, "Ragnarok", 0)
                fresh, before = ArkHosting(self.root / "host.json", self.seen.append), self.host
                with patch.multiple(ArkHosting, _process=Mock(return_value=self.process), _command=self.command,
                                    _safe_firewall=Mock(return_value=True), _automatic=Mock(),
                                    _reachability=Mock(return_value={})):
                    fresh.restore()
                    self.assertEqual(fresh.run.nonce, before.run.nonce)
                    self.assertIn(fresh.evidence.phase, (Phase.READY, Phase.PLAYING), "at the first look")
                    self.host = fresh
                    try:
                        self.running()
                    finally:
                        self.host = before


class SaveFirstTests(HostCase):
    """No button drops a loaded world without a save."""

    def test_cancel_start_saves_a_world_that_just_finished_loading(self):
        with patch.object(self.host, "save") as save:
            self.assertIs(self.host.cancel_start(), True)
        save.assert_called_once_with(stop=True)
        self.process.kill.assert_not_called()

    def test_cancel_start_ends_a_world_that_still_loads(self):
        self.query.side_effect = TimeoutError()
        self.command.side_effect = OSError("refused")
        with patch.object(self.host, "save") as save:
            self.assertIs(self.host.cancel_start(), False)
        save.assert_not_called()
        self.process.kill.assert_called_once_with()

    def test_a_world_started_by_0_4_6_never_counts_as_loading_once_it_answered(self):
        """Its record has no "ready". After 15 silent minutes it was called loading, and could be ended unsaved."""
        clock = [1000.0]
        with patch("sharever_connect.ark_hosting.time.monotonic", side_effect=lambda: clock[0]):
            for controls in (None, OSError("refused")):
                with self.subTest(controls=controls):
                    self.host._write(run=replace(self.new_run(PACK), ready=None))
                    self.query.side_effect, self.command.side_effect = None, controls
                    self.query.return_value = GameQuery(self.host.run.session, "Ragnarok", 2)
                    self.look()
                    clock[0] += ark_hosting.RCON_GRACE_S + 1
                    self.look()
                    self.assertIs(self.host.run.ready, True)
                    self.query.side_effect = self.command.side_effect = TimeoutError()
                    for _ in range(4):
                        clock[0] += ark_hosting.STALL_SECONDS
                        self.assertFalse(self.look().loading)
                    self.assertIs(self.host.run.ready, True)
                    self.process.kill.assert_not_called()

    def test_cancel_start_never_ends_a_server_that_answers_the_list_only(self):
        self.command.side_effect = OSError("refused")
        with self.assertRaises(PrepareError):
            self.host.cancel_start()
        self.process.kill.assert_not_called()
        self.assertIs(self.host.run.ready, True)

    def test_an_offline_start_never_says_stopped_while_the_world_runs(self):
        for user, lost in ((True, False), (False, True)):
            for run, saved, state in ((self.host.run, PrepareError("The disk is full."), None),
                                      (None, True, "failed"), (None, False, "failed")):
                with self.subTest(user=user, saved=saved):
                    host = MagicMock(run=run)
                    host.cancel_start.side_effect = [saved]
                    execution = command_execution.Execution(host, self.root)
                    lease = command_execution.Lease()
                    lease.renew(float("inf"))
                    lease.user_stop, lease.authority_lost = user, lost
                    with patch("sharever_connect.command_execution.check_cancel"), patch.object(
                            execution, "_perform", side_effect=command_execution.PrepareCancelled("x")):
                        outcome = execution.perform(SimpleNamespace(kind="world.start"), None, lease)
                    self.assertEqual(outcome.state, state)
                    if state is None:
                        self.assertEqual(outcome.detail, "The disk is full.")
                    else:
                        self.assertEqual("saved it before stopping" in outcome.detail, saved)

    def test_a_save_that_fails_leaves_the_world_running(self):
        with patch.object(self.host, "save", side_effect=PrepareError("full")), self.assertRaises(PrepareError):
            self.host.cancel_start()
        self.process.kill.assert_not_called()
        self.assertIsNotNone(self.host.run)

    def test_stop_loading_alone_refuses_a_loaded_world(self):
        with self.assertRaises(PrepareError) as refused:
            self.host.stop_loading()
        self.assertEqual(str(refused.exception), LOADED)
        self.process.kill.assert_not_called()

    def test_silent_save_controls_offer_save_and_stop_instead_of_cancel(self):
        clock = [1000.0]
        self.command.side_effect = OSError("refused")
        with patch("sharever_connect.ark_hosting.time.monotonic", side_effect=lambda: clock[0]):
            self.assertTrue(self.look().loading)
            clock[0] += ark_hosting.RCON_GRACE_S + 1
            evidence = self.look()
            self.assertIs(evidence.phase, Phase.ATTENTION)
            self.assertFalse(evidence.loading)
            self.command.side_effect = None      # they answer after all: it recovers on its own
            self.assertIs(self.look().phase, Phase.READY)


class WebStartTests(HostCase):
    """The start sharever.app asked for ends as soon as the world is up."""

    def run_start(self, **changes):
        from tests.test_commands import PREPARE, envelope
        payload = PREPARE | {"launch": {}, "requires": {"preparedRevision": 3, "appliedRevision": 3}}
        claim = command_execution_claim(envelope("world.start", idem="start", payload=payload))
        self.scope = claim.scope
        self.host._write(run=replace(self.new_run(PACK), **changes))
        execution = command_execution.Execution(self.host, self.root)
        execution.studio = MagicMock()
        execution.studio.require_applied.return_value = []
        lease = command_execution.Lease()
        lease.renew(float("inf"))
        start = command_execution.parse_payload(claim)
        with patch("sharever_connect.command_execution.check_install"), \
                patch("sharever_connect.command_execution.time.sleep"), \
                patch.object(command_execution.Execution, "_report", return_value={"report": True}):
            return execution.perform(claim, start, lease)

    def test_it_succeeds_with_his_answer(self):
        self.assertEqual(self.run_start().state, "succeeded")

    def test_it_succeeds_with_a_note_about_other_mods(self):
        self.rules = answer(("111111111",))
        self.assertEqual(self.run_start().state, "succeeded")

    def test_it_doesnt_wait_on_silent_save_controls(self):
        self.command.side_effect = OSError("refused")
        clock = [1000.0]

        def tick():
            clock[0] += 20
            return clock[0]

        began = clock[0]
        with patch("sharever_connect.ark_hosting.time.monotonic", side_effect=lambda: clock[0]), \
                patch("sharever_connect.command_execution.time", SimpleNamespace(
                    monotonic=tick, time=time.time, sleep=lambda _s: None)):
            outcome = self.run_start()
        self.assertIsNone(outcome.state)
        self.assertLess(clock[0] - began, 600, "the buttons come back long before the 15 minutes are over")
        self.assertIsNotNone(self.host.run)


class SettleTests(unittest.TestCase):
    def test_every_run_of_a_world_settles_its_own_start(self):
        """The second start of the same world stayed "uncertain" on sharever.app: it had been settled once."""
        from sharever_connect.command_qt import CommandJobs
        jobs, scope = Mock(settled=None), Scope(WORLD, 3, 1)
        jobs._running_scope.return_value = scope
        jobs.worker.work = None
        jobs.journal.settle_started.return_value = 0
        for nonce, calls in (("one", 1), ("one", 1), ("two", 2)):
            jobs.hosting.engine.run.nonce = nonce
            CommandJobs._settle_started(jobs)
            self.assertEqual(jobs.journal.settle_started.call_count, calls)


class HeaderButtonTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_cancel_start_can_be_pressed_while_a_web_start_waits(self):
        starting = replace(test_ui.LIVE, phase=Phase.STARTING, players=None, query_verified=False, saved_at=None)
        live = self.make(starting).views[HOSTING].hosting_view
        self.hosting.busy = True
        for kind, pressable in (("world.start", True), ("world.prepare", True), ("world.applyConfig", False)):
            with self.subTest(kind=kind):
                self.hosting.web_kind = kind
                live.refresh()
                self.assertIs(live.stop_start.isEnabled(), pressable)


def command_execution_claim(value):
    from sharever_connect.command_worker import Claim
    return Claim.parse(value)


class QuietCommand(HostCase):
    def test_the_check_before_joining_still_asks_the_save_controls(self):
        self.look()
        target = self.host.evidence.join_target
        self.command.reset_mock()
        self.host.check_join_target(target)
        self.assertIs(self.command.call_args.args[2], LocalOperation.PLAYERS)


if __name__ == "__main__":
    unittest.main()
