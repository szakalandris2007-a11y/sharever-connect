"""Sharever Connect test suite; `python -m unittest` from the repository root runs it."""

import os

# The Games and News feed never goes to the network from tests.
os.environ.setdefault("SHAREVER_FEED_FETCH", "0")

# Tests run inside python.exe: a real tray notification would reach Windows as "Python" (and the
# test fixtures' worlds, like "Island Crew", would show up on the developer's desktop). Record them
# instead; a test that checks one replaces showMessage on its own window.
SYSTEM_NOTIFICATIONS = []

try:
    from PySide6.QtWidgets import QSystemTrayIcon
except ImportError:  # pragma: no cover - the suite needs PySide6 anyway
    QSystemTrayIcon = None
else:
    def _recorded(self, title, body="", *args, **kwargs):
        SYSTEM_NOTIFICATIONS.append((title, body))

    QSystemTrayIcon.showMessage = _recorded

# Start on this PC asks first when free memory is low (a modal dialog). The test PC's own memory never
# decides a test: the check reads only memory a test hands it.
from sharever_connect import ark_hosting as _ark_hosting  # noqa: E402

_memory_precheck = _ark_hosting.memory_precheck
_ark_hosting.memory_precheck = lambda memory=None: _memory_precheck(memory) if memory is not None else None

# Tests never read this PC's real ARK install for the map check: no client found means "Can't check".
from sharever_connect import map_access as _map_access  # noqa: E402

_map_access.find_client = lambda: (None, None)
