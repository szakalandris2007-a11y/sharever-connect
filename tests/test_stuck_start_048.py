"""TEST2, 2026-12-10: a start cut off by a restart left sharever.app's lock on for good, and Start showed
"Getting ready" on a PC that couldn't host the world.

1. A web start that was running when Connect closed is settled at the next launch: failed when no world
   runs on this PC, so sharever.app's lock (an "uncertain" command and the fence it brings) lifts by itself.
2. Start never shows progress before sharever.app has accepted the start; a refusal shows one card that
   says why and what to do.
"""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect.command_journal import Claim, CommandJournal
from tests.test_commands import PREPARE, WORLD, UnavailableProtection, envelope

NOW = 1_800_000_000
START = PREPARE | {"launch": {}, "requires": {"preparedRevision": 3, "appliedRevision": 3}}


class Journal(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "commands.sqlite3"
        self.journal = self.open()

    def open(self):
        journal = CommandJournal(self.path, protection=UnavailableProtection())
        self.addCleanup(journal.close)
        return journal

    def started(self, kind="world.start", idem="start"):
        claim = Claim.parse(envelope(kind, idem=idem, payload=START if kind == "world.start" else None))
        self.journal.receive("test-a", claim)
        self.journal.begun("test-a", claim.command_id, NOW)
        return claim

    def test_a_start_running_when_connect_closed_is_uncertain_at_the_next_launch(self):
        claim = self.started()
        self.journal.close()                 # the PC restarted while the world was starting
        journal = self.open()
        self.assertEqual(journal.recover_interrupted(), 1)
        self.assertEqual(journal.row("test-a", claim.command_id)["stage"], "uncertain")

    def test_an_unconfirmed_start_is_reported_as_not_run_when_no_world_runs_here(self):
        claim = self.started()
        self.journal.incomplete("test-a", claim.command_id)
        self.assertEqual(self.journal.settle_unstarted("test-a", "closed", NOW), 1)
        row = self.journal.row("test-a", claim.command_id)
        self.assertEqual((row["stage"], row["outcome"]), ("finished", "rejected"))   # not run: the world stays ready
        self.assertEqual([r["id"] for r in self.journal.result_rows("test-a")], [claim.command_id])
        self.assertEqual(self.journal.settle_unstarted("test-a", "closed", NOW), 0)   # once
        self.assertEqual(self.journal.settle_unstarted("test-b", "closed", NOW), 0)   # another link

    def test_a_command_never_begun_is_reported_as_not_run_at_launch(self):
        claim = Claim.parse(envelope("world.start", idem="start", payload=START))
        self.journal.receive("test-a", claim)                # arrived, then Connect closed before it began
        self.journal.close()
        journal = self.open()
        journal.recover_interrupted()
        row = journal.row("test-a", claim.command_id)
        self.assertEqual((row["stage"], row["outcome"]), ("finished", "rejected"))
        self.assertEqual([r["id"] for r in journal.result_rows("test-a")], [claim.command_id])

    def test_a_result_cut_off_while_sending_gets_a_new_try_at_launch(self):
        claim = self.started()
        self.journal.finish("test-a", claim.command_id, "succeeded", "ok", NOW)
        self.journal.attempt("test-a", claim.command_id)
        self.journal.attempt("test-a", claim.command_id)    # two quits mid-send: it was never sent again
        self.assertEqual(self.journal.result_rows("test-a"), ())
        self.journal.close()
        journal = self.open()
        journal.recover_interrupted()
        self.assertEqual([r["id"] for r in journal.result_rows("test-a")], [claim.command_id])

    def test_idle_settles_a_stop_as_done_and_the_rest_as_failed(self):
        stop = Claim.parse(envelope("world.stop", idem="stop", payload={"saveFirst": True, "hostEpoch": 1}))
        save = Claim.parse(envelope("world.save", idem="save", payload={}))
        for claim in (stop, save):
            self.journal.receive("test-a", claim)
            self.journal.begun("test-a", claim.command_id, NOW)
            self.journal.incomplete("test-a", claim.command_id)
        start = self.started(idem="start2")
        self.journal.incomplete("test-a", start.command_id)
        details = {"world.stop": "Already stopped", "other": "Interrupted"}
        self.assertEqual(self.journal.settle_idle("test-a", details, NOW), 2)
        self.assertEqual(self.journal.row("test-a", stop.command_id)["outcome"], "succeeded")
        self.assertEqual(self.journal.row("test-a", save.command_id)["outcome"], "failed")
        self.assertEqual(self.journal.row("test-a", start.command_id)["stage"], "uncertain")   # its own rule
        self.assertEqual(self.journal.settle_idle("test-a", details, NOW), 0)

    def test_a_stop_is_never_guessed(self):
        claim = Claim.parse(envelope("world.stop", idem="stop", payload={"saveFirst": True, "hostEpoch": 1}))
        self.journal.receive("test-a", claim)
        self.journal.begun("test-a", claim.command_id, NOW)
        self.journal.incomplete("test-a", claim.command_id)
        self.assertEqual(self.journal.settle_unstarted("test-a", "closed", NOW), 0)


class Settling(unittest.TestCase):
    """CommandJobs settles an unconfirmed start only when nothing runs or starts on this PC."""

    def jobs(self, phase, running, busy=False, work=None, uptime=120):
        from sharever_connect.ark_hosting import Phase
        from sharever_connect.command_qt import CommandJobs
        journal = SimpleNamespace(calls=[], idle=[], settle_unstarted=lambda device, detail, now: journal.calls.append(
            (device, detail)) or 1, settle_idle=lambda device, details, now: journal.idle.append(details) or 0)
        jobs = CommandJobs.__new__(CommandJobs)
        jobs.journal = journal
        jobs.hosting = SimpleNamespace(busy=busy, evidence=SimpleNamespace(phase=getattr(Phase, phase),
                                                                           process_running=running))
        jobs.worker = SimpleNamespace(device=SimpleNamespace(command_identity="test-a"), work=work, pending=0,
                                      closed=False, fault=lambda: None)
        jobs.opened_at = time.monotonic() - uptime
        jobs.unstarted_checked = 0.0
        return jobs, journal

    def test_nothing_runs_here_so_the_start_failed(self):
        jobs, journal = self.jobs("STOPPED", False)
        jobs._settle_unstarted()
        self.assertEqual(len(journal.calls), 1)
        self.assertIn("closed before the world finished starting", journal.calls[0][1])
        self.assertEqual(jobs.worker.pending, 1)          # the result goes out at once
        self.assertEqual(len(journal.idle), 1)             # and any stop, save or admin request left open

    def test_a_server_that_closed_on_its_own_settles_too(self):
        # Connect and ARK both closed mid-start: the next launch shows "Needs attention" (CRASHED), and
        # nothing runs; before, only STOPPED settled, so the lock stayed.
        for phase in ("CRASHED", "ATTENTION"):
            jobs, journal = self.jobs(phase, False)
            jobs._settle_unstarted()
            self.assertEqual(len(journal.calls), 1, phase)
            self.assertIn("server closed before", journal.calls[0][1])

    def test_a_running_or_starting_world_is_left_to_settle_by_itself(self):
        for phase, running, busy, work, uptime in (("STARTING", True, False, None, 120),
                                                   ("STOPPED", None, False, None, 120),    # not checked yet
                                                   ("STOPPED", False, True, None, 120),    # a start under way
                                                   ("STOPPED", False, False, object(), 120),
                                                   ("STOPPED", False, False, None, 5)):    # just launched
            jobs, journal = self.jobs(phase, running, busy, work, uptime)
            jobs._settle_unstarted()
            self.assertEqual(journal.calls, [], (phase, running, busy, work, uptime))


    def test_an_unanswered_download_question_ends_the_request(self):
        jobs, journal = self.jobs("STOPPED", False)
        rejected = []
        prompt = SimpleNamespace(reject=lambda: rejected.append(1))
        jobs.install_prompt = (prompt, SimpleNamespace(lease=SimpleNamespace(is_set=lambda: False)))
        jobs.prompt_opened = time.monotonic() - 60
        jobs._expire_prompt()
        self.assertEqual(rejected, [])                      # still waiting for an answer
        jobs.prompt_opened = time.monotonic() - 11 * 60
        jobs._expire_prompt()
        self.assertEqual(rejected, [1])                     # no answer in ten minutes: it ends


# --- Start: no progress before sharever.app accepts; a refusal is one card that says why ---------------

class StartRefusals(unittest.TestCase):
    """The click on Start, as the Worlds page's model (WebWorlds) handles it."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make(self, world, code, error="This world is starting or stopping right now. Try again in a moment.",
             minor=12):
        from PySide6.QtWidgets import QWidget

        from sharever_connect.views.web_worlds import WebWorlds
        host = QWidget()
        self.addCleanup(host.deleteLater)
        self.toasts, self.answers = [], []
        test = self

        class Social:
            available = parity = True

            def call(self, path, body, callback, action):
                callback({"worlds": [world]}, None, None)
                return True

            def claim_host(self, world_id, continue_from_last, callback):
                test.claims = getattr(test, "claims", []) + [continue_from_last]
                test.answers.append(callback)
                return True

            def request_world_code(self, world_id, action, callback):
                test.answers.append(lambda epoch, err, c: callback(None, err, c))
                return True

        hosting = SimpleNamespace(evidence=SimpleNamespace(phase=SimpleNamespace(name="STOPPED")), busy=False,
                                  active=lambda: False)
        preparation = SimpleNamespace(busy=False, ready=True)
        self.ctx = SimpleNamespace(social=Social(), hosting=hosting, preparation=preparation, crew=None,
                                   device=SimpleNamespace(command_identity="dev-me", site_minor=minor),
                                   toast=lambda *args: self.toasts.append(args), open_web=lambda path: None)
        web = WebWorlds(self.ctx, host)
        web.load()
        self.code, self.error = code, error
        return web

    def answer(self, web):
        self.answers.pop(0)(None, self.error, self.code)

    def test_no_progress_shows_before_sharever_app_accepts(self):
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None}
        web = self.make(world, None, None)
        web.start(web.worlds[0])
        self.assertIsNone(web.started_here)                 # asked, not accepted: no "Getting ready" yet
        self.assertIn("w1", web.starting)                   # the button says "Starting…" meanwhile
        self.answers.pop(0)(7, None, None)                  # accepted
        self.assertIsNotNone(web.started_here)              # now the start card shows its steps

    def test_an_unfinished_start_elsewhere_is_one_clear_card_not_a_fake_start(self):
        # TEST2: sharever.app lists the world as ready, but refuses every start ("busy"): a start on the
        # laptop never finished. Before: "Getting ready", "Test1 is starting TEST2 right now" and a pill
        # saying it starts on Test1's PC, all at once, while nothing started anywhere.
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "member", "crewName": "Crew",
                 "hostDeviceId": "dev-laptop", "hostName": "Test1", "hostOnline": False}
        web = self.make(world, "starting_elsewhere")
        web.start(web.worlds[0])
        self.answer(web)
        self.assertEqual(self.toasts, [])
        self.assertIsNone(web.started_here)
        self.assertIsNone(web.start_failure)
        blocked = web.blocked
        self.assertEqual(blocked["title"], "TEST2 is stuck on an unfinished start")
        self.assertIn("Test1’s PC", blocked["text"])
        self.assertIn("Open Connect on Test1’s PC", blocked["text"])
        self.assertEqual([label for label, _, _ in blocked["actions"]], ["Try again"])   # no links out to sharever.app (build12, the owner)
        self.assertNotEqual(web.worlds[0]["status"], "starting")   # never shown as starting when it isn't

    def test_two_presses_at_once_never_call_the_other_start_stuck(self):
        """From 2.13 sharever.app itself says when a start never finished: "busy" is a PC that was just first."""
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None,
                 "hostName": "Laptop"}
        web = self.make(world, "starting_elsewhere")
        web.site_minor = lambda: 14
        web.start(web.worlds[0])
        self.answer(web)
        self.assertEqual(web.blocked["title"], "Laptop is starting TEST2")
        self.assertIn("You can join as soon as it’s running", web.blocked["text"])

    def test_a_world_gone_while_start_was_pressed_says_so(self):
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None}
        web = self.make(world, "not_found", "Not found.")
        web.start(web.worlds[0])
        self.answer(web)
        self.assertIsNone(web.start_failure)
        self.assertEqual([toast[0] for toast in self.toasts], ["TEST2 isn’t on Sharever any more"])

    def test_a_fenced_world_gets_the_same_card(self):
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None,
                 "hostName": "Laptop"}
        web = self.make(world, "fenced", "Sharever is holding this world for another PC.")
        web.start(web.worlds[0])
        self.answer(web)
        self.assertEqual(web.blocked["title"], "TEST2 is stuck on an unfinished start")
        self.assertEqual(self.toasts, [])

    def test_a_real_start_elsewhere_says_join_when_running(self):
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None,
                 "hostName": "Laptop"}
        web = self.make(world, "starting_elsewhere")
        web.start(web.worlds[0])
        web.site["w1"] = {**world, "effectiveStatus": "starting", "startingOn": {"deviceId": "dev-l",
                                                                                 "name": "Laptop"}}
        self.answer(web)
        self.assertEqual(web.blocked["title"], "Laptop is starting TEST2")   # a PC's own name as it is
        self.assertIn("You can join as soon as it’s running", web.blocked["text"])
        self.assertEqual(self.toasts, [])

    def test_a_lock_sharever_app_reports_turns_start_off_before_the_click(self):
        from sharever_connect.views.web_worlds import start_plan
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None,
                 "startLock": {"reason": "unfinished_start", "deviceName": "Laptop", "clearable": False}}
        web = self.make(world, None)
        mode, reason = start_plan(self.ctx, web.worlds[0])
        self.assertEqual(mode, "stuck")
        self.assertIn("Laptop", reason)
        action = web.play_button(web.worlds[0])
        self.assertFalse(action.isEnabled())
        clearable = {**world, "startLock": {**world["startLock"], "clearable": True}}
        web = self.make(clearable, None)
        action = web.play_button(web.worlds[0])
        self.assertEqual(action.text(), "Clear and start here…")
        self.assertTrue(action.isEnabled())

    def test_clear_and_start_here_claims_with_continue(self):
        from unittest.mock import patch
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None,
                 "startLock": {"reason": "unfinished_start", "deviceName": "Laptop", "clearable": True}}
        web = self.make(world, None)
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True):
            web.start(web.worlds[0])
        self.assertEqual(self.claims, [True])

    def test_this_pcs_own_unfinished_start_says_so(self):
        # The laptop (TEST2's host): its own start never finished. Before: "Another PC hosts this world now"
        # and "Getting ready" together.
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": "dev-me",
                 "hostIsThisDevice": True, "hostName": "Laptop"}
        web = self.make(world, "fenced", "Sharever is holding this world.")
        web.start(web.worlds[0])
        self.assertIsNone(web.started_here)
        self.answer(web)
        self.assertIsNone(web.started_here)
        self.assertEqual(self.toasts, [])
        self.assertIn("The last start on this PC didn’t finish", web.blocked["text"])

    def test_an_old_site_starting_the_world_elsewhere_is_not_shown_as_this_pc(self):
        # A site without startingOn: hostIsThisDevice names the last host. The row said "Starting on this
        # PC" with no button, while another PC started it.
        from sharever_connect.views.web_worlds import status_text
        world = {"worldId": "w1", "name": "TEST2", "status": "starting", "role": "owner", "hostDeviceId": "dev-me",
                 "hostIsThisDevice": True, "hostName": "Anna"}
        web = self.make(world, None)
        self.assertFalse(web.worlds[0]["startingHere"])
        self.assertNotIn("this PC", status_text(web.worlds[0]))
        self.assertIsNotNone(web.play_button(web.worlds[0]))
        web.started_here = ("TEST2", time.monotonic(), "STOPPED")   # this PC did start it
        web.worlds = web.shown([world])
        self.assertTrue(web.worlds[0]["startingHere"])


class HostedStart(unittest.TestCase):
    def test_a_start_sent_to_this_pcs_world_shows_steps_only_once_accepted(self):
        from unittest.mock import patch

        from sharever_connect.views import worlds as worlds_view
        answers, toasts = [], []
        fake = SimpleNamespace(
            ctx=SimpleNamespace(social=SimpleNamespace(request_world=lambda w, a, done: answers.append(done) or True),
                                hosting=SimpleNamespace(evidence=SimpleNamespace(phase=SimpleNamespace(name="STOPPED"))),
                                toast=lambda *args: toasts.append(args)),
            requested=set(), web=SimpleNamespace(started_here=None, by_id=dict), refresh=lambda: None)
        world = SimpleNamespace(key="k1", title="Crew Island")
        start = worlds_view.WorldsView.request_start if hasattr(worlds_view, "WorldsView") else None
        if start is None:
            self.skipTest("no WorldsView")
        with patch.object(worlds_view, "web_requests", return_value=True),                 patch.object(worlds_view, "web_world_id", return_value="w1"):
            start(fake, world)
            self.assertIsNone(fake.web.started_here)            # asked, not accepted
            answers.pop()(None, "That world is busy right now.")
            self.assertIsNone(fake.web.started_here)            # refused: no "Starting… · Asking" card
            self.assertEqual(toasts[-1][0], "Couldn’t start Crew Island")
            start(fake, world)
            answers.pop()(None, None)
            self.assertEqual(fake.web.started_here[0], "Crew Island")


class StuckList(unittest.TestCase):
    """contract 2.13: effectiveStatus "stuck", and a stuck refusal that may be cleared."""

    setUpClass = StartRefusals.setUpClass
    make = StartRefusals.make
    answer = StartRefusals.answer

    def test_a_213_list_says_stuck_and_names_the_pc_holding_it(self):
        from sharever_connect.views.web_worlds import pill_text, start_plan, status_text
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "effectiveStatus": "stuck", "role": "owner",
                 "hostDeviceId": "dev-l", "startingOn": {"deviceId": "dev-l", "name": "Laptop"}}
        web = self.make(world, None, minor=13)
        shown = web.worlds[0]
        self.assertEqual(status_text(shown), "Stuck")
        self.assertNotIn("Starting", pill_text(shown))
        self.assertEqual(shown["startLock"]["deviceName"], "Laptop")
        mode, reason = start_plan(self.ctx, shown)
        self.assertEqual(mode, "stuck")
        self.assertIn("Laptop", reason)
        self.assertFalse(web.play_button(shown).isEnabled())

    def test_an_unconfirmed_final_save_refusal_offers_clear_and_says_the_save_may_be_missing(self):
        from unittest.mock import patch
        world = {"worldId": "w1", "name": "TEST2", "status": "ready", "role": "owner", "hostDeviceId": None,
                 "hostName": "Laptop"}
        web = self.make(world, "stuck_unconfirmed", "A start on another PC never finished.")
        web.start(web.worlds[0])
        self.answer(web)
        self.assertEqual(self.toasts, [])
        self.assertIsNone(web.started_here)
        blocked = web.blocked
        self.assertIn("last save from Laptop never reached Sharever", blocked["text"])
        self.assertIn("goes on from the save on this PC", blocked["text"])
        label, action, _ = blocked["actions"][0]
        self.assertEqual(label, "Clear and start here…")
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True) as asked:
            action()
        self.assertIn("may be missing", asked.call_args[0][2])
        self.assertEqual(self.claims[-1], True)               # continueFromLastSave


class StuckReason(unittest.TestCase):
    def test_a_213_stuck_refusal_gets_the_stuck_card(self):
        from sharever_connect.social import SocialError
        from sharever_connect.social_qt import start_code
        self.assertEqual(start_code(SocialError("conflict", 409, reason="stuck")), "fenced")
        clearable = SocialError("conflict", 409, reason="stuck", answer={"clearable": True, "deviceName": "Laptop"})
        self.assertEqual(start_code(clearable), "stuck_clearable")
        self.assertEqual(clearable.device_name, "Laptop")
        unconfirmed = SocialError("conflict", 409, reason="stuck", answer={
            "error": "conflict", "reason": "stuck", "deviceName": "Laptop", "clearable": True,
            "detail": "final_save_unconfirmed"})
        self.assertEqual(start_code(unconfirmed), "stuck_unconfirmed")

    def test_the_sites_409_answer_reaches_the_error(self):
        import io
        import json
        import urllib.error

        from sharever_connect.social import SocialClient, SocialError
        body = {"error": "conflict", "reason": "stuck", "deviceName": "Laptop", "clearable": True,
                "detail": "final_save_unconfirmed"}

        def opener(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 409, "Conflict", {}, io.BytesIO(json.dumps(body).encode()))
        client = SocialClient("https://sharever.app", lambda: "token", opener)
        with self.assertRaises(SocialError) as caught:
            client.claim_host("0e43b95d-0114-4b8f-a76a-eb45ed307098", "k" * 32)
        error = caught.exception
        self.assertEqual((error.reason, error.device_name, error.clearable, error.detail),
                         ("stuck", "Laptop", True, "final_save_unconfirmed"))


class RoleWords(unittest.TestCase):
    def test_a_crew_member_who_can_host_is_not_called_a_player(self):
        from sharever_connect.views.web_worlds import role_text
        self.assertEqual(role_text({"role": "player", "crewName": "Crew"}), "Crew member · can host")
        self.assertEqual(role_text({"role": None, "crewName": "Crew"}), "Crew member · can host")
        self.assertEqual(role_text({"role": "owner"}), "Owner")
        self.assertEqual(role_text({"role": "viewer", "crewName": "Crew"}), "Viewer")
        self.assertEqual(role_text({"role": "player"}), "Player")
        self.assertEqual(role_text({"role": "player", "crewName": "Crew"}, True),
                         "Crew member · doesn’t host (your setting)")
        self.assertEqual(role_text({"role": "player", "crewName": "Crew", "canHost": False}), "Crew member")


class HandoverLogAfterRestart(unittest.TestCase):
    def test_a_copy_under_way_when_connect_closed_shows_as_stopped(self):
        from sharever_connect.handover_log import HandoverLog
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "handover-log.json"
            log = HandoverLog(path)
            log.note("W1", "receiving", "From Laptop", side="crew")
            log = HandoverLog(path)                  # the next launch
            self.assertEqual(log.last("w1")["step"], "failed")
            self.assertIn("Connect was closed before it finished", log.last("w1")["detail"])
            log.note("W2", "ready", side="crew")
            self.assertEqual(HandoverLog(path).last("w2")["step"], "ready")   # a finished one stays as it was


class ClaimKeys(unittest.TestCase):
    def test_a_different_request_never_reuses_an_unsettled_key(self):
        from sharever_connect.social_qt import SocialModel
        with tempfile.TemporaryDirectory() as folder:
            model = SocialModel.__new__(SocialModel)
            model.attempts = Path(folder) / "claims.json"
            plain = model.claim_key("W1", [False, None])
            self.assertEqual(model.claim_key("W1", [False, None]), plain)   # the same request: same key
            self.assertNotEqual(model.claim_key("W1", [True, None]), plain)  # "Clear and start here": new


class PcWords(unittest.TestCase):
    def test_a_pcs_own_name_is_not_called_someones_pc(self):
        from sharever_connect.words import pc_words
        self.assertEqual(pc_words("Anna"), "Anna’s PC")
        self.assertEqual(pc_words("Laptop"), "Laptop")
        self.assertEqual(pc_words("Gaming PC"), "Gaming PC")
        self.assertEqual(pc_words("DESKTOP-4F2K"), "DESKTOP-4F2K")
        self.assertEqual(pc_words("TEST-PC"), "TEST-PC")
        self.assertEqual(pc_words(""), "another PC")
        self.assertEqual(pc_words(None, "your crew"), "your crew")


if __name__ == "__main__":
    unittest.main()
