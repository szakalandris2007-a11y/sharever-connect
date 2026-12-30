"""A world's page says what is going on (build13 feedback): a world that stopped with a problem reads "Needs
attention" with the reason in one line and a Fix it button, not Ready; while it still loads there is Cancel
start but no Join world (a join then only fails)."""
import time
import unittest
from dataclasses import replace

from sharever_connect import who_plays
from sharever_connect.ark_hosting import Phase
from sharever_connect.views.common import HELP, HOSTING, WORLDS
from sharever_connect.views.world_page import one_line
from tests import test_ui


class WorldPageStateTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def settle(self, seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    def page_for(self, evidence):
        window = self.make(evidence)
        window.guide.close_guide()
        window.resize(1600, 1000)
        window.show()
        self.addCleanup(window.hide)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.settle()
        view.select(("local", "island"))
        window.page_enter.tween.finish()
        self.settle()
        return window, window.views[HOSTING]

    def test_a_crashed_world_says_why_and_offers_fix_it(self):
        crashed = replace(test_ui.IDLE, phase=Phase.CRASHED, world="island", map="TheIsland",
                          message="ARK closed while loading the map. Check the server log for details.")
        window, page = self.page_for(crashed)
        self.assertEqual(page.state.text.text(), "Needs attention")
        self.assertEqual(page.meta.text(), "ARK closed while loading the map.")
        self.assertTrue(page.fix.isVisibleTo(page))
        self.assertEqual(page.main.property("kind"), "secondary", "Fix it is the one red button")
        from unittest.mock import MagicMock
        self.hosting.search = MagicMock(return_value=False)   # Help looks the reason up (no service here)
        page.fix.click()
        self.settle()
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.assertEqual(window.views[HELP].search.text(), "ARK closed while loading the map.")

    def test_the_page_of_a_world_whose_server_really_crashed_says_so(self):
        """23 Dec: the engine's own evidence after a crash names no running world, and the page said Ready."""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from sharever_connect.ark_hosting import ArkHosting, Ports, Run
        root = Path(self.enterContext(TemporaryDirectory()))
        host = ArkHosting(root / "host.json", lambda _: None)
        for world in test_ui.WORLD_LIST:
            host.worlds[world.key] = replace(world, install=str(root))
        host._write(run=Run("island", "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 1.0))
        with patch.object(host, "_process", return_value=None):
            host.observe()
        self.assertIsNone(host.evidence.world)
        window, page = self.page_for(host.evidence)
        self.assertEqual(page.state.text.text(), "Needs attention")
        self.assertEqual(page.meta.text(), one_line(host.evidence.message))
        self.assertTrue(page.fix.isVisibleTo(page))
        window.views[WORLDS].select(("local", "duo"))
        window.page_enter.tween.finish()
        self.settle()
        self.assertFalse(page.fix.isVisibleTo(page), "the other world is fine")

    def test_another_world_on_this_pc_is_not_marked(self):
        crashed = replace(test_ui.IDLE, phase=Phase.CRASHED, world="duo", map="ScorchedEarth_P")
        _window, page = self.page_for(crashed)
        self.assertFalse(page.fix.isVisibleTo(page))
        self.assertEqual(page.main.property("kind"), "primary")

    def test_no_join_while_it_still_loads(self):
        starting = replace(test_ui.LIVE, phase=Phase.STARTING, players=None, query_verified=False, saved_at=None)
        _window, page = self.page_for(starting)
        live = page.hosting_view
        self.assertTrue(live.stop_start.isVisibleTo(page))
        self.assertFalse(live.join.isVisibleTo(page))

    def test_one_line_keeps_the_first_sentence(self):
        self.assertEqual(one_line("Port 7777 is busy.  Close the other server."), "Port 7777 is busy.")
        self.assertEqual(one_line("No sentence end"), "No sentence end")


class SavesTabTests(WorldPageStateTests):
    locals().update({n: None for n in dir(WorldPageStateTests) if n.startswith("test_")})

    def test_saves_tab_lists_the_newest_backups_and_restores_safely(self):
        from unittest.mock import patch
        window, page = self.page_for(test_ui.IDLE)
        self.hosting.snapshots.return_value = test_ui.ScreenTests.backups(self)
        page.show_tab("saves")
        page.fill()
        self.assertEqual(page.restores, [], "the backups are read off the UI thread")
        test_ui.settle_reads(self.app)
        self.settle()
        self.assertEqual(len(page.restores), 2)
        buttons = [b.text() for b in page.saves.findChildren(type(page.fix)) if b.isVisibleTo(page.saves)]
        self.assertFalse([b for b in buttons if "ackups" in b], "no second window")
        self.assertEqual(buttons.count("Go back to this"), 2)
        with patch("sharever_connect.views.worlds.confirm", return_value=False) as asked:
            page.restores[0].click()
            test_ui.settle_reads(self.app)   # the backup's mods are compared off the UI thread first
        self.assertIn("kept as a backup first", asked.call_args[0][2])
        self.hosting.go_back.assert_not_called()
        with patch("sharever_connect.views.worlds.confirm", return_value=True):
            page.restores[0].click()
            test_ui.settle_reads(self.app)
        self.hosting.go_back.assert_called_once_with("island", 7)
        self.hosting.restore.assert_not_called()

    def test_no_restore_while_a_world_runs(self):
        _window, page = self.page_for(test_ui.LIVE)
        self.hosting.snapshots.return_value = test_ui.ScreenTests.backups(self)
        page.show_tab("saves")
        page.fill()
        test_ui.settle_reads(self.app)
        self.settle()
        self.assertEqual(page.restores, [], "no Go back button while the world runs")
        from PySide6.QtWidgets import QLabel
        stops = [item for item in page.saves.findChildren(QLabel)
                 if item.text() == "Stop the world to go back to an earlier save." and item.isVisibleTo(page.saves)]
        self.assertEqual(len(stops), 1, "said once, above the list")


class PeoplePlayersTests(WorldPageStateTests):
    locals().update({n: None for n in dir(WorldPageStateTests) if n.startswith("test_")})

    def test_the_host_pc_lists_who_plays_on_the_people_tab(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from sharever_connect.player_history import PlayerHistory
        from sharever_connect.views import world_page
        from sharever_connect.views.world_players import WorldPlayers
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        history = PlayerHistory(Path(folder.name) / "players-seen.json")
        with patch.object(world_page, "_HISTORY", [history]):
            window, page = self.page_for(test_ui.LIVE)
            who_plays.follow(window)   # as Connect does at its start
            self.hosting.admin = MagicMock(return_value=True)
            self.hosting.players = [{"steamId": "76561190000000001", "name": "Anna"}]
            self.hosting.changed.emit()   # hosting looked at the world
            page.show_tab("people")
            self.settle()
        self.assertIsInstance(page.people_tab, WorldPlayers)
        self.assertTrue(page.people_tab.here)
        self.assertEqual([p["name"] for p in page.people_tab.playing], ["Anna"])
        self.assertEqual(history.before("island")[0][1], "Anna", "noted for Played before")
        self.hosting.admin.assert_not_called()   # no page asks ARK for a list of its own

    def test_every_page_names_the_same_players(self):
        """28 Dec, 0.5.10: "Playing now" on People named one player and the Live tab another."""
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from sharever_connect.player_history import PlayerHistory
        from sharever_connect.views import world_page
        anna, bela = ({"steamId": f"7656119000000000{n}", "name": name} for n, name in ((1, "Anna"), (2, "Béla")))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        history = PlayerHistory(Path(folder.name) / "players-seen.json")

        def look(*players):   # the world was looked at: as many players as before, maybe others
            self.hosting.players = list(players)
            self.hosting.evidence = replace(self.hosting.evidence, players=len(players),
                                            people_change=self.hosting.evidence.people_change + 1)
            self.hosting.changed.emit()

        def names(part):
            return [player["name"] for player in part]
        with patch.object(world_page, "_HISTORY", [history]):
            window, page = self.page_for(replace(test_ui.LIVE, players=1))
            who_plays.follow(window)
            self.hosting.admin = MagicMock(return_value=True)
            look(anna)
            page.show_tab("people")
            self.settle()
            tab = page.people_tab
            page.show_tab("live")   # hours on another tab
            look(bela)
            self.settle()
            self.assertEqual([row[1] for row in history.before("island", [bela])], ["Anna"], "noted all the same")
            self.assertEqual(names(page.hosting_view.roster.players), ["Béla"])
            page.show_tab("people")
            self.assertIs(page.people_tab, tab)
            self.assertEqual(names(tab.playing), ["Béla"], "at once")
            look(anna, bela)
            self.assertEqual(names(page.people_tab.playing), names(page.hosting_view.roster.players))
            look()
            self.assertEqual((page.people_tab.playing, page.hosting_view.roster.players), ([], []))


class PlayersHereTests(unittest.TestCase):
    """The one list of who plays (HostingJobs.players_here), and when it isn't known."""

    def test_a_list_only_beside_a_number(self):
        from types import SimpleNamespace as NS
        from sharever_connect.hosting_panel import HostingJobs
        people = [{"steamId": "76561190000000001", "name": "Anna"}]
        engine = NS(players_here=lambda: people)
        for running, players, wanted in ((True, 1, people), (True, 0, []), (True, None, None), (False, 1, None),
                                         (None, None, None)):
            seen = NS(process_running=running, players=players)
            self.assertEqual(HostingJobs.players_here(NS(evidence=seen, engine=engine)), wanted, (running, players))


if __name__ == "__main__":
    unittest.main()
