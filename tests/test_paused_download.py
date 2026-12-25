"""0.5.3: pressing Start ended another world's server mod download without a word. Now Connect asks first, and the
download pauses (0.5.4: tests/test_paused_mods.py). And a world that is gone (deleted, or left) is never asked about again."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.client_mods import ModInfo
from sharever_connect.client_mods_qt import SERVER, ClientModsModel
from sharever_connect.preparation_io import PrepareCancelled
from sharever_connect.views import start_guard, web_worlds
from tests.test_client_mods import OTHER, S_PLUS, SPYGLASS, WORLD, FakeEngine, FakeSocial, QtCase


class Engine(FakeEngine):
    """The first install stands still until it is told to stop, as a long download does."""

    slow = True

    def install(self, number, cancel, report, progress=None):
        if self.slow:
            if not cancel.wait(10):
                raise AssertionError("never told to stop")
            raise PrepareCancelled("stopped")
        return super().install(number, cancel, report, progress)


class Case(QtCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tools = Path(self.temp.name) / "tools"
        self.root = Path(self.temp.name) / "hosting"
        self.root.mkdir()

    def make(self, server=None):
        mods = [{"id": S_PLUS, "enabled": True}, {"id": SPYGLASS, "enabled": True}]
        self.server = server or Engine()
        self.social = FakeSocial({WORLD: {"mods": mods}, OTHER: {"mods": mods[:1]}})
        model = ClientModsModel(self.social, self.tools,
                                find_game=lambda: Path("C:/Games/ARK"), engine=lambda tools, root: FakeEngine(),
                                details=lambda numbers: {number: ModInfo(number, "Mod " + number, 100, "1")
                                                         for number in (S_PLUS, SPYGLASS)},
                                server_root=lambda: self.root, server_engine=lambda root: self.server)
        self.addCleanup(model.close)
        model.track([(WORLD, "Ragnarok"), (OTHER, "The Island")], hosted={WORLD, OTHER})
        self.settle(lambda: model.server(WORLD) is not None and model.server(OTHER) is not None)
        return model

class Model(Case):
    def test_only_another_worlds_server_download_is_in_the_way(self):
        model = self.make()
        self.assertEqual(model.stops_for_start(WORLD), ())
        model.download(WORLD, SERVER)
        model.download(OTHER, SERVER)
        self.assertEqual(model.stops_for_start(), ("Ragnarok", "The Island"))
        self.assertEqual(model.stops_for_start(WORLD.replace("-", "").upper()), ("The Island",),
                         "a world's own start gets its mods itself")
        model.cancel()
        self.assertEqual(model.stops_for_start(), ())
        self.settle(lambda: model.job is None)

    def test_a_yes_holds_for_the_whole_start(self):
        model = self.make()
        model.download(WORLD, SERVER)
        ctx, asked = SimpleNamespace(client_mods=model), []
        ask = lambda *words, **more: asked.append(words) or True   # noqa: E731
        self.assertTrue(start_guard.allow_start(ctx, None, OTHER, "The Island", ask))
        self.assertTrue(start_guard.allow_start(ctx, None, OTHER, "The Island", ask), "the older save was asked about")
        self.assertEqual(len(asked), 1)
        model.cancel()
        self.settle(lambda: model.job is None)
        model.download(WORLD, SERVER)
        self.assertEqual(model.stops_for_start(OTHER), ("Ragnarok",), "another download is another question")
        model.cancel()
        self.settle(lambda: model.job is None)


class Gone(Case):
    def asked(self):
        return [body["worldId"] for path, body, *_ in self.social.calls if path == "worlds/get"]

    def test_a_world_that_left_the_list_is_never_asked_about_again(self):
        model = self.make()
        model.drop_worlds([OTHER, "a world it never knew"])
        self.assertNotIn(OTHER, model.lists)
        self.assertIsNone(model.server(OTHER))
        before = len(self.asked())
        model.catch_up(older_than=-1)
        self.assertEqual(self.asked()[before:], [WORLD])

    def test_not_found_ends_the_questions_too(self):
        model = self.make()
        model._listed(OTHER, None, "gone", code="not_found")
        before = len(self.asked())
        for _ in range(3):   # the window comes to the front, again and again
            model.catch_up(older_than=-1)
        self.assertNotIn(OTHER, self.asked()[before:])

    def test_no_answer_is_not_gone(self):
        model = self.make()
        model._listed(OTHER, None, "offline", code="offline")
        self.assertIn(OTHER, model.lists)

    def test_the_world_list_says_which_ones_are_gone(self):
        host, dropped = QWidget(), []
        self.addCleanup(host.deleteLater)
        lists = [[WORLD, OTHER], None, [WORLD]]

        def call(path, body, callback, action=""):
            if path != "worlds/list":
                return False
            now = lists.pop(0)
            callback(None, "offline", "offline") if now is None else callback(
                {"worlds": [{"worldId": world, "name": "A world", "status": "stopped"} for world in now]}, None, None)
            return True

        ctx = SimpleNamespace(social=SimpleNamespace(available=True, parity=True, call=call, session=None), crew=None,
                              hosting=None, preparation=None, toast=lambda *args: None,
                              client_mods=SimpleNamespace(drop_worlds=lambda ids: dropped.append(ids)))
        web = web_worlds.WebWorlds(ctx, host)
        web.load()
        web.load()
        self.assertEqual(dropped, [], "an answer that never came says nothing about a world")
        web.load()
        self.assertEqual(dropped, [[OTHER]])


class Ask(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def ctx(self, others):
        return SimpleNamespace(client_mods=SimpleNamespace(stops_for_start=lambda world_id=None: others))

    def test_only_another_worlds_download_asks(self):
        asked = []
        ask = lambda parent, title, text, go, cancel: asked.append((title, text, go, cancel)) or False   # noqa: E731
        for ctx in (SimpleNamespace(), SimpleNamespace(client_mods=None), self.ctx(())):
            self.assertTrue(start_guard.allow_start(ctx, None, WORLD, "The Island", ask))
        self.assertEqual(asked, [])
        self.assertFalse(start_guard.allow_start(self.ctx(("Ragnarok",)), None, WORLD, "The Island", ask))
        title, text, go, cancel = asked[0]
        self.assertEqual((title, go, cancel), ("A mod download is running", "Start anyway", "Wait"))
        self.assertIn("The server mods for Ragnarok are downloading. Starting The Island pauses that.", text)
        self.assertTrue(start_guard.allow_start(self.ctx(("Ragnarok", "Rexland", "Fjord")), None, WORLD, "The Island",
                                                lambda *words, **more: asked.append(words[1:]) or True))
        self.assertIn("Ragnarok and 2 more", asked[1][1])

    def start_web(self, answer, start=None, **world):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        sent, asked = [], []
        crew = SimpleNamespace(available=True, can_pull=True, starting=None, copy_for=lambda world_id: None,
                               remember=lambda *args, **kwargs: None,
                               start_here=lambda *args, **kwargs: sent.append(args[0]) or True)
        ctx = SimpleNamespace(
            social=SimpleNamespace(available=True, parity=True,
                                   call=lambda path, body, callback, action="": callback({"snapshots": [], "worlds": []},
                                                                                         None, None) or True,
                                   session=SimpleNamespace(host_opt_out=None, appear_offline=None)),
            crew=crew, hosting=SimpleNamespace(busy=False, active=lambda: False, evidence=None),
            preparation=SimpleNamespace(busy=False, ready=True), toast=lambda *args: None, open_view=lambda page: None,
            client_mods=SimpleNamespace(stops_for_start=lambda world_id=None: asked.append(world_id) or ("Ragnarok",)))
        web = web_worlds.WebWorlds(ctx, host)
        with patch.object(start_guard, "confirm", lambda *words, **more: answer), \
                patch("sharever_connect.ark_hosting.memory_precheck", lambda **_: None), \
                patch("sharever_connect.map_access.check_map", lambda *args: (None, "")):
            web.start({"worldId": WORLD, "name": "The Island", "status": "stopped", "crewName": "Crew",
                       "role": "owner", **world}, **(start or {}))
            for _ in range(5):
                self.app.processEvents()
        return web, sent, asked

    def test_a_web_worlds_start_asks_before_anything_is_sent(self):
        web, sent, asked = self.start_web(False, hostDeviceId=None)
        self.assertEqual((asked, sent, web.starting), ([WORLD], [], set()))
        web, sent, asked = self.start_web(True, hostDeviceId=None)
        self.assertEqual((asked, sent), ([WORLD], [WORLD]))
        web, sent, asked = self.start_web(False, start={"continue_from_last": True}, hostDeviceId=None)
        self.assertEqual((asked, sent), ([WORLD], []), "Use the save on this PC, and Clear and start here")

    def test_a_start_nobody_may_be_there_for_asks_nothing(self):
        web, sent, asked = self.start_web(False, start={"by_itself": True}, hostDeviceId=None)
        self.assertEqual((asked, sent), ([], [WORLD]))

    def test_every_start_button_goes_through_the_question(self):
        """The places that start a world here: a new one must ask too."""
        views = Path(start_guard.__file__).parent
        for name, before in (("worlds.py", "ctx.hosting.start(world.key"), ("worlds.py", "crew.start_here(copy.world_id"),
                             ("worlds.py", 'request_world(web_world_id(world), "start"'),
                             ("guide.py", "ctx.hosting.start(key_"),
                             ("damaged_save.py", "suspect.seq, start=True"), ("web_worlds.py", "crew.start_here(world_id")):
            text = (views / name).read_text(encoding="utf-8")
            at = text.index(before)
            self.assertIn("allow_start(", text[max(0, at - 14000 if name == "web_worlds.py" else at - 3200):at],
                          f"{name}: {before}")


if __name__ == "__main__":
    unittest.main()
