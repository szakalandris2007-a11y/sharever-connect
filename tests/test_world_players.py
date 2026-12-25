"""The People tab's players part (build13 feedback): who plays now and who played before (last seen), Kick,
Ban and Unban after a question, only where the world runs; one line on any other PC."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from sharever_connect.ark_local_protocol import UNANSWERED, AdminAction
from sharever_connect.player_history import PLAYER_LIMIT, PlayerHistory
from sharever_connect.views import world_players
from sharever_connect.views.world_players import WorldPlayers

ANNA = {"steamId": "76561190000000001", "name": "Anna"}
BELA = {"steamId": "76561190000000002", "name": "Béla"}


class FakeHost:
    def __init__(self, playing):
        self.playing, self.commands = list(playing), []
        self.banned, self.here, self.free, self.problem = [], True, True, ""   # what the world's own list says

    def has_world_here(self, key):
        return self.here

    def banned_players(self, key, done):
        if self.free:
            done(None if self.problem else list(self.banned), self.problem)
        return self.free

    def admin(self, command, done):
        self.commands.append(command)
        if command.action is AdminAction.PLAYERS:
            done(list(self.playing), "")
        else:
            if command.action is AdminAction.KICK:
                self.playing = [p for p in self.playing if p["steamId"] != command.argument]
            elif command.action is AdminAction.BAN:
                self.banned.append(command.argument)
            elif command.action is AdminAction.UNBAN:
                self.banned.remove(command.argument)
            done(None, self.problem)
        return True


class PlayerHistoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "players-seen.json"

    def test_seen_kept_newest_first_and_read_again(self):
        history = PlayerHistory(self.path)
        history.seen("island", [ANNA], now=100)
        history.seen("island", [BELA], now=200)
        again = PlayerHistory(self.path)
        self.assertEqual(again.before("island"), [(BELA["steamId"], "Béla", 200), (ANNA["steamId"], "Anna", 100)])
        self.assertEqual(again.before("island", playing=[BELA]), [(ANNA["steamId"], "Anna", 100)])

    def test_bad_ids_and_a_broken_file_are_left_out(self):
        history = PlayerHistory(self.path)
        history.seen("island", [{"steamId": "123", "name": "x"}, {"name": "y"}])
        self.assertFalse(self.path.exists(), "nothing worth keeping")
        self.path.write_text("{nope", encoding="utf-8")
        self.assertEqual(PlayerHistory(self.path).before("island"), [])

    def test_at_most_the_newest_players(self):
        history = PlayerHistory(self.path)
        history.seen("island", [{"steamId": f"7656119{i:010d}", "name": f"P{i}"} for i in range(PLAYER_LIMIT + 5)],
                     now=1)
        self.assertEqual(len(history.before("island")), PLAYER_LIMIT)

    def test_bans_and_unbans(self):
        history = PlayerHistory(self.path)
        history.banned("island", ANNA["steamId"], "Anna")
        self.assertEqual(PlayerHistory(self.path).bans("island"), [(ANNA["steamId"], "Anna")])
        history.unbanned("island", ANNA["steamId"])
        self.assertEqual(PlayerHistory(self.path).bans("island"), [])


class WorldPlayersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.history = PlayerHistory(Path(self.folder.name) / "players-seen.json")
        self.toasts = []

    def players(self, host, running=True):
        widget = WorldPlayers(host, self.history, "island", running, lambda *a: self.toasts.append(a))
        self.addCleanup(widget.close)
        return widget

    @staticmethod
    def unfold(widget):
        """Who played before and who is banned stand in folds (0.5.6)."""
        for fold in (widget.before_frame, widget.banned_frame):
            fold.set_expanded(True, animate=False)

    def buttons(self, widget):
        self.unfold(widget)
        return {b.accessibleName(): b for b in widget.findChildren(QPushButton) if b.isVisibleTo(widget)}

    def test_on_the_host_pc_now_playing_with_kick_and_ban(self):
        self.history.seen("island", [BELA], now=10)
        host = FakeHost([ANNA])
        widget = self.players(host)
        found = self.buttons(widget)
        self.assertIn("Kick Anna", found)
        self.assertIn("Ban Anna", found)
        self.assertIn("Ban Béla", found, "played before: can be banned too")
        self.assertNotIn("Kick Béla", found)
        with mock.patch.object(world_players, "confirm", return_value=True):
            found["Kick Anna"].click()
        self.assertEqual(host.commands[-2].action, AdminAction.KICK)
        self.assertEqual(self.toasts[-1][0], "Anna was kicked")
        self.assertIn("Ban Anna", self.buttons(widget), "Anna is in Played before now")

    def test_ban_then_unban_is_remembered(self):
        host = FakeHost([ANNA])
        widget = self.players(host)
        with mock.patch.object(world_players, "confirm", return_value=True):
            self.buttons(widget)["Ban Anna"].click()
            self.assertEqual(self.history.bans("island"), [(ANNA["steamId"], "Anna")])
            self.buttons(widget)["Unban Anna"].click()
        self.assertEqual((host.banned, self.history.bans("island")), ([], []))
        self.assertNotIn("Unban Anna", self.buttons(widget))

    def texts(self, widget):
        self.unfold(widget)
        return [w.text() for w in widget.findChildren(QLabel) if w.isVisibleTo(widget)]

    def test_who_is_banned_comes_from_the_worlds_own_list(self):
        """Banned on the Live tab, on sharever.app or on an earlier host's PC: they can all be unbanned here."""
        self.history.seen("island", [BELA], now=10)
        self.history.banned("island", ANNA["steamId"], "Anna")   # noted once, not on the world's list anymore
        host = FakeHost([])
        host.banned = [BELA["steamId"], "76561190000009876"]
        widget = self.players(host)
        found = self.buttons(widget)
        self.assertEqual({n for n in found if n.startswith("Unban")}, {"Unban Béla", "Unban Player …9876"})
        self.assertNotIn("Ban Béla", found)
        self.assertFalse([t for t in self.texts(widget) if "7656119" in t], "never a whole Steam ID")
        with mock.patch.object(world_players, "confirm", return_value=True):
            found["Unban Player …9876"].click()
        self.assertEqual(host.banned, [BELA["steamId"]])

    def test_a_stopped_world_shows_its_bans_without_unban(self):
        host = FakeHost([])
        host.banned = [ANNA["steamId"]]
        widget = WorldPlayers(None, self.history, "island", False, lambda *a: None, lists=host)
        self.addCleanup(widget.close)
        self.assertIn("Player …0001", self.texts(widget))
        self.assertFalse([n for n in self.buttons(widget) if n.startswith("Unban")])
        host.here = False   # another PC has the world now: this PC's list is old
        widget = WorldPlayers(None, self.history, "island", False, lambda *a: None, lists=host)
        self.addCleanup(widget.close)
        self.assertNotIn("Banned", self.texts(widget))

    def test_a_busy_server_is_said_and_asked_again(self):
        host = FakeHost([])
        host.banned, host.free = [ANNA["steamId"]], False
        with mock.patch.object(world_players.QTimer, "singleShot") as later:
            widget = self.players(host)
        self.assertIn(world_players.BANS_BUSY, self.texts(widget))
        host.free = True
        later.call_args.args[-1]()
        self.assertIn("Unban Player …0001", self.buttons(widget))
        self.assertNotIn(world_players.BANS_BUSY, self.texts(widget))

    def test_a_ban_without_an_answer_says_so_and_shows_what_came_of_it(self):
        host = FakeHost([ANNA])
        widget = self.players(host)
        read, host.banned_players = host.banned_players, lambda key, done: done(list(host.banned), "") or True
        host.problem = UNANSWERED
        with mock.patch.object(world_players, "confirm", return_value=True):
            self.buttons(widget)["Ban Anna"].click()
        self.assertEqual(self.toasts, [("No answer from ARK", UNANSWERED, "warning")])
        self.assertIn("Unban Anna", self.buttons(widget))

    def test_saying_no_sends_nothing(self):
        host = FakeHost([ANNA])
        widget = self.players(host)
        with mock.patch.object(world_players, "confirm", return_value=False):
            self.buttons(widget)["Ban Anna"].click()
        self.assertEqual([c.action for c in host.commands], [AdminAction.PLAYERS])

    def test_on_another_pc_who_played_before_and_no_buttons(self):
        self.history.seen("island", [BELA], now=10)
        widget = self.players(None)
        self.assertTrue(widget.now_frame.isHidden())
        self.assertFalse(widget.before_frame.isHidden())
        self.assertIn("Béla", " ".join(self.texts(widget)))
        self.assertFalse([n for n in self.buttons(widget) if n.startswith(("Kick", "Ban", "Unban"))])

    def test_not_running(self):
        widget = self.players(FakeHost([ANNA]), running=False)
        self.assertTrue(widget.now_frame.isHidden() and widget.before_frame.isHidden(), "nothing to say, no card")


class PageTests(unittest.TestCase):
    """The page of a world of this PC only shows WorldPlayers itself: the world page's own call reaches it (0.5.3)."""

    def test_the_page_says_starting_running_and_stopped(self):
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        from sharever_connect.views.world_page import WorldPage
        from sharever_connect.views.world_people import WorldPeopleTab
        from sharever_connect.views.world_players import WorldPlayers
        host, heard = object(), []
        tab = NS(host=None, running=False, starting=False, playing=[], here=False, set_running=lambda on: None,
                 show_now=lambda: heard.append((tab.running, tab.starting, tab.host)), show_before=lambda: None)
        tab.follow_world = lambda *a, **k: WorldPlayers.follow_world(tab, *a, **k)
        page = NS(people_tab=tab)
        with patch("shiboken6.isValid", return_value=True):
            for running, starting in ((True, True), (True, False), (False, False)):
                page.world_running = lambda on=running: on
                page.world_starting = lambda on=starting, here=host if running else None: (on, here)
                WorldPage.tell_running(page)
        self.assertEqual(heard, [(False, True, host), (True, False, host), (False, False, None)])
        import inspect
        self.assertEqual(list(inspect.signature(WorldPeopleTab.follow_world).parameters),
                         list(inspect.signature(WorldPlayers.follow_world).parameters), "the page calls either")


if __name__ == "__main__":
    unittest.main()
