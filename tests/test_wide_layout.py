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
            self.assertLess(home.welcome.y(), home.how.y())
            self.assertTrue(home.pair_holder.isAncestorOf(home.good))
            self.assertLess(home.how.y(), home.pair_holder.y())
            self.assertEqual(home.welcome.x(), home.how.x())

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
        self.assertEqual(window.views[HELP].topics.columns, 3)
        self.at(window, 1920, 1080, SUPPORT)
        page = window.views[SUPPORT]
        # build13: support so far and the ways to help share one line as wide as the hero; the folds below
        # are full width, one under the other.
        self.assertEqual({fold.width() for fold in page.folds}, {page.hero.width()})
        pair = (page.report_card, page.help_card)
        self.assertEqual(len({card.y() for card in pair}), 1)
        self.assertEqual(sum(card.width() for card in pair) + page.top.spacing(), page.hero.width())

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

    def test_the_more_button_sits_at_the_cards_right_edge_under_the_tag(self):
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
            more = next(b for b in line.findChildren(QPushButton) if b.toolTip() == "More" and getattr(b, "popup_menu", None) is not None)
            right = more.mapTo(line, more.rect().topRight()).x()
            self.assertEqual(more.size().toTuple(), (32, 32))
            if row.tag is not None:   # the dots (about 12 px, centred) end where the tag ends
                dots_right = more.mapTo(line, more.rect().center()).x() + 6
                self.assertLessEqual(abs(dots_right - row.tag.mapTo(line, row.tag.rect().topRight()).x()), 3)
            self.assertGreaterEqual(right, line.width() - 24, "at the right edge of the content")
            if row.action is not None:
                self.assertLess(row.action.mapTo(line, row.action.rect().topLeft()).x(), line.width() // 3,
                                "the main button stays left")
