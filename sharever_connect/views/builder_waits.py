"""The Builder's calm way with "not so fast" (a 429 rate_limited from sharever.app).

Source lookups (mods/research): Lookups says when the next one may start and which. A refusal holds all of them for
as long as the server said (one wait for the whole queue), then they go on by themselves; after REFUSALS_MOST
refusals in a row the Builder stops asking.

A message (mods/build): Resend is the line under the chat, "Sending again in 40 seconds" with Cancel. The message
is sent again once by itself; refused again, the line says from when it can be sent. A daily limit is neither: that
is ModsError "daily_limit", and the Builder says it as it always did.

Both wait on a Countdown, a timer that belongs to the screen and runs only while something waits.
"""

import math
import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget

from ..components import set_shown
from ..mods_api import ModsError
from .mods_doctor import InfoLine, tool

WAIT_DEFAULT = 60       # the server sent no number of seconds, or none that can be one
WAIT_LEAST = 5
WAIT_MOST = 600         # the server counts in 10 minutes: nothing waits longer by itself
REFUSALS_MOST = 10      # with the usual minute each, that is the server's whole 10 minutes
CALLS_MOST = 3          # lookups under way at once, the player's own and a cancelled queue's late ones too
HOLD_ON = 2             # seconds until the next look, when a message can't go just now
WAITS_ITS_TURN = "Waiting its turn…"
SOON = "Sending again in a moment"


def too_fast(error):
    """A 429 that only asks to wait a little, never the day's limit."""
    return isinstance(error, ModsError) and error.code == "rate_limited"


def seconds_of(error):
    """How long the refusal asks to wait. ModsError keeps only a whole number above 0; without one, WAIT_DEFAULT."""
    said = getattr(error, "retry_after", None)
    return max(WAIT_LEAST, said) if said else WAIT_DEFAULT


def countdown_words(seconds):
    if seconds >= 120:
        return f"Sending again in {math.ceil(seconds / 60)} minutes"
    return f"Sending again in {seconds} second" + ("" if seconds == 1 else "s")


def when_words(seconds, now, back=True):
    """From when a message refused twice can be sent: the time of day, or the hours when that is far away.
    ``back``: it is in the box again (else there was no room beside what was typed, and it stays in the chat)."""
    if seconds >= 12 * 3600:
        when = f"in about {round(seconds / 3600)} hours"
    else:
        when = "after " + time.strftime("%H:%M", time.localtime(math.ceil((now + seconds) / 60) * 60))
    return f"Your message {'is back in the box' if back else 'wasn’t sent'}. Send it again {when}."


class Countdown(QObject):
    """``due()`` once, ``seconds`` after start(); ``tick()`` each second before that. stop() leaves nothing running."""

    def __init__(self, owner, clock, tick, due):
        super().__init__(owner)
        self.clock, self.tick, self.due = clock, tick, due
        self.until, self.length = None, 0
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.check)

    @property
    def active(self):
        return self.until is not None

    @property
    def left(self):
        return 0 if self.until is None else max(0, math.ceil(min(self.until - self.clock(), self.length)))

    def start(self, seconds):
        self.length, self.until = seconds, self.clock() + seconds
        self.timer.start()

    def stop(self):
        self.until = None
        self.timer.stop()

    def check(self):
        if self.until is None:
            return
        if self.until - self.clock() > self.length:   # the PC's clock was set back: never longer than was said
            self.until = self.clock() + self.length
        if self.left > 0:
            self.tick()
            return
        self.stop()
        self.due()


# Source lookups ----------------------------------------------------------------------------------------------------
class Lookups:
    """When the next source lookup may start, and which. The Builder keeps the queue and makes the calls."""

    def __init__(self, owner, clock, tick, again):
        self.under_way = set()    # ids asked for and not answered yet, a cancelled queue's too
        self.put_off = set()      # ids refused, or pressed while there was no room: they wait their turn
        self.asked = set()        # the ones of these the player pressed himself: they go first
        self.refusals = 0         # in a row, one for each wait; the Builder sets it back
        self.hold = Countdown(owner, clock, tick, again)

    def room(self, running, most):
        return not self.hold.active and running < most and len(self.under_way) < CALLS_MOST

    def started(self, mod_id):
        self.under_way.add(mod_id)
        self.put_off.discard(mod_id)

    def refused(self, mod_id, error):
        """A 429 for ``mod_id``: all of them wait, once. False after too many in a row: stop asking."""
        if not self.hold.active:   # another one refused in the same moment is the same refusal
            self.refusals += 1
        if self.refusals >= REFUSALS_MOST:
            return False
        self.put_off.add(mod_id)
        seconds = min(seconds_of(error), WAIT_MOST)
        if seconds > self.hold.left:
            self.hold.start(seconds)
        return True

    def clear(self):
        """Nothing waits any more. The ids that did, for their rows. ``refusals`` stays: another one under way may
        be refused too, and that starts nothing again."""
        self.hold.stop()
        waited, self.put_off, self.asked = self.put_off, set(), set()
        return waited

    def next_of(self, queue, order, row_of):
        """The id to look up next: pressed by the player or opened first, then on screen, then the rest, each in
        ``order``. None while every one of them is still under way from before."""
        def place(mod_id):
            row = row_of(mod_id)
            first = 0 if mod_id in self.asked or opened(row) else 1 if on_screen(row) else 2
            return first, order.index(mod_id) if mod_id in order else len(order)
        return min((mod_id for mod_id in queue if mod_id not in self.under_way), key=place, default=None)


def on_screen(row):
    return row is not None and row.isVisible() and not row.visibleRegion().isEmpty()


def opened(row):
    """A pick's row the player opened: ``expanded`` on a row that opens, else its sources are showing."""
    if row is None:
        return False
    expanded = getattr(row, "expanded", None)
    if expanded is not None:
        return bool(expanded)
    sources = getattr(row, "sources", None)
    return sources is not None and not sources.isHidden()


# A message ---------------------------------------------------------------------------------------------------------
class Resend(QWidget):
    """The line of a message sharever.app put off. ``send_again()`` is called once when its time is up,
    ``cancelled()`` on Cancel, ``tick()`` each second while it waits."""

    def __init__(self, clock, tick, send_again, cancelled):
        super().__init__()
        self.clock, self.tick_fn = clock, tick
        self.text = ""        # the message that waits, "" when none does
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.line = InfoLine()
        row.addWidget(self.line, 1)
        self.cancel_button = tool("Cancel", cancelled, "secondary", "Close")
        self.cancel_button.setAccessibleName("Cancel sending again")
        row.addWidget(self.cancel_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.countdown = Countdown(self, clock, self.tick, send_again)
        self.hide()

    @property
    def waiting(self):
        return bool(self.text)

    def begin(self, text, seconds):
        self.text = text
        self.countdown.start(seconds)
        self.say(countdown_words(self.countdown.left), True)

    def hold_on(self):
        """Its time is up, but it can't go this moment: looked at again shortly."""
        self.countdown.start(HOLD_ON)
        self.say(SOON, True)

    def tick(self):
        self.tick_fn()
        if self.waiting and self.line.text() != SOON:
            self.say(countdown_words(self.countdown.left), True)

    def refused_again(self, seconds, back):
        self.clear()
        self.say(when_words(seconds, self.clock(), back), False)

    def say(self, words, cancel):
        if self.line.text() != words:
            self.line.words.setText(words)
            self.line.setAccessibleName(words)
        set_shown(self.cancel_button, cancel)
        set_shown(self, True)

    def clear(self):
        """Nothing is sent by itself any more. The message that waited, or ""."""
        self.countdown.stop()
        text, self.text = self.text, ""
        self.hide()
        return text
