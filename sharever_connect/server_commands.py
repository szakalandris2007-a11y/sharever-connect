"""Commands the world's creator sends to the server running on this PC, from outside the game.

Two ready ones (wipe the wild dinos, set the time of day) are fixed templates like AdminCommand; the third kind is
one typed line, checked by ``refusal``. The planned respawn (wild_wipe_host) sends its wipe with ``wipe``. They go only
to ARK's control port on 127.0.0.1, through the same checks as Connect's own commands (ArkHosting._command).
sharever.app has no command that ends here: command_execution builds AdminCommands, and nothing in it knows this
module.

What was typed and what ARK answered are never logged or stored: only the kind of command and its outcome are."""

import logging
import re
from dataclasses import dataclass, field
from enum import Enum

from .ark_hosting import HOST_ERRORS, Phase
from .ark_local_protocol import ObservationError, _control
from .preparation_io import PrepareCancelled, PrepareError

log = logging.getLogger("sharever_connect.server_commands")

LIMIT = 200                 # characters in a typed command
ANSWER_CHARS, ANSWER_LINES = 1500, 15   # as much of ARK's answer as is shown
REPLY_SECONDS = 8           # how long ARK gets to answer
SLOW_REPLY_SECONDS = 20     # ... after something big, like wiping every wild creature
WIPE = "DestroyWildDinos"
TIME = "SetTimeOfDay"


class Refused(ValueError):
    """The command isn't sent; the message says why and names the button to use instead."""


# The rules for a typed command -----------------------------------------------------------------------------------
# ARK reads command names whatever their capitals, runs what follows "cheat" or "admincheat", and takes "a|b" as two
# commands. Its engine ends a name at the first character that is no letter or digit ("exit;" and "exit.x" still
# exit) and takes quotes off a name, so a name here is plain letters and digits, and its first part counts too.
PREFIXES = frozenset(("cheat", "admincheat", "scriptcommand", "sendtoconsole", "consolecommand", "servercommand",
                      "executeconsolecommand"))
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.]*")
FIRST_PART = re.compile(r"[a-z0-9]+")

STOPS = frozenset(("doexit", "exit", "quit", "doquit", "shutdown", "doshutdown", "stopserver", "restart", "openmap",
                   "restartserver", "dorestartlevel", "restartlevel", "servertravel", "clienttravel", "seamlesstravel",
                   "travel", "open", "start", "disconnect", "reconnect", "crash", "debug", "gpf", "hang"))
STOP_STARTS = ("exit", "doexit", "quit", "shutdown")
SAVES = frozenset(("saveworld", "savegame", "doautosave", "loadgame", "loadworld"))
# They set a password, or read and write any of the server's own values, the passwords among them.
SECRETS = frozenset(("enablecheats", "adminlogin", "login", "get", "getall", "set", "setnopec", "display", "displayall",
                     "obj", "listprops", "editactor", "editdefault", "editobject", "editarchetype"))
LISTS = frozenset(("allowplayertojoinnocheck", "disallowplayertojoinnocheck"))
LIST_WORDS = ("joinnocheck", "whitelist", "allowedcheater", "cheatersteamid", "exclusivejoin", "adminlist")
RUNNERS = frozenset(("exec", "ke", "ce", "setbind", "bind"))   # they run commands Connect can't see or check
CHAT = frozenset(("serverchat", "serverchatto", "serverchattoplayer", "broadcast", "setmessageoftheday"))

ONE_LINE = f"Use one line of plain text, up to {LIMIT} characters."
NO_NAME = "Start with the command’s name, for example ServerChat."
USE_STOP = "This stops the server without saving. Use Save and stop at the top of the page."
USE_SAVE = "Use Save now at the top of the page: it also checks the save."
USE_PASSWORD = ("Connect doesn’t send commands with passwords. Change the server password on the world’s Settings "
                "tab.")
USE_PEOPLE = ("Change this on the world’s People tab. Otherwise the next start undoes it.")
NO_RUNNER = "Connect can’t check the commands inside this one. Type the command itself."

DESTRUCTIVE = frozenset((
    "destroywilddinos", "destroywilddinoclasses", "destroyall", "destroyallenemies", "destroymytarget",
    "destroystructures", "destroytribeid", "destroytribeiddinos", "destroytribeidplayers", "destroytribeidstructures",
    "destroytribeidstructureslessthan", "destroytribedinos", "destroytribeplayers", "destroytribestructures",
    "destroytribestructureslessthan", "killaoe", "killplayer", "kill", "suicide", "clearplayerinventory",
    "takeallstructure", "takealldino", "taketribe", "forceplayertojointribe", "forcejointribe", "removetribeadmin",
    "defeatboss", "defeatallbosses"))
# Other names that say it themselves: a mod's command, or one Connect doesn't know.
DESTRUCTIVE_STARTS = ("destroy", "kill", "wipe", "delete", "remove", "erase", "reset", "takeall", "clearplayer",
                      "clearall", "cleartribe", "defeat")


def _commands(text):
    """``text`` as [(name, its first part, what follows)], lower case, "cheat" and the like taken off."""
    found = []
    for piece in text.split("|"):
        words = piece.split()
        while words and words[0].casefold() in PREFIXES:
            words.pop(0)
        if not words or not NAME.fullmatch(words[0]):
            raise Refused(NO_NAME)
        name = words[0].lower()
        found.append((name, FIRST_PART.match(name)[0], " ".join(words[1:]).casefold()))
    return found


def _refusal(name, rest):
    if name in STOPS or name.startswith(STOP_STARTS) or name.endswith("travel"):
        return USE_STOP
    if name in SAVES:
        return USE_SAVE
    if name in LISTS or any(word in name for word in LIST_WORDS):
        return USE_PEOPLE
    if name in RUNNERS:
        return NO_RUNNER
    if name in SECRETS or "password" in name or "password" in rest and name not in CHAT:
        return USE_PASSWORD
    return ""


def refusal(text):
    """Why ``text`` can't be sent as a typed command ("" when it can)."""
    if not isinstance(text, str) or not 1 <= len(text) <= LIMIT or text != text.strip() or not text.isprintable():
        return ONE_LINE
    try:
        commands = _commands(text)
    except Refused as error:
        return str(error)
    for name, first, rest in commands:
        why = _refusal(name, rest) or _refusal(first, rest)
        if why:
            return why
    return ""


def destructive(text):
    """The name of the first command in ``text`` known to remove things from the world for good, or ""."""
    for piece, (name, first, _) in zip(text.split("|"), _commands(text)):
        if any(part in DESTRUCTIVE or part.startswith(DESTRUCTIVE_STARTS) for part in (name, first)):
            return next(word for word in piece.split() if word.lower() == name)
    return ""


class Kind(Enum):
    WIPE = "wipe wild dinos"
    TIME = "time of day"
    TYPED = "typed"


CLOCK = re.compile(r"([01]?[0-9]|2[0-3]):([0-5][0-9])")
BAD_TIME = "Write the time as hh:mm, from 00:00 to 23:59, for example 08:00."


@dataclass(frozen=True)
class ServerCommand:
    """One command for the running server: a fixed template, or a typed line that passed ``refusal``."""
    kind: Kind
    text: str = field(repr=False)   # never in a log or a traceback

    def __post_init__(self):
        if self.kind is Kind.WIPE:
            why = "" if self.text == WIPE else ONE_LINE
        elif self.kind is Kind.TIME:
            name, _, clock = self.text.partition(" ")
            why = "" if name == TIME and len(clock) == 5 and CLOCK.fullmatch(clock) else BAD_TIME
        elif self.kind is Kind.TYPED:
            why = refusal(self.text)
        else:
            why = ONE_LINE
        if why:
            raise Refused(why)

    @property
    def saves_first(self):
        return self.kind is Kind.WIPE or self.kind is Kind.TYPED and bool(destructive(self.text))

    @property
    def wipes_wild(self):
        """Every wild creature goes: the planned respawn starts to count again."""
        return self.kind is Kind.WIPE or self.kind is Kind.TYPED and any(
            WIPE.lower() in (name, first) for name, first, _ in _commands(self.text))


def wipe_wild_dinos():
    return ServerCommand(Kind.WIPE, WIPE)


def time_of_day(clock):
    match = CLOCK.fullmatch(clock.strip()) if isinstance(clock, str) and clock.isascii() else None
    if match is None:
        raise Refused(BAD_TIME)
    return ServerCommand(Kind.TIME, f"{TIME} {int(match[1]):02d}:{match[2]}")


def typed(text):
    return ServerCommand(Kind.TYPED, text.strip() if isinstance(text, str) else text)


# Sending ---------------------------------------------------------------------------------------------------------
class Outcome(Enum):
    ANSWERED = "ARK answered"
    SILENT = "sent, ARK said nothing about it"      # what it says after success and after nonsense alike
    LOST = "sent, no answer came back"              # it may have worked
    NOT_SENT = "not sent"
    NOT_SAVED = "not sent, because the save before it failed"


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    answer: str = field(default="", repr=False)   # ARK's words, plain text, cut to what is shown
    problem: str = ""     # why it wasn't sent
    cut: bool = False     # ARK said more than is shown
    saved: bool = False   # a proven save, with its copy, was made right before


CLOSING = "Connect is closing, so nothing was sent."
WORLD_GONE = "The world stopped, so nothing was sent."
NOT_READY = "The world isn’t answering right now, so nothing was sent. Try again in a moment."
UNREACHED = "The server didn’t answer, so nothing was sent. Try again in a moment."


def shown_answer(raw, password=""):
    """(ARK's answer as plain text, whether it was cut); "" for the empty answer it gives after anything."""
    text = raw.decode("utf-8", "replace")
    if password:
        text = text.replace(password, "•••")
    lines = ["".join(char if char.isprintable() else " " for char in line).rstrip() for line in text.splitlines()]
    text = "\n".join(lines).strip()
    plain = re.sub(r"[^a-z]+", " ", text.casefold()).strip()
    if not plain and not any(char.isalnum() for char in text) or plain == "server received but no response":
        return "", False
    lines = text.split("\n")
    short = "\n".join(lines[:ANSWER_LINES])[:ANSWER_CHARS].rstrip()
    return short, short != text


def _ready(engine, run):
    """Why nothing can be sent to ``run`` now ("" when it can): only a world that is up and answers."""
    if run is None or run.world not in engine.worlds or run.exit_requested:
        return WORLD_GONE
    if run.studio_scope is not None and engine._superseded(run.studio_scope):
        return "This world moved to another PC, so nothing was sent."
    if run.ready is False or engine.evidence.phase not in (Phase.READY, Phase.PLAYING):
        return NOT_READY
    return ""


def _save_first(engine, run, closed):
    """Save as Save now does. "" once the save is proven on disk and its copy is kept, else why not."""
    def guard():
        if closed():
            raise PrepareCancelled(CLOSING)

    try:
        engine.save(guard=guard)
    except Exception as error:   # noqa: BLE001 - whatever went wrong, there is no proven save
        log.warning("The save before a server command wasn’t proven (%s)", type(error).__name__)
        try:
            engine.observe()   # the page leaves "Saving"
        except Exception:   # noqa: BLE001 - the next look, seconds later, tells
            pass
        return str(error) if isinstance(error, PrepareError) else "The save couldn’t be confirmed."
    return engine.save_notice   # "" unless its copy couldn't be kept: ARK's next save would then leave nothing to go
    # back to


def carry_out(engine, command, closed=lambda: False):
    """Run ``command`` on the world running here and say honestly what came of it (hosting thread; never raises).
    It is sent once at most: a lost answer is never followed by another try."""
    run = engine.run
    result = _carry_out(engine, command, closed)
    log.info("Server command (%s): %s", command.kind.value, result.outcome.value)
    if command.wipes_wild and result.outcome in (Outcome.ANSWERED, Outcome.SILENT, Outcome.LOST):
        engine.respawns.by_hand(run.nonce)
    return result


def _carry_out(engine, command, closed):
    run = engine.run
    problem = _ready(engine, run)
    if problem:
        return Result(Outcome.NOT_SENT, problem=problem)
    saved = False
    if command.saves_first:
        problem = _save_first(engine, run, closed)
        if problem:
            return Result(Outcome.NOT_SAVED, problem=problem)
        saved, nonce, run = True, run.nonce, engine.run
        problem = _ready(engine, run) if run is not None and run.nonce == nonce else WORLD_GONE
        if problem:
            return Result(Outcome.NOT_SENT, problem=problem, saved=True)
    if closed():
        return Result(Outcome.NOT_SENT, problem=CLOSING, saved=saved)
    sent = []

    def send(port, password):
        raw = _control(port, password, command.text.encode("utf-8"), sending=lambda: sent.append(True),
                       reply_seconds=SLOW_REPLY_SECONDS if command.saves_first else REPLY_SECONDS)
        return shown_answer(raw, password)

    try:
        answer, cut = engine._command(run, engine.worlds[run.world], None, send=send)
    except Exception as error:   # noqa: BLE001 - every end has its own honest words
        if not isinstance(error, HOST_ERRORS):
            log.warning("A server command ended unexpectedly (%s)", type(error).__name__)   # never its text
        if sent:
            return Result(Outcome.LOST, saved=saved)
        known = isinstance(error, (PrepareError, ObservationError))
        return Result(Outcome.NOT_SENT, problem=str(error) if known else UNREACHED, saved=saved)
    return Result(Outcome.ANSWERED if answer else Outcome.SILENT, answer=answer, cut=cut, saved=saved)


def wipe(engine, run, world):
    """Wipe the wild creatures for the planned respawn, which has saved and checked before (hosting thread; never
    raises). SILENT: ARK took it. LOST: it went out and may have worked. NOT_SENT: it certainly didn't."""
    sent = []

    def send(port, password):
        _control(port, password, WIPE.encode("ascii"), sending=lambda: sent.append(True),
                 reply_seconds=SLOW_REPLY_SECONDS)

    try:
        engine._command(run, world, None, send=send)
    except Exception:   # noqa: BLE001 - only whether it went out matters
        return Outcome.LOST if sent else Outcome.NOT_SENT
    return Outcome.SILENT


def submit(hosting, command, done):
    """Send ``command`` on the hosting thread; ``done(result)`` on the UI thread. False (and never calls back) while
    another step runs. As a step of its own it keeps Save, Stop and the timed look at the server waiting."""
    if not isinstance(command, ServerCommand):
        raise ValueError("Unsupported server command.")

    def step():
        result = carry_out(hosting.engine, command, lambda: hosting.closed)
        hosting.assistant_seen.emit(done, (result,))   # HostingJobs' way back to the UI thread (as for admin())

    return bool(hosting.submit(step, action=True))
