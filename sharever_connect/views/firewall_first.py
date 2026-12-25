"""Windows' permission for a world's firewall rules, asked for while the player is still there.

A start needs the two rules of ark_firewall, and Windows asks once per PC (and again after the server files moved)
before it takes them. The start itself asks only after the mods are ready, minutes after the press of Start: on 25 Dec
nobody was at the PC by then, and the start failed. So at the press of Start Connect looks whether the rules are
there. If not, one small window says that Windows is about to ask and what to press, and Continue brings the prompt.
The start goes on meanwhile and still checks the rules itself (ark_firewall.ensure_rules): nothing starts without them.
"""

import os
from pathlib import Path

from PySide6.QtCore import QTimer

from .. import ark_firewall
from ..ark_hosting import Ports
from ..background import read_later
from ..components import Dialog
from .step_track import Ring

SERVER = Path("server/ShooterGame/Binaries/Win64/ShooterGameServer.exe")
PORTS = Ports(7777, 27015, 32330)   # only named: the rules close every port of the server program
TITLE = "Windows will ask for permission"
TEXT = "Press Continue, then Yes in the Windows window. It keeps strangers out of your world and is needed once."
WAITING = "Press Yes in the Windows window."
MISSED_TITLE = "The world can’t start yet"
MISSED = "Windows didn’t get a Yes. Press Ask again, then Yes in the Windows window."


def server_program(ctx):
    root = getattr(getattr(getattr(ctx, "preparation", None), "jobs", None), "root", None)
    program = Path(root) / SERVER if isinstance(root, (str, os.PathLike)) else None
    return program if program is not None and os.name == "nt" and program.is_file() else None


def ask_first(ctx, window):
    """Start was pressed for a sharever.app world (one kept only here asks within seconds). Never holds it up."""
    if window is None or getattr(ctx, "firewall_dialog", None) is not None:
        return
    program = server_program(ctx)
    if program is not None:
        read_later(window, "world firewall", lambda: ark_firewall._status(program, PORTS),
                   lambda status: answered(ctx, window, program, status))


def answered(ctx, window, program, status):
    if status == 3:
        ctx.toast("Windows Firewall is off", ark_firewall.FIREWALL_OFF, "warning")
    elif status == 2 and getattr(ctx, "firewall_dialog", None) is None and not start_ended(ctx):
        ctx.firewall_dialog = dialog = PermissionDialog(ctx, window, program)
        dialog.finished.connect(lambda _result: setattr(ctx, "firewall_dialog", None))
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()


def start_ended(ctx):
    """True once the start got past the rules, or ended: there is nothing left to ask for."""
    hosting = getattr(ctx, "hosting", None)
    phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
    return phase in ("RUNNING", "READY", "PLAYING") or getattr(hosting, "start_failure", None) is not None


class PermissionDialog(Dialog):
    def __init__(self, ctx, window, program):
        super().__init__(window, TITLE, TEXT, confirm="Continue", cancel="Not now", header_icon="Shield")
        self.ring = Ring("Shield")
        self.show_picture(self.ring)
        self.ctx, self.program = ctx, program
        self.watch = QTimer(self)
        self.watch.timeout.connect(self.look)
        self.watch.start(1000)

    def look(self):
        if self.confirm_button.isEnabled() and start_ended(self.ctx):
            self.reject()

    def accept(self):
        self.confirm_button.setEnabled(False)
        self.ring.say("Shield", "warning")
        self.say(TITLE, WAITING)
        read_later(self, "ask Windows", lambda: ark_firewall.ensure_rules(self.program, PORTS),
                   lambda _done: super(PermissionDialog, self).accept(), self.refused)

    def refused(self, error):
        self.confirm_button.setEnabled(True)
        self.confirm_button.setText("Ask again")
        self.ring.say("Alert", "error")
        self.say(MISSED_TITLE, MISSED if isinstance(error, ark_firewall.PromptMissed) else str(error))

    def say(self, title, words):
        self.heading.setText(title)
        self.detail.setText(words)
        self.laid_out()
