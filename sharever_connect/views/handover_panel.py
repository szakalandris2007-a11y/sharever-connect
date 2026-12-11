"""Save copies: where a crew world's newest save is on its way, step by step, with what to do about it.

Opens from a crew world's save line (or More → Save copies…) on the PC that hosted it last and on every
crew PC. On the host it's about sending the save to the crew; on a crew PC, about getting it from the host.
It reads the handover log (handover_log.HandoverLog), refreshes every second while open, and offers the
one action that fits next to Close: "Send copy now" on the host, "Get latest save" on a crew PC, "Try
again" after a failure.

A compact dialog, as tall as what it shows: the role, one status line with its "?" and a thin bar, then
the steps with a mark and a time each. No word is shown twice.
"""

import time
from datetime import datetime

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..words import pc_words
from ..components import CheckCircle, Dialog, Meter, button, hinted, icon, label
from ..crew_hosting import NO_CREW_COPY, NO_CREW_COPY_TIP
from ..handover_log import DONE_STEPS, STEP_WORDS, eta_words, size_words

HOW_IT_WORKS = (
    "How save copies work: when a crew world stops, the PC that hosted it packs the newest save and tells "
    "sharever.app about it. Crew PCs that are online then get it straight away; any other crew PC gets it when "
    "you press Start there, or when you choose Send save to… on the PC that has it. It moves directly between "
    "the PCs through Sharever Network, encrypted end to end. A crew PC checks every byte before keeping it, "
    "keeps the save it had before as a backup and never takes an older save over a newer one. If the "
    "connection drops, the copy continues where it stopped.")

WIDTH = 500
HOST_STEPS = ("saved", "packaged", "reported", "offered", "confirmed")   # "sent" had no event behind it (F3)
CREW_STEPS = ("receiving", "received", "verified", "ready")
UNDER_WAY = ("receiving",)    # in the log as soon as it starts: done only once a later step is there
PANEL_WORDS = {
    "saved": "Saved",
    "packaged": "Packaged for the crew",
    "reported": "sharever.app knows the newest save",
    "offered": "Offered to your crew",
    "confirmed": "Your crew has it",
    "receiving": "Getting it from the host",
    "received": "Received",
    "verified": "Checked: identical to the original",
    "ready": "Ready to host on this PC",
}


def clock_text(at, now=None):
    try:
        when = datetime.fromtimestamp(float(at))
    except (TypeError, ValueError, OSError):
        return ""
    today = datetime.fromtimestamp(now if now is not None else time.time()).date()
    # "Today 02:01", never "02:01:39": seconds read like a duration.
    return f"Today {when.strftime('%H:%M')}" if when.date() == today else (
        f"{when.strftime('%b')} {when.day}, {when.strftime('%H:%M')}")


def step_line(step, now=None):
    """("14:05:12", "Packaged for the crew · 1.2 GB", tone)"""
    words = STEP_WORDS.get(step["step"], step["step"])
    detail = step.get("detail") or ""
    tone = "error" if step["step"] == "failed" else "success" if step["step"] in DONE_STEPS else "neutral"
    return clock_text(step.get("at"), now), f"{words} · {detail}" if detail else words, tone


def side_title(hosting_here, host_name=None):
    """What this PC's part is: sending the save (the host) or getting it (a crew PC)."""
    if hosting_here:
        return "Sending the save to your crew"
    return f"Getting the latest save from {pc_words(host_name)}" if host_name else "Getting the latest save"


def live_words(live):
    """The numbers of a copy under way, "45% · 2.1 MB/s · about 1 min left": the role line says what it is."""
    if live.state == "waiting":
        return "Connection lost, retrying…"
    if live.state == "verifying":
        return "Checking the save that arrived…"
    parts = [f"{int(live.fraction * 100)}%" if live.fraction is not None else "Starting…"]
    if live.speed:
        parts.append(f"{size_words(int(live.speed))}/s")
    if live.eta is not None:
        parts.append(eta_words(live.eta))
    return " · ".join(parts)


def plan(steps, here, host_name=None):
    """The rows to show: [(key, words, state, time)], state "done", "current", "waiting" or "failed".

    The steps of this PC's side in their order, each done when the log has it; the first one not done is
    current while something has started. A failure ends the list with what went wrong."""
    names = HOST_STEPS if here else CREW_STEPS
    seen = {}
    for step in steps:
        seen[step["step"]] = step
    started = any(name in seen for name in names)
    failed = bool(steps) and steps[-1]["step"] == "failed"
    furthest = max((names.index(name) for name in names if name in seen), default=-1)
    rows, current_given = [], False
    for index, name in enumerate(names):
        step = seen.get(name)
        if step is None and index < furthest:
            # A later step is done, so this one is too, even when its line isn't in the log (an older
            # version kept 16 lines, and every retry pushed out the first steps): never "Offered ✓" under
            # an unchecked "Packaged".
            step = {"step": name, "at": None, "detail": ""}
        began = None
        if name in UNDER_WAY and index == furthest:
            began = step.get("at")
            step = None           # still on its way (or stopped there): shown with the time it began
        words = PANEL_WORDS[name]
        if name == "receiving" and host_name:
            words = f"Getting it from {pc_words(host_name)}"
        detail = (step or {}).get("detail") or ""
        if step is not None and detail and name in ("packaged", "saved") and len(detail) <= 24:
            words = f"{words} · {detail}"
        if step is not None:
            rows.append((name, words, "done", step.get("at")))
        elif started and not failed and not current_given:
            rows.append((name, words, "current", began))
            current_given = True
        else:
            rows.append((name, words, "waiting", None))
    if failed:
        last = steps[-1]
        rows.append(("failed", last.get("detail") or "Stopped", "failed", last.get("at")))
    return rows


class StepRow(QWidget):
    """A mark (check, lit ring, ring, or a warning sign), the words, and the time on the right."""

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.mark = CheckCircle(16)
        self.alert = QLabel()
        self.alert.setFixedSize(16, 16)
        self.alert.setPixmap(icon("Alert", "error", 16).pixmap(QSize(16, 16)))
        self.words = label("", "body", wrap=True)
        self.time = label("", "small")
        self.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        top = Qt.AlignmentFlag.AlignTop
        layout.addWidget(self.mark, 0, top)
        layout.addWidget(self.alert, 0, top)
        layout.addWidget(self.words, 1, top)
        layout.addWidget(self.time, 0, top)
        self.state = None

    def show_step(self, words, state, when):
        self.state = state
        self.words.setText(words)
        self.words.setProperty("role", "muted" if state == "waiting" else "body")
        self.words.style().unpolish(self.words)
        self.words.style().polish(self.words)
        self.time.setText(when)
        self.alert.setVisible(state == "failed")
        self.mark.setVisible(state != "failed")
        self.mark.set_state(state == "done", state == "current")
        self.setAccessibleName(f"{words}, {dict(done='done', current='now', waiting='not yet', failed='stopped')[state]}"
                               + (f", {when}" if when else ""))


class HandoverDialog(Dialog):
    """``world_id`` and ``name`` of a crew world; ``web`` (WebWorlds) gets the latest save on a crew PC."""

    def __init__(self, parent, ctx, world_id, name, web=None, host_name=None):
        super().__init__(parent, f"Save copies · {name}", "", confirm="Close", cancel=None)
        self.ctx, self.world_id, self.name, self.web = ctx, str(world_id).lower(), name, web
        self.host_name = host_name
        self.setMinimumWidth(0)
        self.setFixedWidth(WIDTH)
        self.side = self.detail            # the role, right under the title
        self.side.setVisible(True)
        status = QVBoxLayout()
        status.setSpacing(6)
        self.status = hinted("", HOW_IT_WORKS, "body")   # the "?" right after the words
        self.help = self.status.mark
        self.help.setAccessibleName("How save copies work")
        status.addWidget(self.status)
        self.meter = Meter(warn_above=None)
        status.addWidget(self.meter)
        self.body.addLayout(status)
        self.why = label(NO_CREW_COPY_TIP, "small", wrap=True)   # the row's line has no "?" of its own
        self.body.addWidget(self.why)
        self.body.addSpacing(4)
        self.steps = QVBoxLayout()
        self.steps.setSpacing(8)
        self.body.addLayout(self.steps)
        self.step_rows = []
        self.send = button("Send save to…", self.send_now, "secondary")
        self.send.setToolTip("Send this PC’s newest save of the world to the crew PCs you choose.")
        self.fetch = button("Get newest save", self.get_latest, "secondary")
        self.fetch.setToolTip("Ask the PC that has the newest save to send it here, check it and keep it.")
        self.retry = button("Try again", self.try_again, "secondary")
        self.stop = button("Cancel", self.cancel, "secondary")
        self.stop.setToolTip("Stop the copy now. Nothing changes on this PC.")
        # The one action that fits is the main button; Close is secondary, as on every failed card.
        for item in (self.send, self.fetch, self.retry):
            item.setProperty("kind", "primary")
        self.confirm_button.setProperty("kind", "secondary")
        self.confirm_button.setDefault(False)
        at = self.actions.indexOf(self.confirm_button)
        for item in (self.stop, self.send, self.fetch, self.retry):   # next to Close, bottom right
            self.actions.insertWidget(at, item)
            at += 1
        self.shape = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    # Parts ------------------------------------------------------------------------------------
    @property
    def crew(self):
        return getattr(self.ctx, "crew", None)

    @property
    def log(self):
        return getattr(self.crew, "log", None)

    @property
    def sender(self):
        return getattr(self.crew, "sender", None)

    def hosting_here(self):
        crew = self.crew
        try:
            return bool(crew is not None and crew.hosts(self.world_id))
        except (ValueError, TypeError, AttributeError):
            return False

    # Actions ----------------------------------------------------------------------------------
    def send_now(self):
        from .send_save import SendSaveDialog
        SendSaveDialog(self, self.ctx, self.world_id, self.name).exec()
        self.refresh()

    def cancel(self):
        crew, sender = self.crew, self.sender
        stopped = bool(crew is not None and crew.cancel(self.world_id))
        if sender is not None and sender.cancel_send(self.world_id):
            stopped = True
        if stopped:
            self.ctx.toast("Cancelled", "Nothing more is copied. Nothing changed on this PC.", "info")
        self.refresh()

    def copying(self):
        crew, sender = self.crew, self.sender
        pulling = crew is not None and crew.starting is not None and str(crew.starting).lower() == self.world_id
        sending = getattr(sender, "sending", None)
        return bool(pulling or (callable(sending) and sending(self.world_id) is not None))

    def get_latest(self):
        web = self.web
        world = next((w for w in getattr(web, "worlds", []) if str(w.get("worldId") or "").lower() == self.world_id),
                     None) if web is not None else None
        if world is None or not web.get_latest(world):
            self.ctx.toast("Can’t get it right now", "Connect is busy with another start or copy. Try again in a "
                                                    "moment.", "info")
        self.refresh()

    def try_again(self):
        sender = self.sender
        if self.hosting_here() and sender is not None:
            problem = sender.retry_send(self.world_id)
            if problem:
                self.ctx.toast("Couldn’t send it", problem, "warning")
        else:
            self.get_latest()
        self.refresh()

    # Showing ----------------------------------------------------------------------------------
    def status_text(self, live):
        if live is not None:
            return live_words(live)
        crew = self.crew
        status = ""
        if crew is not None:
            try:
                status = crew.status(self.world_id)
            except Exception:   # noqa: BLE001  a copy being written right now: the next second shows it
                status = ""
        return status or "No save has been copied yet."

    def refresh(self):
        log = self.log
        here = self.hosting_here()
        live = log.live.get(self.world_id) if log is not None else None
        side = side_title(here, self.host_name)
        if side != self.side.text():
            self.side.setText(side)
        words = self.status_text(live)
        if words != self.status.text():
            self.status.setText(words)
        steps = log.steps(self.world_id) if log is not None else []
        if steps and live is None and callable(getattr(log, "earlier", None)) and log.earlier(self.world_id):
            steps = []   # from before Connect restarted: what is true now is the status line, read live
        self.why.setVisible(live is None and not steps and NO_CREW_COPY in words)
        self.meter.setVisible(live is not None and live.fraction is not None)
        if live is not None and live.fraction is not None:
            self.meter.set_value(live.fraction)
        last = steps[-1]["step"] if steps else None
        failed = last == "failed"
        busy = getattr(self.crew, "starting", None) is not None
        copying = self.copying()
        self.stop.setVisible(copying)
        self.send.setVisible(here and not failed and not copying)
        self.fetch.setVisible(not here and not failed and not copying and live is None and self.web is not None)
        self.retry.setVisible(failed and not copying)
        self.fetch.setEnabled(not busy)
        self.retry.setEnabled(here or not busy)
        rows = plan(steps, here, self.host_name)
        self.draw(rows)
        shape = (tuple(row[:3] for row in rows), words, self.why.isVisibleTo(self), self.meter.isVisibleTo(self),
                 here, last)
        if shape != self.shape:
            self.shape = shape
            QTimer.singleShot(0, self.fit)

    def draw(self, rows):
        """The step rows, reused second to second; only their words, marks and times change."""
        while len(self.step_rows) < len(rows):
            row = StepRow()
            self.steps.addWidget(row)
            self.step_rows.append(row)
        now = time.time()
        shown = None
        for index, row in enumerate(self.step_rows):
            if index < len(rows):
                _key, words, state, at = rows[index]
                when = clock_text(at, now) if at else ""
                # A time only where it changes: six steps in the same minute don't say "Today 03:05" six times.
                row.show_step(words, state, when if when != shown else "")
                shown = when or shown
                row.setVisible(True)
            else:
                row.setVisible(False)

    def fit(self):
        """As tall as what's shown, never stretched: no empty band when a line or a step comes or goes."""
        layout = self.layout()
        if layout is None:
            return
        layout.activate()
        height = layout.totalHeightForWidth(WIDTH) if layout.hasHeightForWidth() else layout.sizeHint().height()
        if height > 0:
            self.setFixedHeight(height)

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def done(self, result):
        self.timer.stop()
        super().done(result)
