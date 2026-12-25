"""Nothing on a page moves by itself (0.5.6: "the app jumps a little on nearly every click").

While a world runs, saves, loses its answer for a moment or gets a player, everything that is on screen before and after
stays at its place in every frame between, and the page keeps its scroll place. A page or a tab opens in one frame."""

import os
import time
import unittest
from dataclasses import replace

from sharever_connect.ark_hosting import Phase
from sharever_connect.ark_worlds import World
from sharever_connect.views import common as V
from tests import test_ui
from tests.steady import Watch, far, spin
from tests.test_social import WORLD_KEY
from tests.test_unsaved import UnsavedCase

PLAY = replace(test_ui.LIVE, world=WORLD_KEY, map="Ragnarok",
               network=test_ui.network(test_ui.hosted(test_ui.ANNA, test_ui.BEN)))
SIZES = ((1360, 900), (900, 640))
TABS = ("overview", "people", "saves", "settings", "mods")


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class NoJump(UnsavedCase):
    locals().update({n: None for n in dir(UnsavedCase) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        hosting = self.window.ctx.hosting
        hosting.worlds = (World(WORLD_KEY, "Ragnarok", "Ragnarok Primal Fear", "x", True, studio=True),
                          *(world for world in hosting.worlds if world.key != WORLD_KEY))

    def say(self, evidence, busy=False):
        hosting = self.window.ctx.hosting
        hosting.evidence, hosting.busy = evidence, busy
        hosting.changed.emit()
        hosting.changed.emit()

    def happenings(self):
        saved = replace(PLAY, saved_at=time.time() - 5)
        slow = replace(test_ui.ANNA, ping_ms=140)
        yield "a player comes", lambda: self.say(replace(PLAY, players=4))
        yield "a save starts", lambda: self.say(replace(PLAY, phase=Phase.SAVING), True)
        yield "the save is there", lambda: self.say(saved)
        yield "a slower line", lambda: self.say(replace(saved, network=test_ui.network(test_ui.hosted(slow, test_ui.BEN))))
        yield "no answer for a moment", lambda: self.say(replace(saved, query_verified=False, players=None))
        yield "the answer is back", lambda: self.say(saved)
        yield "busy for a moment", lambda: self.say(saved, True)
        yield "nothing at all", lambda: self.say(saved)
        yield "friends are read", self.window.ctx.social.changed.emit
        yield "the worlds are read", self.window.views[V.WORLDS].web.load
        yield "F5", self.window.refresh_page

    def places(self):
        for name in ("HOME", "WORLDS", "FRIENDS", "NEW_WORLD", "MODS"):
            yield name, lambda name=name: self.window.open_view(getattr(V, name))
        for tab in ("overview", "people", "saves"):
            yield f"World, {tab}", lambda tab=tab: (self.show(self.key), self.page.show_tab(tab))
        for name in ("HELP", "SETTINGS"):
            yield name, lambda name=name: self.window.open_view(getattr(V, name))
        yield "Settings, More", lambda: (self.window.open_view(V.SETTINGS),
                                         self.window.views[V.SETTINGS].open_section("more"))

    def test_what_happens_by_itself_moves_nothing(self):
        for size in SIZES:
            self.window.resize(*size)
            for place, open_place in self.places():
                self.say(PLAY)
                open_place()
                spin(0.5)
                area = self.window.stack.currentWidget()
                bar = area.verticalScrollBar()
                bar.setValue(bar.maximum() // 2)
                spin(0.1)
                for what, act in self.happenings():
                    with self.subTest(size=size, place=place, what=what):
                        watch = Watch(self.window).during(act, 0.15)
                        self.assertEqual((watch.moved(), watch.flickered(), watch.came_and_went()), ([], [], []))
                        self.assertEqual(len(watch.scrolled), 1, f"the page's scroll place: {watch.scrolled}")

    def opened(self, act):
        """What was painted at another place than where it ended, from the first frame of the new page on."""
        window = self.window

        class Page(Watch):
            def places(self):
                self.page = window.stack.currentWidget()
                return super().places()
        watch = Page(window).during(act, 0.6)
        frames = watch.frames[1:] or watch.frames
        last = frames[-1]
        return [f"{key[2]!r}: {tuple(rect.getRect())} -> {tuple(last[key].getRect())}"
                for frame in frames[:-1] for key, rect in frame.items() if key in last and far(rect, last[key])]

    def test_a_page_opens_at_its_place(self):
        self.say(PLAY)
        for size in SIZES:
            self.window.resize(*size)
            spin(0.2)
            for name in ("HOME", "WORLDS", "FRIENDS", "MODS", "HELP", "SUPPORT", "SETTINGS",
                         "NEW_WORLD"):
                with self.subTest(size=size, page=name):
                    self.assertEqual(self.opened(lambda name=name: self.window.open_view(getattr(V, name))), [])
            with self.subTest(size=size, page="a world"):
                self.assertEqual(self.opened(lambda: self.show(self.key)), [])
            for tab in (*TABS, "overview"):
                with self.subTest(size=size, tab=tab):
                    self.assertEqual(self.opened(lambda tab=tab: self.page.show_tab(tab)), [])


if __name__ == "__main__":
    unittest.main()
