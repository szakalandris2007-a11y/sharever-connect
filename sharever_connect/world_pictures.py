"""World pictures (round 2, step 9): which emblem a world wears, chosen per PC.

sharever.app doesn't store a world picture yet, so the choice lives in this PC's preferences
(``world_pictures``: world id -> emblem name). Every world starts as the rex. When the site gains a
picture field, the site's picture wins (``site`` in ``get``)."""

import uuid

from PySide6.QtCore import QObject, Signal

from .local import PICTURE_KEY_MAX, PICTURE_NAMES, PICTURES_LIMIT, valid_preference

PICTURES = (
    ("rex", "T-rex"),
    ("bronto", "Brontosaurus"),
    ("para", "Parasaurolophus"),
    ("raptor", "Raptor"),
    ("mega", "Megalodon"),
)
NAMES = dict(PICTURES)
DEFAULT = "rex"
LIMIT = PICTURES_LIMIT      # worlds remembered at most: the preferences file stays small
KEY_MAX = PICTURE_KEY_MAX


def picture_key(key):
    """One id per world, whichever form it comes in: a sharever.app world id (with or without dashes),
    a Worlds card key (("web", id) or ("local", key)), or a world key made on this PC."""
    if isinstance(key, tuple) and len(key) == 2:
        key = key[1]
    if key is None:
        return None
    text = str(key).strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return text.lower()[:KEY_MAX]


assert tuple(NAMES) == PICTURE_NAMES


def valid(value):
    return valid_preference("world_pictures", value)


class WorldPictures(QObject):
    """The choices, read from and written to the preferences through ``ui`` (views.ui_state.UiState)."""

    changed = Signal(str)   # the world's picture key

    def __init__(self, ui, parent=None):
        super().__init__(parent)
        self.ui = ui

    def chosen(self):
        try:
            value = self.ui.world_pictures
        except (AttributeError, KeyError):
            return {}
        return value if valid(value) else {}

    def get(self, key, site=None):
        if site in NAMES:   # the world's own picture on sharever.app, once the site has one
            return site
        return self.chosen().get(picture_key(key), DEFAULT)

    def set(self, key, name):
        key = picture_key(key)
        if key is None or name not in NAMES:
            raise ValueError(name)
        chosen = dict(self.chosen())
        if chosen.get(key, DEFAULT) == name:
            return False
        if name == DEFAULT:
            chosen.pop(key, None)   # the default needs no entry
        else:
            chosen.pop(key, None)
            chosen[key] = name      # newest last: the oldest go first past LIMIT
            while len(chosen) > LIMIT:
                chosen.pop(next(iter(chosen)))
        self.ui.set(world_pictures=chosen)
        self.changed.emit(key)
        return True

    def prune(self, existing):
        """Forget the worlds that no longer exist. ``existing``: every world id or key there is now."""
        keep = {picture_key(key) for key in existing} - {None}
        chosen = self.chosen()
        left = {key: name for key, name in chosen.items() if key in keep}
        if len(left) != len(chosen):
            self.ui.set(world_pictures=left)
            for key in set(chosen) - set(left):
                self.changed.emit(key)
            return True
        return False
