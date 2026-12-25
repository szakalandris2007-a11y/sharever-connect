"""What a world start is doing right now, step by step, with how long each step usually takes.

A start runs mostly in the background (sharever.app sends prepare, apply and start one after the
other, and ARK takes a while to load), so the world's own page shows one small card while it runs: each step
with done / now / next, the current detail ("Mod 2 of 5: Checking for updates") and a "?" with the usual
time. It appears once the start is accepted and goes away once friends can join. Worlds (views.worlds) works out
what it says, for the world's card and for its page alike; the page (views.world_page) shows it.
"""

import json
import os
import re
import statistics
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..ark_firewall import ASKING as ASKING_WINDOWS
from ..ark_hosting import RCON_WAIT
from ..ark_worlds import CHECK_PLACE
from ..components import button, card, hinted, icon_pixmap, label, repolish
from .step_track import Amount, Ring, StepTrack

# Names say what really happens at each step, without promised times: the "?" shows how long the step took
# on this PC lately, once Connect has seen it (0.4.8: "Usually 2–5 minutes" and step names that didn't match
# what the PC was doing; most of a start is ARK loading, after its server program is up).
STEPS = (
    ("Getting ready", "Connect checks the ARK server files on this PC and updates them if the save needs it. To "
                      f"update them yourself: {CHECK_PLACE}."),
    ("Checking mods", "Only new or updated mods are downloaded."),
    ("Applying world settings", "The world gets its settings, like the player limit and the password."),
    ("Starting the ARK server", "ARK’s server program starts and begins loading the map."),
    ("Loading the world", "ARK loads the map, the mods and the save. Usually the longest step, most of all on the "
                          "first start."),
    ("Ready to join", "Your friends can join now, from this world in Sharever Connect."),
)
TOTAL_TEXT = "The first start takes longest"
# Each step's picture and its one word under it; the step under way has its whole name and its "?" below.
PLACES = (("Files", "gear"), ("Mods", "puzzle"), ("Settings", "wrench"), ("Server", "pc"), ("World", "globe"),
          ("Ready", "users"))
FILES, MODS, SETTINGS, SERVER, ANSWER, JOINABLE = range(len(STEPS))
ASKING = "Asking Sharever to start it…"
CHECKING = "Checking the game files…"   # a world that lives only on this PC: nobody is asked
KIND_STEPS = {"world.prepare": FILES, "world.applyConfig": SETTINGS, "world.start": SERVER}
FAILED = "Didn’t finish"
NOW = "In progress"
SAVE_SAFE = "Nothing was lost. Your save is safe."
CANCELLED = "Start cancelled"
UNCHANGED = "The world’s last save wasn’t changed."
_MOD_NUMBER = re.compile(r"\b(mod|Mod|Workshop item) ([0-9]{4,20})\b")


STOPPABLE_KINDS = ("world.prepare", "world.start")
UP = ("READY", "PLAYING")   # the phases of a world that is up
CANCEL_LATER = "You can cancel as soon as this step is done."   # why Cancel start is off for a moment
QUIET_HINT = ("ARK made no progress for 3 minutes. On some PCs it only loads when its window shows. Start again "
              "with the server window shown; Connect remembers it.")
STOP_STARTING = ("Nobody has played yet, so nothing is lost. The last save stays as it is.")


def can_stop_start(hosting):
    """A start can be stopped now: a web start is preparing or starting here, or ARK still loads the world. Not
    before its first step is here, not while its settings are applied, and not once the world is up."""
    if hosting is None:
        return False
    evidence = getattr(hosting, "evidence", None)
    if getattr(getattr(evidence, "phase", None), "name", "") in UP:
        return False   # people may be playing: Save and stop, although its start command is still finishing
    kind = getattr(hosting, "web_kind", None)
    if kind is not None:
        return kind in STOPPABLE_KINDS
    return bool(getattr(evidence, "loading", False)) and getattr(hosting, "busy", False) is not True


def cancelled_words(reason):
    """The one line to show when the player cancelled a start on this PC, or "" for any other end (a real failure)."""
    from ..ark_hosting import LOAD_STOPPED
    from ..command_execution import USER_STOPPED, USER_STOPPED_EARLIER, USER_STOPPED_LOADED
    return {**dict.fromkeys(USER_STOPPED_EARLIER, UNCHANGED), USER_STOPPED: UNCHANGED, LOAD_STOPPED: UNCHANGED,
            USER_STOPPED_LOADED: USER_STOPPED_LOADED}.get(reason, "")


def named_reason(ctx, text):
    """A failure's words with each Workshop item id as the mod's name, when Connect knows it ("Steam couldn’t
    download Structures Plus (S+)"). The number stays in Details. Unknown names keep "mod 731604991"."""

    def name(match):
        title = mod_title(ctx, match.group(2))
        return title if title != f"Mod {match.group(2)}" else match.group(0)

    return _MOD_NUMBER.sub(name, str(text or ""))


def mod_title(ctx, detail):
    """A progress detail as people read it: a Workshop item id becomes the mod's name ("Mod 731604991"
    when its name isn't known yet); anything else stays as it is."""
    detail = str(detail or "")
    if not detail.isdigit() or not 4 <= len(detail) <= 20:
        return detail
    mods = getattr(ctx, "client_mods", None)
    title = getattr(mods, "title", None)
    try:
        name = title(detail) if callable(title) else ""
    except Exception:   # noqa: BLE001  a name is a nicety
        name = ""
    return name or f"Mod {detail}"


def current_step(ctx, requested=False, local=False):
    """(step, detail, done, total) for the start under way, or None when nothing is starting. ``local``: the start
    asked for is of a world that lives only on this PC."""
    hosting = ctx.hosting
    if hosting is None:
        return None
    evidence = getattr(hosting, "evidence", None)
    phase = getattr(getattr(evidence, "phase", None), "name", "")
    progress = getattr(hosting, "web_progress", None)
    kind = getattr(hosting, "web_kind", None)
    if phase in UP and kind in (None, "world.start"):
        # The world is up. Its start command finishes a moment later, and its card said Starting until then while
        # other places said it runs (23 Dec).
        return None
    detail = ""
    done = total = None
    if progress is not None:
        named = mod_title(ctx, getattr(progress, "detail", ""))
        detail = progress.stage + (f" · {named}" if named else "")
        done, total = getattr(progress, "done", None), getattr(progress, "total", None)
    if phase == "RUNNING":
        # ARK runs but hasn't answered yet: it is still loading the world. Only once it answers and
        # Connect waits for its save controls is it the next step (0.4.8: a loading laptop showed
        # "Opening to friends" for 25 minutes).
        message = getattr(evidence, "message", "") or ""
        if message == RCON_WAIT:
            return ANSWER, "ARK is finishing loading the world", None, None
        memory = detail if "Low memory" in detail else ""
        return SERVER, "ARK is loading the map" + (" · " + memory.partition(". ")[2] if memory else ""), None, None
    if phase == "ATTENTION" and getattr(evidence, "process_running", None) is True and kind == "world.start":
        return SERVER, getattr(evidence, "message", "") or "ARK is loading the world", None, None
    if phase == "STARTING" and kind is None and getattr(evidence, "process_running", None) is False:
        return FILES, getattr(evidence, "message", "") or CHECKING, None, None   # a local start, before ARK's program
    if phase == "STARTING" and getattr(evidence, "message", "") == ASKING_WINDOWS:
        return SERVER, ASKING_WINDOWS, None, None
    if phase == "STARTING" or kind == "world.start":
        return SERVER, detail, done, total
    if kind == "world.prepare":
        return (MODS if progress is not None and progress.stage.startswith("Mod ") else FILES), detail, done, total
    if kind in KIND_STEPS:
        return KIND_STEPS[kind], detail, done, total
    preparation = getattr(ctx, "preparation", None)
    if requested and preparation is not None and getattr(preparation, "busy", False):
        return FILES, "Getting the ARK server files ready", None, None
    if requested and phase in ("STOPPED", "CRASHED", "ATTENTION", ""):
        return FILES, CHECKING if local else ASKING, None, None
    return None


class StepHistory:
    """How long each start step took on this PC, the last few times (kept for estimates only)."""

    KEEP = 5

    def __init__(self, path):
        self.path = Path(path) if path is not None else None

    def read(self):
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_bytes()[:64 * 1024])
            steps = data.get("steps") if isinstance(data, dict) and data.get("version") == 1 else None
            if isinstance(steps, dict):
                return {int(key): [v for v in values if type(v) in (int, float) and 0 <= v < 7200]
                        for key, values in steps.items()
                        if str(key).isdigit() and int(key) < len(STEPS) and isinstance(values, list)}
        except (OSError, ValueError):
            pass
        return {}

    def expected(self, step):
        """Seconds the step usually takes on this PC (median of its last times), or None before it has any."""
        values = self.read().get(step)
        return statistics.median(values) if values else None

    def record(self, step, seconds):
        if self.path is None or not 0 <= seconds < 7200:
            return
        steps = self.read()
        steps[step] = (steps.get(step, []) + [round(seconds, 1)])[-self.KEEP:]
        staged = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                staged = Path(file.name)
                json.dump({"version": 1, "steps": {str(key): value for key, value in steps.items()}}, file)
            os.replace(staged, self.path)
            staged = None
        except OSError:
            pass   # estimates are informational
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


def clock(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def took_text(seconds):
    return "under a minute" if seconds < 60 else f"about {max(1, round(seconds / 60))} min"


EDGES = (20, 18, 20, 18)   # px between a card's border and what it says


def told(ring, *words, end=()):
    """The top of a card about something that takes a while: its picture, its words under each other, ``end`` at the
    right."""
    line = QHBoxLayout()
    line.setSpacing(16)
    line.addWidget(ring, 0, Qt.AlignmentFlag.AlignVCenter)
    column = QVBoxLayout()
    column.setSpacing(3)
    column.addStretch(1)
    for item in words:
        column.addWidget(item)
    column.addStretch(1)
    line.addLayout(column, 1)
    for item in end:
        line.addWidget(item, 0, Qt.AlignmentFlag.AlignVCenter)
    return line


class StartBlocked:
    """Why a Start can't go ahead, on one card: a title, what holds it and how it clears, its buttons
    (the first is the main one) and Close. No steps, no progress: nothing is starting."""

    def __init__(self, on_close=None):
        self.on_close = on_close
        self.widget, layout = card(spacing=14, margins=EDGES)
        self.widget.setAccessibleName("Why this world can’t start")
        self.ring = Ring()
        self.title = label("", "section", wrap=True)
        self.text = label("", "muted", wrap=True)
        layout.addLayout(told(self.ring, self.title, self.text))
        self.row = QHBoxLayout()
        self.row.setSpacing(8)
        layout.addLayout(self.row)
        self.buttons = []
        self.close = button("Close", self._close, "ghost")
        self.shown = None
        self.widget.hide()

    def _close(self):
        if callable(self.on_close):
            self.on_close()

    def set(self, blocked):
        """``blocked``: {"title", "text", "actions": ((label, callback, kind), ...)}, or None to hide."""
        if not blocked:
            self.shown = None
            self.widget.hide()
            return
        shape = (blocked.get("title"), blocked.get("text"), tuple(label for label, _, _ in blocked.get("actions", ())))
        if shape != self.shown:
            self.shown = shape
            self.title.setText(blocked.get("title") or "")
            self.text.setText(blocked.get("text") or "")
            while self.row.count():
                item = self.row.takeAt(0)
                if item.widget() is not None and item.widget() is not self.close:
                    item.widget().hide()   # gone at once, not after the next paint
                    item.widget().deleteLater()
            self.buttons = []
            for text, callback, kind in blocked.get("actions", ()):
                action = button(text, lambda checked=False, c=callback: c(), kind)
                self.row.addWidget(action)
                self.buttons.append(action)
            self.row.addStretch()
            self.row.addWidget(self.close)
        self.widget.show()


class StartSteps:
    """The card itself; ``set(title, state)`` with ``current_step``'s result, or None to hide it. The steps are
    pictures on a line (StepTrack); only the one under way has words: its name, a "?" with what happens in it, what
    it does now, and the clock."""

    def __init__(self, history=None, *, steps=STEPS, places=PLACES, total=TOTAL_TEXT, name="Start progress"):
        self.history = history if history is not None else StepHistory(None)
        self.steps_def, self.total_text = tuple(steps), total
        self.widget, layout = card(spacing=16, margins=EDGES)
        self.widget.setAccessibleName(name)
        self.places = tuple(places)
        self.ring = Ring()
        self.title = label("", "section", wrap=True)   # only for an end: while it runs, the page's header says it starts
        self.title.hide()
        self.now = self.now_name = hinted("", "", "section")
        self.detail = label("", "muted", wrap=True)
        self.safe = QWidget()                          # after a failure: the one thing everybody wants to know first
        safe = QHBoxLayout(self.safe)
        safe.setContentsMargins(0, 3, 0, 0)
        safe.setSpacing(6)
        shield = label("", "small")
        shield.setPixmap(icon_pixmap("Shield", "success", 16))
        safe.addWidget(shield)
        self.safe_words = label(SAVE_SAFE, "body")
        safe.addWidget(self.safe_words, 1)
        self.safe.hide()
        self.clock = QWidget()
        times = QVBoxLayout(self.clock)
        times.setContentsMargins(0, 0, 0, 0)
        times.setSpacing(3)
        self.elapsed = label("", "section")
        self.elapsed.setAlignment(Qt.AlignmentFlag.AlignRight)
        times.addWidget(self.elapsed)
        self.expect = label(total, "small")
        self.expect.setAlignment(Qt.AlignmentFlag.AlignRight)
        times.addWidget(self.expect)
        layout.addLayout(told(self.ring, self.title, self.now, self.detail, self.safe, end=(self.clock,)))
        self.track = StepTrack(places)
        self.states = self.track.places
        self.tips = [tip for _name, tip in self.steps_def]
        layout.addWidget(self.track)
        self.bar = Amount(self.ring, self.track)
        self.actions = QWidget()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.fix = button("", self._fix, "primary")   # what has to happen before another try
        self.on_fix = None
        self.retry = button("Try again", self._retry, "primary")
        self.more = button("Details", self._details, "secondary")
        self.close = button("Close", self._close, "ghost")
        # Cancel start is the page's main button above this card (world_page.show_cancel): always in sight, at every
        # step, and only once.
        # 0.4.8: a hidden ARK that writes nothing for minutes: start it again the way a hand start worked.
        self.shown_retry = button("Start again with the server window shown", self._shown_retry, "secondary")
        self.shown_retry.setToolTip("Stops this start. Press Start again and ARK starts with its window shown.")
        self.on_shown_retry = None
        self.shown_retry.setVisible(False)
        actions.addWidget(self.shown_retry)
        actions.addWidget(self.fix)
        actions.addWidget(self.retry)
        actions.addWidget(self.more)
        actions.addStretch()
        actions.addWidget(self.close)
        layout.addWidget(self.actions)
        self.actions.hide()
        self.fix.hide()
        self.retry.hide()
        self.more.hide()
        self.close.hide()
        self.on_retry = self.on_details = self.on_close = None
        self.failed = self.cancelled = False
        self.took = {}             # step -> seconds it took in this start
        self.started = None
        self.step = None
        self.step_started = None   # when the current step began, if Connect saw it begin
        self.widget.hide()

    def _shown_retry(self):
        if callable(self.on_shown_retry):
            self.on_shown_retry()

    def set_shown_retry(self, on_retry):
        """Offer to start again with ARK's window shown while ``on_retry`` is given (a quiet hidden start)."""
        self.on_shown_retry = on_retry
        offered = on_retry is not None and not self.failed and self.step is not None
        self.shown_retry.setVisible(offered)
        if not (self.failed or self.cancelled):
            self.actions.setVisible(offered)   # a card without buttons has no empty line for them
        if offered:
            self.detail.setText(QUIET_HINT)

    def _retry(self):
        if callable(self.on_retry):
            self.on_retry()

    def _fix(self):
        if callable(self.on_fix):
            self.on_fix()

    def _details(self):
        if callable(self.on_details):
            self.on_details()

    def _close(self):
        if callable(self.on_close):
            self.on_close()
        self._unfail()
        self.widget.hide()

    def fail(self, title, step, reason, retry, details, close=None, safe=False, fix=None):
        """The start stopped at ``step``: say so and why, with Try again and Details (never "Asking…"), and
        Close when ``close`` is given (the card goes until the next start). ``safe``: the save wasn't
        touched, and the card says so. ``fix`` is what the reason needs first (views/repairs), as
        the main button: trying again without it only fails again. The usual time ("Usually 2–5 minutes") goes while it shows a failure."""
        if self.cancelled:
            self._unfail()
        self.failed = True
        self.on_retry, self.on_details, self.on_close = retry, details, close
        self.title.setText(title)
        self.title.show()
        self.ring.say("Alert", "error")
        self.track.show_at(step, "error", FAILED)
        self.now.hide()
        text = reason or "Connect couldn’t finish this start."
        self.detail.setText(text)
        self.detail.show()
        self.safe.setVisible(safe and SAVE_SAFE not in text)
        self.clock.hide()
        self.expect.hide()
        self.bar.hide()
        self.elapsed.setText("")
        words, self.on_fix = fix or ("", None)
        self.fix.setText(words)
        self.fix.setVisible(fix is not None)
        kind = "primary" if fix is None else "secondary"   # one red button
        if self.retry.property("kind") != kind:
            self.retry.setProperty("kind", kind)
            repolish(self.retry)
        self.retry.show()
        self.shown_retry.hide()
        self.more.setVisible(details is not None)
        self.close.setVisible(close is not None)
        self.actions.show()
        self.started = self.step = self.step_started = None
        self.widget.show()

    def cancel(self, line, again, close):
        """The player cancelled the start: no failure. One quiet line, Start again and Close; no steps, no red."""
        if self.failed:
            self._unfail()
        self.cancelled = True
        self.on_retry, self.on_details, self.on_close = again, None, close
        self.title.setText(CANCELLED)
        self.title.show()
        self.ring.say("Stop", "neutral")
        self.clock.hide()
        self.safe.hide()
        self.detail.setText(line)
        self.detail.show()
        self.elapsed.setText("")
        self._show_steps(False)
        for item in (self.expect, self.bar, self.fix, self.more, self.shown_retry):
            item.hide()
        self.retry.setText("Start again")
        if self.retry.property("kind") != "secondary":   # the page's own Start is the red one
            self.retry.setProperty("kind", "secondary")
            repolish(self.retry)
        self.retry.show()
        self.close.show()
        self.actions.show()
        self.started = self.step = self.step_started = None
        self.widget.show()

    def _show_steps(self, shown):
        self.track.setVisible(shown)
        if not shown:
            self.now.hide()

    def _unfail(self):
        if self.cancelled:
            self._show_steps(True)
            self.retry.setText("Try again")
        if self.failed or self.cancelled:
            self.failed = self.cancelled = False
            self.fix.hide()
            self.retry.hide()
            self.more.hide()
            self.close.hide()
            self.actions.hide()
            self.title.hide()
            self.safe.hide()
            self.clock.show()
            self.now.show()
            self.expect.show()

    def set(self, title, state, now=None):
        now = time.monotonic() if now is None else now
        self._unfail()   # a new start, or nothing starting: the failure is over (Worlds decides, refresh_steps)
        if state is None:
            if self.step == ANSWER and self.step_started is not None:
                self.history.record(ANSWER, now - self.step_started)   # the server answered: friends can join
            self.started = self.step = self.step_started = None
            self.widget.hide()
            return
        step, detail, done, total = state
        if self.started is None:
            self.started = now
            self.took = {}
            self.step_started = now if step == FILES else None   # joined mid-way: that step's time is unknown
            self.explain()
        elif step < self.step:
            # A start only goes forward: a step already done is never shown as running again (0.4.8: the
            # card jumped back). The words of what happens now stay.
            step = self.step
        elif step != self.step:
            if self.step_started is not None:
                self.took[self.step] = now - self.step_started
                self.history.record(self.step, now - self.step_started)
            self.step_started = now
        self.step = step
        self.title.setText(title)
        took = getattr(self, "took", {})
        self.track.show_at(step, "warning", NOW,
                           lambda index: "Done" + (f" · {clock(took[index])}" if index in took else ""))
        self.now_name.setText(self.steps_def[step][0])
        self.now_name.set_tip(self.tips[step])
        self.now.show()
        self.detail.setText(detail or " ")   # an empty line keeps its place, so the card's height stays
        self.detail.show()
        self.bar.set(done, total)   # with no known amount the ring turns, and the clock shows it's going
        self.ring.say(self.places[min(step, len(self.places) - 1)][1], "warning", self.bar.share)
        self.tick()
        self.widget.show()

    def explain(self):
        """Each step's "?" and the total, with this PC's own times once it has some."""
        known = {index: self.history.expected(index) for index in range(len(self.steps_def) - 1)}
        for index, (_name, tip) in enumerate(self.steps_def):
            seconds = known.get(index)
            self.tips[index] = tip + (f" On this PC it took {took_text(seconds)} lately." if seconds is not None
                                      else "")
        if all(value is not None for value in known.values()):
            total = sum(known.values())
            self.expect.setText(f"Usually {took_text(total)} on this PC")
        else:
            self.expect.setText(self.total_text)

    def tick(self):
        if self.started is None:
            return
        now = time.monotonic()
        self.elapsed.setText(clock(now - self.started))   # of the whole start
        if self.step is not None and not self.failed and 0 <= self.step < len(self.states):
            # The running step's own clock, and what it took on this PC lately (for a screen reader).
            own = clock(now - self.step_started) if self.step_started is not None else ""
            usual = self.history.expected(self.step)
            self.states[self.step].words = (NOW + (f" · {own}" if own else "") +
                                            (f" (usually {took_text(usual)} here)" if usual is not None else ""))
