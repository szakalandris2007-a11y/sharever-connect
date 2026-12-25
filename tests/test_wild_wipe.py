"""The planned respawn of wild creatures: when it may happen, and that no failure, sleep, restart or late tick ever
makes it come early, unannounced, without a save, or twice. Every clock is a number here: nothing waits."""

import json
import random
import socket
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import server_commands, wild_wipe, wild_wipe_host, world_handoff
from sharever_connect.ark_hosting import ArkHosting, Evidence, Phase
from sharever_connect.ark_local_protocol import AdminAction, AdminCommand, LocalOperation, NoReply, ObservationError
from sharever_connect.preparation_io import PrepareError
from sharever_connect.wild_wipe import (COUNTDOWN, FAILED, MAX_LEFT, MOVE, OK, POSTPONED, SETTLE, SKIPPED, UNKNOWN,
                                        View, WildRespawn, warning)
from sharever_connect.wild_wipe_host import (FILE_NAME, KEEP_EVERY, NO, SENT, WAITING, Plan, RespawnKeeper, RespawnStore,
                                             arrived, clean_travelling, travelling)

KEY = "a" * 32
H = 3600


class Rules(unittest.TestCase):
    """The logic alone. ``run`` ticks every second and answers each action with ``self.answer``."""

    def setUp(self):
        self.now, self.log, self.results, self.refuse = 1000.0, [], {}, ()

    def make(self, hours=6, left=None, **more):
        self.ready, self.respawn = self.now, WildRespawn(hours, left, **more)
        return self.respawn

    def run_for(self, seconds, players=0, busy=False, step=1.0):
        end = self.now + seconds
        while self.now < end:
            self.now += step
            action = self.respawn.tick(self.now, self.ready, players, busy)
            if action is None:
                continue
            what = "wipe" if action.kind == "wipe" else action.minutes or action.text
            if action.kind == "wipe":
                if "save" in self.refuse:
                    self.log.append((self.now, "no save"))
                    self.respawn.done(action, FAILED, self.now, "save")
                    continue
                if not self.respawn.go(self.now, players, busy):
                    continue
            result = FAILED if what in self.refuse else UNKNOWN if ("?", what) in self.refuse else OK
            self.log.append((self.now, what if result == OK else (what, result)))
            self.respawn.done(action, result, self.now, "answer" if action.kind == "wipe" else "")

    def said(self):
        return [what for _at, what in self.log]

    def at(self, what):
        return next(at for at, seen in self.log if seen == what)

    def test_the_words_are_plain_and_fit_the_chat(self):
        self.assertEqual(warning(15), "Wild creatures respawn in 15 minutes. Tamed ones stay. Finish your taming.")
        self.assertEqual(warning(1), "Wild creatures respawn in 1 minute. Tamed ones stay. Finish your taming.")
        for text in (*map(warning, wild_wipe.WARNINGS), POSTPONED, SKIPPED):
            AdminCommand(AdminAction.BROADCAST, text)          # refuses "|", line breaks and over 200 characters

    def test_off_never_does_anything(self):
        self.make(0)
        self.run_for(30 * H, 3, step=60)
        self.assertEqual(self.log, [])
        self.assertEqual(self.respawn.view(self.now).phase, "off")

    def test_nobody_online_no_countdown(self):
        self.make(6)
        self.run_for(6 * H + 5)
        self.assertEqual(self.said(), ["wipe"])
        self.assertGreaterEqual(self.at("wipe"), self.ready + 6 * H)
        self.run_for(6 * H - 60)
        self.assertEqual(len(self.log), 1)                     # the next one a full interval later
        self.run_for(120)
        self.assertEqual(self.said(), ["wipe", "wipe"])

    def test_players_hear_15_5_and_1_minutes_before(self):
        self.make(6)
        self.run_for(6 * H + 120, 2)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])
        wipe = self.at("wipe")
        self.assertGreaterEqual(wipe - self.at(15), 15 * 60)
        self.assertGreaterEqual(wipe - self.at(5), 5 * 60)
        self.assertGreaterEqual(wipe - self.at(1), 60)
        self.assertLess(wipe - self.at(15), 15 * 60 + 10)
        self.assertLess(abs(wipe - self.ready - 6 * H), 10)    # at the time Live named

    def test_an_unknown_player_count_counts_as_people_playing(self):
        self.make(6)
        self.run_for(6 * H + 120, None)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])

    def test_somebody_who_joins_before_it_starts_the_countdown_from_15(self):
        self.make(6)
        self.run_for(6 * H - 3)
        joined = self.now
        self.run_for(20 * 60, 1)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])
        self.assertGreaterEqual(self.at("wipe") - joined, COUNTDOWN)

    def test_a_countdown_runs_its_length_when_everyone_leaves(self):
        self.make(6, 900)
        self.run_for(60, 1)
        self.run_for(20 * 60, 0)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])
        self.assertGreaterEqual(self.at("wipe") - self.at(15), COUNTDOWN)

    def test_somebody_who_joins_during_the_save_stops_it(self):
        self.make(6, 0)
        self.now += SETTLE + 1
        action = self.respawn.tick(self.now, self.ready, 0, False)
        self.assertEqual((action.kind, action.save), ("wipe", True))
        self.now += 20
        self.assertFalse(self.respawn.go(self.now, 1))
        self.run_for(20 * 60, 1)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])

    def test_not_in_the_first_10_minutes(self):
        self.make(6, 0)
        self.run_for(SETTLE - 5)
        self.assertEqual(self.log, [])
        self.run_for(10)
        self.assertEqual(self.said(), ["wipe"])

    def test_not_while_busy_and_the_messages_stay_true(self):
        self.make(6, 1000)
        self.run_for(8 * 60, 1)                                # the 15 went out
        self.run_for(40 * 60, 1, busy=True)
        self.assertEqual(self.said(), [15])
        back = self.now
        self.run_for(20 * 60, 1)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])
        self.assertGreaterEqual(self.at("wipe") - back, 5 * 60)   # "5 minutes" was said, 5 minutes it is

    def test_a_late_tick_sends_one_message_and_never_shortens_the_wait(self):
        self.make(6, 900)
        self.run_for(5, 1)
        self.run_for(3 * H, 1, step=290)
        self.assertEqual(self.said()[:4], [15, 5, 1, "wipe"])
        times = [at for at, _what in self.log]
        self.assertGreaterEqual(times[3] - times[0], COUNTDOWN)
        self.assertGreaterEqual(times[3] - times[1], 300)
        self.assertGreaterEqual(times[3] - times[2], 60)

    def test_a_pc_that_slept_warns_from_the_start_again(self):
        self.make(6, 900)
        self.run_for(11 * 60, 2)
        self.assertEqual(self.said(), [15, 5])
        self.now += 8 * H
        woke = self.now
        self.run_for(30 * 60, 2)
        self.assertEqual(self.said(), [15, 5, 15, 5, 1, "wipe"])
        self.assertGreaterEqual(self.at("wipe") - woke, COUNTDOWN)

    def test_sleep_counts_for_nothing_and_the_first_minutes_after_it_are_quiet(self):
        self.make(6)
        self.run_for(H)
        self.now += 100 * H
        self.run_for(5 * H - 10)
        self.assertEqual(self.log, [])
        self.make(6, 30)
        self.run_for(10)
        self.now += 100 * H
        self.run_for(SETTLE - 5)
        self.assertEqual(self.log, [])                         # friends may be coming back right now
        self.run_for(10)
        self.assertEqual(self.said(), ["wipe"])

    def test_a_pc_that_slept_during_the_save_does_not_wipe(self):
        self.make(6, 0)
        self.now += SETTLE + 1
        self.respawn.tick(self.now, self.ready, 0, False)
        self.now += 5 * H
        self.assertFalse(self.respawn.go(self.now, 0))
        self.run_for(SETTLE - 5)
        self.assertEqual(self.log, [])

    def test_a_message_is_tried_twice_then_everything_moves_by_15_minutes(self):
        self.make(6, 900)
        self.run_for(5, 1)
        due = self.now - 5 + COUNTDOWN
        self.refuse = (5,)
        self.run_for(12 * 60, 1)
        self.assertEqual(self.said()[:4], [15, (5, FAILED), (5, FAILED), POSTPONED])
        self.assertEqual(self.respawn.view(self.now).reason, "message")
        self.refuse = ()
        self.run_for(40 * 60, 1)
        self.assertEqual(self.said()[4:], [15, 5, 1, "wipe"])
        self.assertAlmostEqual(self.at("wipe"), due + MOVE, delta=15)

    def test_a_first_message_nobody_got_is_not_taken_back(self):
        self.make(6, 900)
        self.refuse = (15,)
        self.run_for(5 * 60, 1)
        self.assertEqual(self.said(), [(15, FAILED), (15, FAILED)])
        self.refuse = (("?", 15),)                             # no answer: somebody may have read it
        self.run_for(20 * 60, 1)
        self.assertIn(POSTPONED, self.said())
        self.assertNotIn("wipe", self.said())

    def test_a_failed_save_moves_it_and_says_why(self):
        self.make(6, 0)
        self.refuse = ("save",)
        self.run_for(SETTLE + 5)
        self.assertEqual(self.said(), ["no save"])
        self.assertEqual(self.respawn.view(self.now).reason, "save")
        self.refuse = ()
        self.run_for(MOVE - 30)
        self.assertEqual(self.said(), ["no save"])
        self.run_for(60)
        self.assertEqual(self.said(), ["no save", "wipe"])

    def test_a_command_without_an_answer_never_comes_twice(self):
        self.make(6, 0, once=True)
        self.refuse = (("?", "wipe"),)
        self.run_for(SETTLE + 5)
        self.assertEqual(self.said(), [("wipe", UNKNOWN)])
        self.assertEqual(self.respawn.view(self.now).reason, "unsure")
        self.run_for(6 * H - 60)
        self.assertEqual(len(self.log), 1)

    def test_skip_works_at_any_moment_until_the_command(self):
        for players, wait in ((0, 10), (2, 10), (2, 14 * 60), (2, 11 * 60)):
            with self.subTest(players=players, wait=wait):
                self.log = []
                self.make(6, 1500)
                self.run_for(600 + wait, players)
                heard = bool(self.log)
                view = self.respawn.view(self.now)
                self.assertTrue(self.respawn.skip(self.now, view.turn))
                self.assertFalse(self.respawn.skip(self.now, view.turn))   # a second press: that one is over
                self.log = []
                self.run_for(6 * H - 20 * 60, players)
                self.assertEqual(self.said(), [SKIPPED] if heard else [])

    def test_skip_during_the_save_right_before_it(self):
        self.make(6, 900)
        self.run_for(15 * 60 - 5, 1)
        while True:
            self.now += 1
            action = self.respawn.tick(self.now, self.ready, 1, False)
            if action is not None:
                break
        self.assertEqual(action.kind, "wipe")
        self.assertEqual(self.respawn.view(self.now).phase, "saving")
        self.respawn.skip(self.now + 1, self.respawn.view(self.now).turn)
        self.assertFalse(self.respawn.go(self.now + 3, 1))
        self.respawn.done(action, OK, self.now + 3)            # a late answer changes nothing
        self.now += 3
        self.run_for(60, 1)
        self.assertEqual(self.said(), [15, 5, 1, SKIPPED])

    def test_one_hour_later(self):
        self.make(6, 900)
        self.run_for(11 * 60, 1)
        view = self.respawn.view(self.now)
        self.assertEqual(view.phase, "countdown")
        self.assertTrue(self.respawn.later(self.now, step=view.step))
        self.assertFalse(self.respawn.later(self.now, step=view.step))   # a double click moves it once
        moved = self.respawn.view(self.now)
        self.assertAlmostEqual(moved.due_at - view.due_at, H, delta=2)
        self.assertEqual((moved.phase, moved.reason), ("counting", "later"))
        self.log = []
        self.run_for(H + 5 * 60, 1)
        self.assertEqual(self.said(), [POSTPONED, 15, 5, 1, "wipe"])

    def test_later_after_an_automatic_move_still_counts(self):
        self.make(6, 900)
        self.run_for(5, 1)
        view = self.respawn.view(self.now)
        self.refuse = (5,)
        self.run_for(11 * 60, 1)
        self.assertEqual(self.respawn.view(self.now).reason, "message")
        self.assertTrue(self.respawn.later(self.now, step=view.step))
        self.assertGreater(self.respawn.due(self.now), H)

    def test_by_hand_starts_the_count_again(self):
        self.make(6, 900, once=True)
        self.run_for(6 * 60, 1)
        self.respawn.wiped_by_hand(self.now)
        self.assertFalse(self.respawn.once)
        self.log = []
        self.run_for(6 * H - 16 * 60, 1)
        self.assertEqual(self.log, [])

    def test_changing_the_interval_while_it_runs(self):
        self.make(6, 900)
        self.run_for(60, 1)
        self.respawn.set_hours(12, self.now)
        self.log = []
        self.run_for(12 * H - 20 * 60, 1)
        self.assertEqual(self.said(), [SKIPPED])
        self.respawn.set_hours(0, self.now)
        self.run_for(24 * H, 1, step=5)
        self.assertEqual(self.said(), [SKIPPED])

    def test_once_after_the_start(self):
        self.make(0, once=True, fresh=True)
        action = None
        while action is None:
            self.now += 1
            action = self.respawn.tick(self.now, self.ready, 0, False)
        self.assertEqual((action.kind, action.save), ("wipe", False))   # the save it was loaded from is untouched
        self.assertAlmostEqual(self.now - self.ready, 60, delta=2)
        self.assertTrue(self.respawn.go(self.now, 0))
        self.respawn.done(action, OK, self.now)
        self.run_for(48 * H, 0, step=5)
        self.assertEqual(self.log, [])                         # once is once

    def test_once_with_somebody_in_warns_and_saves(self):
        self.make(0, once=True, fresh=True)
        self.run_for(16 * 60, 1)
        self.assertEqual(self.said(), [15, 5, 1, "wipe"])
        self.make(0, once=True, fresh=True)
        self.run_for(20, 1)                                    # came in and left again: the save is needed
        self.respawn.count = None
        action = None
        while action is None:
            self.now += 1
            action = self.respawn.tick(self.now, self.ready, 0, False)
        self.assertTrue(action.save)

    def test_once_in_a_world_found_running_waits_like_the_others_and_saves(self):
        self.make(0, once=True, fresh=False)
        self.run_for(SETTLE - 5)
        self.assertEqual(self.log, [])
        self.now += 6
        self.assertTrue(self.respawn.tick(self.now, self.ready, 0, False).save)

    def test_a_forgotten_action_counts_as_unanswered(self):
        self.make(6, 900)
        self.now += 1
        self.assertEqual(self.respawn.tick(self.now, self.ready, 1, False).minutes, 15)
        self.now += 1                                          # nobody said how it went
        self.assertEqual(self.respawn.tick(self.now, self.ready, 1, False).minutes, 15)
        self.assertEqual(self.respawn.count.said, 0)

    def test_stored_times_are_clamped(self):
        self.assertEqual(WildRespawn(6, -5).left, 6 * H)
        self.assertEqual(WildRespawn(6, float("nan")).left, 6 * H)
        self.assertEqual(WildRespawn(6, float("inf")).left, 6 * H)
        self.assertEqual(WildRespawn(6, "10").left, 6 * H)
        self.assertEqual(WildRespawn(6, True).left, 6 * H)
        self.assertEqual(WildRespawn(6, 10 ** 400).left, MAX_LEFT)
        self.assertEqual(WildRespawn(7, 5).hours, 0)
        self.assertIsNone(WildRespawn(0, 5).left)

    def test_the_time_shown_stands_still_while_time_passes(self):
        self.make(6)
        shown = set()
        for _ in range(3000):
            self.now += random.Random(1).uniform(0.5, 4)
            self.respawn.tick(self.now, self.ready, 1, False)
            shown.add(self.respawn.view(self.now))
        self.assertEqual(len(shown), 1)


class FakeTime:
    def __init__(self):
        self.now, self.slept = 50_000.0, 0.0

    def monotonic(self):
        return self.now

    def time(self):
        return 1_790_000_000.0 + self.now


class FakeHost:
    """What RespawnKeeper uses of the engine, with a notebook of everything that reached ARK."""

    def __init__(self, clock, path):
        self.clock = clock
        self.run = None
        self.worlds = {KEY: SimpleNamespace(key=KEY)}
        self.evidence = Evidence(phase=Phase.READY, world=KEY)
        self.published, self.sent, self.fail, self.during = [], [], {}, {}
        self.players, self.busy = 0, False
        self.takes = {"say": 0.1, "save": 5.0, "wipe": 1.0, "list": 0.1}
        self.keeper = RespawnKeeper(self, path)

    def step_waiting(self):
        return self.busy

    def publish(self, evidence):
        self.published.append(evidence)

    def _superseded(self, _scope):
        return False

    def start(self, nonce, ready=True, seen=True):
        self.run = SimpleNamespace(world=KEY, nonce=nonce, ready=ready, exit_requested=False, studio_scope=None)
        if seen:
            self.keeper.loaded(self.run)

    def _happen(self, what, detail=None):
        self.clock.now += self.takes[what]
        if what in self.during:
            self.during.pop(what)()
        error = self.fail.get(what)
        if callable(error) and not isinstance(error, type):
            error = error()
        self.sent.append((self.clock.now, what, detail, "ok" if error is None else type(error).__name__))
        if error is not None:
            raise error

    def _command(self, _run, _world, operation, *, refresh_firewall=True, send=None):
        if send is not None:             # server_commands.wipe, down to ARK's control port
            with patch.object(server_commands, "_control", self._control):
                return send(1, "x")
        if operation is LocalOperation.PLAYERS:
            self._happen("list")
            return self.players
        return self._happen("say", operation.argument)

    def _control(self, _port, _password, body, *, sending, reply_seconds):
        assert body == b"DestroyWildDinos" and reply_seconds >= 20
        try:
            self._happen("wipe")
        except (PrepareError, ConnectionRefusedError, TimeoutError) as error:
            if isinstance(error, NoReply):
                sending()
            raise
        except BaseException:
            sending()
            raise
        sending()
        return b""

    def _save(self, run, _world, guard=None):
        self._happen("save")
        return run, ("stamp",)

    def _snapshot(self, _world, _reason, _stamp):
        self.sent.append((self.clock.now, "copy", None, "ok" if not self.fail.get("copy") else "no"))
        return not self.fail.get("copy")

    def tick(self, seconds=2.5, players="same"):
        self.clock.now += seconds
        if players != "same":
            self.players = players
        self.keeper.tick(self.run, self.worlds[KEY], self.players)

    def whole(self, seconds, players="same", step=2.5):
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.tick(step, players)

    def whats(self, *kinds):
        return [what if what != "say" else detail for _at, what, detail, went in self.sent
                if went == "ok" and (not kinds or what in kinds)]


class KeeperTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "wild-respawn.json"
        self.clock = FakeTime()
        self.enterContext(patch.object(wild_wipe_host, "time", self.clock))
        self.host = FakeHost(self.clock, self.path)
        self.keeper = self.host.keeper

    def again(self):
        """Connect started again: only the file is left."""
        run, players = self.host.run, self.host.players
        self.host = FakeHost(self.clock, self.path)
        self.keeper = self.host.keeper
        self.host.run, self.host.players = run, players

    def view(self):
        return self.keeper.shown(self.host.run, Phase.READY)

    def test_a_save_a_copy_the_players_then_the_command(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.whole(6 * H + 30)
        self.assertEqual(self.host.whats(), ["save", "copy", "list", "wipe"])
        self.assertAlmostEqual(self.keeper.plan(KEY).left, 6 * H, delta=60)
        self.assertIsNotNone(self.view().wiped_at)

    def test_no_copy_no_respawn(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.fail["copy"] = True
        self.host.whole(6 * H + 30)
        self.assertNotIn("wipe", self.host.whats())
        self.assertEqual(self.view().reason, "copy")

    def test_the_remaining_time_outlives_connect_and_the_run(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.whole(4 * H)
        self.again()                                           # Connect restarted, the world ran on
        self.host.tick()
        self.assertAlmostEqual(self.view().due_at - self.clock.now, 2 * H, delta=KEEP_EVERY + 60)
        self.host.whole(H)
        self.host.start("r2")                                  # stopped and started again
        self.clock.now += 50 * H
        self.host.tick()
        self.assertAlmostEqual(self.view().due_at - self.clock.now, H, delta=2 * KEEP_EVERY + 60)
        self.assertEqual(self.host.whats("wipe"), [])

    def test_a_stop_during_a_countdown_starts_it_from_15_next_time(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.whole(6 * H - 5 * 60, 2)
        self.assertEqual(self.host.whats("say"), [warning(15)])
        self.host.start("r2")
        self.host.sent.clear()
        started = self.clock.now
        self.host.whole(16 * 60, 2)
        self.assertEqual(self.host.whats("say"), [warning(15), warning(5), warning(1)])
        self.assertGreaterEqual([at for at, what, *_ in self.host.sent if what == "wipe"][0] - started, COUNTDOWN)

    def test_nothing_while_a_step_waits_not_even_after_the_save(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.during["save"] = lambda: setattr(self.host, "busy", True)   # Save and stop pressed meanwhile
        self.host.whole(6 * H + 30)
        self.assertEqual(self.host.whats("wipe"), [])
        self.host.busy = False
        self.host.whole(30)
        self.assertEqual(self.host.whats("wipe"), ["wipe"])
        self.host.run.exit_requested = True
        self.host.sent.clear()
        self.host.whole(7 * H)
        self.assertEqual(self.host.sent, [])

    def test_a_skip_pressed_during_the_save_or_the_list_stops_it(self):
        for moment in ("save", "list"):
            with self.subTest(moment=moment):
                self.host.sent.clear()
                self.keeper.choose(KEY, hours=6)
                self.host.start("r" + moment)
                self.host.during[moment] = lambda: self.keeper.ask("skip", self.view())
                self.host.whole(6 * H + 60)
                self.assertEqual(self.host.whats("wipe"), [])
                self.assertEqual(self.view().reason, "skipped")
                self.assertAlmostEqual(self.keeper.plan(KEY).left, 6 * H, delta=120)

    def test_switched_off_during_the_save_stops_it(self):
        self.keeper.choose(KEY, hours=6, once=True)
        self.host.start("r1")
        self.host.during["list"] = lambda: self.keeper.choose(KEY, hours=0, once=False)
        self.host.whole(10 * 60)
        self.assertEqual(self.host.whats("wipe"), [])
        self.assertIsNone(self.view())
        self.assertEqual(self.keeper.plan(KEY).once, NO)

    def test_a_choice_changed_in_the_very_last_moment_wins(self):
        self.keeper.choose(KEY, hours=6, once=True)
        self.host.start("r1")
        self.host.tick()
        spend = self.keeper._spend

        def late(run):
            self.keeper.choose(KEY, hours=0, once=False)
            spend(run)

        with patch.object(self.keeper, "_spend", late):
            self.host.whole(120)
        self.assertEqual(self.host.whats("wipe"), [])
        self.assertIsNone(self.view())

    def test_given_up_after_the_save_never_means_saving_all_the_time(self):
        """0.5.4 review: a respawn that stayed due saved the world and copied it again every few seconds."""
        def file_gone(host):
            self.path.unlink()

        def file_broken(host):
            self.path.write_text("{", encoding="utf-8")

        def no_list(host):
            host.fail["list"] = TimeoutError()

        for harm in (file_gone, file_broken, no_list):
            with self.subTest(harm.__name__):
                self.path.unlink(missing_ok=True)
                self.host = FakeHost(self.clock, self.path)
                self.keeper = self.host.keeper
                self.keeper.choose(KEY, hours=6)
                self.host.start("r1")
                self.host.whole(5 * H)
                harm(self.host)
                self.host.whole(H + 30 * 60)
                self.assertEqual(self.host.whats("wipe"), [])
                self.assertLessEqual(len(self.host.whats("save")), 3)

    def test_a_command_that_never_went_out_and_could_not_be_noted_is_tried_again(self):
        from sharever_connect import ark_worlds
        self.keeper.choose(KEY, once=True)
        self.host.start("r1", seen=False)
        real, writes = ark_worlds.write_record, []

        def write(*args, **kwargs):                            # the write right after the refused command fails
            writes.append(1)
            if self.host.sent and self.host.sent[-1][1] == "wipe":
                raise OSError("full")
            return real(*args, **kwargs)

        self.host.fail["wipe"] = ConnectionRefusedError()
        with patch.object(ark_worlds, "write_record", write):
            self.host.whole(20 * 60)
        self.assertIn("wipe", [what for _at, what, _detail, _how in self.host.sent])
        saves = len(self.host.whats("save"))
        self.assertLessEqual(saves, 3)
        self.host.fail.clear()
        self.host.whole(40 * 60)
        self.assertEqual(self.host.whats("wipe"), ["wipe"], "once, and only once")
        self.assertLessEqual(len(self.host.whats("save")), saves + 3)
        self.assertEqual(self.keeper.plan(KEY).once, NO)

    def test_a_skip_that_could_not_be_written_is_not_forgotten(self):
        self.keeper.choose(KEY, once=True)
        self.host.start("r1")
        self.host.tick(players=1)
        with patch("sharever_connect.ark_worlds.write_record", side_effect=OSError("full")):
            self.keeper.ask("skip", self.view())
            self.host.tick()
        self.assertEqual(self.keeper.plan(KEY).once, WAITING)
        self.keeper.choose(KEY, hours=6)                       # the drive works again; it is read afresh
        self.host.tick()
        self.assertFalse(self.keeper.schedule.once)
        self.assertEqual(self.keeper.plan(KEY).once, NO)

    def test_a_world_that_moved_away_during_the_save(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host._superseded = lambda _scope: True
        self.host.whole(6 * H + 60)
        self.assertEqual(self.host.whats("wipe"), [])

    def test_a_button_for_an_earlier_run_or_respawn_does_nothing(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.tick()
        old = self.view()
        self.host.start("r2")
        self.keeper.ask("skip", old)
        self.keeper.ask("later", old)
        self.keeper.ask("skip", "nonsense")
        self.host.tick()
        self.assertEqual(self.view().reason, "")
        self.host.whole(6 * H + 60)
        before = self.host.whats("wipe")
        self.keeper.ask("later", replace(old, run="r2"))       # the notice of the one that just happened
        self.host.tick()
        self.assertEqual(self.view().reason, "")
        self.assertEqual(before, ["wipe"])

    def test_answer_takes_a_button_up_at_once(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.tick()
        self.keeper.ask("later", self.view())
        self.host.published.clear()
        self.keeper.answer()
        self.assertEqual(self.host.published[-1].respawn.reason, "later")
        self.assertEqual(self.host.sent, [])

    # Once after the next start
    def test_once_right_after_the_start_and_never_again(self):
        self.keeper.choose(KEY, once=True)
        self.host.start("r1")
        self.host.whole(120)
        self.assertEqual(self.host.whats(), ["list", "wipe"])  # no save needed: just loaded, nobody in
        self.assertEqual(self.keeper.plan(KEY).once, NO)
        self.host.start("r2")
        self.host.whole(H)
        self.assertEqual(self.host.whats("wipe"), ["wipe"])

    def test_once_switched_on_while_it_runs_waits_for_the_next_start(self):
        self.host.start("r1")
        self.host.tick()
        self.keeper.choose(KEY, once=True)
        self.host.tick()
        self.assertTrue(self.view().once_next)
        self.assertEqual(self.view().phase, "off")
        self.host.whole(2 * H)
        self.again()                                           # Connect restarted: still the same start
        self.host.whole(2 * H)
        self.assertEqual(self.host.whats("wipe"), [])
        self.host.start("r2")
        self.host.whole(120)
        self.assertEqual(self.host.whats("wipe"), ["wipe"])

    def test_connect_gone_right_after_the_command_never_repeats_it(self):
        self.keeper.choose(KEY, once=True)
        self.host.start("r1")

        class Gone(BaseException):
            pass

        self.host.fail["wipe"] = Gone()
        with self.assertRaises(Gone):
            self.host.whole(120)
        self.assertEqual(self.keeper.plan(KEY).once, SENT)     # noted before the command
        self.again()
        self.host.whole(3 * H)
        self.host.start("r2")
        self.host.whole(3 * H)
        self.assertEqual(self.host.whats("wipe"), [])
        self.assertEqual(self.keeper.plan(KEY).once, SENT)     # and never called done
        self.keeper.choose(KEY, once=True)
        self.assertEqual(self.keeper.plan(KEY).once, WAITING)

    def test_connect_gone_before_the_command_still_does_it(self):
        self.keeper.choose(KEY, once=True)
        self.host.start("r1", seen=False)

        class Gone(BaseException):
            pass

        self.host.fail["save"] = Gone()
        with self.assertRaises(Gone):
            self.host.whole(11 * 60)
        self.again()
        self.host.whole(11 * 60)
        self.assertEqual(self.host.whats(), ["save", "copy", "list", "wipe"])

    def test_what_counts_as_maybe_carried_out(self):
        for error, sent in ((PrepareError("x"), False), (ConnectionRefusedError(), False), (TimeoutError(), False),
                            (NoReply("x"), True), (ConnectionResetError(), True), (ObservationError("x"), True),
                            (RuntimeError(), True)):
            with self.subTest(error=type(error).__name__):
                self.host = FakeHost(self.clock, self.path)
                self.keeper = self.host.keeper
                self.keeper.choose(KEY, hours=6, once=True)
                self.host.start("r" + type(error).__name__)
                self.host.fail["wipe"] = error
                self.host.whole(80)
                self.assertEqual(self.keeper.plan(KEY).once, SENT if sent else WAITING)
                self.assertEqual(self.view().reason, "unsure" if sent else "answer")
                self.host.fail.clear()
                self.host.whole(20 * 60)
                self.assertEqual(self.host.whats("wipe"), [] if sent else ["wipe"])
                self.keeper.choose(KEY, hours=0, once=False)

    def test_what_cannot_be_noted_is_not_done(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.whole(5 * H)
        with patch("sharever_connect.ark_worlds.write_record", side_effect=OSError("full")):
            self.host.whole(H + 30)
        self.assertEqual(self.host.whats("wipe"), [])
        self.assertEqual(self.view().reason, "disk")
        self.host.whole(16 * 60)
        self.assertEqual(self.host.whats("wipe"), ["wipe"])

    def test_nothing_escapes_into_the_engine(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        for name in ("tick", "skip", "view"):
            with patch.object(WildRespawn, name, side_effect=RuntimeError("x")):
                if name == "skip":
                    self.host.tick()
                    self.keeper.ask("skip", self.view())
                self.host.tick()
                self.keeper.answer()
                self.assertIsNone(self.keeper.shown(self.host.run, Phase.READY)) if name == "view" else None
        self.host.whole(7 * H)
        self.assertEqual(self.host.whats("wipe"), ["wipe"])

    def test_by_hand_counts_and_so_does_one_without_an_answer(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.whole(5 * H)
        self.host.respawns = self.keeper
        wipe, typed = server_commands.wipe_wild_dinos(), server_commands.typed

        def by_hand(command, outcome):
            with patch.object(server_commands, "_carry_out", return_value=server_commands.Result(outcome)):
                server_commands.carry_out(self.host, command)
            self.host.tick()
            return round((self.view().due_at - self.clock.now) / 60)

        self.assertAlmostEqual(by_hand(wipe, server_commands.Outcome.SILENT), 360, delta=1)
        self.host.whole(H)
        for command, outcome in ((wipe, server_commands.Outcome.NOT_SENT), (wipe, server_commands.Outcome.NOT_SAVED),
                                 (typed("DestroyWildDinoClasses \"Dodo_Character_BP_C\" 1"), server_commands.Outcome.SILENT)):
            self.assertAlmostEqual(by_hand(command, outcome), 300, delta=1)
        self.assertAlmostEqual(by_hand(wipe, server_commands.Outcome.LOST), 360, delta=1)
        self.host.whole(H)
        self.assertAlmostEqual(by_hand(typed("cheat destroywilddinos"), server_commands.Outcome.SILENT), 360, delta=1)

    def test_the_log_holds_no_words_of_a_message(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        with self.assertLogs("sharever_connect.wild_wipe", "INFO") as logged:
            self.host.whole(6 * H + 60, 2)
        text = "\n".join(logged.output)
        self.assertNotIn("Tamed", text)
        self.assertIn("Planned respawn (every few hours): done", text)

    def test_pages_hear_of_changes_only(self):
        self.keeper.choose(KEY, hours=6)
        self.host.start("r1")
        self.host.whole(5 * H, 1)
        self.assertEqual(len(self.host.published), 1)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "wild-respawn.json"
        self.store = RespawnStore(self.path)

    def test_an_unreadable_or_odd_file_means_off(self):
        self.assertEqual(self.store.get(KEY), Plan())
        for text in ("{nope", "[]", '{"version": 2, "worlds": {}}', '{"version": 1, "worlds": {"%s": 7}}' % KEY,
                     json.dumps({"version": 1, "worlds": {KEY: {"hours": 3, "once": "yes", "left": -1}}})):
            self.path.write_text(text, encoding="utf-8")
            self.assertEqual(self.store.get(KEY), Plan(), text)

    def test_a_file_that_cant_be_opened_right_now_is_never_written_over(self):
        self.store.change(KEY, lambda plan: replace(plan, hours=6, left=21600.0))
        before = self.path.read_bytes()
        with patch("sharever_connect.ark_worlds.read_record", side_effect=PermissionError("in use")):
            self.assertEqual(self.store.get(KEY), Plan())
            with self.assertRaises(OSError):
                self.store.change("b" * 32, lambda plan: replace(plan, hours=12))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.get(KEY).hours, 6)

    def test_two_writers_never_undo_each_other(self):
        self.store.change(KEY, lambda plan: replace(plan, hours=6, left=21600.0))
        threads = [threading.Thread(target=lambda n=n: [self.store.change(
            KEY, (lambda plan: replace(plan, hours_at=plan.hours_at + 1)) if n else
            (lambda plan: replace(plan, once_at=plan.once_at + 1))) for _ in range(40)]) for n in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((self.store.get(KEY).hours_at, self.store.get(KEY).once_at), (40.0, 40.0))

    def test_removing_connect_but_keeping_the_worlds_keeps_the_choice(self):
        from sharever_connect.uninstall import SAVE_KNOWLEDGE
        self.assertIn(FILE_NAME, SAVE_KNOWLEDGE)

    def test_the_file_stays_small(self):
        for number in range(wild_wipe_host.WORLD_LIMIT + 5):
            self.store.change(f"{number:032x}", lambda plan: Plan(   # every field as long as it gets
                24, 12345.678901234567, WAITING, "f" * 64, 1766578332.1234567 + number, 1766578332.1234567,
                12345.678901234567, "f" * 64))
        worlds = json.loads(self.path.read_text("utf-8"))["worlds"]
        self.assertEqual(len(worlds), wild_wipe_host.WORLD_LIMIT)
        self.assertLess(self.path.stat().st_size, 64 * 1024)   # read_record's limit

    def test_the_newest_choice_wins_when_a_world_comes_back(self):
        mine = Plan(6, 1000.0, WAITING, "run", hours_at=100.0, once_at=100.0)
        # A friend's PC did the one-time respawn and counted on.
        came = arrived(mine, {"hours": 6, "left": 5000, "once": False, "hoursAt": 100.0, "onceAt": 100.0})
        self.assertEqual((came.hours, came.left, came.once), (6, 5000.0, NO))
        # The owner changed both here while the friend hosted.
        newer = replace(mine, hours=12, left=43200.0, hours_at=200.0, once_at=200.0)
        came = arrived(newer, {"hours": 6, "left": 5000, "once": False, "hoursAt": 100.0, "onceAt": 100.0})
        self.assertEqual((came.hours, came.left, came.once, came.once_run), (12, 43200.0, WAITING, ""))
        # Only the interval changed here: the one-time respawn the friend's PC did stays done.
        came = arrived(replace(mine, hours=12, hours_at=200.0),
                       {"hours": 6, "left": 5000, "once": False, "hoursAt": 100.0, "onceAt": 100.0})
        self.assertEqual((came.hours, came.once), (12, NO))
        # The same choice, done here after that package was made: it stays done.
        for done in (NO, SENT):
            came = arrived(replace(mine, once=done), {"hours": 6, "left": 5000, "once": True, "hoursAt": 100.0,
                                                      "onceAt": 100.0})
            self.assertEqual(came.once, done)
        # An older Connect hosted in between, or the part is odd: unsure about the one-time respawn, so none.
        for odd in (None, 7, {}, {"hours": 5, "left": 1, "once": True, "hoursAt": 1, "onceAt": 1},
                    {"hours": 6, "left": 1, "once": True, "hoursAt": 1, "onceAt": 1e18},
                    {"hours": 6, "left": 1, "once": 1, "hoursAt": 1, "onceAt": float("nan")}):
            came = arrived(mine, odd)
            self.assertEqual((came.hours, came.left, came.once), (6, 21600.0, NO), odd)
        self.assertEqual(arrived(Plan(), travelling(Plan())), Plan())
        self.assertIsNone(clean_travelling(travelling(Plan()) | {"hours": True}))

    def test_an_older_connect_reads_the_package(self):
        play = {"maxPlayers": 6, "pve": None, "gamma": None, "damage": None, "passwordProtected": False,
                "crashProtection": True, "wildRespawn": travelling(Plan(6, 100.0))}
        from sharever_connect.world_access import valid_travelling
        inside = {k: v for k, v in play.items() if k not in ("crashProtection", "wildRespawn")}
        self.assertTrue(valid_travelling(inside))              # what "play" itself holds, as every version knows it
        read = world_handoff._play({"play": inside, "crashProtection": True, "wildRespawn": play["wildRespawn"]})
        self.assertEqual(read, play)
        self.assertNotIn("wildRespawn", world_handoff._play({"play": inside}))

    def test_a_package_carries_it_beside_play(self):
        from sharever_connect import world_saves
        from sharever_connect.ark_worlds import World
        from tests.test_handover import KEY as WEB_KEY, WORLD_ID, write_saves
        from tests.test_world_access import Mirror
        root = self.path.parent
        world = World(WEB_KEY, "TheIsland", "Crew Island", str(root / "here"), has_verified_save=True, studio=True,
                      managed_epoch=4, session_name="Crew Island")
        write_saves(world, b"save")
        with patch("sharever_connect.server_preparation._plain", return_value=True):
            snapshot = world_saves.take(world, "autosave")[0]
            for pc in ("owner", "crew"):
                (root / pc).mkdir()
            owner = ArkHosting(root / "owner" / "host.json", lambda evidence: None, protection=Mirror())
            owner.respawns.choose(WEB_KEY, hours=12, once=True)
            package = world_handoff.export_package(world, snapshot, root / "out", world_id=WORLD_ID, host_epoch=4,
                                                   play=owner.travelling(WEB_KEY))
        import zipfile
        with zipfile.ZipFile(package.path) as archive:
            metadata = json.loads(archive.read(world_handoff.METADATA))
        self.assertNotIn("wildRespawn", metadata["play"])
        self.assertEqual((metadata["wildRespawn"]["hours"], metadata["wildRespawn"]["once"]), (12, True))
        crew = ArkHosting(root / "crew" / "host.json", lambda evidence: None, protection=Mirror())
        crew.respawns.arrived(WEB_KEY, package.play)
        self.assertEqual((crew.respawns.plan(WEB_KEY).hours, crew.respawns.plan(WEB_KEY).once), (12, WAITING))


class CommandTests(unittest.TestCase):
    def test_what_came_of_it_is_told_by_whether_it_went_out(self):
        engine = SimpleNamespace(_command=lambda run, world, operation, *, send: send(1, "x"))

        def control(error=None, before=None):
            def run(_port, _password, body, *, sending, reply_seconds):
                self.assertEqual((body, reply_seconds), (b"DestroyWildDinos", server_commands.SLOW_REPLY_SECONDS))
                if before is not None:
                    raise before
                sending()
                if error is not None:
                    raise error
            return patch.object(server_commands, "_control", run)

        for fake, outcome in ((control(), "SILENT"), (control(before=ObservationError("password")), "NOT_SENT"),
                              (control(before=ConnectionResetError()), "NOT_SENT"), (control(NoReply("x")), "LOST"),
                              (control(ObservationError("odd answer")), "LOST")):
            with fake:
                self.assertEqual(server_commands.wipe(engine, None, None).name, outcome)
        engine._command = Mock(side_effect=PrepareError("firewall"))
        self.assertEqual(server_commands.wipe(engine, None, None).name, "NOT_SENT")

    def test_nothing_from_sharever_app_can_ask_for_it(self):
        self.assertNotIn("DestroyWildDinos", {action.value for action in AdminAction})


class EngineTests(unittest.TestCase):
    """The few lines in ark_hosting: observe() drives it, with everything outside faked."""

    def setUp(self):
        from sharever_connect.ark_hosting import Ports, Run
        from sharever_connect.ark_local_protocol import GameQuery
        from sharever_connect.ark_worlds import World
        from tests.test_world_access import Mirror
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = World(KEY, "TheIsland", "The Island", str(root / "install"))
        self.host = ArkHosting(root / "host.json", lambda evidence: None, protection=Mirror())
        self.host.worlds[KEY] = self.world
        self.now, self.commands, self.players = 1000.0, [], 0
        self.host._write(run=Run(KEY, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0, ready=False))
        self.enterContext(patch("sharever_connect.ark_hosting.time.monotonic", lambda: self.now))
        for name, value in (("_process", Mock(pid=481)), ("_safe_firewall", True), ("_reachability", {}),
                            ("_shown", True), ("_resources", (None, None))):
            self.enterContext(patch.object(self.host, name, return_value=value))
        self.enterContext(patch("sharever_connect.ark_hosting.unthrottle"))
        self.enterContext(patch.object(self.host, "_query", side_effect=lambda *a: GameQuery("s", "TheIsland",
                                                                                              self.players)))
        self.enterContext(patch.object(self.host, "_command", side_effect=self.command))

    def command(self, _run, _world, operation, *, send=None, **_):
        if operation is LocalOperation.PLAYERS:
            return self.players
        if send is not None:
            with patch.object(server_commands, "_control",
                              lambda *args, sending, **_more: (sending(), self.commands.append("wipe"), b"")[2]):
                return send(1, "x")
        self.commands.append(operation.action)

    def test_observe_does_the_one_time_respawn_of_a_fresh_start(self):
        self.host.respawns.choose(KEY, once=True)
        for _ in range(40):
            self.now += 2.5
            self.host.observe()
        self.assertEqual(self.commands, ["wipe"])
        self.assertIsNone(self.host.evidence.respawn)
        self.assertEqual(self.host.evidence.phase, Phase.READY)

    def test_the_higher_of_the_two_player_counts_is_used(self):
        from sharever_connect.ark_local_protocol import GameQuery
        self.host.respawns.choose(KEY, once=True)
        self.host._query.side_effect = lambda *a: GameQuery("s", "TheIsland", 1)   # still joining: not in the list yet
        for _ in range(40):
            self.now += 2.5
            self.host.observe()
        self.assertEqual(self.commands, [AdminAction.BROADCAST])

    def test_a_broken_respawn_never_reaches_observe(self):
        with patch.object(self.host.respawns, "_tick", side_effect=RuntimeError("x")):
            self.host.observe()
        self.assertEqual(self.host.evidence.phase, Phase.READY)

    def test_by_hand_from_live(self):
        self.host.respawns.choose(KEY, hours=6)
        self.host.observe()
        self.now += 100
        self.host.observe()
        with patch.object(server_commands, "_save_first", return_value=""):
            result = server_commands.carry_out(self.host, server_commands.wipe_wild_dinos())
        self.assertEqual((result.outcome.name, self.commands), ("SILENT", ["wipe"]))
        self.host.observe()
        self.assertAlmostEqual(self.host.evidence.respawn.due_at - self.now, 6 * H, delta=3)


class LongRun(unittest.TestCase):
    """Weeks of a world's life with everything going wrong at random, watched by a checker that knows nothing of how
    it is done: only what reached ARK, when, and who was really in."""

    def life(self, seed, days):
        dice = random.Random(seed)
        clock = FakeTime()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(folder) / "wild-respawn.json"
        stored = {}

        # The file is kept in memory here (its own tests write it for real): weeks of 5 minute writes.
        def write(where, data):
            if trouble["disk"] and dice.random() < 0.5:
                raise OSError("full")
            stored[where] = json.dumps(data)

        def read(where, default=None, checked=False):
            return json.loads(stored[where]) if where in stored else default

        trouble = {"disk": False}
        self.enterContext(patch("sharever_connect.ark_worlds.write_record", write))
        self.enterContext(patch("sharever_connect.ark_worlds.read_record", read))
        self.enterContext(patch.object(wild_wipe_host, "time", clock))
        host = FakeHost(clock, path)
        runs = 0
        ran = 0.0                      # awake running time, the checker's own count
        mark = {"wiped": -1e9, "later_until": -1e9, "changed": 0.0, "skipped": -1e9, "once_set": 0, "once_done": 0, "run_ready": 0.0}
        hours = dice.choice((6, 12, 24))
        host.keeper.choose(KEY, hours=hours)
        tally = {"wipe": 0, "warned": 0, "empty": 0, "once": 0, "skip": 0, "later": 0, "sleep": 0, "moved": 0}
        seen = 0                       # how much of host.sent was checked
        awake = {}                     # clock at a message -> running time then

        def start(fresh=True):
            nonlocal runs
            runs += 1
            host.start(f"run{runs}", seen=fresh)
            mark["run_ready"], mark["run_from"] = ran, clock.now
            mark["ever_in"] = False
            mark["fresh"] = fresh
            if mark["once_set"] > mark["once_done"]:
                mark["later_until"] = -1e9                     # the one after this start was asked for as well

        def check():
            nonlocal seen
            for index in range(seen, len(host.sent)):
                at, what, detail, went = host.sent[index]
                awake[index] = ran
                if what != "wipe":
                    continue
                self.assertFalse(host.busy, "while busy")
                maybe = went != "ok"
                if went in ("PrepareError", "TimeoutError"):
                    continue           # certainly never went out
                before = [item for item in host.sent[:index] if item[0] >= mark["run_from"]]
                since = [item for item in before if item[0] > mark.get("last_at", -1)]
                saved = [item for item in since if item[1] in ("save", "copy")][-2:]
                proven = [item[1:] for item in saved] == [("save", None, "ok"), ("copy", None, "ok")] \
                    and at - saved[0][0] <= 600
                just_loaded = mark["fresh"] and not mark["ever_in"] and ran - mark["run_ready"] <= SETTLE + 60 \
                    and mark["once_set"] > mark["once_done"]
                self.assertTrue(proven or just_loaded, f"no confirmed save before it: {before[-5:]} {mark} {ran}")
                listed = [item for item in since if item[1] == "list"][-1]
                if host.players != 0 or listed[3] != "ok":
                    said = [(n, item) for n, item in enumerate(host.sent[:index]) if item[1] == "say"
                            and item[0] >= mark["run_from"] and item[0] > mark.get("last_at", -1) and item[3] == "ok"]
                    self.assertEqual([item[2] for _n, item in said[-3:]], [warning(15), warning(5), warning(1)])
                    first, second, third = (n for n, _item in said[-3:])
                    self.assertGreaterEqual(at - host.sent[first][0], COUNTDOWN)
                    self.assertGreaterEqual(at - host.sent[second][0], 300)
                    self.assertGreaterEqual(at - host.sent[third][0], 60)
                    self.assertGreaterEqual(ran - awake[first], COUNTDOWN - 1, "asleep during the countdown")
                    tally["warned"] += 1
                else:
                    tally["empty"] += 1
                self.assertGreaterEqual(ran, mark["later_until"], "within the hour")
                gap = ran - max(mark["wiped"], mark["changed"], mark["skipped"])
                if hours == 0 or gap < hours * H - 1:
                    self.assertGreater(mark["once_set"], mark["once_done"], f"too soon: {gap / H:.2f} h of {hours}")
                    tally["once"] += 1
                    mark["once_done"] = mark["once_set"]
                elif just_loaded or host.keeper.plan(KEY).once != WAITING:   # one waiting for the next start stays
                    mark["once_done"] = mark["once_set"]
                mark["wiped"], mark["last_at"] = ran, at
                tally["wipe"] += 1
                self.assertFalse(maybe and host.keeper.plan(KEY).once == WAITING
                                 and host.keeper.plan(KEY).once_run == "", "it would come twice")
            seen = len(host.sent)

        def press(what):
            view = host.keeper.shown(host.run, Phase.READY)
            if view is None or view.phase == "off":
                return
            due = view.due_at - clock.now
            host.keeper.ask(what, view)
            if what == "skip":
                mark["skipped"] = ran
                if view.once:
                    mark["once_done"] = mark["once_set"]
            else:
                mark["later_until"] = max(mark["later_until"], ran + min(H, H + due) - 300)
            tally[what] += 1

        errors = (PrepareError("x"), NoReply("x"), ObservationError("x"), TimeoutError(), ConnectionResetError())
        start()
        end = clock.now + days * 24 * H
        gone_wrong_until = 0.0
        while clock.now < end:
            view = host.keeper.shown(host.run, Phase.READY)
            near = view is not None and view.due_at - clock.now < 1200
            step = dice.uniform(2, 20) if near else dice.uniform(5, 90)
            if dice.random() < 0.004:
                step = dice.uniform(60, 299)                   # a late tick
            elif dice.random() < 0.0004 or near and dice.random() < 0.003:
                step = dice.uniform(301, 20 * H)               # the PC slept
                tally["sleep"] += 1
            slept = step > 300
            if dice.random() < 0.01:
                host.players = dice.choice((0, 0, 1, 3, None))
            if dice.random() < 0.0015 or near and dice.random() < 0.002:
                gone_wrong_until = clock.now + dice.uniform(30, 1800)
                kind = dice.choice(("say", "save", "copy", "wipe", "list", "disk", "busy"))
                if kind == "disk":
                    trouble["disk"] = True
                elif kind == "busy":
                    host.busy = True
                else:
                    host.fail[kind] = True if kind == "copy" else (lambda: dice.choice(errors)
                                                                   if dice.random() < 0.7 else None)
            elif clock.now > gone_wrong_until:
                host.fail.clear()
                trouble["disk"] = host.busy = False
            before = clock.now
            if dice.random() < 0.0008 or near and dice.random() < 0.002:
                press(dice.choice(("skip", "later")))
            if dice.random() < 0.05 and near:
                moment = dice.choice(("save", "list"))
                host.during[moment] = lambda m=moment: (press(dice.choice(("skip", "later"))) if dice.random() < 0.5
                                                        else setattr(host, "players", 1))
            if host.players != 0:
                mark["ever_in"] = True
            clock.now += step
            if not slept:
                ran += step
            else:
                mark["ever_in"] = True                         # after a sleep the start is long past
            tick_from = clock.now
            host.keeper.tick(host.run, host.worlds[KEY], host.players)
            host.during.clear()
            check()
            ran += clock.now - tick_from
            if dice.random() < 0.0004 or near and dice.random() < 0.001:
                choice = dice.random()
                trouble["disk"] = False
                if choice < 0.35:                              # the world stops, or its server crashes, and starts
                    clock.now += dice.uniform(60, 10 * H)
                    start()
                elif choice < 0.6:                             # Connect restarts, the world runs on
                    old = host
                    host = FakeHost(clock, path)
                    host.run, host.players, host.sent = old.run, old.players, old.sent
                    mark["ever_in"], mark["fresh"], mark["run_ready"] = True, False, ran
                elif choice < 0.8:
                    host.keeper.choose(KEY, once=True)
                    if host.keeper.plan(KEY).once == WAITING:
                        mark["once_set"] = mark["once_done"] + 1
                elif choice < 0.9:
                    chosen = dice.choice((6, 12, 24))
                    if chosen != hours:
                        hours, mark["changed"] = chosen, ran
                        host.keeper.choose(KEY, hours=chosen)
                else:                                          # to a friend's PC and back
                    host.keeper.store.change(KEY, lambda plan: arrived(plan, travelling(plan)))
                    host.run = None
                    start()
            self.assertLess(clock.now - before, 40 * H)
        return tally

    def test_weeks_with_everything_going_wrong(self):
        total = {}
        for seed in range(12):
            for key, count in self.life(seed, days=21).items():
                total[key] = total.get(key, 0) + count
        # It isn't safe by never doing anything.
        self.assertGreater(total["warned"], 50, total)
        self.assertGreater(total["empty"], 50, total)
        self.assertGreater(total["once"], 3, total)
        self.assertGreater(min(total["skip"], total["later"], total["sleep"]), 20, total)

    def test_a_calm_month_comes_exactly_as_often_as_chosen(self):
        clock = FakeTime()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "wild-respawn.json"
        self.enterContext(patch.object(wild_wipe_host, "time", clock))
        host = FakeHost(clock, path)
        host.keeper.choose(KEY, hours=6)
        host.start("r1")
        host.whole(30 * 24 * H, 2, step=20)
        self.assertIn(len(host.whats("wipe")), (118, 119, 120))
        self.assertEqual(len(host.whats("say")) // 3, len(host.whats("wipe")))


if __name__ == "__main__":
    unittest.main()
