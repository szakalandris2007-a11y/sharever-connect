"""Wide windows (Mossort step 4): pages stay fluid and fill the width with a grid of cards."""
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from sharever_connect.pages import WIDE_PAGE
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from tests import test_layout_048, test_ui


def texts(widget):
    return [QLabel.text(item) for item in widget.findChildren(QLabel) if item.isVisibleTo(widget)]


class WideLayoutTests(test_layout_048.Scenes):
    def window_at(self, width, height, page):
        window, view = self.worlds_window()
        window.guide.close_guide()
        self.at(window, width, height, page)
        view.signature = None
        view.refresh()
        self.pump()
        return window, view

    def test_home_is_a_welcome_with_the_running_bar_on_top(self):
        """Round 2: no worlds list on Home. The running world's slim bar, then the welcome, How it works and
        Good to know, one under the other at every width."""
        window, view = self.window_at(1280, 820, HOME)
        home = window.views[HOME]
        self.assertFalse(hasattr(home, "worlds"))
        self.assertFalse(hasattr(home, "web"))
        for width, height in ((1280, 820), (1920, 1080)):
            self.at(window, width, height, HOME)
            self.assertTrue(home.now_box.isAncestorOf(home.hero))
            if home.now_box.isVisibleTo(home):   # something running or on its way: the bar sits on top
                self.assertLess(home.now_box.y(), home.welcome.y())
            self.assertLess(home.welcome.y(), home.tour.y())   # build13 plan: the tour band under the welcome
            self.assertTrue(home.pair_holder.isAncestorOf(home.roadmap))
            self.assertLess(home.tour.y(), home.pair_holder.y())
            self.assertEqual(home.welcome.x(), home.tour.x())

    def test_worlds_fill_a_wide_window_with_more_cards_a_line(self):
        window, view = self.window_at(1920, 1080, WORLDS)
        self.assertEqual(view.columns_shown, 3)   # round 2: three a line, centred in the 1180 px column
        self.assertFalse(view.inspector.isVisibleTo(view))   # details are on the world's page now
        rows = view.rows_by_key()
        first, second = list(rows)[:2]
        self.assertEqual(rows[first].y(), rows[second].y())
        # a click on a card's own area opens its world's page
        line = rows[second].line
        point = QPointF(5, 5)
        for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            QApplication.sendEvent(line, QMouseEvent(kind, point, line.mapToGlobal(point), Qt.MouseButton.LeftButton,
                                                     Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.pump()
        page = window.views[HOSTING]
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertEqual(page.key, second)
        self.assertEqual(page.title.text(), rows[second].inspect[0])

    def test_going_narrow_puts_fewer_cards_on_a_line(self):
        window, view = self.window_at(1920, 1080, WORLDS)
        self.at(window, 1280, 820, WORLDS)
        self.pump()
        self.assertEqual(view.columns_shown, 2)


class SettingsWidthTests(test_layout_048.Scenes):
    def test_settings_fill_a_wide_window_with_two_columns(self):
        from sharever_connect.views.common import SETTINGS
        window, view = self.worlds_window()
        window.guide.close_guide()
        self.at(window, 1920, 1080, SETTINGS)
        settings = window.views[SETTINGS]
        self.assertEqual(len({card.x() for card in settings.cards}), 1, "round 2: one column, also when wide")
        self.at(window, 1280, 820, SETTINGS)
        page = settings.findChild(QWidget, "page")
        self.assertEqual(page.layout().contentsMargins().left(), 48)   # Mossort's page margin


class ReadingPagesTests(test_layout_048.Scenes):
    def test_help_and_support_use_the_width(self):
        from sharever_connect.views.common import HELP, SUPPORT
        window, view = self.worlds_window()
        window.guide.close_guide()
        self.at(window, 1920, 1080, HELP)
        self.assertEqual(window.views[HELP].tiles.columns, 4)
        self.at(window, 1920, 1080, SUPPORT)
        page = window.views[SUPPORT]
        # build13: support so far and the ways to help share one line as wide as the hero; the folds below
        # are full width, one under the other.
        self.assertEqual({fold.width() for fold in page.folds}, {page.hero.width()})
        line = page.top.tiles   # 25 Dec: the ring, Patreon and Buy Me a Coffee; the free ways under them
        self.assertEqual(len({card.y() for card in line}), 1)
        self.assertEqual({page.top.width(), page.help_card.width()}, {page.hero.width()})
        self.assertEqual(max(card.geometry().right() for card in line) + 1, page.hero.width())

    def test_diagnostics_marks_are_icons(self):
        from sharever_connect.views.diagnostics import CheckRow
        for tone, name in (("success", "OK"), ("warning", "Needs attention"), ("error", "Problem"),
                           ("neutral", "Information")):
            row = CheckRow()
            row.set("Windows", "Supported for hosting", tone)
            self.assertEqual(row.mark.text(), "")
            self.assertFalse(row.mark.pixmap().isNull())
            self.assertEqual(row.mark.accessibleName(), name)
            row.deleteLater()


class WorldCardFootTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_a_card_has_one_button_and_its_tag_ends_at_the_content_edge(self):
        """0.5.6: one main button on a Worlds card and no "…" (a right-click opens the menu); the rest of the card
        opens the world's page. The state tag ends at the right edge of the card's content."""
        from PySide6.QtWidgets import QPushButton
        from sharever_connect.views.common import WORLDS
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        for _ in range(6):
            self.app.processEvents()
        rows = window.views[WORLDS].rows_by_key()
        self.assertTrue(rows)
        for row in rows.values():
            line = row.line
            shown = [b for b in line.findChildren(QPushButton) if b.isVisible()]
            self.assertEqual(len(shown), 1, "one button on every card")
            self.assertTrue(shown == [row.go] or row.go is None and shown[0].text() == "Open world", shown[0].text())
            self.assertEqual(line.cursor().shape(), Qt.CursorShape.PointingHandCursor, "the card is the button")
            if row.tag is not None:
                right = row.tag.mapTo(line, row.tag.rect().topRight()).x()
                self.assertGreaterEqual(right, line.width() - 24, "the tag ends at the right edge of the content")
