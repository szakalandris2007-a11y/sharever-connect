"""Motion tokens (redesign phase 1): every animation's duration comes from DESIGN_TOKENS.json, the values are
the ones the app already used, and motion_ms() gives 0 when motion is reduced."""
import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import components, launch
from sharever_connect.views import help as help_view

PACKAGE = Path(components.__file__).parent


class MotionTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_tokens_keep_the_durations_the_app_already_had(self):
        self.assertEqual(components.MOTION, {"quick": 150, "accordion": 220, "fade": 180, "step": 230,
                                             "celebrate": 380, "pulse": 1400, "sweep": 1600})
        self.assertEqual(components.TOKENS["motion"]["easing"], "OutCubic")
        # The Mossort redesign: sections open in 300 ms, on Mossort's soft curve; a close is the open played
        # backwards, the same 300 ms (the owner, build12: closing felt sudden).
        self.assertEqual((components.OPEN_MS, components.CLOSE_MS), (300, 300))
        self.assertEqual(launch.FADE_MS, 180)
        self.assertEqual(help_view.SCROLL_MS, 150)
        self.assertEqual(components.Activity.PERIOD_MS, 1600)

    def test_motion_ms_is_zero_when_motion_is_reduced(self):
        previous = self.app.property("reduceMotion")
        self.addCleanup(self.app.setProperty, "reduceMotion", previous)
        self.app.setProperty("reduceMotion", True)
        self.assertEqual(components.motion_ms("quick"), 0)
        self.app.setProperty("reduceMotion", False)
        if not components.reduces_motion():   # Windows itself may ask for less animation on this PC
            self.assertEqual(components.motion_ms("step"), 230)

    def test_no_animation_hard_codes_a_duration(self):
        found = []
        for path in PACKAGE.rglob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"setDuration\(\s*\d", line):
                    found.append(f"{path.name}:{number}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
