"""The LAN page: who you play with on top, the games it was tried with below, and how to join the chosen one."""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFrame, QGridLayout, QHBoxLayout, QSizePolicy,
                               QVBoxLayout, QWidget)

from sharever_connect.components import (COLORS, Dialog, OneLine, Pill, WarningBar, button, hint, icon_pixmap, label,
                                         set_shown)
from sharever_connect.pages import header, page
from sharever_connect.painting import ends_painters
from sharever_connect.theme import TabStrip, Tween
from sharever_connect.views.friends import Avatar, beside

from .art import Scene
from .games import GAMES, HOST, OTHER
from .room import CONNECTING, DIRECT, IDLE, ON, REACHING, RELAY, SILENT, WAITING

ABOUT = ("You and your friends’ PCs act as if they were on the same home network. "
         "Games that can play over LAN or by IP then find each other.")
SEAT, FACE, GAP = 132, 64, 16
TILE, TILE_GAP = 148, 12   # a game: six of them side by side in the usual window
LINKS = {WAITING: ("Invited", "neutral"), REACHING: ("Connecting", "warning"), DIRECT: ("Connected", "success"),
         RELAY: ("Connected by relay", "success"), SILENT: ("No answer", "error")}
TONES = {"neutral": "secondary", "warning": "warning", "success": "success", "error": "error"}


class SeatFace(QAbstractButton):
    """A person: the face, the name and one short line. While you choose, a click picks them."""

    def __init__(self, person, line="", tone="neutral", pickable=False):
        super().__init__()
        self.person, self.tone = person, tone
        self.setFixedSize(SEAT, 122 if line else 104)
        self.setCheckable(pickable)
        self.setEnabled(True)
        if pickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.shade = Tween(self, 0.0, "press")
        self.shade.changed.connect(self.update)
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 10, 6, 8)
        column.setSpacing(2)
        self.face = Avatar(person, FACE)
        if not pickable:
            self.face.set_online(None)
        column.addWidget(self.face, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(6)
        self.name = OneLine(person.label, "person")
        self.name.setProperty("elides", True)
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.name)
        self.line = OneLine(line, "person-line")
        self.line.setProperty("elides", True)
        self.line.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.line.setStyleSheet(f"color: {COLORS[TONES[tone]]};" if tone != "neutral" else "")
        set_shown(self.line, bool(line))
        column.addWidget(self.line)
        column.addStretch(1)
        for part in (self.face, self.name, self.line):
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName(f"{person.label}{', ' + line if line else ''}")
        self.toggled.connect(self.update)

    def event(self, event):
        if event.type() in (QEvent.Type.HoverEnter, QEvent.Type.Enter) and self.isCheckable():
            self.shade.to(1.0)
        elif event.type() in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
            self.shade.to(0.0)
        return super().event(event)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        if not self.isCheckable():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        painter.setPen(QPen(QColor(COLORS["accent"]), 1.5) if on else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(230, 57, 70, 34) if on else QColor(255, 255, 255, round(14 * self.shade.value)))
        painter.drawRoundedRect(box, 12, 12)
        if on:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["accentAction"]))
            painter.drawEllipse(QPointF(self.width() - 18, 18), 10, 10)
            painter.drawPixmap(QPointF(self.width() - 25, 11), icon_pixmap("Check", "text", 14))
        painter.end()


class Table(QWidget):
    """The people of the room in a row (or more), joined by one cable: green where it is connected, moving dashes
    while it connects, grey where nobody has answered."""

    chosen = Signal()

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(GAP)
        self.grid.setVerticalSpacing(8)
        self.faces, self.cable, self.columns = [], False, 0
        self.run = 0
        self.clock = QTimer(self)
        self.clock.setInterval(40)
        self.clock.timeout.connect(self.step)

    def set_faces(self, faces, cable):
        for face in self.faces:
            self.grid.removeWidget(face)
            face.hide()
            face.deleteLater()
        self.faces, self.cable, self.columns = faces, cable, 0
        for face in faces:
            if face.isCheckable():
                face.toggled.connect(lambda _on: self.chosen.emit())
        self.lay()
        self.tick()

    def lay(self):
        columns = max(1, (self.width() + GAP) // (SEAT + GAP))
        if columns == self.columns:
            return
        for old in range(self.grid.columnCount()):
            self.grid.setColumnStretch(old, 0)
        self.columns = columns
        for index, face in enumerate(self.faces):
            self.grid.addWidget(face, index // columns, index % columns)
        self.grid.setColumnStretch(columns, 1)

    def tick(self):
        """The dashes only move while someone is being reached and the page can be seen."""
        moving = self.cable and self.isVisible() and any(face.tone in ("warning",) for face in self.faces)
        if moving != self.clock.isActive():
            self.clock.start() if moving else self.clock.stop()

    def step(self):
        self.run = (self.run + 1) % 16
        self.update()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.lay()

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.tick()

    def hideEvent(self, event):   # noqa: N802
        self.clock.stop()
        super().hideEvent(event)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        if not self.cable:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for before, after in zip(self.faces, self.faces[1:]):
            if before.y() != after.y():
                continue
            y = before.y() + 10 + FACE / 2
            left, right = before.geometry().center().x() + FACE / 2 + 8, after.geometry().center().x() - FACE / 2 - 8
            pen = QPen(QColor(COLORS[TONES[after.tone]] if after.tone != "neutral" else "#5A4F52"), 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            if after.tone != "success":
                pen.setDashPattern([1.2, 2.8])
                pen.setDashOffset(-self.run / 4)
            painter.setPen(pen)
            painter.drawLine(QPointF(left, y), QPointF(right, y))
        painter.end()


class GameCard(QAbstractButton):
    """A game: its picture, its name and whether it was tried. A click shows how to join it."""

    def __init__(self, game):
        super().__init__()
        self.game = game
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(TILE)
        self.setFixedHeight(156)
        self.shade = Tween(self, 0.0, "press")
        self.shade.changed.connect(self.update)
        column = QVBoxLayout(self)
        column.setContentsMargins(2, 2, 2, 10)
        column.setSpacing(0)
        column.addWidget(Scene(game.key, 84, 14))
        words = QVBoxLayout()
        words.setContentsMargins(11, 9, 6, 0)
        words.setSpacing(5)
        self.name = label(game.name, "row-title")
        words.addWidget(self.name)
        if game is OTHER:
            self.tag = label("LAN or by IP", "person-line")
        else:
            self.tag = Pill(f"Tested {game.tested.rsplit(' ', 1)[0]}" if game.tested else "Not tested yet",
                            "success" if game.tested else "neutral")
        words.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignLeft)
        words.addStretch(1)
        column.addLayout(words, 1)
        for part in self.findChildren(QWidget):
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName(f"{game.name}, {'tested' if game.tested else 'not tested yet'}")

    def sizeHint(self):   # noqa: N802
        return self.minimumSizeHint()

    def event(self, event):
        if event.type() in (QEvent.Type.HoverEnter, QEvent.Type.Enter):
            self.shade.to(1.0)
        elif event.type() in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
            self.shade.to(0.0)
        return super().event(event)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        edge = QColor(COLORS["accent"]) if on else QColor(255, 255, 255, round(23 + 30 * self.shade.value))
        painter.setPen(QPen(edge, 2 if on else 1))
        painter.setBrush(QColor(COLORS["surface"]) if on or self.shade.value > 0.5 else QColor("#171415"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 16, 16)
        painter.end()


class GameGrid(QWidget):
    picked = Signal(object)

    def __init__(self, games):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(TILE_GAP)
        self.columns = 0
        self.cards = [GameCard(game) for game in games]
        for one in self.cards:
            one.clicked.connect(lambda _on=False, one=one: self.pick(one.game))
        self.lay()

    def pick(self, game):
        for one in self.cards:
            one.setChecked(one.game is game)
        self.picked.emit(game)

    def lay(self):
        columns = max(1, min(len(self.cards), (self.width() + TILE_GAP) // (TILE + TILE_GAP)))
        if columns == self.columns:
            return
        self.columns = columns
        for index, one in enumerate(self.cards):
            self.grid.addWidget(one, index // columns, index % columns)
        for column in range(len(self.cards)):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)

    def minimumSizeHint(self):   # noqa: N802 - narrower than its columns: they go under each other
        hint_ = super().minimumSizeHint()
        hint_.setWidth(TILE)
        return hint_

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.lay()


class HowTo(QFrame):
    """How the chosen game is joined: who hosts it, that PC's address to copy, and three steps, each with who does it."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.game, self.places, self.host = None, (), 0   # places: (name, address), this PC first
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 24)
        column.setSpacing(16)
        self.title = label("", "card-title")
        column.addWidget(self.title)
        self.line = QWidget()
        line = QHBoxLayout(self.line)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        line.addWidget(label("Who hosts?", "row-title"))
        self.hosts = QHBoxLayout()
        line.addLayout(self.hosts)
        self.strip = None
        line.addStretch(1)
        self.address = label("", "mono")
        self.copy = button("Copy address", self.copy_address, "secondary", "Copy")
        line.addWidget(self.address)
        line.addWidget(self.copy)
        column.addWidget(self.line)
        self.line.hide()
        steps = QHBoxLayout()
        steps.setSpacing(24)
        self.parts = []
        for number in range(1, 4):
            box = QVBoxLayout()
            box.setSpacing(8)
            head = QHBoxLayout()
            head.setSpacing(10)
            badge = label(str(number), "step-number")
            badge.setFixedSize(26, 26)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            who = OneLine("", "row-title")
            who.setProperty("elides", True)
            head.addWidget(badge)
            head.addWidget(who, 1)
            box.addLayout(head)
            text = label("", "muted", wrap=True)
            box.addWidget(text)
            box.addStretch(1)
            steps.addLayout(box, 1)
            self.parts.append((who, text))
        column.addLayout(steps)

    def set_game(self, game):
        self.game = game
        self.title.setText(f"How to join {game.name}" if game is not OTHER else "How to join another game")
        self.fill()

    def set_places(self, places):
        """Everyone connected, with their address; nobody: the steps alone, for reading before."""
        if places == self.places:
            return
        kept = self.places[self.host][0] if self.places else ""
        self.places = places
        self.host = next((n for n, (name, _address) in enumerate(places) if name == kept), 0)
        if self.strip is not None:
            self.hosts.removeWidget(self.strip)
            self.strip.hide()
            self.strip.deleteLater()
            self.strip = None
        if places:
            self.strip = TabStrip()
            for index, (name, _address) in enumerate(places):
                short = name if len(name) <= 14 else name[:13] + "…"
                self.strip.add(index, short, lambda index=index: self.set_host(index))
            self.hosts.addWidget(self.strip)
            self.strip.select(self.host, animate=False)
        set_shown(self.line, bool(places))
        self.fill()

    def set_host(self, index):
        self.host = index
        self.strip.select(index)
        self.fill()

    def fill(self):
        host, address = self.places[self.host] if self.places else ("The host", "")
        for (who, text), step in zip(self.parts, self.game.steps if self.game else ()):
            who.setText(host if step.who == HOST else "Everyone else" if self.places else step.who)
            text.setText(step.text)
        self.address.setText(self.game.address(address) if self.game else address)

    def copy_address(self):
        QApplication.clipboard().setText(self.address.text())
        self.copy.setText("Copied")
        QTimer.singleShot(1500, self.copy, lambda: self.copy.setText("Copy address"))


class RoomCard(QFrame):
    """Who you play with: pick friends and connect; then everyone at one table, joined by a cable."""

    def __init__(self, room, add_friend=None, always_add=False):
        super().__init__()
        self.room, self.always_add = room, always_add
        self.setObjectName("card")
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.title = label("", "card-title")
        top.addWidget(self.title)
        self.pill = Pill("", "success")
        top.addWidget(self.pill)
        top.addStretch(1)
        self.go = button("Connect", self.connect_picked, "primary", "Link")
        self.stop = button("Disconnect", room.leave, "secondary")
        self.add = button("Add friend", add_friend, "secondary" if always_add else "primary", "UserPlus")
        for control in (self.add, self.go, self.stop):
            top.addWidget(control)
        column.addLayout(top)
        self.bar = WarningBar("", self.fix)
        self.bar.extra.addStretch(1)   # an empty row there held the words to one letter a line
        column.addWidget(self.bar)
        self.table = Table()
        self.table.chosen.connect(self.count)
        column.addWidget(self.table)
        self.nobody = label("Add a friend: you swap codes once." if always_add else "Friends show up here when they are online.", "muted", wrap=True)
        column.addWidget(self.nobody)
        self.shown = None
        room.changed.connect(self.render_room)
        self.render_room()

    def picked(self):
        return tuple(face.person for face in self.table.faces if face.isCheckable() and face.isChecked())

    def count(self):
        self.go.setEnabled(bool(self.picked()))

    def connect_picked(self):
        if self.picked():
            self.room.connect_with(self.picked())

    def fix(self):
        problem = self.room.problem
        if problem is not None:
            self.room.put(problem=None)   # read; what is still wrong is said again
            self.room.fix(problem)

    def render_room(self):
        room, idle = self.room, self.room.state == IDLE
        there = sum(seat.link in (DIRECT, RELAY) for seat in room.seats)
        self.title.setText("Who are you playing with?" if idle else "Your LAN")
        set_shown(self.pill, not idle)
        self.pill.set(*(("On", "success") if room.state == ON and there else ("Connecting", "warning")))
        alone = idle and not room.friends
        set_shown(self.go, idle and not alone)
        set_shown(self.stop, not idle)
        self.stop.setText("Disconnect" if room.state == ON else "Cancel")
        set_shown(self.add, alone or idle and self.always_add)
        set_shown(self.nobody, alone)
        set_shown(self.table, not alone)
        problem = room.problem
        if problem is not None:
            self.bar.set_problem(problem.text)
            self.bar.next.setText(problem.fix)
            set_shown(self.bar.next, bool(problem.fix))
        set_shown(self.bar, problem is not None)
        now = (idle, room.friends if idle else room.seats)
        if now != self.shown:   # the faces are made anew only when someone or their link is another
            kept = {person.user_id for person in self.picked()} if idle else set()
            self.shown = now
            if idle:
                faces = [SeatFace(person, pickable=True) for person in room.friends]
                for face in faces:
                    face.setChecked(face.person.user_id in kept)
            else:
                faces = [SeatFace(room.me, "This PC", "neutral")]
                for seat in room.seats:
                    words, tone = LINKS[seat.link]
                    if tone == "success" and seat.ms is not None:
                        words = f"{seat.ms} ms, relay" if seat.link == RELAY else f"{seat.ms} ms"
                    faces.append(SeatFace(seat.person, words, tone))
            self.table.set_faces(faces, cable=not idle)
        self.count()


class LanPage(QWidget):
    def __init__(self, room, add_friend=None, games=GAMES, always_add=False):
        super().__init__()
        self.room = room
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.heading, _summary, _actions = header(layout, "LAN games", "", "Play together")
        beside(self.heading, hint(ABOUT))
        self.people = RoomCard(room, add_friend, always_add)
        layout.addWidget(self.people)
        layout.addWidget(label("Games", "section"))
        self.grid = GameGrid((*games, OTHER))
        layout.addWidget(self.grid)
        self.how = HowTo()
        self.grid.picked.connect(self.how.set_game)
        layout.addWidget(self.how)
        layout.addStretch(1)
        self.grid.pick(games[0])
        room.changed.connect(self.follow)
        self.follow()

    def follow(self):
        room = self.room
        there = [(seat.person.label, seat.address) for seat in room.seats if seat.link in (DIRECT, RELAY) and seat.address]
        self.how.set_places((("You", room.address), *there) if room.address and there else ())


class CardPermission(Dialog):
    """Before Windows asks for the administrator's yes the first time."""

    def __init__(self, parent):
        super().__init__(parent, "Windows will ask once",
                         "Your LAN needs its own network card in Windows. Press Yes when Windows asks. "
                         "You can remove it any time in Settings.",
                         confirm="Continue", cancel="Not now", header_icon="Shield")


__all__ = ("LanPage", "CardPermission", "CONNECTING", "ON")
