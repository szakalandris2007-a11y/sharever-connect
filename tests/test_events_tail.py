"""Diagnostics reads only the end of the events log (redesign phase 2): it grows to megabytes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sharever_connect.views import diagnostics


def line(number, event="app_activated"):
    return json.dumps({"at": "2026-12-11T10:00:00+00:00", "event": event, "n": number}) + "\n"


class TailTests(unittest.TestCase):
    def write(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "events.jsonl"
        path.write_text(text, encoding="utf-8")
        return path

    def test_the_last_lines_come_back_whatever_the_size(self):
        path = self.write("".join(line(n) for n in range(20000)))   # about 1.3 MB
        lines = diagnostics.tail_lines(path, 8)
        self.assertEqual([json.loads(item)["n"] for item in lines], list(range(19992, 20000)))

    def test_a_short_log_and_an_empty_one(self):
        self.assertEqual(len(diagnostics.tail_lines(self.write(line(1) + line(2)), 8)), 2)
        self.assertEqual(diagnostics.tail_lines(self.write(""), 8), [])

    def test_lines_longer_than_the_first_read_are_still_whole(self):
        with patch.object(diagnostics, "TAIL_BYTES", 10):
            path = self.write("".join(line(n) for n in range(30)))
            lines = diagnostics.tail_lines(path, 3)
        self.assertEqual([json.loads(item)["n"] for item in lines], [27, 28, 29])

    def test_recent_events_reads_the_same_as_before(self):
        path = self.write("".join(line(n) for n in range(50)))
        events = diagnostics.recent_events(path)   # eight identical lines: one line with ×8
        self.assertEqual([text for _, text, _ in events], ["Window opened ×8"])
        self.assertEqual(diagnostics.recent_events(Path(path).with_name("missing.jsonl")), [])


if __name__ == "__main__":
    unittest.main()
