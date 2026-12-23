"""Contract 2.13 final-save handover (ClaimHostStuck, migrations 0075/0076): perfect host handover.

1a final_save_pending: Connect says who it waits for and asks again by itself, every 15-30 s, for about 10 minutes,
   until the user stops it, leaves Worlds, or the world starts elsewhere.
1b stuck + detail final_save_unconfirmed (and the older bare reason): the choice, continue from the last save
   sharever.app knows (continueFromLastSave) or wait for that PC.
2  finalSave goes out only with the save Save and stop kept, also after a restart, never after a crash.
3  effectiveStatus over status.
5  Connect says contract minor 13.
"""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import world_saves
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import FINAL_SAVE_RETRY, FINAL_SAVE_WAIT
from sharever_connect.replication import ReplicaSender
from sharever_connect.social import SocialError
from sharever_connect.social_qt import CLAIM_ERRORS, start_code, start_error
from tests.test_crew_hosting import run_now
from tests.test_handover import KEY, WORLD_ID, write_saves
from tests.test_social import WORLD as SOCIAL_WORLD, client as social_client
from tests import test_stuck_start_048 as stuck_start

PENDING = {"error": "conflict", "reason": "final_save_pending", "since": "2026-12-22T10:00:00Z",
           "waitingFor": {"deviceId": "dev-gaming", "name": "Gaming PC"}}
STUCK = {"error": "conflict", "reason": "stuck", "clearable": True, "detail": "final_save_unconfirmed",
         "deviceName": "Laptop"}
BARE = {"error": "conflict", "reason": "final_save_unconfirmed", "waitingFor": {"deviceId": "dev-l", "name": "Laptop"}}


def refused(answer):
    social, opener = social_client({"worlds/claimHost": (409, answer)})
    with self_raises() as caught:
        social.claim_host(SOCIAL_WORLD, "k" * 32)
    return caught.error, opener


class self_raises:
    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        self.error = value
        return isinstance(value, SocialError)


class ClaimAnswerTests(unittest.TestCase):
    """The fake sharever.app answers worlds/claimHost with each 409 shape."""

    def test_1a_final_save_pending_names_the_pc_and_has_no_retry_after(self):
        error, _ = refused(PENDING)
        self.assertEqual((error.code, error.reason, error.waiting_for, error.waiting_for_id, error.since),
                         ("conflict", "final_save_pending", "Gaming PC", "dev-gaming", "2026-12-22T10:00:00Z"))
        self.assertNotIn("retryAfterSec", error.answer)
        self.assertEqual(start_code(error), "final_save_pending")
        self.assertEqual(start_error(error, "start that world here", CLAIM_ERRORS),
                         "Waiting for Gaming PC to finish saving…")

    def test_1b_stuck_with_detail_is_the_choice(self):
        error, _ = refused(STUCK)
        self.assertEqual((error.reason, error.device_name, error.clearable, error.detail),
                         ("stuck", "Laptop", True, "final_save_unconfirmed"))
        self.assertEqual(start_code(error), "stuck_unconfirmed")
        self.assertEqual(start_error(error, "start that world here", CLAIM_ERRORS),
                         "The last save from Laptop never reached sharever.app.")

    def test_1b_the_older_bare_reason_is_treated_the_same(self):
        error, _ = refused(BARE)
        self.assertEqual((error.reason, error.device_name, error.clearable, error.detail),
                         ("final_save_unconfirmed", "Laptop", True, "final_save_unconfirmed"))
        self.assertEqual(start_code(error), "stuck_unconfirmed")
        nameless = SocialError("conflict", 409, reason="final_save_unconfirmed")
        self.assertEqual(start_code(nameless), "stuck_unconfirmed")
        self.assertEqual(start_error(nameless, "start that world here", CLAIM_ERRORS),
                         "The last save from the PC that hosted this world never reached sharever.app.")

    def test_names_from_the_site_are_plain_one_line_text(self):
        error, _ = refused({**PENDING, "waitingFor": {"deviceId": "x y", "name": "<b>Gaming\u202e\nPC</b>"}})
        self.assertEqual(error.waiting_for, "<b>Gaming PC</b>")   # shown with Qt.PlainText, never as markup
        self.assertIsNone(error.waiting_for_id)

    def test_the_continue_resend_carries_continue_from_last_save(self):
        social, opener = social_client({"worlds/claimHost": {"ok": True, "hostEpoch": 9}})
        self.assertEqual(social.claim_host(SOCIAL_WORLD, "k" * 32, True), 9)
        self.assertIs(opener.requests[-1][1]["continueFromLastSave"], True)
        social.claim_host(SOCIAL_WORLD, "j" * 32)
        self.assertNotIn("continueFromLastSave", opener.requests[-1][1])


class RetryRuleTests(unittest.TestCase):
    def test_never_faster_than_15_s_and_about_the_servers_10_minutes(self):
        from sharever_connect.views import web_worlds
        self.assertGreaterEqual(FINAL_SAVE_RETRY, 15)
        self.assertLessEqual(FINAL_SAVE_RETRY, 30)
        self.assertGreaterEqual(web_worlds.WAIT_FOR_PC_RETRY, 15)
        self.assertLessEqual(web_worlds.WAIT_FOR_PC_RETRY, 30)
        self.assertTrue(10 * 60 <= FINAL_SAVE_WAIT <= 12 * 60)
        self.assertEqual(web_worlds.WAIT_FOR_PC_LIMIT, 10 * 60)


class WebWaitTests(unittest.TestCase):
    """Worlds (WebWorlds) with a claim straight to sharever.app (no crew hosting)."""

    setUpClass = stuck_start.StartRefusals.setUpClass
    make = stuck_start.StartRefusals.make

    WORLD = {"worldId": "w1", "name": "TEST2", "status": "stopped", "role": "owner", "hostDeviceId": None,
             "hostName": "Laptop"}

    def web(self, refusal=None, world=None):
        web = self.make(world or self.WORLD, None)
        self.timers = []
        web.later = lambda seconds, run: self.timers.append((seconds, run))
        self.ctx.social.claim_refusals = {"w1": refusal or {"waitingFor": "Gaming PC", "deviceName": None}}
        return web

    def reply(self, epoch, error, code):
        self.answers.pop(0)(epoch, error, code)

    def fire(self):
        seconds, run = self.timers.pop(0)
        self.assertGreaterEqual(seconds, 15)
        run()

    def test_1a_waits_says_who_for_and_asks_again_until_it_is_clear(self):
        web = self.web()
        web.start(web.worlds[0])
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        self.assertEqual(web.blocked["title"], "Waiting for Gaming PC to finish saving")
        self.assertIn("nothing is lost", web.blocked["text"])
        self.assertEqual([label for label, _, _ in web.blocked["actions"]], ["Stop waiting"])
        self.assertEqual((self.toasts, web.start_failure), ([], None))       # a wait, not a failure
        self.assertEqual([seconds for seconds, _ in self.timers], [FINAL_SAVE_RETRY])
        self.fire()
        self.assertEqual(len(self.claims), 2)
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        self.assertEqual(web.blocked["title"], "Waiting for Gaming PC to finish saving")   # still waiting
        self.fire()
        self.reply(7, None, None)                                              # the final save is in
        self.assertIsNone(web.blocked)
        self.assertEqual(web.waits, {})
        self.assertIsNotNone(web.started_here)
        self.assertEqual(self.claims, [False, False, False])                  # never continueFromLastSave
        self.assertEqual(self.timers, [])

    def test_stop_waiting_ends_it_and_no_claim_follows(self):
        web = self.web()
        web.start(web.worlds[0])
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        web.blocked["actions"][0][1]()
        self.assertIsNone(web.blocked)
        self.fire()
        self.assertEqual(len(self.claims), 1)

    def test_leaving_the_page_ends_it(self):
        web = self.web()
        web.start(web.worlds[0])
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        web.left_page()
        self.fire()
        self.assertEqual((len(self.claims), web.waits, web.blocked), (1, {}, None))

    def test_the_world_starting_elsewhere_ends_it(self):
        web = self.web()
        web.start(web.worlds[0])
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        starting = {**self.WORLD, "effectiveStatus": "starting", "step": "world.prepare",
                    "startingOn": {"deviceId": "dev-anna", "name": "Anna"}}
        self.ctx.social.call = lambda path, body, callback, action: callback({"worlds": [starting]}, None, None) or True
        web.load()
        self.assertEqual((web.waits, web.blocked), ({}, None))
        self.fire()
        self.assertEqual(len(self.claims), 1)

    def test_stopping_on_the_old_host_is_no_reason_to_stop_waiting(self):
        web = self.web()
        web.start(web.worlds[0])
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        stopping = {**self.WORLD, "status": "stopping", "hostDeviceId": "dev-gaming", "hostName": "Gaming PC"}
        self.ctx.social.call = lambda path, body, callback, action: callback({"worlds": [stopping]}, None, None) or True
        web.load()
        self.assertIn("w1", web.waits)

    def test_after_the_limit_it_stops_and_says_so(self):
        web = self.web()
        web.start(web.worlds[0])
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        web.waits["w1"]["since"] -= FINAL_SAVE_WAIT
        self.fire()
        self.reply(None, "Waiting for Gaming PC to finish saving…", "final_save_pending")
        self.assertEqual(web.blocked["title"], "Gaming PC hasn’t finished saving TEST2")
        self.assertEqual([label for label, _, _ in web.blocked["actions"]], ["Try again"])
        self.assertEqual((self.timers, web.waits), ([], {}))

    def unconfirmed(self, web):
        web.start(web.worlds[0])
        self.reply(None, "The last save from Laptop never reached sharever.app.", "stuck_unconfirmed")

    def test_1b_offers_continue_or_wait(self):
        web = self.web({"waitingFor": None, "deviceName": "Laptop"})
        self.unconfirmed(web)
        self.assertEqual(web.blocked["title"], "The last save of TEST2 hasn’t arrived")
        self.assertEqual([label for label, _, _ in web.blocked["actions"]], ["Clear and start here…", "Wait for Laptop"])
        self.assertIn("anything played on Laptop after it is lost", web.blocked["text"])
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True):
            web.blocked["actions"][0][1]()
        self.assertEqual(self.claims, [False, True])                           # continueFromLastSave resent

    def test_1b_waiting_asks_again_every_30_s_until_that_pc_confirms(self):
        web = self.web({"waitingFor": None, "deviceName": "Laptop"})
        self.unconfirmed(web)
        web.blocked["actions"][1][1]()                                         # Wait for Laptop
        self.assertEqual(web.blocked["title"], "Waiting for Laptop")
        self.assertEqual([label for label, _, _ in web.blocked["actions"]], ["Stop waiting"])
        self.assertEqual([seconds for seconds, _ in self.timers], [30])
        self.fire()
        self.reply(None, "The last save from Laptop never reached sharever.app.", "stuck_unconfirmed")
        self.assertEqual(web.blocked["title"], "Waiting for Laptop")             # still waiting, no choice yet
        self.fire()
        self.reply(8, None, None)                                              # Laptop confirmed: it starts
        self.assertEqual((web.blocked, web.waits), (None, {}))
        self.assertEqual(self.claims, [False, False, False])

    def test_1b_after_ten_minutes_of_waiting_the_choice_comes_back(self):
        web = self.web({"waitingFor": None, "deviceName": "Laptop"})
        self.unconfirmed(web)
        web.blocked["actions"][1][1]()
        web.waits["w1"]["since"] -= 10 * 60
        self.fire()
        self.reply(None, "The last save from Laptop never reached sharever.app.", "stuck_unconfirmed")
        self.assertTrue(web.blocked["text"].startswith("No word from Laptop in 10 minutes."))
        self.assertEqual([label for label, _, _ in web.blocked["actions"]], ["Clear and start here…", "Wait for Laptop"])
        self.assertEqual(self.timers, [])

    def test_a_name_with_an_ampersand_never_becomes_a_keyboard_shortcut(self):
        web = self.web({"waitingFor": None, "deviceName": "Tom & Jerry"})
        self.unconfirmed(web)
        self.assertEqual(web.blocked["actions"][1][0], "Wait for Tom && Jerry’s PC")


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class CrewWaitTests(unittest.TestCase):
    """CrewHosting's own wait (a crew world): the pause between claims, Cancel, and the card hook."""

    from tests import test_takeover_048 as _takeover
    setUp = _takeover.C1OwnSaveTests.setUp
    done = _takeover.C1OwnSaveTests.done

    def test_it_pauses_at_least_15_s_and_tells_the_card(self):
        waiting = "Waiting for Gaming PC to finish saving…"
        self.social.answers = [(None, waiting, "final_save_pending", None), (6, None, None)]
        slept, seen = [], []
        self.crew.sleep = slept.append
        self.crew.on_wait = lambda world_id, text: seen.append(text)
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertGreaterEqual(sum(slept), 15)
        self.assertEqual(seen, [waiting, None])

    def test_cancel_during_the_pause_stops_without_another_claim(self):
        waiting = "Waiting for Gaming PC to finish saving…"
        self.social.answer = (None, waiting, "final_save_pending", None)

        def sleep(seconds):
            self.crew.cancel(WORLD_ID)
        self.crew.sleep = sleep
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertEqual(len(self.social.calls), 1)
        self.assertEqual(self.answers[-1][2], "cancelled")
        self.assertIsNone(self.crew.starting)

    def test_the_world_starting_elsewhere_ends_the_wait(self):
        waiting = "Waiting for Gaming PC to finish saving…"
        self.social.answers = [(None, waiting, "final_save_pending", None),
                               (None, "This world is starting or stopping right now.", "starting_elsewhere", None)]
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertEqual(self.answers[-1][2], "starting_elsewhere")
        self.assertEqual(len(self.social.calls), 2)
        self.assertEqual(self.crew.waiting, {})


def evidence(running, phase):
    return SimpleNamespace(process_running=running, phase=SimpleNamespace(name=phase))


class Offers:
    def offer_file(self, world_id, path):
        from sharever_connect import world_handoff
        package = world_handoff.read_package(Path(path))
        return {"sha256": package.sha256, "size": package.size}

    def open_world(self, world_id):
        return True


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class FinalSaveSendingTests(unittest.TestCase):
    """finalSave: only the save Save and stop kept, after this run; across restarts; never after a crash."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"first")
        world_saves.take(self.world, "autosave")
        self.engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                      _epoch_retired=lambda world_id, epoch: False, web_deleted=lambda world: False)
        self.clock = [0.0]
        self.sender = self.new_sender()
        self.sender.recovered = True

    def new_sender(self, wall=time.time):
        return ReplicaSender(self.engine, Offers(), self.root / "sent", run_now, now=lambda: self.clock[0],
                             clock=wall)

    def tick(self, sender, *states):
        for state in states:
            self.clock[0] += 5
            sender.tick(state)

    def play(self, sender):
        self.engine.run = SimpleNamespace(world=KEY)
        self.tick(sender, evidence(True, "PLAYING"))

    def save_and_stop(self):
        write_saves(self.world, b"final")
        world_saves.take(self.world, "pre-stop")
        self.engine.run = None

    def test_save_and_stop_sends_final_save(self):
        self.play(self.sender)
        self.save_and_stop()
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))                # not packed yet
        self.tick(self.sender, evidence(False, "STOPPED"))
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))

    def test_a_restart_right_after_the_stop_still_sends_it(self):
        self.play(self.sender)
        self.save_and_stop()                                                  # Connect closes before packing
        restarted = self.new_sender()
        self.tick(restarted, evidence(False, "STOPPED"), evidence(False, "STOPPED"))
        self.assertFalse(restarted.final_pending(WORLD_ID))
        self.assertTrue(restarted.final_ready(WORLD_ID, 4))

    def test_a_restart_after_packing_still_sends_it(self):
        self.play(self.sender)
        self.save_and_stop()
        self.tick(self.sender, evidence(False, "STOPPED"))
        restarted = self.new_sender()
        self.tick(restarted, evidence(False, "STOPPED"), evidence(False, "STOPPED"))
        self.assertTrue(restarted.final_ready(WORLD_ID, 4))

    def test_a_crash_without_a_save_never_sends_it(self):
        self.play(self.sender)
        write_saves(self.world, b"during play")
        world_saves.take(self.world, "autosave")                              # ARK's own save while it ran
        self.engine.run = None                                                # ARK crashed: no final save
        self.tick(self.sender, evidence(False, "CRASHED"))
        restarted = self.new_sender()                                         # and Connect restarts
        self.tick(restarted, evidence(False, "STOPPED"), evidence(False, "STOPPED"), evidence(False, "STOPPED"))
        self.assertFalse(restarted.final_pending(WORLD_ID))                   # its newest save went out ...
        self.assertFalse(restarted.final_ready(WORLD_ID, 4))                  # ... but not as the final one

    def test_running_again_then_crashing_never_reuses_the_last_final_save(self):
        self.play(self.sender)
        self.save_and_stop()
        self.tick(self.sender, evidence(False, "STOPPED"))
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))
        self.sender.clock = lambda: time.time() + 60                          # it runs again a minute later
        self.play(self.sender)
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))
        self.engine.run = None                                                # crash, nothing saved
        restarted = self.new_sender()
        self.tick(restarted, evidence(False, "STOPPED"), evidence(False, "STOPPED"), evidence(False, "STOPPED"))
        self.assertFalse(restarted.final_ready(WORLD_ID, 4))

    def test_a_manual_save_then_a_crash_never_sends_it(self):
        self.play(self.sender)
        write_saves(self.world, b"saved by hand")
        world_saves.take(self.world, "manual")                                # Save while it runs, then a crash
        self.engine.run = None
        restarted = self.new_sender()
        self.tick(restarted, evidence(False, "STOPPED"), evidence(False, "STOPPED"), evidence(False, "STOPPED"))
        self.assertFalse(restarted.final_ready(WORLD_ID, 4))


class EffectiveStatusTests(unittest.TestCase):
    """effectiveStatus is what the cards and the world page show; status when it's absent."""

    BASE = {"worldId": "w1", "name": "TEST2", "status": "stopped", "role": "player", "crewName": "Crew"}

    def test_starting_with_each_step_on_a_crew_pc(self):
        from sharever_connect.views.web_worlds import effective, pill_text, status_text, step_line
        steps = {"claim": "Getting ready", "world.prepare": "Preparing files and mods",
                 "world.applyConfig": "Applying settings", "world.start": "Starting the server"}
        for step, words in steps.items():
            with self.subTest(step=step):
                world = effective({**self.BASE, "effectiveStatus": "starting", "step": step,
                                   "since": "2026-12-22T10:00:00Z",
                                   "startingOn": {"deviceId": "dev-anna", "name": "Anna"}}, "dev-me")
                self.assertEqual(pill_text(world), "Starting on Anna’s PC")
                self.assertEqual(step_line(world), f"{words}…")
                self.assertEqual(status_text(world), f"Starting on Anna’s PC · {words}")
                self.assertEqual(world["siteStatus"], "stopped")

    def test_starting_here_says_this_pc(self):
        from sharever_connect.views.web_worlds import effective, pill_text
        world = effective({**self.BASE, "effectiveStatus": "starting", "step": "claim",
                           "startingOn": {"deviceId": "dev-me", "name": "Desk"}}, "dev-me")
        self.assertEqual(pill_text(world), "Starting on this PC")

    def test_stuck(self):
        from sharever_connect.views.web_worlds import effective, status_text, step_line
        world = effective({**self.BASE, "effectiveStatus": "stuck",
                           "startingOn": {"deviceId": "dev-l", "name": "Laptop"}})
        self.assertEqual((status_text(world), step_line(world)), ("Stuck", ""))
        self.assertEqual(world["startLock"]["deviceName"], "Laptop")

    def test_absent_falls_back_to_status(self):
        from sharever_connect.views.web_worlds import effective, pill_text, step_line
        world = effective({**self.BASE, "status": "running", "hostName": "Anna"})
        self.assertEqual((world["status"], pill_text(world), step_line(world)), ("running", "Running on Anna’s PC", ""))
        self.assertNotIn("siteStatus", world)
        unknown_step = effective({**self.BASE, "effectiveStatus": "starting", "step": "world.later",
                                  "startingOn": {"deviceId": "x", "name": "Anna"}})
        self.assertEqual(step_line(unknown_step), "")                         # no made-up words


class ContractMinorTests(unittest.TestCase):
    from tests import test_device as _device
    setUp, seed, heartbeat = _device.DeviceTests.setUp, _device.DeviceTests.seed, _device.DeviceTests.heartbeat
    reply = _device.DeviceTests.reply

    def test_connect_says_minor_13_to_a_2_13_site_and_the_sites_own_to_an_older_one(self):
        from sharever_connect.device_protocol import SITE_MINOR, validate
        self.assertEqual(SITE_MINOR, 13)
        self.session.command_worker_enabled = True
        self.seed()
        for minor, said in ((13, 13), (12, 12), (11, 11), (14, 13)):
            with self.subTest(minor=minor):
                self.heartbeat(5, minor=minor)
                self.f.advance(5)
                sent = self.f.requests[-1][1]
                self.assertEqual(sent["reported"]["capabilities"]["contractMinor"], said)
                validate("Heartbeat", sent)


class NetworkAnswerTests(unittest.TestCase):
    """network/peers not_announced (409) and payload_too_large (413): plain words, never a crash."""

    def call(self, status, body):
        import contextlib

        from sharever_network.backend import BackendError, HttpBackend

        def opener(request, timeout=None):
            import io
            import json
            import urllib.error
            if status == 200:
                return contextlib.nullcontext(SimpleNamespace(read=lambda: body))
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(
                body if isinstance(body, bytes) else json.dumps(body).encode()))
        site = HttpBackend("https://sharever.test", lambda: "token")
        with patch("sharever_network.backend.open_without_redirects", opener), self.assertRaises(BackendError) as caught:
            site.peers("w1")
        return caught.exception

    def test_each_answer_becomes_a_code_and_plain_words(self):
        from sharever_connect.network_link import PROBLEMS, _world_problem
        cases = ((409, {"error": "not_announced"}, "not_announced", ""),
                 (413, {"error": "payload_too_large"}, "payload_too_large", PROBLEMS["backend"]),
                 (413, b"<html>too big</html>", "payload_too_large", PROBLEMS["backend"]),
                 (200, b"{cut off", "bad_answer", PROBLEMS["backend"]))
        for status, body, code, words in cases:
            with self.subTest(status=status, code=code):
                error = self.call(status, body)
                self.assertEqual(error.code, code)
                self.assertEqual(_world_problem(None, error.code), words)


if __name__ == "__main__":
    unittest.main()
