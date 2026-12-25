"""The release notes of the version being built are ones Connect shows whole: too many points, or one too long, and
every Connect would leave out the whole list without a word."""
import json
import re
import unittest
from pathlib import Path

from sharever_connect.device_protocol import AGENT_VERSION as VERSION
from sharever_connect.views.feed import SECTIONS, parse_sections

ROOT = Path(__file__).resolve().parents[1]


class ReleaseNotesTests(unittest.TestCase):
    def test_connect_shows_every_point_of_this_versions_notes(self):
        wanted = json.loads((ROOT / f"packaging/notes-{VERSION}.json").read_text(encoding="utf-8"))
        shown = dict(parse_sections(wanted))
        self.assertEqual({key: tuple(wanted[key]) for key, _ in SECTIONS},
                         {key: shown.get(heading) for key, heading in SECTIONS})

    def test_the_short_note_and_the_changelog_are_there(self):
        note = (ROOT / f"packaging/notes-{VERSION}.txt").read_text(encoding="utf-8").strip()
        self.assertTrue(note and "\n" not in note, note)
        first = re.search(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
        self.assertEqual(first[1], VERSION)


if __name__ == "__main__":
    unittest.main()
