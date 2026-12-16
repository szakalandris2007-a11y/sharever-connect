"""The window's backdrop and the heroes' dark-red shade are dithered: no stripes of one colour along the
gradient (a plain 8-bit gradient steps one level every ~90 px on a 2560 px card)."""

import time
import unittest

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from sharever_connect.theme import dithered_gradient


def runs(image, y):
    """Lengths of the runs of identical pixels along row ``y``."""
    found, current, previous = [], 0, None
    for x in range(image.width()):
        value = image.pixel(x, y)
        if value == previous:
            current += 1
        else:
            if current:
                found.append(current)
            current = 1
        previous = value
    found.append(current)
    return found


class GradientDitherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_hero_shade_has_no_stripes(self):
        image = dithered_gradient(1772, 60, QPointF(0, 0), QPointF(1772, 0), ((0, "#171415"), (1, "#2A0A0E")))
        for y in (10, 30, 50):
            found = sorted(runs(image, y))
            self.assertLessEqual(found[int(len(found) * 0.99)], 6, "runs of one colour stay short")
            self.assertLessEqual(found[-1], 24, "the longest run is noise, not a band (~93 px undithered)")

    def test_its_ends_keep_their_colours_on_average(self):
        image = dithered_gradient(400, 64, QPointF(0, 0), QPointF(400, 0), ((0, "#171415"), (1, "#171415")))
        reds = [image.pixelColor(x, y).red() for x in range(0, 400, 3) for y in range(0, 64, 3)]
        self.assertAlmostEqual(sum(reds) / len(reds), 0x17, delta=0.15)

    def test_the_backdrop_renders_fast_once_per_size(self):
        started = time.perf_counter()
        stops = ((0, "#1A0A0C"), (0.55, "#09090B"), (1, "#09090B"))
        image = dithered_gradient(3840, 2160, QPointF(0, 0), QPointF(3840, 2160), stops)
        took = (time.perf_counter() - started) * 1000
        self.assertLess(took, 60, f"{took:.0f} ms at 3840 x 2160 (2560 at 150 %)")
        found = sorted(runs(image, 400)[:200])   # the dark part, along the gradient
        self.assertLessEqual(found[int(len(found) * 0.99)], 6)


if __name__ == "__main__":
    unittest.main()
