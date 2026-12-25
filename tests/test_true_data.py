"""25 Dec, the owner: "every fact real and live, who plays on the server, whether somebody is online". One source for who
plays, nothing old shown as if it were now, and somebody else's start seen on every page."""

import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from sharever_connect import who_plays, world_state
from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.social import Friends, Person, Presence
from sharever_connect.views.common import FRIENDS, HOME, HOSTING, WORLDS
from sharever_connect.world_truth import NOT_KNOWN
from tests import test_friends
from tests.test_friends import ALEX, BEA, EVE, WORLD, FakeSocialClient, presence

ROW = {"worldId": WORLD, "name": "Island", "status": "running", "role": "player", "mapId": "TheIsland",
       "hostName": "Anna", "hostIsThisDevice": False, "hostDeviceId": "d1", "revision": 1, "canJoin": True,
       "hostOnline": True}
RUNS = {**ROW, "players": 2}


def friend(name, activity="playing", world=WORLD, online=True):
    return Person(name, name, name.lower(), presence=Presence(online, "", activity, world, "Island", True, True))


def ctx(friends=(), evidence=None, names=None):
    engine = NS(players_online=lambda: names)
    hosting = NS(evidence=evidence, engine=engine) if evidence is not None else None
    return NS(friends=NS(friends=Friends(tuple(friends))), hosting=hosting)


def runs_here(players, world=WORLD.replace("-", "")):
    return NS(process_running=True, world=world, players=players)


class WhoPlaysTests(unittest.TestCase):
    def words(self, *args, **kwargs):
        found = who_plays.playing(*args, **kwargs)
        return found.words(), found.who()

    def test_nobody_only_when_it_is_known(self):
        anna = [friend("Anna"), friend("Host", "hosting"), friend("Off", online=False), friend("Far", world="w2")]
        self.assertEqual(self.words(ctx(), WORLD, ROW), ("", ""), "no number, nobody seen: not known")
        self.assertEqual(self.words(ctx(anna), WORLD, ROW), ("Anna playing", ""), "one friend seen is no total")
        self.assertEqual(self.words(ctx(anna), WORLD, RUNS), ("2 playing", "Anna and 1 more"))
        self.assertEqual(self.words(ctx(anna), WORLD, {**RUNS, "players": 0}), ("Nobody playing", ""),
                         "the PC that runs it asked ARK: a friend whose ARK closed a moment ago isn't in it")
        for status in ("stopped", "starting", "not_started"):
            self.assertEqual(self.words(ctx(), WORLD, {**RUNS, "status": status}), ("Nobody playing", ""))
        for row in ({**RUNS, "status": "unknown"}, {**RUNS, "status": "error"}, {**ROW, "players": True}, None):
            self.assertEqual(self.words(ctx(), WORLD, row), ("", ""), row)

    def test_the_world_here_answers_for_itself(self):
        c = ctx([friend("Anna")], runs_here(3), ("Ben", "Cleo", "Dan"))
        self.assertEqual(self.words(c, WORLD, {**RUNS, "players": 1}), ("3 playing", "Ben, Cleo and 1 more"))
        self.assertEqual(self.words(ctx((), runs_here(None)), WORLD, RUNS), ("", ""), "ARK doesn't answer: not known")
        self.assertEqual(self.words(ctx((), runs_here(1), ("Ben", "Gone")), WORLD), ("1 playing", ""),
                         "older names than the number")

    def test_a_world_kept_here_may_run_on_another_pc(self):
        idle = NS(process_running=False, world=None, players=None)
        self.assertEqual(self.words(ctx((), idle), WORLD, RUNS)[0], "2 playing")
        mine = {**RUNS, "hostIsThisDevice": True}
        self.assertEqual(self.words(ctx((), idle), WORLD, mine)[0], "Nobody playing", "it stopped here a moment ago")
        self.assertEqual(self.words(ctx((), idle), "own", only_here=True)[0], "Nobody playing")
        idle.process_running = None
        self.assertEqual(self.words(ctx((), idle), "own", only_here=True)[0], "", "Connect hasn't looked yet")

    def test_the_header_says_nobody_in_words(self):
        facts = world_state.Facts(status="running", host_here=True, playing=0)
        self.assertIn("nobody playing", world_state.header(facts).line)
        self.assertNotIn("playing", world_state.header(world_state.Facts(status="running", host_here=True)).line)

    def test_an_unknown_state_has_no_button(self):
        head = world_state.header(world_state.facts_from_web(
            {**ROW, "status": "unknown", "siteStatus": "running"}))
        self.assertEqual((head.state, head.label, head.button, head.tone),
                         (world_state.UNSURE, NOT_KNOWN, "", "neutral"))
        self.assertIn("It last ran on Anna’s PC", head.line)


class ReportTests(unittest.TestCase):
    """What this PC tells sharever.app, so the others' Connect shows it."""

    def jobs(self, players, there=""):
        from sharever_connect.ark_hosting import Phase
        from sharever_connect.command_qt import CommandJobs
        return NS(fence_identity="me", confirmed=set(), fences={}, last_web=None,
                  worker=NS(device=NS(command_identity="me", site_minor=14)),
                  hosting=NS(evidence=NS(phase=Phase.PLAYING, players=players), playing_there=there, web_worlds=(),
                             engine=NS(web_deleted=lambda _w: False, run=None)),
                  _running_scope=lambda: NS(world_id=WORLD, revision=3, epoch=1), _latest_save=lambda *a: None,
                  _holding=lambda _w: False), CommandJobs

    def test_the_players_ark_counts_and_no_guess(self):
        for players, said in ((4, 4), (0, 0), (None, None)):
            jobs, kind = self.jobs(players)
            self.assertEqual(kind.reported_worlds(jobs)[WORLD].get("players"), said)

    def test_the_world_this_pc_plays_in(self):
        for there, said in ((WORLD, WORLD), ("", None)):
            jobs, kind = self.jobs(0, there)
            self.assertEqual(kind.reported_playing(jobs), said)

    def test_the_heartbeat_takes_both(self):
        from sharever_connect.device_protocol import validate
        world = "11111111-1111-4111-8111-111111111111"
        beat = {"contract": 2, "agentVersion": "0.5.6", "reported": {
            "worlds": {world: {"process": "running", "appliedRevision": 3, "players": 4}}, "playing": world,
            "capabilities": {"contractMinor": 6, "features": ["worldReport", "playingNow"]}}}
        self.assertEqual(validate("Heartbeat", beat), beat)

    def test_playing_is_a_session_that_lasts_with_ark_open(self):
        from sharever_connect import hosting_panel
        from sharever_connect.ark_join import JoinStage
        visit = NS(world=WORLD, active_game_sessions=1)
        jobs = NS(network=NS(guest_world=WORLD), ark_client_open=True, join_stage=None, session_since=None,
                  played_at=None)
        status = NS(world=lambda _w: visit)
        note, there = hosting_panel.HostingJobs._note_playing, hosting_panel.HostingJobs.playing_there.fget
        with patch.object(hosting_panel.time, "monotonic", side_effect=lambda: now[0]):
            now = [1000.0]
            note(jobs, status)
            self.assertEqual(there(jobs), "", "a Refresh of ARK's list opens a session too")
            now[0] += hosting_panel.PLAY_LASTS
            note(jobs, status)
            self.assertEqual(there(jobs), WORLD)
            visit.active_game_sessions = 0
            now[0] += hosting_panel.PLAY_GAP - 1
            note(jobs, status)
            self.assertEqual(there(jobs), WORLD, "a level loads")
            now[0] += 2
            self.assertEqual(there(jobs), "", "gone")
            visit.active_game_sessions, jobs.join_stage = 1, JoinStage.CONNECTED
            note(jobs, status)
            self.assertEqual(there(jobs), WORLD, "Join saw the player get in")
            jobs.ark_client_open = False
            self.assertEqual(there(jobs), "", "ARK closed: at once")


class NoticeTests(unittest.TestCase):
    def test_somebody_elses_start_is_said_once(self):
        from sharever_connect.views.notify import Notifier
        said = []
        bell = NS(others=None, ctx=NS(hosting=None), emit=said.append)

        def look(status, **more):
            Notifier.check_others(bell, [{**ROW, "status": status, **more}])
        look("running")
        self.assertEqual(said, [], "already so when Connect started")
        for status in ("stopped", "starting", "starting", "unknown", "starting", "running", "running", "unknown",
                       "running", "stopping", "stopped"):
            look(status)
        self.assertEqual([(note.title, note.body, note.action) for note in said],
                         [("A world is starting", "Island · On Anna’s PC. You can join as soon as it runs.", ""),
                          ("A world is running", "Island · On Anna’s PC. You can join now.", "Join")])
        said.clear()
        look("starting", startingHere=True)
        look("running", hostIsThisDevice=True)
        self.assertEqual(said, [], "this PC's own start has its own notice")


class PagesTests(test_friends.ScreenTests):
    locals().update({n: None for n in dir(test_friends.ScreenTests) if n.startswith("test_")})

    def window(self, row=RUNS):
        client = FakeSocialClient()
        client.answers["worlds/list"] = {"worlds": [dict(row)]}
        window = self.make_window(client=client)
        self.open_friends(window)
        self.web = window.views[WORLDS].web
        self.web.load()
        self.settle()
        self.follow = who_plays.follow(window)
        self.follow.timer.stop()
        self.web.changed.emit()   # as when the first list comes in, after Connect opened
        return window

    def list_says(self, **facts):
        self.fake.answers["worlds/list"] = {"worlds": [{**RUNS, **facts}]}
        self.web.load(quiet=True)
        self.settle()

    def lost(self, seconds):
        self.social.session.connection = Connection(ConnectionState.LOST, "")
        self.web.answered_at = self.web.loaded_at = time.monotonic() - seconds
        self.feed.friends_at = self.feed.now() - seconds
        self.follow.look()

    def card(self, window):
        view = window.views[WORLDS]
        view.refresh()
        return next(row for key, row in view.rows_by_key().items() if key[1] == WORLD)

    def button(self, window):
        action = self.card(window).action
        return action.text() if action is not None else ""

    def test_old_worlds_stop_looking_live_and_come_back(self):
        window = self.window()
        window.open_view(WORLDS)
        self.assertEqual(self.button(window), "Join")
        self.lost(30)
        self.assertEqual((self.card(window).source[1]["status"], self.button(window)), ("running", "Join"),
                         "a short gap: the card stays, and says what was true seconds ago")
        self.lost(who_plays.STALE + 1)
        card = self.card(window)
        self.assertEqual(card.source[1]["status"], "unknown")
        self.assertEqual(self.button(window), "", "no Join and no Start that may fail")
        self.assertEqual(card.tag.text.text(), NOT_KNOWN)
        self.assertNotIn("Running", card.tag.text.text())
        self.social.session.connection = Connection(ConnectionState.CONNECTED, "")
        self.web.loading_since -= 10
        self.follow.look()   # it reads again by itself
        self.settle()
        self.assertEqual(self.button(window), "Join")

    def test_a_healthy_list_is_read_before_it_counts_as_old(self):
        from sharever_connect import friends_feed
        from sharever_connect.views import web_worlds
        for gap in (web_worlds.AWAY_GAP, web_worlds.AWAY_LIVE_GAP, friends_feed.LIVE_EVERY, friends_feed.BACKOFF_MAX):
            self.assertLess(gap + 30, who_plays.STALE)

    def test_a_world_only_this_pc_can_run_stays_known(self):
        self.window({**ROW, "status": "stopped", "hostIsThisDevice": True, "role": "owner"})
        self.lost(who_plays.STALE + 1)
        self.assertEqual(self.web.worlds[0]["status"], "stopped")

    def test_old_presence_stops_looking_live(self):
        window = self.window()
        view = window.views[FRIENDS]
        self.lost(who_plays.STALE + 1)
        view.redraw()
        self.assertEqual(view.eyebrow.text(), "", "no number of friends online that nobody knows")
        card = view.board.cards[ALEX]
        self.assertEqual(card.status.text(), NOT_KNOWN)
        self.assertIsNone(card.avatar.online)
        self.assertFalse(card.join.isVisibleTo(card))
        self.assertTrue(view.friends_panel.isVisibleTo(view), "the list itself stays")
        self.assertEqual(self.feed.gate(), "")

    def test_home_says_who_hosts_starts_and_plays(self):
        window = self.window()
        people = [Person(ALEX, "Alex", "alex", presence=Presence(True, "", "hosting", WORLD, "Island", True, True)),
                  Person(BEA, "Bea", "bea", presence=Presence(True, "", "starting", WORLD, "Island", False, False)),
                  Person(EVE, "Eve", "eve", presence=presence(True))]
        window.open_view(HOME)
        self.fake.state = Friends(tuple(people))
        self.feed.read_friends()
        self.settle()
        again = window.views[HOME].again
        from sharever_connect.components import OneLine
        words = [line.text() for line in again.playing.findChildren(OneLine)]
        self.assertEqual(words, ["Alex", "Hosting Island", "Bea", "Starting Island"])

    def test_a_start_elsewhere_reaches_home_and_the_bell_without_worlds_open(self):
        window = self.window({**ROW, "status": "stopped"})
        window.ctx.ui.set(last_world="Island")
        window.open_view(HOME)
        said = []
        window.ctx.notifier.noted.connect(said.append)
        self.list_says(status="starting")
        self.assertEqual(self.pill(window), "Starting")
        self.list_says(status="running")
        self.assertEqual(self.pill(window), "Running")
        self.assertEqual([note.kind for note in said], ["world_starting", "world_running"])
        self.list_says(status="stopped", players=None)
        self.assertNotEqual(self.pill(window), "Running")

    def pill(self, window):
        return window.views[HOME].again.card.pill.text.text()

    def test_the_worlds_page_follows_the_players(self):
        window = self.window({**ROW, "players": 1})
        window.open_view(WORLDS)
        view = window.views[WORLDS]
        view.refresh()
        view.select(next(key for key in view.rows_by_key() if key[1] == WORLD))
        self.settle()
        page = window.views[HOSTING]
        from sharever_connect.views.world_overview import Overview

        def tile():
            return next(iter(page.findChildren(Overview))).tiles["People"]
        self.assertEqual(tile().value.text(), "1 playing")
        self.fake.state = Friends((friend("Cleo"),))
        self.feed.read_friends()
        self.settle()
        self.assertEqual(tile().line.text(), "Cleo")
        self.list_says(players=2)
        self.assertEqual((tile().value.text(), tile().line.text()), ("2 playing", "Cleo and 1 more"))
        self.assertIn("2 playing", page.meta.text())

    def test_the_list_is_read_while_another_page_is_open(self):
        window = self.window()
        window.open_view(HOME)
        self.settle()
        before = self.names().count("worlds/list")
        self.follow.look()
        self.settle()
        self.assertEqual(self.names().count("worlds/list"), before, "it is fresh")
        self.web.loaded_at -= 61
        self.follow.look()
        self.settle()
        self.assertEqual(self.names().count("worlds/list"), before, "the last try was a moment ago")
        self.web.loading_since -= 61
        self.follow.look()
        self.settle()
        self.assertEqual(self.names().count("worlds/list"), before + 1)


if __name__ == "__main__":
    unittest.main()
