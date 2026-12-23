"""0.5.0: the player's own ARK only takes mods the player's own Steam has."""

import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import steam_get
from sharever_connect.client_mods import BY_STEAM, MISSING, READY, ClientMods, ServerMods, steam_wanted
from sharever_connect.client_mods_qt import ClientModsModel
from sharever_connect.mod_sync import GET, READY as STEP_READY, STEAM_CARD, plan_mods
from sharever_connect.views.mods_ready import NEXT, STEAM, card_words
from tests.test_client_mods import make_game, put_mod, receipt, subscribe

A, B, C, D = "1315573129", "1681125667", "2200048898", "899987403"
WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"


class ReadyRuleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.game = make_game(folder.name)
        self.tools = folder.name
        self.mods = ClientMods(folder.name, self.game, through_steam=True)

    def states(self, *numbers):
        return {item.id: (item.state, item.source) for item in self.mods.states(numbers, {})}

    def test_ready_means_steam_has_it_and_ark_installed_it(self):
        put_mod(self.game, A)                       # both
        put_mod(self.game, B)
        receipt(self.game, B, "123")                # Connect's own copy only: ARK downloads it again
        subscribe(self.game, A, C)                  # C: Steam has it, ARK hasn't installed it yet
        self.assertEqual(self.states(A, B, C, D), {A: (READY, BY_STEAM), B: (MISSING, None),
                                                   C: (MISSING, BY_STEAM), D: (MISSING, None)})

    def test_a_subscription_counts_before_steam_has_downloaded_it(self):
        workshop = self.game.parent.parent / "workshop"
        workshop.mkdir(parents=True)
        (workshop / "appworkshop_346110.acf").write_text(
            '"AppWorkshop"\n{\n"WorkshopItemsInstalled"\n{\n}\n"WorkshopItemDetails"\n{\n"%s"\n{\n"subscribedby" "1"\n}\n'
            '"%s"\n{\n"manifest" "1"\n}\n}\n}\n' % (A, B), encoding="utf-8")
        self.assertEqual(steam_wanted(self.game), {A})
        put_mod(self.game, A)
        self.assertEqual(self.states(A)[A], (MISSING, BY_STEAM))   # an old copy: Steam is still downloading

    def test_no_record_means_nothing_and_an_unreadable_one_means_unknown(self):
        self.assertEqual(steam_wanted(self.game), frozenset())
        subscribe(self.game, A)
        (self.game.parent.parent / "workshop" / "appworkshop_346110.acf").write_text('"AppWorkshop"\n{\n"x', "utf-8")
        self.assertIsNone(steam_wanted(self.game))

    def test_the_plan_asks_for_a_missing_mod_even_when_connect_has_a_copy(self):
        put_mod(self.game, B)
        receipt(self.game, B, "123")
        put_mod(self.game, A)
        subscribe(self.game, A)
        steps = plan_mods(self.mods.states((A, B), {}))
        self.assertEqual([step.action for step in steps], [STEP_READY, GET])

    def test_a_host_who_is_subscribed_to_nothing_still_gets_the_servers_mods(self):
        model = ClientModsModel(NS(parity=True, call=lambda *a: None), self.tools, server_root=lambda: self.game)
        self.addCleanup(lambda: (model.quick.shutdown(wait=False), model.slow.shutdown(wait=False)))
        server = ServerMods(self.tools, self.game)
        model.lists, model.hosted = {WORLD: ((A,), model.now())}, {WORLD}
        model.server_states = {WORLD: tuple(server.states((A,), {}))}
        model._server = lambda root: server
        started = []
        model._start = lambda world, numbers, kind="game": started.append((numbers, kind))
        self.assertTrue(model.download(WORLD, "server"))
        self.assertEqual(started, [((A,), "server")])
        self.assertIsNone(model.steam.key)


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.model = ClientModsModel(NS(parity=True, call=lambda *a: None), "tools")
        self.addCleanup(self.model.close)
        self.checks = []
        self.model.check = lambda **k: self.checks.append(1)
        self.opened = []
        self.steam = self.model.steam
        self.steam.open_page = lambda number: self.opened.append(number) or True

    def test_one_page_after_another_and_mods_steam_has_are_skipped(self):
        self.steam.have = frozenset({A})
        self.assertTrue(self.steam.start(WORLD, (A, B, C, D)))
        self.assertEqual((self.opened, self.steam.place(WORLD)[:2]), ([B], (1, 3)))
        self.assertIsNone(self.steam.place("another world"))
        self.steam.looked(frozenset({A}))                      # not subscribed yet: the page stays
        self.steam.looked(None)                                # Steam is writing its record
        self.assertEqual(self.opened, [B])
        self.steam.looked(frozenset({A, B, C}))                # C came along meanwhile: skipped
        self.assertEqual((self.opened, self.steam.place(WORLD)[:2]), ([B, D], (3, 3)))
        self.steam.looked(frozenset({A, B, C, D}))
        self.assertIsNone(self.steam.key)
        self.assertFalse(self.steam.timer.isActive())
        self.assertEqual(self.checks, [1])                     # what is ready now
        self.assertFalse(self.steam.start(WORLD, (A, B)))      # nothing left to get

    def test_next_and_stop_are_the_persons_own(self):
        self.steam.start(WORLD, (B, C))
        self.steam.next()
        self.assertEqual(self.opened, [B, C])
        self.steam.stop()
        self.steam.looked(frozenset({B, C}))
        self.assertEqual(self.opened, [B, C])
        self.assertIsNone(self.steam.place(WORLD))

    def test_steam_that_cant_be_opened_is_said(self):
        self.steam.open_page = lambda number: False
        self.assertFalse(self.steam.start(WORLD, (B,)))
        self.assertEqual(self.steam.problem, steam_get.NO_STEAM)
        self.assertFalse(self.steam.timer.isActive())

    def test_only_steams_own_page_address_is_opened(self):
        with patch.object(steam_get.QDesktopServices, "openUrl", return_value=True) as opened:
            steam = steam_get.SteamGet(self.model, lambda: None)
            steam.start(WORLD, ("12;x", B))
            steam.stop()
        self.assertEqual([call.args[0].toString() for call in opened.call_args_list],
                         [f"steam://url/CommunityFilePage/{B}"])

    def test_the_card_counts_what_steam_lacks_and_what_ark_still_installs(self):
        ready = NS(kind=STEAM_CARD, todo=(1, 2, 3), in_steam=1, place=None, problem="", steps=(), job=None, stop=None,
                   total=4, running=True, reported=True, checked=None, short=None, gone=False)
        pill, _tone, _words, detail, action = card_words(ready)
        self.assertEqual((pill, action), ("2 mods not in Steam", STEAM))
        self.assertIn("may time out", detail)
        ready.place = (3, 9, "Structures Plus")
        _pill, _tone, words, _detail, action = card_words(ready)
        self.assertEqual((words, action), ("3 of 9 · Structures Plus. Press Subscribe on its page in Steam.", NEXT))
        ready.place, ready.in_steam = None, 3
        self.assertEqual(card_words(ready)[0::4], ("ARK has 3 mods to install", ""))


class BeforeJoinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def ask(self, answer, states):
        from sharever_connect.client_mods import ModState
        from sharever_connect.client_mods_qt import WorldMods
        from sharever_connect.views import mods, mods_ready
        calls, shown = [], []
        world = WorldMods(tuple(ModState(number, "", 1, MISSING, source) for number, source in states))
        model = NS(through_steam=True, lists={}, world=lambda _id: world, download=lambda _id: calls.append("steam"),
                   steam=NS(follow=lambda: calls.append("follow")))

        class Box:
            DialogCode = mods.Dialog.DialogCode

            def __init__(self, _parent, title, detail, confirm, cancel):
                shown.extend((title, detail, confirm, cancel))

            def exec(self):
                return self.DialogCode.Accepted if answer else self.DialogCode.Rejected
        with patch.object(mods, "Dialog", Box), patch.object(mods_ready, "restart_first", lambda *a: True):
            return mods.check_before_join(NS(client_mods=model), WORLD, "Ragnarok", None), calls, shown

    def test_joining_is_never_blocked(self):
        goes, calls, shown = self.ask(False, ((A, None), (B, None)))
        self.assertEqual((goes, calls), (True, ["follow"]))
        self.assertEqual((shown[0], shown[2:]), ("2 mods aren’t in your Steam yet", ["Get them in Steam", "Join anyway"]))
        self.assertEqual(self.ask(True, ((A, None),))[:2], (False, ["steam"]))
        self.assertTrue(self.ask(True, ((A, BY_STEAM),))[0])          # only ARK still has to install it


if __name__ == "__main__":
    unittest.main()
