"""What happens between the end of the event loop and the end of the process, in a safe order.

First everything on the screen goes still and away (at once, so a quit looks like one even while a save is
finished below), then each part of Connect closes in turn. One part that can't close never keeps the others from
closing: the running save, Sharever Network's engine and the lock that lets Connect open again all come later.
"""

import logging

from PySide6.QtCore import QTimer

from .frame_clock import clock

log = logging.getLogger("sharever_connect.closing")


def step(name, action):
    try:
        action()
    except Exception as error:   # noqa: BLE001 - the parts after this one still have to close
        log.exception("Closing %s failed: %s (code X06)", name, type(error).__name__)


def hold_still(app):
    """The event loop has ended: no window shows, no motion runs and no timer is left waiting. The windows are
    hidden, not closed: closing is the player's act (it may ask, or put Connect in the tray)."""
    for window in app.topLevelWidgets():
        if window.isVisible():
            step("a window", window.hide)
    for animation in list(clock().running):
        step("a motion", animation.stop)
    for owner in [app, *app.topLevelWidgets()]:
        for timer in owner.findChildren(QTimer):
            timer.stop()


def close_down(app, parts):
    """``parts``: (name, close) pairs, closed in that order."""
    step("the screen", lambda: hold_still(app))
    for name, close in parts:
        step(name, close)
