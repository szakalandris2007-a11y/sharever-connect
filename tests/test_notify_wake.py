"""A notice whose grace runs out while nothing changes still comes (build23 review).

Hosting's ``changed`` came on every poll (2.5 s) before build23, and the Notifier looked again each time: a network
problem that lasted past its grace was announced on the next look. Now ``changed`` comes only when something
moved, so a problem that stays the same was never looked at again: 8 polls with the clock 40 s on each gave no
notice. The Notifier now arms one single-shot timer for the moment the grace ends."""

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect.ark_join import ClientState
from sharever_connect.network_link import PROBLEMS, NetworkMember, NetworkStatus, WorldNetwork
from sharever_connect.views import notify
from sharever_connect.views.state import HostingView

FRIEND = "0b5c6c5e-9a43-4d62-9e9b-1d1f0c2a7e11"
CLEAN = NetworkStatus(state="running", firewall="ok")
REFUSED = NetworkStatus(
    state="running", firewall="ok", problem=PROBLEMS["forbidden"],
    worlds=(WorldNetwork(FRIEND, "guest", problem=PROBLEMS["forbidden"], backend_error="forbidden"),))


def wait_until(app, done, longest=5.0):
    end = time.monotonic() + longest
    while time.monotonic() < end:
        app.processEvents()
        if done():
            return True
        time.sleep(0.005)
    return False


class WakeTests(unittest.TestCase):
    def make(self, clock=None):
        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths

        self.app = QApplication.instance() or QApplication([])
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        self.enterContext(patch("sharever_connect.hosting_panel.ark_client_state", return_value=ClientState.CLOSED))
        jobs = self.jobs = HostingJobs(paths, SimpleNamespace(), self.app)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        self.assertTrue(wait_until(self.app, lambda: jobs.timer.isActive() and not jobs.pending))
        jobs.timer.stop()   # the polls are made here, one at a time
        jobs.engine.observe = lambda: None   # no ARK here: nothing but the network moves
        self.changes = []
        jobs.changed.connect(lambda: self.changes.append(1))
        ctx = SimpleNamespace(view=HostingView(jobs, SimpleNamespace(busy=False)), hosting=jobs, preparation=None,
                              window=None, crew=None, open_view=lambda page: None)
        ui = SimpleNamespace(notifications=True, notify_players=True, invited=True, hosted=True,
                             set=lambda **_: None)
        notifier = self.notifier = notify.Notifier(ctx, ui)
        self.addCleanup(notifier.wake.stop)
        self.now = [1000.0]
        if clock is None:
            notifier.clock = lambda: self.now[0]
        self.notes = []
        notifier.noted.connect(self.notes.append)
        self.seen(CLEAN)
        return jobs, notifier

    def seen(self, status):
        """One poll's network status, as netd's reader hands it to HostingJobs."""
        count = len(self.changes)
        self.jobs.network_seen.emit(status)
        wait_until(self.app, lambda: len(self.changes) > count, longest=0.3)

    def kinds(self):
        return [note.kind for note in self.notes]

    def test_every_way_a_friends_join_ends_without_the_player_is_said_once(self):
        """23 Dec: a player who hosts nothing saw "Joining…" vanish and never learned why."""
        import uuid

        from sharever_connect.ark_join import JoinStage, JoinTarget
        jobs, notifier = self.make()
        jobs.join_target = JoinTarget(FRIEND, "Bea's Island", "TheIsland", 7777, 27015, remote=True)
        for stage in (JoinStage.GAME_CLOSED, JoinStage.ARK_NOT_OPEN, JoinStage.NETWORK_UNAVAILABLE,
                      JoinStage.STEAM_UNAVAILABLE, JoinStage.NO_LAN_PORT, JoinStage.CLIENT_NOT_FOUND,
                      JoinStage.CLIENT_INCOMPATIBLE, JoinStage.JOIN_UNCONFIRMED):
            for _ in range(2):   # and again when the next join ends the same way
                with self.subTest(stage=stage.name):
                    self.notes.clear()
                    jobs.join_id = uuid.uuid4()
                    jobs._join_status(stage)
                    notifier.check()
                    notifier.check()
                    self.assertEqual([(note.kind, note.body) for note in self.notes], [("join_ended", f"Bea's Island: {stage.message}")])
                    self.assertTrue(self.notes[0].feedback, "the answer to Join shows with notices off, too")
        self.notes.clear()
        for stage in (JoinStage.CHECKING, JoinStage.IN_GAME, JoinStage.STILL_LOADING, JoinStage.CONNECTED,
                      JoinStage.CANCELLED):
            jobs._join_status(stage)
            notifier.check()
        self.assertEqual(self.notes, [])

    def test_a_refusal_that_lasts_is_announced_when_its_grace_ends(self):
        jobs, notifier = self.make()
        self.seen(REFUSED)
        self.assertTrue(notifier.wake.isActive(), "a look armed for when the grace ends")
        self.assertTrue(notifier.wake.isSingleShot())
        expected = (notify.GUEST_GRACE + notify.WAKE_MARGIN) * 1000
        self.assertAlmostEqual(notifier.wake.interval(), expected, delta=50)
        polls = len(self.changes)
        for _ in range(8):   # the reviewer's proof: the same status, the clock 40 s on each poll
            self.now[0] += 40
            self.seen(REFUSED)
        self.assertEqual(len(self.changes), polls, "the same status changes nothing")
        self.assertEqual(self.kinds(), [], "the polls alone never announce it")
        notifier.wake.timeout.emit()   # what the armed timer does when the grace has passed
        self.assertEqual(self.kinds(), ["network_problem"])
        self.assertEqual(self.notes[-1].title, "Sharever Network needs attention")
        self.assertFalse(notifier.wake.isActive(), "said once: nothing more to wait for")
        notifier.wake.timeout.emit()
        self.assertEqual(self.kinds(), ["network_problem"], "never said twice")

    def test_the_timer_itself_brings_the_notice(self):
        with patch.object(notify, "GUEST_GRACE", 0.2), patch.object(notify, "WAKE_MARGIN", 0.05):
            jobs, notifier = self.make(clock=time.monotonic)
            self.seen(REFUSED)
            self.assertEqual(self.kinds(), [])
            self.assertTrue(wait_until(self.app, lambda: self.notes, longest=3.0), "the notice came by itself")
        self.assertEqual(self.kinds(), ["network_problem"])

    def test_a_problem_that_clears_in_its_grace_stops_the_timer(self):
        jobs, notifier = self.make()
        self.seen(REFUSED)
        self.assertTrue(notifier.wake.isActive())
        self.now[0] += 30
        self.seen(CLEAN)
        self.assertFalse(notifier.wake.isActive())
        self.assertEqual(self.kinds(), [])

    def test_a_short_problem_waits_only_its_own_grace(self):
        jobs, notifier = self.make()
        problem = PROBLEMS["offline"]
        self.seen(NetworkStatus(state="running", firewall="ok", problem=problem))
        self.assertAlmostEqual(notifier.wake.interval(), (notify.PROBLEM_GRACE + notify.WAKE_MARGIN) * 1000,
                               delta=50)
        self.now[0] += notify.PROBLEM_GRACE + notify.WAKE_MARGIN
        notifier.wake.timeout.emit()
        self.assertEqual(self.kinds(), ["network_problem"])

    def test_nothing_waiting_arms_nothing(self):
        jobs, notifier = self.make()
        for _ in range(3):
            self.now[0] += 40
            notifier.check()
        self.assertFalse(notifier.wake.isActive())


class LeaveTests(unittest.TestCase):
    """"left your world" needs two reads in a row without the member: the second comes from the timer when the
    member list doesn't move again."""

    def test_a_member_who_left_is_told_without_another_change(self):
        from dataclasses import replace
        from sharever_connect.ark_hosting import Evidence, Phase

        app = QApplication.instance() or QApplication([])
        ann = NetworkMember(name="Ann", state="connected", path="direct")
        world = "a" * 8 + "-aaaa-4aaa-8aaa-" + "a" * 12

        def status(*members):
            host = WorldNetwork(world, "host", members=members)
            return NetworkStatus(state="running", worlds=(host,), members=members, firewall="ok")

        live = Evidence(phase=Phase.PLAYING, process_running=True, world="island", players=1)
        view = SimpleNamespace(evidence=replace(live, network=status(ann)), running=True,
                               status=lambda: ("Hosting", "success", 2), world_title=lambda: "Island")
        quiet = SimpleNamespace(connect=lambda *_: None)   # the checks below are made by hand
        ctx = SimpleNamespace(view=view, hosting=SimpleNamespace(busy=False, changed=quiet, completed=quiet),
                              preparation=None, window=None, crew=None, open_view=lambda page: None)
        ui = SimpleNamespace(notifications=True, notify_players=True, invited=True, hosted=True,
                             set=lambda **_: None)
        notifier = self.notifier = notify.Notifier(ctx, ui)
        self.addCleanup(notifier.wake.stop)
        notes = []
        notifier.noted.connect(notes.append)
        notifier.check()   # Ann is connected
        view.evidence = replace(live, network=status())
        notifier.check()   # gone in one read: not yet
        self.assertEqual([n.kind for n in notes], [])
        self.assertTrue(notifier.wake.isActive())
        self.assertEqual(notifier.wake.interval(), notify.LEAVE_RECHECK * 1000)
        notifier.wake.timeout.emit()   # the next read, with nothing changed meanwhile
        self.assertEqual([(n.title, n.body) for n in notes], [("A friend left your world", "Ann")])
        self.assertFalse(notifier.wake.isActive())
        self.assertIsNotNone(app)


if __name__ == "__main__":
    unittest.main()
