"""Help's guides made for this PC (21 Dec, the owner: "personalize the guides so they really help"): each card says
what's left from Connect's own state, done guides go last, and a click walks the steps that are left over the
real controls, each step checking itself off."""
import unittest
from types import SimpleNamespace

from sharever_connect.views import guides as g
from sharever_connect.views.common import FRIENDS, HELP, HOME, WORLDS
from tests import test_ui


def ctx(found=True, ready=False, busy=False, worlds=(), running=False, friends=0):
    prep = SimpleNamespace(client_found=lambda: found, ready=ready, busy=busy)
    hosting = SimpleNamespace(worlds=[SimpleNamespace(title=t) for t in worlds],
                              evidence=SimpleNamespace(process_running=running))
    social = SimpleNamespace(friends=SimpleNamespace(friends=[object()] * friends))
    return SimpleNamespace(preparation=prep, hosting=hosting, social=social)


def ui(hosted=False, invited=False):
    return SimpleNamespace(hosted=hosted, invited=invited)


class GuideStateTests(unittest.TestCase):
    def test_fresh_pc(self):
        found = {x.key: x for x in g.guides(ctx(found=False), ui())}
        self.assertEqual([x.key for x in g.guides(ctx(found=False), ui())], ["setup", "world", "invite"])
        self.assertEqual(found["setup"].caption, "ARK wasn’t found on this PC yet.")
        self.assertEqual(found["setup"].tag, "Guide · 3 steps")
        self.assertEqual(found["world"].caption, "Pick a map and press Start.")
        self.assertEqual(found["invite"].caption, "Add a friend by their username, then invite them.")
        self.assertFalse(any(x.done for x in found.values()))

    def test_partly_done_names_this_pcs_things(self):
        found = {x.key: x for x in g.guides(ctx(worlds=("The Island crew",), friends=2), ui())}
        self.assertEqual(found["setup"].caption, "Server files: about 36 GB to download.")
        self.assertEqual(found["setup"].tag, "Guide · 2 of 3 steps left")
        self.assertEqual(found["world"].caption, "Start The Island crew when you’re ready.")
        # build18: a world on this PC only takes no invites, so the card no longer says to invite to it.
        self.assertEqual(found["invite"].caption, "The Island crew lives only on this PC. Make a world friends can "
                                                  "join.")
        self.assertEqual([s.title for s in found["world"].walk][-2:], ["Click your world", "Press Start"])
        self.assertIn("Click The Island crew", found["world"].walk[-2].text)
        self.assertEqual(found["world"].tag, "Guide · 2 of 4 steps left")

    def test_done_guides_say_so_and_go_last(self):
        order = g.guides(ctx(ready=True, worlds=("Ragnarok",)), ui(hosted=True))
        self.assertEqual([x.key for x in order], ["invite", "setup", "world"])
        self.assertEqual(order[1].tag, g.DONE_TAG)
        self.assertEqual(order[1].caption, "This PC can host ARK worlds.")
        self.assertEqual(order[2].caption, "Ragnarok has run on this PC.")
        self.assertTrue(all(x.done for x in g.guides(ctx(ready=True, worlds=("R",), friends=1),
                                                     ui(hosted=True, invited=True))))

    def test_steps_each_and_icons(self):
        # build18: Start your first world ends with "Click your world" and "Press Start" (four steps); Invite
        # your friends has as many as the way this PC's worlds take invites (tests/test_guides_build18.py).
        counts = {x.key: x.steps for x in g.guides(ctx(), ui())}
        self.assertEqual(counts, {"setup": 3, "world": 4, "invite": 3})
        for guide in g.guides(ctx(), ui()):
            self.assertEqual(len(guide.walk), guide.steps)
        emblems = {x.key: x.emblem for x in g.guides(ctx(), ui())}
        self.assertEqual(emblems, {"setup": "icon:rocket", "world": "icon:play", "invite": "icon:userplus"})


class GuideWalkTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window(self):
        window = self.make(test_ui.IDLE)
        window.resize(1360, 900)
        for _ in range(4):
            self.app.processEvents()
        window.tour.close_tour()
        window.open_view(HELP)
        self.app.processEvents()
        return window

    def test_cards_show_this_pcs_state(self):
        window = self.window()
        help_view = window.views[HELP]
        tags = [card.tag.text() for card in help_view.guide_cards]
        self.assertTrue(all(t.startswith("Guide · ") or t == g.DONE_TAG for t in tags), tags)
        self.assertNotIn("2 min", " ".join(tags))
        for card in help_view.guide_cards:
            self.assertIsNotNone(card.guide)
            self.assertEqual(card.title.full, card.guide.title)

    def test_each_walk_lights_real_controls_and_keeps_the_tours_place(self):
        window = self.window()
        window.ui.set(tour_step=4)
        tour = window.tour
        for guide in g.guides(window.ctx, window.ui):
            tour.open_walk(guide.title, guide.walk, g.find)
            self.assertTrue(tour.isVisible())
            for index, step in enumerate(guide.walk):
                tour.go_to(index)
                self.app.processEvents()
                if step.page is not None:   # None: the page the step before opened (a world's page)
                    self.assertEqual(window.stack.currentIndex(), step.page, step.title)
                widget = g.find(window, step.key)
                self.assertIsNotNone(widget, step.title)
                self.assertTrue(widget.isVisible(), step.title)
                tour.glide.stop()
                tour._moved(tour.goal())
                self.assertFalse(tour.light.isEmpty(), step.title)
                self.assertRegex(tour.count.text(), rf"^{index + 1} OF {len(guide.walk)}( · DONE ✓)?$")   # done steps say so
            tour.close_tour()
            self.assertIsNone(tour.walk)
        self.assertEqual(window.ui.tour_step, 4, "a guide keeps the tour's own place")
        self.assertEqual(len(tour.steps), len(__import__("sharever_connect.views.tour", fromlist=["STEPS"]).STEPS))

    def test_a_done_step_checks_itself_off(self):
        window = self.window()
        tour = window.tour
        state = {"done": False}
        from sharever_connect.views.tour import WalkStep
        walk = (WalkStep("guide-friends", FRIENDS, "One", "First.", done=lambda: state["done"]),
                WalkStep("guide-worlds", WORLDS, "Two", "Second."))
        tour.open_walk("Test", walk, g.find)
        self.assertEqual(tour.index, 0)
        tour._check_walk()
        self.assertEqual(tour.index, 0)
        state["done"] = True
        tour._check_walk()
        self.assertEqual(tour.index, 1)
        tour.close_tour()
        tour.open_walk("Test", walk, g.find)
        self.assertEqual(tour.index, 1, "starts at the first step not done yet")
        tour.close_tour()


    # 21 Dec, the owner: "it closes by itself at the last step; Set up this PC lights for a second and is gone."
    def wait(self, seconds):
        import time
        from PySide6.QtTest import QTest
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            QTest.qWait(20)

    def test_a_guide_already_done_opens_at_its_first_step_and_stays(self):
        window = self.window()
        tour = window.tour
        from sharever_connect.views.tour import WalkStep
        walk = (WalkStep("guide-friends", FRIENDS, "One", "First.", done=lambda: True),
                WalkStep("guide-worlds", WORLDS, "Two", "Second.", done=lambda: True),
                WalkStep("guide-friends", FRIENDS, "Three", "Third.", done=lambda: True))
        tour.open_walk("Test", walk, g.find)
        self.assertEqual(tour.index, 0, "a done guide shows again from the start")
        self.wait(1.5)
        self.assertTrue(tour.isVisible(), "never closes by itself")
        self.assertEqual(tour.index, 0, "done steps don't skip by themselves")
        self.assertFalse(tour.light.isEmpty(), "the light stays")
        tour.close_tour()

    def test_the_last_step_waits_for_done_and_close_is_always_there(self):
        window = self.window()
        tour = window.tour
        state = {"done": False}
        from sharever_connect.views.tour import WalkStep
        walk = (WalkStep("guide-friends", FRIENDS, "One", "First."),
                WalkStep("guide-worlds", WORLDS, "Two", "Second.", done=lambda: state["done"]))
        tour.open_walk("Test", walk, g.find)
        self.assertTrue(tour.close_button.isVisibleTo(tour))
        tour.go_next()
        self.assertEqual(tour.index, 1)
        state["done"] = True   # the player did the last step
        self.wait(1.5)
        self.assertTrue(tour.isVisible(), "the last step stays until Done")
        self.assertIn("✓", tour.count.text(), "it says it's done")
        self.assertEqual(tour.next.text(), "Done")
        self.assertTrue(tour.close_button.isVisibleTo(tour))
        self.assertEqual(tour.skip.text(), "Close")
        tour.next.click()
        self.assertFalse(tour.isVisible())

    def test_a_step_done_while_shown_moves_on_and_page_changes_never_close_it(self):
        window = self.window()
        tour = window.tour
        state = {"done": False}
        from sharever_connect.views.tour import WalkStep
        walk = (WalkStep("guide-friends", FRIENDS, "One", "First.", done=lambda: state["done"]),
                WalkStep("guide-worlds", WORLDS, "Two", "Second."),
                WalkStep("guide-friends", FRIENDS, "Three", "Third."))
        tour.open_walk("Test", walk, g.find)
        state["done"] = True
        self.wait(1.0)
        self.assertEqual(tour.index, 1)
        window.open_view(HELP)
        window.activateWindow()
        self.wait(1.0)
        self.assertTrue(tour.isVisible())
        self.assertEqual(tour.index, 1)
        tour.close_tour()

    def test_every_real_guide_opens_and_stays_whatever_this_pc_has_done(self):
        window = self.window()
        tour = window.tour
        for guide in g.guides(window.ctx, window.ui):
            tour.open_walk(guide.title, guide.walk, g.find)
            self.wait(1.2)
            self.assertTrue(tour.isVisible(), guide.title)
            tour.close_tour()


if __name__ == "__main__":
    unittest.main()
