"""The trial version: the LAN page in a window of its own. It knows friends by the code they gave once, because
nothing on sharever.app is used or changed for it."""

import json
import sys
import uuid

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QMainWindow, QScrollArea

from sharever_connect.components import Dialog, OneLine, apply_theme, button, label
from sharever_connect.social import Person

from .engine import Engine, folder, home, read_code
from .page import LanPage
from .room import CONNECTING, DIRECT, IDLE, ON, REACHING, RELAY, SILENT, Problem, Room, Seat

GAMES_BY_PORT = {25565: "Minecraft", 7777: "Terraria"}
# Only a block rule can keep a friend out: netd's own rule lets everything in from the shared LAN. So the block rules
# of the program that listens on that port are switched off, nothing else, and nothing is opened for other networks.
UNBLOCK = r"""
$ErrorActionPreference = 'Stop'
$id = (Get-NetTCPConnection -State Listen -LocalPort {port} | Select-Object -First 1).OwningProcess
$path = (Get-Process -Id $id).Path
if (-not $path) {{ exit 3 }}
$rules = Get-NetFirewallApplicationFilter -Program $path | Get-NetFirewallRule |
  Where-Object {{ $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' -and $_.Enabled -eq 'True' }}
if (-not $rules) {{ exit 4 }}
$rules | Disable-NetFirewallRule
"""


def person_of(name, key):
    return Person(str(uuid.uuid5(uuid.NAMESPACE_OID, key)), name)


class Friends:
    """The codes friends gave, kept on this PC."""

    def __init__(self, path):
        self.path, self.codes = path, {}   # user id -> (Person, code)
        try:
            saved = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            saved = []
        for code in saved if isinstance(saved, list) else ():
            self.put(code)

    def put(self, code):
        """The friend in ``code``; a new code of someone already here takes the old one's place."""
        found = read_code(code) if isinstance(code, str) else None
        if found is None:
            return None
        person = person_of(found[0], found[1])
        self.codes[person.user_id] = (person, found[2])
        return person

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([code for _person, code in self.codes.values()], indent=1), "utf-8")

    def people(self):
        return tuple(sorted((person for person, _code in self.codes.values()), key=lambda one: one.label.lower()))


class TrialRoom(Room):
    def __init__(self, engine, friends):
        super().__init__(Person(str(uuid.UUID(int=0)), "You"), friends.people())
        self.engine, self.known, self.code, self.helper = engine, friends, "", None
        engine.code.connect(self.got_code)
        engine.status.connect(self.got_status)
        engine.silent.connect(self.got_silence)
        engine.door.connect(self.got_door)
        engine.stopped.connect(self.got_end)

    def add(self, code):
        person = self.known.put(code)
        if person is None or code.strip() == self.code:
            return False
        self.known.save()
        self.put(friends=self.known.people())
        return True

    def connect_with(self, people):
        self.put(state=CONNECTING, seats=tuple(Seat(person, REACHING) for person in people), problem=None)
        self.engine.connect_to([self.known.codes[person.user_id][1] for person in people])
        if self.engine.process is None:
            self.engine.start()

    def leave(self):
        super().leave()
        self.engine.stop(again=True)

    def fix(self, problem):
        if problem.key == "again":
            people = tuple(seat.person for seat in self.seats)
            self.engine.stop(again=True)
            if people:
                self.connect_with(people)
        elif problem.key.startswith("door:"):
            self.unblock(int(problem.key[5:]))

    # What netd says
    def got_code(self, code):
        self.code = code
        self.changed.emit()

    def got_status(self, status):
        if self.state == IDLE:
            return   # a last word of the one that is ending
        members = status.get("members") or []
        if len(members) != len(self.seats):
            return
        seats = []
        for seat, member in zip(self.seats, members):   # in the order the codes were handed over
            if member["state"] == "connected":
                link = RELAY if member.get("path") == "relay" else DIRECT
            else:
                link = SILENT if seat.link == SILENT else REACHING
            seats.append(Seat(seat.person, link, member["address"]))
        there = any(seat.link in (DIRECT, RELAY) for seat in seats)
        problem = self.problem
        if problem is not None and problem.key == "again" and all(seat.link != SILENT for seat in seats):
            problem = None
        self.put(seats=tuple(seats), address=status["address"], state=ON if there else CONNECTING, problem=problem)

    def got_silence(self, address, wrong_code):
        quiet = next((seat for seat in self.seats if seat.address == address and seat.link in (REACHING, SILENT)), None)
        if quiet is None:
            return
        name = quiet.person.label
        text = (f"{name}’s code is an old one. Swap new codes, then try again." if wrong_code else
                f"{name}’s PC doesn’t answer. {name} has to pick you and press Connect too. "
                "Was one of you on another network since? Then swap new codes.")
        seats = tuple(Seat(seat.person, SILENT, seat.address) if seat is quiet else seat for seat in self.seats)
        self.put(seats=seats, problem=self.problem or Problem(text, "Try again", "again"))

    def got_door(self, port, listening):
        game = GAMES_BY_PORT.get(port, "the game")
        if listening:
            self.put(problem=Problem(f"Windows Firewall keeps your friends out of {game}. Allow it to let them in.",
                                     "Allow", f"door:{port}"))
        else:
            self.put(problem=Problem(f"A friend tried port {port}, but no game is open on it here. Check the number.",
                                     "OK", "seen"))

    def got_end(self, words):
        if self.state == IDLE and not words:
            return
        self.put(state=IDLE, seats=(), address="",
                 problem=Problem(f"Your LAN couldn’t start. {words}".strip(), "Try again", "again"))

    def unblock(self, port):
        if self.helper is not None:
            return
        # Held here and never deleted from its own "finished": that ended the whole app (seen on Windows and Linux).
        self.helper = QProcess()
        self.helper.finished.connect(self.unblocked)
        self.helper.errorOccurred.connect(self.not_unblocked)
        self.helper.start("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", UNBLOCK.format(port=port)])

    def not_unblocked(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.unblocked(1)

    def unblocked(self, result, _status=None):
        QTimer.singleShot(0, self, self.drop_helper)
        self.put(problem=None if result == 0 else Problem(
            "Couldn’t change Windows Firewall. Allow the game there by hand, for Private and Public.", "OK", "seen"))

    def drop_helper(self):
        self.helper = None


class SwapCodes(Dialog):
    """Both give their code to the other: it holds the PC's name and where it is on the internet."""

    def __init__(self, parent, room):
        super().__init__(parent, "Swap codes with a friend", confirm="Add friend", header_icon="UserPlus",
                         why="A code holds a PC’s name and its internet address. Give it only to people you play with.")
        self.lan = room
        self.body.addWidget(label("Send them yours", "row-title"))
        mine = QHBoxLayout()
        mine.setSpacing(10)
        self.mine = OneLine("", "mono")
        self.mine.setProperty("elides", True)
        self.copy = button("Copy", self.copy_mine, "secondary", "Copy")
        mine.addWidget(self.mine, 1)
        mine.addWidget(self.copy)
        self.body.addLayout(mine)
        self.body.addWidget(label("Paste theirs", "row-title"))
        self.field = QLineEdit()
        self.field.setPlaceholderText("It starts with SHN1.")
        self.body.addWidget(self.field)
        self.note = label("", "field-error", wrap=True)
        self.body.addWidget(self.note)
        self.field.textChanged.connect(self.check)
        room.changed.connect(self.show_mine)
        self.show_mine()
        self.check("")

    def show_mine(self):
        self.mine.setText(self.lan.code or "Getting your code…")
        self.copy.setEnabled(bool(self.lan.code))

    def check(self, text):
        own = bool(text.strip()) and text.strip() == self.lan.code
        good = read_code(text) is not None and not own
        self.confirm_button.setEnabled(good)
        self.note.setText("" if good or not text.strip() else "That is your own code." if own else
                          "That isn’t a whole code. Copy it again.")

    def copy_mine(self):
        QApplication.clipboard().setText(self.lan.code)
        self.copy.setText("Copied")
        QTimer.singleShot(1500, self.copy, lambda: self.copy.setText("Copy"))

    def accept(self):
        if self.lan.add(self.field.text()):
            super().accept()


class TrialWindow(QMainWindow):
    def __init__(self, room):
        super().__init__()
        self.room = room
        self.setWindowTitle("Sharever LAN (trial)")
        self.setObjectName("window")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page = LanPage(room, self.swap, always_add=True)
        scroll.setWidget(self.page)
        self.setCentralWidget(scroll)
        self.setMinimumSize(720, 560)
        self.resize(1080, 860)

    def swap(self):
        SwapCodes(self, self.room).exec()

    def closeEvent(self, event):   # noqa: N802
        self.hide()
        self.room.engine.close()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    apply_theme(app)
    here = folder()
    # Relay tickets, only for the PCs they were made for. With them it is the relay's own trial: no direct links,
    # because at home a direct one always wins and the relay would never be tried.
    tickets = here / "kozvetito.txt"
    engine = Engine(here / "sharever-netd.exe", home(),
                    ("--ticket-file", str(tickets), "--force-relay") if tickets.is_file() else ("--relay=",))
    room = TrialRoom(engine, Friends(home() / "friends.json"))
    window = TrialWindow(room)
    window.show()
    engine.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
