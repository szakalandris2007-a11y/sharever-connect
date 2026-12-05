"""Shut this PC down after Connect stopped an idle world ("Then shut down this PC").

Preference: ``Preferences.auto_shutdown_pc`` (bool, off by default), shown next to
"Stop the server when nobody has played for N min" and only meaningful when that is on.

The engine decides (HostingJobs): when a Save and stop that the idle auto-stop asked for finishes
cleanly, HostingJobs calls ``schedule_shutdown(60)`` itself and emits ``shutdown_pending(60)``.
``schedule_shutdown`` refuses (False) unless ``after_auto_stop`` agrees, whoever calls it;
``cancel_shutdown()`` stops Windows' countdown and emits ``shutdown_cancelled()``.

``PowerOff`` keeps ``state``: "idle" | "pending" (Windows is counting down) | "cancelled" | "failed".
Its ``changed`` callback fires on every state change. Windows itself runs the countdown with
``shutdown /s /t 60``; ``cancel()`` runs ``shutdown /a``. Nothing is ever forced (no /f), so an
unsaved document elsewhere still gets Windows' own prompt.
"""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

DELAY = 60  # seconds of visible, cancelable warning
COMMENT = "Sharever Connect saved and stopped your world because nobody was playing. " \
          "This PC shuts down in 60 seconds. Open Connect and choose Cancel to keep it on."
BUSY_STATES = ("waiting", "running", "verifying")  # "offered" alone waits for nobody in particular


@dataclass(frozen=True)
class Decision:
    go: bool
    reason: str  # why not, as a short sentence; "" when go


def after_auto_stop(enabled, *, stop_verified, evidence=None, visiting=False):
    """Whether to shut down after an idle auto-stop. Never while anything else still needs this PC."""
    if not enabled:
        return Decision(False, "Shutting down after an automatic stop is off.")
    if not stop_verified:
        return Decision(False, "The world wasn’t saved and stopped, so this PC stays on.")
    if visiting:
        return Decision(False, "You’re playing on a friend’s world, so this PC stays on.")
    if evidence is not None:
        if getattr(evidence, "process_running", False):
            return Decision(False, "A world is still running, so this PC stays on.")
        if any(getattr(item, "state", "") not in ("done", "delivered", "failed", "superseded")
               for item in getattr(evidence, "handovers", None) or ()):
            return Decision(False, "A host handoff is under way, so this PC stays on.")
        if any(isinstance(item, dict) and item.get("state") in BUSY_STATES
               for item in getattr(evidence, "transfers", None) or ()):
            return Decision(False, "A world copy is still moving, so this PC stays on.")
    return Decision(True, "")


def _system_shutdown(arguments):
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "shutdown.exe"
    result = subprocess.run([str(system), *arguments], capture_output=True, timeout=15,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.returncode


class PowerOff:
    """Starts and cancels Windows' shutdown countdown. ``runner(arguments) -> exit code``."""

    def __init__(self, runner=_system_shutdown, changed=lambda state: None):
        self.runner, self.changed = runner, changed
        self.state = "idle"

    def _set(self, state):
        self.state = state
        self.changed(state)

    def start(self, delay=DELAY):
        if self.state == "pending":
            return True
        try:
            ok = self.runner(["/s", "/t", str(int(delay)), "/c", COMMENT]) == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        self._set("pending" if ok else "failed")
        return ok

    def cancel(self):
        """Stop the countdown. True when Windows confirmed it (or nothing was pending)."""
        if self.state != "pending":
            return True
        try:
            ok = self.runner(["/a"]) == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if ok:
            self._set("cancelled")
        return ok
