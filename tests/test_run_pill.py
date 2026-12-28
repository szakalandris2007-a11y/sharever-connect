"""27 Dec, the owner: how long the server has been running, on the world's picture and on its page, also for a world on a
friend's PC. Always since ARK's server was started there, and only when that is known."""

import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import components, world_state
from sharever_connect.command_qt import site_time
from sharever_connect.views import run_pill
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from sharever_connect.views.run_pill import RunPill, since, words
from tests import test_true_data
from tests.test_friends import WORLD
from tests.test_true_data import ROW, RUNS

HOUR = 3600


def ctx(evidence=None, ahead=0):
    return NS(hosting=NS(evidence=evidence), device=NS(session=NS(clock_ahead=ahead)))


def here(world=WORLD.replace("-", ""), running=True, started=1000.0):
    return NS(process_running=running, world=world, started_at=started)


class SinceTests(unittest.TestCase):
    def test_a_world_here_since_its_server_was_started(self):
        row = {**RUNS, "hostIsThisDevice": True, "runningSince": "2026-12-27T09:00:00Z"}
        for source in (("local", NS(key=WORLD.replace("-", ""))), ("web", row)):
            self.assertEqual(since(ctx(here()), source), 1000.0, "this PC knows it best")
        self.assertIsNone(since(ctx(here(world="other")), ("local", NS(key=WORLD.replace("-", "")))))
        for evidence in (None, here(running=False), here(running=None)):
            self.assertIsNone(since(ctx(evidence), ("web", row)), "it began or ended here a moment ago")

    def test_a_world_on_another_pc_as_that_pc_said(self):
        said = datetime(2026, 12, 27, 9, tzinfo=timezone.utc).timestamp()
        row = {**RUNS, "runningSince": "2026-12-27T09:00:00.000Z"}
        self.assertEqual(since(ctx(), ("web", row)), said)
        self.assertEqual(since(ctx(ahead=-7200), ("web", row)), said - 7200, "this PC's clock is two hours behind")
        for unknown in (None, "", "soon", 5):
            self.assertIsNone(since(ctx(), ("web", {**RUNS, "runningSince": unknown})))
        self.assertIsNone(since(ctx(), ("web", RUNS)), "a site that doesn't say it")

    def test_words(self):
        for gone, said in ((-500, "Running"), (0, "Running"), (59, "Running"), (60, "Running · 1 min"),
                           (HOUR, "Running · 1 h"), (2 * HOUR + 14 * 60 + 59, "Running · 2 h 14 min"),
                           (47 * HOUR + 59 * 60, "Running · 47 h 59 min"), (73 * HOUR, "Running · 3 days")):
            self.assertEqual(words("Running", 10_000, 10_000 + gone), said)
        self.assertEqual(words("Running", None), "Running")


class PillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        components.apply_theme(cls.app)

    def setUp(self):
        self.now = 1_000_000.0
        self.enterContext(patch.object(run_pill, "time", NS(time=lambda: self.now)))
        self.pill = RunPill()
        self.addCleanup(self.pill.deleteLater)

    def said(self):
        return self.pill.text.text()

    def test_it_goes_on_by_itself_while_it_can_be_seen(self):
        self.pill.run("Running", "success", self.now - 125)
        self.assertEqual(self.said(), "Running · 2 min")
        self.assertFalse(self.pill.turn.isActive(), "not on screen: no ticks")
        self.pill.show()
        self.assertTrue(self.pill.turn.isActive())
        self.assertTrue(55_000 < self.pill.turn.interval() <= 56_000, "just after the next minute")
        with patch.object(components, "repolish", side_effect=AssertionError("only the words change")):
            self.now += 55.2
            self.pill.look()
            self.pill.run("Running", "success", self.now - 180.2)   # a page that draws itself again
        self.assertEqual((self.said(), self.pill.accessibleName()), ("Running · 3 min", "Status: Running · 3 min"))
        self.pill.hide()
        self.assertFalse(self.pill.turn.isActive())
        self.now += HOUR
        self.pill.show()
        self.assertEqual(self.said(), "Running · 1 h 3 min", "right as soon as it is seen again")

    def test_another_state_has_no_time(self):
        self.pill.show()
        self.pill.run("Running", "success", self.now - 300)
        self.assertIn("Running since", self.pill.toolTip())
        self.pill.set("Stopping", "warning")
        self.assertEqual((self.said(), self.pill.toolTip(), self.pill.property("tone")), ("Stopping", "", "warning"))
        self.assertFalse(self.pill.turn.isActive())
        self.pill.run("Running", "success", None)
        self.assertEqual((self.said(), self.pill.toolTip()), ("Running", ""))
        self.pill.run("Running", "success", self.now - 20)
        self.assertEqual(self.said(), "Running", "the first minute")
        self.assertTrue(39_000 < self.pill.turn.interval() <= 41_000)


class ReportTests(test_true_data.ReportTests):
    """What the PC that runs a world says of it, for everyone else's Connect."""
    locals().update({n: None for n in dir(test_true_data.ReportTests) if n.startswith("test_")})

    def report(self, started, ahead=0, phase=None):
        jobs, kind = self.jobs(2)
        jobs.hosting.evidence.started_at = started
        jobs.hosting.evidence.phase = phase or jobs.hosting.evidence.phase
        jobs.worker.device.clock_ahead = ahead
        return kind.reported_worlds(jobs)[WORLD]

    def test_since_when_it_runs(self):
        nine = datetime(2026, 12, 27, 9, tzinfo=timezone.utc).timestamp()
        self.assertEqual(self.report(nine + .7)["startedAt"], "2026-12-27T09:00:00Z")
        self.assertEqual(self.report(nine + HOUR, ahead=HOUR)["startedAt"], "2026-12-27T09:00:00Z",
                         "this PC's clock is an hour ahead: sharever.app hears its own time")
        self.assertNotIn("startedAt", self.report(None))
        from sharever_connect.ark_hosting import Phase
        for phase in (Phase.STARTING, Phase.STOPPING):
            self.assertNotIn("startedAt", self.report(nine, phase=phase))

    def test_the_heartbeat_takes_it(self):
        from sharever_connect.device_protocol import ProtocolError, validate
        world = "11111111-1111-4111-8111-111111111111"

        def beat(started):
            return {"contract": 2, "agentVersion": "0.5.9", "reported": {
                "worlds": {world: {"process": "running", "startedAt": started}},
                "capabilities": {"contractMinor": 6, "features": ["worldReport"]}}}
        self.assertTrue(validate("Heartbeat", beat(site_time(time.time()))))
        with self.assertRaises(ProtocolError):
            validate("Heartbeat", beat("this morning"))


class PagesTests(test_true_data.PagesTests):
    locals().update({n: None for n in dir(test_true_data.PagesTests) if n.startswith("test_")})

    def ago(self, seconds):
        return site_time(time.time() - seconds - 5)

    def test_the_card_the_page_and_home_say_the_same(self):
        window = self.window({**ROW, "runningSince": self.ago(2 * HOUR + 14 * 60)})
        window.ctx.ui.set(last_world="Island")
        window.open_view(WORLDS)
        card = self.card(window)
        self.assertEqual(card.tag.text.text(), "Running · 2 h 14 min")
        self.assertIn("Running since", card.tag.toolTip())
        view = window.views[WORLDS]
        view.select(next(key for key in view.rows_by_key() if key[1] == WORLD))
        self.settle()
        self.assertEqual(window.views[HOSTING].state.text.text(), "Running · 2 h 14 min")
        window.open_view(HOME)
        self.settle()
        self.assertEqual(self.pill(window), "Running · 2 h 14 min")

    def test_a_minute_gone_by_builds_no_card_again(self):
        window = self.window({**RUNS, "runningSince": self.ago(HOUR)})
        window.open_view(WORLDS)
        card = self.card(window)
        with patch.object(run_pill, "time", NS(time=lambda: time.time() + 60)):
            card.tag.look()
        self.assertEqual(card.tag.text.text(), "Running · 1 h 1 min")
        self.settle()
        self.assertEqual(card.tag.width(), card.tag.sizeHint().width(), "whole in its corner of the picture")
        self.list_says(runningSince=card.source[1]["runningSince"])
        self.assertIs(self.card(window), card)

    def test_it_goes_with_the_state(self):
        window = self.window({**ROW, "runningSince": self.ago(HOUR)})
        window.open_view(WORLDS)
        self.list_says(status="stopped", runningSince=None)
        self.assertNotIn("·", self.card(window).tag.text.text())
        self.list_says(status="running", runningSince=None)
        self.assertEqual(self.card(window).tag.text.text(), "Running", "not known: no guess")
        self.lost(300)
        self.assertNotIn("Running", self.card(window).tag.text.text())


class HeaderTests(unittest.TestCase):
    def test_the_line_under_it_doesnt_say_it_too(self):
        self.assertEqual(world_state.header(world_state.facts_from_web(
            {**RUNS, "runningSince": "2026-12-27T09:00:00Z"})).line, "On Anna’s PC · 2 playing")


if __name__ == "__main__":
    unittest.main()
