"""0.4.8: a calm launch. The splash paints itself dark, and the main window stays invisible (opacity 0)
until it has settled, then fades in once; a state probe that fails never keeps it hidden."""

import unittest

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMainWindow

from sharever_connect import launch
from sharever_connect.components import COLORS


class LaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def reveal(self, settled):
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        self.now = [100.0]
        splash = launch.Splash()
        reveal = launch.Reveal(window, splash, settled=settled, clock=lambda: self.now[0])
        reveal.start()
        return window, reveal

    def test_hidden_until_settled_then_fades_in(self):
        state = {"ready": False}
        window, reveal = self.reveal(lambda: state["ready"])
        self.assertTrue(window.isVisible())
        self.assertEqual(window.windowOpacity(), 0.0)
        self.now[0] += 0.2
        reveal.check()
        self.assertFalse(reveal.done)          # too soon: still laying out
        self.now[0] += 0.3
        reveal.check()
        self.assertFalse(reveal.done)          # its first state isn't there yet
        state["ready"] = True
        reveal.check()
        self.assertTrue(reveal.done)
        self.assertIsNone(reveal.splash)
        reveal.animation.setCurrentTime(launch.FADE_MS)
        self.assertEqual(window.windowOpacity(), 1.0)

    def test_never_waits_past_the_limit_or_on_a_broken_probe(self):
        window, reveal = self.reveal(lambda: False)
        self.now[0] += launch.SETTLE_MAX_MS / 1000
        reveal.check()
        self.assertTrue(reveal.done)

        def broken():
            raise RuntimeError("probe")
        window, reveal = self.reveal(broken)
        self.now[0] += 0.4
        reveal.check()
        self.assertTrue(reveal.done)

    def test_the_splash_has_no_white(self):
        splash = launch.Splash()
        self.addCleanup(splash.deleteLater)
        image = QImage(splash.size(), QImage.Format.Format_ARGB32)
        image.fill(QColor(COLORS["canvas"]))
        splash.render(image)
        middle = image.pixelColor(20, splash.height() - 20)
        self.assertEqual(middle.name(), QColor(COLORS["surface"]).name())
        self.assertLess(max(image.pixelColor(x, y).lightness() for x in (5, 180, 350) for y in (5, 190)), 80)


if __name__ == "__main__":
    unittest.main()
