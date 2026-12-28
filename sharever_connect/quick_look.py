"""Looks at a drive that never hold the window (27 Dec: a friend's slower PC, ARK on an external SSD).

Nearly every look at the server folder answers in well under a millisecond, so the pages simply ask. A drive that is
asleep, busy or just unplugged answers after 5 to 30 seconds, and Windows writes "Not responding" over a window that
waits for it. ``QuickLook.ask`` does the look on a thread and waits only a moment: with an answer by then nothing is
different from asking directly. Without one the pages get what was known before, and ``late`` says when the real
answer is there. While a look is out, nobody waits for that drive again.

``do_soon`` is the same for one action, like asking Windows to open Steam."""

import logging
import threading
import time

from PySide6.QtCore import QObject, Qt, QThread, Signal

log = logging.getLogger("sharever_connect.quick_look")

FIRST_WAIT = 0.25   # seconds the window waits for an answer it knows nothing about yet
NEXT_WAIT = 0.05    # and for one it can stand in for with the answer before
REST = 3.0          # a drive that answered late is asked again only this much later


class _Look:
    def __init__(self, work):
        self.work, self.answered = work, threading.Event()
        self.value = self.error = None

    def run(self):
        try:
            self.value = self.work()
        except Exception as error:   # noqa: BLE001 - the asker's default stands
            self.error = error
        self.answered.set()


class QuickLook(QObject):
    late = Signal(object)        # the key of a look whose answer came after its asker had gone on
    _came = Signal(object)

    def __init__(self, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.clock = clock
        self.known = {}          # key -> the last answer
        self.out = {}            # key -> the _Look that hasn't answered yet
        self.rest = {}           # key -> not asked again before this time
        self._came.connect(self._arrived, Qt.ConnectionType.QueuedConnection)

    def waiting(self, key):
        """True while the drive hasn't answered the look ``key`` yet."""
        return key in self.out

    def ask(self, key, work, default=None):
        """``work()``'s answer, or the one before (else ``default``) while it takes longer. On the UI thread."""
        if QThread.currentThread() is not self.thread():
            return work()   # a worker may wait
        before = self.known.get(key, default)
        if key in self.out or self.clock() < self.rest.get(key, 0.0):
            return before
        look = _Look(work)
        gone_on = threading.Event()
        handing = threading.Lock()

        def run():
            look.run()
            with handing:
                late = gone_on.is_set()
            if late:
                from .background import _hand
                try:
                    _hand(self._came, (key, look))
                except RuntimeError:   # the window went meanwhile
                    pass

        threading.Thread(target=run, name="quick-look", daemon=True).start()
        if not look.answered.wait(NEXT_WAIT if key in self.known else FIRST_WAIT):
            with handing:
                if not look.answered.is_set():
                    gone_on.set()
            if gone_on.is_set():
                self.out[key] = look
                log.info("A drive is slow to answer; the window goes on without it (code P30)")
                return before
        return self._keep(key, look, default)

    def _keep(self, key, look, default=None):
        if look.error is not None:
            return self.known.get(key, default)
        self.known[key] = look.value
        return look.value

    def _arrived(self, came):
        key, look = came
        if self.out.get(key) is not look:
            return
        del self.out[key]
        self.rest[key] = self.clock() + REST
        new, before = key not in self.known, self.known.get(key)
        self._keep(key, look)
        if new or self.known.get(key) != before:   # the pages ask again when they hear it: only when there is news
            self.late.emit(key)


class _Answer(QObject):
    came = Signal(object)


def do_soon(work, late, wait=FIRST_WAIT):
    """``work()``'s answer when it is there within ``wait`` seconds, else None; then ``late(answer)`` runs on the UI
    thread once it is. An error of ``work`` counts as the answer False."""
    look, relay = _Look(work), _Answer()
    handed = threading.Lock()
    gone_on = [False]

    def arrived(answer):
        relay.deleteLater()
        late(answer)

    relay.came.connect(arrived, Qt.ConnectionType.QueuedConnection)

    def run():
        look.run()
        with handed:
            tell = gone_on[0]
        if tell:
            from .background import _hand
            _hand(relay.came, False if look.error is not None else look.value)

    threading.Thread(target=run, name="do-soon", daemon=True).start()
    look.answered.wait(wait)
    with handed:
        if not look.answered.is_set():
            gone_on[0] = True
            _keep_alive.add(relay)
            relay.destroyed.connect(lambda *_: _keep_alive.discard(relay))
            return None
    return False if look.error is not None else look.value


_keep_alive = set()
