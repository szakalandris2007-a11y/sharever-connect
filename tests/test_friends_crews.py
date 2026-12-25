"""On Friends, each crew's row opens and shuts its members (300 ms, like every fold). They start shut (0.5.6): the
row itself says who can host."""

import unittest

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.components import Reveal
from sharever_connect.local import valid_preference
from tests import test_friends   # by its module: a test class imported by name runs again here


class CrewFoldTests(test_friends.ScreenTests):
    locals().update({n: None for n in dir(test_friends.ScreenTests) if n.startswith("test_")})

    def crew_card(self, view):
        view.show_tab("crews")
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the rows built before are gone
        cards = [w for w in view.crews_panel.findChildren(QWidget)
                 if hasattr(w, "crew_members")]
        self.assertEqual(len(cards), 1, "the fake has one crew")
        return cards[0]

    def test_a_crew_opens_and_stays_open_when_the_page_is_drawn_again(self):
        window = self.make_window()
        view = self.open_friends(window)
        card = self.crew_card(view)
        self.assertFalse(card.crew_members.isVisibleTo(card), "shut at first")
        self.assertIn("Show", card.crew_chevron.accessibleName())
        card.crew_chevron.click()
        Reveal.of(card.crew_members).finish()
        self.assertTrue(card.crew_members.isVisibleTo(card))
        self.assertIn("Hide", card.crew_chevron.accessibleName())
        view.redraw(force=True)   # built again (a new read): it stays open
        card = self.crew_card(view)
        self.assertTrue(card.crew_members.isVisibleTo(card))
        self.assertEqual(window.ctx.ui.folded_crews, (), "what 0.5.5 keeps about folded crews stays as it was")

    def test_a_click_anywhere_on_the_crews_top_opens_it(self):
        # the owner (20 Dec): not only the arrow; the whole row, with a hover.
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        window = self.make_window()
        view = self.open_friends(window)
        card = self.crew_card(view)
        header = card.crew_header
        for shown in (True, False):
            QTest.mouseClick(header, Qt.MouseButton.LeftButton, pos=QPoint(header.width() // 2, header.height() // 2))
            Reveal.of(card.crew_members).finish()
            self.assertEqual(card.crew_members.isVisibleTo(card), shown)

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
