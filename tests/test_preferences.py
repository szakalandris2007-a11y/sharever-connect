"""Preferences document, the one-time connect-ui.json migration and UiState. No Qt needed."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sharever_connect.local import Preferences, PreferencesStore, StateError
from sharever_connect.views.ui_state import UiState


def legacy_document(**values):
    return json.dumps({"version": 1, "values": values})


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.store = PreferencesStore(self.folder / "preferences.json")
        self.legacy = self.folder / "connect-ui.json"

    def stored(self):
        return json.loads(self.store.path.read_text(encoding="utf-8"))["preferences"]

    def test_ui_values_round_trip_in_preferences(self):
        changed = Preferences(keep_in_tray=False, notifications=False, guide_step=4, auto_stop=True,
                              auto_stop_minutes=120, idle_world="island", idle_since=1_700_000_000.5)
        self.store.save(changed)
        self.assertEqual(PreferencesStore(self.store.path).load(), changed)
        self.assertFalse(self.legacy.exists())

    def test_missing_files_give_defaults_and_write_nothing(self):
        self.assertEqual(self.store.load(), Preferences())
        self.assertFalse(self.store.path.exists())

    def test_older_preferences_without_ui_values_still_load(self):
        self.store.path.write_text('{"version":1,"preferences":{"reduce_motion":true,"keep_in_tray":false}}')
        self.assertEqual(self.store.load(), Preferences(reduce_motion=True, keep_in_tray=False))

    def test_unknown_keys_are_ignored_and_invalid_ui_values_are_refused(self):
        self.store.path.write_text('{"version":1,"preferences":{"later_setting":3}}')
        self.assertEqual(self.store.load(), Preferences())
        for values in ({"auto_stop_minutes": 45}, {"guide_step": -1}, {"idle_world": ""}, {"idle_since": 0},
                       {"notifications": 1}, {"auto_stop_minutes": True}):
            with self.subTest(values=values):
                data = json.dumps({"version": 1, "preferences": values}).encode()
                self.store.path.write_bytes(data)
                with self.assertRaises(StateError):
                    self.store.load()
                self.assertEqual(self.store.path.read_bytes(), data)

    def test_migrates_connect_ui_once_and_removes_it(self):
        self.store.path.write_text('{"version":1,"preferences":{"reduce_motion":true,"keep_in_tray":true}}')
        self.legacy.write_text(legacy_document(notifications=False, guide_step=3, guide_closed=True, hosted=True,
                                               auto_stop=True, auto_stop_minutes=60, idle_world="island",
                                               idle_since=1_700_000_000, keep_in_tray=False, unknown=1))
        loaded = self.store.load()
        expected = Preferences(reduce_motion=True, notifications=False, guide_step=3, guide_closed=True, hosted=True,
                               auto_stop=True, auto_stop_minutes=60, idle_world="island", idle_since=1_700_000_000)
        self.assertEqual(loaded, expected)  # keep_in_tray is never taken from the old file
        self.assertFalse(self.legacy.exists())
        self.assertEqual(self.stored()["auto_stop_minutes"], 60)
        self.assertNotIn("unknown", self.stored())
        self.assertEqual(PreferencesStore(self.store.path).load(), expected)

    def test_migrates_when_preferences_file_is_missing(self):
        self.legacy.write_text(legacy_document(welcomed=True, invited=True))
        self.assertEqual(self.store.load(), Preferences(welcomed=True, invited=True))
        self.assertTrue(self.store.path.exists())
        self.assertFalse(self.legacy.exists())

    def test_values_already_in_preferences_win_over_a_leftover_old_file(self):
        self.store.path.write_text('{"version":1,"preferences":{"guide_step":5}}')
        self.legacy.write_text(legacy_document(guide_step=1, setup_hidden=True))
        loaded = self.store.load()
        self.assertEqual(loaded.guide_step, 5)
        self.assertTrue(loaded.setup_hidden)  # absent from preferences, so taken from the old file
        self.assertFalse(self.legacy.exists())
        # A full document (any save writes every value) ignores an old file that reappears.
        self.legacy.write_text(legacy_document(setup_hidden=False, welcomed=True))
        self.assertEqual(self.store.load(), loaded)
        self.assertFalse(self.legacy.exists())

    def test_invalid_old_values_are_dropped_with_the_file(self):
        for content in ("{", legacy_document(auto_stop_minutes=45, guide_step="2"), '{"version":2,"values":{}}'):
            with self.subTest(content=content):
                self.legacy.write_text(content)
                self.assertEqual(self.store.load(), Preferences())
                self.assertFalse(self.legacy.exists())

    def test_failed_migration_write_keeps_the_old_file_for_next_time(self):
        self.legacy.write_text(legacy_document(notify_players=False))
        with patch.object(self.store, "save", side_effect=StateError):
            self.assertFalse(self.store.load().notify_players)
        self.assertTrue(self.legacy.exists())
        self.assertFalse(self.store.load().notify_players)
        self.assertFalse(self.legacy.exists())

    def test_unreadable_preferences_leave_the_old_file_alone(self):
        self.store.path.write_text("{")
        self.legacy.write_text(legacy_document(welcomed=True))
        with self.assertRaises(StateError):
            self.store.load()
        self.assertTrue(self.legacy.exists())
        self.assertEqual(self.store.path.read_text(), "{")

    def test_news_state_round_trips_and_is_checked(self):
        news = Preferences(news_seen=("a", "b"), news_known=("a", "b", "c"))
        self.store.save(news)
        self.assertEqual(self.stored()["news_known"], ["a", "b", "c"])
        self.assertEqual(PreferencesStore(self.store.path).load(), news)
        self.assertIsNone(Preferences().news_known)  # no feed seen yet: the first one is a baseline
        for values in ({"news_seen": ["Bad Id"]}, {"news_seen": None}, {"news_known": "abc"},
                       {"news_known": ["x"] * 201}):
            with self.subTest(values=values):
                self.store.path.write_text(json.dumps({"version": 1, "preferences": values}))
                with self.assertRaises(StateError):
                    self.store.load()

    def test_migrates_connect_news_once_with_connect_ui(self):
        news = self.folder / "connect-news.json"
        news.write_text(json.dumps({"version": 1, "seen": ["b", "a", "a", "Not valid"], "known": ["c", "a"]}))
        self.legacy.write_text(legacy_document(welcomed=True))
        loaded = self.store.load()
        self.assertEqual(loaded, Preferences(welcomed=True, news_seen=("a", "b"), news_known=("a", "c")))
        self.assertFalse(news.exists())
        self.assertFalse(self.legacy.exists())
        self.assertEqual(PreferencesStore(self.store.path).load(), loaded)

    def test_news_migration_keeps_the_baseline_and_preferences_win(self):
        news = self.folder / "connect-news.json"
        news.write_text('{"version":1,"seen":[],"known":[]}')
        self.assertEqual(self.store.load().news_known, ())  # a feed was seen, even an empty one
        self.store.path.write_text('{"version":1,"preferences":{"news_seen":["z"]}}')
        news.write_text('{"version":1,"seen":["y"],"known":["y"]}')
        loaded = self.store.load()
        self.assertEqual((loaded.news_seen, loaded.news_known), (("z",), ("y",)))
        for content in ("{", '{"version":2,"seen":["a"]}'):
            with self.subTest(content=content):
                self.store.path.unlink()
                news.write_text(content)
                self.assertEqual(self.store.load(), Preferences())
                self.assertFalse(news.exists())

    def test_failed_news_migration_keeps_the_old_file(self):
        news = self.folder / "connect-news.json"
        news.write_text('{"version":1,"seen":["a"],"known":["a"]}')
        with patch.object(self.store, "save", side_effect=StateError):
            self.assertEqual(self.store.load().news_seen, ("a",))
        self.assertTrue(news.exists())


class UiStateTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.store = PreferencesStore(self.folder / "preferences.json")

    def test_changes_are_saved_with_the_other_preferences(self):
        ui = UiState(self.store, Preferences(reduce_motion=True))
        self.assertTrue(ui.set(auto_stop=True, auto_stop_minutes=15))
        self.assertFalse(ui.set(auto_stop=True))
        saved = self.store.load()
        self.assertTrue(saved.reduce_motion)
        self.assertTrue(saved.auto_stop)
        self.assertEqual(saved.auto_stop_minutes, 15)
        self.assertEqual(ui.auto_stop_minutes, 15)
        self.assertEqual(ui.get("auto_stop_minutes"), 15)

    def test_rejects_invalid_and_non_ui_values(self):
        ui = UiState(self.store)
        for change in ({"auto_stop_minutes": 45}, {"keep_in_tray": False}, {"nope": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                ui.set(**change)
        with self.assertRaises(AttributeError):
            ui.keep_in_tray
        self.assertFalse(self.store.path.exists())

    def test_unwritable_state_keeps_changes_for_the_session(self):
        self.store.path.write_text("{")
        ui = UiState(self.store, writable=False)
        ui.set(welcomed=True)
        self.assertTrue(ui.welcomed)
        self.assertEqual(self.store.path.read_text(), "{")
        failing = UiState(self.store)
        with patch.object(self.store, "save", side_effect=StateError):
            failing.set(hosted=True)
        self.assertTrue(failing.hosted)

    def test_in_memory_without_a_store(self):
        ui = UiState()
        ui.set(guide_step=2)
        self.assertEqual(ui.guide_step, 2)


if __name__ == "__main__":
    unittest.main()
