"""Download all, on a mod list's page (build26): one button for every mod of the list this PC still needs.

Nothing here downloads by itself: it starts on the player's own press, and the mods go through the same job
and queue as a world's Get mods ready (client_mods_qt.ClientModsModel.download_list). This module only words what
that job is doing: one bar for the whole run, Pause and Cancel, and a status for each mod's row.

Pause stops the job after the mods that are already in; Resume carries on with the rest. The facts come from
mod_sync.list_on_pc (read off the UI thread by the list screen) and from the model's job, so nothing here reads a
disk or asks Steam.
"""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..client_mods import ARK_OPEN, BUILT_IN, MISSING, READY, UPDATE
from ..ark_workshop import missing_words
from ..client_mods_qt import size_text
from ..components import COLORS, Meter, button, label, set_shown
from ..mod_progress import DONE, of_words
from ..mod_sync import GET, UPDATE as STEP_UPDATE, Step, shortage
from ..steam_get import CollectionPlace, collection_id, page_words
from ..workshop_search import shown_size

IDLE, RUNNING, PAUSED = "idle", "running", "paused"
GAME = "game"   # client_mods_qt.GAME
SETTLE_MS, SETTLE_ROUNDS = 20000, 90   # how often, and how many times, an open list looks at ARK's folder
OTHER_FIRST = "Waiting for the other download to finish."
NOT_STARTED = "The download couldn’t start. Try again in a moment."
TONES = {"success": "success", "error": "error", "accent": "accentHighlight"}


def run_key(list_id):
    """The name of a list's run in the model's job and queue: never a world's id."""
    return f"list:{list_id or 'new'}"


def mods_words(count):
    return f"{count} mod" if count == 1 else f"{count} mods"


class GetAll(QWidget):
    """Under a list's head: "Download 14 mods · 6.8 GB", then the run's bar with Pause and Cancel, then "All 16
    mods ready". ``screen`` is the ListScreen (its draft, on_pc and size_of)."""

    statuses = Signal()   # the rows' statuses may have changed

    def __init__(self, screen, ctx=None):
        super().__init__()
        self.screen, self.ctx = screen, ctx
        self.state = IDLE
        self.intent = ""            # "pause" or "cancel" while the job is being stopped
        self.run_ids = ()           # the mods of the run, as pressed
        self.done_ids = set()       # the ones of them that are in
        self.failed_id = None
        self.last_job = None
        self.problem_words = ""
        self.stale = None           # the on_pc answer a run ended on: the next one says what is here now
        self.in_steam_run = False   # this list's pages are being opened in Steam
        self.waited_for, self.rounds = None, 0   # the mods ARK still has to install, and how often they were looked at
        self.settling = QTimer(self)
        self.settling.setInterval(SETTLE_MS)
        self.settling.timeout.connect(self.settle)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        first = QHBoxLayout()
        first.setContentsMargins(0, 0, 0, 0)
        first.setSpacing(10)
        self.start_button = button("Download", self.start, "primary", "Download")
        self.all_ready = label("", "success-small")
        first.addWidget(self.start_button, 0, Qt.AlignmentFlag.AlignVCenter)
        first.addWidget(self.all_ready, 0, Qt.AlignmentFlag.AlignVCenter)
        first.addStretch()
        column.addLayout(first)
        self.meter = Meter(warn_above=None, tone="accent")
        column.addWidget(self.meter)
        second = QHBoxLayout()
        second.setContentsMargins(0, 0, 0, 0)
        second.setSpacing(10)
        self.line = label("", "small", wrap=True)
        second.addWidget(self.line, 1)
        self.pause_button = button("Pause", self.pause, "secondary")
        self.resume_button = button("Resume", self.resume, "primary")
        self.cancel_button = button("Cancel", self.cancel, "secondary")
        for control in (self.start_button, self.pause_button, self.resume_button, self.cancel_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for control in (self.pause_button, self.resume_button, self.cancel_button):
            second.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.pause_button.setAccessibleName("Pause the download")
        self.resume_button.setAccessibleName("Resume the download")
        self.cancel_button.setAccessibleName("Cancel the download")
        column.addLayout(second)
        self.blocked = label("", "warning-small", wrap=True)
        column.addWidget(self.blocked)
        self.problem = label("", "field-error", wrap=True)
        column.addWidget(self.problem)
        for widget in (self.start_button, self.all_ready, self.meter, self.line, self.pause_button,
                       self.resume_button, self.cancel_button, self.blocked, self.problem):
            widget.hide()
        self.hide()
        for source in (self.client(), getattr(ctx, "hosting", None)):   # the job moved; ARK opened or closed
            changed = getattr(source, "changed", None)
            if changed is not None and hasattr(changed, "connect"):
                changed.connect(self.moved)

    # Facts ------------------------------------------------------------------------------------------------
    def client(self):
        return getattr(self.ctx, "client_mods", None)

    def key(self):
        return run_key(getattr(self.screen.item, "id", None))

    def ark_open(self):
        return bool(getattr(getattr(self.ctx, "hosting", None), "ark_client_open", False))

    def on_pc(self):
        return getattr(self.screen, "on_pc", None)

    def ids(self):
        return [entry.id for entry in self.screen.draft]

    def states(self):
        found = self.on_pc()
        return dict(getattr(found, "states", None) or {}) if found is not None else {}

    def pending(self):
        """The list's mods this PC still needs (missing, or older than Steam's), in the list's order."""
        states = self.states()
        return [mod_id for mod_id in self.ids() if states.get(mod_id) in (MISSING, UPDATE)
                and mod_id not in BUILT_IN and mod_id not in self.done_ids]

    def sizes(self, ids):
        """The download size of ``ids`` together, or None when one of them isn't known."""
        sizes = [self.screen.size_of(mod_id) for mod_id in ids]
        return sum(sizes) if sizes and all(isinstance(size, int) and size > 0 for size in sizes) else None

    def job(self):
        job = getattr(self.client(), "job", None)
        if job is not None and (job.world_id, job.kind) == (self.key(), GAME):
            return job
        return None

    def queued(self):
        queued = getattr(self.client(), "queued", None)
        return bool(queued(self.key())) if callable(queued) else False

    def usable(self):
        found = self.on_pc()
        return (callable(getattr(self.client(), "download_list", None)) and found is not None
                and found.ready is not None and bool(found.total) and self.screen.holds_mods())

    def short(self, ids):
        """mod_sync.Short when the drives haven't room for ``ids`` (the world card's own check), else None."""
        states = self.states()
        steps = [Step(mod_id, "", self.screen.size_of(mod_id), GET if states.get(mod_id) == MISSING else STEP_UPDATE)
                 for mod_id in ids]
        return shortage(steps, getattr(getattr(self.client(), "sync", None), "scan", None))

    # The run ----------------------------------------------------------------------------------------------
    def moved(self):
        """The model's job moved on (or ARK opened or closed)."""
        try:
            self.refresh()
        except RuntimeError:   # the list's screen was closed meanwhile
            return
        self.statuses.emit()

    def follow(self):
        """Take the model's job and queue into account: a run of this list that is under way (also one started
        before this screen was opened), or one that just ended."""
        job, active = self.job(), False
        if job is not None:
            active = True
            self.last_job = job
            if self.state != RUNNING and not self.run_ids:   # this screen was opened during the run
                self.run_ids = tuple(job.numbers)
            self.done_ids.update(job.numbers[:job.index + (job.phase == DONE)])
        elif self.queued():
            active = True
            if not self.run_ids:
                self.run_ids = tuple(self.pending())
        if active:
            self.state = RUNNING
            return
        if self.state != RUNNING:
            return
        # The run just ended: finished, stopped by Pause or Cancel, or failed on one mod
        errors = getattr(self.client(), "errors", None) or {}
        error = errors.get((GAME, self.key()), "")
        last, intent = self.last_job, self.intent
        self.intent, self.last_job = "", None
        self.stale = self.on_pc()
        if error and intent != "cancel":
            self.state, self.run_ids = IDLE, ()
            self.problem_words = error
            if last is not None and last.index < len(last.numbers):
                self.failed_id = last.numbers[last.index]
        elif intent == "pause":
            self.state = PAUSED
        else:
            if last is not None and not intent and not last.stopped:
                self.done_ids.update(last.numbers)   # all of them are in
            self.state, self.run_ids = IDLE, ()
        self.screen.read_on_pc(force=True)   # what is on this PC now, off the UI thread

    def reset(self):
        self.state, self.run_ids, self.done_ids, self.stale = IDLE, (), set(), None

    def progress(self):
        """(mods in, mods of the run, bytes in or None, bytes of the run or None, fraction or None)."""
        run = self.run_ids
        done = [mod_id for mod_id in run if mod_id in self.done_ids]
        total = self.sizes(run)
        job = self.job()
        if total is None:
            return len(done), len(run), None, None, (len(done) / len(run) if run else None)
        got = sum(self.screen.size_of(mod_id) for mod_id in done)
        if job is not None and job.number is not None and job.number not in self.done_ids:
            size = self.screen.size_of(job.numbers[job.index]) or 0
            together = getattr(job, "batch", ())   # mods that come down in one session count together
            if together:
                size = max(size, getattr(job, "size", 0) or 0,
                           sum(self.screen.size_of(mod_id) or 0 for mod_id in together))
            got += min(job.done, size)
        return len(done), len(run), got, total, max(0.0, min(1.0, got / total))

    def status(self, mod_id):
        """(words, tone, whether Try again is offered) for a mod's row."""
        if not self.usable():
            return "", "", False
        ready = self.states().get(mod_id) == READY or mod_id in self.done_ids
        if self.through_steam():
            steam = self.client().steam
            if steam.key != self.key() or mod_id not in steam.numbers:
                return "", "", False
            return ("In Steam", "success", False) if mod_id in steam.have else ("Not in Steam yet", "", False)
        if self.state == IDLE:
            if mod_id == self.failed_id and not ready:
                return "Failed", "error", True
            return "", "", False
        if ready:
            return "Ready", "success", False
        if mod_id not in self.run_ids:
            return "", "", False
        job = self.job()
        if self.state == RUNNING and job is not None and mod_id in job.numbers:
            # Its own step and percentage: "Downloading 40%", "Unpacking 40%", "Downloaded", "Waiting"
            words = job.row_words(mod_id)
            return words, "" if words == "Waiting" else "accent", False
        return "Waiting", "", False

    # Showing ----------------------------------------------------------------------------------------------
    def through_steam(self):
        return getattr(self.client(), "through_steam", False) is True

    def collection(self):
        """The Steam collection the list names, or None."""
        return collection_id(getattr(self.screen.item, "collection_id", None))

    def refresh_steam(self):
        """0.5.0: ARK only takes mods the player's own Steam has, so the button opens them there, one by one, or the
        list's Steam collection with all of them."""
        steam = self.client().steam
        place = steam.place(self.key())
        pending = self.pending()
        wanted = [mod_id for mod_id in pending if mod_id not in steam.have]
        ids, states = self.ids(), self.states()
        if wanted:
            every = "all " if len(wanted) > 1 and self.collection() else ""
            words = f"Get {every}{mods_words(len(wanted))} in Steam"
            self.start_button.setText(words)
            self.start_button.setAccessibleName(f"{words}: the ones this list still needs")
        self.start_button.setEnabled(True)
        set_shown(self.start_button, place is None and bool(wanted))
        done = bool(ids) and all(states.get(mod_id) == READY for mod_id in ids)
        if done:
            self.all_ready.setText(f"All {mods_words(len(ids))} ready")
        set_shown(self.all_ready, done)
        line = page_words(place) if place else (
            f"ARK still has to install {mods_words(len(pending))}. Open ARK and wait in its main menu until it’s done."
            if pending and not wanted else "")
        self.line.setText(line)
        set_shown(self.line, bool(line))
        whole = isinstance(place, CollectionPlace)
        self.resume_button.setText("One by one" if whole else "Next mod")
        self.resume_button.setAccessibleName("Open the missing mods in Steam one by one" if whole else
                                             "Open the next mod in Steam")
        self.resume_button.setEnabled(True)
        set_shown(self.resume_button, place is not None)
        set_shown(self.cancel_button, place is not None)
        self.problem.setText(steam.problem)
        set_shown(self.problem, bool(steam.problem))
        self.wait_for_ark(tuple(pending) if place is None and not wanted else ())
        ended, self.in_steam_run = self.in_steam_run and place is None, place is not None
        if ended:
            self.screen.read_on_pc(force=True)   # what is ready now

    def wait_for_ark(self, mods):
        """ARK installs ``mods`` outside Connect: look at its folder now and then while they are missing, so "ready"
        shows up by itself (steam_get.SteamGet.settle does it for the worlds)."""
        if not mods:
            self.settling.stop()
            self.waited_for = None
        elif mods != self.waited_for:   # new ones, or one more is in: ARK is at work
            self.waited_for, self.rounds = mods, SETTLE_ROUNDS
            self.settling.start()

    def settle(self):
        if not self.isVisible():
            return   # another page is open: looked at again once this one is back
        self.rounds -= 1
        if self.rounds <= 0:
            self.settling.stop()
            return
        self.screen.read_on_pc(force=True)

    def refresh(self):
        self.follow()
        usable = self.usable()
        set_shown(self, usable)
        if not usable:
            return
        if self.through_steam():
            self.refresh_steam()
            return
        found = self.on_pc()
        if self.state == IDLE and self.done_ids and found is not self.stale:
            self.done_ids, self.stale = set(), None   # read again since the run: the answer has them
        states = self.states()
        if self.failed_id is not None and states.get(self.failed_id) == READY:
            self.failed_id, self.problem_words = None, ""
        pending = self.pending()
        running, paused = self.state == RUNNING, self.state == PAUSED
        idle = self.state == IDLE
        if idle and pending:
            size = self.sizes(pending)
            words = f"Download {mods_words(len(pending))}" + (f" · {shown_size(size)}" if size else "")
            if self.start_button.text() != words:
                self.start_button.setText(words)
                self.start_button.setAccessibleName(f"{words} of this list")
        ark = ARK_OPEN if (idle and pending or paused) and self.ark_open() else ""
        self.start_button.setEnabled(not ark)
        self.resume_button.setEnabled(not ark)
        set_shown(self.start_button, idle and bool(pending))
        ids = self.ids()
        all_ready = idle and bool(ids) and all(states.get(mod_id) == READY or mod_id in self.done_ids
                                               for mod_id in ids)
        if all_ready:
            self.all_ready.setText(f"All {mods_words(len(ids))} ready")
        set_shown(self.all_ready, all_ready)
        set_shown(self.meter, running or paused)
        set_shown(self.line, running or paused)
        set_shown(self.pause_button, running)
        set_shown(self.resume_button, paused)
        set_shown(self.cancel_button, running or paused)
        if running or paused:
            count, whole, got, total, fraction = self.progress()
            words = f"{count} of {whole}" + (f" · {of_words(got, total)}" if total else "")
            if paused:
                words = f"Paused · {words}"
            elif self.intent:
                words = ("Pausing" if self.intent == "pause" else "Stopping") + f" · {words}"
            elif self.job() is None:
                words = OTHER_FIRST
            else:
                job = self.job()   # the mod it is at, not how many are in: "Unpacking · 3 of 16 · 4.1 of 6.7 GB"
                at = min(whole, count + (job.phase != DONE))
                words = job.line(f"{at} of {whole}", of_words(got, total) if total else "")
            if self.line.text() != words:
                self.line.setText(words)
            self.meter.set_value(fraction)
            stopping = bool(self.intent)
            self.pause_button.setEnabled(not stopping)
            self.cancel_button.setEnabled(not stopping)
        if self.blocked.text() != ark:
            self.blocked.setText(ark)
        set_shown(self.blocked, bool(ark))
        problem = "" if running else self.problem_words
        if self.problem.text() != problem:
            self.problem.setText(problem)
        set_shown(self.problem, bool(problem))

    # Actions: each one the player's own press ----------------------------------------------------------------
    def start(self, _checked=False, ids=None):
        client = self.client()
        if not self.usable() or self.state == RUNNING:
            return False
        ids = tuple(ids if ids is not None else self.pending())
        if not ids:
            return False
        if self.through_steam():
            return client.download_list(self.key(), ids, collection=self.collection())
        if self.ark_open():
            self.refresh()
            return False
        self.problem_words, self.failed_id = "", None
        short = self.short(ids)
        if short is not None:
            need = ("about " if short.about else "") + size_text(short.need)
            self.problem_words = (f"Needs {need}, and {short.drive} has {size_text(short.free)} free. Free up "
                                  f"{missing_words(short.need, short.free)} on {short.drive}, then try again.")
            check = getattr(client, "check", None)
            if callable(check):
                check()   # the free space is read again (a worker thread), for the next press
            self.refresh()
            self.statuses.emit()
            return False
        if self.state != PAUSED:
            self.run_ids, self.done_ids = ids, set()
        self.intent = ""
        if not client.download_list(self.key(), ids, getattr(self.screen, "name", "") or ""):
            self.problem_words = NOT_STARTED
            self.state = IDLE
            self.refresh()
            return False
        self.state = RUNNING
        self.refresh()
        self.statuses.emit()
        return True

    def pause(self, _checked=False):
        self.stop("pause")

    def cancel(self, _checked=False):
        if self.through_steam():
            self.client().steam.stop()
            return
        if self.state == PAUSED:
            self.reset()
            self.refresh()
            self.statuses.emit()
            return
        self.stop("cancel")

    def stop(self, intent):
        client = self.client()
        if self.state != RUNNING or client is None:
            return
        self.intent = intent
        client.cancel_for(self.key())   # emits changed: moved() follows the job

    def resume(self, _checked=False):
        if self.through_steam():
            self.client().steam.next()
            return True
        if self.state != PAUSED:
            return False
        rest = [mod_id for mod_id in self.run_ids if mod_id not in self.done_ids
                and self.states().get(mod_id) != READY]
        if not rest:
            self.reset()
            self.refresh()
            self.statuses.emit()
            return False
        return self.start(ids=rest)

    def retry(self, mod_id):
        """Try again on a failed mod's row: that mod alone."""
        if self.state != IDLE:
            return False
        return self.start(ids=(mod_id,))


def tone_colour(tone):
    return COLORS[TONES[tone]] if tone in TONES else ""
