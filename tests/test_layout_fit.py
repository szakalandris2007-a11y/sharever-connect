"""Every page at the window sizes in LAYOUT_SIZES (default: the minimum and the default window, and the 23 Dec
click-through's 1024x700 and 1280x800), at the scale the process runs at (QT_SCALE_FACTOR): no text cut, nothing
past its parent, no page wider than the window (tests/layout_fit.py). Friends has a crew (the Friends tests'
fake) and each of its tabs is checked.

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
    text = os.environ.get("LAYOUT_SIZES", "800x600,1024x700,1280x800,1360x900")
    return [tuple(int(n) for n in part.split("x")) for part in text.split(",") if part.strip()]


class LayoutFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Connect's own theme and fonts, as the app has them: run alone, this module measured Qt's default font
        # (ScreenTests themes the app only in its own setUpClass) and failed, while after other modules it passed.
        from sharever_connect.components import apply_theme
        apply_theme(cls.app)

    def test_no_page_cuts_text_or_spills(self):
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        # Friends with friends, requests and a crew (the Join with a code card beside Start a crew)
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import FakeSocialClient, session
        social = SocialModel(FakeSocialClient(), session())
        self.addCleanup(social.close)
        window = screens.make(test_ui.IDLE, social=social)
        window.guide.close_guide()
        self.feed = window.friends_feed
        self.feed.stop()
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
                self.settle()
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
        from PySide6.QtCore import QEvent, QEventLoop, QTimer
        for _ in range(6):
            self.app.processEvents()
        # Layouts done to the end: Home opened at a new width takes a few passes to put its vote tiles two by two
        # (one pass per event loop turn). What never settles is still found.
        for _ in range(8):
            self.app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        if ms:
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()

    def states(self, name, view):
        """(state, problems) for each state of a page worth checking: New world from top to bottom, its
        settings and mods open; each Friends tab; every other page as it opens."""
        if name == "Friends":
            for _ in range(3):
                self.feed.tick()
                self.settle(50)
            for tab in list(view.panels):
                view.show_tab(tab)
                self.settle()
                yield f" {tab} tab", problems(view)
            view.show_tab("friends")
            return
        if name != "New world":
            yield "", problems(view)
            return
        view.show_part("name")
        self.settle()
        yield "", problems(view)
        view.maps.set_open(True, animate=False)
        self.settle()
        yield ", every map", problems(view)
        view.maps.set_open(False, animate=False)
        view.adjust.set_expanded(True, animate=False)
        self.settle(150)
        yield " with every setting", problems(view)
        for category in ("Taming", "Stats", "Server"):   # the longest names and Help lines
            view.editor.open_category(category)
            view.editor.rows[next(iter(view.editor.rows))].show_changed(True)   # the Changed tag and the reset
            self.settle(400)
            yield f" in {category}", problems(view)
        view.editor.show_view("changed")
        self.settle(400)
        yield ", Changed", problems(view)
        view.editor.search.setText("multiplier")
        view.editor.show_search()
        self.settle(150)
        yield " searching", problems(view)
        view.adjust.set_expanded(False, animate=False)
        view.mods_card.set_expanded(True, animate=False)
        view.mod_picker.lookup = lambda ids: {"731604991": "Structures Plus (S+) with a long Workshop name that wraps"}
        view.mod_picker.field.setText("731604991 889745138 1404697612")
        view.mod_picker.add_pasted()
        self.settle(150)
        yield " with mods", problems(view)
        view.mod_picker.set_mods(())
        view.mods_card.set_expanded(False, animate=False)
        view.show_part("who")
        self.settle()
        yield ", who can play", problems(view)
        view.show_part("name")


if __name__ == "__main__":
    unittest.main()
