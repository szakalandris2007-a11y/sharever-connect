"""Late animation frames are written to the log, rarely and without personal data (build9 feedback)."""

import unittest
from unittest.mock import patch

from sharever_connect import frame_log
from sharever_connect.frame_log import FrameLog


class FrameLogTests(unittest.TestCase):
    def test_a_late_frame_is_written_once_a_second_per_animation(self):
        frames = FrameLog()
        with self.assertLogs("sharever_connect.frames", "INFO") as seen:
            self.assertTrue(frames.late("popup", 40, "HomeView"))
            self.assertFalse(frames.late("popup", 45, "HomeView"))   # the same second
            self.assertTrue(frames.late("page change", 50, "WorldsView"))
        self.assertEqual(seen.output[0], "INFO:sharever_connect.frames:Slow frame: popup took 40 ms on HomeView")
        self.assertEqual(len(seen.output), 2)

    def test_no_more_than_200_lines_a_session(self):
        frames = FrameLog()
        with self.assertLogs("sharever_connect.frames", "INFO") as seen:
            for index in range(300):
                frames.late(f"animation {index}", 40)
        self.assertEqual(len(seen.output), frame_log.PER_SESSION)

    def test_only_frames_over_twice_the_refresh_interval_count(self):
        frames = FrameLog()
        clock = iter([0.0, 0.016, 0.050, 0.060])
        with patch.object(frame_log, "refresh_ms", return_value=1000 / 60), \
                patch.object(frame_log.time, "perf_counter", lambda: next(clock)), \
                patch.object(frames, "late") as late:
            frames.start("popup")
            frames.frame("popup")   # 16 ms: on time
            frames.frame("popup")   # 34 ms: late (over 33.3)
            frames.frame("popup")   # 10 ms
        self.assertEqual(late.call_count, 1)
        self.assertAlmostEqual(late.call_args.args[1], 34, places=0)

    def test_a_late_menu_says_which_one_it_was_and_no_words_of_it(self):
        """A friend's log had 46 lines of "popup took" and nothing told which (26 Dec)."""
        from PySide6.QtWidgets import QApplication, QPushButton, QWidget
        from sharever_connect.popover import PopMenu
        app = QApplication.instance() or QApplication([])

        class FriendRow(QWidget):
            pass

        FriendRow.__module__ = "sharever_connect.views.friends"
        window = QWidget()
        window.resize(400, 300)
        row = FriendRow(window)
        button = QPushButton("More for Kestrel", QWidget(row))
        window.show()
        app.processEvents()
        for menu, name in ((PopMenu(button), "popup in FriendRow"), (PopMenu(button, "main"), "popup main"),
                           (PopMenu(QPushButton("Kestrel", window)), "popup")):
            menu.addAction("Remove Kestrel")
            menu.open()
            self.assertEqual(menu.motion.name, name)
            menu.close_popup(animate=False)
        window.close()


if __name__ == "__main__":
    unittest.main()
