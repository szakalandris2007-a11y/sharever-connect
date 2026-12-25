"""Shut down after auto-stop: the placeholder preference, the engine adapter and the countdown."""

import unittest
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from sharever_connect.local import Preferences, PreferencesStore
from sharever_connect.views import shutdown
from sharever_connect.views.shutdown import ShutdownAdapter, ShutdownCountdown, ShutdownUi
from sharever_connect.views.ui_state import UiState


class Engine(QObject):
    """The engine names the adapter looks for, all present."""

    shutdown_pending = Signal(int)
    shutdown_cancelled = Signal()

    def __init__(self, cancel_ok=True):
        super().__init__()
        self.cancel_ok = cancel_ok
        self.cancels = 0

    def cancel_shutdown(self):
        self.cancels += 1
        return self.cancel_ok


@dataclass(frozen=True)
class FuturePreferences(Preferences):
    """Preferences once the engine adds the field."""

    auto_shutdown_pc: bool = False


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)


class PreferenceTests(Base):
    def test_off_by_default_and_readable_with_getattr(self):
        ui = UiState()
        self.assertFalse(shutdown.enabled(ui))
        self.assertFalse(shutdown.enabled(None))
        self.assertFalse(ui.get("auto_shutdown_pc"))
        with self.assertRaises(ValueError):
            ui.set(auto_shutdown_pc="yes")

    def test_held_for_the_session_until_the_engine_stores_it(self):
        with TemporaryDirectory() as folder:
            store = PreferencesStore(Path(folder) / "preferences.json")
            ui = UiState(store, store.load())
            self.assertTrue(ui.set(auto_shutdown_pc=True))
            self.assertFalse(ui.set(auto_shutdown_pc=True))
            self.assertTrue(shutdown.enabled(ui))
            ui.set(auto_stop=True)            # other preferences still save normally beside it
            self.assertTrue(store.load().auto_stop)

    def test_persists_through_the_store_once_preferences_have_the_field(self):
        store = MagicMock()
        ui = UiState(store, FuturePreferences())
        shutdown.set_enabled(ui, True)
        saved = store.save.call_args[0][0]
        self.assertTrue(saved.auto_shutdown_pc)
        again = UiState(store, saved)
        self.assertTrue(shutdown.enabled(again))


class AdapterTests(Base):
    def test_forwards_engine_signals_and_cancel(self):
        engine = Engine()
        adapter = ShutdownAdapter(engine)
        pending, cancelled = [], []
        adapter.shutdown_pending.connect(pending.append)
        adapter.shutdown_cancelled.connect(lambda: cancelled.append(True))
        engine.shutdown_pending.emit(60)
        self.assertEqual(pending, [60])
        self.assertTrue(adapter.cancel())
        self.assertEqual(engine.cancels, 1)
        self.assertEqual(cancelled, [True])

    def test_without_engine_names_nothing_happens(self):
        adapter = ShutdownAdapter(object())
        pending = []
        adapter.shutdown_pending.connect(pending.append)
        self.assertFalse(hasattr(adapter, "schedule"))   # the engine decides when; the UI never asks
        self.assertTrue(adapter.cancel())   # nothing to cancel is not an error
        self.assertEqual(pending, [])

    def test_a_cancel_error_is_not_a_cancel(self):
        engine = MagicMock(spec=["cancel_shutdown"])
        engine.cancel_shutdown.side_effect = OSError("no privilege")
        self.assertFalse(ShutdownAdapter(engine).cancel())


class CountdownTests(Base):
    def make(self, engine=None):
        engine = engine or Engine()
        adapter = ShutdownAdapter(engine)
        ui = ShutdownUi(None, adapter)   # no main window in these tests
        self.addCleanup(lambda: ui.countdown and ui.countdown.close_quietly())
        return engine, adapter, ui

    def test_pending_shows_the_countdown_and_it_ticks(self):
        engine, adapter, ui = self.make()
        engine.shutdown_pending.emit(60)
        countdown = ui.countdown
        self.assertTrue(countdown.isVisible())
        self.assertFalse(countdown.isModal())
        self.assertEqual(countdown.heading.text(), "Shutting down in 60 s")
        self.assertEqual(countdown.confirm_button.text(), "Cancel shutdown")
        countdown.tick()
        self.assertEqual(countdown.heading.text(), "Shutting down in 59 s")
        engine.shutdown_pending.emit(60)   # a second notice restarts the same window
        self.assertIs(ui.countdown, countdown)
        self.assertEqual(countdown.heading.text(), "Shutting down in 60 s")

    def test_cancel_shutdown_calls_the_engine_and_closes(self):
        engine, adapter, ui = self.make()
        engine.shutdown_pending.emit(60)
        ui.countdown.confirm_button.click()
        self.assertEqual(engine.cancels, 1)
        self.assertFalse(ui.countdown.isVisible())
        self.assertFalse(ui.countdown.timer.isActive())

    def test_esc_also_cancels(self):
        engine, adapter, ui = self.make()
        engine.shutdown_pending.emit(30)
        ui.countdown.reject()
        self.assertEqual(engine.cancels, 1)
        self.assertFalse(ui.countdown.isVisible())

    def test_engine_cancel_closes_the_window(self):
        engine, adapter, ui = self.make()
        engine.shutdown_pending.emit(60)
        engine.shutdown_cancelled.emit()
        self.assertFalse(ui.countdown.isVisible())
        self.assertEqual(engine.cancels, 0)

    def test_the_window_closes_even_when_the_cancel_breaks(self):
        engine, adapter, ui = self.make(Engine(cancel_ok=False))
        for close in ("button", "esc"):
            with self.subTest(close):
                engine.shutdown_pending.emit(60)
                ui.countdown.confirm_button.click() if close == "button" else ui.countdown.reject()
                self.assertFalse(ui.countdown.isVisible())

    def test_countdown_stops_at_zero(self):
        adapter = ShutdownAdapter(Engine())
        countdown = ShutdownCountdown(None, adapter, 2)
        self.addCleanup(countdown.close_quietly)
        countdown.tick()
        countdown.tick()
        countdown.tick()
        self.assertEqual(countdown.left, 0)
        self.assertFalse(countdown.timer.isActive())


if __name__ == "__main__":
    unittest.main()
