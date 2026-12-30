"""Server commands on the Live tab: the world's creator respawns the wild creatures, sets the time of day or types one
ARK command, on the PC that runs the world and nowhere else (server_commands has the rules and the sending)."""

import shiboken6
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import server_commands
from ..ark_hosting import Phase
from ..components import FoldCard, button, card, confirm, label, line_edit, plain_tip, set_shown
from ..server_commands import Kind, Outcome, Refused
from .common import WORLDS

UNKNOWN_OWNER = ("Only the world’s creator can send commands. Connect is still checking whether that’s you.")
BUSY = "Connect is busy with the server. Commands are back in a moment."
OFF = {
    "Starting": "The world is still starting. Commands work once it’s up.",
    "Saving": "The world is saving. Commands are back when the save is done.",
    "Stopping": "The world is stopping, so it takes no more commands.",
}
OFF_OTHER = "The world isn’t answering right now, so commands are off until it does."
SENDING = "Sending the command…"
SAVING_FIRST = "Saving the world first, then sending. This can take a minute."

WIPE_TITLE = "Respawn all wild creatures now?"
WIPE_TEXT = ("Every wild creature disappears, and new ones come back over time. A strong one can appear next to your "
             "base. Tamed ones stay, but one that someone is taming right now still counts as wild.\n\nConnect saves the world first. If that fails, "
             "nothing happens.")
RISKY_TITLE = "Send this command?"
RISKY_TEXT = ("{name} can remove things from the world for good.\n\nConnect saves the world first. If that fails, "
              "the command isn’t sent.")

LOOK = {
    Kind.WIPE: "In the game, the wild creatures should be gone; new ones come back over time.",
    Kind.TIME: "Look at the sky in the game.",
    Kind.TYPED: "Check in the game whether it did what you wanted.",
}
SILENT = "ARK doesn’t say whether it worked. "
LOST = "No answer came back. It may have worked, so check before you send it again. "
SAVED = " The world was saved right before."


def role_here(ctx, key):
    """What the player here is in the world ``key`` ("owner", "admin" or another role), None while Connect doesn't
    know: a world that lives only on this PC is theirs, for a web world sharever.app's list says."""
    world = getattr(getattr(ctx.hosting, "engine", None), "worlds", {}).get(key) if key else None
    if world is None:
        return None
    if getattr(world, "studio", None) is False:
        return "owner"
    from .damaged_save import web_summary
    views = getattr(getattr(ctx, "window", None), "views", None)
    try:
        summary = web_summary(views[WORLDS], key)
    except (KeyError, IndexError, TypeError):
        return None
    role = summary.get("role") if isinstance(summary, dict) else None
    return role if isinstance(role, str) and role else None


def is_creator(ctx, key):
    """True or False when Connect knows whether the player here made the world ``key``, None while it doesn't."""
    role = role_here(ctx, key)
    return None if role is None else role == "owner"


def off_reason(view, hosting):
    """Why no command can be sent now, or ""."""
    word = view.status()[0]
    if word in OFF:
        return OFF[word]
    if hosting.busy:
        return BUSY
    return "" if view.running and view.evidence.phase in (Phase.READY, Phase.PLAYING) else OFF_OTHER


def words(command, result):
    """(title, text) for what came of ``command``: never "Done", only what is known."""
    look = LOOK[command.kind]
    saved = SAVED if result.saved else ""
    if result.outcome is Outcome.ANSWERED:
        # ARK's own words answer a typed command ("ListPlayers"); a ready one still says where to look.
        return "Sent. ARK answered:", ("" if command.kind is Kind.TYPED else look) + saved
    if result.outcome is Outcome.SILENT:
        return "Sent", SILENT + look + saved
    if result.outcome is Outcome.LOST:
        return "No answer from ARK", LOST + look + saved
    if result.outcome is Outcome.NOT_SAVED:
        nothing = "Nothing changed" if command.kind is Kind.WIPE else "The command wasn’t sent"
        return "Not sent", f"{nothing}: the world has to be saved safely first, and that didn’t work. {result.problem}"
    return "Not sent", result.problem + saved


class Said(QWidget):
    """What came of a command, right under what sent it. Nothing is said: it takes no room."""

    def __init__(self):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        self.title = label("", "row-title", wrap=True)
        column.addWidget(self.title)
        self.answer = label("", "mono", wrap=True)   # ARK's words (players' names among them): plain text
        self.answer.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.answer.setAccessibleName("ARK’s answer")
        column.addWidget(self.answer)
        self.text = label("", "small", wrap=True)
        column.addWidget(self.text)
        self.say("")

    def say(self, title, text="", answer=""):
        for part, value in ((self.title, title), (self.answer, answer), (self.text, text)):
            part.setText(value)
            set_shown(part, bool(value))
        set_shown(self, bool(title or text or answer))


class ServerCommands(QObject):
    """What the world's creator can do in the running world without opening ARK, as parts the Live tab puts where they
    belong: ``wipe`` (Respawn now, on the Wild creatures card), ``time`` (a card) and ``typed`` (a fold). They show
    while a world runs here and the player isn't known to be someone other than its creator."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        from .live_parts import SKIES, Sky
        from .parts import Dial
        self.ctx = ctx
        self.world = None       # (key, when it started) of the world the parts are about
        self.sending = None     # the command on its way: one at a time
        self.wipe = button("Respawn now", self.wipe_wild, "secondary")
        self.places = {kind: Said() for kind in Kind}
        self.at = self.places[Kind.TYPED]   # where something was said last

        self.time = QWidget()
        outer = QVBoxLayout(self.time)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, body = card(spacing=14, margins=(20, 18, 20, 18))
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(Dial("sun"), 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(label("Time of day", "row-heading"), 1)
        body.addLayout(top)
        body.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.skies = [Sky(*sky) for sky in SKIES]
        for sky in self.skies:
            sky.clicked.connect(lambda _checked=False, time=sky.time: self.set_time(time))
            row.addWidget(sky, 1)
        body.addLayout(row)
        body.addWidget(self.places[Kind.TIME])

        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 12, 0, 6)
        column.setSpacing(10)
        self.note = label("", "small", wrap=True)   # why nothing can be sent now
        column.addWidget(self.note)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.line = line_edit("For example ServerChat Hello")
        self.line.setAccessibleName("ARK command")
        self.line.setMaxLength(1000)   # a longer paste is refused with words, never cut into another command
        self.line.returnPressed.connect(self.send_typed)
        line.addWidget(self.line, 1)
        self.send = button("Send", self.send_typed, "secondary")
        self.send.setAccessibleName("Send the command")
        line.addWidget(self.send)
        column.addLayout(line)
        exact = QHBoxLayout()
        exact.setSpacing(8)
        exact.addWidget(label("Exact time of day", "body"), 1)
        self.clock = line_edit("08:00")
        self.clock.setAccessibleName("Time of day, hh:mm")
        self.clock.setMaxLength(8)
        self.clock.setFixedWidth(76)
        self.clock.returnPressed.connect(self.set_exact)
        exact.addWidget(self.clock)
        self.set_clock = button("Set time", self.set_exact, "secondary")
        exact.addWidget(self.set_clock)
        column.addLayout(exact)
        column.addWidget(self.places[Kind.TYPED])
        self.typed = FoldCard("Code", "ARK commands", rows=[inside])

        self.controls = (self.wipe, *self.skies, self.clock, self.set_clock, self.line, self.send)
        self.time.hide()
        self.typed.hide()

    def say(self, title, text="", answer="", place=None):
        """What came of a command, at ``place`` (where the last one was said when not given); nothing elsewhere."""
        self.at = place or self.at
        for spot in self.places.values():
            spot.say(*((title, text, answer) if spot is self.at else ("",)))

    # State ---------------------------------------------------------------------------------------------------
    def blocked(self):
        """(whether the card shows, why its controls are off or "")."""
        view, hosting = self.ctx.view, self.ctx.hosting
        if view is None or hosting is None or not hasattr(hosting, "submit") or not view.running:
            return False, OFF_OTHER
        mine = is_creator(self.ctx, view.evidence.world)
        if mine is not True:
            return mine is None, UNKNOWN_OWNER
        return True, off_reason(view, hosting)

    def refresh(self):
        shown, why = self.blocked()
        evidence = self.ctx.view.evidence if self.ctx.view is not None else None
        world = (evidence.world, evidence.started_at) if shown else None
        if world != self.world:   # another world, or none: what was typed and answered goes with the old one
            self.world = world
            self.say("")
            self.line.clear()
            self.clock.clear()
        if self.sending is not None:
            why = SAVING_FIRST if self.sending.saves_first else SENDING
        self.note.setText("" if self.sending is not None else why)
        set_shown(self.note, bool(self.note.text()))
        for control in self.controls:
            control.setEnabled(not why)
            control.setToolTip(plain_tip(why))
        loads = shown and self.ctx.view.status()[0] == "Starting"   # nothing to press before the world is up
        set_shown(self.wipe, shown)
        set_shown(self.time, shown and not loads)
        set_shown(self.typed, shown and not loads)
        self.offers = shown and not loads

    offers = False   # Respawn now can be pressed, or says why not

    # Sending -------------------------------------------------------------------------------------------------
    def wipe_wild(self):
        self.start(server_commands.wipe_wild_dinos(), WIPE_TITLE, WIPE_TEXT, "Respawn now")

    def set_time(self, time):
        self.start(server_commands.time_of_day(time))

    def set_exact(self):
        """The time typed beside Set time, said there too."""
        try:
            command = server_commands.time_of_day(self.clock.text())
        except Refused as error:
            self.say("Not sent", str(error), place=self.places[Kind.TYPED])
            return
        self.start(command, place=self.places[Kind.TYPED])

    def send_typed(self):
        if not self.line.text().strip():
            return
        try:
            command = server_commands.typed(self.line.text())
        except Refused as error:
            self.say("Not sent", str(error), place=self.places[Kind.TYPED])
            return
        name = server_commands.destructive(command.text)
        self.start(command, RISKY_TITLE, RISKY_TEXT.format(name=name), "Save and send")

    def start(self, command, title="", text="", action="", place=None):
        """Ask first when the command removes things, then send it, once."""
        world, place = self.world, place or self.places[command.kind]
        if self.sending is not None or self.blocked() != (True, ""):
            self.refresh()
            return
        if command.saves_first:
            if not confirm(self.wipe.window(), title, text, action, destructive=True) or not shiboken6.isValid(self):
                return
            # The question stood open for a while: the world may have stopped, or another one runs now.
            self.refresh()
            shown, why = self.blocked()
            if not shown or why or world != self.world:
                self.say("Not sent", why or server_commands.WORLD_GONE, place=place)
                return

        def done(result):
            self.sending = None
            if shiboken6.isValid(self):
                self.finished(command, result)

        self.sending = command
        self.say("", SAVING_FIRST if command.saves_first else SENDING, place=place)
        if not server_commands.submit(self.ctx.hosting, command, done):
            self.sending = None
            self.say("Not sent", BUSY)
        self.refresh()

    def finished(self, command, result):
        title, text = words(command, result)
        sent = result.outcome in (Outcome.ANSWERED, Outcome.SILENT, Outcome.LOST)
        if sent and command.kind is Kind.TYPED:
            self.line.clear()   # sent once: another Enter never sends it again
        self.refresh()
        if self.world is not None:
            note = " Only the start of ARK’s answer is shown." if result.cut else ""
            self.say(title, (text + note).strip(), result.answer)
        if not self.at.isVisible():   # the player went to another page, or the world ended: never ARK's own words
            tone = "info" if result.outcome in (Outcome.ANSWERED, Outcome.SILENT) else "warning"
            here = result.answer and self.world is not None
            self.ctx.toast("Sent" if result.answer else title,
                           f"ARK’s answer is on the world’s Live tab. {text}".strip() if here else text, tone)
