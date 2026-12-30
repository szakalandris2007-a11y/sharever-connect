"""A world's saves as the player lived them (save_line.py): each moment once, also after going back."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from sharever_connect.save_line import timeline
from tests.test_go_back import fake

START = datetime(2026, 12, 29, 1, 0, tzinfo=timezone.utc)


def save(seq, reason="automatic", what="", back_to=None):
    """A save made ``seq`` minutes in, with ``what`` in it (its own number when not said)."""
    item = replace(fake(seq, reason, START + timedelta(minutes=seq)),
                   files=(("TheIsland.ark", 10, (what or str(seq)).rjust(64, "0"), seq),))
    return replace(item, back_to=(back_to.seq, back_to.created_at)) if back_to is not None else item


class TimelineTests(unittest.TestCase):
    def shown(self, *items, waiting=()):
        found = timeline(items, waiting)
        return ([(moment.item.seq, bool(moment.back_at), moment.left) for moment in found.moments],
                found.back.item.seq if found.back else None)

    def test_without_going_back_it_is_the_plain_list(self):
        self.assertEqual(self.shown(save(1), save(3, "pre-stop"), save(2)),
                         ([(3, False, False), (2, False, False), (1, False, False)], None))
        self.assertEqual(self.shown(), ([], None))

    def test_the_save_gone_back_to_is_the_one_shown_not_its_copy(self):
        good = save(1)
        self.assertEqual(self.shown(good, save(2, "pre-stop"), save(3, "go-back", "1", good)),
                         ([(2, False, True), (1, True, False)], 1))

    def test_three_presses_on_0_5_10_which_noted_nothing(self):
        """The owner's list of 29 Dec: 02:00, then "When it stopped", then "You went back to this one" three times."""
        copies = [save(seq, "go-back", "721") for seq in (723, 724, 725)]
        rows, back = self.shown(save(720, "manual"), save(721), save(722, "pre-stop"), *copies)
        self.assertEqual(rows, [(722, False, True), (721, True, False), (720, False, False)])
        self.assertEqual(back, 721)

    def test_once_the_world_saved_again(self):
        good = save(1)
        rows, back = self.shown(good, save(2), save(3, "go-back", "1", good), save(4), save(5))
        self.assertEqual(rows, [(5, False, False), (4, False, False), (2, False, True), (1, True, False)])
        self.assertIsNone(back, "it went on since")

    def test_going_forward_again_to_what_was_left(self):
        good, later = save(1), save(2)
        rows, back = self.shown(good, later, save(3, "go-back", "1", good), save(4, "go-back", "2", later))
        self.assertEqual((rows, back), ([(2, True, False), (1, False, False)], 2))

    def test_going_back_further_leaves_everything_after_it(self):
        first, good = save(1), save(2)
        rows, back = self.shown(first, good, save(3), save(4, "go-back", "2", good), save(5), save(6, "go-back", "1", first))
        self.assertEqual(rows, [(5, False, True), (3, False, True), (2, False, True), (1, True, False)])
        self.assertEqual(back, 1)

    def test_the_save_itself_is_gone_its_copy_stands_for_it(self):
        gone = save(1)
        rows, back = self.shown(save(2), save(3, "go-back", "1", gone))
        self.assertEqual((rows, back), ([(3, False, False), (2, False, False)], None))

    def test_a_newer_save_from_another_pc_is_on_top(self):
        good = save(1)
        coming = replace(save(9, "handoff"))
        rows, back = self.shown(good, save(2), save(3, "go-back", "1", good), waiting=[coming])
        self.assertEqual(rows[0], (9, False, False))
        self.assertIsNone(back, "the next start goes on from that one")


if __name__ == "__main__":
    unittest.main()
