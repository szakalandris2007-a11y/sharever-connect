import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.estimates import (
    KEEP_STARTS, StartupHistory, TransferRate, duration_text, first_start, span_text,
)

GIB = 2**30


class StartEstimateTests(unittest.TestCase):
    def test_hardware_estimate_covers_the_measured_starts(self):
        desktop = first_start(32 * GIB, 24)   # measured 58-104 s
        self.assertLessEqual(desktop.low, 58)
        self.assertGreaterEqual(desktop.high, 104)
        laptop = first_start(8 * GIB, 4)      # measured 506 s
        self.assertLessEqual(laptop.low, 506)
        self.assertGreaterEqual(laptop.high, 506)
        self.assertFalse(laptop.measured)
        self.assertEqual(first_start(0, 0), first_start(64 * GIB, 16))  # unknown hardware: no penalty

    def test_own_starts_replace_the_hardware_guess(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        history = StartupHistory(folder / "startup-times.json")
        install = folder / "hosting"
        self.assertFalse(history.expected(install, (8 * GIB, 4)).measured)
        for seconds in (60, 90, 80, 0, 9000):  # impossible values are ignored
            history.record(install, seconds)
        estimate = history.expected(install, (8 * GIB, 4))
        self.assertTrue(estimate.measured)
        self.assertEqual((estimate.low, estimate.high), (64, 100))
        for _ in range(10):
            history.record(install, 70)
        self.assertEqual(len(history._read()[next(iter(history._read()))]), KEEP_STARTS)
        (folder / "startup-times.json").write_text("not json", encoding="utf-8")
        self.assertFalse(history.expected(install, (8 * GIB, 4)).measured)

    def test_texts(self):
        self.assertEqual(span_text(20, 50), "under a minute")
        self.assertEqual(span_text(50, 100), "1–2 min")
        self.assertEqual(span_text(294, 588), "5–10 min")
        self.assertEqual(span_text(60, 80), "1 min")
        self.assertEqual(duration_text(125.7), "2:05")


class TransferRateTests(unittest.TestCase):
    def test_needs_five_seconds_of_progress_then_reports_speed_and_time_left(self):
        rate = TransferRate()
        self.assertIsNone(rate.update(0, 1000, now=0))
        self.assertIsNone(rate.update(100, 1000, now=2))
        speed, left = rate.update(500, 1000, now=10)
        self.assertEqual(speed, 50)
        self.assertEqual(left, 10)
        self.assertIsNone(rate.update(10, 1000, now=11))  # restarted: evidence starts over
        self.assertIsNone(rate.update(None, None, now=12))


if __name__ == "__main__":
    unittest.main()
