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
