"""Worlds keeps its rows (redesign phase 2): a sharever.app sync builds again only the rows whose world changed.

Before, every sync threw all rows away and built them again (about 80 ms for ten worlds, offscreen), which is
where clicks got lost and the list flickered."""
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QLabel

from sharever_connect.views.common import WORLDS
from tests import test_layout_048


class RowsKeptTests(test_layout_048.Scenes):
    def listed(self):
        window, view = self.worlds_window()
        self.at(window, 1280, 820, WORLDS)
        view.signature = None
        view.refresh()
        self.pump()
        return window, view

    def rows(self, view):
        return [view.list_layout.itemAt(i).widget() for i in range(view.list_layout.count())]

    def sync(self, view):
        view.web_changed()   # what a finished sharever.app sync calls
        view.refresh()
        self.pump()

    def test_a_sync_with_nothing_new_keeps_every_row(self):
        window, view = self.listed()
        before = [id(row) for row in self.rows(view)]
        self.sync(view)
        self.assertEqual([id(row) for row in self.rows(view)], before)
        self.assertEqual(view.rows_built, 0)

    def test_a_changed_world_rebuilds_only_its_row(self):
        window, view = self.listed()
        before = self.rows(view)
        worlds = view.web.worlds
        index = next(i for i, w in enumerate(worlds) if w.get("name") == "Valguero Long Name Server For The Whole Crew")
        changed = dict(worlds[index])
        changed["name"] = "Valguero Renamed"
        worlds[index] = changed
        self.sync(view)
        after = self.rows(view)
        self.assertEqual(len(after), len(before))
        self.assertEqual(view.rows_built, 1)
        self.assertEqual(sum(1 for a, b in zip(before, after) if a is not b), 1)
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        texts = [QLabel.text(item) for item in view.findChildren(QLabel) if item.isVisibleTo(view)]
        self.assertIn("Valguero Renamed", texts)
        self.assertNotIn("Valguero Long Name Server For The Whole Crew", texts)

    def test_a_forced_refresh_still_builds_every_row(self):
        window, view = self.listed()
        count = len(view.row_cache)
        view.signature = None   # something no signature holds changed (a ready copy, access settings …)
        view.refresh()
        self.pump()
        self.assertEqual(view.rows_built, count)

    def test_a_world_that_leaves_the_list_takes_its_row_with_it(self):
        window, view = self.listed()
        worlds = view.web.worlds
        gone = worlds.pop(0)
        self.sync(view)
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        texts = [QLabel.text(item) for item in view.findChildren(QLabel) if item.isVisibleTo(view)]
        self.assertNotIn(gone.get("name"), texts)
        rows = [row for row in self.rows(view) if row in {e[1] for e in view.row_cache.values()}]
        self.assertEqual(len(rows), len(view.row_cache))


class TimeWordsTests(test_layout_048.Scenes):
    def test_time_words_change_in_place_once_a_minute(self):
        from tests.test_layout_048 import CREW_LINES, world_id
        window, view = self.worlds_window()
        self.at(window, 1280, 820, WORLDS)
        target = world_id(6)
        said = {"text": "Latest save on this PC ✓ · 3 min ago"}
        window.ctx.crew.status.side_effect = lambda wid, *a, **k: said["text"] if wid == target else CREW_LINES.get(wid, "")
        view.signature = None
        view.refresh()
        self.pump()
        rows = [id(view.list_layout.itemAt(i).widget()) for i in range(view.list_layout.count())]
        self.assertTrue(view.times_timer.isActive())
        self.assertEqual(view.times_timer.interval(), 60_000)
        said["text"] = "Latest save on this PC ✓ · 4 min ago"
        view.times_timer.timeout.emit()
        self.pump()
        self.assertEqual([id(view.list_layout.itemAt(i).widget()) for i in range(view.list_layout.count())], rows)
        texts = [getattr(item, "words", None) or QLabel.text(item) for item in view.findChildren(QLabel)
                 if item.isVisibleTo(view)]
        self.assertTrue(any("4 min ago" in str(text) for text in texts), texts)


class OpenPageFollowsSyncTests(test_layout_048.Scenes):
    """build23 review: hosting's ``changed`` no longer comes on every poll, and a world page opened from Worlds
    kept its old card after a sharever.app sync (the old name, Start where it should say Join). Rows built again
    now hand the page its new card at once."""

    def test_an_open_world_page_follows_a_sync_without_a_hosting_change(self):
        from sharever_connect.views.common import HOSTING
        window, view = RowsKeptTests.listed(self)
        worlds = view.web.worlds
        index = next(i for i, w in enumerate(worlds) if w.get("name") == "Valguero Long Name Server For The Whole Crew")
        key = ("web", worlds[index]["worldId"])
        self.assertIn(key, view.rows_by_key())
        view.select(key)
        self.pump()
        page = window.views[HOSTING]
        self.assertEqual(page.title.text(), "Valguero Long Name Server For The Whole Crew")
        heard = []
        window.ctx.hosting.changed.connect(lambda: heard.append(1))
        changed = dict(worlds[index])
        changed["name"] = "Valguero Renamed"
        worlds[index] = changed
        view.web_changed()
        view.refresh()
        self.pump()
        self.assertEqual(heard, [], "no hosting change came")
        self.assertIs(page.card, view.rows_by_key()[key])
        self.assertEqual(page.title.text(), "Valguero Renamed")

    def test_a_page_whose_card_stayed_is_not_filled_again(self):
        from sharever_connect.views.common import HOSTING
        window, view = RowsKeptTests.listed(self)
        worlds = view.web.worlds
        index = next(i for i, w in enumerate(worlds) if w.get("name") == "Valguero Long Name Server For The Whole Crew")
        key = ("web", worlds[index]["worldId"])
        view.select(key)
        self.pump()
        page = window.views[HOSTING]
        filled = []
        real = page.fill
        page.fill = lambda: (filled.append(1), real())
        other = next(i for i, w in enumerate(worlds) if i != index)
        renamed = dict(worlds[other])
        renamed["name"] = "Someone Else's World"
        worlds[other] = renamed
        view.web_changed()
        view.refresh()
        self.pump()
        self.assertEqual(view.rows_built, 1)
        self.assertEqual(filled, [], "only the page of the rebuilt card is filled again")
