"""What a moving section costs (25 Dec, the owner at 4K and 240 Hz: folds have to be smoother). The page is laid out once
for each picture, every height is asked for once, and only what is under the section is drawn again."""

import time
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from sharever_connect import frame_clock
from sharever_connect.components import Column, FoldCard, Reveal, card, measured_once
from sharever_connect.frame_clock import ClockAnimation

APP = QApplication.instance() or QApplication([])


class Words(QWidget):
    """A row whose height depends on its width, as wrapped words do, and that counts how often it is asked."""

    def __init__(self, area=20_000):
        super().__init__()
        self.area, self.asked = area, 0
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def hasHeightForWidth(self):   # noqa: N802
        return True

    def heightForWidth(self, width):   # noqa: N802
        self.asked += 1
        return self.area // max(1, width)

    def set_area(self, area):
        self.area = area
        self.updateGeometry()


def cards_in_cards(words, column=Column, deep=6):
    """``words`` in ``deep`` columns, one in the other: the outermost widget."""
    inner = words
    for _ in range(deep):
        holder = QWidget()
        layout = column(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(inner)
        inner = holder
    return inner


class Measuring(unittest.TestCase):
    def test_a_row_is_asked_once_for_each_width_however_deep_it_is(self):
        asked = {}
        for column in (Column, QVBoxLayout):
            words = Words()
            top = cards_in_cards(words, column)
            self.addCleanup(top.deleteLater)
            with measured_once():
                for width in (200, 400, 300, 500) * 5:   # Qt's own rows remember three
                    self.assertEqual(top.heightForWidth(width), 20_000 // width)
            asked[column] = words.asked
        self.assertLessEqual(asked[Column], 3 * 4, asked)
        self.assertGreater(asked[QVBoxLayout], 3 * asked[Column], "what Qt does alone")

    def test_a_row_that_changed_gives_the_answers_qt_gives(self):
        """Qt tells the columns further up only passes later. A height is never kept from one layout to the next."""
        ours, qts = Words(), Words()
        mine, plain = cards_in_cards(ours), cards_in_cards(qts, QVBoxLayout)
        for top in (mine, plain):
            self.addCleanup(top.deleteLater)
            top.resize(300, 400)
            top.show()
        for area in (20_000, 40_000, 90_000, 10_000):
            ours.set_area(area)
            qts.set_area(area)
            for _pass in range(8):
                for width in (200, 400, 200, 300):
                    with measured_once():
                        found = mine.heightForWidth(width)
                    self.assertEqual(found, plain.heightForWidth(width), (area, width))
                    self.assertEqual(mine.heightForWidth(width), found)
                APP.processEvents()
            with measured_once():
                self.assertEqual(mine.heightForWidth(200), area // 200)

    def test_a_change_while_it_is_measured_is_not_kept_from_before(self):
        class Late(Words):
            def heightForWidth(self, width):   # noqa: N802
                height = super().heightForWidth(width)
                if self.asked == 1:   # it got its look only now, and with it another height
                    self.set_area(40_000)
                return height

        words = Late()
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        column = Column(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(words)
        with measured_once():
            holder.heightForWidth(200)
            holder.heightForWidth(100)
            self.assertEqual(holder.heightForWidth(200), 200)

    def test_a_line_laid_out_inside_a_column_counts_at_once(self):
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        column = Column(holder)
        column.setContentsMargins(0, 0, 0, 0)
        line = QVBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)
        column.addLayout(line)
        line.addWidget(Words())
        with measured_once():
            before = column.heightForWidth(200)
            line.addWidget(Words())
            line.invalidate()
            holder.layout().invalidate()
            self.assertGreater(column.heightForWidth(200), before)


class Moving(unittest.TestCase):
    """One fold on a long page, in a scroll area as every page has it."""

    def page(self, cards=5, rows=8):
        area = QScrollArea()
        area.setWidgetResizable(True)
        page = QWidget()
        page.setAutoFillBackground(True)
        column = QVBoxLayout(page)
        made = []
        for number in range(cards):
            body = QWidget()
            inside = Column(body)
            for row in range(rows):
                inside.addWidget(QLabel(f"Card {number}, row {row}"))
            fold = FoldCard("puzzle", f"Card {number}", "", rows=[body])
            made.append(fold)
            column.addWidget(fold)
        column.addStretch(1)
        area.setWidget(page)
        area.resize(700, 1400)
        area.show()
        self.addCleanup(area.deleteLater)
        self.settle()
        return area, page, made

    def settle(self, ms=120):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_nothing_above_the_section_is_drawn_again_while_it_moves(self):
        _area, page, folds = self.page()
        fold = folds[3]
        fold.set_expanded(True, animate=False)
        fold.set_expanded(False, animate=False)
        self.settle()
        painted = []

        class Seen(QObject):
            def eventFilter(self, watched, event):   # noqa: N802
                if watched is page and event.type() == QEvent.Type.Paint and Reveal.of(fold.body).running:
                    painted.append(event.region().boundingRect().top())
                return False

        seen = Seen()
        page.installEventFilter(seen)
        fold.set_expanded(True)
        self.settle(500)
        self.assertGreater(len(painted), 3)
        top = fold.mapTo(page, QPoint(0, 0)).y()
        self.assertGreaterEqual(min(painted), top - 2)

    def test_a_card_that_grows_at_another_time_draws_itself_whole(self):
        _area, page, folds = self.page()
        folds[1].set_expanded(True)
        self.settle(500)
        folds[1].set_expanded(False)
        clock, at = frame_clock.clock(), frame_clock.FrameClock.now()
        clock._tick(at + 40, at + 40)   # in the middle of its way
        for widget in [folds[1], page, *folds[1].findChildren(QWidget)]:
            self.assertFalse(widget.testAttribute(Qt.WidgetAttribute.WA_StaticContents), type(widget).__name__)
        self.settle(400)

    def test_a_section_that_was_moved_by_something_else_draws_the_whole_page(self):
        area, _page, folds = self.page()
        reveal = Reveal.of(folds[2].body)
        folds[2].set_expanded(True, animate=False)
        reveal._repaint_page()
        view, drawn = area.viewport(), []
        with mock.patch.object(view, "update", side_effect=lambda part: drawn.append(part.top())):
            reveal._repaint_page()
            self.assertGreater(drawn[-1], 0)
            folds[0].set_expanded(True, animate=False)
            drawn.clear()
            reveal._repaint_page()
            self.assertEqual(drawn, [0])


class OneStepAPicture(unittest.TestCase):
    def test_a_big_motion_waits_until_its_last_step_was_drawn(self):
        """Windows gives a timer its turn before a waiting picture: two or three steps were laid out for each one."""
        class Slow(QFrame):
            pictures = 0

            def paintEvent(self, _event):   # noqa: N802
                Slow.pictures += 1
                until = time.perf_counter() + 0.012
                while time.perf_counter() < until:
                    pass

        widget = Slow()
        self.addCleanup(widget.deleteLater)
        widget.resize(200, 200)
        widget.show()
        clock = frame_clock.clock()
        loop, steps = QEventLoop(), []
        QTimer.singleShot(60, loop.quit)
        loop.exec()
        animation = ClockAnimation(widget, big="one step a picture")
        animation.setDuration(300)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.valueChanged.connect(lambda value: (steps.append(value), widget.update()))
        animation.finished.connect(loop.quit)
        Slow.pictures = 0
        clock.seen.clear()
        animation.start()
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.assertEqual(steps[-1], 1.0)
        self.assertGreater(Slow.pictures, 4)
        self.assertLessEqual(len(steps), Slow.pictures + 3, "the first, the last and the one the end sends may share one")

    def test_a_step_that_nothing_draws_holds_the_motion_for_a_moment_only(self):
        clock = frame_clock.FrameClock()
        clock._drawing_since = clock.now() - frame_clock.PICTURE_WAIT_MS - 1
        clock.tick()
        self.assertIsNone(clock._drawing_since)


if __name__ == "__main__":
    unittest.main()
