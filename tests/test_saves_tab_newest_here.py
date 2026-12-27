"""The Saves tab and Check save say the same thing (26 Dec, a friend's PC).

The tab lists the saves in the world's own server folder; Check save looks at the one file this PC keeps of the
world's newest save (from the crew, or packed here as host). With the file here and no saves in the folder the tab
said "No saves on this PC", its "?" "The world’s newest save is with its host.", and Check save "Up to date: this PC
has the newest save." Every crew PC that got a copy and never ran the world showed this.
"""

import unittest
from types import SimpleNamespace

from sharever_connect.views import world_saves_tab
from sharever_connect.views.world_saves_tab import NEWEST_ONLY, NONE_YET, NOT_HERE, SavesTab

WORLD_ID = "313dd61d-1683-4022-a691-4919f2d121f2"
SHA = "ab" * 32


class Crew:
    def __init__(self, listed, here):
        self.known = {WORLD_ID: {"latest": {"sha256": listed, "sizeBytes": 10}}} if listed else {}
        self.here = here

    def has_save(self, world_id, sha256):
        return world_id == WORLD_ID and sha256 == self.here


def tab(crew, why="", kind="web"):
    page = SimpleNamespace(no_saves=lambda: why, source=lambda: (kind, SimpleNamespace(studio=True)))
    self = SimpleNamespace(page=page, ctx=SimpleNamespace(crew=crew), web={"worldId": WORLD_ID.upper()}, world=None)
    self.world_id = lambda: SavesTab.world_id(self)
    self.newest_is_here = lambda: SavesTab.newest_is_here(self)
    return self


class NewestHereTests(unittest.TestCase):
    def test_the_newest_save_as_a_file_is_not_no_saves(self):
        self.assertEqual(SavesTab.none_words(tab(Crew(SHA, SHA))), NEWEST_ONLY)
        self.assertEqual(SavesTab.none_words(tab(Crew(SHA, SHA), kind="local")), NEWEST_ONLY)

    def test_without_it_the_words_stay(self):
        self.assertEqual(SavesTab.none_words(tab(Crew(SHA, "cd" * 32))), NOT_HERE, "an older copy isn't the newest save")
        self.assertEqual(SavesTab.none_words(tab(Crew(None, SHA))), NOT_HERE, "sharever.app lists none to compare with")
        self.assertEqual(SavesTab.none_words(tab(None)), NOT_HERE, "signed out")
        self.assertEqual(SavesTab.none_words(tab(Crew(SHA, SHA), why="No save yet")), NONE_YET)

    def test_a_crew_that_cant_answer_never_breaks_the_tab(self):
        crew = Crew(SHA, SHA)
        crew.has_save = lambda world_id, sha256: (_ for _ in ()).throw(OSError("away"))
        self.assertEqual(SavesTab.none_words(tab(crew)), NOT_HERE)

    def test_the_words_follow_the_rules_for_text(self):
        for words in NEWEST_ONLY:
            self.assertNotRegex(words, r"\b[Ww]e\b|\bour\b")
        self.assertLessEqual(len(NEWEST_ONLY[0]), len(world_saves_tab.NONE_LISTED[0]) + 6)


if __name__ == "__main__":
    unittest.main()
