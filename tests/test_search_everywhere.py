"""Every search box finds what is there and shows nothing else: the one matching rule (matching.py), searches whose
old answers never replace newer ones (background.NewestRead), and each box: the top bar, the Workshop, Community,
My lists, Friends, Add a friend and Help. Fakes only: nothing here reaches the network."""

import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from sharever_connect import matching, workshop_search as ws
from sharever_connect.background import NewestRead
from sharever_connect.components import apply_theme
from sharever_connect.friends_feed import CANT_BE, SEARCHING, crew_matches, grouped
from sharever_connect.social import Person
from sharever_connect.views import mods_community, mods_page, workshop_results as wr
from sharever_connect.views.common import FRIENDS, HELP, MODS, WORLDS
from sharever_connect.views.help import in_app
from tests import test_friends_clicks, test_mods_page, test_ui, test_workshop_search
from tests.test_friends import ALEX, BEA, WORLD, WORLD2

APP = QApplication.instance() or QApplication([])


class MatchingTests(unittest.TestCase):
    def test_accents_case_order_and_missing_spaces_never_count(self):
        for typed, name in (("arnyek", "Árnyék"), ("ÁRNYÉK", "arnyek"), ("island the", "The Island"),
                            ("theisland", "The Island"), ("scorched", "ScorchedEarth_P"), ("lodz", "Łódź"),
                            ("don't", "Don’t host"), ("auto engrams", "Auto-Engrams!"), ("s+", "Structures Plus (S+)")):
            with self.subTest(typed=typed, name=name):
                self.assertIsNotNone(matching.rank(typed, name))
        self.assertIsNone(matching.rank("raptor", "The Island"))
        self.assertIsNone(matching.rank("island raptor", "The Island"), "every word must be there")

    def test_the_name_beats_other_names_and_they_beat_the_text(self):
        things = [("Text", (), "tame a dino"), ("Other", ("DinoCountMultiplier",), ""), ("My dino", (), ""),
                  ("Dino count", (), ""), ("Dino", (), "")]
        found = matching.search(things, "dino", lambda thing: thing)
        self.assertEqual([thing[0] for thing in found], ["Dino", "Dino count", "My dino", "Other", "Text"])

    def test_ark_names_are_found_with_and_without_spaces(self):
        for typed in ("dino count", "dinocount", "DinoCountMultiplier", "count dino"):
            self.assertIsNotNone(matching.rank(typed, "How many creatures", ("DinoCountMultiplier",)), typed)

    def test_a_number_is_found_by_its_beginning_only(self):
        self.assertIsNone(matching.rank("3 pack", "Pack 5", ("731604991",)))
        self.assertIsNone(matching.rank("4991", "Pack 5", ("731604991",)))
        self.assertIsNotNone(matching.rank("7316", "Pack 5", ("731604991",)))

    def test_a_filter_with_nothing_typed_shows_everything(self):
        self.assertTrue(matching.matches("  ", "Anything"))
        self.assertIsNone(matching.rank(" ", "Anything"))


class Held:
    """read_later whose answers come back when the test says so."""

    def __init__(self):
        self.out = []

    def __call__(self, _owner, key, work, done):
        self.out.append((key, work, done))

    def answer(self, index):
        _key, work, done = self.out[index]
        done(work())


class NewestReadTests(unittest.TestCase):
    def setUp(self):
        self.held, self.got = Held(), []
        self.reads = NewestRead(None, "search")

    def ask(self, name, **more):
        self.reads.ask(lambda: name, self.got.append, self.held, **more)

    def test_a_late_old_answer_never_replaces_a_newer_one(self):
        self.ask("old")
        self.ask("new")
        self.assertEqual(len(self.held.out), 2, "the new one didn't wait for the old one")
        self.assertNotEqual(self.held.out[0][0], self.held.out[1][0], "read_later runs one read per key")
        self.held.answer(1)
        self.held.answer(0)
        self.assertEqual(self.got, ["new"])

    def test_a_dropped_read_is_never_shown(self):
        self.ask("gone")
        self.reads.drop()
        self.held.answer(0)
        self.assertEqual(self.got, [])

    def test_at_most_three_run_and_only_the_newest_waits(self):
        ended = []
        for name in "abcde":
            self.ask(name, ended=lambda n=name: ended.append(n))
        self.assertEqual(len(self.held.out), NewestRead.MOST)
        self.held.answer(0)
        self.assertEqual(len(self.held.out), NewestRead.MOST + 1)
        self.held.answer(3)
        self.assertEqual((self.got, ended), (["e"], ["a", "e"]), "d was never sent")

    def test_a_read_that_fails_comes_back_too(self):
        self.reads.ask(lambda: 1 / 0, self.got.append, self.held)
        self.held.answer(0)
        self.assertEqual((self.got, self.reads.out), ([], 0))


class SearcherLineTests(unittest.TestCase):
    def test_the_newest_waiting_search_goes_first(self):
        now, asked, gate = [100.0], [], threading.Event()
        lock = threading.Lock()

        def sleep(seconds):
            gate.wait(5)
            with lock:
                now[0] += seconds

        def fetch(url):
            asked.append(url)
            return test_workshop_search.GOOD

        searcher = ws.Searcher(fetch, clock=lambda: now[0], sleep=sleep)
        searcher.last = now[0]   # Steam was asked just now: everything waits
        threads = []
        for text in ("older words", "newer words"):
            thread = threading.Thread(target=lambda t=text: searcher.search(t), daemon=True)
            thread.start()
            threads.append(thread)
            end = time.monotonic() + 5
            while len(searcher.line) < len(threads) and time.monotonic() < end:
                time.sleep(0.002)
        gate.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(len(asked), 2)
        self.assertIn("newer", asked[0])
        self.assertIn("older", asked[1])
        self.assertEqual(searcher.line, [])


class SlowWorkshop(ws.WorkshopProvider):
    def __init__(self):
        self.asked = []

    def search(self, text):
        self.asked.append(text)
        items = () if text == "nothing" else (ws.WorkshopItem("731604991", f"Found {text}"),)
        return ws.SearchPage(text, items, len(items))

    def items(self, ids):
        return {mod_id: ws.WorkshopItem(mod_id, "Pasted mod") for mod_id in ids}

    def lookup(self, ids):
        return {}


class WorkshopBoxTests(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        self.held = Held()
        self.enterContext(mock.patch.object(wr, "read_later", self.held))
        self.workshop, pictures = SlowWorkshop(), mock.MagicMock()
        pictures.cached.return_value = None
        self.results = wr.WorkshopResults(lambda _id: False, self.workshop, pictures)
        self.addCleanup(self.results.deleteLater)

    def look(self, text):
        self.results.field.setText(text)
        self.results.start()

    def titles(self):
        return [card.item.title for card in self.results.cards]

    def test_a_new_search_clears_the_old_cards_and_a_late_answer_is_dropped(self):
        self.look("dino")
        self.held.answer(0)
        self.assertEqual(self.titles(), ["Found dino"])
        self.look("raptor")
        self.assertEqual(self.titles(), [], "nothing of the old search stays")
        self.look("rex")
        self.held.answer(2)
        self.held.answer(1)
        self.assertEqual(self.titles(), ["Found rex"])

    def test_emptying_the_field_drops_the_search_on_its_way(self):
        self.look("dino")
        self.results.field.setText("")
        self.held.answer(0)
        self.assertEqual(self.titles(), [])

    def test_a_pasted_link_finds_that_mod(self):
        self.look("https://steamcommunity.com/sharedfiles/filedetails/?id=731604991&searchtext=structures")
        self.held.answer(0)
        self.assertEqual(self.titles(), ["Pasted mod"])
        self.assertEqual(self.workshop.asked, [], "an id isn't searched as words")

    def test_nothing_found_says_what_to_do_next(self):
        self.look("nothing")
        self.held.answer(0)
        self.assertEqual(self.titles(), [])
        said = " ".join(words.text() for words in self.results.findChildren(QLabel) if not words.isHidden())
        self.assertIn(wr.no_results_words(False, self.results.pasted is not None, (), False), said)


class CommunityBoxTests(unittest.TestCase):
    def test_a_new_filter_never_shows_the_old_lists(self):
        held, asked = Held(), []

        def lists(_scope, q=None, **_more):
            asked.append(q)
            return mods_page.ListPage((SimpleNamespace(id=q or "all", name=q or "all"),), None)

        self.enterContext(mock.patch.object(mods_community, "read_later", held))
        ctx = SimpleNamespace(social=SimpleNamespace(features=SimpleNamespace(has=lambda _name: True)))
        model = mods_community.CommunityModel(ctx, SimpleNamespace(lists=lists))
        model.load_mine = lambda: None
        model.load()
        held.answer(0)
        self.assertEqual([item.id for item in model.lists], ["all"])
        model.set_filter(query="dino")
        self.assertIsNone(model.lists, "the old lists are gone at once")
        model.set_filter(query="raptor")
        held.answer(2)
        held.answer(1)
        self.assertEqual([item.id for item in model.lists], ["raptor"])
        self.assertFalse(model.loading)


class MyListsBoxTests(test_mods_page.Base):
    def many(self, count):
        for number in range(count):
            self.api.save(name=f"Pack {number}", mods=[test_mods_page.S_PLUS])
        self.api.save(name="Árnyék", mods=[test_mods_page.PRIMAL])
        self.view.model.load("mine")
        self.view.show_tab("mine")

    def names(self):
        return [card.name.text() for card in self.cards("mine")]

    def test_a_handful_of_lists_has_no_search_field(self):
        self.many(4)
        self.assertTrue(self.view.list_filter.isHidden())

    def test_a_list_is_found_by_its_name_or_a_mod_in_it(self):
        self.many(6)
        field = self.view.list_filter
        self.assertFalse(field.isHidden())
        field.setText("arnyek")
        self.assertEqual(self.names(), ["Árnyék"])
        field.setText("3 pack")
        self.assertEqual(self.names(), ["Pack 3"])
        list_id = next(item.id for item in self.view.model.lists["mine"].lists if item.name == "Árnyék")
        self.view.model.known[list_id] = self.api.get(list_id)
        field.setText("primal fear")
        self.assertEqual(self.names(), ["Árnyék"])

    def test_nothing_found_says_so_and_one_press_shows_all(self):
        self.many(6)
        self.view.list_filter.setText("zzz")
        state = self.view.states["mine"]
        self.assertEqual((self.names(), state.isHidden()), ([], False))
        self.assertIn("zzz", state.title.text())
        state.buttons["Clear the search"].click()
        self.assertEqual((len(self.names()), state.isHidden()), (7, True))

    def test_every_page_of_your_lists_is_read(self):
        self.many(30)
        self.assertEqual(self.view.model.count("mine"), 31)
        self.view.list_filter.setText("pack 0")
        self.assertEqual(self.names()[0], "Pack 0", "the oldest one, from page 2")


class FriendsBoxTests(test_friends_clicks.FriendsClickTests):
    locals().update({n: None for n in dir(test_friends_clicks.FriendsClickTests) if n.startswith("test_")})

    def words(self, view):
        return [w.text() for w in view.findChildren(QLabel) if w.isVisibleTo(view)]

    def test_names_are_found_without_their_accents_and_by_username(self):
        person = Person(BEA, "Árnyék Bea", "shadow_b")
        for typed in ("arnyek", "bea arny", "@shadow", "SHADOW_B", ""):
            self.assertEqual(sum(map(len, grouped((person,), typed).values())), 1, typed)
        self.assertEqual(sum(map(len, grouped((person,), "zed").values())), 0)
        crew = SimpleNamespace(name="Friday crew", members=(person,))
        self.assertTrue(crew_matches(crew, "friday") and crew_matches(crew, "shadow"))
        self.assertFalse(crew_matches(crew, "monday"))

    def test_one_search_for_the_whole_page_and_it_never_says_that_it_is_empty(self):
        _window, view = self.page()
        view.filter.setText("friday")                       # only a crew
        self.settle()
        self.assertTrue(view.crews_part.isVisibleTo(view))
        self.assertFalse(view.no_match.isVisibleTo(view) or view.board.isVisibleTo(view)
                         or view.requests_panel.isVisibleTo(view))
        view.filter.setText("zzz")
        self.settle()
        words = self.words(view)
        self.assertIn("Nobody and no crew matches “zzz”.", words)
        for never in ("Friday crew", "Crews", "Start one with the friends you share worlds with."):
            self.assertNotIn(never, words)
        self.assertTrue(view.filter.isVisibleTo(view), "the way back stays, also with few friends")
        view.filter.clear()
        self.settle()
        words = self.words(view)
        self.assertNotIn("Nobody and no crew matches “zzz”.", words)
        self.assertIn("Friday crew", words)

    def dialog(self):
        from sharever_connect.views.friends import AddFriendDialog
        window, _view = self.page()
        dialog = AddFriendDialog(window, self.feed_of(window), lambda *_a: None)
        self.addCleanup(dialog.deleteLater)
        return dialog

    @staticmethod
    def feed_of(window):
        return window.ctx.friends

    def test_add_a_friend_clears_old_names_as_soon_as_the_words_change(self):
        dialog = self.dialog()
        dialog.field.setText("carl")
        dialog.search()
        self.settle()
        self.assertEqual(len(dialog.rows), 1)
        dialog.field.setText("carla")
        self.assertEqual((dialog.rows, dialog.hint.text()), ({}, SEARCHING))
        dialog.field.setText("carl jones")
        dialog.search()
        self.assertEqual(dialog.note.text(), CANT_BE)
        self.assertNotEqual(dialog.hint.text(), SEARCHING)

    def test_a_slow_old_friend_search_never_holds_up_or_replaces_the_new_one(self):
        dialog = self.dialog()
        slow, plain_parity = threading.Event(), self.fake.parity

        def parity(path, body=None):
            if path == "social/search" and body["query"] == "carl":
                slow.wait(5)
                return {"players": [{"userId": BEA, "displayName": "Old", "handle": "carl"}]}
            return plain_parity(path, body)

        self.fake.parity = parity
        self.fake.answers["social/search"] = {"players": [{"userId": ALEX, "displayName": "New", "handle": "dora"}]}
        dialog.field.setText("carl")
        dialog.search()
        dialog.field.setText("Dóra")
        dialog.search()
        self.assertTrue(self.wait(lambda: list(dialog.rows) == [ALEX]), "it came while the old one still waits")
        slow.set()
        self.settle()
        self.assertEqual(list(dialog.rows), [ALEX])
        self.assertIn(("parity", "social/search", {"query": "dora"}), self.fake.calls)


class HelpBoxTests(unittest.TestCase):
    def test_the_apps_own_places_come_best_first(self):
        self.assertEqual(in_app("Check for updates")[0][0], "Check for updates")
        self.assertEqual(in_app("updates check")[0][0], "Check for updates")
        self.assertEqual(in_app("how do i CHECK for üpdates")[0][0], "Check for updates")
        self.assertEqual(in_app("up"), [])

    def test_a_new_help_search_never_waits_for_a_slow_old_one(self):
        from sharever_connect.assistant import AssistantClient
        from sharever_connect.views.help_api import EngineHelpBackend
        slow = threading.Event()

        class Site(AssistantClient):
            def __init__(self):   # no key, no address: nothing can be sent
                self.asked = []

            def search(self, query):
                self.asked.append(query)
                if query.startswith("slow"):
                    slow.wait(5)
                return 0, None

        site = Site()
        backend = EngineHelpBackend(SimpleNamespace(assistant=site, closed=False))
        self.addCleanup(slow.set)
        for query in ("slow one", "slow two", "quick"):
            backend.search(query)
        end = time.monotonic() + 3
        while time.monotonic() < end and backend.search_state == "busy":
            APP.processEvents()
            time.sleep(0.004)
        self.assertEqual((backend.query, backend.search_state), ("quick", "failed"), "two slow ones are still out")
        slow.set()
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            APP.processEvents()
        self.assertEqual(backend.query, "quick")


class TopBarTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window(self):
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import FakeSocialClient, session
        self.fake = FakeSocialClient()
        self.social = SocialModel(self.fake, session())
        self.addCleanup(self.social.close)
        window = self.make(test_ui.IDLE, social=self.social)
        window.guide.close_guide()
        window.resize(1360, 900)
        self.pump_events()
        return window

    def pump_events(self, turns=8):
        for _ in range(turns):
            self.app.processEvents()

    def hits(self, window, typed, kind):
        from sharever_connect.overlays import find
        return [hit for hit in find(window, typed) if hit[3] == kind]

    def two_worlds(self, window):
        web = window.views[WORLDS].web
        web.worlds = [{"worldId": WORLD, "name": "Twin", "mapId": "TheIsland", "role": "owner", "status": "stopped"},
                      {"worldId": WORLD2, "name": "Twin", "mapId": "TheIsland", "role": "member",
                       "crewName": "Friday crew", "status": "stopped"}]
        web.changed.emit()
        self.pump_events()
        return web

    def test_of_two_worlds_with_one_name_the_chosen_one_opens(self):
        window = self.window()
        self.two_worlds(window)
        hits = self.hits(window, "twin", "World")
        self.assertEqual(len(hits), 2)
        self.assertEqual(len({hit[2] for hit in hits}), 2, "their lines tell them apart")
        self.assertIn("Friday crew", hits[1][2])
        view = window.views[WORLDS]
        view.show_group("yours")   # the crew's world isn't in the list now
        with mock.patch.object(view, "select") as select:
            hits[1][4]()
        select.assert_called_once_with(("web", WORLD2))

    def test_a_world_kept_here_and_on_the_site_is_one_result(self):
        window = self.window()
        web = window.views[WORLDS].web
        key = WORLD.replace("-", "")
        self.hosting.worlds = (test_ui.World(key, "TheIsland", "Twin", "x", True),)
        web.worlds = [{"worldId": WORLD, "name": "Twin", "mapId": "TheIsland", "role": "owner", "status": "stopped"}]
        self.assertEqual(len(self.hits(window, "twin", "World")), 1)

    def test_worlds_are_found_by_map_and_the_name_comes_first(self):
        window = self.window()
        self.assertEqual([hit[1] for hit in self.hits(window, "scorched", "World")], ["Scorched Duo"])
        self.assertEqual([hit[1] for hit in self.hits(window, "theisland", "World")], ["Island Crew"])

    def test_open_results_follow_worlds_that_load(self):
        window = self.window()
        window.search_field.setText("twin")
        drop = window.search_panel
        self.assertNotIn("Twin", [row.title_text for row in drop.results])
        self.two_worlds(window)
        end = time.monotonic() + 3
        while time.monotonic() < end and "Twin" not in [row.title_text for row in drop.results]:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual([row.title_text for row in drop.results].count("Twin"), 2)

    def test_friends_and_mods_known_here_are_found(self):
        window = self.window()
        self.social.refresh(force=True)
        end = time.monotonic() + 3
        while time.monotonic() < end and not window.ctx.friends.friends.friends:
            self.app.processEvents()
            time.sleep(0.005)
        hit, = self.hits(window, "@alex", "Friend")
        self.assertEqual(hit[1], "Alex")
        hit[4]()
        self.pump_events()
        self.assertEqual(window.views[FRIENDS].tab, "friends")
        window.ctx.client_mods = SimpleNamespace(inventory=[("731604991", 5, "steam")], names={}, lists={},
                                                 details={"731604991": SimpleNamespace(title="Structures Plus (S+)")})
        hit, = self.hits(window, "plus structures", "Mod")
        self.assertEqual(hit[1:3], ("Structures Plus (S+)", "On this PC"))
        with mock.patch.object(type(window.views[MODS]), "open_mod") as opened:
            hit[4]()
        self.assertEqual(opened.call_args.args[-1].id, "731604991")

    def test_the_best_match_is_first_and_help_is_always_offered(self):
        from sharever_connect.overlays import find
        window = self.window()
        found = find(window, "scorched duo")
        self.assertEqual(found[0][1:2] + found[0][3:4], ("Scorched Duo", "World"))
        self.assertEqual(found[-1][1], "Search Help for “scorched duo”")
        window.search_field.setText("zzzz")
        said = [w.full for w in window.search_panel.list.findChildren(QLabel) if w.objectName() == "searchNone"]
        self.assertEqual(said, ["Nothing found for “zzzz”"])
        with mock.patch.object(window, "open_help") as opened:
            find(window, "zzzz")[0][4]()
        opened.assert_called_once()

    def test_what_only_a_longer_text_has_is_left_out_once_a_name_has_the_words(self):
        window = self.window()
        self.two_worlds(window)
        found = [hit[1] for kind in ("Page", "Setting", "ArkSetting") for hit in self.hits(window, "world", kind)]
        self.assertIn("Worlds", found)
        for beside in ("Crosshair", "Hit markers", "Notifications"):
            self.assertNotIn(beside, found, "“world” is only in what is said about it")
        self.assertTrue(self.hits(window, "crosshair", "ArkSetting"), "its own name still finds it")
        self.assertEqual(self.hits(window, "tame", "ArkSetting")[0][1], "Taming speed", "the likeliest one first")

    def test_a_group_that_shows_only_some_says_how_many_there_are(self):
        window = self.window()
        window.views[WORLDS].web.worlds = [
            {"worldId": f"00000000-0000-0000-0000-{n:012d}", "name": f"Twin {n}", "mapId": "TheIsland",
             "role": "owner", "status": "stopped"} for n in range(100, 109)]
        window.search_field.setText("twin")
        self.pump_events()
        panel = window.search_panel

        def more():
            return [w for w in panel.list.findChildren(QPushButton) if w.objectName() == "searchMore" and w.isVisible()]
        self.assertEqual([w.text() for w in more()], ["Show all 9"])
        self.assertLessEqual(panel.geometry().bottom(), panel.parentWidget().height())
        more()[0].click()   # that group alone, whole
        self.pump_events()
        self.assertEqual([r.title_text for r in panel.results], [f"Twin {n}" for n in range(100, 109)])
        self.assertLessEqual(panel.geometry().bottom(), panel.parentWidget().height())
        back, = more()
        self.assertEqual(back.text(), "Back to all results")
        back.click()
        self.pump_events()
        self.assertEqual([w.text() for w in more()], ["Show all 9"])
        more()[0].click()
        window.search_panel.typed.setText("twin 10")   # other words: every group again
        self.pump_events()
        self.assertIsNone(panel.only)


if __name__ == "__main__":
    unittest.main()
