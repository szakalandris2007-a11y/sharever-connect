"""0.5.0: the player's own ARK only takes mods the player's own Steam has."""

import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from sharever_connect import steam_get
from sharever_connect.client_mods import BY_STEAM, INSTALL, MISSING, REPAIR, READY, ClientMods, ServerMods, steam_wanted
from sharever_connect.client_mods_qt import ClientModsModel
from sharever_connect.mod_sync import GET, READY as STEP_READY, STEAM_CARD, SmartSync, plan_mods
from sharever_connect.views.mods_ready import NEXT, SINGLY, STEAM, STEAM_ALL, card_words
from tests.test_client_mods import make_game, put_mod, receipt, subscribe

A, B, C, D = "1315573129", "1681125667", "2200048898", "899987403"
NAMES = {A: "Ark Eternal", B: "Primal Fear", C: "Structures Plus"}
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


class QueueCase(unittest.TestCase):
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


class QueueTests(QueueCase):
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
        ready.todo = tuple(NS(id=number, title=title) for number, title in ((A, "Ark Eternal"), (B, "Primal Fear"), (C, "")))
        ready.steam_ids = frozenset({B})
        pill, _tone, words, detail, action = card_words(ready)
        self.assertTrue(words.startswith(f"Missing: Ark Eternal and Mod {C}. Get them in Steam."), words)
        self.assertEqual((pill, action), ("2 mods not in Steam", STEAM))
        self.assertIn("as soon as Steam and ARK have them", words + detail)
        ready.place = (3, 9, "Structures Plus")
        _pill, _tone, words, _detail, action = card_words(ready)
        self.assertEqual((words, action), ("3 of 9 · Structures Plus. Press Subscribe on its page in Steam.", NEXT))
        ready.place, ready.in_steam = None, 3
        ready.todo = tuple(NS(id=n, title="", action=GET, why=INSTALL) for n in (A, B, C))
        self.assertEqual(card_words(ready)[0::4], ("ARK has 3 mods to install", ""))
        ready.todo[1].why = REPAIR
        self.assertEqual(card_words(ready)[0::4], ("1 mod to repair", "repair"))


class CollectionTests(QueueCase):
    """One page for every mod: the world or the list names a Steam collection, Subscribe to all is Steam's button."""

    COLLECTION = "2500000001"

    def test_one_page_opens_and_the_mods_are_ticked_off_as_they_arrive(self):
        told = []
        self.model.changed.connect(lambda: told.append(self.steam.place(WORLD)))
        self.assertTrue(self.steam.start(WORLD, (A, B, C), self.COLLECTION))
        self.assertEqual((self.opened, tuple(self.steam.place(WORLD))), ([self.COLLECTION], (0, 3, "")))
        self.steam.looked(frozenset({B}))
        self.steam.looked(frozenset({B}))                      # nothing new: nothing said
        self.steam.looked(None)
        self.steam.looked(frozenset({A, B}))
        self.assertEqual([place[0] for place in told if place], [0, 1, 2])
        self.assertEqual(steam_get.page_words(self.steam.place(WORLD)),
                         "2 of 3 in Steam. Press Subscribe to all on the collection’s page in Steam.")
        self.assertEqual(self.checks, [])
        self.steam.looked(frozenset({A, B, C, D}))
        self.assertIsNone(self.steam.key)
        self.assertEqual((self.opened, self.checks), ([self.COLLECTION], [1]))
        self.assertFalse(self.steam.timer.isActive())

    def test_one_by_one_takes_over_when_the_collection_lacks_some(self):
        self.steam.start(WORLD, (A, B, C), self.COLLECTION)
        self.steam.looked(frozenset({A}))
        self.steam.next()
        self.assertEqual((self.opened, self.steam.place(WORLD)[:2]), ([self.COLLECTION, B], (2, 3)))
        self.assertNotIsInstance(self.steam.place(WORLD), steam_get.CollectionPlace)
        self.steam.looked(frozenset({A, B}))
        self.assertEqual(self.opened[-1], C)

    def test_one_missing_mod_or_no_collection_stays_one_by_one(self):
        self.steam.start(WORLD, (B,), self.COLLECTION)
        self.steam.stop()
        self.assertIsNone(self.steam.collection)
        for wrong in (None, "", "12", "2500000001/../x", "steam://run/1", 2500000001, ["2500000001"], "９９９９９９"):
            self.steam.start(WORLD, (B, C), wrong)
            self.steam.stop()
        self.assertEqual(set(self.opened), {B})

    def test_a_worlds_collection_comes_with_its_mods_and_a_wrong_one_is_ignored(self):
        self.model.check = lambda **k: None
        mods = [{"id": A, "enabled": True}, {"id": B, "enabled": True}]
        for sent, kept in ((self.COLLECTION, self.COLLECTION), ("https://evil.example/1", None), (7, None),
                           (None, None)):
            self.model._listed(WORLD, {"mods": mods, "collectionId": sent}, None)
            self.assertEqual(self.model.collections[WORLD], kept)
        self.model._listed(WORLD, {"mods": mods}, None)        # sharever.app of today: no such field
        self.assertIsNone(self.model.collections[WORLD])

    def test_every_place_with_the_button_uses_the_collection(self):
        from sharever_connect.client_mods import ModState
        from sharever_connect.views.mods import ModsLine
        self.model._listed(WORLD, {"mods": [A, B], "collectionId": self.COLLECTION}, None)
        self.model.states = {WORLD: (ModState(A, "", 1, MISSING), ModState(B, "", 1, MISSING))}
        self.model.engine = NS()
        line = ModsLine(NS(client_mods=self.model), WORLD, "Island")
        self.addCleanup(line.deleteLater)
        self.assertEqual(line.download.text(), "Get all in Steam")
        line.start()
        line.refresh()
        self.assertEqual(self.opened, [self.COLLECTION])
        self.assertEqual((line.download.text(), line.stop.isHidden()), ("One by one", False))
        line.start()
        self.assertEqual(self.opened, [self.COLLECTION, A])
        self.steam.stop()
        sync = SmartSync(self.model, None)                     # the world card
        self.assertEqual(card_words(sync.readiness(WORLD, {}))[-1], STEAM_ALL)
        self.model.download(WORLD)
        self.assertEqual(card_words(sync.readiness(WORLD, {}))[-1], SINGLY)

    def test_a_mod_lists_page(self):
        from sharever_connect.views.mods_get_all import GetAll, run_key
        entries = [NS(id=A), NS(id=B)]
        found = NS(ready=0, total=2, states={A: MISSING, B: MISSING})
        self.model.engine = NS()
        screen = NS(item=NS(id="x", collection_id=self.COLLECTION), draft=entries, on_pc=found, name="Pack",
                    holds_mods=lambda: True, size_of=lambda _id: None, read_on_pc=lambda force=False: None)
        page = GetAll(screen, NS(client_mods=self.model))
        self.addCleanup(page.deleteLater)
        page.refresh()
        self.assertEqual((page.start_button.text(), page.status(A)[0]), ("Get all 2 mods in Steam", ""))
        page.start()
        self.assertEqual((self.opened, self.steam.key), ([self.COLLECTION], run_key("x")))
        self.steam.looked(frozenset({A}))
        self.assertEqual((page.status(A)[0], page.status(B)[0]), ("In Steam", "Not in Steam yet"))
        self.assertEqual(page.resume_button.text(), "One by one")
        self.assertTrue(page.line.text().startswith("1 of 2 in Steam."))
        page.resume()
        self.assertEqual(self.opened[-1], B)
        page.cancel()
        self.assertEqual(page.status(A)[0], "")
        screen.item = NS(id="x")                               # a list without one: as before
        page.refresh()
        self.assertEqual(page.start_button.text(), "Get 1 mod in Steam")


class BeforeJoinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_question_with_long_names_shows_whole(self):
        from sharever_connect.components import Dialog
        from sharever_connect.views.join_gate import JoinQuestion
        from sharever_connect.views.mods_ready import ask_to_join, missing_names, names_text
        long = "An Extremely Long Workshop Name With Every Creature And Structure Of The Season & More (v2.1)"
        found = []

        def look(box):
            box.show()
            self.app.processEvents()
            found.extend((words.text()[:40], words.height()) for words in (box.heading, box.detail)
                         if words.height() < words.heightForWidth(words.width()) - 1)
            for control in (box.cancel_button, box.confirm_button):
                if control.width() < control.sizeHint().width() or not box.rect().contains(control.geometry()):
                    found.append((control.text(), control.geometry()))
            box.reject()
            return box.result()
        with patch.object(Dialog, "exec", look):
            for title in (f"{long} isn’t in your Steam yet", "9 mods aren’t in your Steam yet"):
                self.assertEqual(ask_to_join(None, title, missing_names([long] * 9) + "Get them first.", "Wait", "x", 9), "")
        with patch.object(JoinQuestion, "exec", look):
            JoinQuestion(None, "9 mods aren’t in your Steam yet", f"{names_text([long] * 9)}. Get them first.",
                         "Get all in Steam", unsure=True).exec()
        self.assertEqual(found, [])

    def test_the_question_shows_whole_at_125_150_and_200_percent(self):
        import os
        import subprocess
        import sys
        name = "tests.test_steam_get.BeforeJoinTests.test_a_question_with_long_names_shows_whole"
        for scale in ("1.25", "1.5", "2"):
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale,
                   "QT_SCALE_FACTOR_ROUNDING_POLICY": "PassThrough", "PYTHONIOENCODING": "utf-8"}
            run = subprocess.run([sys.executable, "-m", "unittest", name], env=env, timeout=240, encoding="utf-8",
                                 stdin=subprocess.DEVNULL, capture_output=True, errors="replace")
            self.assertEqual(run.returncode, 0, f"at {scale}: {run.stderr[-2000:]}")


if __name__ == "__main__":
    unittest.main()
