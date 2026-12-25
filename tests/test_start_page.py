"""A start belongs to the world's own page (23 Dec): its steps, its reason when it didn't finish, and Cancel start.
Worlds only says "Starting on this PC…" on the card, and card and page say the same at every moment."""

import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QLabel, QProgressBar, QPushButton

from sharever_connect.ark_hosting import RCON_WAIT, Phase
from sharever_connect.ark_join import JoinStage
from sharever_connect.ark_worlds import World
from sharever_connect.components import Activity
from sharever_connect.server_preparation import Progress
from sharever_connect.views import start_steps
from sharever_connect.views.card_words import FAILED
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from sharever_connect.views.step_track import StepTrack
from sharever_connect.views.start_steps import ANSWER, CHECKING, FILES, JOINABLE, SERVER, can_stop_start
from sharever_connect.views.state import LIVE_WAITING
from sharever_connect.world_state import STARTING_HERE
from tests import test_start_state, test_ui
from tests.test_social import WORLD, WORLD_KEY
from tests.test_start_state import LISTED, SECOND

LOCAL = World("ab" * 16, "TheIsland", "Only Here", "x")


def shown(root, kind):
    return [item for item in root.findChildren(kind) if item.isVisibleTo(root)]


class Base(test_start_state.StartStateTests):
    locals().update({n: None for n in dir(test_start_state.StartStateTests) if n.startswith("test_")})

    def server(self, phase, **more):
        fields = {"process_running": True, "world": WORLD_KEY, "map": "Ragnarok", "join_target": None, **more}
        self.hosting.evidence = replace(test_ui.IDLE, phase=phase, **fields)

    def panel(self):
        """The steps' card as the page shows it, or None."""
        widget = self.view.steps.widget
        return widget if self.page.isAncestorOf(widget) and widget.isVisibleTo(self.page) else None

    def local(self):
        """Worlds with a world that lives only on this PC, its page open."""
        self.open()
        self.hosting.worlds = (LOCAL,)
        self.hosting.engine.worlds = {**self.hosting.engine.worlds, LOCAL.key: LOCAL}
        self.view.signature = None
        self.view.refresh()
        self.pump()
        self.key = ("local", LOCAL.key)
        self.show(self.key)


class StartPageTests(Base):
    def test_the_steps_are_on_the_worlds_page_and_the_list_only_says_starting(self):
        self.open()
        self.press()
        self.assertIsNone(self.panel(), "nothing is under way before Sharever has accepted it")
        self.accept()
        self.command("world.prepare")
        self.assertIsNotNone(self.panel())
        self.assertEqual(self.view.steps.title.text(), f"Starting {LISTED['name']}")
        self.assertRegex(self.view.steps.elapsed.text(), r"^0:0\d$")
        cancels = [b for b in shown(self.page, QPushButton) if b.text() == "Cancel start"]
        self.assertEqual((len(cancels), cancels[0].isEnabled()), (1, True))
        self.show(self.other)
        self.assertIsNone(self.panel(), "another world's page has no steps of this one")
        self.window.open_view(WORLDS)
        self.pump()
        self.assertFalse(self.view.isAncestorOf(self.view.steps.widget))
        said = [item.text() for item in shown(self.view, QLabel)]
        self.assertEqual([text for text, _tip in start_steps.STEPS if text in said], [])
        self.assertEqual([STARTING_HERE in self.words(key) for key in (self.key, self.other)], [True, False])

    def test_card_and_page_agree_at_every_moment(self):
        self.open()
        self.press()
        self.accept()
        starting = ("Starting", STARTING_HERE)
        moments = (
            (test_ui.IDLE, "world.prepare", True), (test_ui.IDLE, None, True), (test_ui.IDLE, "world.applyConfig", True),
            (Phase.STARTING, "world.start", True), (Phase.RUNNING, "world.start", True),
            (Phase.ATTENTION, "world.start", True),
            (Phase.READY, "world.start", False),    # the world is up, its command still finishes
            (Phase.PLAYING, "world.start", False), (Phase.READY, None, False))
        for phase, kind, starts in moments:
            for listed in ("starting", "running", "stopped"):   # what sharever.app's list happens to say meanwhile
                with self.subTest(phase=phase, kind=kind, listed=listed):
                    if isinstance(phase, Phase):
                        self.server(phase)
                    else:
                        self.hosting.evidence = phase
                    world = {**LISTED, "status": listed}
                    self.site.answers["worlds/list"] = {"worlds": [world, SECOND]}
                    self.view.web.loading = False
                    self.view.web.load()
                    self.until(lambda: not self.view.web.loading and not self.model.busy)
                    self.command(kind)
                    card = self.view.rows_by_key()[self.key].tag.text.text()
                    self.assertEqual(card, "Starting" if starts else "Running")   # the page has room for the rest
                    self.assertEqual(self.page.state.text.text(), "Starting" if starts else "Running")
                    self.assertEqual(starting[1] in self.words(self.key), starts)
                    self.assertEqual(self.page.hosting_view.word == "Starting",
                                     starts and isinstance(phase, Phase))
                    self.assertEqual(self.panel() is not None, starts)
                    self.assertFalse(self.page.fix.isVisibleTo(self.page))

    def test_the_general_page_shows_the_starting_world_and_never_no_world_running(self):
        self.open()
        self.press()
        self.accept()
        self.command("world.prepare")
        self.window.open_view(HOME)
        self.window.page_enter.tween.finish()
        self.window.open_view(HOSTING)       # Home, a notice, a toast
        self.pump()
        self.assertEqual((self.page.key, self.page.state.text.text()), (self.key, "Starting"))
        self.assertIsNotNone(self.panel())
        self.command(None)
        self.view.web.started_here = None
        self.view.refresh()
        self.window.open_view(HOME)
        self.window.page_enter.tween.finish()
        self.window.open_view(HOSTING)
        self.pump()
        self.assertIsNone(self.page.key)
        self.command("world.prepare")        # begun on the website while that page is open
        self.assertEqual((self.page.key, self.page.state.text.text()), (self.key, "Starting"))

    def test_a_failed_start_stays_on_its_page_until_the_next_start_or_a_dismiss(self):
        self.open()
        self.press()
        self.accept()
        self.command("world.prepare")
        self.step_fails("Steam couldn’t download a mod.")
        steps = self.view.steps
        for _ in range(3):
            self.assertIsNotNone(self.panel())
            self.assertIn("Steam couldn’t download a mod.", steps.detail.text())
            self.assertIn(FAILED, self.words(self.key))
            self.assertNotIn(FAILED, self.words(self.other))
            self.view.web.loading = False
            self.view.web.load()
            self.until(lambda: not self.view.web.loading and not self.model.busy)
            self.show(self.other)
            self.assertIsNone(self.panel())
            self.show(self.key)
        self.assertEqual(steps.title.text(), f"Starting {LISTED['name']} didn’t finish")
        self.assertEqual([b.text() for b in (steps.retry, steps.more, steps.close) if b.isVisibleTo(self.page)],
                         ["Try again", "Details", "Close"])
        steps.close.click()
        self.pump()
        self.assertIsNone(self.panel())
        self.assertNotIn(FAILED, self.words(self.key))
        self.step_fails("Again.")
        self.assertIsNotNone(self.panel())
        self.site.go.clear()
        self.page.main.click()               # the next start
        self.pump()
        self.assertIsNone(self.panel())
        self.accept()
        self.assertFalse(steps.failed)
        self.assertIsNotNone(self.panel())

    def test_joining_a_friends_world_says_what_to_do_in_ark_on_its_own_page(self):
        """24 Dec walk: Join was pressed here, ARK opened, and only Home said which world to pick in it."""
        self.friends_world(kept=False)
        self.friends_world(kept=True)     # a crew world with a copy on this PC too

    def friends_world(self, kept):
        self.open(kept=kept)
        self.show(self.key)
        world = WORLD
        target = replace(test_ui.FRIEND, world=world)
        card = self.page.way_in
        self.assertFalse(card.isVisibleTo(self.page))
        self.hosting.join_target, self.hosting.joining = target, True   # before the world is on the network
        self.hosting.join_stage = JoinStage.CHECKING
        self.hosting.changed.emit()
        self.pump()
        self.assertTrue(card.isVisibleTo(self.page))
        self.assertEqual(card.title.text(), f"Joining {target.session}")
        visit = replace(test_ui.visited(test_ui.BEN), world=world)
        self.hosting.join_stage = JoinStage.IN_GAME
        self.hosting.evidence = test_ui.with_network(test_ui.IDLE, test_ui.network(visit))
        self.hosting.changed.emit()
        self.pump()
        self.assertEqual(card.steps.presses.text(), f"Join ARK › {target.session} [Sharever]")
        self.assertTrue(card.steps.isVisibleTo(self.page) and card.leave.isVisibleTo(self.page))
        self.show(self.other)
        self.assertFalse(card.isVisibleTo(self.page), "another world's page says nothing of it")
        self.show(self.key)
        self.assertTrue(card.isVisibleTo(self.page))
        self.hosting.join_stage, self.hosting.joining = None, False
        self.hosting.join_target = None
        self.hosting.evidence = test_ui.with_network(test_ui.IDLE, test_ui.network())
        self.hosting.changed.emit()
        self.pump()
        self.assertFalse(card.isVisibleTo(self.page))

    def test_why_a_start_was_refused_is_on_its_page(self):
        self.open()
        self.show(self.key)
        self.view.web.block(LISTED, "Anna’s PC is starting it", "You can join as soon as it’s running.")
        self.view.web.draw()
        self.pump()
        blocked = self.view.blocked.widget
        self.assertTrue(self.page.isAncestorOf(blocked) and blocked.isVisibleTo(self.page))
        self.assertIn("Anna’s PC is starting it", self.words(self.key))
        self.show(self.other)
        self.assertFalse(blocked.isVisibleTo(self.page))

    def test_one_cancel_start_at_every_step_but_not_after_a_failure(self):
        def cancels():
            return [b for b in shown(self.page, QPushButton) if b.text() == "Cancel start"]

        self.open()
        self.press()
        self.accept()
        for phase, kind in ((None, "world.prepare"), (Phase.STARTING, "world.start"), (Phase.RUNNING, "world.start")):
            with self.subTest(phase=phase, kind=kind):
                if phase is not None:
                    self.server(phase)
                self.command(kind)
                self.assertEqual([b.isEnabled() for b in cancels()], [True])
        # The page's own button, or the Live card's: whichever of them is the one that shows asks first.
        with patch("sharever_connect.views.worlds.confirm", return_value=True) as page, \
                patch("sharever_connect.views.hosting.confirm", return_value=True) as live:
            cancels()[0].click()
        self.assertEqual(page.call_count + live.call_count, 1)
        self.hosting.stop_starting.assert_called_once_with()
        self.hosting.evidence = test_ui.IDLE
        self.step_fails("Stuck")
        self.assertIsNotNone(self.panel())
        self.assertEqual(cancels(), [])

    def test_a_cancel_that_did_nothing_says_so(self):
        self.open()
        self.press()
        self.accept()
        self.command("world.prepare")
        self.hosting.stop_starting.return_value = False
        with patch("sharever_connect.views.worlds.confirm", return_value=True):
            self.page.main.click()
        self.assertEqual(self.toasts[-1][0], "The start couldn’t be cancelled just now")

    def test_friends_can_join_is_only_said_once_sharever_app_sees_the_world(self):
        self.open()
        self.press()
        self.accept()
        self.server(Phase.RUNNING, message=RCON_WAIT)
        self.command("world.start")
        steps = self.view.steps
        self.assertEqual(steps.step, ANSWER)
        role = SimpleNamespace(role="host", backend_error="not_running", members=(), problem="",
                               world_id=WORLD, game_traffic="on", active_game_sessions=0, connected=0)
        network = SimpleNamespace(worlds=(role,), members=(), problem="", firewall="ok", state="running", guest=None, host=None)
        self.server(Phase.READY, query_verified=True, network=network)
        self.command("world.start")
        self.assertEqual((steps.step, steps.detail.text()), (JOINABLE, LIVE_WAITING))
        self.assertTrue(steps.states[JOINABLE].text().startswith("In progress"))
        self.assertIn(LIVE_WAITING, self.page.hosting_view.message.text())
        self.assertNotIn("Friends can join now", self.page.hosting_view.message.text())
        self.assertEqual(self.page.state.text.text(), "Running")
        role.backend_error = None
        self.view.steps_tick()
        self.assertIsNone(self.panel())

    def test_waiting_for_friends_to_get_in_ends_by_itself(self):
        self.open()
        self.press()
        self.accept()
        self.server(Phase.RUNNING)
        self.command("world.start")
        with patch("sharever_connect.views.state.live_line", return_value=LIVE_WAITING):
            self.server(Phase.READY)
            self.command(None)
            self.assertIsNotNone(self.panel())
            self.view.steps.step_started -= 1000
            self.view.steps_tick()
            self.assertIsNone(self.panel())


class LocalStartTests(Base):
    """A world that lives only on this PC."""

    def start(self):
        self.page.main.click()
        self.pump()

    def test_it_stays_on_its_page_and_says_starting_from_the_press(self):
        self.local()
        self.start()
        self.hosting.start.assert_called_once()
        self.assertEqual(self.page.key, self.key)
        self.assertEqual((self.view.steps.step, self.view.steps.detail.text()), (FILES, CHECKING))
        self.assertIsNotNone(self.panel())
        self.assert_starting(cancel=False)
        self.server(Phase.STARTING, process_running=False, world=None, message="Checking the game files and firewall…")
        self.hosting.busy = True
        self.hosting.changed.emit()
        self.pump()
        self.assertEqual(self.view.steps.detail.text(), "Checking the game files and firewall…")
        self.assert_starting(cancel=False)
        self.server(Phase.RUNNING, world=LOCAL.key, loading=True)
        self.hosting.busy = False
        self.hosting.completed.emit((LOCAL,), "", True)
        self.hosting.changed.emit()
        self.pump()
        self.assertEqual((self.page.key, self.page.state.text.text()), (self.key, "Starting"))
        self.assertEqual(self.view.steps.step, SERVER)
        self.assertTrue(self.page.stop_start.isVisibleTo(self.page) and self.page.stop_start.isEnabled())
        self.server(Phase.READY, world=LOCAL.key)
        self.hosting.changed.emit()
        self.pump()
        self.assertEqual(self.page.state.text.text(), "Running")
        self.assertIsNone(self.panel())

    def test_a_start_that_fails_says_why_on_its_page(self):
        self.local()
        self.start()
        self.hosting.ended_start = True   # as HostingJobs says of the step that just ended
        self.hosting.completed.emit((LOCAL,), "An ARK server is already running from these server files.", True)
        self.pump()
        self.assertIn("already running from these server files", self.view.steps.detail.text())
        self.assertEqual(self.view.steps.title.text(), "Starting Only Here didn’t finish")
        self.assertIsNotNone(self.panel())
        self.assertTrue(self.view.problem.isHidden())
        self.assertIn(FAILED, self.words(self.key))
        self.assert_ready()
        self.view.steps.retry.click()
        self.pump()
        self.assertEqual(self.hosting.start.call_count, 2)
        self.assert_starting(cancel=False)

    def test_another_steps_error_while_it_loads_isnt_the_starts(self):
        """23 Dec: Cancel start or a save that failed while the world loaded ended the start's steps with its words."""
        self.local()
        self.start()
        self.server(Phase.RUNNING, world=LOCAL.key, loading=True)
        self.hosting.ended_start = True
        self.hosting.completed.emit((LOCAL,), "", True)
        self.hosting.ended_start = False
        self.hosting.completed.emit((LOCAL,), "Connect couldn’t finish that server step.", True)
        self.hosting.changed.emit()
        self.pump()
        self.assertIsNone(self.hosting.start_failure)
        self.assertEqual((self.view.steps.title.text(), self.view.steps.step), ("Starting Only Here", SERVER))
        self.assertEqual(self.page.state.text.text(), "Starting")
        self.assertEqual(self.view.problem.text(), "Connect couldn’t finish that server step.")
        self.assertFalse(self.view.problem.isHidden())

    def test_a_server_that_stops_while_loading_says_why(self):
        self.local()
        self.hosting.evidence = replace(test_ui.IDLE, phase=Phase.CRASHED, message="An older crash.")
        self.hosting.changed.emit()
        self.start()
        self.server(Phase.RUNNING, world=LOCAL.key, loading=True)
        self.hosting.changed.emit()
        self.pump()
        self.hosting.evidence = replace(test_ui.IDLE, phase=Phase.CRASHED, message="ARK closed while loading the map.")
        self.hosting.changed.emit()
        self.pump()
        self.assertIn("ARK closed while loading the map.", self.view.steps.detail.text())
        self.assertIsNotNone(self.panel())
        self.assertIsNone(self.view.starting_key())

    def test_a_failed_starts_reason_is_on_the_page_once_and_never_a_code(self):
        """24 Dec walk: the same sentence stood in the header, in the bar, in the card and under Status."""
        self.local()
        self.start()
        self.server(Phase.RUNNING, world=LOCAL.key, loading=True)
        self.hosting.changed.emit()
        self.pump()
        why = "ARK closed while loading the map."
        self.hosting.evidence = replace(test_ui.IDLE, phase=Phase.CRASHED, message=why, ended_world=LOCAL.key)
        self.hosting.changed.emit()
        self.pump()
        said = [item.text() for item in shown(self.page, QLabel)]
        self.assertEqual(sum(why in text for text in said), 1, said)
        self.assertEqual([text for text in said if "hosting_" in text or text.startswith("Code:")], [])
        self.assertTrue(self.view.steps.retry.isVisibleTo(self.page), "Try again is right there")
        red = [b.text() for b in shown(self.page, QPushButton) if b.property("kind") == "primary"]
        self.assertEqual(red, ["Try again"], "one red button")
        self.view.steps.close.click()        # the card put away: the page itself still says it, once
        self.pump()
        said = [item.text() for item in shown(self.page, QLabel)]
        self.assertEqual(sum(why in text for text in said), 1, said)

    def test_a_world_that_ended_by_itself_can_be_started_again_from_hosting(self):
        self.local()
        why = "ARK closed unexpectedly."
        self.hosting.evidence = replace(test_ui.IDLE, phase=Phase.CRASHED, message=why, ended_world=LOCAL.key)
        self.hosting.changed.emit()
        self.window.open_view(HOME)
        self.window.page_enter.tween.finish()
        self.window.open_view(HOSTING)       # what the notice opens
        self.pump()
        live = self.page.hosting_view
        said = [item.text() for item in shown(self.page, QLabel)]
        self.assertEqual(sum(why in text for text in said), 1, said)
        self.assertEqual([text for text in said if text.startswith("Code:")], [])
        self.assertTrue(live.again.isVisibleTo(self.page))
        self.assertEqual((live.heading.text(), live.heading.eyebrow.text()), (LOCAL.title, "NEEDS ATTENTION"))
        self.assertNotIn("Start a world", live.subtitle.text())
        live.again.click()
        self.pump()
        self.hosting.start.assert_called_once()

    def test_a_start_connect_couldnt_take_says_so(self):
        self.local()
        self.hosting.start.return_value = False
        self.start()
        self.assertEqual(self.toasts[-1][0], "Only Here can’t start yet")
        self.assertIsNone(self.view.starting_key())


class LivePageTests(Base):
    def bars(self):
        """The progress bars on the page, without the meters of this PC."""
        return shown(self.page, QProgressBar) + shown(self.page, Activity) + shown(self.page, StepTrack)

    def test_one_bar_at_a_time(self):
        self.open()
        self.press()
        self.accept()
        self.server(Phase.STARTING)
        for progress in (None, Progress("Loading"), Progress("Mod 2 of 5", 2, 5)):
            self.hosting.web_progress = progress
            self.command("world.start")
            self.page.show_tab("live")
            self.pump()
            with self.subTest(progress=progress):   # without an amount the step's own ring turns, and no bar
                self.assertEqual(len(self.bars()), 1, "the steps are the one bar")
        self.window.open_view(HOME)
        self.window.page_enter.tween.finish()
        self.window.open_view(HOSTING)
        self.pump()
        self.assertEqual(len(self.bars()), 1)

    def test_players_and_messages_wait_until_the_world_is_up(self):
        self.open()
        self.hosting.admin = MagicMock(return_value=True)
        self.show(self.key)
        self.server(Phase.RUNNING)
        self.command("world.start")
        roster = self.page.hosting_view.roster
        self.assertFalse(roster.isVisibleTo(self.page))
        self.hosting.admin.assert_not_called()
        self.server(Phase.PLAYING, players=2)
        self.command(None)
        self.page.show_tab("live")
        self.pump()
        self.hosting.admin.assert_called_once()   # who plays comes by itself then
        self.hosting.admin.call_args[0][1]([{"steamId": "76561190000000001", "name": "Anna"}], "")
        self.pump()
        self.assertTrue(roster.isVisibleTo(self.page))

    def test_the_cards_have_their_names(self):
        self.open()
        said = {item.text() for item in self.page.hosting_view.findChildren(QLabel)}
        self.assertLessEqual({"Playing now", "Wild creatures", "Time of day", "ARK commands", "Technical details"}, said)
        self.assertNotIn("Status", said, "the header says that")

    def test_the_last_save_says_what_is_known(self):
        self.open()
        view = self.page.hosting_view
        for verified, saved_at, words in ((False, None, "No save yet"), (True, None, "Not saved yet"),
                                          (True, time.time(), "Saved just now")):
            world = World(WORLD_KEY, "Ragnarok", "A", "x", verified, studio=True)
            self.hosting.engine.worlds = {WORLD_KEY: world}
            self.server(Phase.READY, saved_at=saved_at)
            view.refresh()
            self.assertEqual(view.saved_words(), words)


class SaveWordsTests(Base):
    def test_a_world_never_saved_says_no_save_yet_everywhere(self):
        for kept in (True, False):
            with self.subTest(kept=kept):
                self.open(kept=kept)
                self.assertIn("No save yet", self.words(self.key))
                self.assertNotIn("Newest save here", self.words(self.key))
                self.show(self.key)
                said = [item.text() for item in shown(self.page.overview, QLabel) if item.property("quickFact") == "Saves"]
                self.assertEqual(said, ["No save yet"])
                self.assertEqual(self.page.no_saves(), "No save yet")


    def test_a_world_saved_elsewhere_never_says_it_has_no_save(self):
        self.open(listed=({**LISTED, "status": "stopped"}, SECOND))
        self.show(self.key)
        self.assertIn("No save on this PC yet", self.words(self.key))
        self.assertEqual(self.page.no_saves(), "No save on this PC yet")


class ElsewhereTests(Base):
    """A sharever.app world kept on this PC while another PC runs it."""

    def test_it_never_says_ready(self):
        for status, words in (("running", "Running"), ("starting", "Starting"),
                              ("stopping", "Saving and stopping")):
            with self.subTest(status=status):
                self.open(listed=({**LISTED, "status": status, "hostIsThisDevice": False, "hostDeviceId": "pc-2",
                                   "hostName": "Anna"}, SECOND))
                card = self.view.rows_by_key()[self.key]
                self.show(self.key)
                # A narrow card says "Running" and names the PC in the tag's tooltip (0.5.3): the name needs the room.
                self.assertEqual((card.tag.toolTip() or card.tag.text.text(), self.page.state.text.text()),
                                 (words, words))
                self.assertIn(card.tag.text.text(), ("Running", "Starting", "Stopping"))
                said = " ".join(self.words(self.key))
                self.assertNotIn("Newest save here", said)
                self.assertNotIn("Ready", said)
                self.assertTrue(self.page.why.text() if not self.page.main.isEnabled() else True)
                self.assertNotEqual(self.page.main.text(), "Cancel start")


class LeaveTests(Base):
    """25 Dec: while this PC was on its way into a friend's world its page still offered Join, and Leave twice."""

    def test_one_leave_in_the_header_and_join_again_after_a_failed_try(self):
        from sharever_connect.views import web_worlds
        world = {**LISTED, "status": "running", "hostIsThisDevice": False, "hostDeviceId": "pc-2", "hostName": "Anna"}
        self.open(listed=(world, SECOND))
        self.show(self.key)
        there = SimpleNamespace(target=lambda: object(), world_id=world["worldId"], name=world["name"])
        self.enterContext(patch.object(web_worlds, "joinable", lambda ctx, world_id: there))
        hosting, wanted = self.window.ctx.hosting, SimpleNamespace(remote=True, world=world["worldId"].upper(),
                                                                      session=world["name"])
        way_in = self.page.way_in
        for joining, stage, words in ((False, None, "Join"), (True, JoinStage.CHECKING, "Leave"),
                                      (False, JoinStage.CANCELLED, "Join")):
            with self.subTest(stage=stage):
                hosting.joining, hosting.join_stage, hosting.join_target = joining, stage, wanted if joining else None
                self.view.web.draw()
                self.page.refresh()
                self.pump()
                self.assertEqual((self.page.main.text(), self.page.main.isEnabled()), (words, True))
                if joining:
                    self.assertTrue(way_in.isVisibleTo(self.page))
                    self.assertFalse(way_in.leave.isVisibleTo(self.page), "one way out, not two")
                    shots = __import__("os").environ.get("SHAREVER_TEST_SHOTS")
                    if shots:
                        self.window.grab().save(f"{shots}/leave.png")


class NarrowTests(Base):
    def test_the_facts_are_never_cut_at_the_side(self):
        from PySide6.QtCore import QRect, Qt
        self.open()
        self.show(self.key)
        for width, columns in ((800, 2), (900, 2), (1136, 2), (1360, 3), (800, 2)):
            self.window.resize(width, 700)
            self.pump()
            values = [w for w in shown(self.page.overview, QLabel) if w.property("quickFact")]
            self.assertEqual(len(values), 5)   # with Creatures
            tops = [w.mapTo(self.page, w.rect().topLeft()).y() for w in values]
            with self.subTest(width=width):
                self.assertEqual(tops.count(tops[0]), columns)
                for value in values:
                    for word in value.text().split():
                        need = value.fontMetrics().boundingRect(QRect(0, 0, 999, 99), Qt.AlignmentFlag.AlignLeft,
                                                                word).width()
                        self.assertLessEqual(need, value.width(), f"{word} is cut")


class GridTests(Base):
    """Cards kept while the grid was laid out again held the height of an earlier width: gaps between the cards, a
    page over twice as tall as its cards, or cards cut off at the bottom."""

    def test_the_list_is_exactly_as_tall_as_its_cards_after_every_resize(self):
        many = tuple({**SECOND, "worldId": f"{n:08d}-eeee-4eee-8eee-eeeeeeeeeeee", "name": f"World {n}"}
                     for n in range(1, 4))
        self.open(listed=(LISTED, SECOND, *many))
        self.window.open_view(WORLDS)
        self.window.page_enter.tween.finish()
        view, box = self.view, self.view.list_card
        few, all_of_them = many[:2], (LISTED, SECOND, *many)
        for width, listed in ((1360, few), (1360, all_of_them), (2560, None), (800, few), (800, all_of_them),
                              (1600, None), (1000, None), (2560, few), (1360, all_of_them), (2560, None), (1360, None)):
            if listed is not None:   # friends' worlds come and go while the window changes
                self.site.answers["worlds/list"] = {"worlds": list(listed)}
                view.web.loading = False
                view.web.load()
            self.window.resize(width, 900)
            self.until(lambda: not view.web.loading and not self.model.busy)
            end = time.monotonic() + 0.25   # the cards settle over a few frames
            self.until(lambda: time.monotonic() > end and not view.card_sizer.pending)
            lines = {}
            for row in view.rows_by_key().values():
                lines.setdefault(row.mapTo(box, row.rect().topLeft()).y(), []).append(row)
            with self.subTest(width=width):
                end = -view.list_layout.verticalSpacing()
                for top, rows in sorted(lines.items()):
                    self.assertEqual(top, end + view.list_layout.verticalSpacing(), "a gap between two lines of cards")
                    for row in rows:
                        self.assertEqual(row.height(), row.line.height(), "a card cut off, or an empty band")
                    end = top + rows[0].height()
                self.assertEqual(box.height(), end)


class CancelTests(unittest.TestCase):
    def can(self, phase, kind=None, loading=False, busy=False):
        evidence = SimpleNamespace(phase=SimpleNamespace(name=phase), loading=loading)
        return can_stop_start(SimpleNamespace(evidence=evidence, web_kind=kind, busy=busy))

    def test_only_when_there_is_something_to_end(self):
        self.assertFalse(can_stop_start(None))
        self.assertFalse(self.can("STOPPED"))                                   # before the first step
        self.assertTrue(self.can("STOPPED", "world.prepare", busy=True))
        self.assertFalse(self.can("STOPPED", "world.applyConfig", busy=True))
        self.assertFalse(self.can("RUNNING", "world.applyConfig", loading=True))
        self.assertTrue(self.can("RUNNING", "world.start", loading=True, busy=True))
        self.assertTrue(self.can("RUNNING", loading=True))                      # a world of this PC only
        self.assertFalse(self.can("STARTING", loading=True, busy=True))         # its step refuses anything else
        self.assertFalse(self.can("READY", "world.start"))                      # up: people may be playing


class ServerWindowTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_the_setting_warns_about_closing_the_window(self):
        from sharever_connect.views.common import SETTINGS
        from sharever_connect.views.settings import SettingRow
        window = self.make(test_ui.IDLE)
        row = next(r for r in window.views[SETTINGS].findChildren(SettingRow)
                   if r.title.text() == "Show the game server window")
        self.assertIn("ends the world without saving", row.detail.text())
        self.assertIn("Save and stop", row.detail.text())


if __name__ == "__main__":
    unittest.main()
