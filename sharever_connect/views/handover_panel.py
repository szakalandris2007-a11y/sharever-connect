"""Save handover: where a crew world's newest save is on its way, step by step, with what to do about it.

Opens from a crew world's row (Handover…) on the PC that hosted it last and on every crew PC. It reads
the handover log (handover_log.HandoverLog), refreshes every second while open, and offers the one
action that fits: "Send copy now" on the host, "Get latest save" on a crew PC, "Try again" after a
failure.
"""

import time
from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..components import Dialog, Meter, button, divider, hint, label
from ..handover_log import DONE_STEPS, STEP_WORDS, live_text

HOW_IT_WORKS = (
    "How handover works: after every save, the PC hosting a crew world packs the save and tells sharever.app "
    "about it. Each crew PC then fetches it directly from the host through Sharever Network, encrypted end to "
    "end. A crew PC checks every byte (SHA-256 and size) before keeping it, keeps the save it had before as a "
    "backup and never takes an older save over a newer one. If the connection drops, the copy continues "
    "where it stopped. Once a crew PC has it, sharever.app knows, and any of you can press Start and "
    "continue the world.")


def clock_text(at, now=None):
    try:
        when = datetime.fromtimestamp(float(at))
    except (TypeError, ValueError, OSError):
        return ""
    today = datetime.fromtimestamp(now if now is not None else time.time()).date()
    return when.strftime("%H:%M:%S") if when.date() == today else f"{when.strftime('%b')} {when.day}, {when.strftime('%H:%M')}"


def step_line(step, now=None):
    """("14:05:12", "Packaged for the crew · 1.2 GB", tone)"""
    words = STEP_WORDS.get(step["step"], step["step"])
    detail = step.get("detail") or ""
    tone = "error" if step["step"] == "failed" else "success" if step["step"] in DONE_STEPS else "neutral"
    return clock_text(step.get("at"), now), f"{words} · {detail}" if detail else words, tone


class HandoverDialog(Dialog):
    """``world_id`` and ``name`` of a crew world; ``web`` (WebWorlds) gets the latest save on a crew PC."""

    def __init__(self, parent, ctx, world_id, name, web=None, host_name=None):
        super().__init__(parent, f"Save handover · {name}", "", confirm="Close", cancel=None)
        self.ctx, self.world_id, self.name, self.web = ctx, str(world_id).lower(), name, web
        self.host_name = host_name
        self.setMinimumWidth(540)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.status = label("", "body", wrap=True)
        top.addWidget(self.status, 1)
        self.help = hint(HOW_IT_WORKS)
        self.help.setAccessibleName("How handover works")
        top.addWidget(self.help)
        self.body.addLayout(top)
        self.live = label("", "small", wrap=True)
        self.body.addWidget(self.live)
        self.meter = Meter(warn_above=None)
        self.body.addWidget(self.meter)
        self.listing = QFrame()
        self.listing.setObjectName("card")
        self.rows = QVBoxLayout(self.listing)
        self.rows.setContentsMargins(14, 6, 14, 6)
        self.rows.setSpacing(0)
        self.body.addWidget(self.listing)
        actions = QHBoxLayout()
        self.send = button("Send copy now", self.send_now, "secondary")
        self.send.setToolTip("Offer this world’s last save to your crew again right away.")
        self.fetch = button("Get latest save", self.get_latest, "secondary")
        self.fetch.setToolTip("Fetch the newest save of this world from the crew PC that has it.")
        self.retry = button("Try again", self.try_again, "primary")
        for item in (self.send, self.fetch, self.retry):
            actions.addWidget(item)
        actions.addStretch()
        self.body.addLayout(actions)
        self.shown = None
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
        sender = self.sender
        if sender is not None and sender.send_now(self.world_id):
            self.ctx.toast("Sending the copy to your crew", "Crew PCs that are online fetch it now.", "info")
        else:
            self.ctx.toast("Nothing to send yet", "This PC sends a copy after the world’s next save.", "info")
        self.refresh()

    def get_latest(self):
        web = self.web
        world = next((w for w in getattr(web, "worlds", []) if str(w.get("worldId") or "").lower() == self.world_id),
                     None) if web is not None else None
        if world is None or not web.get_latest(world):
            self.ctx.toast("Can’t get it right now", "Connect is busy with another start or copy. Try again in a "
                                                    "moment.", "info")
        self.refresh()

    def try_again(self):
        if self.hosting_here():
            self.send_now()
        else:
            self.get_latest()

    # Showing ----------------------------------------------------------------------------------
    def refresh(self):
        log, crew = self.log, self.crew
        here = self.hosting_here()
        status = ""
        if crew is not None:
            try:
                status = crew.status(self.world_id)
            except Exception:   # noqa: BLE001  a copy being written right now: the next second shows it
                status = ""
        self.status.setText(status or "No save has been handed over yet.")
        live = log.live.get(self.world_id) if log is not None else None
        self.live.setText(live_text(live, self.host_name) if live is not None else "")
        self.live.setVisible(live is not None)
        self.meter.setVisible(live is not None and live.fraction is not None)
        if live is not None and live.fraction is not None:
            self.meter.set_value(live.fraction)
        steps = log.steps(self.world_id) if log is not None else []
        last = steps[-1]["step"] if steps else None
        self.send.setVisible(here)
        self.fetch.setVisible(not here and self.web is not None)
        self.retry.setVisible(last == "failed")
        if last == "failed":
            self.send.setVisible(False)
            self.fetch.setVisible(False)
        busy = getattr(crew, "starting", None) is not None
        self.fetch.setEnabled(not busy)
        self.retry.setEnabled(here or not busy)
        key = tuple((step["step"], step["at"], step["detail"]) for step in steps)
        if key != self.shown:
            self.shown = key
            self.draw(steps)

    def draw(self, steps):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        if not steps:
            self.rows.addWidget(label("Nothing yet. The handover starts with the world’s next save on the PC that "
                                      "hosts it.", "small", wrap=True))
            return
        now = time.time()
        for index, step in enumerate(steps):
            if index:
                self.rows.addWidget(divider())
            when, words, tone = step_line(step, now)
            line = QWidget()
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 7, 0, 7)
            layout.setSpacing(12)
            stamp = label(when, "small")
            stamp.setMinimumWidth(64)
            layout.addWidget(stamp)
            text = label(words, "body", wrap=True)
            text.setAccessibleName(f"{when} {words}")
            layout.addWidget(text, 1)
            self.rows.addWidget(line)

    def done(self, result):
        self.timer.stop()
        super().done(result)
