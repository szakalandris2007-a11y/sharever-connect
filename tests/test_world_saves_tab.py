"""The Saves tab (0.5.6): one timeline of the saves on this PC, older ones under the list, Crash protection's switch."""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from PySide6.QtWidgets import QLabel, QPushButton

from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.world_saves_tab import FIRST, NONE_LISTED, received, when_words, who_played
from sharever_connect.world_access import Access
from tests import test_ui
from tests.layout_fit import problems
from tests.test_go_back import fake


class WordsTests(unittest.TestCase):
    def test_when(self):
        now = datetime.now().astimezone().replace(hour=12, minute=0)
        utc = lambda when: when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        self.assertEqual(when_words(utc(now.replace(hour=9, minute=5)), now), "Today 09:05")
        self.assertEqual(when_words(utc(now - timedelta(days=1)), now), "Yesterday 12:00")
        old = now.replace(year=now.year - 1, month=3, day=2)
        self.assertEqual(when_words(utc(old), now), f"2 March {now.year - 1} 12:00")
        self.assertEqual(when_words("?"), "")

    def test_who_played(self):
        self.assertEqual([who_played(names) for names in (None, (), ("Anna",), ("A", "B", "C", "D"))],
                         ["", "", "Anna", "A, B and 2 more"])


class SavesTabTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def tab(self, items, size=(1360, 900)):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(*size)
        window.show()
        self.addCleanup(window.hide)
        self.hosting.snapshots.return_value = items
        self.access = Access("", 10)
        self.hosting.world_access = lambda _world: self.access
        self.hosting.set_world_access = lambda _world, access: setattr(self, "access", access)
        window.open_view(WORLDS)
        window.views[WORLDS].select(("local", "island"))
        page = window.views[HOSTING]
        page.show_tab("saves")
        page.fill()
        test_ui.settle_reads(self.app)
        for _ in range(5):
            self.app.processEvents()
        return page

    def saves(self, count):
        now = datetime.now(timezone.utc)
        return [fake(count - n, "automatic", now - timedelta(hours=n)) for n in range(count)]

    def texts(self, page):
        return [w.text() for w in page.saves.findChildren(QLabel) if w.isVisibleTo(page.saves)]

    def test_the_older_ones_open_under_the_list_and_everything_fits(self):
        for size in ((1360, 900), (900, 640)):
            page = self.tab(self.saves(FIRST + 3), size)
            self.assertEqual(len(page.restores), FIRST)
            self.assertEqual(self.texts(page).count("Newest"), 1)
            self.assertEqual(problems(page.saves), [], f"at {size}")
            page.saves_tab.fold.click()
            self.assertEqual(len(page.restores), FIRST + 3)
            self.assertEqual(page.saves_tab.fold.text(), "Show fewer")
            page.saves_tab.fold.click()
            self.assertEqual(len(page.restores), FIRST)

    def test_no_saves_yet(self):
        page = self.tab([])
        self.assertIn(NONE_LISTED[0], self.texts(page))
        self.assertEqual(page.restores, [])
        self.assertTrue(page.saves_tab.more.isHidden())

    def test_crash_protection_counts_at_once_and_goes_back_when_it_cant(self):
        page = self.tab(self.saves(2))
        switch = page.saves_tab.protection
        self.assertTrue(switch.isChecked())
        switch.click()
        self.assertFalse(self.access.crash_protection)

        def broken(_world, _access):
            raise OSError
        self.hosting.set_world_access = broken
        switch.click()
        self.assertFalse(switch.isChecked(), "what it still is")

    def test_cleaning_up_asks_first(self):
        from unittest.mock import Mock, patch
        page = self.tab(self.saves(4))
        self.hosting.tidy_backups = Mock(return_value=True)
        self.assertFalse(page.saves_tab.more.isHidden())
        with patch("sharever_connect.views.world_saves_tab.confirm", return_value=False):
            page.saves_tab.clean_up()
        self.hosting.tidy_backups.assert_not_called()
        with patch("sharever_connect.views.world_saves_tab.confirm", return_value=True):
            page.saves_tab.clean_up()
        self.hosting.tidy_backups.assert_called_once_with("island")


class ReceivedTests(unittest.TestCase):
    """25 Dec, the owner: "Connect says the newest save came, why isn't it here?" The tab read this PC's own saves only."""

    WORLD = "6f1c3f8e-0000-4000-8000-000000000001"

    def crew(self, saved, epoch=2, hosts=False):
        return SimpleNamespace(hosts=lambda _id: hosts, copy_for=lambda _id: saved and {
            "savedAt": saved, "hostEpoch": epoch, "size": 36_579_164})

    def test_a_newer_save_from_another_pc(self):
        mine = [fake(69, "pre-stop", datetime(2026, 12, 25, 1, 15, tzinfo=timezone.utc))]
        found = received(self.crew("2026-12-25T15:11:17Z"), self.WORLD, mine, 1)
        self.assertEqual((found.created_at, found.size_bytes), ("2026-12-25T15:11:17Z", 36_579_164))
        self.assertIsNotNone(received(self.crew("2026-12-25T15:11:17Z"), self.WORLD, [], None), "no save of its own yet")
        self.assertIsNotNone(received(self.crew("2026-12-24T15:11:17Z"), self.WORLD, mine, 1),
                             "a later host's save is newer, whatever its clock says")

    def test_not_one_that_is_older_or_in_place_already(self):
        at = datetime(2026, 12, 25, 1, 15, tzinfo=timezone.utc)
        mine = [fake(69, "pre-stop", at)]
        self.assertIsNone(received(self.crew("2026-12-24T15:11:17Z"), self.WORLD, mine, None))
        self.assertIsNone(received(self.crew(mine[0].created_at), self.WORLD, mine, 1), "started from it")
        self.assertIsNone(received(self.crew("2026-12-25T15:11:17Z", hosts=True), self.WORLD, mine, 2))
        self.assertIsNone(received(self.crew(None), self.WORLD, mine, 1))
        self.assertIsNone(received(None, self.WORLD, mine, 1))
        self.assertIsNone(received(self.crew("nonsense"), self.WORLD, mine, None))


class ArrivedSaveTests(SavesTabTests):
    locals().update({n: None for n in dir(SavesTabTests) if n.startswith("test_")})

    def test_it_comes_to_the_top_while_the_tab_is_open(self):
        page = self.tab(self.saves(3))
        tab, now = page.saves_tab, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        steps = {}
        copy = {"savedAt": now, "hostEpoch": 2, "size": 36_579_164}
        page.ctx.crew = SimpleNamespace(hosts=lambda _id: False, copy_for=lambda _id: copy if steps else None,
                                        log=SimpleNamespace(last=lambda _id: steps or None))
        tab.world_id = lambda: ReceivedTests.WORLD
        page.sync()
        test_ui.settle_reads(self.app)
        self.assertEqual(len(tab.items), 3)
        steps.update(step="ready", at="now")
        page.sync()
        test_ui.settle_reads(self.app)
        self.assertEqual(len(tab.items), 4)
        self.assertEqual(self.texts(page).count("Newest"), 1)
        first = tab.listing.itemAt(0).widget()
        words = [w.text() for w in first.findChildren(QLabel)]
        self.assertIn("Newest", words)
        self.assertIn("From another PC", words)
        self.assertEqual(first.findChildren(QPushButton), [], "Start goes on from it: nothing to go back to")
        self.assertEqual(len(page.restores), 3)
        self.assertEqual(problems(page.saves), [])
        reads = self.hosting.snapshots.call_count
        page.sync()
        self.assertEqual(self.hosting.snapshots.call_count, reads, "read again only when one arrives")

    def test_no_going_back_while_another_pcs_newer_save_waits(self):
        """A Start here goes on from the newer save (crew_hosting.start_here), so a save gone back to before it was
        dropped without a word. The rows say why instead, until this PC started from the newer one."""
        from sharever_connect.views.world_saves_tab import NEWER_FIRST
        page = self.tab(self.saves(3))
        tab, now = page.saves_tab, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.assertTrue(tab.restores and all(button.isEnabled() for button in tab.restores))
        copy = {"savedAt": now, "hostEpoch": 2, "size": 36_579_164}
        page.ctx.crew = SimpleNamespace(hosts=lambda _id: False, copy_for=lambda _id: copy,
                                        log=SimpleNamespace(last=lambda _id: None))
        tab.world_id = lambda: ReceivedTests.WORLD
        tab.load()
        test_ui.settle_reads(self.app)
        self.assertEqual(len(tab.items), 4)
        self.assertEqual(len(tab.restores), 3)
        self.assertFalse(any(button.isEnabled() for button in tab.restores))
        self.assertTrue(all(NEWER_FIRST in button.toolTip() for button in tab.restores))


if __name__ == "__main__":
    unittest.main()
