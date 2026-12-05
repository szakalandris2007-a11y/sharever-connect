"""Notification switches, setup-guide progress and auto-stop choices, kept in the preferences.

UiState holds the window's current Preferences and writes every change through the
PreferencesStore, so these values and the Settings switches share one file and can't overwrite
each other. When the preferences can't be saved (the stored file was unreadable, or the write
failed) a change still holds for this session.
"""

from dataclasses import replace

from ..local import AUTO_STOP_CHOICES, DEFAULTS, Preferences, StateError, valid_preference

__all__ = ["AUTO_STOP_CHOICES", "UiState"]

UI_KEYS = frozenset(DEFAULTS) - {"reduce_motion", "keep_in_tray"}


class UiState:
    def __init__(self, store=None, preferences=None, *, writable=True):
        self.store = store
        self.preferences = preferences if preferences is not None else Preferences()
        self.writable = writable and store is not None

    def get(self, key):
        if key not in UI_KEYS:
            raise KeyError(key)
        return getattr(self.preferences, key)

    def __getattr__(self, key):
        if key in UI_KEYS:
            return getattr(self.__dict__["preferences"], key)
        raise AttributeError(key)

    def set(self, **changes):
        for key, value in changes.items():
            if key not in UI_KEYS or not valid_preference(key, value):
                raise ValueError(f"Invalid UI setting {key}")
        updated = replace(self.preferences, **changes)
        if updated == self.preferences:
            return False
        self.preferences = updated
        if self.writable:
            try:
                self.store.save(updated)
            except StateError:
                pass
        return True
