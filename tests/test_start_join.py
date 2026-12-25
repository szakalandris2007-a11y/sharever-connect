"""Start and join (0.5.6): one press starts a world and joins it when it's ready; Home's card for a returning player."""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QPushButton

from sharever_connect.social import Presence
from sharever_connect.views import start_join
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from sharever_connect.views.start_join import StartAndJoin, words_for
from tests import test_ui

KEY = "a" * 32


class Worlds(QObject):
    def __init__(self):
        super().__init__()
        self.starting = None
        self.ended = False
        self.listed = {}
        self.web = NS(by_id=lambda: self.listed)
        self.evidence = NS(world="", join_target=None)
        self.word = "Starting"
        self.ctx = NS(hosting=NS(busy=False, joining=False), window=None,
                      view=NS(running=False, evidence=self.evidence, status=lambda: (self.word, "", None)))

    def ended_here(self, _key):
        return self.ended

    def starting_key(self):
        return self.starting


class WishTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.worlds, self.clock = Worlds(), 0.0
        self.wish = StartAndJoin(self.worlds, now=lambda: self.clock)
        self.joined = []
        own = patch("sharever_connect.views.mods.join_own", lambda _ctx: self.joined.append("own"))
        friend = patch("sharever_connect.views.network.join_friend", lambda _ctx, _w: self.joined.append("friend"))
        for item in (own, friend):
            item.start()
            self.addCleanup(item.stop)

    def run_here(self, ready=True, world=KEY):
        self.worlds.ctx.view.running = True
        self.worlds.evidence.world = world
        self.worlds.evidence.join_target = object() if ready else None

    def test_it_joins_once_when_the_world_is_ready(self):
        self.wish.arm(KEY)
        self.worlds.starting = KEY
        self.wish.check()
        self.assertTrue(self.wish.waits(KEY))
        self.worlds.starting = None
        self.run_here(ready=False)
        self.wish.check()
        self.assertEqual(self.joined, [], "loading: not yet")
        self.run_here()
        self.worlds.ctx.hosting.busy = True
        self.wish.check()
        self.assertEqual(self.joined, [])
        self.worlds.ctx.hosting.busy = False
        self.wish.check()
        self.wish.check()
        self.assertEqual(self.joined, ["own"], "once")
        self.assertFalse(self.wish.timer.isActive())

    def test_a_failed_cancelled_or_endless_start_never_opens_ark_later(self):
        for spoil in (lambda: setattr(self.worlds, "ended", True), lambda: self.wish.drop("cancelled"),
                      lambda: setattr(self, "clock", start_join.LONGEST_S + 1),
                      lambda: setattr(self, "clock", start_join.QUIET_S + 1)):
            self.clock, self.worlds.ended = 0.0, False
            self.worlds.ctx.view.running = False
            self.wish.arm(KEY)
            spoil()
            self.wish.check()
            self.assertFalse(self.wish.waits(KEY))
            self.run_here()
            self.wish.check()
        self.assertEqual(self.joined, [])

    def test_a_world_that_needs_attention_and_another_world_are_not_joined(self):
        self.wish.arm(KEY)
        self.run_here(world="b" * 32)
        self.wish.check()
        self.assertEqual(self.joined, [])
        self.run_here()
        self.worlds.word = "Needs attention"
        self.wish.check()
        self.assertEqual((self.joined, self.wish.key), ([], ""))

    def test_a_world_started_on_another_pc_is_joined_there(self):
        self.wish.arm(KEY)
        self.worlds.listed = {KEY: {"worldId": KEY, "status": "running", "hostIsThisDevice": False}}
        with patch("sharever_connect.views.web_worlds.joinable", return_value=None):
            self.wish.check()
        self.assertEqual(self.joined, [], "its PC isn't reachable yet")
        with patch("sharever_connect.views.web_worlds.joinable", return_value=object()):
            self.wish.check()
        self.assertEqual(self.joined, ["friend"])

    def test_the_words(self):
        plays, hosts = NS(preparation=NS(client_found=lambda: True)), NS(preparation=NS(client_found=lambda: False))
        self.assertEqual([words_for(plays, w) for w in ("Start", "Join", "Starting…")],
                         ["Start and join", "Join", "Starting…"])
        self.assertEqual(words_for(hosts, "Start"), "Start", "no ARK here: this PC only hosts")


class PressTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def ready(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.ui.set(hosted=True, tour_done=True, ready_done=True, last_world="Island Crew")
        window.show()
        self.addCleanup(window.hide)
        window.open_view(WORLDS)
        window.open_view(HOME)
        window.views[HOME].refresh()
        for _ in range(4):
            self.app.processEvents()
        return window, window.views[HOME], window.views[WORLDS]

    def test_home_continues_the_last_world(self):
        window, home, worlds = self.ready()
        card = home.again.card
        self.assertTrue(card.isVisible())
        self.assertTrue(home.welcome.isVisible() and home.tour.isVisible(), "the owner, 25 Dec")
        self.assertTrue(home.continue_title.isVisible())
        self.assertLess(home.welcome.height() + card.height(), 400, "a small line, not a second hero")
        self.assertEqual((card.title.text(), card.go.text()), ("Island Crew", "Start and join"))
        card.go.click()
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertTrue(worlds.start_join.waits("island"))
        worlds.start_join.drop()

    def test_start_without_joining_is_in_the_menu(self):
        _window, _home, worlds = self.ready()
        worlds.select(("local", "island"))
        page = worlds.ctx.window.views[HOSTING]
        page.open_more()
        entry = next(a for a in page.more_menu.actions() if a.text() == "Start without joining")
        entry.trigger()
        self.assertFalse(worlds.start_join.waits("island"))

    def test_a_first_timer_keeps_the_welcome_and_the_tour(self):
        window = self.make(test_ui.IDLE)
        home = window.views[HOME]
        home.refresh()
        self.assertTrue(home.welcome.isVisibleTo(home) and home.tour.isVisibleTo(home))
        self.assertFalse(home.again.isVisibleTo(home))

    def test_friends_who_play_are_on_home_with_join(self):
        window, home, _worlds = self.ready()
        playing = NS(user_id="u1", name="Anna", label="Anna", handle="anna",
                     presence=Presence(online=True, world_id="x", world_name="Night Raiders", running=True,
                                       can_join=True))
        idle = NS(user_id="u2", name="Ben", label="Ben", handle="ben", presence=Presence(online=True))
        window.ctx.friends = NS(friends=NS(friends=(playing, idle)))
        home.refresh()
        self.assertFalse(home.again.playing.isHidden())
        names = [b.accessibleName() for b in home.again.playing.findChildren(QPushButton)]
        self.assertEqual(names, ["Join Anna"], "only who plays")
        toasts = []
        window.ctx.toast = lambda *args: toasts.append(args)
        home.again.join(playing)
        self.assertEqual(toasts[0][0], "That world isn’t ready to join yet")


if __name__ == "__main__":
    unittest.main()
