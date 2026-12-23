"""build13 plan: on Friends → Crews, each crew folds shut and open (300 ms, like every fold) from its chevron,
and this PC remembers which crews were shut, also after Connect restarts."""

import unittest

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QFrame

from sharever_connect.components import Reveal
from sharever_connect.local import valid_preference
from tests.test_friends import ScreenTests


class CrewFoldTests(ScreenTests):
    locals().update({n: None for n in dir(ScreenTests) if n.startswith("test_")})

    def crew_card(self, view):
        view.show_tab("crews")
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the cards built before are gone
        cards = [w for w in view.crews_panel.findChildren(QFrame)
                 if hasattr(w, "crew_members")]
        self.assertEqual(len(cards), 1, "the fake has one crew")
        return cards[0]

    def test_a_crew_folds_and_this_pc_remembers_it(self):
        window = self.make_window()
        view = self.open_friends(window)
        card = self.crew_card(view)
        self.assertTrue(card.crew_members.isVisibleTo(card), "open at first")
        card.crew_chevron.click()
        Reveal.of(card.crew_members).finish()
        self.assertFalse(card.crew_members.isVisibleTo(card))
        self.assertEqual(len(window.ctx.ui.folded_crews), 1)
        self.assertIn("Show", card.crew_chevron.accessibleName())
        view.render(force=True)   # built again (a new read): it stays shut
        card = self.crew_card(view)
        self.assertFalse(card.crew_members.isVisibleTo(card))
        card.crew_chevron.click()
        Reveal.of(card.crew_members).finish()
        self.assertTrue(card.crew_members.isVisibleTo(card))
        self.assertEqual(window.ctx.ui.folded_crews, ())

    def test_a_click_anywhere_on_the_crews_top_folds_it(self):
        # the owner (20 Dec): not only the arrow; the whole row, with a hover.
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        window = self.make_window()
        view = self.open_friends(window)
        card = self.crew_card(view)
        header = card.crew_header
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, pos=QPoint(header.width() // 2, header.height() // 2))
        Reveal.of(card.crew_members).finish()
        self.assertFalse(card.crew_members.isVisibleTo(card))
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, pos=QPoint(header.width() // 2, header.height() // 2))
        Reveal.of(card.crew_members).finish()
        self.assertTrue(card.crew_members.isVisibleTo(card))

    def test_icon_only_buttons_keep_their_icon_in_the_middle(self):
        from sharever_connect.views.friends import more_button
        more = more_button("Test crew")
        self.assertTrue(more.property("iconOnly"))
        self.assertIn('QPushButton[iconOnly="true"] {{ text-align: center',
                      __import__("inspect").getsource(__import__("sharever_connect.components",
                                                                 fromlist=["x"])))

    def test_folded_crews_are_checked_when_read(self):
        self.assertTrue(valid_preference("folded_crews", ("c1", "c2")))
        self.assertTrue(valid_preference("folded_crews", []))
        self.assertFalse(valid_preference("folded_crews", "c1"))
        self.assertFalse(valid_preference("folded_crews", [1]))
        self.assertFalse(valid_preference("folded_crews", ["x" * 101]))
        self.assertFalse(valid_preference("folded_crews", ["c"] * 101))


if __name__ == "__main__":
    unittest.main()
