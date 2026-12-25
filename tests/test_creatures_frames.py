"""The Creatures sheet with as many creatures as a world with 21 mods has (about 500 species, 3,400 kinds): nothing
holds the UI thread for more than 8 ms while something on it moves (the frame watchdog, as in test_frame_watchdog),
and every press answers within 50 ms."""

import gc
import os
import time
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect import creature_rules, creatures, frame_clock
from sharever_connect.components import apply_theme
from sharever_connect.creature_count import Kind, Living
from sharever_connect.creatures import Creature
from sharever_connect.frame_watchdog import FrameWatchdog
from sharever_connect.views.world_creatures import Found
from tests import test_world_creatures as made
from tests.test_frame_watchdog import run_motion

SPECIES, KINDS, PRESS_MS = 500, 7, 50


def crowd():
    """SPECIES species of KINDS kinds each, half of them from a mod, all but those of other maps alive."""
    found = []
    for number in range(SPECIES):
        plain = Creature(f"Beast{number}_Character_BP_C", f"Beast{number}", f"Beast{number}", zones=True, picked=True)
        found.append(plain)
        for kind in range(1, KINDS):
            mod = made.PF if kind % 2 else ""
            found.append(Creature(f"Kind{kind}_Beast{number}_Character_BP_C", f"Kind{kind} Beast{number}",
                                  f"Kind{kind}Beast{number}", mod, parent=plain.cls,
                                  lives=creatures.OTHER_MAPS if kind == KINDS - 1 else creatures.LIVES))
    living = Living({item.cls: Kind(place % 40 + 1) for place, item in enumerate(found)
                     if item.lives == creatures.LIVES})
    return Found(tuple(found), living, {made.PF: "Primal Fear"}, "", tuple(creatures.species(found, living)))


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] == "offscreen", "offscreen Qt only")
class CreaturesFrames(unittest.TestCase):
    sheet, new_sheet = made.CreaturesSheetTests.sheet, made.CreaturesSheetTests.new_sheet

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        apply_theme(self.app)

    def test_nothing_stalls_with_every_creature_of_a_big_world(self):
        # as after "Turn all off" for one mod: every press writes and reads this many lines again
        text = creature_rules.write(made.HEADER, {(creature_rules.OFF, f"Kind1_Beast{number}_Character_BP_C"): True
                                                  for number in range(SPECIES)})
        sheet = self.sheet(editable={**made.EDITABLE, "gameIniOverrides": text}, found=crowd())
        self.app.processEvents()
        self.assertEqual(len(sheet.list.rows), SPECIES)
        gc.collect()
        gc.freeze()
        self.addCleanup(gc.unfreeze)
        clock = frame_clock.clock()
        dog = FrameWatchdog(self.app, lambda: bool(clock.running), sample=True, frame_objects=[clock.timer])
        self.addCleanup(dog.close)
        first = sheet.list.rows[0].key
        kind = sheet.by_key[first].kinds[2].key
        plain = next(each.key for each in sheet.by_key[first].kinds if each.tags)
        bar = sheet.list_area.verticalScrollBar()

        def scrolls():
            bar.setValue(bar.value() + 900)

        slow = {}
        for name, press, during in (
                ("switch a species", lambda: sheet.switch_species(first, 1), (scrolls, scrolls)),
                ("open a species", lambda: sheet.open_one(first), ()),
                ("show more kinds", sheet.show_more, ()),
                ("switch a kind", lambda: sheet.switch_kind(kind, 0), ()),
                ("open a kind", lambda: sheet.open_one_kind(kind), ()),
                ("open the plain kind", lambda: sheet.show_page(first, plain), ()),
                ("make it more common", lambda: sheet.kind_common.slider.setValue(4), ()),
                ("back to the list", lambda: sheet.show_page(None), (scrolls, scrolls))):
            def timed(press=press, name=name):
                began = time.perf_counter()
                press()
                slow[name] = 1000 * (time.perf_counter() - began)
            run_motion(dog, timed, during=during)
        self.assertEqual(dog.stalls, [], "\n".join(repr(stall) for stall in dog.stalls))
        for name, press in (("all", lambda: sheet.pick("all")), ("search", lambda: sheet.search.setText("kind3")),
                            ("its rows", sheet.show_rows), ("turn all off", lambda: sheet.switch_shown(False)),
                            ("discard", sheet.discard_changes)):
            began = time.perf_counter()
            press()
            self.app.processEvents()
            slow[name] = 1000 * (time.perf_counter() - began)
        if os.environ.get("CREATURE_TIMES"):
            print({name: round(took, 1) for name, took in slow.items()})
        self.assertEqual({name: took for name, took in slow.items() if took > PRESS_MS}, {})


if __name__ == "__main__":
    unittest.main()
