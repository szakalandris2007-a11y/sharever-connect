"""Remove Sharever Connect: what goes, what stays, and a progress view that never freezes the window.

RemovalJob is the one adapter between this dialog and the engine's removal code (uninstall.py).
Today it runs uninstall.plan and uninstall.run on a QThread. When the engine provides its own
worker (``uninstall.RemovalJob`` with the same signals and ``start(keep_worlds)``), the adapter
forwards to it instead, and the dialog doesn't change.
"""

import traceback

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QGridLayout, QVBoxLayout, QWidget

from ..components import Activity, CheckCircle, Dialog, button, label, line_edit, repolish, row
from .state import size_text

# Order the "Will be removed" list the way a person thinks about it: the app first, details last.
KIND_ORDER = ("program", "app_data", "journal", "network", "credentials", "firewall", "autostart", "server")

# uninstall.run reports these steps, in this order. Labels say what is happening right now.
STEPS = (
    ("hosting", "Checking that no world is running"),
    ("device", "Signing this PC out of Sharever"),
    ("firewall", "Removing firewall rules"),
    ("autostart", "Removing the start-at-sign-in entry"),
    ("servers", "Handling world saves and server files"),
    ("app_data", "Removing settings, logs and cache"),
    ("network", "Removing Sharever Network data"),
    ("program", "Scheduling the app uninstall"),
)
STEP_NAMES = tuple(name for name, _ in STEPS)
STEP_LABELS = dict(STEPS)

DONE_TEXT = "Sharever Connect was removed. Thanks for playing."


def only_here(ctx):
    """Worlds whose newest save is on this PC alone, as [{"worldId", "name", "crew"}], newest first.

    A world counts unless a crew PC has confirmed holding its newest save (replication: "confirmed").
    Worlds that never had a save here aren't listed. ``crew`` is True when "Send the saves to your crew
    first" can help (this PC packed the world's newest save as its host)."""
    import uuid as _uuid

    hosting = getattr(ctx, "hosting", None)
    engine = getattr(hosting, "engine", None)
    worlds = getattr(engine, "worlds", None) or {}
    sender = getattr(getattr(ctx, "crew", None), "sender", None)
    latest = getattr(sender, "latest", None) or {}
    out = []
    for key, world in list(worlds.items()):
        try:
            world_id = str(_uuid.UUID(hex=key))
        except (TypeError, ValueError):
            continue
        has_save = bool(getattr(world, "has_verified_save", False))
        try:
            has_save = has_save or any(world.directory.glob("*.ark"))
        except OSError:
            pass
        if not has_save and world_id not in latest:
            continue
        state = None
        if sender is not None:
            try:
                state, _ = sender.copy_state(world_id)
            except Exception:   # noqa: BLE001  unknown counts as "only here": the safe side
                state = None
        if state == "confirmed":
            continue
        out.append({"worldId": world_id, "name": getattr(world, "title", None) or "A world",
                    "crew": world_id in latest})
    return out


def send_to_crew(ctx, worlds):
    """Offer each listed world's newest save to the crew again now. How many went out."""
    sender = getattr(getattr(ctx, "crew", None), "sender", None)
    sent = 0
    for world in worlds:
        if world.get("crew") and sender is not None:
            try:
                sent += bool(sender.send_now(world["worldId"]))
            except Exception:   # noqa: BLE001
                pass
    return sent


def amount_text(size):
    if not size:
        return ""
    return size_text(size) if size >= 1024**2 else f"{max(1, round(size / 1024))} KB"


class _Worker(QThread):
    def __init__(self, work, parent=None):
        super().__init__(parent)
        self.work = work

    def run(self):
        self.work()


class RemovalJob(QObject):
    """Adapter the remove dialog talks to.

    Signals (the engine's worker should match these):
      planned(items)              plan measured; items is a list of uninstall.Item, or None if it failed
      step(name, index, total)    a step started; index counts from 0
      finished(ok, message)       removal ended (ok is True; failures use ``failed``)
      failed(message)             removal stopped or partly failed; message is the full details
    """

    planned = Signal(object)
    step = Signal(str, int, int)
    finished = Signal(bool, str)
    failed = Signal(str)

    def __init__(self, uninstall, environment, parent=None):
        super().__init__(parent)
        self.uninstall = uninstall
        self.environment = environment
        self.items = None
        self.running = False
        self.removed_any = False   # True once a step past the running-world check ran
        self.results = []
        self.workers = []
        self.engine = None

    # Measuring ------------------------------------------------------------------------------
    def measure(self):
        """Measure what would be removed, off the UI thread (folder sizes can take a while)."""
        def work():
            try:
                items = list(self.uninstall.plan(True, env=self.environment))
            except Exception:  # noqa: BLE001 - shown as "couldn't list"
                items = None
            self.items = items
            self.planned.emit(items)
        self._spawn(work)

    # Removing -------------------------------------------------------------------------------
    def steps(self, keep_worlds):
        """The steps uninstall.run will report, so the list can be drawn before it starts."""
        has_servers = any(getattr(item, "kind", "") == "server" for item in (self.items or ()))
        if keep_worlds and self.items is not None and not has_servers:
            return tuple(name for name in STEP_NAMES if name != "servers")
        return STEP_NAMES

    def start(self, keep_worlds):
        if self.running:
            return
        self.running = True
        self.results = []
        factory = getattr(self.uninstall, "RemovalJob", None)
        if factory is not None:  # the engine's own worker-thread API
            self.engine = factory(keep_worlds, env=self.environment)
            self.engine.step.connect(self._engine_step)
            self.engine.finished.connect(self._engine_finished)
            self.engine.failed.connect(self._engine_failed)
            self.engine.start()
            return
        names = self.steps(keep_worlds)
        total = len(names)

        def progress(result):
            self.results.append(result)
            self.removed_any = self.removed_any or result.step != "hosting"
            if result.step in names:
                following = names.index(result.step) + 1
                if following < total:
                    self.step.emit(names[following], following, total)

        def work():
            self.step.emit(names[0], 0, total)
            try:
                self.uninstall.run(keep_worlds, progress, env=self.environment)
            except Exception as error:  # noqa: BLE001 - reported with details, never swallowed
                self._end(False, f"Removal stopped: {error}\n\n" + traceback.format_exc())
                return
            problems = [result for result in self.results if result.ok is False]
            if problems:
                self._end(False, details(self.results))
            else:
                self._end(True, DONE_TEXT)
        self._spawn(work)

    def _end(self, ok, message):
        self.running = False
        if ok:
            self.finished.emit(True, message)
        else:
            self.failed.emit(message)

    def _engine_step(self, name, index, total):
        self.removed_any = self.removed_any or index > 0
        self.step.emit(name, index, total)

    def _engine_finished(self, ok, message):
        self._end(bool(ok), message if ok else (message or "Removal didn’t finish."))

    def _engine_failed(self, message):
        self._end(False, message)

    def _spawn(self, work):
        worker = _Worker(work, self)
        self.workers.append(worker)
        worker.finished.connect(lambda: self.workers.remove(worker) if worker in self.workers else None)
        worker.start()

    def wait(self, ms=10_000):
        """Tests and shutdown: wait for background work to end."""
        for worker in list(self.workers):
            worker.wait(ms)


def details(results):
    marks = {True: "Done", None: "Finishes after Connect closes", False: "Not done"}
    return "\n".join(f"{marks[result.ok]} · {STEP_LABELS.get(result.step, result.step)}: {result.detail}"
                     for result in results)


class Pages:
    """One visible page at a time. Hidden pages take no room, so the dialog fits the page on screen."""

    def __init__(self, layout, widgets):
        self.widgets = list(widgets)
        self.index = 0
        self.changed = lambda: None
        for position, widget in enumerate(self.widgets):
            layout.addWidget(widget)
            widget.setVisible(position == 0)

    def currentIndex(self):
        return self.index

    def setCurrentIndex(self, index):
        self.index = index
        for position, widget in enumerate(self.widgets):
            widget.setVisible(position == index)
        self.changed()


class StepList(QWidget):
    """One line per step: a ring for waiting, a lit ring for the current one, a check when done."""

    def __init__(self):
        super().__init__()
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(8)
        self.names = ()
        self.marks = {}
        self.labels = {}

    def set_steps(self, names):
        while self.layout_.count():
            item = self.layout_.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.names = tuple(names)
        self.marks, self.labels = {}, {}
        for name in self.names:
            mark = CheckCircle(18)
            text = label(STEP_LABELS.get(name, name), "muted")
            self.marks[name], self.labels[name] = mark, text
            line = QWidget()
            line.setLayout(row(mark, text, spacing=10, stretch_at=1))
            self.layout_.addWidget(line)

    def set_current(self, name):
        if name not in self.names:
            return
        index = self.names.index(name)
        for position, each in enumerate(self.names):
            self.marks[each].set_state(position < index, position == index, animate=True)
            self.labels[each].setProperty("role", "body" if position == index else "muted")
            repolish(self.labels[each])

    def finish(self):
        for each in self.names:
            self.marks[each].set_state(True, animate=True)
            self.labels[each].setProperty("role", "muted")
            repolish(self.labels[each])

    def state(self):
        """(done, current) names, for tests and screen readers."""
        done = [name for name in self.names if self.marks[name].done]
        current = [name for name in self.names if self.marks[name].current]
        return done, (current[0] if current else None)


class RemoveDialog(Dialog):
    """Confirm (what is removed, what is kept, type REMOVE), then progress, then done or failed."""

    WORD = "REMOVE"
    CONFIRM, PROGRESS, RESULT = range(3)

    def __init__(self, parent, job, *, at_risk=(), send=None):
        super().__init__(parent, "Remove Sharever Connect?",
                         "Your Sharever account isn’t affected. Here’s exactly what happens on this PC.",
                         confirm="Remove", destructive=True)
        self.job = job
        self.at_risk = list(at_risk or ())   # worlds whose newest save is on this PC alone (only_here)
        self.send = send                     # send(worlds) -> how many went to the crew, or None
        self.exit_after = False
        self.outcome = None
        self.setMinimumWidth(520)
        self.pages = Pages(self.body, [self._confirm_page(), self._progress_page(), self._result_page()])
        self.pages.changed = lambda: (self.layout().activate(), self.adjustSize())
        self.confirm_button.setEnabled(False)
        self.cancel_button.setDefault(True)
        job.planned.connect(self.show_plan)
        job.step.connect(self.on_step)
        job.finished.connect(self.on_finished)
        job.failed.connect(self.on_failed)
        if job.items is not None:
            self.show_plan(job.items)
        else:
            self.describe()   # "Checking…" until the plan arrives
            job.measure()

    # Pages ----------------------------------------------------------------------------------
    def _confirm_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(label("Will be removed", "group"))
        self.removed_box, self.removed_rows = self._list_card()
        layout.addWidget(self.removed_box)
        layout.addWidget(label("Kept unless you choose otherwise", "group"))
        self.kept_box, self.kept_rows = self._list_card()
        layout.addWidget(self.kept_box)
        self.delete_saves = QCheckBox("Also delete my world saves and server files")
        self.delete_saves.setChecked(False)
        self.delete_saves.toggled.connect(self.describe)
        layout.addWidget(self.delete_saves)
        # The only copy of a world's newest save is never deleted from here (0.4.8: TEST2 after a reinstall).
        self.only_here = label("", "small", wrap=True)
        self.only_here.setVisible(False)
        layout.addWidget(self.only_here)
        self.send_button = button("Send the saves to your crew first", self.send_first, "secondary")
        self.send_button.setVisible(False)
        layout.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignLeft)
        if self.at_risk:
            names = [world["name"] for world in self.at_risk]
            listed = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
            self.delete_saves.setChecked(False)
            self.delete_saves.setEnabled(False)
            self.delete_saves.setToolTip("Connect keeps these saves: this PC has the only copy.")
            self.only_here.setText(f"Only this PC has the newest save of {listed}. Removing Connect keeps "
                                   "these saves on this PC, and installing Connect again finds them.")
            self.only_here.setProperty("role", "warning-small")
            self.only_here.setVisible(True)
            self.send_button.setVisible(callable(self.send) and any(world.get("crew") for world in self.at_risk))
        self.saves_note = label("", "small", wrap=True)
        self.saves_note.setVisible(False)
        layout.addWidget(self.saves_note)
        prompt = label(f"Type {self.WORD} to confirm", "caption")
        self.typed = line_edit(self.WORD)
        self.typed.setAccessibleName(f"Type {self.WORD} to confirm")
        prompt.setBuddy(self.typed)
        self.typed.textChanged.connect(self.check)
        layout.addWidget(prompt)
        layout.addWidget(self.typed)
        return page

    def _progress_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.activity = Activity("Removing Sharever Connect")
        layout.addWidget(self.activity)
        self.step_list = StepList()
        layout.addWidget(self.step_list)
        self.warning = label("Removing… This can take a few minutes. Don’t turn off your PC.", "small", wrap=True)
        layout.addWidget(self.warning)
        return page

    def _result_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.result_text = label("", "small", wrap=True)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result_text)
        self.copy_button = button("Copy details", self.copy_details, "secondary")
        self.copy_button.setVisible(False)
        layout.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.error_details = ""
        return page

    def _list_card(self):
        box = QFrame()
        box.setObjectName("card")
        rows = QVBoxLayout(box)
        rows.setContentsMargins(14, 8, 14, 8)
        rows.setSpacing(6)
        return box, rows

    # Confirm --------------------------------------------------------------------------------
    @property
    def keep_worlds(self):
        return not self.delete_saves.isChecked()

    def show_plan(self, items):
        self.items = items
        self.describe()

    def describe(self):
        items = getattr(self, "items", None)
        keep = self.keep_worlds
        for rows in (self.removed_rows, self.kept_rows):
            while rows.count():
                item = rows.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.setParent(None)
                    widget.deleteLater()
        if items is None and not hasattr(self, "items"):
            self.removed_rows.addWidget(label("Checking what Connect added to this PC…", "small"))
            self.kept_rows.addWidget(label("Checking…", "small"))
            self.check()
            return
        items = sorted(items or [], key=lambda item: KIND_ORDER.index(item.kind) if item.kind in KIND_ORDER else 99)
        optional = [item for item in items if not item.will_remove]    # removed only when the box is ticked
        removed = [item for item in items if item.will_remove] + ([] if keep else optional)
        kept = optional if keep else []
        total = 0
        for item in removed:
            total += item.size_bytes
            self.removed_rows.addWidget(self._line(item.label, item.size_bytes))
        if any(item.kind == "credentials" for item in removed):
            self.removed_rows.addWidget(label("This PC gets unlinked from your Sharever account.", "small", wrap=True))
        if not items:
            self.removed_rows.addWidget(label("Connect couldn’t list what it installed. Nothing will be removed.",
                                              "small", wrap=True))
        else:
            self.removed_rows.addWidget(label(f"About {size_text(total)} will be freed.", "small"))
        for item in kept:
            self.kept_rows.addWidget(self._line("Worlds, saves, backups and the ARK server install",
                                                item.size_bytes, item.path))
        self.kept_rows.addWidget(self._line("Your Sharever account and crew", 0))
        if not keep:
            self.saves_note.setText("World saves and backups can’t be recovered after this.")
            self.saves_note.setProperty("role", "error")
        else:
            self.saves_note.setText("You can back up or delete the kept files later." if kept else "")
            self.saves_note.setProperty("role", "small")
        repolish(self.saves_note)
        self.saves_note.setVisible(bool(self.saves_note.text()))
        self.check()

    def _line(self, text, size, path=""):
        line = QWidget()
        grid = QGridLayout(line)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.addWidget(label(text, "body", wrap=True), 0, 0)
        amount = label(amount_text(size), "mono")
        amount.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(amount, 0, 1)
        if path:
            where = label(path, "small", wrap=True)
            where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(where, 1, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        return line

    def send_first(self):
        sent = self.send([world for world in self.at_risk if world.get("crew")]) if callable(self.send) else 0
        self.send_button.setEnabled(False)
        self.send_button.setText("Sending to your crew…" if sent else "Nothing to send")
        if sent:
            self.only_here.setText(self.only_here.text() + " The copies go out while Connect is open: wait until "
                                   "Worlds says your crew has them, then remove Connect.")

    def check(self):
        listed = bool(getattr(self, "items", None))
        self.confirm_button.setEnabled(listed and self.typed.text().strip().upper() == self.WORD)

    def kept_texts(self):
        return [w.text() for w in self.kept_box.findChildren(type(self.saves_note))]

    def removed_texts(self):
        return [w.text() for w in self.removed_box.findChildren(type(self.saves_note))]

    # Running --------------------------------------------------------------------------------
    @property
    def running(self):
        return self.pages.currentIndex() == self.PROGRESS

    def accept(self):
        page = self.pages.currentIndex()
        if page == self.CONFIRM:
            if self.confirm_button.isEnabled():
                self.begin()
        elif page == self.RESULT:
            super().accept()

    def reject(self):
        if self.running:
            return  # never leave a half-done removal by Esc or the title bar
        if self.pages.currentIndex() == self.RESULT:
            super().accept()
            return
        super().reject()

    def closeEvent(self, event):
        if self.running:
            event.ignore()
            return
        super().closeEvent(event)

    def begin(self):
        self.heading.setText("Removing Sharever Connect")
        self.detail.setVisible(False)
        self.step_list.set_steps(self.job.steps(self.keep_worlds))
        self.pages.setCurrentIndex(self.PROGRESS)
        self.cancel_button.setEnabled(False)
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText("Close")
        self.adjustSize()
        self.job.start(self.keep_worlds)

    def on_step(self, name, index, total):
        if name not in self.step_list.names:
            self.step_list.set_steps(self.job.steps(self.keep_worlds) if name in STEP_NAMES else
                                     (*self.step_list.names, name))
        self.step_list.set_current(name)

    def on_finished(self, ok, message):
        self.step_list.finish()
        self.outcome = True
        self.exit_after = True
        self.heading.setText(message or DONE_TEXT)
        later = [result for result in getattr(self.job, "results", []) if result.ok is None]
        self.result_text.setText("Windows finishes the last clean-up after Connect closes." if later else "")
        self.result_text.setVisible(bool(later))
        self._show_result()

    def on_failed(self, message):
        self.outcome = False
        self.exit_after = bool(getattr(self.job, "removed_any", False))
        self.heading.setText("Removal didn’t finish")
        self.error_details = message
        self.result_text.setText(message)
        self.result_text.setProperty("role", "error")
        repolish(self.result_text)
        self.result_text.setVisible(True)
        self.copy_button.setVisible(True)
        self._show_result()

    def _show_result(self):
        self.pages.setCurrentIndex(self.RESULT)
        self.cancel_button.setVisible(False)
        self.confirm_button.setText("Close")
        self.confirm_button.setEnabled(True)
        self.confirm_button.setProperty("kind", "primary")
        repolish(self.confirm_button)
        self.confirm_button.setFocus()
        self.adjustSize()

    def copy_details(self):
        QApplication.clipboard().setText(self.error_details)
        self.copy_button.setText("Copied")


def remove_connect(parent, hosting_active, finish_exit, *, uninstall=None, job=None, ctx=None):
    if uninstall is None:
        from .. import uninstall

    environment = uninstall.WindowsEnvironment(hosting_active=hosting_active)
    if environment.hosting_running():
        Dialog(parent, "Stop your world first",
               "A world is running or Connect can’t confirm that it stopped. "
               "Use Stop… on Home to save and stop it, then try again.", confirm="OK", cancel=None).exec()
        return
    job = job or RemovalJob(uninstall, environment, parent)
    at_risk = only_here(ctx) if ctx is not None else ()
    chooser = RemoveDialog(parent, job, at_risk=at_risk,
                           send=(lambda worlds: send_to_crew(ctx, worlds)) if ctx is not None else None)
    chooser.exec()
    if chooser.exit_after:
        finish_exit()
