"""Every page at the window sizes in LAYOUT_SIZES (default: the minimum and the default window), at the scale
the process runs at (QT_SCALE_FACTOR): no text cut, nothing past its parent (tests/layout_fit.py).

CI runs this at 100, 125, 150 and 200 % and at 800x600 up to 3840x2160 (scripts/layout_check.py); a failing
page's picture goes to LAYOUT_SHOTS when that is set.
"""

import os
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from sharever_connect.views.common import (DIAGNOSTICS, FRIENDS, HELP, HOME, NEW_WORLD, SETTINGS, SUPPORT,
                                           WORLDS)
from tests.layout_fit import problems
from tests import test_ui   # the module, so its own tests are not collected again here

PAGES = (("Home", HOME), ("Worlds", WORLDS), ("New world", NEW_WORLD), ("Friends", FRIENDS), ("Help", HELP),
         ("Support", SUPPORT), ("Settings", SETTINGS), ("Diagnostics", DIAGNOSTICS))
LONG_NAME = "The Very Long Island Of Everybody Who Plays Together On Friday Nights"


def sizes():
    text = os.environ.get("LAYOUT_SIZES", "800x600,1360x900")
    return [tuple(int(n) for n in part.split("x")) for part in text.split(",") if part.strip()]


class LayoutFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_page_cuts_text_or_spills(self):
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.guide.close_guide()
        shots = os.environ.get("LAYOUT_SHOTS")
        scale = os.environ.get("QT_SCALE_FACTOR", "1")
        failures = []
        for width, height in sizes():
            window.resize(width, height)
            for name, key in PAGES:
                if key == NEW_WORLD:
                    window.views[NEW_WORLD].start()
                    window.views[NEW_WORLD].name_field.setText(LONG_NAME)
                window.open_view(key)
                for _ in range(6):
                    self.app.processEvents()
                view = window.views[key]
                for state, found in self.states(name, view):
                    if found:
                        label = f"{name}{state} at {width}x{height} @{scale}"
                        failures.append(f"{label}: {found[:6]}")
                        if shots:
                            Path(shots).mkdir(parents=True, exist_ok=True)
                            window.grab().save(str(Path(shots) / (label.replace(" ", "_").replace("@", "") + ".png")))
        self.assertEqual(failures, [], "\n".join(failures))

    def settle(self, ms=0):
        from PySide6.QtCore import QEventLoop, QTimer
        for _ in range(6):
            self.app.processEvents()
        if ms:
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()

    def states(self, name, view):
        """(state, problems) for each state of a page worth checking: New world's three steps, its settings
        editor open, and its last step; every other page as it opens."""
        if name != "New world":
            yield "", problems(view)
            return
        view.show_step(0)
        self.settle()
        yield " step 1", problems(view)
        view.show_step(1)
        self.settle()
        yield " step 2", problems(view)
        view.adjust.set_expanded(True, animate=False)
        self.settle(150)
        yield " step 2 with every setting", problems(view)
        view.editor.search.setText("multiplier")
        view.editor.show_list()
        self.settle(150)
        yield " step 2 searching", problems(view)
        view.adjust.set_expanded(False, animate=False)
        view.mods_card.set_expanded(True, animate=False)
        view.mod_picker.lookup = lambda ids: {"731604991": "Structures Plus (S+) with a long Workshop name that wraps"}
        view.mod_picker.field.setText("731604991 889745138 1404697612")
        view.mod_picker.add_pasted()
        self.settle(150)
        yield " step 2 with mods", problems(view)
        view.mod_picker.set_mods(())
        view.mods_card.set_expanded(False, animate=False)
        view.show_step(2)
        self.settle()
        yield " step 3", problems(view)
        view.show_step(0)


if __name__ == "__main__":
    unittest.main()
