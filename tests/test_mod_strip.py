"""The world card's mods as pictures (views/mod_strip.py) and its few words (mods_ready.short_words)."""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from sharever_connect.client_mods import DOWNLOAD, INSTALL, REPAIR
from sharever_connect.mod_sync import GET, READY, READY_CARD, RESTART, RESTARTS, STEAM_CARD, TODO, Readiness, Step
from sharever_connect.steam_get import CollectionPlace, Place
from sharever_connect.views import join_gate, mod_strip
from sharever_connect.views.mods_ready import (CANCEL, DOWNLOADS, OPEN_ARK, REPAIR as FIX, SINGLY, STEAM, STEAM_ALL,
                                               ReadyLine)

ABSENT = "absent"


class Model(QObject):
    changed = Signal()
    through_steam = True


def world(*whys, kind=STEAM_CARD, **more):
    """A Readiness of one mod for each of ``whys``: None is ready, ABSENT not in Steam, else client_mods' reason."""
    steps = tuple(Step(str(700000000 + i), f"Mod number {i}", 1, READY if why is None else why if why == RESTART else GET,
                       why=why if why in (DOWNLOAD, INSTALL, REPAIR) else "") for i, why in enumerate(whys))
    steam = frozenset(step.id for step, why in zip(steps, whys) if why != ABSENT)
    todo = tuple(step for step in steps if step.action in TODO)
    return Readiness(kind, steps=steps, todo=todo, steam_ids=steam, in_steam=sum(step.id in steam for step in todo),
                     broken=tuple(step.id for step in todo if step.why == REPAIR), total=len(steps), running=True, **more)


class StripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def line(self, ready, ark_open=False):
        model = Model()
        model.sync = NS(readiness=lambda *_: ready)
        model.steam = NS(follow=lambda: self.done.append("follow"), key=None)
        self.done = []
        pictures = NS(cached=lambda *_: None, learn=lambda _: None, want_ids=lambda *_: False)
        line = ReadyLine(NS(client_mods=model, mod_pictures=pictures, hosting=NS(ark_client_open=ark_open)), "w", "Island")
        self.addCleanup(line.deleteLater)
        return line

    def look(self, ready, **more):
        line = self.line(ready, **more)
        shown = {key for key, control in line.buttons.items() if not control.isHidden()}
        return line.pill.text.text(), "" if line.words.isHidden() else line.words.text(), shown, not line.strip.isHidden()

    def test_each_state_in_a_few_words_and_with_the_one_button_that_helps(self):
        cases = [
            (world(None, None, kind=READY_CARD), {}, ("Ready to join", "", set(), False)),
            (world(ABSENT, None), {}, ("1 mod to get", "", {STEAM}, True)),
            (world(ABSENT, ABSENT, DOWNLOAD, collection=True), {}, ("2 mods to get", "", {STEAM_ALL}, True)),
            (world(ABSENT, ABSENT, place=CollectionPlace(0, 2, "")), {},
             ("0 of 2 in Steam", "Press Subscribe to all in Steam.", {SINGLY, CANCEL}, True)),
            (world(REPAIR, DOWNLOAD), {}, ("1 mod to repair", "", {FIX}, True)),
            (world(DOWNLOAD, INSTALL), {}, ("Steam is downloading", "", {DOWNLOADS}, True)),
            (world(INSTALL, INSTALL), {}, ("ARK installs 2 mods", "ARK does it in its main menu.", {OPEN_ARK}, True)),
            (world(INSTALL), {"ark_open": True}, ("ARK installs 1 mod", "Stay in ARK’s main menu.", set(), True)),
            (world(RESTART, None, kind=RESTARTS), {}, ("Host has to restart", "", set(), True)),
        ]
        for ready, more, expected in cases:
            with self.subTest(expected[0]):
                self.assertEqual(self.look(ready, **more), expected)
        self.assertEqual(self.look(world(ABSENT, place=Place(3, 9, "S+")))[0:2], ("3 of 9", "Press Subscribe in Steam."))

    def test_the_whole_sentence_is_still_there_for_a_hover_and_a_screen_reader(self):
        line = self.line(world(ABSENT))
        self.assertIn("Missing: Mod number 0", line.pill.toolTip())
        self.assertIn("Missing: Mod number 0", line.accessibleName())

    def test_what_needs_something_comes_first_and_nothing_is_dropped_without_a_word(self):
        line = self.line(world(*[None] * 10, INSTALL, ABSENT, REPAIR))
        strip = line.strip
        strip.setParent(None)
        self.addCleanup(strip.deleteLater)
        strip.show()
        self.assertEqual([mark.state for mark in strip.marks[:4]], ["broken", "absent", "installs", "ready"])
        for width in (40, 160, 300, 900):
            strip.resize(width, mod_strip.SIDE)
            self.app.processEvents()
            self.assertLessEqual(strip.tiles[-1].geometry().right() if strip.tiles else 0, width)
            rest = 13 - len(strip.tiles)
            self.assertEqual(strip.more.isHidden(), not rest)
            if rest:
                self.assertEqual(strip.more.text(), f"+{rest}")

    def test_the_signs_follow_the_mods_and_their_pictures_stay(self):
        ready = [world(ABSENT, None)]
        line = self.line(ready[0])
        tile = line.strip.tiles[0]
        line.model().sync.readiness = lambda *_: world(INSTALL, None)
        line.refresh()
        self.assertIs(line.strip.tiles[0], tile)
        self.assertEqual(tile.sign.state, "installs")

    def test_the_list_names_every_mod(self):
        line = self.line(world(ABSENT, None, DOWNLOAD))
        shown = []
        with patch.object(mod_strip.ModList, "exec", lambda box: shown.append(box) or 0):
            line.strip.click()
        self.assertEqual((shown[0].detail.text(), len(shown[0].tiles)), ("1 of 3 ready", 3))
        shown[0].deleteLater()

    def test_open_ark_opens_it_and_connect_keeps_looking(self):
        line, opened = self.line(world(INSTALL)), []
        with patch.object(join_gate, "_open", opened.append):
            line.buttons[OPEN_ARK].click()
        self.assertEqual((opened, self.done), ([join_gate.STEAM_LAUNCH], ["follow"]))
        self.assertEqual(line.model().ready_watch.world_id, "w")


if __name__ == "__main__":
    unittest.main()
