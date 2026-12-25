"""Free up memory (0.5.4): the open programs that use the most memory, and closing the ticked ones the way the X in
the corner does. Opens from the Live tab's "This PC" card and from the check before Start.

Nothing is ticked at the start, there is no "select all", and the list never moves under the mouse: rows keep their
place while the dialog is open, a program that opens meanwhile comes last. Closing the dialog closes nothing."""

import logging
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..background import read_later
from ..components import MEDIUM, Dialog, OneLine, icon_pixmap, label, set_shown
from ..free_memory import ASKING_AFTER, CLOSED, IN_BACKGROUND, LEFT_ALONE, MOST, OPEN, Closing, FreeMemory, freed
from ..plain_buttons import QCheckBox

log = logging.getLogger(__name__)

TITLE = "Free up memory"
LINE = "Connect closes only what you tick, the same way as the X in the corner."
LOOKING = "Looking at your open programs…"
NOTHING = "Nothing big is open that Connect may close."
NOT_READ = "Connect couldn’t look at your open programs just now. Open this again in a moment."
NOT_ASKED = "Connect couldn’t check your programs just now, so nothing was closed. Try again."
CLOSING_WORDS = "Closing…"
STILL_OPEN = "Still open. It may be asking you to save."
WORDS = {CLOSED: "Closed", OPEN: STILL_OPEN,
         IN_BACKGROUND: "Window closed. It still runs in the background.",
         LEFT_ALONE: "Left open. It may be busy or have a question for you."}
NOT_NOW = "Connect can’t close this one now."

TICK_MS = 1000
READ_EVERY = 5         # ticks between two looks at the whole list
ROW_HEIGHT = 50
ROWS_SHOWN = 6         # more rows scroll
ICON = 24
FREED_LEAST = 50 * 1024**2


def size_words(value):
    return f"{value / 1024**3:.1f} GB" if value >= 1024**3 else f"{value / 1024**2:.0f} MB"


def button_words(count):
    return "Close programs" if not count else f"Close {count} program{'s' if count != 1 else ''}"


def program_icon(system, path):
    """The program's own icon as a picture (worker thread), or None: the row keeps the plain one."""
    draw = getattr(QImage, "fromHICON", None)
    handle = system.icon(path) if draw is not None and hasattr(system, "icon") else None
    if not handle:
        return None
    try:
        image = draw(handle)
    finally:
        system.drop_icon(handle)
    return image if not image.isNull() else None


class ProgramRow(QWidget):
    """One program: its tick, icon, name and memory; under the name what became of it."""

    def __init__(self, program, changed):
        super().__init__()
        self.setFixedHeight(ROW_HEIGHT)
        self.state = None      # None: may be ticked; else "closing" or what became of it
        line = QHBoxLayout(self)
        line.setContentsMargins(2, 0, 10, 0)
        line.setSpacing(12)
        self.tick = QCheckBox()
        self.tick.toggled.connect(lambda _on: changed())
        place = self.tick.sizePolicy()
        place.setRetainSizeWhenHidden(True)   # a row that can't be ticked shows no box, and nothing moves
        self.tick.setSizePolicy(place)
        line.addWidget(self.tick)
        self.picture = QLabel()
        self.picture.setFixedSize(ICON, ICON)
        self.picture.setPixmap(icon_pixmap("Cpu", "secondary", 20))
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        line.addWidget(self.picture)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addStretch()
        self.name = OneLine("", "body")
        self.name.setProperty("elides", True)
        self.note = OneLine("", "small")
        words.addWidget(self.name)
        words.addWidget(self.note)
        words.addStretch()
        self.note.hide()
        line.addLayout(words, 1)
        self.memory = label("", "mono")
        line.addWidget(self.memory)
        self.show_program(program)

    def show_program(self, program):
        self.program = program
        if self.name.text() != program.name:
            self.name.setText(program.name)
        amount = size_words(program.memory)
        if self.memory.text() != amount:
            self.memory.setText(amount)
        self.tick.setAccessibleName(f"{program.name}, {amount}")

    def set_picture(self, image):
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(max(1.0, image.width() / ICON))
        self.picture.setPixmap(pixmap)

    def set_state(self, state, words=""):
        self.state = state
        if state is not None and self.tick.isChecked():
            self.tick.setChecked(False)
        self.tick.setEnabled(state is None)
        self.tick.setVisible(state is None)
        if self.note.text() != words:
            self.note.setText(words)
        set_shown(self.note, bool(words))
        set_shown(self.memory, state != CLOSED)

    def ticked(self):
        return self.state is None and self.tick.isChecked()

    def mouseReleaseEvent(self, event):   # noqa: N802 - the whole row is its tick
        if event.button() == Qt.MouseButton.LeftButton and self.tick.isEnabled() and self.rect().contains(event.position().toPoint()):
            self.tick.toggle()
        super().mouseReleaseEvent(event)


class FreeMemoryDialog(Dialog):
    WIDTH = MEDIUM

    def __init__(self, parent, model=None, clock=time.monotonic):
        super().__init__(parent, TITLE, confirm=button_words(0), cancel="Done", header_icon="Cpu", why=LINE)
        self.model = model or FreeMemory()
        self.clock = clock
        self.rows = {}             # key -> ProgramRow, in the order on screen
        self.closings = []         # (Closing, asked at)
        self.pending = False       # a Close press is being carried out
        self.free = self.total = 0
        self.before = None         # free memory right before the first Close
        self.ticks = 0
        self.icons_asked = set()
        # Enter never closes a program: the button is pressed, or nothing happens
        self.confirm_button.setDefault(False)
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.setEnabled(False)
        self.cancel_button.setDefault(True)
        self.amount = label(LOOKING, "row-title", wrap=True)
        self.body.addWidget(self.amount)
        self.note = label("", "warning-small", wrap=True)
        self.note.hide()
        self.body.addWidget(self.note)
        holder = QWidget()
        holder.setObjectName("dialogContent")
        self.list = QVBoxLayout(holder)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("dialogScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setWidget(holder)
        holder.setAutoFillBackground(False)
        self.scroll.hide()
        self.body.addWidget(self.scroll)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        self.look()

    # On screen -----------------------------------------------------------------------------------------------------
    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):   # noqa: N802
        self.timer.stop()
        super().hideEvent(event)

    def tick(self):
        self.ticks += 1
        if self.ticks % READ_EVERY == 0:
            self.look()
        elif self.waiting():
            self.follow()

    def waiting(self):
        """Programs that were asked and aren't closed yet: watched for as long as the dialog is open."""
        return tuple(row for row in self.rows.values() if row.state not in (None, CLOSED, NOT_NOW))

    # The list ------------------------------------------------------------------------------------------------------
    def look(self):
        shown = Closing(tuple(row.program for row in self.rows.values() if row.state is None))
        read_later(self, "programs", lambda: (self.model.read(), self.model.status(shown)), self.show_reading,
                   self.not_read)

    def not_read(self, _error):
        if not self.rows:
            self.amount.setText(NOT_READ)

    def show_reading(self, result):
        reading, status = result
        first = not self.rows
        self.show_memory(reading.free, reading.total)
        allowed = {program.key: program for program in reading.allowed}
        for key, row in self.rows.items():
            now = allowed.get(key)
            if row.state is None and now is not None:
                # Another process of it opened a window since the tick: that isn't what was ticked
                if not now.processes <= row.program.processes and row.tick.isChecked():
                    row.tick.setChecked(False)
                row.show_program(now)
            elif row.state is None and key in status:
                # It closed by itself, or a rule keeps it out by now (a terminal opened in it)
                closed = status[key] == CLOSED
                row.set_state(CLOSED if closed else NOT_NOW, WORDS[CLOSED] if closed else NOT_NOW)
            elif now is not None and (row.state in (NOT_NOW, IN_BACKGROUND) or row.state == CLOSED
                                      and not now.processes & row.program.processes):
                row.show_program(now)   # opened again: a row like any other, not ticked
                row.set_state(None)
            elif now is not None and row.state in (OPEN, LEFT_ALONE):
                row.show_program(now)   # its question may be answered by now: it can be ticked once more
                row.set_state(None, row.note.text())
        added = False
        for program in reading.programs:
            if program.key not in self.rows and len(self.rows) < MOST:
                row = self.rows[program.key] = ProgramRow(program, self.count)
                self.list.addWidget(row)
                added = True
        self.count()
        if not self.rows:
            self.amount.setText(f"{self.memory_words()} {NOTHING}")
        if added:
            self.scroll.setFixedHeight(self.list_height())
            self.scroll.show()
            self.read_icons()
        if self.isVisible() and (added or first):
            self.fit()
            if first:
                self.centre()   # before anything can be ticked; later the rows stay where they are
        if self.waiting():
            self.follow()

    def list_height(self):
        screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        room = max(2.5 * ROW_HEIGHT, screen.height() * 0.9 - 270)   # so the dialog itself needn't scroll too
        return int(min(len(self.rows) * ROW_HEIGHT, ROWS_SHOWN * ROW_HEIGHT, room))

    def centre(self):
        host = self.host()
        if host is not None:
            middle = host.mapToGlobal(host.rect().center())
            self.target = middle - self.rect().center()
            self.move(self.target)

    def read_icons(self):
        wanted = [row.program for key, row in self.rows.items() if key not in self.icons_asked]
        self.icons_asked.update(program.key for program in wanted)
        if not wanted:
            return

        def work():
            found = {}
            for program in wanted:
                try:
                    found[program.key] = program_icon(self.model.system, program.path)
                except (OSError, ValueError, TypeError):
                    continue
            return found

        def show(found):
            for key, image in found.items():
                if image is not None and key in self.rows:
                    self.rows[key].set_picture(image)

        read_later(self, f"icons-{len(self.icons_asked)}", work, show)

    # The free memory --------------------------------------------------------------------------------------------------
    def memory_words(self):
        words = f"{size_words(self.free)} of {self.total / 1024**3:.0f} GB is free now"
        more = freed(self.before, self.free) if self.before is not None else 0
        return words + (f", {size_words(more)} more than before." if more >= FREED_LEAST else ".")

    def show_memory(self, free, total):
        self.free, self.total = free, total
        words = self.memory_words()
        if self.amount.text() != words:
            self.amount.setText(words)

    # Closing -----------------------------------------------------------------------------------------------------------
    def picked(self):
        return tuple(row for row in self.rows.values() if row.ticked())

    def count(self):
        number = len(self.picked())
        words = button_words(number)
        if self.confirm_button.text() != words:
            self.confirm_button.setText(words)
        self.confirm_button.setEnabled(bool(number) and not self.pending)

    def accept(self):
        """The main button: asks the ticked programs to close. The dialog stays open and shows how it goes."""
        rows = self.picked()
        if not rows or self.pending:
            return
        self.pending = True
        set_shown(self.note, False)
        programs = tuple(row.program for row in rows)   # exactly what was ticked, as it was shown
        for row in rows:
            row.set_state("closing", CLOSING_WORDS)
        self.count()

        def work():
            before = self.model.memory()[0]
            return before, self.model.close(programs)

        read_later(self, "close", work, self.asked, lambda _error: self.not_asked(rows))

    def asked(self, result):
        before, closing = result
        self.pending = False
        if self.before is None:
            self.before = before
        self.closings.append((closing, self.clock()))
        self.count()
        self.follow()

    def not_asked(self, rows):
        self.pending = False
        for row in rows:
            row.set_state(None)
        self.note.setText(NOT_ASKED)
        set_shown(self.note, True)
        self.count()
        self.fit()

    def follow(self):
        closings = tuple(self.closings)
        if closings:
            read_later(self, "status", lambda: ([(self.model.status(closing), at) for closing, at in closings],
                                                self.model.memory()), self.show_status)

    def show_status(self, result):
        """Each row's newest answer. "Still open" shows once 15 s have passed; a program that closes after all (its
        question was answered) still turns to "Closed"."""
        found, memory = result
        self.show_memory(*memory)
        newest = {}
        for status, at in found:
            newest.update({key: (state, at) for key, state in status.items()})
        for key, (state, at) in newest.items():
            row = self.rows.get(key)
            if row is None or row.state in (None, CLOSED, NOT_NOW):
                continue
            if row.state == IN_BACKGROUND and state == OPEN:
                continue   # the player opened its window again: the next look makes it a row like any other
            if state in (OPEN, IN_BACKGROUND) and self.clock() - at < ASKING_AFTER:
                state, words = "closing", CLOSING_WORDS
            else:
                words = WORDS[state]
            if (state, words) != (row.state, row.note.text()):
                row.set_state(state, words)

    def done(self, result):
        states = [row.state for row in self.rows.values()]
        if self.closings:
            log.info("Free up memory: %d closed, %d still open", states.count(CLOSED),
                     sum(row.note.text() == STILL_OPEN for row in self.rows.values()))
        super().done(result)


def server_folders(ctx):
    """Where Connect keeps the server files on this PC: whatever runs from there is never listed."""
    root = getattr(getattr(getattr(ctx, "preparation", None), "jobs", None), "root", None)
    return (root,) if root is not None else ()


def open_free_memory(parent, protect=(), model=None):
    """Show the dialog and wait until it is gone. ``protect``: folders whose programs are never listed."""
    dialog = FreeMemoryDialog(parent, model or FreeMemory(protect=protect))
    dialog.exec()
    dialog.deleteLater()


def may_start(parent, check, again, ask, protect=(), free_up=None):
    """The check before Start: ``check`` (title, words) or None with enough memory. Asks with ``ask`` (the caller's
    confirm); "Free up memory" is the recommended button where this PC can do that, and after it ``again()`` runs
    the check once more by itself. True: start."""
    free_up = free_up or (lambda: open_free_memory(parent, protect))
    can = FreeMemory.supported()
    while check is not None:
        picked = []
        extra = {"recommend": (TITLE, lambda: picked.append(True))} if can else {}
        if ask(parent, check[0], check[1], "Start anyway", **extra):
            return True
        if not picked:
            return False
        log.info("Free up memory: opened before a start")
        free_up()
        check = again()
    return True
