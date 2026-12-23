"""Every expanding section moves smoothly, frame by frame (redesign phases 9 and 10).

the owner saw sections "jump once" while opening. Each test opens and closes the real Settings sections in the
real window, stops the animation and steps it 16 ms at a time (one 60 Hz frame), and checks every frame:
the card only grows (or only shrinks), no frame moves much more than its share, the last frame lands where
the animation was heading (no snap at the end), the page keeps its width (no scroll bar appearing halfway
and re-wrapping every line), and whatever sits below the section moves exactly with it.
"""
from sharever_connect import components
from sharever_connect.views.common import HOME, HOSTING, SETTINGS
from tests import test_layout_048, test_ui

FRAME_MS = 16


def next_widget(widget):
    """The first shown widget below ``widget`` in its parent's layout, or None."""
    layout = widget.parentWidget().layout()
    for index in range(layout.indexOf(widget) + 1, layout.count()):
        below = layout.itemAt(index).widget()
        if below is not None and not below.isHidden():
            return below
    return None


def taken(card, motion):
    """The room ``card`` takes in its column: its height and the gap after it while shown, the spacer that
    holds its place while only the gap is left."""
    if motion._spacer is not None:
        return motion._spacer.geometry().height()
    return 0 if card.isHidden() else card.height() + card.parentWidget().layout().spacing()


class Stepping:
    def frames(self, fold, below, trigger=None, motion=None, room=None):
        """Click the header (or run ``trigger``), then record (card height, body width, y of the widget below)
        per frame. ``room`` measures the height instead (a card's room in the page, its gap included)."""
        height = room or fold.height
        (trigger or fold.header.click)()
        motion = motion or fold.motion
        self.assertTrue(motion.running, "the section should animate")
        motion.animation.pause()
        self.app.processEvents()
        seen = [(height(), fold.parentWidget().width(), below.y() if below else None)]
        for _ in range(200):   # the run may be re-planned on the way (content changing size): follow it
            animation = motion.animation
            if animation.state() == animation.State.Stopped:
                break
            if animation.state() == animation.State.Running:
                animation.pause()
            animation.setCurrentTime(min(animation.currentTime() + FRAME_MS, animation.duration()))
            self.app.processEvents()
            seen.append((height(), fold.parentWidget().width(), below.y() if below else None))
        self.pump(3)
        seen.append((height(), fold.parentWidget().width(), below.y() if below else None))
        return seen

    def check(self, seen, opening, name):
        heights = [h for h, _, _ in seen]
        distance = abs(heights[-1] - heights[0])
        self.assertGreater(distance, 20, name)
        steps = [b - a for a, b in zip(heights, heights[1:])]
        for step in steps:   # only one way
            self.assertTrue(step >= 0 if opening else step <= 0, f"{name}: went back {heights}")
        # At its fastest (mid-way) the 200 ms soft curve covers ~21 % of the way in one 60 Hz frame.
        limit = distance * 0.25 + 2
        for step in steps:
            self.assertLessEqual(abs(step), limit, f"{name}: a frame jumped {step} px of {distance}: {heights}")
        # Speed changes gradually: a jump shows as one frame much faster than the frame before it.
        for before, after in zip(steps, steps[1:]):
            self.assertLessEqual(abs(after - before), distance * 0.1 + 3, f"{name}: a sudden jump {heights}")
        self.assertLessEqual(abs(steps[0]), distance * 0.08 + 2, f"{name}: the first frame leapt {heights}")
        self.assertLessEqual(abs(steps[-1]), limit / 2, f"{name}: it snapped at the end {heights}")
        widths = {w for _, w, _ in seen}
        self.assertEqual(len(widths), 1, f"{name}: the page changed width while it moved {widths}")
        ys = [y for _, _, y in seen]
        if ys[0] is not None:
            moved = [b - a for a, b in zip(ys, ys[1:])]
            self.assertEqual(moved, steps, f"{name}: what's below didn't move with the section")


class FrameTests(Stepping, test_layout_048.Scenes):
    # Settings has no folding sections since Mossort step 4 (three cards of plain rows); the folds that are
    # left (Hosting's Technical details) are stepped in HostingFrameTests.

    def test_home_cards_fold_in_and_out_instead_of_popping(self):
        """A card that comes or goes (here Home's one message bar, the welcome) slides the cards below it."""
        window, _ = self.worlds_window()
        window.guide.close_guide()
        self.at(window, 1360, 900, HOME)
        card = window.views[HOME].welcome
        if not card.isVisible():
            components.reveal(card, True, animate=False)
        motion = components.Reveal.of(card)
        motion.finish()   # it may still be sliding in with the list that just arrived
        self.pump()
        self.assertTrue(card.isVisible())
        below = next_widget(card)
        room = lambda: taken(card, motion)   # the card and its gap: the gap glides too
        self.check(self.frames(card, below, lambda: components.reveal(card, False), motion, room), False,
                   "The welcome")
        self.check(self.frames(card, below, lambda: components.reveal(card, True), motion, room), True,
                   "The welcome")


class HostingFrameTests(Stepping, test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def pump(self, times=4):
        for _ in range(times):
            self.app.processEvents()

    def test_hosting_cards_fold_in_and_out(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.open_view(HOSTING)
        self.pump(6)
        page = window.views[HOSTING]
        for card in (page.state_card, page.technical):
            self.assertTrue(card.isVisible(), card)
            motion = components.Reveal.of(card)
            motion.finish()
            self.pump()
            below = next_widget(card)
            name = card.objectName() or type(card).__name__
            room = lambda c=card, m=motion: taken(c, m)
            self.check(self.frames(card, below, lambda c=card: components.reveal(c, False), motion, room), False,
                       name)
            self.check(self.frames(card, below, lambda c=card: components.reveal(c, True), motion, room), True,
                       name)
