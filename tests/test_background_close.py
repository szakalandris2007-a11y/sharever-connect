"""A read still running when the program ends never touches Qt (a crash at exit seen on 25 Dec)."""
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from sharever_connect import background


class CloseTests(unittest.TestCase):
    def test_nothing_is_handed_over_after_close(self):
        signal = mock.Mock()
        with mock.patch.object(background, "_closed", False):
            background._hand(signal, 1)
            background.close()
            background._hand(signal, 2)
        signal.emit.assert_called_once_with(1)

    def test_close_waits_for_a_hand_over_under_way(self):
        inside, go, order = threading.Event(), threading.Event(), []

        class Slow:
            def emit(self, value):
                inside.set()
                go.wait(5)
                order.append("handed")

        with mock.patch.object(background, "_closed", False):
            one = threading.Thread(target=background._hand, args=(Slow(), 1))
            one.start()
            self.assertTrue(inside.wait(5))
            two = threading.Thread(target=lambda: (background.close(), order.append("closed")))
            two.start()
            two.join(0.1)
            self.assertTrue(two.is_alive())
            go.set()
            one.join(5)
            two.join(5)
        self.assertEqual(order, ["handed", "closed"])

    def test_a_program_that_ends_during_its_reads_ends_cleanly(self):
        code = ("import time\n"
                "from PySide6.QtCore import QCoreApplication, QObject\n"
                "from sharever_connect.background import read_later\n"
                "app, owner = QCoreApplication([]), QObject()\n"
                "for i in range(40):\n"
                "    read_later(owner, i, lambda i=i: time.sleep(i / 400), print)\n")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        for _ in range(3):
            done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], env=env, timeout=60,
                                  capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
