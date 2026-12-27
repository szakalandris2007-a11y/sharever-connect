"""0.5.8: the Mods tile of a world's Overview after a mod was added or taken off.

The world's own count is new at once, this PC's look at the list comes a moment later. The tile said "0 of 3 mods ready"
in between, for a world that had 4."""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from sharever_connect.views.parts import Dial, tile
from sharever_connect.views.world_overview import ModsTile

APP = QApplication.instance() or QApplication([])


class Panel(QObject):
    """Stands in for the world's list of mods (views.mods.ModsPanel)."""

    summary_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.found = None

    def mods(self):
        return self.found

    def look(self, **states):
        self.found = SimpleNamespace(states=tuple(SimpleNamespace(id=number.strip("m"), state=state)
                                                  for number, state in states.items()))
        self.summary_changed.emit("")


class ModsTileTests(unittest.TestCase):
    def setUp(self):
        self.page = QWidget()
        self.addCleanup(self.page.deleteLater)
        self.panel = Panel()
        self.tile = tile("Mods", None, "", "", None, "See this world’s mods", mark=Dial("puzzle"))

    def follow(self, count):
        column = QVBoxLayout(self.page)
        column.addWidget(self.tile)

        def fold(_world_id, _name):
            made = QWidget()
            made.panel = self.panel
            return made

        self.mods = ModsTile(SimpleNamespace(mods_fold=fold), column, "w", "World", self.tile, count)

    def words(self):
        return self.tile.value.text()

    def test_it_counts_the_ready_ones(self):
        self.follow(3)
        self.assertEqual((self.words(), self.tile.glyph.share), ("3 mods", None))
        self.panel.look(m1="ready", m2="missing", m3="ready")
        self.assertEqual((self.words(), self.tile.glyph.share), ("2 of 3 mods ready", 2 / 3))
        self.panel.look(m1="ready", m2="ready", m3="ready")
        self.assertEqual((self.words(), self.tile.glyph.share), ("3 mods ready", 1))

    def test_a_mod_more_or_less_shows_at_once_without_the_old_lists_count(self):
        self.follow(3)
        old = {"m1": "missing", "m2": "missing", "m3": "missing"}
        self.panel.look(**old)
        self.assertEqual(self.words(), "0 of 3 mods ready")
        self.mods.tell(4)
        self.assertEqual((self.words(), self.tile.glyph.share), ("4 mods", None))
        self.panel.look(**{**old, "m1": "ready"})   # still the old list, a download of it moved on
        self.assertEqual(self.words(), "4 mods")
        self.mods.tell(4)   # the page filled itself again
        self.assertEqual(self.words(), "4 mods")
        self.panel.look(**old, m4="ready")
        self.assertEqual(self.words(), "1 of 4 mods ready")
        self.mods.tell(3)
        self.assertEqual(self.words(), "3 mods")
        self.panel.look(**old)
        self.assertEqual(self.words(), "0 of 3 mods ready")

    def test_this_pc_looked_at_the_new_list_first(self):
        self.follow(3)
        self.panel.look(m1="ready", m2="ready", m3="ready", m4="missing")
        self.assertEqual(self.words(), "3 of 4 mods ready")
        self.mods.tell(4)
        self.assertEqual(self.words(), "3 of 4 mods ready")

    def test_a_page_opened_before_this_pc_looked_again(self):
        self.panel.look(m1="ready", m2="ready", m3="ready")
        self.follow(4)
        self.assertEqual(self.words(), "4 mods")


if __name__ == "__main__":
    unittest.main()
