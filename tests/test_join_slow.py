"""A join on a slow PC is calm while ARK loads, an error only when something ended, and names the world exactly as
ARK's list does, also after a rename. No ARK, no Steam, no network: the client's state and the replies are fakes."""

import os
import socket
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sharever_connect import hosting_panel
from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.ark_join import ClientState, JoinStage, JoinTarget
from sharever_connect.ark_worlds import session_name, valid_session_name
from sharever_connect.hosting_panel import CLIENT_GONE, FRIEND_GONE, PLAY_LOOK
from tests import test_ark_hosting, test_network
from tests.test_network import FRIEND
from tests.test_world_sets import SetsCase

LATE = 10_000


class Clock:
    """hosting_panel's clock, moved by the test."""

    def __init__(self, case):
        self.now = hosting_panel.time.monotonic()
        case.enterContext(patch.object(hosting_panel.time, "monotonic", lambda: self.now))


@unittest.skipUnless(os.name == "nt", "Windows native join monitor")
class LocalJoinTests(unittest.TestCase):
    def setUp(self):
        self.jobs, self.target = test_ark_hosting.JoinFlowTests.make(self)
        self.jobs.timer.stop()
        self.clock = Clock(self)

    def begin(self, client=ClientState.CLOSED):
        self.jobs.join_id, self.jobs.join_stage = uuid.uuid4(), JoinStage.CHECKING
        with patch.object(hosting_panel.QDesktopServices, "openUrl", return_value=True) as self.opened:
            self.jobs._checked_join(self.jobs.join_id, None, client)

    def poll(self, state, *, later=0, confirmed=False):
        self.clock.now += later
        self.jobs._client_now(state)
        self.jobs._observe_join(self.jobs.join_id, confirmed)
        return self.jobs.join_stage

    def test_a_player_who_is_still_loading_is_never_told_it_failed(self):
        self.begin()
        self.assertIs(self.poll(ClientState.STARTING), JoinStage.IN_GAME)
        for _ in range(5):
            self.assertIs(self.poll(ClientState.OPEN, later=LATE), JoinStage.STILL_LOADING)
        self.assertTrue(self.jobs.joining, "Connect keeps looking, and Cancel stays")
        words = JoinStage.STILL_LOADING.text(self.target)
        self.assertIn("“Sharever-abc”", words)
        self.assertNotRegex(words, r"(?i)couldn|error|fail")
        self.assertIs(self.poll(ClientState.OPEN, confirmed=True), JoinStage.JOINED)

    def test_ark_closing_is_said_soon_and_the_next_join_opens_it_again(self):
        for late in (0, LATE):
            with self.subTest(late=late):
                self.begin()
                self.poll(ClientState.OPEN, later=late)
                before = self.jobs.join_stage
                self.assertIs(self.poll(ClientState.CLOSED), before, "ARK's launcher hands over: not at once")
                self.assertIs(self.poll(ClientState.CLOSED, later=CLIENT_GONE), JoinStage.GAME_CLOSED)
                self.begin()
                self.opened.assert_called_once()

    def test_ark_that_was_gone_for_a_moment_only(self):
        self.begin()
        self.poll(ClientState.STARTING)
        self.poll(ClientState.CLOSED)
        self.poll(ClientState.OPEN, later=3)
        self.assertIs(self.poll(ClientState.CLOSED, later=CLIENT_GONE), JoinStage.IN_GAME)

    def test_ark_that_never_opened_and_a_state_nobody_knows(self):
        self.begin()
        self.assertIs(self.poll(ClientState.CLOSED, later=100), JoinStage.IN_GAME)
        self.assertIs(self.poll(ClientState.CLOSED, later=LATE), JoinStage.ARK_NOT_OPEN)
        self.begin()
        self.jobs.ark_client = None
        self.assertIs(self.poll(None, later=LATE), JoinStage.JOIN_UNCONFIRMED)

    def test_a_server_that_stops_ends_a_late_wait(self):
        self.begin()
        self.poll(ClientState.OPEN, later=LATE)
        self.jobs.evidence = Evidence(phase=Phase.STOPPED, process_running=False, world=self.target.world)
        self.assertIs(self.poll(ClientState.OPEN), JoinStage.WORLD_CHANGED)

    def test_every_error_names_a_next_step(self):
        for stage in (JoinStage.GAME_CLOSED, JoinStage.ARK_NOT_OPEN, JoinStage.JOIN_UNCONFIRMED):
            self.assertRegex(stage.message, "oin again")
            self.assertNotRegex(stage.message, r"\b([Ww]e|us|our)\b")


class FriendJoinTests(unittest.TestCase):
    base = test_network.HostingWiringTests
    make, quiet, process, friend, join = base.make, staticmethod(base.quiet), base.process, base.friend, base.join
    del base

    def begin(self):
        jobs = self.make()
        jobs.timer.stop()
        self.join(jobs, self.friend())      # Join opens ARK, and the next looks see it
        jobs._client_now(ClientState.OPEN)
        jobs._client_seen(ClientState.OPEN)
        return jobs

    def link(self, jobs, connected=True, **session):
        world = {"worldId": FRIEND, "gameTraffic": "on", "activeGameSessions": 0, **session}
        self.factory.supervisor.raw = {
            "sessions": [world], "members": [{"name": "Bea", "state": "connected" if connected else "searching",
                                              "worlds": [FRIEND]}]}
        self.process(jobs, lambda: jobs.network.status.world(FRIEND) is not None
                     and bool(jobs.network.status.world(FRIEND).members_connected) is connected)
        jobs._follow_remote_join()
        return jobs.join_stage

    def test_late_while_the_friends_pc_is_there_is_calm_and_a_short_gap_too(self):
        jobs = self.begin()
        clock = Clock(self)
        self.assertIs(self.link(jobs), JoinStage.IN_GAME)
        clock.now += LATE
        self.assertIs(self.link(jobs), JoinStage.STILL_LOADING)
        self.assertIs(self.link(jobs, connected=False), JoinStage.STILL_LOADING)
        clock.now += FRIEND_GONE
        self.assertIs(self.link(jobs, connected=False), JoinStage.NETWORK_UNAVAILABLE)

    def test_ark_closing_while_joining_a_friend_isnt_called_cancelled(self):
        jobs = self.begin()
        self.link(jobs)
        self.close(jobs)
        self.assertIs(jobs.join_stage, JoinStage.GAME_CLOSED)
        self.assertFalse(jobs.network.guest)

    def close(self, jobs):
        jobs.steam_handoff_until = 0
        jobs._client_seen(ClientState.CLOSED)
        jobs.guest_gone_since -= CLIENT_GONE
        jobs._client_seen(ClientState.CLOSED)

    def play(self, jobs, clock, packets, seconds):
        """``seconds`` with ``packets`` a second through the mirror; the stage after them."""
        self.sent = getattr(self, "sent", 5)
        for _ in range(0, seconds, PLAY_LOOK):
            clock.now += PLAY_LOOK
            self.sent += packets * PLAY_LOOK
            jobs._follow_remote_join()
            self.link(jobs, activeGameSessions=1, gamePackets=self.sent)
        return jobs.join_stage

    def test_a_refresh_of_arks_list_isnt_you_are_in(self):
        """23 Dec: with ARK just opened, the first Refresh of its list already said "You're in!"."""
        jobs = self.begin()
        clock = Clock(self)
        self.assertIs(self.link(jobs, activeGameSessions=1, gamePackets=4), JoinStage.IN_GAME)
        self.assertIs(self.play(jobs, clock, 2, 120), JoinStage.IN_GAME)      # Refresh again and again
        self.assertIs(self.play(jobs, clock, 40, 30), JoinStage.CONNECTED)

    def test_a_player_who_stands_still_is_in_too(self):
        jobs = self.begin()
        self.assertIs(self.play(jobs, Clock(self), 5, 80), JoinStage.CONNECTED)

    def test_a_player_connect_never_recognised_isnt_told_they_didnt_join(self):
        jobs = self.begin()
        clock = Clock(self)
        self.assertIs(self.play(jobs, clock, 2, 200), JoinStage.IN_GAME)
        self.assertTrue(jobs.network.guest)
        self.close(jobs)
        self.assertIs(jobs.join_stage, JoinStage.CANCELLED)
        self.assertFalse(jobs.network.guest)

    def test_connect_itself_sends_nothing_through_the_mirror(self):
        """Every packet to the mirror's ports opens a game session in Sharever Network for minutes, and a session
        means "You're in!" here: only ARK may do that."""
        jobs = self.begin()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as mirror:
            mirror.bind(("127.0.0.1", 0))
            mirror.settimeout(0.3)
            port = mirror.getsockname()[1]
            self.link(jobs, localPorts=f"17777=7777,17778=7778,{port}=27015")
            with patch.object(hosting_panel, "ark_client_state", return_value=ClientState.OPEN):
                for _ in range(3):
                    jobs.poll()
                    for worker in (jobs.worker, jobs.game_worker):
                        worker.submit(lambda: None).result(timeout=5)
            with self.assertRaises(TimeoutError):
                mirror.recv(4096)
        self.assertIs(jobs.join_stage, JoinStage.IN_GAME)
        self.assertIn("“Bea's Island [Sharever]”", jobs.join_stage.text(jobs.join_target))


class NameTests(unittest.TestCase):
    KEY = "a" * 32

    def test_names_arks_list_can_show(self):
        for title, expected in (("Őrült Árvíz", "Orult Arviz"), ("Straße Łódź", "Strasse Lodz"), ("Ærø Øy", "Aero Oy"),
                                ("Мой Мир 1", "Moy Mir 1"), ("Ελληνικός Κόσμος", "Ellinikos Kosmos"),
                                ("Bob’s World – 2…", "Bob's World - 2..."), ("🦖 Rex 🦖", "Rex"),
                                ("冒険 World", "World"), ("龍の島 2", "Sharever-" + self.KEY[:12]),
                                ("🦖", "Sharever-" + self.KEY[:12]), (None, "Sharever-" + self.KEY[:12])):
            with self.subTest(title=title):
                self.assertEqual(session_name(title, self.KEY), expected)
                self.assertTrue(valid_session_name(expected))

    def test_a_friends_world_is_named_as_its_host_names_it(self):
        target = JoinTarget(FRIEND, "龍の島", "TheIsland", 7777, 27015, remote=True)
        self.assertEqual(target.listed_name, session_name("龍の島", uuid.UUID(FRIEND).hex) + " [Sharever]")


class RenameTests(SetsCase):
    def test_a_rename_counts_from_the_next_start(self):
        self.play(self.a, self.world_id)
        engine, key = self.a.engine, uuid.UUID(self.world_id).hex
        launch = type(engine)._launch
        for title, listed in (("Régi név", "Regi nev"), ("New name", "New name"), ("Sharever world", "New name")):
            with self.subTest(title=title), patch.object(
                    engine, "start_studio", lambda install, scope, payload, _title, **rest: type(engine).start_studio(
                        engine, install, scope, payload, title, **rest)):
                self.host(self.a, 1)
                self.assertEqual(engine.run.session, listed)
                self.assertIn(f"SessionName={listed}?", self.a.arguments[0])
                self.assertEqual(engine.worlds[key].session_name, listed)
                self.stopped(self.a)
        self.assertIs(type(engine)._launch, launch)


if __name__ == "__main__":
    unittest.main()
