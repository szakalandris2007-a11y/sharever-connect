"""The "This PC has the newest save" part of Delete and Leave (build27).

Delete is never refused over it: the dialog offers the safe way first (Send the save first when a PC that can
take it is online, Keep a copy on this PC when nobody is) and Delete anyway beside it, whatever else goes on.
Leaving only recommends it (0.5.3): one button sends the save and leaves, or keeps a copy and leaves, and a quiet
one leaves without either. With nothing newer on this PC there is no word about saves. Only a world that runs here has
to be stopped first, and the button goes there. No state ends without a way out, and the saves on this PC stay.

Where the newest save is comes from one function, save_guard.newest, read off the UI thread. The send is the checked
one (replication.ReplicaSender.send_to); the dialog goes on only when a crew PC has confirmed the save. Nothing here
stops, starts or changes a world.
"""

from pathlib import Path

from PySide6.QtCore import QStandardPaths, QTimer, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from .. import save_guard
from ..components import Activity, Dialog, button, label, repolish
from ..words import pc_words

LOOKING = "Looking for a PC that can take the save…"
CHECKING = "Checking where the newest save is…"
NOBODY = "No PC that can take the save is online right now."
SENDING = "Sending the save. The other PC checks it before it keeps it."
COPYING = "Copying the save and checking the copy…"
STOP_FIRST = "Save and stop the world first."
PACKING_DELETE = "You can send or copy it once it’s packed."
SEND_WORDS = "Send the save first"
KEEP_WORDS = "Keep a copy on this PC"
SEND_LEAVE = "Send the save, then leave"
KEEP_LEAVE = "Keep a copy and leave"
WITHOUT_LEAVE = "Leave without a copy"
OTHER_FOLDER = "Choose another folder…"
GO_THERE = "Go to the world"
STAY = "Stay"
SAVES_STAY = "The saves on this PC stay here."
COPIES = "Sharever saves"   # the folder in Documents a copy goes to
STAY_WORLD = "Stay in the world"
STAY_CREW = "Stay in the crew"
DECIDE = "Stay or leave…"
KEEP_LEAVING = "Keep leaving"
STILL_SENDING = "The save is still being sent. Follow it in Save copies."
NO_COPY = "A copy isn’t possible either."
LOOK_LIMIT = 60_000   # ms a look at the saves or for PCs may take; after that it counts as "can't be checked"
LEAVE_LIMIT = 10_000  # the same while the player waits to leave


def pick_folder(parent):
    """The folder the copy goes to ("" when the player closed the picker)."""
    return QFileDialog.getExistingDirectory(parent, "Choose a folder for the copy of the save", "")


def copies_folder():
    """Where Keep a copy and leave puts it: a folder of its own in Documents, made when it is needed."""
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) / COPIES


def running_text(name):
    return f"{name or 'This world'} is running on this PC. Save and stop it first, then leave."


def listed(names):
    names = [name for name in names if name]
    if len(names) > 1:
        return f"{', '.join(names[:-1])} and {names[-1]}"
    return names[0] if names else "this world"


def newest_here_text(names):
    return f"This PC has the newest save of {listed(names)}."


def maybe_here_text(names):
    return f"This PC may have the only copy of the newest save of {listed(names)}."


def on_your_pc_text(names):
    return f"The newest save of {listed(names)} is on your other PC, not on this one."


def quiet(control):
    """A dialog button the keyboard never lands on (no Tab focus in Connect)."""
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    control.setAutoDefault(False)
    return control


def set_kind(control, kind):
    if control.property("kind") != kind:
        control.setProperty("kind", kind)
        repolish(control)


# Before and after a dialog -----------------------------------------------------------------------------------
_asking = set()


def decide_first(ctx, worlds, then, wait=1200):
    """Look up where the newest saves of ``worlds`` ([(worldId, name)]) are, off the UI thread, then
    ``then({world id: save_guard.Newest})``. When that takes longer than ``wait`` ms: ``then({})``, so a slow drive
    never keeps a dialog from opening (it goes on looking itself). A second click meanwhile does nothing."""
    ids = tuple(str(world_id).lower() for world_id, _name in worlds)
    if ids in _asking:
        return
    _asking.add(ids)
    told = []

    def tell(found):
        if told:
            return
        told.append(True)
        _asking.discard(ids)
        then(found)

    save_guard.check(getattr(ctx, "crew", None), ids, tell)
    if not told:
        QTimer.singleShot(wait, lambda: tell({}))


def all_safe(found, worlds):
    return bool(found) and all(found[str(w).lower()].safe if str(w).lower() in found else False for w, _n in worlds)


def holds_back(where, world_id, accepted):
    """Whether this save keeps the player in for now: it isn't safe elsewhere, and isn't the one they were told about
    when they chose to leave (``accepted``: {world id: Newest}). ``accepted`` None: Leave without a copy, whatever is
    here. Then only a world that runs on this PC does."""
    if accepted is None:
        return where.state == save_guard.RUNNING
    return not where.safe and not (where.can_give_up and world_id in accepted and where.same(accepted[world_id]))


def held_back(ctx, accepted):
    """For FriendsFeed.leave_crew: asked on its worker right before leaving, with the crew's worlds as sharever.app
    lists them at that moment. A world that came since the dialog counts too."""
    crew = getattr(ctx, "crew", None)

    def still(worlds):
        ids = {str(world_id).lower() for world_id, _name in worlds}
        return [world_id for world_id in sorted(ids)
                if holds_back(save_guard.newest(crew, world_id, ask="now"), world_id, accepted)]

    return still


def leave_or_ask(ctx, worlds, accepted, leave, again):
    """The dialog said leave: look once more, and ``leave()``. When something on this PC changed since (a newer save, a
    world that started) ``again()``: the player is asked about that."""
    def checked(found):
        if any(holds_back(where, world_id, accepted) for world_id, where in found.items()):
            again()
        else:
            leave()

    save_guard.check_soon(getattr(ctx, "crew", None), [world_id for world_id, _name in worlds], checked,
                          lambda late: QTimer.singleShot(LEAVE_LIMIT, late))


class SaveFirst(QWidget):
    """The warning, who is online, and the send or the copy with its progress.

    ``state``: "looking" → "packing" (not packed yet: looked up again each second) | "stuck" (it can't go back) |
    "online" | "offline" → "sending" | "copying" → "done"; "clear" when the save is safe elsewhere after all. A try
    that failed goes back to where it was, with the reason shown. ``where``: what is known already ({}: nothing yet).
    ``leaving``: the part for leaving. Only a save on this PC that may be newer than everyone else's counts there; with
    none it is "plain" (at most a sentence about a save that is elsewhere or can't be read), or "running"."""

    changed = Signal()
    finished = Signal(str)   # "sent" (a crew PC confirmed every save) or "copied"

    def __init__(self, ctx, worlds, where=None, leaving=False):
        super().__init__()
        self.ctx, self.leaving = ctx, leaving
        self.worlds = [(str(world_id).lower(), name or "") for world_id, name in worlds]
        self.state, self.found, self.alive, self.kept = "looking", {}, True, []
        self.where = dict(where or {})
        self.asking = self.last_look = self.copy_failed = False
        self.behind = ""   # how far behind everyone else's copy is, once known
        self.rounds = 0
        self.problem = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        unsure = where is not None and not where or any(found.stuck for found in self.where.values())
        self.warning = label(self.where_text(maybe_here_text if unsure else newest_here_text, self.worlds), "warning-small",
                             wrap=True)
        layout.addWidget(self.warning)
        self.status = label(CHECKING if where is not None and not where else LOOKING, "small", wrap=True)
        layout.addWidget(self.status)
        self.activity = Activity("Working on the save")
        self.activity.hide()
        layout.addWidget(self.activity)
        if leaving:
            self.say_where()
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.poll)
        QTimer.singleShot(0, self, self.look)   # with self: never after the dialog is gone

    @property
    def crew(self):
        return getattr(self.ctx, "crew", None)

    @property
    def working(self):
        return self.state in ("sending", "copying")

    def name_of(self, world_id):
        return next((name for world, name in self.worlds if world == world_id), "")

    def where_text(self, here_text, worlds):
        """Where the newest saves of ``worlds`` are: ``here_text`` for the ones that may be on this PC."""
        there = [name for w, name in worlds if w in self.where and self.where[w].yours is not None]
        here = [name for w, name in worlds if w not in self.where or self.where[w].yours is None]
        return " ".join([here_text(here)] * bool(here) + [on_your_pc_text(there)] * bool(there))

    def say_where(self):
        """Leaving: what is at stake, in a sentence or two. Nothing at all when nothing is."""
        ours = self.saves()
        sure = [name for w, name in ours if self.where[w].surely_newest]
        maybe = [name for w, name in ours if not self.where[w].surely_newest]
        said = [newest_here_text(sure)] * bool(sure) + [maybe_here_text(maybe)] * bool(maybe)
        said += [self.behind] * bool(self.behind and len(ours) == 1)
        said += [SAVES_STAY] * bool(ours)
        there = [name for w, name in self.worlds if w in self.where and self.where[w].yours is not None]
        said += [on_your_pc_text(there)] * bool(there)
        said += dict.fromkeys(self.said(w) for w, _name in self.worlds if w in self.where and not self.where[w].safe
                              and self.where[w].yours is None and not self.where[w].counts)
        self.warning.setText(" ".join(said))
        self.warning.setVisible(bool(said))

    def saves(self):
        """Leaving: [(world id, name)] of the worlds with a save on this PC that may be newer than everyone else's."""
        return [(w, name) for w, name in self.worlds if w in self.where and self.where[w].counts]

    def known(self):
        return len(self.where) >= len(self.worlds)

    def open_worlds(self):
        """[(world id, name)] of the ones whose newest save isn't known to be safe elsewhere. Leaving: the ones with a
        save here that counts, once that is known."""
        if self.leaving and self.known():
            return self.saves()
        return [(world_id, name) for world_id, name in self.worlds
                if world_id not in self.where or not self.where[world_id].safe]

    def stuck_worlds(self):
        return {world_id: where for world_id, where in self.where.items() if where.stuck}

    def unsafe(self):
        """{world id: Newest} of the saves that aren't known to be safe elsewhere."""
        return {world_id: where for world_id, where in self.where.items() if not where.safe}

    def copyable(self):
        """The worlds a copy can be kept of now. Leaving: only the saves that aren't safe elsewhere."""
        found = self.unsafe() if self.leaving else self.stuck_worlds() if self.state == "stuck" else dict(self.where)
        return [(world_id, name) for world_id, name in self.worlds if world_id in found and found[world_id].can_copy]

    def accepted(self):
        """{world id: Newest} of the saves the player was told about."""
        return self.unsafe()

    def _set(self, state, words):
        self.state = state
        if self.leaving:
            self.say_where()
        self.status.setText(words)
        self.status.setVisible(bool(words))
        self.activity.setVisible(self.working)
        self.changed.emit()

    def stop(self):
        self.alive = False
        self.timer.stop()

    # Where the newest save is
    def look(self):
        if self.alive and self.state == "looking":
            self.ask()

    def ask(self):
        if self.asking or not self.alive:
            return
        self.asking = True
        save_guard.check_soon(self.crew, [world_id for world_id, _name in self.worlds], self.looked_up,
                              lambda late: QTimer.singleShot(LEAVE_LIMIT if self.leaving else LOOK_LIMIT, self, late),
                              ask="now" if self.last_look else True)

    def looked_up(self, where):
        self.asking = False
        if not self.alive or self.state in ("copying", "done") or (self.state == "sending" and not self.last_look):
            return
        before, self.where = self.where, where
        open_, sent = self.open_worlds(), self.last_look
        self.last_look = False
        if self.leaving and any(found.state == save_guard.RUNNING for found in where.values()):
            self._set("running", "")
            self.timer.start()
            return
        if self.leaving and not open_ and not sent and self.unsafe():
            self._set("plain", "")   # nothing on this PC to send or copy, only something to say
            self.timer.start()
            return
        if not open_:
            self.timer.stop()
            if sent:
                self._set("done", "A crew PC has the save and checked it.")
                self.finished.emit("sent")
            else:
                self._set("clear", "")
            return
        if set(before) != set(where) or any(not found.same(before[w]) for w, found in where.items()):
            self.copy_failed, self.behind = False, ""   # another save, or another state of it
        if len(open_) != 1 or not where[open_[0][0]].comparable:
            self.behind = ""   # it isn't packed yet: only an older save's time is known
        elif self.leaving and not self.behind:
            self.ask_behind(open_[0][0])
        waiting = next((w for w, _name in open_ if where[w].state in (save_guard.PACKING, save_guard.RUNNING)), None)
        stuck = next((w for w, _name in open_ if where[w].stuck), None)
        if waiting is not None:
            self.say_where() if self.leaving else self.warning.setText(self.where_text(newest_here_text, open_))
            if not (self.state == "packing" and self.problem):   # why no copy was kept stays on screen
                self._set("packing", self.said(waiting) if self.leaving else f"{self.said(waiting)} {PACKING_DELETE}")
            self.timer.start()
        elif stuck is not None:
            self.say_where() if self.leaving else self.warning.setText(self.where_text(maybe_here_text, open_))
            if not (self.state == "stuck" and self.problem):
                self._set("stuck", self.stuck_words(stuck))
            self.timer.start()
        elif self.problem and self.state in ("online", "offline"):
            return   # ready to send, and why the last try failed stays on screen
        else:
            self.timer.stop()
            self.warning.setText(self.where_text(newest_here_text, open_))
            self.problem = ""
            self._set("looking", LOOKING)
            self.find_pcs(open_)

    def ask_behind(self, world_id):
        spawn, about = getattr(self.crew, "spawn", None), self.where[world_id]
        if not callable(spawn):
            return

        def done(words, error):
            now = self.where.get(world_id)
            if now is None or not now.comparable or not now.same(about):
                return   # another save meanwhile
            if self.alive and error is None and words and self.leaving and not self.working:
                self.behind = words
                self.say_where()
                self.changed.emit()

        spawn(lambda: save_guard.crew_copy_words(self.crew, world_id), done)

    def said(self, world_id):
        """Why, with the world's name when there is more than one."""
        name = self.name_of(world_id)
        return f"{name}: {self.where[world_id].why}" if len(self.worlds) > 1 and name else self.where[world_id].why

    def stuck_words(self, world_id):
        words = self.said(world_id)
        return words if self.copyable() or self.where[world_id].yours is not None or self.leaving else f"{words} {NO_COPY}"

    def copied_words(self):
        return "Copy kept and checked: " + ", ".join(self.kept)

    # Who is online
    def find_pcs(self, worlds):
        waiting = {world_id for world_id, _name in worlds}

        def got(world_id, found):
            self.found[world_id] = found or []
            waiting.discard(world_id)
            if not waiting and self.alive and self.state == "looking":
                self.looked(worlds)

        QTimer.singleShot(LEAVE_LIMIT if self.leaving else LOOK_LIMIT, self, lambda: self.looked(worlds)
                          if waiting and self.alive and self.state == "looking" else None)
        for world_id, _name in worlds:
            save_guard.look(self.crew, world_id, lambda found, w=world_id: got(w, found), alive=lambda: self.alive)

    def looked(self, worlds):
        if all(self.found.get(world_id) for world_id, _name in worlds):
            names = []
            for world_id, _name in worlds:
                for member in self.found[world_id]:
                    words = pc_words(member.get("name") or None, "A crew PC")
                    if words not in names:
                        names.append(words)
            self._set("online", "Online now: " + ", ".join(names))
        else:
            self._set("offline", NOBODY)

    # Send the save first
    def send(self):
        if self.state != "online":
            return
        for world_id, _name in self.open_worlds():
            try:
                problem = save_guard.start_send(self.crew, world_id, self.found.get(world_id) or ())
            except Exception:   # noqa: BLE001
                problem = save_guard.SEND_FAILED
            if problem:
                self.fail("online", f"The save wasn’t sent: {problem}")
                return
        self.problem = ""
        self._set("sending", SENDING)
        self.timer.start()
        self.poll()

    def poll(self):
        if not self.alive or self.state not in ("sending", "packing", "stuck", "plain", "running"):
            self.timer.stop()
            return
        self.rounds += 1
        if self.state != "sending":
            if self.state == "packing" or self.rounds % 3 == 0:
                self.ask()
            return
        confirmed, worlds = 0, self.open_worlds()
        for world_id, _name in worlds:
            progress, why = save_guard.send_progress(self.crew, world_id)
            if progress in ("failed", "stopped"):
                self.timer.stop()
                self.fail("online", f"The save wasn’t sent: {why}")
                self.ask()   # what it is now: still to send, or changed meanwhile
                return
            confirmed += progress == "confirmed"
        if confirmed == len(worlds):
            self.last_look = True   # and no newer save came meanwhile
            self.ask()
        elif len(worlds) > 1:
            self.status.setText(f"{SENDING} {confirmed} of {len(worlds)} confirmed.")

    def fail(self, state, words):
        self.problem = words
        self._set(state, words)

    # Keep a copy on this PC
    def pick_and_keep(self):
        self.keep(pick_folder(self.window()))

    def keep(self, folder):
        if self.state not in (("offline", "online", "stuck", "packing", "looking") if self.leaving
                              else ("offline", "online", "stuck")) or not folder:
            return
        from ..background import read_later
        crew, worlds, back, known = self.crew, self.copyable(), self.state, dict(self.where)
        if not worlds:
            return
        toast = getattr(self.ctx, "toast", None)

        def work():
            if self.leaving:
                try:
                    Path(folder).mkdir(parents=True, exist_ok=True)
                except OSError as error:
                    raise save_guard.CopyFailed("Connect couldn’t make that folder. Pick another one.") from error
            return [save_guard.keep_copy(crew, world_id, name, folder, known.get(world_id)) for world_id, name in worlds]

        def done(paths):
            self.kept = [str(path) for path in paths]
            if not self.alive:
                if callable(toast):
                    toast("Copy kept and checked", ", ".join(self.kept), "success")
                return
            self._set("done", self.copied_words())
            self.finished.emit("copied")

        def failed(error):
            why = str(error) if isinstance(error, save_guard.CopyFailed) else "Connect couldn’t copy the save."
            if not self.alive:
                if callable(toast):
                    toast("No copy was kept", why, "warning")
                return
            self.copy_failed = True
            self.fail(back, f"No copy was kept: {why}")
            if back in ("stuck", "packing"):
                self.timer.start()
            else:
                self.ask()

        self.problem = ""
        self._set("copying", COPYING)
        read_later(self, "keep copy", work, done, failed)


class GuardedDialog(Dialog):
    """A Dialog that may carry the SaveFirst part. ``outcome`` says how it was accepted: "plain" (nothing to
    guard), "anyway", "sent", "copied", "without" (Leave without a copy), "stay" or "open" (the world that runs here)."""

    guard = None
    first_button = None
    outcome = None
    running = False
    stop_first = None
    plain_words = ""

    def add_guard(self, ctx, worlds, where=None, leaving=False):
        self.guard = SaveFirst(ctx, worlds, where, leaving)
        self.body.addWidget(self.guard)
        self.guard.changed.connect(self.update_buttons)
        self.guard.finished.connect(self.guarded)

    def add_first_button(self, words, icon_name):
        """The safe choice, left of the confirm button."""
        self.first_button = quiet(button(words, self.first, "primary", icon_name))
        self.actions.insertWidget(self.actions.count() - 1, self.first_button)

    def block_running(self):
        """The world runs: nothing is deleted or left, and nothing here stops it."""
        self.running = True
        self.stop_first = label(STOP_FIRST, "warning-small", wrap=True)
        self.body.addWidget(self.stop_first)
        self.update_buttons()

    def allowed(self):
        """Whatever else the dialog wants before it goes on (the typed name)."""
        return True

    def first(self):
        raise NotImplementedError

    @property
    def clear(self):
        """Nothing to guard: the newest save is known to be safe elsewhere."""
        return self.guard is None or self.guard.state == "clear"

    def update_buttons(self):
        self.confirm_button.setEnabled(not self.running and self.allowed())
        if self.guard is not None:
            self.guard.setVisible(not self.clear) if self.isVisible() or self.clear else None
        if self.isVisible():
            QTimer.singleShot(0, self.fit)

    def guarded(self, how):
        self.outcome = how
        Dialog.accept(self)

    def accept(self):
        if self.running or not self.allowed():
            return   # Enter can't get round a button that is off
        self.outcome = "plain" if self.clear else "anyway"
        super().accept()

    def done(self, result):
        if self.guard is not None:
            if self.guard.state == "sending" and result != Dialog.DialogCode.Accepted:
                toast = getattr(self.guard.ctx, "toast", None)
                if callable(toast):
                    toast("The save is still on its way", STILL_SENDING, "info")
            self.guard.stop()
        super().done(result)


class DeleteGuard(GuardedDialog):
    """Delete with the save part: Send the save first or Keep a copy on this PC, and Delete anyway, which stays on
    while a save is packed, sent or copied."""

    def add_delete_guard(self, ctx, worlds, plain_words, where=None):
        self.plain_words = plain_words
        self.add_guard(ctx, worlds, where)
        self.add_first_button(SEND_WORDS, "Upload")
        self.update_buttons()

    def update_buttons(self):
        guard = self.guard
        if self.first_button is not None and guard is not None:
            if guard.state in ("online", "offline", "stuck"):
                online = guard.state == "online"
                words = SEND_WORDS if online else KEEP_WORDS
                if self.first_button.text() != words:
                    from ..components import spaced_icon, BUTTON_ICON
                    self.first_button.setText(words)
                    self.first_button.setIcon(spaced_icon("Upload" if online else "Folder", "text", BUTTON_ICON))
            self.first_button.setEnabled(not self.running and self.allowed() and (
                guard.state in ("online", "offline") or guard.state == "stuck" and bool(guard.copyable())))
            if self.clear or guard.state == "stuck" and not guard.copyable():
                self.first_button.hide()   # nothing to keep safe, or no copy is possible (said above)
            elif self.isVisible():
                self.first_button.show()
            if self.clear:
                self.confirm_button.setText(self.plain_words)
            # One filled button: the one that keeps the save safe while it is there, else the deletion itself.
            set_kind(self.confirm_button, "danger" if self.first_button.isHidden() or not self.first_button.isEnabled()
                     else "secondary")
        super().update_buttons()

    def first(self):
        if self.guard.state == "online":
            self.guard.send()
        elif self.guard.state in ("offline", "stuck"):
            self.guard.keep(pick_folder(self))


class LeaveGuard(GuardedDialog):
    """Leave with the save part. The recommended button sends the save or keeps a copy, and leaves with the same press;
    Leave without a copy beside it asks nothing more. With nothing newer on this PC there is just Leave. While a world
    of it runs here, the button goes to that world: nothing here stops it."""

    without_button = None
    runs = None          # (world id, name) of the world that runs here

    def add_leave_guard(self, ctx, worlds, plain_words="", where=None):
        self.plain_words, self.plain_kind = plain_words, self.confirm_button.property("kind")
        self.without_button = quiet(button(WITHOUT_LEAVE, self.without, "ghost", "SignOut"))
        self.actions.insertWidget(self.actions.indexOf(self.confirm_button), self.without_button)
        self.add_guard(ctx, worlds, where, leaving=True)
        self.update_buttons()

    def block_running(self, world=None):
        self.runs = world or ("", "")
        self.running = True
        if self.stop_first is None:   # the guard may have found it running already: said once
            self.stop_first = label("", "warning-small", wrap=True)
            self.body.addWidget(self.stop_first)
        self.stop_first.setText(running_text(self.runs[1]))
        self.update_buttons()

    def running_now(self):
        """(world id, name) of the world that runs here, also one that started while the dialog is open."""
        guard = self.guard
        if guard is None or self.runs is not None and (self.runs[0] not in guard.where
                                                       or save_guard.running_here(guard.crew, self.runs[0])):
            return self.runs
        return next(((w, name) for w, name in guard.worlds
                     if w in guard.where and guard.where[w].state == save_guard.RUNNING), None)

    def choice(self):
        """(words, icon, kind, on, what it does) of the main button now."""
        guard = self.guard
        if self.running_now() is not None:
            return GO_THERE, "Worlds", "primary", bool(self.running_now()[0]), self.go_there
        plain = self.plain_words, "SignOut", self.plain_kind, True, self.leave
        if guard is None or self.clear or guard.state == "plain":
            return plain
        if not guard.known():
            return (*plain[:3], False, self.leave)   # a few seconds at most (LEAVE_LIMIT)
        if not guard.saves():
            return plain
        if guard.state in ("sending", "looking") or guard.state == "online" and not guard.problem:
            return SEND_LEAVE, "Upload", "primary", guard.state == "online", guard.send
        if guard.copy_failed:
            return OTHER_FOLDER, "Folder", "primary", not guard.working, guard.pick_and_keep
        whole = len(guard.copyable()) >= len(guard.saves())
        return KEEP_LEAVE, "Folder", "primary", whole and not guard.working, self.keep

    def update_buttons(self):
        from ..components import BUTTON_ICON, spaced_icon
        if self.plain_words or self.runs is not None:
            words, icon_name, kind, on, _act = self.choice()
            if self.confirm_button.text() != words:
                self.confirm_button.setText(words)
                self.confirm_button.setIcon(spaced_icon(icon_name, "text", BUTTON_ICON))
            set_kind(self.confirm_button, kind)
        super().update_buttons()
        if not (self.plain_words or self.runs is not None):
            return
        self.confirm_button.setEnabled(on)
        guard = self.guard
        if guard is not None:
            busy = self.running_now() is not None
            guard.setVisible(not busy and not self.clear)
            if busy and self.stop_first is None:
                self.stop_first = label("", "warning-small", wrap=True)
                self.body.addWidget(self.stop_first)
            if self.stop_first is not None:
                self.stop_first.setText(running_text(self.running_now()[1]) if busy else "")
                self.stop_first.setVisible(busy)
            self.without_button.setVisible(not busy and not self.clear and guard.known() and bool(guard.saves()))
            self.without_button.setEnabled(guard.state != "copying")

    def accept(self):
        if self.plain_words or self.runs is not None:
            _words, _icon, _kind, on, act = self.choice()
            if on:   # Enter can't get round a button that is off
                act()
            return
        super().accept()

    def leave(self):
        self.end("plain")

    def without(self):
        if self.running_now() is None and self.guard.state != "copying":
            self.end("without")

    def go_there(self):
        self.end("open")

    def keep(self):
        self.guard.keep(copies_folder())

    def end(self, how):
        self.outcome = how
        Dialog.accept(self)

    def guarded(self, how):
        if how == "copied":
            toast = getattr(self.guard.ctx, "toast", None)
            if callable(toast):
                toast("Copy kept and checked", ", ".join(self.guard.kept), "success")
        super().guarded(how)

    def accepted_saves(self):
        """{world id: Newest} of the saves the player was told about, or None: they leave whatever is here."""
        if self.outcome == "without":
            return None
        return self.guard.accepted() if self.guard is not None else {}


class LeaveCrewDialog(LeaveGuard):
    """Leave a crew. ``worlds``: the crew's worlds whose newest save isn't known to be safe elsewhere ([(worldId,
    name)]). ``running``: (world id, name) of one that runs on this PC."""

    def __init__(self, parent, name, detail, ctx=None, worlds=(), running=None, where=None):
        super().__init__(parent, f"Leave {name}?", detail, confirm="Leave crew", cancel=STAY, destructive=True)
        if worlds:
            self.add_leave_guard(ctx, list(worlds), "Leave crew", where)
        if running:
            self.block_running(running)


class StayDialog(Dialog):
    """A leave that waits for the player to confirm it, or is on its way out: what it waits for and the way back.
    ``go_on``: a leave that names no account also offers Keep leaving (``keep_leaving`` then)."""

    keep_leaving = False

    def __init__(self, parent, name, line, why, stay_words, go_on=False):
        super().__init__(parent, f"Leaving {name}", line, confirm=stay_words, cancel="Close", header_icon="SignOut")
        if why:
            self.body.addWidget(label(why, "small", wrap=True))
        if go_on:
            self.go_on = quiet(button(KEEP_LEAVING, self.leave_on, "secondary", "SignOut"))
            self.actions.insertWidget(self.actions.count() - 1, self.go_on)

    def leave_on(self):
        self.keep_leaving = True
        self.reject()


class DecideDialog(LeaveGuard):
    """A waiting leave (asked for before 0.5.3): go on with it now, or stay. The × keeps it waiting. ``line`` and
    ``why``: what the world shows about it, unless it waits for the player."""

    def __init__(self, parent, name, ctx, worlds, stay_words, line="", why="", leave_words="Leave world"):
        super().__init__(parent, f"Leaving {name}", line or "The leave waits for you to choose.",
                         confirm=leave_words, cancel=stay_words, header_icon="SignOut", close_x=True)
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(lambda: self.end("stay"))
        if why:
            self.body.addWidget(label(why, "small", wrap=True))
        self.add_leave_guard(ctx, worlds, leave_words, {})


def stay(parent, ctx, key, name, stay_words):
    """Show a waiting leave; True when the player chose to stay (the leave is forgotten)."""
    leaving = getattr(ctx, "leaving", None)
    if leaving is None or key not in leaving.entries:
        return False
    toast = getattr(ctx, "toast", None)
    say = toast if callable(toast) else lambda *_words: None
    line, why = leaving.words(key)
    unnamed = not leaving.entries[key]["account"]
    if not unnamed and leaving.state(key)[0] == "leaving":
        say(f"Leaving {name}", "Connect is leaving now.", "info")
        return False
    if not unnamed:
        shown = () if leaving.needs_player(key) else (line, why)
        dialog = DecideDialog(parent, name, ctx, leaving.about(key), stay_words, *(shown or ("", "")),
                              leave_words="Leave crew" if leaving.entries[key]["kind"] == "crew" else "Leave world")
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return False
        if dialog.outcome == "open":
            open_running(ctx, parent, dialog)
            return False
        if dialog.outcome != "stay":
            leaving.leave_without(key, dialog.accepted_saves())
            return False
    else:
        dialog = StayDialog(parent, name, line, why, stay_words, go_on=unnamed)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            if dialog.keep_leaving and leaving.confirm(key):
                say(f"Leaving {name}", "The save goes back first, then Connect leaves.", "info")
            return False

    def kept(on_disk):
        if on_disk:
            say("You’re staying", name, "success")
        else:
            say("Your choice isn’t saved yet", f"Connect couldn’t write to this PC’s drive. You stay in {name} for "
                                               "now. Connect keeps trying and says when it’s saved.", "warning")

    if not leaving.cancel(key, kept):
        say("Too late to stay", "The leave is on its way to Sharever.", "warning")
        return False
    return True


def open_running(ctx, parent, dialog):
    """Go to the world: the page of the one that runs here, where Save and stop is."""
    from ..overlays import open_world
    world = dialog.running_now()
    if world and world[0]:
        open_world(parent.window() if parent is not None else None, world[0])
