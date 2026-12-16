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
        self.assertIsNone(self.content.graphicsEffect())  # height only: an opacity effect left ghosts
        QTest.qWait(SETTLE_MS)
        self.assertEqual(self.open_state(), (True, UNLIMITED, None, False))
        self.assertEqual(self.section._angle, 270)  # the chevron turned from down to up (Mossort's rows)
        self.section.header.click()
        self.assertEqual(motion.animation.duration(), CLOSE_MS)
        self.assertFalse(self.content.isHidden())  # still folding away
        QTest.qWait(SETTLE_MS)
        self.assertTrue(self.content.isHidden())  # hidden only once the close has finished
        self.assertEqual(self.section._angle, 90)   # pointing down again
        self.assertIsNone(self.content.graphicsEffect())

    def test_closing_leaves_no_ghost_behind(self):
        from PySide6.QtWidgets import QScrollArea
        # On a see-through page in a scroll area, as in the app: the page under the section repaints
        # every frame while it folds, and nothing is faded (an opacity effect left its last frame behind).
        self.section.setParent(None)
        page = QWidget()
        QVBoxLayout(page).addWidget(self.section)
        scroll = QScrollArea(self.window)
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.window.layout().insertWidget(0, scroll)
        QTest.qWait(10)
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        repaints = []
        with patch.object(scroll.viewport(), "update", side_effect=lambda *a: repaints.append(1)):
            self.section.header.click()
            QTest.qWait(CLOSE_MS // 2)
            self.assertIsNone(self.content.graphicsEffect())
            QTest.qWait(SETTLE_MS)
        self.assertTrue(self.content.isHidden())
        self.assertGreater(len(repaints), 1)

    def test_height_and_chevron_move_together(self):
        self.section.header.click()
        QTest.qWait(OPEN_MS // 2)
        value = self.section.motion.value
        self.assertTrue(0 < value < 1)
        self.assertLess(self.content.maximumHeight(), self.content.sizeHint().height())
        self.assertEqual(self.section._angle, round(90 + 180 * value))
        QTest.qWait(SETTLE_MS)

    def test_rapid_toggles_turn_the_running_animation_around(self):
        motion = self.section.motion
        self.section.header.click()
        QTest.qWait(OPEN_MS // 3)
        halfway = motion.value
        self.section.header.click()  # change of mind before it finished opening
        animation = motion.animation   # a fresh run from where it was, never a jump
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

    def test_a_second_toggle_never_flashes_the_section_open(self):
        # Reusing a finished animation emitted its old end value first: the section showed fully open
        # for a frame, then dropped to nothing and grew again.
        motion = self.section.motion
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        seen = []
        motion.progress.connect(seen.append)
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        self.assertEqual(seen, sorted(seen))           # only ever further open
        self.assertEqual(seen[-1], 1.0)
        seen.clear()
        self.section.header.click()
        QTest.qWait(SETTLE_MS)
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertEqual(seen[-1], 0.0)

    def test_sections_side_by_side_never_move_each_other(self):
        others = []
        for index in range(2):
            content = QWidget()
            QVBoxLayout(content).addWidget(QLabel(f"Other {index}"))
            other = Collapsible(f"Other {index}", content, expanded=index == 0)
            self.window.layout().insertWidget(1 + index, other)
            others.append(other)
        QTest.qWait(10)
        seen = {id(o): [] for o in others}
        for other in others:
            other.motion.progress.connect(seen[id(other)].append)
        for _ in range(3):
            self.section.header.click()
            QTest.qWait(SETTLE_MS)
        self.assertEqual([o.expanded for o in others], [True, False])
        self.assertEqual([o.body.isHidden() for o in others], [False, True])
        self.assertEqual(seen, {id(o): [] for o in others})

    def test_reduce_motion_switches_instantly(self):
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", False)
        with patch("sharever_connect.components.reduces_motion", return_value=True):
            self.section.header.click()
            self.assertEqual(self.open_state(), (True, UNLIMITED, None, False))
            self.assertEqual(self.section._angle, 270)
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


class BackdropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_background_never_holds_the_colour_windows_shows_as_a_hole(self):
        from PySide6.QtGui import QImage
        from sharever_connect.components import Backdrop
        hole = bytes.fromhex("0c0b0dff")            # #0D0B0C as stored (blue, green, red, alpha)
        for width, height, ratio in ((1200, 770, 1.5), (1080, 690, 1.0), (1300, 800, 1.25)):
            backdrop = Backdrop()
            backdrop.resize(width, height)
            backdrop.devicePixelRatioF = lambda ratio=ratio: ratio
            image = backdrop.render_background().toImage().convertToFormat(QImage.Format.Format_RGB32)
            self.assertEqual(image.width(), round(width * ratio))
            pixels = bytes(image.constBits())
            self.assertEqual([i for i in range(0, len(pixels), 4) if pixels[i:i + 4] == hole], [], (width, height))


if __name__ == "__main__":
    unittest.main()
