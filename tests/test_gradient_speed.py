"""The window's 4K backdrop renders in under 60 ms on the 240 Hz PC: a measure of the hardware, so it runs
with the frame tests (strict in the PC's release gate, informational on GitHub's shared runners)."""

import time
import unittest

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from sharever_connect.theme import dithered_gradient


class GradientSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_backdrop_renders_fast_once_per_size(self):
        started = time.perf_counter()
        stops = ((0, "#1A0A0C"), (0.55, "#09090B"), (1, "#09090B"))
        dithered_gradient(3840, 2160, QPointF(0, 0), QPointF(3840, 2160), stops)
        took = (time.perf_counter() - started) * 1000
        self.assertLess(took, 60, f"{took:.0f} ms at 3840 x 2160 (2560 at 150 %)")


if __name__ == "__main__":
    unittest.main()
