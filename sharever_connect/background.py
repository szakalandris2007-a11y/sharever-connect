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

import atexit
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
_handing = threading.RLock()   # held while a thread hands its result over
_closed = False


def close():
    """No thread hands anything over from here on. When the program ends, Qt goes away while reads may still run, and
    a signal sent then crashes the process (seen on Linux with the machine under load, 25 Dec)."""
    global _closed
    with _handing:
        _closed = True


atexit.register(close)          # before Python and Qt are taken apart


def _hand(signal, value):
    with _handing:
        if not _closed:
            signal.emit(value)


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
            _hand(relay.failed, error)   # on the UI thread: a read asked for meanwhile still runs
            return
        _hand(relay.arrived, result)

    threading.Thread(target=run, name=f"read-{key}", daemon=True).start()
    return True


class NewestRead:
    """Reads where only the newest one matters: a search. A new one starts at once beside an older one still on its
    way (``read_later`` runs one read per key, so a slow old search held up the new one), and an answer is handed
    over only while nothing newer was asked for: a late answer to an old search never replaces a newer one.

    At most MOST run at once; with that many out, the newest waits for the first of them to come back, and the ones
    asked for before it are never sent. ``drop`` forgets every read out: nothing of it is shown any more."""

    MOST = 3

    def __init__(self, owner, key):
        self.owner, self.key = owner, key
        self.serial = self.out = 0
        self.waiting = None

    def ask(self, work, done, later=None, ended=None):
        """``done(work())`` on the UI thread, unless a newer read is asked for meanwhile. ``later``: read_later as
        the caller's module knows it. ``ended()``: this read came back, wanted or not."""
        self.serial += 1
        self.waiting = None
        call = (self.serial, work, done, later or read_later, ended)
        if self.out >= self.MOST:
            self.waiting = call
        else:
            self._start(*call)

    def drop(self):
        self.serial += 1
        self.waiting = None

    def _start(self, serial, work, done, later, ended):
        self.out += 1

        def guarded():
            try:
                return True, work()
            except Exception as error:   # noqa: BLE001 - it must come back, or the reads out never go down
                log.info("A background read (%s) failed: %s", self.key, type(error).__name__)
                return False, None

        def back(answer):
            self.out -= 1
            if ended is not None:
                ended()
            waiting, self.waiting = self.waiting, None
            if waiting is not None:
                self._start(*waiting)
            fine, result = answer
            if fine and serial == self.serial:
                done(result)

        later(self.owner, f"{self.key} {serial}", guarded, back)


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
