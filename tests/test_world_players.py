"""The People tab's players part (build13 feedback): who plays now and who played before (last seen), Kick,
Ban and Unban after a question, only where the world runs; one line on any other PC."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.ark_local_protocol import AdminAction
from sharever_connect.player_history import PLAYER_LIMIT, PlayerHistory
from sharever_connect.views import world_players
from sharever_connect.views.world_players import ELSEWHERE, NOT_RUNNING, WorldPlayers

ANNA = {"steamId": "76561190000000001", "name": "Anna"}
BELA = {"steamId": "76561190000000002", "name": "Béla"}


class FakeHost:
    def __init__(self, playing):
        self.playing, self.commands = list(playing), []

    def admin(self, command, done):
        self.commands.append(command)
        if command.action is AdminAction.PLAYERS:
            done(list(self.playing), "")
        else:
            if command.action is AdminAction.KICK:
                self.playing = [p for p in self.playing if p["steamId"] != command.argument]
            done(None, "")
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

    def buttons(self, widget):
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
        self.assertEqual(self.history.bans("island"), [])

    def test_saying_no_sends_nothing(self):
        host = FakeHost([ANNA])
        widget = self.players(host)
        with mock.patch.object(world_players, "confirm", return_value=False):
            self.buttons(widget)["Ban Anna"].click()
        self.assertEqual([c.action for c in host.commands], [AdminAction.PLAYERS])

    def test_on_another_pc_one_line_and_no_buttons(self):
        self.history.seen("island", [BELA], now=10)
        widget = self.players(None)
        texts = [w.text() for w in widget.findChildren(type(widget.note))]
        self.assertIn(ELSEWHERE, texts)
        self.assertFalse([n for n in self.buttons(widget) if n.startswith(("Kick", "Ban", "Unban"))])

    def test_not_running(self):
        widget = self.players(FakeHost([ANNA]), running=False)
        self.assertEqual(widget.note.text(), NOT_RUNNING)


if __name__ == "__main__":
    unittest.main()
