"""Shut this PC down after Connect stopped an idle world ("Then shut down this PC").

Preference: ``Preferences.auto_shutdown_pc`` (bool, off by default), shown next to
"Stop the server when nobody has played for N min" and only meaningful when that is on.

The engine decides (HostingJobs): when a Save and stop that the idle auto-stop asked for finishes
cleanly, HostingJobs calls ``schedule_shutdown(60)`` itself and emits ``shutdown_pending(60)``.
``schedule_shutdown`` refuses (False) unless ``after_auto_stop`` agrees, whoever calls it;
``cancel_shutdown()`` ends the countdown and emits ``shutdown_cancelled()``.

Connect counts the 60 seconds itself. At the end ``after_auto_stop`` is asked once more, and only then
``PowerOff.ask()`` runs ``shutdown /s /t 0``. Windows must never count: a ``/t`` above 0 implies ``/f``,
and that closes every program without asking (0.5.3 and before did it so). This way a program with
unsaved work asks first, and the PC stays on meanwhile. Nothing shuts down when Connect is closed or
crashes during the countdown, and nothing about it is stored.

``PowerOff`` keeps ``state``: "idle" | "pending" (counting down) | "cancelled" | "asked" (Windows
took it) | "failed". Its ``changed`` callback fires on every state change.
"""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

DELAY = 60  # seconds of visible, cancelable warning
BUSY_STATES = ("waiting", "running", "verifying")  # "offered" alone waits for nobody in particular


@dataclass(frozen=True)
class Decision:
    go: bool
    reason: str  # why not, as a short sentence; "" when go


def after_auto_stop(enabled, *, stop_verified, evidence=None, visiting=False, ark_open=False,
                    full_screen=False, working=False):
    """Whether to shut down after an idle auto-stop. Never while anything else still needs this PC."""
    if not enabled:
        return Decision(False, "Shutting down after an automatic stop is off.")
    if not stop_verified:
        return Decision(False, "The world wasn’t saved and stopped, so this PC stays on.")
    if ark_open:
        return Decision(False, "This PC stays on because ARK is open.")
    if full_screen:   # nobody could see the countdown
        return Decision(False, "This PC stays on because something was running full screen.")
    if working:
        return Decision(False, "Something is still downloading or being saved, so this PC stays on.")
    if visiting:
        return Decision(False, "You’re playing on a friend’s world, so this PC stays on.")
    if evidence is not None:
        if getattr(evidence, "process_running", False):
            return Decision(False, "A world is still running, so this PC stays on.")
        if any(getattr(item, "state", "") not in ("done", "delivered", "failed", "superseded")
               for item in getattr(evidence, "handovers", None) or ()):
            return Decision(False, "A world is changing host, so this PC stays on.")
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
    """The state of the countdown, and the one call that shuts Windows down. ``runner(arguments) -> exit code``."""

    def __init__(self, runner=_system_shutdown, changed=lambda state: None):
        self.runner, self.changed = runner, changed
        self.state = "idle"

    def _set(self, state):
        self.state = state
        self.changed(state)

    def start(self):
        self._set("pending")

    def cancel(self):
        if self.state == "pending":
            self._set("cancelled")

    def ask(self):
        """Shut down now, with nothing forced. True when Windows took it (a program may still keep the PC on)."""
        try:
            ok = self.runner(["/s", "/t", "0"]) == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        self._set("asked" if ok else "failed")
        return ok
