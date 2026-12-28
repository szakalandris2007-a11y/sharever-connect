"""0.4.6: the save handover, visible step by step on the host and on the crew PC, and safe when things go wrong:
a dropped connection, a damaged file, an older save, a restart in the middle and two Start clicks at once."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect.crew_hosting import interrupted_text, offline_text
from sharever_connect.handover_log import HandoverLog, Live, eta_words, live_text, size_words
from tests.test_handover import WORLD_ID

try:
    from tests import test_handover_e2e   # by its module: a test class imported by name runs again here
    from tests.test_handover_e2e import run_now
except Exception:   # noqa: BLE001
    test_handover_e2e = None


def steps(log, world_id=WORLD_ID):
    return [step["step"] for step in log.steps(world_id)]


class LogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clock = [1000.0]
        self.changes = []

    def make(self):
        return HandoverLog(self.root / "handover-log.json", clock=lambda: self.clock[0],
                           on_change=lambda: self.changes.append(1))

    def test_steps_in_order_and_a_new_save_starts_anew(self):
        log = self.make()
        log.note(WORLD_ID, "saved", "Save and stop", side="host", sha256="a" * 64, title="Crew Island")
        log.note(WORLD_ID, "packaged", "1.2 GB", sha256="a" * 64)
        self.assertFalse(log.note(WORLD_ID, "packaged", "1.2 GB"))      # the same step again adds nothing
        self.assertEqual(steps(log), ["saved", "packaged"])
        self.assertEqual((log.side(WORLD_ID), log.title(WORLD_ID)), ("host", "Crew Island"))
        log.note(WORLD_ID, "saved", "During play", sha256="b" * 64)
        self.assertEqual(steps(log), ["saved"])
        self.assertEqual(log.title(WORLD_ID), "Crew Island")
        self.assertTrue(self.changes)

    def test_the_log_file_never_names_whose_pc_it_is(self):
        log = self.make()
        with self.assertLogs("sharever_connect.handover_log", "INFO") as said:
            log.note(WORLD_ID, "receiving", "From Anna’s PC, continuing where it stopped", side="crew", names=("Anna",))
            log.note(WORLD_ID, "failed", interrupted_text("Anna", 0.45), names=("Anna",))
            log.note(WORLD_ID, "failed", offline_text("ANNA-LAPTOP"), names=("ANNA-LAPTOP",))
            log.note(WORLD_ID, "offered", "To Bo, Anna B", side="host", names=("Bo", "Anna", "Anna B"))
            log.note(WORLD_ID, "ready", "Kept as this PC’s newest copy.", names=(None,))
        words = "\n".join(said.output)
        for name in ("Anna", "ANNA", "Bo"):
            self.assertNotIn(name, words)
        self.assertIn("From a crew PC, continuing", words)
        self.assertIn("(code R23)", words)
        self.assertEqual(log.steps(WORLD_ID)[0]["detail"], "From Anna’s PC, continuing where it stopped", "on screen")

    def test_it_survives_a_restart(self):
        log = self.make()
        log.note(WORLD_ID, "receiving", "From Anna’s PC", side="crew", sha256="a" * 64)
        log.note(WORLD_ID, "failed", "The copy from Anna’s PC stopped at 45%.")
        log.progress(WORLD_ID, 10, 100)
        again = self.make()
        self.assertEqual(steps(again), ["receiving", "failed"])
        self.assertEqual(again.live, {})                     # progress is live only
        (self.root / "handover-log.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(self.make().worlds, {})

    def test_progress_speed_and_time_left(self):
        log = self.make()
        log.progress(WORLD_ID, 0, 100 << 20, now=10.0)
        log.progress(WORLD_ID, 10 << 20, 100 << 20, now=12.0)       # 5 MB/s
        live = log.live[WORLD_ID]
        self.assertAlmostEqual(live.speed, 5 << 20)
        self.assertEqual(int(live.fraction * 100), 10)
        self.assertEqual(eta_words(live.eta), "under a minute left")
        text = live_text(live, "Anna")
        self.assertEqual(text, "Getting the latest save from Anna’s PC… 10% · 5.0 MB/s · under a minute left")
        log.note(WORLD_ID, "received", "100 MB")
        self.assertNotIn(WORLD_ID.lower(), log.live)

    def test_a_dropped_connection_says_so(self):
        self.assertEqual(live_text(Live(5, 10, None, "waiting"), "Anna"), "Connection to Anna’s PC lost, retrying…")
        self.assertEqual(live_text(Live(10, 10, None, "verifying")), "Checking the save that arrived…")
        self.assertEqual(size_words(3 << 30), "3.0 GB")
        self.assertEqual(eta_words(600), "about 10 min left")


@unittest.skipUnless(os.name == "nt" and test_handover_e2e is not None, "the hosting engine is Windows-only")
class HandoverStepsTest(test_handover_e2e.TwoPcHandoverTest if test_handover_e2e is not None else unittest.TestCase):
    """The two simulated PCs of test_handover_e2e, each with its own handover log."""

    def setUp(self):
        super().setUp()
        self.host_log = HandoverLog(self.root / "laptop" / "handover-log.json")
        self.pc_log = HandoverLog(self.root / "pc" / "handover-log.json")
        self.sender.log = self.host_log
        self.pc_crew.log = self.pc_log

    def test_each_step_shows_on_both_pcs(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.assertEqual(steps(self.host_log), ["saved", "packaged", "reported", "offered"])
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers, [(3, None, None)])
        self.assertEqual(steps(self.pc_log), ["receiving", "received", "verified", "ready"])
        self.assertNotIn("SHA-256", self.pc_log.steps(WORLD_ID)[2]["detail"])   # final review D6: no jargon
        self.sender.confirmed(WORLD_ID, latest["sha256"])
        self.assertEqual(steps(self.host_log)[-1], "confirmed")

    def test_a_damaged_file_is_refused_and_nothing_starts(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        for world_id, (data, digest, size) in list(self.network.files.items()):
            data = bytearray(data)
            data[len(data) // 2] ^= 0xFF                      # one flipped byte in the middle
            self.network.files[world_id] = (bytes(data), digest, size)
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1][2], "copy")
        self.assertEqual(self.site.claims, [])
        self.assertEqual(steps(self.pc_log)[-1], "failed")
        self.assertIsNone(self.pc_store.newest(WORLD_ID))   # nothing damaged is kept

    def test_an_interrupted_copy_is_noted_and_the_retry_continues(self):
        self.test_an_interrupted_copy_says_where_it_stopped_and_resumes_on_the_next_try()
        # final8: every try starts with a clean list; it says that it continues where the last one stopped.
        self.assertEqual(steps(self.pc_log), ["receiving", "received", "verified", "ready"])
        self.assertIn("continuing where it stopped", self.pc_log.steps(WORLD_ID)[0]["detail"])

    def test_send_copy_now_offers_the_last_save_again(self):
        self.stop_with_final_save()
        self.sender.seed_tick()
        offers = len(self.network.offers)
        self.assertFalse(self.sender.send_now(WORLD_ID))      # one send per world at a time
        self.assertTrue(self.sender.cancel_send(WORLD_ID))
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "held")
        self.assertEqual(steps(self.host_log)[-1], "failed")   # "Cancelled. Nothing more is sent."
        self.assertTrue(self.sender.send_now(WORLD_ID))
        self.assertEqual(steps(self.host_log), ["saved", "packaged"])   # a new send: its own steps
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "sending")
        self.sender.seed_tick()
        self.assertEqual(len(self.network.offers), offers + 1)
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "sent")
        self.assertFalse(self.sender.send_now("00000000-0000-4000-8000-000000000000"))

    def test_an_older_save_never_replaces_a_newer_one(self):
        from sharever_connect.world_handoff import StaleHandoff
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *answer: self.answers.append(answer))
        kept = self.pc_store.newest(WORLD_ID)
        # The same package offered again is "the same or older": the store refuses it and keeps what it has.
        copy = self.root / "again.bin"
        copy.write_bytes(self.network.files[WORLD_ID][0])
        with self.assertRaises(StaleHandoff):
            self.pc_store.accept(WORLD_ID, copy, latest["sha256"], latest["sizeBytes"])
        self.assertEqual(self.pc_store.newest(WORLD_ID)["sha256"], kept["sha256"])

    def test_a_restart_in_the_middle_resumes_and_keeps_the_steps(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.host_log = HandoverLog(self.root / "laptop" / "handover-log.json")   # Connect restarted
        self.assertEqual(steps(self.host_log), ["saved", "packaged", "reported", "offered"])
        self.test_after_a_restart_the_last_save_is_held_for_the_crew()

    def test_two_start_clicks_at_once_claim_once(self):
        """Two crew PCs press Start: sharever.app takes one claim; the other hears it's starting elsewhere."""
        from sharever_connect.social import SocialError
        from sharever_connect.social_qt import start_code
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        claims = []

        def claim_host(world_id, continue_from_last, callback, original=self.site.claim_host, **_):
            if claims:
                error = SocialError("conflict", 409, reason="busy")
                callback(None, "This world is starting or stopping right now.", start_code(error), None)
                return True
            claims.append(world_id)
            return original(world_id, continue_from_last, callback)

        self.site.claim_host = claim_host
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[0], (3, None, None))
        self.assertEqual(self.answers[1][2], "starting_elsewhere")
        self.assertEqual(len(claims), 1)


class DiagnosticsTests(unittest.TestCase):
    def test_handover_check(self):
        from sharever_connect.views.diagnostics import handover_check
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        log = HandoverLog(root / "log.json")
        reports = SimpleNamespace(problem="", pending=lambda: [])
        crew = SimpleNamespace(available=True, log=log, reports=reports)
        ctx = SimpleNamespace(crew=crew)
        self.assertEqual(handover_check(ctx), ("Save copies", "No save copied yet", "neutral"))
        log.note(WORLD_ID, "confirmed", "", title="Crew Island")
        self.assertEqual(handover_check(ctx)[2], "success")
        log.note(WORLD_ID, "failed", "Sharever Network couldn’t offer it.")
        self.assertEqual(handover_check(ctx), ("Save copies", "Crew Island: Sharever Network couldn’t offer it.",
                                               "warning"))
        reports.problem = "Sharever couldn’t be reached. Connect tries again."
        self.assertEqual(handover_check(ctx)[1], reports.problem)
        self.assertIsNone(handover_check(SimpleNamespace(crew=None)))


class PanelTests(unittest.TestCase):
    def test_the_panel_shows_steps_and_the_right_button(self):
        from PySide6.QtWidgets import QApplication
        from sharever_connect.views.handover_panel import HandoverDialog, step_line
        app = QApplication.instance() or QApplication([])
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        log = HandoverLog(root / "log.json")
        log.note(WORLD_ID, "receiving", "From Anna’s PC", side="crew", sha256="a" * 64)
        log.progress(WORLD_ID, 45, 100)
        crew = SimpleNamespace(log=log, sender=None, starting=None, hosts=lambda world_id: False,
                               status=lambda world_id: "Newer save on Anna’s PC: getting it…")
        dialog = HandoverDialog(None, SimpleNamespace(crew=crew, toast=lambda *a: None), WORLD_ID, "Crew Island",
                                web=SimpleNamespace(worlds=[]), host_name="Anna")
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.status.text().startswith("45%"))
        self.assertFalse(dialog.send.isVisibleTo(dialog))
        self.assertFalse(dialog.fetch.isVisibleTo(dialog), "no Get latest save while it's on its way")
        log.note(WORLD_ID, "failed", "The copy from Anna’s PC stopped at 45%.")
        log.live.pop(WORLD_ID, None)
        dialog.refresh()
        self.assertTrue(dialog.retry.isVisibleTo(dialog))
        shown = [row for row in dialog.step_rows if row.isVisibleTo(dialog)]
        self.assertEqual(len(shown), 5)                   # the crew's four steps and what stopped
        self.assertEqual(shown[-1].state, "failed")
        self.assertEqual(step_line({"step": "failed", "at": 0, "detail": "x"})[2], "error")
        dialog.done(0)
        app.processEvents()


class NoticeTests(unittest.TestCase):
    def test_success_and_failure_are_announced_once(self):
        from sharever_connect.views.notify import Notifier
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        log = HandoverLog(root / "log.json")
        log.note(WORLD_ID, "failed", "old failure", title="Crew Island")    # there before Connect started
        notes = []
        notifier = SimpleNamespace(ctx=SimpleNamespace(crew=SimpleNamespace(log=log)), handovers=None,
                                   handover_failed={}, emit=notes.append)
        look = lambda: Notifier.check_handover(notifier)   # noqa: E731
        look()
        self.assertEqual(notes, [])
        log.note(WORLD_ID, "retry", "")
        log.note(WORLD_ID, "failed", "The copy from Anna’s PC stopped at 45%.")
        look()
        log.note(WORLD_ID, "retry", "")
        log.note(WORLD_ID, "failed", "The copy from Anna’s PC stopped at 45%.")
        look()                                              # the same failure again stays quiet
        log.note(WORLD_ID, "ready", "")
        look()
        self.assertEqual([note.kind for note in notes], ["handover_failed", "handover_received"])
        self.assertEqual((notes[1].title, notes[1].body), ("The newest save is here", "On this PC you can now start Crew Island."))


if __name__ == "__main__":
    unittest.main()
