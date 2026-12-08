"""What a world start is doing right now, step by step, with how long each step usually takes.

A start runs mostly in the background (sharever.app sends prepare, apply and start one after the
other, and ARK takes a while to load), so Worlds shows one small card while it runs: each step with
done / now / next, the current detail ("Mod 2 of 5: Checking for updates") and a "?" with the usual
time. It appears the moment Start is pressed and goes away once friends can join.
"""

import json
import os
import statistics
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QProgressBar

from ..components import Dot, card, hinted, label

STEPS = (
    ("Getting ready", "Connect asks sharever.app to start the world and checks this PC’s ARK server files. "
                      "Usually under a minute. When Steam has an update for the server files, it can take "
                      "5–15 minutes."),
    ("Downloading mods", "Connect downloads the world’s mods from the Steam Workshop: only mods that are new on "
                         "this PC or have an update. The first time this can take 5–15 minutes, depending on the "
                         "mods’ size and Steam’s speed. Later starts usually take under a minute."),
    ("Applying world settings", "Connect sets up the world with its settings from sharever.app, like the player "
                                "limit and the password. This takes a few seconds."),
    ("Loading the world", "ARK loads the map, the mods and the save. The first start of a world can take 5–15 "
                          "minutes, especially on a laptop. Later starts usually take 1–5 minutes."),
    ("Opening to friends", "Connect waits until the server answers on Sharever Network, usually 1–2 minutes "
                           "after loading. Friends can join as soon as it does."),
    ("Ready to join", "Your friends can join now: they press Join on this world in Sharever Connect."),
)
TOTAL_TEXT = "Usually 2–5 minutes. The first start of a world can take 10–20 minutes."
FILES, MODS, SETTINGS, SERVER, ANSWER, JOINABLE = range(len(STEPS))
ASKING = "Asking sharever.app to start it…"
KIND_STEPS = {"world.prepare": FILES, "world.applyConfig": SETTINGS, "world.start": SERVER}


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
        detail = progress.stage + (f" · {progress.detail}" if getattr(progress, "detail", "") else "")
        done, total = getattr(progress, "done", None), getattr(progress, "total", None)
    if phase == "RUNNING":
        return ANSWER, "", None, None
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


def took_text(seconds):
    return "under a minute" if seconds < 60 else f"about {max(1, round(seconds / 60))} min"


class StartSteps:
    """The card itself; ``set(title, state)`` with ``current_step``'s result, or None to hide it."""

    def __init__(self, history=None):
        self.history = history if history is not None else StepHistory(None)
        self.widget, layout = card(spacing=8, margins=(18, 14, 18, 14))
        self.widget.setAccessibleName("Start progress")
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = label("", "row-title")
        top.addWidget(self.title)
        top.addStretch()
        self.elapsed = label("", "small")
        top.addWidget(self.elapsed)
        layout.addLayout(top)
        self.expect = label(TOTAL_TEXT, "small", wrap=True)
        layout.addWidget(self.expect)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.dots, self.names, self.states, self.hints = [], [], [], []
        for index, (name, tip) in enumerate(STEPS):
            dot = Dot("neutral")
            name_label = hinted(name, tip, "body")   # the "?" right after the step's name, not in a column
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
        self.started = None
        self.step = None
        self.step_started = None   # when the current step began, if Connect saw it begin
        self.widget.hide()

    def set(self, title, state, now=None):
        now = time.monotonic() if now is None else now
        if state is None:
            if self.step == ANSWER and self.step_started is not None:
                self.history.record(ANSWER, now - self.step_started)   # the server answered: friends can join
            self.started = self.step = self.step_started = None
            self.widget.hide()
            return
        step, detail, done, total = state
        if self.started is None:
            self.started = now
            self.step_started = now if step == FILES else None   # joined mid-way: that step's time is unknown
            self.explain()
        elif step != self.step:
            if step > self.step and self.step_started is not None:
                self.history.record(self.step, now - self.step_started)
            self.step_started = now
        self.step = step
        self.title.setText(title)
        for index, (dot, state_label) in enumerate(zip(self.dots, self.states)):
            if index < step:
                dot.set_tone("success")
                state_label.setText("Done")
            elif index == step:
                dot.set_tone("warning")
                state_label.setText("Now")
            else:
                dot.set_tone("neutral")
                state_label.setText("")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(max(0, min(1000, 1000 * (done or 0) // total)))
        else:
            self.bar.setRange(0, 0)   # busy, no known amount
        self.tick()
        self.widget.show()

    def explain(self):
        """Each "?" and the total, with this PC's own times once it has some."""
        known = {index: self.history.expected(index) for index in range(len(STEPS) - 1)}
        for index, ((_, tip), mark) in enumerate(zip(STEPS, self.hints)):
            seconds = known.get(index)
            mark.tip_text = tip + (f" On this PC it took {took_text(seconds)} lately." if seconds is not None else "")
        if all(value is not None for value in known.values()):
            total = sum(known.values())
            self.expect.setText(f"Usually takes {took_text(total)} in total on this PC. The first start of a "
                                "world can take longer.")
        else:
            self.expect.setText(TOTAL_TEXT)

    def tick(self):
        if self.started is None:
            return
        seconds = int(time.monotonic() - self.started)
        self.elapsed.setText(f"{seconds // 60}:{seconds % 60:02d}")
