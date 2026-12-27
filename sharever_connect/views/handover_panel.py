"""Save copies: where a crew world's newest save is on its way, step by step, with what to do about it.

Opens from a crew world's save line (or More → Save copies…) on the PC that hosted it last and on every
crew PC. On the host it's about sending the save to the crew; on a crew PC, about getting it from the host.
It reads the handover log (handover_log.HandoverLog), refreshes every second while open, and offers the
one action that fits next to Close: "Send copy now" on the host, "Get latest save" on a crew PC, "Try
again" after a failure.

A compact dialog, as tall as what it shows: the role, one status line with its "?" and a thin bar, then
the steps with a mark and a time each. No word is shown twice.

That the crew has the save is said only from what sharever.app lists now (0.5.8): the dialog asks worlds/snapshots
when it opens and once a minute after. Until the answer is here, and while sharever.app can't be reached, the line
says what this PC last saw and when ("your crew had it on Dec 26, 15:10"), never that they have it.
"""

import time
from datetime import datetime

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..words import pc_words
from ..components import MEDIUM, CheckCircle, Dialog, Meter, button, hinted, icon, label
from .. import save_guard
from ..crew_hosting import CREW_LOST_COPY, NO_CREW_COPY, NO_CREW_COPY_TIP, saved_ago
from ..handover_log import DONE_STEPS, STEP_WORDS, eta_words, size_words
from .world_dialog import about_world

HOW_IT_WORKS = (
    "After Save and stop, the newest save goes to the crew PCs that are on. The others get it when someone presses "
    "Start there. Every copy is encrypted on the way and checked, and never replaces a newer save.")

WIDTH = MEDIUM
HOST_STEPS = ("saved", "packaged", "reported", "offered", "confirmed")   # "sent" had no event behind it (F3)
CREW_STEPS = ("receiving", "received", "verified", "ready")
UNDER_WAY = ("receiving",)    # in the log as soon as it starts: done only once a later step is there
PANEL_WORDS = {
    "saved": "Saved",
    "packaged": "Ready for the crew",
    "reported": "Sharever knows the newest save",
    "offered": "Offered to your crew",
    "confirmed": "Your crew got it",   # a step with its time: what happened then, never a claim about now (0.5.8)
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


ASK_AGAIN = 60.0   # seconds between two looks at sharever.app's list while the dialog stays open
CANT_CHECK_NOW = "Connect can’t check it right now."
CREW_LOST_TIP = "Your crew gets it when someone presses Start there, or send it now with Send save to…"


def had_words(at, now=None):
    """What an old note may say: "your crew had it today, 15:10", "… on Dec 26, 15:10", or "… earlier" without a
    time. Never "has"."""
    try:
        when = datetime.fromtimestamp(float(at))
    except (TypeError, ValueError, OSError, OverflowError):
        return "your crew had it earlier"
    today = datetime.fromtimestamp(now if now is not None else time.time()).date()
    if when.date() == today:
        return f"your crew had it today, {when.strftime('%H:%M')}"
    return f"your crew had it on {when.strftime('%b')} {when.day}, {when.strftime('%H:%M')}"


def has_words(devices, names=None):
    """Who has it now, from the PCs sharever.app lists: "Anna’s PC has it ✓", "Anna’s PC and Laptop have it ✓",
    "a crew PC has it ✓", "3 crew PCs have it ✓". ``names``: device id -> name, for the ones this PC knows."""
    known = [str((names or {}).get(device) or "").strip() for device in devices]
    if devices and all(known) and len(devices) <= 2:
        who = [pc_words(name) for name in known]
        return f"{who[0]} has it ✓" if len(who) == 1 else f"{who[0]} and {who[1]} have it ✓"
    return "a crew PC has it ✓" if len(devices) <= 1 else f"{len(devices)} crew PCs have it ✓"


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


# The three pictures at the top (21 Dec, less text), in the order the code runs: which log steps make each
# one done, on the PC that hosted the world and on a crew PC.
TILES = (("Save", "Save"), ("Copy to crew PCs", "Upload"), ("Check", "Shield"))
HOST_TILE_STEPS = (("saved", "packaged"), ("reported", "offered"), ("confirmed",))
CREW_TILE_STEPS = (("receiving",), ("received",), ("verified", "ready"))
LEARN_MORE = "Learn more"


def tiles_done(rows, here):
    """[bool, bool, bool]: each picture is done once its last step is (a later step done means it is too)."""
    done = {key for key, _words, state, _at in rows if state == "done"}
    groups = HOST_TILE_STEPS if here else CREW_TILE_STEPS
    if not here:
        # On a crew PC "Save" is the host's part: done as soon as a copy came over at all.
        done |= {"receiving"} if done & {"received", "verified", "ready"} or any(
            key == "receiving" and state == "current" for key, _w, state, _a in rows) else set()
    return [all(step in done for step in group) for group in groups]


class Tile(QWidget):
    """An icon tile with a green check on its corner once done, and its one or two words under it."""

    def __init__(self, words, glyph):
        super().__init__()
        from ..components import IconTile
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        holder = QWidget()
        holder.setFixedSize(52, 48)
        self.tile = IconTile(glyph, 44)
        self.tile.setParent(holder)
        self.tile.move(0, 0)
        self.check = CheckCircle(18, filled=True)
        self.check.setParent(holder)
        self.check.move(52 - 18, 48 - 18)
        self.check.set_state(True, False)
        self.check.hide()
        column.addWidget(holder, 0, Qt.AlignmentFlag.AlignHCenter)
        self.words = label(words, "body")
        self.words.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.words, 0, Qt.AlignmentFlag.AlignHCenter)
        self.done = False

    def set_done(self, done):
        self.done = done
        self.check.setVisible(done)
        self.setAccessibleName(f"{self.words.text()}, {'done' if done else 'not yet'}")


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
        about_world(self, ctx=ctx, world_id=world_id)
        self.setMinimumWidth(WIDTH)
        self.side = self.detail            # the role, right under the title
        self.side.setVisible(True)
        strip = QHBoxLayout()
        strip.setSpacing(4)
        self.tiles = []
        for index, (words, glyph) in enumerate(TILES):
            if index:
                arrow = QLabel()
                arrow.setPixmap(icon("Chevron", "muted", 14).pixmap(QSize(14, 14)))
                strip.addWidget(arrow, 0, Qt.AlignmentFlag.AlignTop)
                arrow.setContentsMargins(0, 16, 0, 0)
            tile = Tile(words, glyph)
            self.tiles.append(tile)
            strip.addWidget(tile, 1)
        self.body.addLayout(strip)
        self.body.addSpacing(4)
        status = QVBoxLayout()
        status.setSpacing(6)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.status = label("", "small", wrap=True)
        line.addWidget(self.status, 1)
        self.learn = button(LEARN_MORE, self.toggle_more, "link")
        self.learn.setAccessibleName("How save copies work")
        line.addWidget(self.learn, 0, Qt.AlignmentFlag.AlignTop)
        status.addLayout(line)
        self.help = self.learn
        self.meter = Meter(warn_above=None)
        status.addWidget(self.meter)
        self.body.addLayout(status)
        self.why = label(NO_CREW_COPY_TIP, "small", wrap=True)   # the row's line has no "?" of its own
        self.body.addWidget(self.why)
        # The steps with their times: only while a copy is under way or after one stopped (when they matter);
        # once every picture has its check, the pictures say it.
        self.more = QWidget()
        more = QVBoxLayout(self.more)
        more.setContentsMargins(0, 4, 0, 0)
        more.setSpacing(8)
        self.steps = QVBoxLayout()
        self.steps.setSpacing(8)
        more.addLayout(self.steps)
        self.more.hide()
        self.body.addWidget(self.more)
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
        # What sharever.app's list said of the crew's copy of this PC's newest save, and of which save: ``now`` is
        # save_guard.crew_copy_now's answer, None while it isn't known (not asked yet, or it couldn't be).
        self.alive, self.asking, self.asked_at = True, False, None
        self.now, self.now_of, self.cant_ask, self.seen_at = None, None, False, None
        self.pc_names = {}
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
    def save_sender(self):
        return getattr(self.crew, "sender", None)

    def hosting_here(self):
        crew = self.crew
        try:
            return bool(crew is not None and crew.hosts(self.world_id))
        except (ValueError, TypeError, AttributeError):
            return False

    # Actions ----------------------------------------------------------------------------------
    def toggle_more(self):
        """Learn more: how save copies work, in a small card that opens on the click (Esc or a click closes)."""
        from ..components import HintTip
        tip = getattr(self, "how_tip", None)
        if tip is not None:
            try:
                tip.close()
            except RuntimeError:
                pass
            self.how_tip = None
            return None
        self.how_tip = HintTip(HOW_IT_WORKS, True, self.learn)
        self.how_tip.destroyed.connect(lambda *_: setattr(self, "how_tip", None))
        self.how_tip.show_at(self.learn)
        return self.how_tip

    def send_now(self):
        from .send_save import SendSaveDialog
        SendSaveDialog(self, self.ctx, self.world_id, self.name).exec()
        self.refresh()

    def cancel(self):
        crew, sender = self.crew, self.save_sender
        stopped = bool(crew is not None and crew.cancel(self.world_id))
        if sender is not None and sender.cancel_send(self.world_id):
            stopped = True
        if stopped:
            self.ctx.toast("Cancelled", "Nothing more is copied. Nothing changed on this PC.", "info")
        self.refresh()

    def copying(self):
        crew, sender = self.crew, self.save_sender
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
        sender = self.save_sender
        if self.hosting_here() and sender is not None:
            problem = sender.retry_send(self.world_id)
            if problem:
                self.ctx.toast("Couldn’t send it", problem, "warning")
        else:
            self.get_latest()
        self.refresh()

    # Who has it now ---------------------------------------------------------------------------
    def own_save(self):
        """This PC's newest save of the world, as its sender knows it ({"sha256", "savedAt", …}), or None."""
        latest = (getattr(self.save_sender, "latest", None) or {}).get(self.world_id)
        return latest if isinstance(latest, dict) and latest.get("sha256") else None

    def copy_state(self):
        state = getattr(self.save_sender, "copy_state", None)
        try:
            return state(self.world_id)[0] if callable(state) else None
        except Exception:   # noqa: BLE001
            return None

    def ask_now(self):
        """Ask sharever.app who has this PC's newest save of the world now. The answer comes on the UI thread, later.
        False when nothing is asked: not the host's side, no save, or an answer is on its way."""
        latest = self.own_save()
        if latest is None or self.asking or not self.alive or not self.hosting_here():
            return False
        social = getattr(self.web, "social", None) or getattr(self.crew, "social", None)
        sha256 = latest["sha256"]
        self.asked_at = time.monotonic()

        def listed(reply, error, _code=None):
            self.asking = False
            if not self.alive:
                return
            rows = (reply or {}).get("snapshots") if not error else None
            rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else None
            self.took(sha256, rows)

        if social is None or not callable(getattr(social, "call", None)):
            self.took(sha256, None)
            return False
        self.asking = True
        try:
            sent = social.call("worlds/snapshots", {"worldId": self.world_id}, listed, "check this world’s saves")
        except Exception:   # noqa: BLE001  not known then
            sent = False
        if not sent:
            self.asking = False
            self.took(sha256, None)
        return bool(sent)

    def took(self, sha256, rows):
        """sharever.app's list for the save asked about (``rows`` None: it couldn't be read)."""
        now = save_guard.crew_copy_now(rows, sha256)
        self.cant_ask = rows is None
        self.now, self.now_of = now, sha256
        sender, kept = self.save_sender, self.log
        if now is not None and now[0]:
            self.seen_at = time.time()
            seen = getattr(kept, "crew_seen", None)
            if callable(seen):
                seen(self.world_id, sha256)
            self.name_them(now[0])
        elif now is not None and callable(getattr(sender, "not_there_now", None)):
            sender.not_there_now(self.world_id, sha256)   # the world's row and Details stop saying it too
        if self.alive:
            self.refresh()

    def name_them(self, devices):
        """Names for the PCs that have it, where this PC knows them without joining anything: the ones chosen in
        Send save to…, and the world's network while this PC is in it. sharever.app's list has ids only."""
        sender, crew = self.save_sender, self.crew
        seed = (getattr(sender, "seeds", None) or {}).get(self.world_id)
        for device, name in zip(getattr(seed, "to", ()) or (), getattr(seed, "names", ()) or ()):
            if name:
                self.pc_names[str(device).lower()] = str(name)
        transport, spawn = getattr(sender, "transport", None), getattr(crew, "spawn", None)
        joined, members = getattr(transport, "joined", None), getattr(transport, "members", None)
        if all(str(device) in self.pc_names for device in devices) or not callable(spawn) or not callable(members):
            return
        try:
            if not callable(joined) or not joined(self.world_id):
                return
        except Exception:   # noqa: BLE001  names are an extra
            return
        world_id = self.world_id

        def done(found, error):
            if error is not None or not self.alive:
                return
            for member in found or ():
                if isinstance(member, dict) and member.get("deviceId") and member.get("name"):
                    self.pc_names[str(member["deviceId"]).lower()] = str(member["name"])
            self.refresh()

        spawn(lambda: members(world_id), done)

    def crew_line(self, words):
        """The host's status line with only what is true of the crew's copy now. ``words``: the line as the world's
        row has it. A crew PC "has it" from the list just read; an older note says "had it" and when."""
        latest, state = self.own_save(), self.copy_state()
        if latest is None or not words.startswith("Saved") or state in ("sending", "sent", "failed"):
            return words   # running, stopping, or a send under way: its own words are about now
        sha256 = latest["sha256"]
        when = saved_ago(latest.get("savedAt"))
        saved = f"Saved {when}" if when else "Saved"
        now = self.now if self.now_of == sha256 else None
        if now is not None and now[0]:
            return f"{saved} · {has_words(now[0], self.pc_names)}"
        if now is not None:
            return f"{saved} on this PC · {CREW_LOST_COPY}" if state in ("confirmed", "lost") else words
        at = getattr(self.log, "confirmed_at", lambda *_: False)(self.world_id, sha256)
        if self.seen_at is not None and self.now_of == sha256:
            at = max(self.seen_at, at or 0.0)   # this dialog saw it there since
        if state not in ("confirmed", "lost") and at is False:
            return words   # nothing was ever said of a crew copy of this save
        return f"{saved} · {had_words(None if at is False else at)}" + (f". {CANT_CHECK_NOW}" if self.cant_ask else "")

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
        if status and self.hosting_here():
            status = self.crew_line(status)
        return status or "No save has been copied yet."

    def refresh(self):
        log = self.log
        here = self.hosting_here()
        if here and not self.asking:
            since = None if self.asked_at is None else time.monotonic() - self.asked_at
            another = (self.own_save() or {}).get("sha256") != self.now_of   # saved again while the dialog is open
            if since is None or since >= ASK_AGAIN or (another and since >= ASK_AGAIN / 12):
                self.ask_now()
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
        lost = here and live is None and CREW_LOST_COPY in words
        tip = CREW_LOST_TIP if lost else NO_CREW_COPY_TIP
        if tip != self.why.text():
            self.why.setText(tip)
        self.why.setVisible(live is None and (lost or not steps and NO_CREW_COPY in words))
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
        if lost:   # it was true then: no check for it now. Nothing is on its way either, so the step waits
            rows = [(key, text, "waiting" if key == "confirmed" else state, None if key == "confirmed" else at)
                    for key, text, state, at in rows]
        self.draw(rows)
        ticks = tiles_done(rows, here)
        for tile, done in zip(self.tiles, ticks):
            tile.set_done(done)
        under_way = any(state in ("current", "failed") for _k, _w, state, _a in rows)
        self.more.setVisible(under_way)
        no_crew = live is None and (NO_CREW_COPY in words or lost)
        self.status.setProperty("role", "warning" if no_crew else "small")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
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
        self.alive = False
        self.timer.stop()
        super().done(result)
