"""Expanding and collapsing sections: the shared Reveal motion and the places that use it."""

import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from sharever_connect.components import CLOSE_MS, OPEN_MS, UNLIMITED, Collapsible, Reveal, reveal
from sharever_connect.components import reduces_motion as REAL_REDUCES_MOTION

SETTLE_MS = max(OPEN_MS, CLOSE_MS) + 150


class RevealTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        motion = patch("sharever_connect.components.reduces_motion", return_value=False)
        motion.start()
        self.addCleanup(motion.stop)
        self.window = QWidget()
        self.window.resize(480, 600)
        layout = QVBoxLayout(self.window)
        self.content = QWidget()
        self.lines = QVBoxLayout(self.content)
        for index in range(4):
            self.lines.addWidget(QLabel(f"Line {index}"))
        self.section = Collapsible("Technical details", self.content)
        layout.addWidget(self.section)
        layout.addStretch()
        self.window.show()
        self.addCleanup(self.window.close)
        QTest.qWait(10)

    def open_state(self):
        body = self.section.body
        return (not body.isHidden(), body.maximumHeight(), body.graphicsEffect(), self.section.motion.running)

    def test_opens_then_closes_with_the_shared_timing(self):
        motion = self.section.motion
        self.assertTrue(self.content.isHidden())
        self.section.header.click()
        self.assertTrue(motion.running)
        self.assertEqual(motion.animation.duration(), OPEN_MS)
        self.assertFalse(self.content.isHidden())  # shown at once, growing from nothing
        self.assertIsNotNone(self.content.graphicsEffect())  # fading in
        QTest.qWait(SETTLE_MS)
        self.assertEqual(self.open_state(), (True, UNLIMITED, None, False))
        self.assertEqual(self.section._angle, 90)  # the chevron points down
        self.section.header.click()
        self.assertEqual(motion.animation.duration(), CLOSE_MS)
        self.assertFalse(self.content.isHidden())  # still folding away
        QTest.qWait(SETTLE_MS)
        self.assertTrue(self.content.isHidden())  # hidden only once the close has finished
        self.assertEqual(self.section._angle, 0)
        self.assertIsNone(self.content.graphicsEffect())

    def test_height_and_chevron_move_together(self):
        self.section.header.click()
        QTest.qWait(OPEN_MS // 2)
        value = self.section.motion.value
        self.assertTrue(0 < value < 1)
        self.assertLess(self.content.maximumHeight(), self.content.sizeHint().height())
        self.assertEqual(self.section._angle, round(90 * value))
        QTest.qWait(SETTLE_MS)

    def test_rapid_toggles_turn_the_running_animation_around(self):
        motion = self.section.motion
        animation = motion.animation
        self.section.header.click()
        QTest.qWait(OPEN_MS // 3)
        halfway = motion.value
        self.section.header.click()  # change of mind before it finished opening
        self.assertIs(motion.animation, animation)  # the same animation, not a second one
        self.assertTrue(motion.running)
        self.assertAlmostEqual(animation.startValue(), halfway, places=2)
        self.assertEqual(animation.endValue(), 0.0)
        self.assertLess(animation.duration(), CLOSE_MS)  # only the way back
        QTest.qWait(SETTLE_MS)
        self.assertTrue(self.content.isHidden())
        self.assertFalse(self.section.header.isChecked())
        # open → close → open in quick succession ends open
        self.section.header.click()
        QTest.qWait(30)
        self.section.header.click()
        QTest.qWait(30)
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        self.assertEqual(self.open_state(), (True, UNLIMITED, None, False))

    def test_reduce_motion_switches_instantly(self):
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", False)
        with patch("sharever_connect.components.reduces_motion", return_value=True):
            self.section.header.click()
            self.assertEqual(self.open_state(), (True, UNLIMITED, None, False))
            self.assertEqual(self.section._angle, 90)
            self.section.header.click()
            self.assertTrue(self.content.isHidden())
            self.assertFalse(self.section.motion.running)

    def test_the_app_property_alone_means_reduced_motion(self):
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", False)
        with patch("sharever_connect.components.reduces_motion", REAL_REDUCES_MOTION):
            self.section.header.click()
            self.assertFalse(self.section.motion.running)
            self.assertEqual(self.open_state(), (True, UNLIMITED, None, False))

    def test_height_is_unrestricted_after_opening(self):
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        before = self.content.height()
        for index in range(6):
            self.lines.addWidget(QLabel(f"More {index}"))
        QTest.qWait(30)
        self.assertEqual(self.content.maximumHeight(), UNLIMITED)
        self.assertGreater(self.content.height(), before)

    def test_off_screen_changes_land_at_once(self):
        self.window.hide()
        self.section.header.click()
        self.assertFalse(self.section.motion.running)
        self.assertFalse(self.content.isHidden())

    def test_then_runs_after_the_open_finishes(self):
        box = QLabel("Ask")
        box.hide()
        self.window.layout().addWidget(box)
        done = []
        reveal(box, True, then=lambda: done.append(box.maximumHeight()))
        QTest.qWait(OPEN_MS // 2)
        self.assertEqual(done, [])
        QTest.qWait(SETTLE_MS)
        self.assertEqual(done, [UNLIMITED])

    def test_asking_for_the_current_state_changes_nothing(self):
        motion = Reveal.of(self.content)
        self.assertFalse(motion.set_open(False))
        self.section.header.click()
        self.assertFalse(motion.set_open(True, animate=False))  # already on its way: keep moving
        self.assertTrue(motion.running)
        QTest.qWait(SETTLE_MS)


if __name__ == "__main__":
    unittest.main()
