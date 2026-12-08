"""What a world start is doing right now, step by step, with how long each step usually takes.

A start runs mostly in the background (sharever.app sends prepare, apply and start one after the
other, and ARK takes a while to load), so Worlds shows one small card while it runs: each step with
done / now / next, the current detail ("Mod 2 of 5: Checking for updates") and a "?" with the usual
time. It appears the moment Start is pressed and goes away once friends can join.
"""

import time

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QProgressBar

from ..components import Dot, card, hint, label

STEPS = (
    ("Checking files", "Connect checks the ARK server files. The first time, it downloads them, which takes "
                       "about 10–15 minutes. After that, this step takes a few seconds."),
    ("Mods", "Connect downloads only the mods that have a newer version on the Steam Workshop, where ARK mods "
             "come from. This usually takes a few seconds, longer when a big mod has an update."),
    ("Applying settings", "Connect applies the world’s settings from sharever.app. This takes a few seconds."),
    ("Starting server", "ARK loads the map and the save. This usually takes about a minute, longer with big "
                        "saves or many mods."),
    ("Waiting for ARK to answer", "Connect waits until the server responds on the network, usually within a "
                                  "minute of starting. Friends can join as soon as it does."),
    ("Joinable", "Your friends can join now by pressing Join on this world in Sharever Connect."),
)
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
    if requested and phase == "STOPPED":
        return FILES, ASKING, None, None
    return None


class StartSteps:
    """The card itself; ``set(title, state)`` with ``current_step``'s result, or None to hide it."""

    def __init__(self):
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
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.dots, self.names, self.states = [], [], []
        for index, (name, tip) in enumerate(STEPS):
            dot = Dot("neutral")
            name_label = label(name, "body")
            state = label("", "small")
            grid.addWidget(dot, index, 0)
            grid.addWidget(name_label, index, 1)
            grid.addWidget(hint(tip), index, 2)
            grid.addWidget(state, index, 3)
            self.dots.append(dot)
            self.names.append(name_label)
            self.states.append(state)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        self.detail = label("", "small", wrap=True)
        layout.addWidget(self.detail)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        layout.addWidget(self.bar)
        self.started = None
        self.step = None
        self.widget.hide()

    def set(self, title, state):
        if state is None:
            self.started = self.step = None
            self.widget.hide()
            return
        step, detail, done, total = state
        if self.started is None:
            self.started = time.monotonic()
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

    def tick(self):
        if self.started is None:
            return
        seconds = int(time.monotonic() - self.started)
        self.elapsed.setText(f"{seconds // 60}:{seconds % 60:02d}")
