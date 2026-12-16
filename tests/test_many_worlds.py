"""The plan's world counts (redesign phase 7): 0, 1, 10 and 120 worlds lay out without problems, and a sync that
changes nothing stays cheap however many rows there are."""
import time

from sharever_connect.views.common import WORLDS
from tests import test_layout_048
from tests.test_layout_048 import FRESH, ROWS

STOPPED = {**FRESH, **test_layout_048.CREW, "status": "stopped"}


def many(count):
    return [{**STOPPED, "worldId": f"22222222-0000-4000-8000-{n:012d}", "name": f"World {n}"} for n in range(count)]


class ManyWorldsTests(test_layout_048.Scenes):
    def test_zero_one_ten_and_120_worlds_fit(self):
        for rows in ([], ROWS[:1], ROWS, many(120)):
            window, view = self.worlds_window(rows)
            window.guide.close_guide()
            found = []
            sizes = ((1920, 1080),) if len(rows) > 20 else ((820, 560), (1920, 1080))   # 120 rows: once, to save time
            for width, height in sizes:
                self.at(window, width, height, WORLDS)
                view.signature = None
                view.refresh()
                self.pump()
                found += self.problems(view, window, f"{len(rows)} worlds @{width}")
            self.assertEqual(found, [], "\n".join(dict.fromkeys(found)))
            # with no sharever.app worlds the list still shows this PC's own (the fixture has some)
            self.assertTrue(view.list_card.isVisibleTo(view))
            window.hide()

    def test_a_quiet_sync_of_120_rows_is_cheap(self):
        window, view = self.worlds_window(many(120))
        window.guide.close_guide()
        self.at(window, 1280, 820, WORLDS)
        view.signature = None
        view.refresh()
        self.pump()
        took = []
        for _ in range(5):
            started = time.perf_counter()
            view.web_changed()
            view.refresh()
            took.append(time.perf_counter() - started)
        self.assertEqual(view.rows_built, 0)                # nothing rebuilt
        self.assertLess(sorted(took)[2], 0.05, took)         # median under the 50 ms stall mark
