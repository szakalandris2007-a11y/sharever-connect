"""Notification switches, setup-guide progress and auto-stop choices, kept in the preferences.

UiState holds the window's current Preferences and writes every change through the
PreferencesStore, so these values and the Settings switches share one file and can't overwrite
each other. When the preferences can't be saved (the stored file was unreadable, or the write
failed) a change still holds for this session.

PENDING lists UI switches whose preference the engine hasn't added yet. Until a Preferences field
of that name exists, the value holds for this session only; once it exists, it is saved like any other.
"""

from dataclasses import fields, replace

from ..local import AUTO_STOP_CHOICES, DEFAULTS, Preferences, StateError, valid_preference

__all__ = ["AUTO_STOP_CHOICES", "UiState"]

UI_KEYS = frozenset(DEFAULTS) - {"reduce_motion", "keep_in_tray"}
PENDING = {"auto_shutdown_pc": False}


class UiState:
    def __init__(self, store=None, preferences=None, *, writable=True):
        self.store = store
        self.preferences = preferences if preferences is not None else Preferences()
        self.writable = writable and store is not None
        self.session = dict(PENDING)   # pending keys the stored preferences can't hold yet

    def _stored(self, key):
        return key in UI_KEYS or (key in PENDING and key in {item.name for item in fields(self.preferences)})

    def get(self, key):
        if key not in UI_KEYS and key not in PENDING:
            raise KeyError(key)
        return getattr(self, key)

    def __getattr__(self, key):
        if key in UI_KEYS or (key in PENDING and hasattr(self.__dict__["preferences"], key)):
            return getattr(self.__dict__["preferences"], key)
        if key in PENDING:
            return self.__dict__["session"][key]
        raise AttributeError(key)

    def set(self, **changes):
        for key, value in changes.items():
            if key in UI_KEYS:
                valid = valid_preference(key, value)
            else:
                valid = key in PENDING and type(value) is type(PENDING[key])
            if not valid:
                raise ValueError(f"Invalid UI setting {key}")
        held = {key: value for key, value in changes.items() if not self._stored(key)}
        changes = {key: value for key, value in changes.items() if key not in held}
        moved = {key: value for key, value in held.items() if self.session.get(key) != value}
        self.session.update(held)
        if not changes:
            return bool(moved)
        updated = replace(self.preferences, **changes)
        if updated == self.preferences:
            return bool(moved)
        self.preferences = updated
        if self.writable:
            try:
                self.store.save(updated)
            except StateError:
                pass
        return True
