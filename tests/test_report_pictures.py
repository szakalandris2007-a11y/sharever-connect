"""A picture for a report always fits: one too big for the server is made smaller, not refused."""

import os
import unittest

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from sharever_connect import reports
from sharever_connect.views import reports_view


def noisy(width, height):
    """A picture PNG can't make small, as a game's screenshot is."""
    return QImage(os.urandom(width * height * 4), width, height, QImage.Format.Format_RGB32).copy()


class PictureSizeTests(unittest.TestCase):
    """0.5.5 refused a picture over 4 MB with "PNG or JPEG, each under 4 MB": a 4K window or a game's screenshot."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_big_picture_is_made_to_fit(self):
        image = noisy(2560, 1440)
        data = reports_view.png_bytes(image)
        self.assertTrue(reports.image_ok(data))
        shown = QImage.fromData(data)
        self.assertAlmostEqual(shown.width() / shown.height(), 16 / 9, places=1)
        self.assertGreater(shown.width(), 1000)

    def test_a_small_one_stays_as_it_is(self):
        image = noisy(200, 100)
        data = reports_view.png_bytes(image)
        self.assertEqual(data[:8], reports.PNG)
        self.assertEqual(QImage.fromData(data).size(), image.size())


if __name__ == "__main__":
    unittest.main()
