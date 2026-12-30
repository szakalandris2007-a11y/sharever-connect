"""The LAN page's pictures: Connect's real window with the page put in it for the picture only.

QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=2 python -m lan_play.make_pictures OUT"""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea

from sharever_connect.components import NavButton, apply_theme
from sharever_connect.social import Person, Presence
from tests import test_ui
from tests.layout_fit import problems

from .page import CardPermission, LanPage
from .room import CONNECTING, DIRECT, IDLE, ON, REACHING, RELAY, SILENT, WAITING, Problem, Room, Seat

ONLINE = Presence(online=True)
ME = Person("00000000-0000-4000-8000-000000000001", "You")
ALEX, BEA, DANI, EVE, MARK = (Person(f"00000000-0000-4000-8000-0000000000{n}", name, presence=ONLINE)
                              for n, name in ((11, "Alex"), (22, "Bea"), (33, "Dani"), (47, "Eve"), (58, "Mark")))
FRIENDS = (ALEX, BEA, DANI, EVE, MARK)
HOST = "10.77.12.34"

A, B = Seat(ALEX, DIRECT, "10.77.40.5", 9), Seat(BEA, DIRECT, "10.77.61.8", 14)

STATES = (
    ("1-pick-friends", dict(state=IDLE, seats=()), (ALEX, BEA), 0),
    ("2-connecting", dict(state=CONNECTING, seats=(Seat(ALEX, REACHING), Seat(BEA, WAITING))), (), 0),
    ("3-connected", dict(state=ON, address=HOST, seats=(A, B)), (), 0),
    ("4-how-to-join", dict(state=ON, address=HOST, seats=(A, Seat(BEA, RELAY, "10.77.61.8", 38))), (), 1),
    ("5-game-blocked", dict(state=ON, address=HOST, seats=(A, B),
                            problem=Problem("Windows Firewall keeps your friends out of Minecraft. Allow it to let them in.",
                                            "Allow", "firewall")), (), 0),
    ("6-no-answer", dict(state=ON, address=HOST, seats=(A, Seat(BEA, SILENT)),
                         problem=Problem("Bea’s PC doesn’t answer. Ask Bea to open Sharever, then try again.", "Try again",
                                         "silent")), (), 0),
    ("7-nobody-online", dict(state=IDLE, seats=(), friends=()), (), 0),
)


def main(out):
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    case = test_ui.ScreenTests("run")
    case.app = app
    bad = 0
    try:
        window = case.make(test_ui.IDLE)
        window.guide.close_guide()
        room = Room(ME, FRIENDS)
        lan = LanPage(room)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(lan)
        place = window.stack.addWidget(scroll)
        nav = NavButton("Games", None, label="LAN games")
        side = window.pill.parentWidget().layout()
        side.insertWidget(side.indexOf(list(window.nav.values())[3]) + 1, nav)
        window.nav[place] = nav

        def settle():
            for _ in range(12):
                app.processEvents()
            QTest.qWait(400)   # what slides has arrived

        for width, height in ((1360, 900), (1024, 700), (800, 600)):
            window.resize(width, height)
            window.stack.setCurrentIndex(place)
            settle()
            window.pill.select(nav, animate=False) if "animate" in window.pill.select.__code__.co_varnames else window.pill.select(nav)
            for name, values, picked, down in STATES:
                room.put(**{"address": "", "problem": None, "friends": FRIENDS, **values})
                for face in lan.people.table.faces:
                    if face.isCheckable():
                        face.setChecked(face.person in picked)
                lan.grid.pick(lan.grid.cards[2 if down else 0].game)
                if lan.how.places:
                    lan.how.set_host(1 if down else 0)
                settle()
                bar = scroll.verticalScrollBar()
                bar.setValue(bar.maximum() if down else 0)
                settle()
                found = problems(lan)
                if found:
                    bad += 1
                    print(width, name, found[:6])
                if width == 1360:
                    window.grab().save(str(out / f"{name}.png"))
                elif name.startswith(("5", "4")):
                    window.grab().save(str(out / f"small-{width}-{name}.png"))
        window.resize(1360, 900)
        settle()
        ask = CardPermission(window)
        ask.show()
        settle()
        ask.grab().save(str(out / "8-first-time.png"))
        ask.hide()
    finally:
        case.doCleanups()
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
