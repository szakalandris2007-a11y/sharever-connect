"""Slow reads off the UI thread (20 Dec, the owner: pages jumped while they moved).

``read_later(owner, key, work, done)`` runs ``work()`` on a short-lived thread and hands its result to
``done(result)`` on the UI thread, once nothing moves (frame_clock.when_idle), and only while ``owner`` still
exists. One read per (owner, key) at a time: asking again while one runs asks for one more read after it (with
the newest ``work`` and ``done``), so a burst of changes costs at most two reads, and only the newest result is
shown when both arrive inside one motion. A read that fails is logged by kind only and goes to ``failed(error)``
when given (on the UI thread, while ``owner`` exists), so a caller that shows a spinner always hears back; without
``failed`` it hands over nothing (what is shown stays).

``moving()`` says whether an animation runs now, for the timers that can wait a beat.
"""

import logging
import threading

import shiboken6
from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class _Relay(QObject):
    arrived = Signal(object)
    failed = Signal(object)


_running = {}   # (id(owner), key) -> [relay, (work, done) asked for after it, or None]
_lock = threading.Lock()


def read_later(owner, key, work, done, failed=None):
    slot = (id(owner), key)
    with _lock:
        if slot in _running:
            _running[slot][1] = (work, done, failed)
            return False
        relay = _Relay()
        _running[slot] = [relay, None]

    def arrived(result):
        from .frame_clock import when_idle
        with _lock:
            again = _running.pop(slot, (None, None))[1]
        if shiboken6.isValid(owner):
            when_idle(("read_later",) + slot, lambda: shiboken6.isValid(owner) and done(result))
            if again is not None:
                read_later(owner, key, *again)
        relay.deleteLater()

    def went_wrong(error):
        from .frame_clock import when_idle
        with _lock:
            again = _running.pop(slot, (None, None))[1]
        if shiboken6.isValid(owner):
            if failed is not None:
                when_idle(("read_later",) + slot, lambda: shiboken6.isValid(owner) and failed(error))
            if again is not None:
                read_later(owner, key, *again)
        relay.deleteLater()

    relay.arrived.connect(arrived)
    relay.failed.connect(went_wrong)

    def run():
        try:
            result = work()
        except Exception as error:   # noqa: BLE001 - a failed read leaves what is shown
            log.info("A background read (%s) failed: %s", key, type(error).__name__)
            relay.failed.emit(error)   # on the UI thread: a read asked for meanwhile still runs
            return
        relay.arrived.emit(result)

    threading.Thread(target=run, name=f"read-{key}", daemon=True).start()
    return True


def moving():
    """True while an animation runs (a fold, a slide, a fade)."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return False
    from .frame_clock import clock
    return bool(clock().running)


class Patience:
    """For a timer that can wait while something moves: ``wait()`` is True while an animation runs, at most
    ``most`` times in a row, so a motion that never ends never stops the work."""

    def __init__(self, most=4):
        self.most = most
        self.waited = 0

    def wait(self):
        if moving() and self.waited < self.most:
            self.waited += 1
            return True
        self.waited = 0
        return False
