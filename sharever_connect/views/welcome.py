"""The early-test welcome at the top of Home, and Help & more → Report a problem.

Closing the welcome hides it until the next app update. Report a problem never sends anything: it copies
the note to the clipboard or saves it with the diagnostics on this PC.
"""

import platform

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from ..components import Dialog, button, card, label, show_if
from ..device_protocol import AGENT_VERSION

DISCORD = "uborka.a"     # where testers reach the maker; "" hides the name and its Copy button
WELCOME = ("Hey, welcome to Sharever! 👋 This is an early test version, built by one person and tested by a few "
           "brave friends. Things might break, dinos might misbehave. If something goes wrong, message me on "
           "Discord ({discord}) or use Help & more → Report a problem. We're building this together. Have fun, "
           "and don't get eaten!")
WELCOME_NO_DISCORD = WELCOME.replace("message me on Discord ({discord}) or use", "use")


def welcome_key(version=AGENT_VERSION):
    """The key Close remembers: one per app version, so the welcome comes back after an update."""
    parts = [int(part) for part in version.split(".")[:3]]
    return f"welcome-{parts[1] % 100:02d}{parts[2] % 100:02d}"


def welcome_text(discord=DISCORD):
    return WELCOME.format(discord=discord) if discord else WELCOME_NO_DISCORD


class WelcomeCard(QWidget):
    """A small, warm card at the top of Home, with Copy for the Discord name and Close."""

    def __init__(self, ctx, discord=DISCORD):
        super().__init__()
        self.ctx, self.discord = ctx, discord
        frame, layout = card(spacing=8, margins=(18, 12, 12, 12))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.text = label(welcome_text(discord), "body", wrap=True)
        font = self.text.font()
        font.setFamilies([*font.families(), "Segoe UI Emoji"])   # the wave, not a box
        self.text.setFont(font)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        line.addWidget(self.text, 1)
        self.copy = button("Copy", self.copy_name, "ghost", "Copy")
        self.copy.setToolTip(f"Copies the Discord name {discord}" if discord else "")
        self.copy.setAccessibleName("Copy the Discord name")
        show_if(self.copy, bool(discord))   # not a window of its own before it sits in the card
        line.addWidget(self.copy, 0, Qt.AlignmentFlag.AlignVCenter)
        self.close = button("Close", self.dismiss, "ghost")
        self.close.setAccessibleName("Close the welcome message")
        line.addWidget(self.close, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(line)
        self.refresh()

    def refresh(self):
        ui = getattr(self.ctx, "ui", None)
        show_if(self, ui is not None and welcome_key() not in tuple(ui.holiday_dismissed))

    def copy_name(self):
        QGuiApplication.clipboard().setText(self.discord)
        self.copy.setText("Copied")
        QTimer.singleShot(1500, self, lambda: self.copy.setText("Copy"))

    def dismiss(self):
        ui = getattr(self.ctx, "ui", None)
        if ui is not None:
            kept = [item for item in tuple(ui.holiday_dismissed) if not item.startswith("welcome-")][-39:]
            ui.set(holiday_dismissed=(*kept, welcome_key()))
        self.setVisible(False)


def report_text(note):
    """What Copy puts on the clipboard: the player's words and the app and Windows versions, nothing else."""
    return (f"{note.strip() or '(no description)'}\n\n— Sharever Connect {AGENT_VERSION} · "
            f"Windows {platform.release()} ({platform.version()})")


class ReportDialog(Dialog):
    """Help & more → Report a problem: a short note to copy, plus Save diagnostics. Nothing is sent."""

    def __init__(self, parent, save_diagnostics=None, discord=DISCORD):
        super().__init__(parent, "Report a problem",
                         "Write what happened and what you expected. Copy puts it on your clipboard to paste "
                         + (f"to {discord} on Discord" if discord else "wherever you report it")
                         + ". Save diagnostics adds Connect's logs as a file you can attach. Nothing is sent "
                           "anywhere by Connect.", confirm="Copy", cancel="Close")
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("For example: I pressed Join on test5 and ARK opened, but the world wasn’t "
                                     "in the list.")
        self.note.setMinimumHeight(120)
        self.body.addWidget(self.note)
        self.saver = save_diagnostics
        if save_diagnostics is not None:
            save = button("Save diagnostics…", lambda checked=False: save_diagnostics(), "secondary", "Download")
            self.actions.insertWidget(1, save)
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.copy)

    def copy(self):
        QGuiApplication.clipboard().setText(report_text(self.note.toPlainText()))
        self.confirm_button.setText("Copied")
        QTimer.singleShot(1500, self, lambda: self.confirm_button.setText("Copy"))
