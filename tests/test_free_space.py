"""Free space for the screens is read off the UI thread once it is known (redesign phase 3)."""
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect.views import state


class FreeSpaceTests(unittest.TestCase):
    def model(self):
        model = state.PreparationModel.__new__(state.PreparationModel)
        model.jobs = SimpleNamespace(root=Path("C:/Servers"))
        return model

    def test_first_reading_now_then_a_worker_reads_it_again_when_old(self):
        model = self.model()
        clock = [100.0]
        readings = iter([500, 400])
        threads = []
        with patch.object(state.PreparationModel, "free_bytes", lambda self: next(readings)), \
                patch.object(state.threading, "Thread",
                             lambda target, **kw: threads.append(target) or SimpleNamespace(start=lambda: None)):
            self.assertEqual(model.free_bytes_shown(lambda: clock[0]), 500)
            clock[0] += 5
            self.assertEqual(model.free_bytes_shown(lambda: clock[0]), 500)   # fresh: no new read
            self.assertEqual(threads, [])
            clock[0] += state.SPACE_FRESH_S
            self.assertEqual(model.free_bytes_shown(lambda: clock[0]), 500)   # old: the last value, a read starts
            self.assertEqual(len(threads), 1)
            self.assertEqual(model.free_bytes_shown(lambda: clock[0]), 500)   # one read at a time
            self.assertEqual(len(threads), 1)
            threads[0]()   # the worker finishes
            self.assertEqual(model.free_bytes_shown(lambda: clock[0]), 400)

    def test_another_folder_is_read_at_once(self):
        model = self.model()
        with patch.object(state.PreparationModel, "free_bytes", lambda self: 7 if self.jobs.root.name == "D" else 5):
            self.assertEqual(model.free_bytes_shown(), 5)
            model.jobs.root = Path("D:/D")
            self.assertEqual(model.free_bytes_shown(), 7)

    def test_the_worker_really_runs_off_the_calling_thread(self):
        model = self.model()
        seen = []
        done = threading.Event()

        def read(self):
            seen.append(threading.current_thread() is threading.main_thread())
            if len(seen) > 1:
                done.set()
            return 1
        with patch.object(state.PreparationModel, "free_bytes", read):
            clock = [0.0]
            model.free_bytes_shown(lambda: clock[0])
            clock[0] = 1000.0
            model.free_bytes_shown(lambda: clock[0])
            self.assertTrue(done.wait(5))
        self.assertEqual(seen, [True, False])


if __name__ == "__main__":
    unittest.main()
