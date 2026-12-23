"""What a world start is doing right now, step by step, with how long each step usually takes.

A start runs mostly in the background (sharever.app sends prepare, apply and start one after the
other, and ARK takes a while to load), so Worlds shows one small card while it runs: each step with
done / now / next, the current detail ("Mod 2 of 5: Checking for updates") and a "?" with the usual
time. It appears the moment Start is pressed and goes away once friends can join.
"""

import json
import os
import re
import statistics
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QProgressBar

from ..ark_hosting import RCON_WAIT
from ..components import Dot, button, card, hinted, label

# Names say what really happens at each step, without promised times: the "?" shows how long the step took
# on this PC lately, once Connect has seen it (0.4.8: "Usually 2–5 minutes" and step names that didn't match
# what the PC was doing; most of a start is ARK loading, after its server program is up).
STEPS = (
    ("Getting ready", "Connect asks sharever.app to start the world and checks this PC’s ARK server files. "
                      "When Steam has an update for the server files, Connect downloads it first."),
    ("Checking mods", "Connect checks the world’s mods and downloads only mods that are new on this PC or have "
                      "an update on the Steam Workshop. Mods already here are only checked."),
    ("Applying world settings", "Connect sets up the world with its settings from sharever.app, like the player "
                                "limit and the password."),
    ("Starting the ARK server", "ARK’s server program starts and begins loading the map."),
    ("Loading the world", "ARK loads the map, the mods and the save, then opens its controls so Connect can "
                          "save and let friends in. This is usually the longest step, and the first start of a "
                          "world takes longest."),
    ("Ready to join", "Your friends can join now, from this world in Sharever Connect."),
)
TOTAL_TEXT = "The first start takes longest. After that, Connect knows how long each step takes on this PC."
FILES, MODS, SETTINGS, SERVER, ANSWER, JOINABLE = range(len(STEPS))
ASKING = "Asking sharever.app to start it…"
KIND_STEPS = {"world.prepare": FILES, "world.applyConfig": SETTINGS, "world.start": SERVER}
FAILED = "Didn’t finish"
NOW = "In progress"
SAVE_SAFE = "Nothing was lost. Your save is safe."
_MOD_NUMBER = re.compile(r"\b(mod|Mod|Workshop item) ([0-9]{4,20})\b")


STOPPABLE_KINDS = ("world.prepare", "world.start")
CANCEL_LATER = "You can cancel as soon as this step is done."   # why Cancel start is off for a moment
QUIET_HINT = ("ARK hasn’t made progress loading for 3 minutes. On some PCs ARK only loads when its window can "
              "show. Start again with the server window shown; Connect remembers it for this PC.")
STOP_STARTING = ("The world hasn’t finished loading, so nobody has played and ARK hasn’t saved anything. Its "
                 "last save stays exactly as it is. You can start it again afterwards.")


def can_stop_start(hosting):
    """A start can be stopped now: a web start is preparing or starting here, or ARK still loads the world."""
    if hosting is None:
        return False
    if getattr(hosting, "web_kind", None) in STOPPABLE_KINDS:
        return True
    return bool(getattr(getattr(hosting, "evidence", None), "loading", False))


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


def current_step(ctx, requested=False):
    """(step, detail, done, total) for the start under way, or None when nothing is starting."""
    hosting = ctx.hosting
    if hosting is None:
        return None
    evidence = getattr(hosting, "evidence", None)
    phase = getattr(getattr(evidence, "phase", None), "name", "")
    progress = getattr(hosting, "web_progress", None)
    kind = getattr(hosting, "web_kind", None)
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
        return FILES, ASKING, None, None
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


class StartBlocked:
    """Why a Start can't go ahead, on one card: a title, what holds it and how it clears, its buttons
    (the first is the main one) and Close. No steps, no progress: nothing is starting."""

    def __init__(self, on_close=None):
        self.on_close = on_close
        self.widget, layout = card(spacing=8, margins=(18, 14, 18, 14))
        self.widget.setAccessibleName("Why this world can’t start")
        self.title = label("", "row-title", wrap=True)
        layout.addWidget(self.title)
        self.text = label("", "small", wrap=True)
        layout.addWidget(self.text)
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
    """The card itself; ``set(title, state)`` with ``current_step``'s result, or None to hide it."""

    def __init__(self, history=None, *, steps=STEPS, total=TOTAL_TEXT, name="Start progress"):
        self.history = history if history is not None else StepHistory(None)
        self.steps_def, self.total_text = tuple(steps), total
        self.widget, layout = card(spacing=8, margins=(18, 14, 18, 14))
        self.widget.setAccessibleName(name)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = label("", "row-title")
        top.addWidget(self.title)
        top.addStretch()
        self.elapsed = label("", "small")
        top.addWidget(self.elapsed)
        layout.addLayout(top)
        self.expect = label(total, "small", wrap=True)
        layout.addWidget(self.expect)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.dots, self.names, self.states, self.hints = [], [], [], []
        for index, (step_name, tip) in enumerate(self.steps_def):
            dot = Dot("neutral")
            name_label = hinted(step_name, tip, "body")   # the "?" right after the step's name, not in a column
            state = label("", "small")
            grid.addWidget(dot, index, 0)
            grid.addWidget(name_label, index, 1)
            mark = name_label.mark
            self.hints.append(mark)
            grid.addWidget(state, index, 2)
            self.dots.append(dot)
            self.names.append(name_label)
            self.states.append(state)
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)
        self.detail = label("", "small", wrap=True)
        layout.addWidget(self.detail)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        layout.addWidget(self.bar)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.retry = button("Try again", self._retry, "primary")
        self.more = button("Details", self._details, "secondary")
        self.close = button("Close", self._close, "ghost")
        # Stop starting (0.4.8): at every step of a start, so a stuck start never has to be waited out.
        self.stop = button("Cancel start", self._stop, "secondary")
        self.stop.setToolTip("End this start. The world’s last save stays as it is.")
        actions.addWidget(self.stop)
        # 0.4.8: a hidden ARK that writes nothing for minutes: start it again the way a hand start worked.
        self.shown_retry = button("Start again with the server window shown", self._shown_retry, "secondary")
        self.shown_retry.setToolTip("Stops this start. Then press Start again: ARK starts with its window "
                                    "shown on this PC. Change it in Settings.")
        self.on_shown_retry = None
        self.shown_retry.setVisible(False)
        actions.addWidget(self.shown_retry)
        actions.addWidget(self.retry)
        actions.addWidget(self.more)
        actions.addStretch()
        actions.addWidget(self.close)
        layout.addLayout(actions)
        self.retry.hide()
        self.more.hide()
        self.close.hide()
        self.stop.hide()
        self.on_retry = self.on_details = self.on_close = self.on_stop = None
        self.failed = False
        self.took = {}             # step -> seconds it took in this start
        self.started = None
        self.step = None
        self.step_started = None   # when the current step began, if Connect saw it begin
        self.widget.hide()

    def _stop(self):
        if callable(self.on_stop):
            self.on_stop()

    def _shown_retry(self):
        if callable(self.on_shown_retry):
            self.on_shown_retry()

    def set_shown_retry(self, on_retry):
        """Offer to start again with ARK's window shown while ``on_retry`` is given (a quiet hidden start)."""
        self.on_shown_retry = on_retry
        self.shown_retry.setVisible(on_retry is not None and not self.failed and self.step is not None)
        if on_retry is not None and self.shown_retry.isVisible():
            self.detail.setText(QUIET_HINT)

    def set_stop(self, on_stop):
        """Offer Stop starting while ``on_stop`` is given (and the card shows a start, not a failure)."""
        self.on_stop = on_stop
        self.stop.setVisible(on_stop is not None and not self.failed and self.step is not None)

    def _retry(self):
        if callable(self.on_retry):
            self.on_retry()

    def _details(self):
        if callable(self.on_details):
            self.on_details()

    def _close(self):
        if callable(self.on_close):
            self.on_close()
        self._unfail()
        self.widget.hide()

    def fail(self, title, step, reason, retry, details, close=None, safe=False):
        """The start stopped at ``step``: say so and why, with Try again and Details (never "Asking…"), and
        Close when ``close`` is given (the card goes until the next start). ``safe``: the save wasn't
        touched, and the card says so. The usual time ("Usually 2–5 minutes") goes while it shows a failure."""
        self.failed = True
        self.on_retry, self.on_details, self.on_close = retry, details, close
        self.title.setText(title)
        for index, (dot, state_label) in enumerate(zip(self.dots, self.states)):
            if index < step:
                dot.set_tone("success")
                state_label.setText("Done")
            elif index == step:
                dot.set_tone("error")
                state_label.setText(FAILED)
            else:
                dot.set_tone("neutral")
                state_label.setText("")
        text = reason or "Connect couldn’t finish this start."
        self.detail.setText(text + (" " + SAVE_SAFE if safe and SAVE_SAFE not in text else ""))
        self.detail.show()
        self.expect.hide()
        self.bar.hide()
        self.elapsed.setText("")
        self.retry.show()
        self.stop.hide()
        self.more.setVisible(details is not None)
        self.close.setVisible(close is not None)
        self.started = self.step = self.step_started = None
        self.widget.show()

    def _unfail(self):
        if self.failed:
            self.failed = False
            self.retry.hide()
            self.more.hide()
            self.close.hide()
            self.bar.show()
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
        for index, (dot, state_label) in enumerate(zip(self.dots, self.states)):
            if index < step:
                dot.set_tone("success")
                took = getattr(self, "took", {}).get(index)
                state_label.setText("Done" + (f" · {clock(took)}" if took is not None else ""))
            elif index == step:
                dot.set_tone("warning")
                state_label.setText(NOW)
            else:
                dot.set_tone("neutral")
                state_label.setText("")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(max(0, min(1000, 1000 * (done or 0) // total)))
            self.bar.show()
        else:
            self.bar.hide()   # no known amount: the step's "In progress" and the clock show it's going
        self.tick()
        self.widget.show()

    def explain(self):
        """Each "?" and the total, with this PC's own times once it has some."""
        known = {index: self.history.expected(index) for index in range(len(self.steps_def) - 1)}
        for index, ((_, tip), mark) in enumerate(zip(self.steps_def, self.hints)):
            seconds = known.get(index)
            mark.tip_text = tip + (f" On this PC it took {took_text(seconds)} lately." if seconds is not None else "")
        if all(value is not None for value in known.values()):
            total = sum(known.values())
            self.expect.setText(f"Usually takes {took_text(total)} in total on this PC. The first start of a "
                                "world can take longer.")
        else:
            self.expect.setText(self.total_text)

    def tick(self):
        if self.started is None:
            return
        now = time.monotonic()
        self.elapsed.setText(clock(now - self.started))
        if self.step is not None and not self.failed and 0 <= self.step < len(self.states):
            # The running step's own clock, and what it took on this PC lately.
            own = clock(now - self.step_started) if self.step_started is not None else ""
            usual = self.history.expected(self.step)
            self.states[self.step].setText(NOW + (f" · {own}" if own else "") +
                                           (f" (usually {took_text(usual)} here)" if usual is not None else ""))
