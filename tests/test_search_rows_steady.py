"""The top search's results while you type (build13, the owner's video): with the pointer resting on the first
result, typing "join" made that row flicker between its normal look and a broken, washed-out one. Rows that
stay in the results are the same widgets (the row under the pointer keeps its hover), the drop repaints once
with every row laid out, nothing in it is drawn through a graphics effect, and it is near-black."""
import time

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from sharever_connect.overlays import ElidedLabel, Result
from tests import test_ui


class SearchRowsTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def settle(self, seconds=0.2):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    def window(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(1600, 1000)
        window.show()
        self.addCleanup(window.hide)
        self.settle()
        return window

    def test_typing_keeps_the_rows_that_stay_and_lays_them_out_before_they_show(self):
        window = self.window()
        drop = window.open_search()
        seen = {}
        painted_half = []
        for text in ("j", "jo", "joi", "join"):
            window.search_field.setText(text)
            # Straight after the key, before Qt gets round to anything: what would show is already laid out.
            for result in drop.findChildren(Result):
                if not result.isVisibleTo(drop):
                    continue
                if result.width() < 100:
                    painted_half.append((text, result.title_text, result.width()))
                for words in result.findChildren(ElidedLabel):
                    if words.width() <= 0:
                        painted_half.append((text, words.full, words.width()))
            self.settle(0.05)
            for result in drop.results:
                key = (result.title_text, result.line_text, result.tag_text)
                if key in seen:
                    self.assertIs(seen[key], result, f"{result.title_text!r} was built again at {text!r}")
                seen[key] = result
            self.assertTrue(drop.updatesEnabled())
        self.assertEqual(painted_half, [], "a row could show before it was laid out")
        self.assertTrue(drop.results, "results for join")
        first = drop.results[0]
        self.assertFalse(first.findChildren(ElidedLabel)[0].text().endswith("…"), "the first title fits whole")
        for widget in [drop] + drop.findChildren(QWidget):
            self.assertIsNone(widget.graphicsEffect(), f"{widget.objectName()} drawn through an effect")

    def test_the_same_query_again_rebuilds_nothing(self):
        window = self.window()
        drop = window.open_search()
        window.search_field.setText("join")
        self.settle(0.05)
        before = list(drop.results)
        drop.update_results("join")
        self.assertEqual([id(r) for r in drop.results], [id(r) for r in before])

    def test_the_drop_is_near_black(self):
        window = self.window()
        drop = window.open_search()
        window.search_field.setText("join")
        self.settle(0.1)
        picture = drop.grab().toImage()
        colour = QColor(picture.pixel(picture.width() // 2, picture.height() - 4))
        self.assertLessEqual(max(colour.red(), colour.green(), colour.blue()), 26, colour.name())
        self.assertLessEqual(colour.red() - colour.blue(), 4, f"{colour.name()} is not brownish")
