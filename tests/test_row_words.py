"""Worlds rows say what's going on (redesign phase 3/4): a Start or Join that is off always says why under the
name, and the world running here reads as a sentence ("Running on this PC · 3 players · saved 2 min ago")."""
import time
import unittest
from types import SimpleNamespace

from PySide6.QtWidgets import QAbstractButton, QLabel

from sharever_connect.ark_hosting import Phase
from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.state import HostingView
from tests import test_layout_048


class WhyTests(test_layout_048.Scenes):
    def test_every_dead_start_or_join_says_why_on_its_row(self):
        window, view = self.worlds_window()
        self.at(window, 1280, 820, WORLDS)
        view.signature = None
        view.refresh()
        self.pump()
        # build13 feedback: the card carries no button; the world's page shows its main button and, when it is
        # off, the reason in one line under it.
        dead = 0
        page = window.views[HOSTING]
        for key, row in list(view.rows_by_key().items()):
            action = getattr(row, "action", None)
            if action is None or action.isEnabled() or not action.text().endswith(("Start", "Start here", "Join")):
                continue
            dead += 1
            reason = action.property("why") or action.toolTip()
            view.select(key)
            window.page_enter.tween.finish()
            self.pump()
            self.assertFalse(page.main.isEnabled(), f"{action.accessibleName()} is off on its page too")
            self.assertTrue(page.why.isVisibleTo(page), f"{action.accessibleName()} says why on its page")
            self.assertEqual(page.why.text(), reason)
            window.open_view(WORLDS)
            window.page_enter.tween.finish()
            self.pump()
        self.assertGreaterEqual(dead, 3)   # starting elsewhere, stopping elsewhere, can't reach yet


class QuietRowsTests(test_layout_048.Scenes):
    """the owner's choice (redesign phase 3, option B): the rows' Start / Join are quiet, so Worlds shows one
    crimson button at most."""

    def test_at_most_one_crimson_button_on_worlds(self):
        window, view = self.worlds_window()
        window.guide.close_guide()
        for width, height in ((1280, 820), (1920, 1080)):
            self.at(window, width, height, WORLDS)
            view.signature = None
            view.refresh()
            self.pump()
            crimson = [b.text() for b in view.findChildren(QAbstractButton)
                       if b.isVisibleTo(view) and b.property("kind") == "primary"]
            # build13 feedback: New world is the one red button; the cards carry no Start or Join at all.
            self.assertEqual(crimson, ["New world"], f"{crimson} at {width}px")
            starts = [b for b in view.findChildren(QAbstractButton)
                      if b.isVisibleTo(view) and b.text() in ("Start", "Start here", "Join")]
            self.assertEqual(starts, [])


class SentenceTests(unittest.TestCase):
    def view(self, phase, players=None, saved_at=None, running=True):
        evidence = SimpleNamespace(phase=phase, players=players, saved_at=saved_at, process_running=running)
        view = HostingView.__new__(HostingView)
        view.jobs = SimpleNamespace(evidence=evidence, busy=False)
        view.preparation = SimpleNamespace(busy=False)
        return view

    def test_the_running_world_reads_as_a_sentence(self):
        now = time.time()
        hosting = self.view(Phase.PLAYING, players=3, saved_at=now - 120)
        self.assertEqual(hosting.sentence(now), "Running on this PC · 3 players · saved 2 min ago")
        self.assertEqual(self.view(Phase.READY, players=1).sentence(now), "Running on this PC · 1 player")
        self.assertEqual(self.view(Phase.READY, players=0).sentence(now), "Running on this PC · nobody playing")
        self.assertEqual(self.view(Phase.STARTING).sentence(now), "Starting on this PC")
        self.assertEqual(self.view(Phase.STOPPED, running=False).sentence(now), "")
