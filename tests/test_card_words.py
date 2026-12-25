"""What a Worlds card says (0.5.6): the same few things in one form, each with shorter ways for a narrow card, and
never a whole sentence cut in half."""

import re
import unittest

from sharever_connect.views import card_words as words

LONGEST = 34   # letters of the last, shortest way: what a card 280 px wide still shows in one line


class CardWords(unittest.TestCase):
    def test_the_line_is_the_map_and_one_thing(self):
        self.assertEqual(words.line("Ragnarok", *words.on_pc("Anna")), ("Ragnarok · on Anna’s PC", "Ragnarok · on another PC"))
        self.assertEqual(words.line("", *words.players(0)), ("Nobody playing",), "the name says the map already")
        self.assertEqual(words.line("Ragnarok", ""), ("Ragnarok",))
        self.assertEqual(words.line("", None), ())

    def test_who_plays_is_never_made_up(self):
        self.assertEqual([words.players(count) for count in (None, 0, 1, 3)],
                         [("on this PC",), ("nobody playing",), ("1 player",), ("3 players",)])

    def test_the_newest_save(self):
        self.assertEqual(words.saved("Newest save on Anna’s PC")[:2], ("Newest save on Anna’s PC", "Save on Anna’s PC"))
        self.assertEqual(words.saved("Latest save on Bartholomew’s Pro…")[0], "Newest save on another PC",
                         "a cut name is no name")
        self.assertEqual(words.saved("Newest save here · saved 4 min ago")[1], "Newest save here")
        self.assertEqual(words.saved(""), ())

    def test_mods(self):
        self.assertEqual(words.mods("", 0), ("No mods",))
        self.assertEqual(words.mods("Mods on this PC", None), (), "not known: nothing is said")
        self.assertEqual(words.mods("Ready to join", 1), ("1 mod ready",))
        self.assertEqual(words.mods("3 of 21 in Steam", 21), ("Getting mods · 3 of 21",))
        self.assertEqual(words.mods("Not enough space", 21)[-1], "No space")

    def test_a_problem_is_short_and_ends_with_where_to_look(self):
        self.assertEqual(words.problem("Last start didn’t finish: ARK closed", "Rex"), (words.FAILED,))
        ways = words.problem("Stuck starting Rex for 12 minutes. Clear it on its page.", "Rex")
        self.assertEqual(ways[1:], ("stuck starting it for 12 minutes", words.SEE_PAGE))
        self.assertEqual(words.problem("  "), ())

    def test_every_reason_a_button_has_gets_few_words(self):
        for reason, said in words.WHY:
            found, = words.why_not(f"{reason} first, then start this one. More about it here.")
            self.assertEqual(found, said)
            self.assertLessEqual(len(found), LONGEST)
            self.assertNotRegex(found, re.compile(r"[.!]$"))
        self.assertEqual(words.why_not("Something new. And why."), ("Something new", "can’t start right now"))
        self.assertEqual(words.why_not(""), ())


if __name__ == "__main__":
    unittest.main()
