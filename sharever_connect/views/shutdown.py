"""Shut down this PC after an automatic stop: the preference, the engine adapter and the countdown.

Every engine name lives here so the engine can rename it in one place:
  * preference  ``auto_shutdown_pc`` (bool, default False), read with getattr from UiState
  * signals     ``shutdown_pending(seconds)`` and ``shutdown_cancelled()`` on the hosting engine
  * signal      ``shutdown_skipped(why)``: the world stopped by itself, but the PC stays on
  * method      ``cancel_shutdown()`` on the hosting engine
The engine decides when to shut down; the UI only reacts. Without these names nothing happens.
"""

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal

from ..components import Dialog

PREFERENCE = "auto_shutdown_pc"
WARNING_SECONDS = 60
SAVED = "Your world is saved and stopped"


def enabled(ui):
    return bool(getattr(ui, PREFERENCE, False)) if ui is not None else False


def set_enabled(ui, value):
    ui.set(**{PREFERENCE: bool(value)})


class ShutdownAdapter(QObject):
    """Forwards the engine's shutdown countdown to the UI and the UI's cancel to the engine."""

    shutdown_pending = Signal(int)
    shutdown_cancelled = Signal()
    shutdown_skipped = Signal(str)
    shutdown_waiting = Signal(str)   # before the countdown: the final save still goes out

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        for name, target in (("shutdown_pending", self.shutdown_pending.emit),
                             ("shutdown_cancelled", self.shutdown_cancelled.emit),
                             ("shutdown_skipped", self.shutdown_skipped.emit),
                             ("shutdown_waiting", self.shutdown_waiting.emit)):
            signal = getattr(engine, name, None)
            if signal is not None and hasattr(signal, "connect"):
                signal.connect(target)

    def cancel(self):
        method = getattr(self.engine, "cancel_shutdown", None)
        ok = True
        if callable(method):
            try:
                ok = method() is not False
            except Exception:  # noqa: BLE001
                ok = False
        if ok:
            self.shutdown_cancelled.emit()
        return ok


class ShutdownCountdown(Dialog):
    """"Shutting down in 60 s" with one way out. Not modal, so the rest of Connect stays usable."""

    def __init__(self, parent, adapter, seconds=WARNING_SECONDS, waiting=None):
        super().__init__(parent, "", "Connect saved and stopped your world. This PC shuts down when this reaches 0.",
                         confirm="Cancel shutdown", cancel=None)
        self.setModal(False)
        self.adapter = adapter
        self.left = int(seconds)
        self.confirm_button.setProperty("kind", "primary")
        self.confirm_button.setDefault(True)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        adapter.shutdown_cancelled.connect(self.close_quietly)
        if waiting:
            self.wait(waiting)
        else:
            self.redraw()
            self.timer.start()

    def wait(self, text):
        """No countdown yet: one line in its place ("Sending the last save to sharever.app…"), Cancel stays."""
        self.timer.stop()
        self.heading.setText(text)
        self.heading.setAccessibleName(text)

    def redraw(self):
        self.heading.setText(f"Shutting down in {self.left} s")
        self.heading.setAccessibleName(f"Shutting down in {self.left} seconds")

    def restart(self, seconds):
        self.left = int(seconds)
        self.redraw()
        self.timer.start()

    def tick(self):
        self.left = max(0, self.left - 1)
        self.redraw()
        if self.left == 0:
            self.timer.stop()

    def accept(self):
        """Cancel shutdown. The window always goes."""
        self.adapter.cancel()
        if self.isVisible():
            self.close_quietly()

    def reject(self):
        self.accept()  # Esc or the title bar close means "don't shut down"

    def close_quietly(self):
        self.timer.stop()
        super().accept()


class ShutdownUi(QObject):
    """Owns the countdown window for the main window."""

    def __init__(self, window, adapter):
        super().__init__(window)
        self.window = window
        self.adapter = adapter
        self.countdown = None
        self.unsaid = ""   # why the PC stayed on, until the player is back at Connect
        adapter.shutdown_pending.connect(self.pending)
        adapter.shutdown_cancelled.connect(self.cancelled)
        waiting = getattr(adapter, "shutdown_waiting", None)
        if waiting is not None:
            waiting.connect(self.waiting)
        skipped = getattr(adapter, "shutdown_skipped", None)
        if skipped is not None:
            skipped.connect(self.skipped)

    def skipped(self, why):
        """In the bell now, and in the window: at once, or when the player comes back to it."""
        from .common import HOSTING
        from .notify import Note
        notifier = getattr(self.window.ctx, "notifier", None)
        if notifier is not None:
            notifier.emit(Note("shutdown_skipped", SAVED, why, "info", page=HOSTING, lifetime=12_000))
        if not self.window.in_front():
            self.unsaid = why
            self.window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if self.unsaid and event.type() == QEvent.Type.WindowActivate:
            why, self.unsaid = self.unsaid, ""
            watched.removeEventFilter(self)
            self.window.toasts.show(SAVED, why, "info", None, 12_000)
        return False

    def waiting(self, text):
        restore = getattr(self.window, "restore_window", None)
        if callable(restore):
            restore()
        if self.countdown is not None and self.countdown.isVisible():
            self.countdown.wait(text)
            return
        self.countdown = ShutdownCountdown(self.window, self.adapter, waiting=text)
        self.countdown.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.countdown.show()
        self.countdown.raise_()
        self.countdown.activateWindow()

    def pending(self, seconds):
        restore = getattr(self.window, "restore_window", None)
        if callable(restore):
            restore()
        if self.countdown is not None and self.countdown.isVisible():
            self.countdown.restart(seconds)
            return
        self.countdown = ShutdownCountdown(self.window, self.adapter, seconds)
        self.countdown.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.countdown.show()
        self.countdown.raise_()
        self.countdown.activateWindow()

    def cancelled(self):
        if self.countdown is not None:
            self.countdown.timer.stop()
            self.countdown.hide()
