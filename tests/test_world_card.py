"""0.5.6: a Worlds card starts or joins its world in one press, and a right click offers the rest."""

import unittest
from unittest import mock

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QPushButton, QWidget

from sharever_connect.views import common as V, world_card
from sharever_connect.views.start_join import WORDS
from tests import test_unsaved


def card_text(row):
    """What the card says, in words: its labels and the lines it paints."""
    return [part.text() for part in row.line.findChildren(QWidget) if callable(getattr(part, "text", None))]


class WorldCardTests(test_unsaved.UnsavedCase):
    locals().update({name: None for name in dir(test_unsaved.UnsavedCase) if name.startswith("test_")})

    def first(self):
        view = self.window.views[V.WORLDS]
        self.window.open_view(V.WORLDS)
        self.app.processEvents()
        return view, next(row for row in view.rows_by_key().values() if row.go is not None)

    def test_the_button_is_the_pages_own_start(self):
        view, row = self.first()
        self.assertEqual(row.go.text(), WORDS)
        with mock.patch.object(type(self.page), "press_main") as pressed:
            row.go.click()
        pressed.assert_called_once_with(True)
        self.assertEqual(self.page.key, row.key, "the page of that world is open")

    def test_while_another_world_runs_here_the_card_says_so_and_offers_the_page(self):
        """Its Start could only be refused, with a message that passed by on the page it had opened."""
        view, row = self.first()
        with mock.patch.object(type(self.window.ctx.hosting), "active", lambda _self: True):
            view.signature = None
            view.refresh()
            row = view.rows_by_key()[row.key]
            self.assertIn("another world is running", " ".join(card_text(row)))
            self.assertIsNone(row.go, "no Start on it that can only be refused")
            opens, = [b for b in row.line.findChildren(QPushButton) if b.text() == "Open world"]
            with mock.patch.object(type(self.page), "press_main") as pressed:
                opens.click()
            pressed.assert_not_called()
            self.assertEqual(self.page.key, row.key)

    def test_a_right_click_offers_the_start_the_pages_parts_and_the_changes(self):
        view, row = self.first()
        view.card_menu_at(repr(row.key), row.line.mapToGlobal(QPoint(30, 30)))
        menu = view.card_menu
        names = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertEqual(names[:2], [WORDS, "Start without joining"])
        for wanted in ("Settings", "Mods", "Saves", "Change picture…"):
            self.assertIn(wanted, names)
        self.assertTrue(menu.is_open())
        menu.trigger_text("Saves")
        self.assertEqual((self.page.key, self.page.tab), (row.key, "saves"))
        menu.close_popup(animate=False)

    def test_only_a_start_or_a_join_goes_on_a_card(self):
        class Press:
            def __init__(self, text, on=True):
                self.words, self.on = text, on

            def text(self):
                return self.words

            def isEnabled(self):   # noqa: N802
                return self.on

        ctx = mock.MagicMock()
        ctx.preparation.client_found.return_value = True
        for text, shown in (("Start", WORDS), ("Join", "Join"), ("Stop", ""), ("Leave", ""), ("Stopping…", ""),
                            ("Starting…", ""), ("Open world", ""), ("Backups", "")):
            self.assertEqual(world_card.words(ctx, Press(text)), shown, text)
        self.assertEqual(world_card.words(ctx, Press("Start", False)), "")
        self.assertEqual(world_card.words(ctx, None), "")


if __name__ == "__main__":
    unittest.main()
