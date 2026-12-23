"""Save the running world when Windows shuts down, restarts or signs out.

Without this, Windows ending the session killed ARK and up to 10 minutes of play were lost. Now:

* At startup Connect asks Windows to be told before other apps (SetProcessShutdownParameters), so ARK
  still runs while Connect saves it.
* WM_QUERYENDSESSION with a world running or starting here: a block reason ("Saving your ARK world…")
  that Windows shows on its own "apps are still closing" screen. The end of the session is always allowed.
* WM_ENDSESSION (the session really ends): the one Save and stop every other stop uses
  (HostingJobs.save(stop=True) -> ArkHosting._exit, which keeps the "pre-stop" copy), then the final-save
  wait the idle shutdown uses (final_save_gate), so crew PCs get that save. Both within SHUTDOWN_SAVE_CAP
  seconds in a nested event loop; then the block reason goes and Windows continues by itself.
  Connect never cancels the shutdown: a failed or slow save is logged and Windows goes on.

Every Windows call goes through ``WinApi`` so tests can fake it. Off Windows nothing here does anything.
"""

import logging
import sys
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QEventLoop, QObject, Qt, QTimer, Slot

log = logging.getLogger("sharever_connect.session_end")

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_CLOSEAPP = 0x00000001
ENDSESSION_LOGOFF = 0x80000000

SHUTDOWN_SAVE_CAP = 60            # seconds: Save and stop plus the final save, then Windows goes on anyway
SAVE_REASON = "Saving your ARK world…"
# 0x3FF is the highest level an application may ask for (0x400-0x4FF is reserved for Windows): Connect is
# asked first and ends first, so ARK (default level 0x280) still runs while Connect saves it.
SHUTDOWN_LEVEL = 0x3FF
# No SHUTDOWN_NORETRY (0x1): with it Windows ends a process that takes too long without asking anyone, and the
# save would be cut off. Without it Windows shows its "apps are still closing" screen with SAVE_REASON, the
# player can wait for the save or choose "Shut down anyway" themselves.
SHUTDOWN_FLAGS = 0


def windows():
    return sys.platform == "win32"


class WinApi:
    """The three Windows calls, loaded on first use with exact argument and result types."""

    def __init__(self):
        self._user32 = self._kernel32 = None

    def _load(self):
        if self._user32 is None:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.ShutdownBlockReasonCreate.argtypes = (wintypes.HWND, wintypes.LPCWSTR)
            user32.ShutdownBlockReasonCreate.restype = wintypes.BOOL
            user32.ShutdownBlockReasonDestroy.argtypes = (wintypes.HWND,)
            user32.ShutdownBlockReasonDestroy.restype = wintypes.BOOL
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.SetProcessShutdownParameters.argtypes = (wintypes.DWORD, wintypes.DWORD)
            kernel32.SetProcessShutdownParameters.restype = wintypes.BOOL
            self._user32, self._kernel32 = user32, kernel32
        return self._user32, self._kernel32

    def block(self, hwnd, reason):
        return bool(self._load()[0].ShutdownBlockReasonCreate(hwnd, reason))

    def unblock(self, hwnd):
        return bool(self._load()[0].ShutdownBlockReasonDestroy(hwnd))

    def shutdown_order(self, level, flags):
        return bool(self._load()[1].SetProcessShutdownParameters(level, flags))


def ask_first(api=None):
    """Once at startup: Windows asks Connect before other apps (and before ARK) when the session ends."""
    if not windows():
        return False
    try:
        ok = (api or WinApi()).shutdown_order(SHUTDOWN_LEVEL, SHUTDOWN_FLAGS)
    except Exception:   # noqa: BLE001 - never stop Connect from starting over this
        ok = False
    if not ok:
        log.info("session end: shutdown order not accepted by Windows")
    return ok


class _Relay(QObject):
    """Receives HostingJobs.completed on the UI thread (the signal is emitted on the worker thread)."""

    def __init__(self, receiver):
        super().__init__()
        self.receiver = receiver

    @Slot(object, str, bool)
    def completed(self, worlds, error, action):
        self.receiver(error, action)


class SessionEndSaver(QAbstractNativeEventFilter):
    """The native event filter. ``hosting``: HostingJobs (or a fake with the same names); ``hwnd``: returns
    the main window's HWND; ``api``: WinApi or a fake."""

    def __init__(self, hosting, hwnd, api=None, cap=None):
        super().__init__()
        self.hosting = hosting
        self.hwnd = hwnd
        self.api = api or WinApi()
        self.cap = cap
        self.blocked = None      # the HWND the block reason was set on, while it is
        self.saving = False      # inside the WM_ENDSESSION wait
        self.ended = False       # the session end was handled: later copies of the message change nothing
        self.outcome = None
        self.relay = _Relay(self._completed)
        self._loop = None
        self._stage = None
        self._world = None

    # Messages ------------------------------------------------------------------------------------------
    def nativeEventFilter(self, event_type, message):
        if not windows():
            return False, 0
        kind = event_type.data() if hasattr(event_type, "data") else event_type
        if kind not in (b"windows_generic_MSG", "windows_generic_MSG"):
            return False, 0
        from ctypes import wintypes

        msg = wintypes.MSG.from_address(int(message))
        if msg.message == WM_QUERYENDSESSION:
            self.query(msg.lParam)
        elif msg.message == WM_ENDSESSION:
            self.end(bool(msg.wParam), msg.lParam)
        # Never handled here: Qt answers TRUE (end allowed) and, after WM_ENDSESSION, emits aboutToQuit.
        return False, 0

    def running(self):
        hosting = self.hosting
        evidence = getattr(hosting, "evidence", None)
        return bool(getattr(hosting, "busy", False) or getattr(evidence, "process_running", None) is True)

    def query(self, lparam=0):
        """WM_QUERYENDSESSION: the reason on Windows' screen while a world runs or starts here. Tiny, no wait."""
        if not windows() or self.ended or self.saving or self.blocked is not None or not self.running():
            return
        log.info("session end: requested (%s)", _kind(lparam))
        try:
            hwnd = int(self.hwnd() or 0)
            if hwnd and self.api.block(hwnd, SAVE_REASON):
                self.blocked = hwnd
            else:
                log.info("session end: block reason not accepted by Windows")
        except Exception:   # noqa: BLE001 - the save still runs at WM_ENDSESSION
            log.info("session end: block reason not accepted by Windows")

    def end(self, ending, lparam=0):
        """WM_ENDSESSION. TRUE: Save and stop, at most the cap, then Windows goes on. FALSE: cancelled."""
        if not windows() or self.saving or self.ended:
            return
        if not ending:
            if self.blocked is not None:
                log.info("session end: cancelled by Windows, nothing saved")
            self._unblock()
            return
        self.ended = True
        if not self.running():
            self._unblock()
            return
        if self.blocked is None:
            log.info("session end: requested (%s)", _kind(lparam))
        started = time.monotonic()
        self.saving = True
        try:
            self.outcome = self._save_and_stop()
        except Exception:   # noqa: BLE001 - never hold Windows up over an error here
            log.exception("session end: save failed")
            self.outcome = "failed"
        finally:
            self.saving = False
            self._unblock()
        log.info("session end: %s after %.1f s", self.outcome, time.monotonic() - started)

    def _unblock(self):
        hwnd, self.blocked = self.blocked, None
        if hwnd is not None:
            try:
                self.api.unblock(hwnd)
            except Exception:   # noqa: BLE001
                pass

    # The capped wait -----------------------------------------------------------------------------------
    def _save_and_stop(self):
        hosting = self.hosting
        cap = SHUTDOWN_SAVE_CAP if self.cap is None else self.cap
        self._world = getattr(getattr(hosting, "evidence", None), "world", None)
        self.outcome = None
        loop = self._loop = QEventLoop()
        hosting.completed.connect(self.relay.completed, Qt.ConnectionType.QueuedConnection)
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._finish("timed out"))
        timer.start(int(cap * 1000))
        try:
            if getattr(hosting, "busy", False):
                self._stage = "busy"        # a start or a stop is under way: the save follows once it ends
            else:
                self._submit()
            if self.outcome is None:
                loop.exec()
        finally:
            timer.stop()
            try:
                hosting.completed.disconnect(self.relay.completed)
            except (RuntimeError, TypeError):
                pass
            self._loop = None
            self._stage = None
        return self.outcome or "timed out"

    def _submit(self):
        hosting = self.hosting
        if getattr(getattr(hosting, "engine", None), "run", True) is None:
            self._finish("saved")          # nothing runs any more (a stop that just ended)
            return
        self._stage = "saving"
        if not hosting.save(stop=True):
            self._finish("failed")
            return
        # Not an idle auto-stop: "Then shut down this PC" must not start a countdown of its own now.
        if hasattr(hosting, "idle_stop"):
            hosting.idle_stop = None

    def _completed(self, error, action):
        if self._loop is None or not action:
            return
        if self._stage == "busy":
            self._submit()
        elif self._stage == "saving":
            if error:
                self._finish("failed")
            else:
                self._final_save()

    def _final_save(self):
        """The stopped world's final save to sharever.app (finalSave), as after the idle shutdown."""
        self._stage = "final"
        gate = getattr(self.hosting, "final_save_gate", None)
        if not callable(gate) or self._world is None:
            self._finish("saved")
            return

        def done(ok=False):
            if self._stage == "final":
                self._finish("saved" if ok else "saved, final save not sent")

        try:
            waiting = bool(gate(self._world, done))
        except Exception:   # noqa: BLE001
            waiting = False
        if not waiting:
            self._finish("saved")

    def _finish(self, outcome):
        if self.outcome is None and self._loop is not None:
            self.outcome = outcome
            self._stage = None
            self._loop.quit()


def _kind(lparam):
    if lparam & ENDSESSION_CLOSEAPP:
        return "close app"
    if lparam & ENDSESSION_LOGOFF:
        return "sign out"
    return "shutdown or restart"


def install(app, window, hosting, api=None):
    """Connect's startup: ask first at shutdown, and save the running world when the session ends.
    Returns the filter (keep a reference) or None off Windows or without hosting."""
    if not windows() or hosting is None:
        return None
    api = api or WinApi()
    ask_first(api)
    saver = SessionEndSaver(hosting, lambda: int(window.winId()), api)
    app.installNativeEventFilter(saver)
    return saver
