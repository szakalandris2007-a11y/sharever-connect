"""Remove Sharever Connect without freezing the window.

``uninstall.run`` asks Windows for firewall changes, deletes trees and starts the final clean-up:
each step can take seconds. RemovalJob runs it on a worker thread and reports back through Qt
signals, which arrive on the UI thread. ``uninstall.RemovalJob`` is this class.

UI wiring (views/removal.py)::

    job = uninstall.RemovalJob(keep_worlds, env=environment)
    job.step.connect(on_step)          # (name, index, total) a step started; index counts from 0
    job.finished.connect(on_finished)  # (True, message) every step done or finishing after exit
    job.failed.connect(on_failed)      # (message) stopped or partly failed: one line per step
    job.start()

Step names, in order: hosting, device, firewall, autostart, servers, app_data, network, program
("servers" only when worlds are deleted or there are server folders to keep; ``total`` counts the rest).
When a world is running only "hosting" runs and ``failed`` says why; nothing was removed.

Before anything is deleted, every callback registered with ``uninstall.on_before_removal`` runs
(HostingJobs stops Sharever Network there, so a world copy isn't cut off and reported as failed;
CommandJobs closes its command journal on the UI thread, so the journal can be deleted).
"""

import logging
import threading

from PySide6.QtCore import QObject, Signal

from . import uninstall

log = logging.getLogger("sharever_connect.uninstall")

STEPS = ("hosting", "device", "firewall", "autostart", "servers", "app_data", "network", "program")
LABELS = {
    "hosting": "Checking that no world is running",
    "device": "Signing this PC out of Sharever",
    "firewall": "Removing firewall rules",
    "autostart": "Removing the start-at-sign-in entry",
    "servers": "Handling world saves and server files",
    "app_data": "Removing settings, logs and cache",
    "network": "Removing Sharever Network data",
    "program": "Scheduling the app uninstall",
}
DONE = "Sharever Connect was removed. Thanks for playing."
FAILED = "Connect couldn’t finish removing itself. Close Connect and try again."
MARKS = {True: "Done", None: "Finishes after Connect closes", False: "Not done"}


def details(results):
    """One line per step, for ``failed``."""
    return "\n".join(f"{MARKS[result.ok]} · {LABELS.get(result.step, result.step)}: {result.detail}"
                     for result in results)


class RemovalJob(QObject):
    step = Signal(str, int, int)
    finished = Signal(bool, str)
    failed = Signal(str)

    def __init__(self, keep_worlds, env=None, parent=None, *, before_removal=None, thread=None):
        super().__init__(parent)
        self.keep_worlds = bool(keep_worlds)
        self.env = env
        self.before_removal = before_removal if before_removal is not None else uninstall.before_removal
        self.running = False
        self.results = []
        self._thread = thread or (lambda work: threading.Thread(target=work, name="sharever-remove",
                                                                daemon=True).start())

    def start(self):
        """Begin removing on the worker thread. False when already running."""
        if self.running:
            return False
        self.running = True
        self.results = []
        self._thread(self._work)
        return True

    def steps(self):
        """The steps this removal reports: "servers" only when it deletes or keeps server folders."""
        try:
            servers = not self.keep_worlds or bool(self.env.managed_roots())
        except Exception:  # noqa: BLE001 - listed anyway; the step reports what it found
            servers = True
        return STEPS if servers else tuple(name for name in STEPS if name != "servers")

    def _work(self):
        if self.env is None:
            self.env = uninstall.WindowsEnvironment()
        names = self.steps()
        total = len(names)

        def progress(result):
            self.results.append(result)
            if result.step == "hosting" and result.ok is False:
                return  # a running world stops everything: no further step starts
            following = names.index(result.step) + 1 if result.step in names else total
            if following < total:
                self.step.emit(names[following], following, total)

        self.step.emit(names[0], 0, total)
        try:
            uninstall.run(self.keep_worlds, progress, env=self.env, before_removal=self.before_removal)
        except Exception:  # noqa: BLE001 - reported, never swallowed
            log.exception("Removal failed")
            self.running = False
            self.failed.emit(FAILED + ("\n\n" + details(self.results) if self.results else ""))
            return
        self.running = False
        if any(result.ok is False for result in self.results):
            self.failed.emit(details(self.results))
        else:
            self.finished.emit(True, DONE)
