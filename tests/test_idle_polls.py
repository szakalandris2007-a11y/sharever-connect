"""An idle Connect stays idle: hosting's poll (every 2.5 s) refreshes nothing when it found nothing new.

22 Dec, build22: the installed app, its window open on Home and no world running, used 5.8 % of a core. Every
poll emitted hosting's ``changed`` three times (the poll's submit, the evidence with a new read time, the worlds
it found) and ``completed`` once, and each refreshed every page, walked the deleted worlds' folder and had the
server mods look at the disk again."""

import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.ark_join import ClientState
from tests import test_ui

IDLE = Evidence(phase=Phase.STOPPED, process_running=False)


def wait_until(app, done, longest=10.0):
    end = time.monotonic() + longest
    while time.monotonic() < end:
        app.processEvents()
        if done():
            app.processEvents()
            return True
        time.sleep(0.005)
    return False


class HostingPollTests(unittest.TestCase):
    def make(self):
        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths

        self.app = QApplication.instance() or QApplication([])
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        self.enterContext(patch("sharever_connect.hosting_panel.ark_client_state", return_value=ClientState.CLOSED))
        jobs = HostingJobs(paths, SimpleNamespace(), self.app)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        self.assertTrue(wait_until(self.app, lambda: jobs.timer.isActive() and not jobs.pending))
        jobs.timer.stop()   # the polls are made here, one at a time
        self.changes = []
        jobs.changed.connect(lambda: self.changes.append(jobs.evidence))
        return jobs

    def poll(self, jobs):
        jobs.poll()
        self.assertTrue(wait_until(self.app, lambda: not jobs.pending and jobs.game_look.done()))

    def test_only_the_step_that_starts_a_world_ends_as_a_start(self):
        jobs = self.make()
        jobs.preparation = SimpleNamespace(busy=False, root=Path("x"), manual=())
        jobs.engine.start = jobs.engine.restore_damaged = lambda *args, **more: None
        ends = []
        jobs.completed.connect(lambda _worlds, _error, action: action and ends.append(jobs.ended_start))
        for step, start in ((lambda: jobs.start("a" * 32, None), True), (lambda: jobs.save(), False),
                            (lambda: jobs.restore_damaged("a" * 32, 1, start=True), True),
                            (lambda: jobs.restore_damaged("a" * 32, 1), False)):
            self.assertTrue(step())
            self.poll(jobs)
            self.assertEqual(ends.pop(), start)

    def test_polls_that_find_nothing_new_change_nothing(self):
        jobs = self.make()
        self.poll(jobs)
        self.changes.clear()
        for _ in range(4):
            self.poll(jobs)
        self.assertEqual(self.changes, [], "an idle poll told the pages something changed")
        self.assertIs(jobs.evidence.process_running, False)

    def test_evidence_that_moved_is_still_told(self):
        jobs = self.make()
        jobs._receive(replace(IDLE, observed_at=1.0))
        self.changes.clear()
        jobs._receive(replace(IDLE, observed_at=2.0))   # only read again
        self.assertEqual(self.changes, [])
        self.assertEqual(jobs.evidence.observed_at, 2.0)   # the newest read is kept all the same
        jobs._receive(replace(IDLE, observed_at=3.0, message="ARK closed unexpectedly."))
        self.assertEqual(len(self.changes), 1)

    def test_a_step_the_player_asked_for_is_told_at_once_and_when_done(self):
        jobs = self.make()
        self.assertTrue(jobs.submit(lambda: None, action=True))
        self.assertEqual(len(self.changes), 1)   # busy: the buttons turn off now
        self.assertTrue(wait_until(self.app, lambda: not jobs.pending))
        self.assertEqual(len(self.changes), 2)   # and back on
        self.assertFalse(jobs.busy)

    def test_a_poll_that_found_other_worlds_is_told(self):
        from sharever_connect.ark_worlds import World
        jobs = self.make()
        jobs.pending += 1
        jobs._complete((World("island", "TheIsland", "Island Crew", "x", True),), "", False)
        self.assertEqual(len(self.changes), 1)
        jobs.pending += 1
        jobs._complete((World("island", "TheIsland", "Island Crew", "x", True),), "", False)
        self.assertEqual(len(self.changes), 1)
        jobs.pending += 1
        jobs._complete((), "", False)
        self.assertEqual(len(self.changes), 2)


class IdleWindowTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_worlds_page_skips_a_poll_that_found_the_same_worlds(self):
        from sharever_connect.views.common import WORLDS
        window = self.make(test_ui.IDLE)
        view = window.views[WORLDS]
        refreshed = []
        view.refresh = lambda *_: refreshed.append(1)
        deleted = []
        view.refresh_deleted = lambda *args: deleted.append(args)
        worlds = test_ui.WORLD_LIST
        self.hosting.completed.emit(worlds, "", False)
        test_ui.settle_reads(self.app)
        self.assertEqual(len(refreshed), 1)
        for _ in range(3):
            self.hosting.completed.emit(worlds, "", False)
            test_ui.settle_reads(self.app)
        self.assertEqual(len(refreshed), 1, "an idle poll refreshed the Worlds page again")
        self.hosting.completed.emit(worlds, "Connect couldn’t finish that server step.", False)
        test_ui.settle_reads(self.app)
        self.assertEqual(len(refreshed), 2)
        self.assertFalse(view.problem.isHidden())
        self.hosting.completed.emit(worlds, "Connect couldn’t finish that server step.", True)
        test_ui.settle_reads(self.app)
        self.assertEqual(len(refreshed), 3)   # a step the player asked for always shows its end

    def test_a_poll_that_goes_fine_clears_the_problem_a_poll_showed(self):
        """build23 review: Hosting kept a poll's problem on screen after the next poll went fine (the refresh on
        every poll had hidden that). A step the player asked for keeps its problem until the next step."""
        from sharever_connect.views.common import HOSTING
        window = self.make(test_ui.IDLE)
        live = window.views[HOSTING].hosting_view
        worlds = test_ui.WORLD_LIST
        problem = "Connect couldn’t finish that server step."
        self.hosting.completed.emit(worlds, problem, False)
        test_ui.settle_reads(self.app)
        self.assertEqual(live.error, problem)
        self.assertEqual(live.problem.text(), problem)
        self.hosting.completed.emit(worlds, "", False)
        test_ui.settle_reads(self.app)
        self.assertEqual(live.error, "")
        self.assertNotEqual(live.problem.text(), problem)
        self.hosting.completed.emit(worlds, problem, True)   # the player's own step failed
        test_ui.settle_reads(self.app)
        self.hosting.completed.emit(worlds, "", False)
        test_ui.settle_reads(self.app)
        self.assertEqual(live.error, problem, "a poll doesn't undo a failed step's message")


if __name__ == "__main__":
    unittest.main()
