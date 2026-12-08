"""0.3.5: friends' presence and Join from Friends, and web starts that outlast five minutes."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.ark_hosting import Phase
from sharever_connect.command_execution import START_WAIT, start_wait
from sharever_connect.command_worker import NEEDS_REVIEW
from sharever_connect.estimates import Estimate
from sharever_connect.social import Friends, Person, Presence
from tests.test_social import ALEX, BEA, FRIENDS, WORLD, ScreenTests as SocialScreens, client


def presence(**world):
    return {"online": True, "lastSeenAt": None, "activity": "hosting",
            "world": {"worldId": WORLD, "name": "TestWorld", "running": True, "canJoin": True,
                      "passwordProtected": False, **world}}


class StartWaitTests(unittest.TestCase):
    def host(self, high):
        world = SimpleNamespace()
        return SimpleNamespace(worlds={"k": world}, _expected_start=lambda w: Estimate(high // 2, high, False))

    def test_a_web_start_waits_long_enough_for_a_first_start_with_mods(self):
        self.assertEqual(start_wait(self.host(100), "k"), START_WAIT[0])        # never under 15 min
        self.assertEqual(start_wait(self.host(720), "k"), 1440)                 # twice the estimate
        self.assertEqual(start_wait(self.host(9000), "k"), START_WAIT[1])       # never over 45 min
        self.assertEqual(start_wait(SimpleNamespace(worlds={}), "k"), START_WAIT[0])
        self.assertGreater(START_WAIT[0], 12 * 60)  # the two-PC test's 12-minute first start fits


class AdoptTests(unittest.TestCase):
    def test_a_start_for_the_world_already_running_here_adopts_it(self):
        from unittest.mock import patch

        from sharever_connect.ark_studio_config import Scope
        from sharever_connect.command_execution import Execution, Lease, parse_payload
        from sharever_connect.command_worker import Claim
        from tests.test_commands import PREPARE, WORLD as WEB, envelope

        payload = PREPARE | {"launch": {}, "requires": {"preparedRevision": 3, "appliedRevision": 3}}
        claim = Claim.parse(envelope("world.start", idem="start", payload=payload))
        start = parse_payload(claim)
        scope = Scope(WEB, 3, 1)
        self.assertEqual(claim.scope, scope)
        host = SimpleNamespace(storage_available=True, worlds={}, start_studio=MagicMock(), observe=lambda: None,
                               _superseded=lambda scope: False, web_deleted=lambda world: False,
                               run=SimpleNamespace(studio_scope=scope),
                               evidence=SimpleNamespace(phase=Phase.READY, studio_mods=SimpleNamespace(
                                   scope=scope, mods=start.preparation.active_mods)))
        host._need_idle = MagicMock(side_effect=AssertionError("must not need an idle host"))
        root = Path(self.enterContext(TemporaryDirectory()))
        execution = Execution(host, root)
        execution.studio = MagicMock()
        execution.studio.require_applied.return_value = []
        lease = Lease()
        lease.renew(float("inf"))
        with patch("sharever_connect.command_execution.check_install"),                 patch.object(Execution, "_report", return_value={"report": True}):
            outcome = execution.perform(claim, start, lease)
        self.assertEqual(outcome.state, "succeeded")
        host.start_studio.assert_not_called()                 # no second copy of ARK

        host.run = SimpleNamespace(studio_scope=Scope(WEB, 4, 1))   # a newer revision is running: not ours
        host._need_idle = MagicMock(side_effect=__import__("sharever_connect.preparation_io",
                                                          fromlist=["PrepareError"]).PrepareError("busy"))
        with patch("sharever_connect.command_execution.check_install"):
            outcome = Execution(host, root).perform(claim, start, lease)
        self.assertEqual(outcome.state, "failed")
        host.start_studio.assert_not_called()


class NeedsReviewTests(unittest.TestCase):
    def test_the_notice_goes_once_the_world_is_up(self):
        from sharever_connect.command_qt import CommandJobs

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.web_progress = None
        jobs = CommandJobs(path, MagicMock(), hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        hosting.web_notice = NEEDS_REVIEW
        hosting.evidence = SimpleNamespace(phase=Phase.RUNNING)
        jobs.tick()
        self.assertEqual(hosting.web_notice, NEEDS_REVIEW)   # still loading: keep it
        hosting.evidence = SimpleNamespace(phase=Phase.READY)
        jobs.tick()
        self.assertEqual(hosting.web_notice, "")
        hosting.web_notice = "Another message"
        jobs.tick()
        self.assertEqual(hosting.web_notice, "Another message")
        self.assertNotIn("needs review", NEEDS_REVIEW)


class NetworkWordsTests(unittest.TestCase):
    def test_only_a_refused_token_asks_to_link_again(self):
        from sharever_connect.network_link import PROBLEMS, _world_problem

        self.assertEqual(_world_problem(None, "unauthorized"), PROBLEMS["unauthorized"])
        for code in ("forbidden", "not_running"):
            self.assertNotIn("Link this PC", _world_problem(None, code))
            self.assertIn("Waiting for sharever.app", _world_problem(None, code))

    def test_a_late_heartbeat_keeps_the_network_token(self):
        from sharever_connect.device_session import AUTHORIZATION_GRACE, ConnectionState, DeviceSession

        session = DeviceSession.__new__(DeviceSession)
        session.now = lambda: 100
        session._expires = 1000
        session._credential = SimpleNamespace(token="t", rotation_pending=False)
        session.connection = SimpleNamespace(state=ConnectionState.LOST)
        self.assertEqual(session.network_token(), "t")
        session.connection = SimpleNamespace(state=ConnectionState.RECONNECT)
        self.assertIsNone(session.network_token())
        session.connection = SimpleNamespace(state=ConnectionState.CONNECTED)
        session._expires = 50
        self.assertIsNone(session.network_token())
        self.assertGreaterEqual(AUTHORIZATION_GRACE, 30)


class ReportedWorldsTests(unittest.TestCase):
    def test_the_running_web_world_is_in_the_heartbeat(self):
        from sharever_connect.ark_studio_config import Scope
        from sharever_connect.command_qt import CommandJobs
        from sharever_connect.device_protocol import validate

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.web_progress = None
        hosting.web_notice = ""
        hosting.engine.web_deleted = lambda world: False
        device = MagicMock()
        device.command_identity = "device-1"
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        web = "313dd61d-1683-4022-a691-4919f2d121f2"   # a real sharever.app world id (v4)
        hosting.engine.run = SimpleNamespace(studio_scope=Scope(web, 3, 2))
        hosting.evidence = SimpleNamespace(phase=Phase.RUNNING)
        self.assertEqual(jobs.reported_worlds(), {web: {"process": "starting", "appliedRevision": 3}})
        hosting.evidence = SimpleNamespace(phase=Phase.PLAYING)
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[web]["process"], "running")
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.3.5", "reported": {"worlds": worlds}})
        hosting.engine.run = None
        hosting.evidence = SimpleNamespace(phase=Phase.STOPPED)
        # Stopped here: said so, so the site doesn't keep showing it running (0.3.7).
        self.assertEqual(jobs.reported_worlds(), {web: {"process": "stopped", "appliedRevision": 3}})


class PresenceParsingTests(unittest.TestCase):
    def test_presence_is_read_and_checked_against_the_contract(self):
        doc = json.loads(json.dumps(FRIENDS))
        doc["friends"][0]["presence"] = presence(passwordProtected=True)
        doc["friends"][1]["presence"] = {"online": False, "lastSeenAt": "2026-12-07T10:00:00Z",
                                         "activity": None, "world": None}
        social, _ = client({"social/friends": doc})
        alex, bea = social.friends().friends
        self.assertEqual(alex.presence, Presence(True, "", "hosting", WORLD, "TestWorld", True, True, True))
        self.assertEqual(alex.presence.text(), "Hosting TestWorld")
        self.assertEqual(bea.presence.text(), "Offline")
        self.assertIsNone(Person.read({"userId": ALEX}).presence)   # contract 2.4 answers have none
        doc["friends"][0]["presence"] = {"online": "yes"}
        social, _ = client({"social/friends": doc})
        with self.assertLogs("sharever_connect.social", "WARNING") as logged:
            friends = social.friends().friends
        self.assertEqual([friend.user_id for friend in friends], [BEA])   # only the unreadable one goes
        self.assertNotIn("Alex", " ".join(logged.output))                 # and its content isn't logged

    def test_the_sites_null_fields_are_read(self):
        doc = json.loads(json.dumps(FRIENDS))
        doc["friends"][0]["presence"] = {"online": True, "lastSeenAt": None, "activity": None,
                                         "world": {"worldId": WORLD, "name": None, "running": None,
                                                   "canJoin": None, "passwordProtected": None}}
        doc["friends"][1]["presence"] = {"online": False, "lastSeenAt": None, "activity": None, "world": None}
        social, _ = client({"social/friends": doc})
        alex, bea = social.friends().friends
        self.assertEqual(alex.presence, Presence(True, "", "", WORLD, "", False, False, False))
        self.assertEqual((alex.presence.text(), bea.presence.text()), ("Online", "Offline"))

    def test_an_unreadable_crew_member_leaves_the_crew(self):
        from tests.test_social import CREWS

        doc = json.loads(json.dumps(CREWS))
        doc["crews"][0]["members"][1]["canHost"] = None          # the site's "unknown"
        doc["crews"][0]["members"].append({"displayName": "No id"})
        social, _ = client({"social/crews": doc})
        with self.assertLogs("sharever_connect.social", "WARNING"):
            crew, = social.crews()
        self.assertEqual(len(crew.members), 2)
        self.assertFalse(crew.members[1].can_host)

    def test_activity_words(self):
        self.assertEqual(Presence(True, activity="playing", world_name="X").text(), "Playing in X")
        self.assertEqual(Presence(True, activity="starting", world_name="X").text(), "Starting X")
        self.assertEqual(Presence(True, activity="preparing").text(), "Getting their PC ready")
        self.assertEqual(Presence(True, activity="idle").text(), "Online")


class FriendsPresenceScreenTests(SocialScreens):
    def with_presence(self, minor, **world):
        window = self.make(minor=minor)
        hosting = self.screens.hosting
        hosting.joining = False
        hosting.request_join_friend = MagicMock(return_value=True)
        target = object()
        self.crew_world = SimpleNamespace(world_id=WORLD, name="TestWorld", running=True, map="TheIsland",
                                          host_name="Alex", target=lambda: target)
        window.ctx.crew_worlds = MagicMock()
        window.ctx.crew_worlds.worlds.return_value = [self.crew_world]
        window.ctx.crew_worlds.error.return_value = None
        self.fake.state = Friends((Person(ALEX, "Alex", "alex", presence=Presence.read(presence(**world))),
                                   Person(BEA, "Bea", "bea", presence=Presence.read({"online": False}))), (), ())
        return window

    def test_online_friends_come_first_with_what_they_do_and_join(self):
        self.with_presence(5)
        page = self.friends_page()
        self.assertIn("Friends · 2 · 1 online", page.friends_title.title.text())
        join, person = page.friend_joins[ALEX]
        self.assertTrue(join.isVisibleTo(page))
        self.assertTrue(join.isEnabled())
        join.click()
        self.screens.hosting.request_join_friend.assert_called_once()
        bea_join, _ = page.friend_joins[BEA]
        self.assertFalse(bea_join.isVisibleTo(page))   # offline: no Join

    def test_join_explains_why_not_and_mentions_a_password(self):
        self.with_presence(5, canJoin=False, passwordProtected=True)
        page = self.friends_page()
        join, _ = page.friend_joins[ALEX]
        self.assertFalse(join.isEnabled())
        self.assertIn("hasn’t invited you", join.toolTip())
        self.assertIn("ARK asks for it", join.toolTip())

    def test_without_presence_each_friend_says_how_to_join(self):
        self.with_presence(4)
        page = self.friends_page()
        self.assertEqual(page.friend_joins, {})
        how = [b for b in page.findChildren(QPushButton) if b.text() == "How to join" and b.isVisibleTo(page)]
        self.assertEqual(len(how), 2)
        self.assertIn("invites you", page.worlds.empty_text.text())


for _name in [name for name in vars(SocialScreens) if name.startswith("test_")]:
    setattr(FriendsPresenceScreenTests, _name, None)   # reuse the helpers, not test_social's tests


if __name__ == "__main__":
    unittest.main()
