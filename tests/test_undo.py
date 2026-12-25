"""One press, then Undo (0.5.6): nothing is sent while Undo can be pressed, and what was taken off comes back when it is
pressed, when sharever.app says no, or when somebody else signed in."""

import unittest
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from sharever_connect.views.undo import Later, hidden, hidden_refs, later, world_ref

BEA = ("friend", "bea")


class LaterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.toasts, self.sent, self.clock, self.account = [], [], [100.0], "one"
        self.ctx = SimpleNamespace(toast=lambda *words: self.toasts.append(words),
                                   social=SimpleNamespace(account=lambda: self.account, last_change=None))
        self.later = self.ctx.undo_later = Later(self.ctx, now=lambda: self.clock[0])

    def add(self, refs=(BEA,), **more):
        return self.later.add(refs, "Bea removed", "", self.sent.append, **more)

    def test_undo_is_whole_and_sends_nothing(self):
        entry = self.add()
        self.assertTrue(hidden(self.ctx, BEA))
        self.assertEqual((self.sent, self.toasts[0][0]), ([], "Bea removed"))
        (words, undo), = self.toasts[0][3]
        self.assertEqual(words, "Undo")
        undo()
        self.assertEqual((self.later.hides(BEA), self.sent, entry.timer.isActive()), (False, [], False))
        self.later.go(entry)
        self.assertEqual(self.sent, [], "an undone one never goes")
        self.assertFalse(self.later.undo(entry), "a second press does nothing")

    def test_it_goes_once_and_stays_off_a_list_that_is_out_of_date(self):
        entry = self.add()
        self.assertIsNone(self.add(), "on its way already")
        self.later.go(entry)
        self.later.go(entry)
        self.assertEqual(self.sent, [entry])
        self.assertFalse(self.later.undo(entry), "too late")
        entry.finish(True)
        self.assertTrue(self.later.hides(BEA))
        self.later.listed("friend", {("bea",)})
        self.assertTrue(self.later.hides(BEA), "the list still names it")
        self.later.listed("friend", set())
        self.assertFalse(self.later.hides(BEA), "gone from the list: a new friendship shows at once")

    def test_hidden_for_a_minute_at_most(self):
        entry = self.add()
        self.later.go(entry)
        entry.finish(True)
        self.clock[0] += 61
        self.assertEqual((self.later.hides(BEA), hidden_refs(self.ctx)), (False, frozenset()))

    def test_a_no_brings_it_back(self):
        entry = self.add()
        self.later.go(entry)
        entry.finish(False)
        self.assertFalse(self.later.hides(BEA))

    def test_a_send_that_breaks_brings_it_back(self):
        entry = self.later.add([BEA], "x", "", lambda entry: 1 / 0)
        with self.assertLogs("sharever.undo", "ERROR"):
            self.later.go(entry)
        self.assertFalse(self.later.hides(BEA))

    def test_another_account_sends_nothing(self):
        entry = self.add()
        self.account = "two"
        self.later.go(entry)
        self.assertEqual((self.sent, self.later.hides(BEA)), ([], False))

    def test_at_close_people_are_sent_and_worlds_are_not(self):
        person = self.add(at_quit=True)
        world = self.add([world_ref("w")])
        self.later.flush()
        self.assertEqual(self.sent, [person])
        self.assertFalse(world.timer.isActive())

    def test_a_world_has_one_name_here(self):
        self.assertEqual(world_ref("0F8FAD5B-D9CB-469F-A165-70867728950E"), world_ref("0f8fad5bd9cb469fa16570867728950e"))

    def test_nothing_is_made_by_asking(self):
        ctx = SimpleNamespace()
        self.assertFalse(hidden(ctx, BEA))
        self.assertFalse(hasattr(ctx, "undo_later"))
        self.assertIs(later(ctx), later(ctx))


if __name__ == "__main__":
    unittest.main()
