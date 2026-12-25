"""What a world needs in memory, learned from its last real starts on this PC (0.5.4)."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from sharever_connect import ark_hosting
from sharever_connect.world_memory import GIB, KEEP_WORLDS, Known, Run, WorldMemory, needed, precheck_words

A, B = "0123456789abcdef0123456789abcdef", "f" * 32


def gib(value):
    return int(value * GIB)


class NeededTests(unittest.TestCase):
    def test_six_gb_until_this_pc_knows_better(self):
        self.assertEqual(needed([]), Known(6 * GIB))
        self.assertEqual(needed([Run(1, 100), Run(2, 10**15)]), Known(6 * GIB))       # no server's numbers

    def test_the_most_of_the_last_three(self):
        runs = [Run(1, gib(20)), Run(2, gib(8)), Run(3, gib(10)), Run(4, gib(9))]
        self.assertEqual(needed(runs), Known(gib(10), gib(9), gib(10)))
        self.assertEqual(needed([Run(1, gib(3))]).need, gib(3))                       # a small world needs less
        self.assertEqual(needed([Run(1, gib(10), True)]).need, gib(10) + int(gib(10) * .1))

    def test_a_squeezed_run_raises_but_never_lowers(self):
        self.assertEqual(needed([Run(1, gib(3), True)]).need, gib(6))
        self.assertGreater(needed([Run(1, gib(9), True)]).need, gib(9))


class WordsTests(unittest.TestCase):
    def test_honest_words(self):
        known = needed([Run(1, gib(8))])
        self.assertEqual(precheck_words(known, gib(16), gib(5.1)),
                         "This world used 8.0 GB last time. 5.1 GB is free now (of 16 GB). Close other programs "
                         "first, or start anyway.")
        self.assertIsNone(precheck_words(known, gib(16), gib(8)))
        self.assertIn("used 6.5 GB last time. 6.4 GB is free now",
                      precheck_words(needed([Run(1, gib(6.52))]), gib(16), gib(6.4)))
        self.assertIsNone(precheck_words(needed([Run(1, gib(6.45))]), gib(16), gib(6.4)), "the same number twice")
        self.assertIsNone(precheck_words(Known(gib(6)), gib(16), gib(1)))
        less = needed([Run(1, gib(8)), Run(2, gib(5))])
        self.assertIn("used up to 8.0 GB in its last starts here. 7.0 GB is free now",
                      precheck_words(less, gib(16), gib(7)))

    def test_a_squeezed_run_is_named_as_that(self):
        words = precheck_words(needed([Run(1, gib(3), True)]), gib(8), gib(5))
        self.assertTrue(words.startswith("This PC was short of memory when this world ran here before. 5.0 GB is free"))

    def test_never_asks_for_more_than_this_pc_can_free(self):
        self.assertIsNone(precheck_words(needed([Run(1, gib(15), True)]), gib(16), gib(13)))
        self.assertIn("used 15.0 GB last time", precheck_words(needed([Run(1, gib(15), True)]), gib(16), gib(12)))

    def test_the_note_in_the_start_goes_by_the_same_number(self):
        memory = lambda free: NS(total=gib(32), available=gib(free))   # noqa: E731
        note = ark_hosting.low_memory_note
        self.assertEqual(note(memory(5), needed([Run(1, gib(3))])), "")
        self.assertIn("Low memory: 7.0 GB free of 32 GB.", note(memory(7), needed([Run(1, gib(8))])))
        self.assertIn("usually needs about 6 GB", note(memory(5), Known(gib(6))))
        self.assertEqual(note(memory(5)), note(memory(5), Known(gib(6))))

    def test_the_check_before_start_uses_them(self):
        from tests import _memory_precheck as precheck
        memory = lambda free: NS(total=gib(16), available=gib(free))   # noqa: E731
        world = needed([Run(1, gib(8))])
        title, words = precheck(memory(7), world)                     # enough for "usually 6 GB", not for this one
        self.assertEqual(title, "Little free memory for this world")
        self.assertIn("used 8.0 GB last time. 7.0 GB is free now", words)
        self.assertIsNone(precheck(memory(10), world))
        self.assertIsNone(precheck(memory(5), needed([Run(1, gib(3))])))
        self.assertIn("usually needs about 6 GB", precheck(memory(5), Known(gib(6)))[1])
        self.assertIsNone(precheck(memory(6.5), Known(gib(6))))
        self.assertEqual(precheck(memory(5)), precheck(memory(5), Known(gib(6))))


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "hosting" / "world-memory.json"
        self.store = WorldMemory(self.path)

    def reopened(self):
        store = WorldMemory(self.path)
        self.assertEqual(store.known(A), Known(6 * GIB), "nothing is read before load()")
        store.load()
        return store

    def test_a_run_counts_once_with_its_highest_peak(self):
        self.assertTrue(self.store.saw(A, 100.7, gib(5), gib(4)))
        self.assertFalse(self.store.saw(A, 100.7, gib(5.1), gib(4)), "no write for a little more")
        self.assertTrue(self.store.saw(A, 100.7, gib(7), gib(4)))
        self.assertFalse(self.store.saw(A, 100.7, gib(6), gib(4)))
        self.assertEqual(self.store.known(A).last, gib(7))
        again = self.reopened()                                 # Connect started again, the server runs on
        again.saw(A, 100, gib(8), gib(4))
        self.assertEqual(json.loads(self.path.read_text())["worlds"], {A: [[100, gib(8), False]]})

    def test_the_last_three_runs_of_each_world(self):
        for run in range(5):
            self.store.saw(A, run, gib(5 + run), gib(4))
        self.store.saw(B, 1, gib(2), gib(4))
        store = self.reopened()
        self.assertEqual((store.known(A).most, store.known(B).last), (gib(9), gib(2)))
        self.assertEqual(len(json.loads(self.path.read_text())["worlds"][A]), 3)

    def test_a_dashed_id_is_the_same_world(self):
        self.store.saw(A, 1, gib(5))
        self.assertEqual(self.store.known("01234567-89AB-cdef-0123-456789abcdef").last, gib(5))
        self.store.forget(A)
        self.assertEqual(self.reopened().known(A), Known(6 * GIB))

    def test_short_of_memory_is_remembered(self):
        self.store.saw(A, 1, gib(3), gib(4))
        self.assertTrue(self.store.saw(A, 1, gib(3), gib(.4)))
        self.assertEqual(self.store.known(A).need, gib(6))
        self.assertFalse(self.store.saw(A, 1, gib(3), gib(4)))

    def test_nonsense_is_not_kept(self):
        for world, peak in ((A, None), (A, 5), (A, -1), (A, 10**15), (A, True), ("no id", gib(5)), (None, gib(5))):
            self.assertFalse(self.store.saw(world, 1, peak))
        self.assertFalse(self.path.exists())

    def test_a_broken_file_is_an_empty_one(self):
        self.path.parent.mkdir()
        for text in ("", "{", "[]", '{"version": 2}', '{"version": 1, "worlds": 5}', '{"version":1,"worlds":{"x":[[1]]}}',
                     '{"version":1,"worlds":{"' + A + '":[[1,"2",false],5,[1,2]]}}', "[" * 60000):
            self.path.write_text(text)
            self.assertEqual(self.reopened().known(A), Known(6 * GIB), text[:40])

    def test_the_oldest_world_goes_first(self):
        for number in range(KEEP_WORLDS + 3):
            self.store.saw(f"{number:032x}", 1, gib(5))
        self.assertEqual(len(json.loads(self.path.read_text())["worlds"]), KEEP_WORLDS)
        self.assertEqual(self.store.known(f"{0:032x}").last, 0)

    def test_a_disk_that_refuses_is_no_error(self):
        with mock.patch("sharever_connect.world_memory.os.replace", side_effect=OSError):
            self.store.saw(A, 1, gib(5))
        self.assertEqual(list(self.path.parent.iterdir()), [], "nothing half written stays")
        self.assertEqual(self.store.known(A).last, gib(5))


class EngineTests(unittest.TestCase):
    def engine(self, ready):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        host = ark_hosting.ArkHosting(Path(folder.name) / "hosting.json", lambda evidence: None, protection=object())
        host.run = NS(world=A, started=50.0, ready=ready)
        host._observed_process = mock.Mock(pid=5)
        host._observed_process.memory_info.return_value = NS(rss=gib(6), peak_wset=gib(8))
        return host

    def test_a_world_that_answered_is_measured(self):
        host = self.engine(True)
        self.assertEqual(host._resources(True)[1], gib(6))
        self.assertEqual(host.world_memory.known(A).last, gib(8))

    def test_a_start_that_never_loaded_says_nothing(self):
        for ready in (False, None):
            host = self.engine(ready)
            host._resources(True)
            self.assertEqual(host.world_memory.known(A).last, 0)

    def test_the_engine_reads_what_it_kept_when_it_starts(self):
        host = self.engine(True)
        host._resources(True)
        again = ark_hosting.ArkHosting(host.path, lambda evidence: None, protection=object())
        self.assertEqual(again.world_memory.known(A).last, 0)
        again.restore()
        self.assertEqual(again.world_memory.known(A).last, gib(8))

    def test_a_system_without_peaks_changes_nothing(self):
        host = self.engine(True)
        host._observed_process.memory_info.return_value = NS(rss=gib(6))
        self.assertEqual(host._resources(True)[1], gib(6))
        self.assertEqual(host.world_memory.known(A).last, 0)


if __name__ == "__main__":
    unittest.main()
