"""What the LAN page shows of the shared LAN, and what it can ask for. The page only knows this; the trial version
and the pictures each fill it in their own way."""

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

IDLE, CONNECTING, ON = "idle", "connecting", "on"
WAITING, REACHING, DIRECT, RELAY, SILENT = "waiting", "reaching", "direct", "relay", "silent"   # a friend's link


@dataclass(frozen=True)
class Seat:
    person: object              # social.Person
    link: str = WAITING
    address: str = ""           # their PC on the shared LAN
    ms: int | None = None       # how long a packet takes there and back; None: not known


@dataclass(frozen=True)
class Problem:
    text: str                   # what happened, then what to do
    fix: str = ""               # the button's word; "" for none
    key: str = ""


class Room(QObject):
    changed = Signal()

    def __init__(self, me, friends=()):
        super().__init__()
        self.me, self.friends = me, tuple(friends)   # Person; the friends who are online
        self.state, self.seats, self.address, self.problem = IDLE, (), "", None

    def put(self, **values):
        """New values, told once, and only when something is different."""
        old = {name: getattr(self, name) for name in values}
        if old == values:
            return
        for name, value in values.items():
            setattr(self, name, value)
        self.changed.emit()

    # What the page asks for
    def connect_with(self, people):
        self.put(state=CONNECTING, seats=tuple(Seat(person) for person in people), problem=None)

    def leave(self):
        self.put(state=IDLE, seats=(), address="", problem=None)

    def fix(self, problem):
        """The button on the problem's bar."""
