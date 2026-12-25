"""What stands in the way only for a moment (0.5.6).

Every press makes Connect busy for a second or two. The pages said so at once: each card, button and line that
waits for it changed and changed back, and the whole page jumped with them. A reason that passes by itself is said
when somebody presses the button it holds up, never drawn on the page: ``standing`` leaves it out."""

from PySide6.QtCore import QTimer

BUSY = "Connect is still busy with another task. Try again in a moment."
CHECKING = "Connect is still checking whether a world is running. Try again in a few seconds."
CHECKING_HERE = "Connect is still checking whether a world is running on this PC. Try again in a few seconds."


def standing(why, *args):
    """``why(*args)`` as the page shows it: the reason that lasts, without what is over in a moment. ``why`` takes
    ``moments``: False leaves out BUSY and CHECKING, which would hide the reason behind them."""
    return why(*args, moments=False)


SLOW = 400   # ms: what is answered sooner never says that it is being read


class Waiting(QTimer):
    """Says ``words`` ("Loading…") only when an answer takes longer than a blink: words that come and go within a
    moment push the page down and up again. ``start()`` when asking, ``stop()`` with the answer."""

    def __init__(self, page, words):
        super().__init__(page)
        self.setSingleShot(True)
        self.setInterval(SLOW)
        self.timeout.connect(words)
