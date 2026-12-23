"""Connect keeps running when one of its own parts fails (after the 0.4.9 build9 Settings crash).

- A Python error nobody caught (in a click, a timer, a signal or a background thread) is written to the log with
  its trace, through event_log's redaction (no names, IDs, IPs or tokens), and a calm note offers "Report a
  problem". The app does not close. The window has no console, so until now such errors vanished unseen.
- Qt's own warnings go to the log, each distinct one at most a few times.
- A hard crash Python cannot catch (a stack overflow, an access violation) still writes the Python stacks of
  every thread to logs/crash.txt, and the next start logs that the last session ended unexpectedly.
- An error in the middle of drawing leaves a painter open on its picture. Python keeps the last error, with
  everything its trace holds, until the next one or until it exits, and Qt aborts the process when such a picture
  goes before its painter. So the guard ends those painters, and lets the error go once it is logged.
"""

import faulthandler
import logging
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QtMsgType, Signal, qInstallMessageHandler

from .painting import end_painters

log = logging.getLogger("sharever_connect.crash")

CRASH_FILE = "crash.txt"
MARK = "--- Connect started"
NOTICE_GAP = 30.0        # seconds between two notes about errors
QT_REPEAT = 3            # the same Qt warning is logged this many times at most
QT_KINDS = 200           # and at most this many different ones in a session
NOTICE_TITLE = "Something went wrong"
NOTICE_BODY = "Connect kept running. If something looks wrong, report it so it can be fixed."


class _Relay(QObject):
    """Carries a note from any thread to the window's thread."""

    failed = Signal(str)


class CrashGuard:
    def __init__(self):
        self.notify = None          # callable(title, body): shows the note (set by the window)
        self.relay = None
        self.crash_file = None
        self.errors = 0
        self.last_notice = 0.0
        self.qt_seen = {}
        self.previous = None
        self.previous_thread = None
        self.previous_qt = None
        self.installed = False

    # Installing ---------------------------------------------------------------------------------------------
    def install(self, logs=None):
        if self.installed:
            return self
        self.installed = True
        self.relay = _Relay()
        self.relay.failed.connect(self._show)
        self.previous = sys.excepthook
        self.previous_thread = threading.excepthook
        sys.excepthook = self.python_error
        threading.excepthook = self.thread_error
        self.previous_qt = qInstallMessageHandler(self.qt_message)
        if logs is not None:
            self._native(Path(logs))
        return self

    def uninstall(self):
        if not self.installed:
            return
        sys.excepthook = self.previous or sys.__excepthook__
        threading.excepthook = self.previous_thread or threading.__excepthook__
        qInstallMessageHandler(self.previous_qt)
        if self.crash_file is not None:
            faulthandler.disable()
            self.crash_file.close()
            self.crash_file = None
        self.installed = False

    def _native(self, folder):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / CRASH_FILE
            ended_badly = path.exists() and _last_session_crashed(path)
            if path.exists() and path.stat().st_size > 512 * 1024:
                path.write_text("", encoding="utf-8")   # keeps the file small; the log has the history
            self.crash_file = open(path, "a", encoding="utf-8")
            self.crash_file.write(f"{MARK} {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            self.crash_file.flush()
            faulthandler.enable(file=self.crash_file, all_threads=True)
            if ended_badly:
                log.warning("The last session ended unexpectedly; its stacks are in logs/%s (code X01)", CRASH_FILE)
        except OSError:
            log.warning("Couldn't open logs/%s for hard crashes (code X02)", CRASH_FILE)

    # Errors ---------------------------------------------------------------------------------------------------
    def python_error(self, kind, error, trace):
        if issubclass(kind, KeyboardInterrupt):
            return (self.previous or sys.__excepthook__)(kind, error, trace)
        self._record(kind, error, trace, "")
        if getattr(sys, "last_value", None) is error:
            sys.last_exc = sys.last_value = sys.last_traceback = None

    def thread_error(self, args):
        if args.exc_type is SystemExit:
            return
        name = getattr(args.thread, "name", "a background thread")
        self._record(args.exc_type, args.exc_value, args.exc_traceback, f" in {name}")

    def _record(self, kind, error, trace, where):
        self.errors += 1
        end_painters(error)
        try:
            log.error("Unexpected error%s: %s: %s (code X00)", where, kind.__name__, error,
                      exc_info=(kind, error, trace))
        except Exception:   # noqa: BLE001 - the guard itself never raises
            pass
        if self.relay is not None:
            try:
                self.relay.failed.emit(kind.__name__)
            except RuntimeError:   # the relay is gone: the app is closing
                pass

    def _show(self, _kind):
        now = time.monotonic()
        if self.notify is None or now - self.last_notice < NOTICE_GAP:
            return
        self.last_notice = now
        try:
            self.notify(NOTICE_TITLE, NOTICE_BODY)
        except Exception:   # noqa: BLE001
            log.warning("Couldn't show the note about an error (code X03)")

    # Qt's own messages ----------------------------------------------------------------------------------------
    def qt_message(self, kind, context, message):
        if kind == QtMsgType.QtDebugMsg or kind == QtMsgType.QtInfoMsg:
            return
        seen = self.qt_seen.get(message)
        if seen is None and len(self.qt_seen) >= QT_KINDS:
            return
        self.qt_seen[message] = (seen or 0) + 1
        if self.qt_seen[message] > QT_REPEAT:
            return
        level = logging.ERROR if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg) else logging.WARNING
        category = getattr(context, "category", "") or "qt"
        log.log(level, "Qt %s: %s (code X04)", category, message[:500])


def _last_session_crashed(path):
    """True when the crash file's last session wrote anything after its start mark (faulthandler's dump)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            handle.seek(max(0, path.stat().st_size - 64 * 1024))
            tail = handle.read()
    except OSError:
        return False
    last = tail.rfind(MARK)
    if last < 0:
        return bool(tail.strip())
    after = tail[last:].split("\n", 1)
    return len(after) > 1 and bool(after[1].strip())


GUARD = CrashGuard()


def install(logs=None):
    return GUARD.install(logs)


def guarded(where, action, fallback=None):
    """Run ``action()``; if it fails, log it (code X05) and return ``fallback()`` (or None) instead."""
    try:
        return action()
    except Exception as error:   # noqa: BLE001 - one part failing never takes the rest down
        end_painters(error)
        log.error("%s couldn't load: %s: %s (code X05)", where, type(error).__name__, error,
                  exc_info=sys.exc_info())
        GUARD.errors += 1
        return fallback() if fallback is not None else None


def format_trace(error):
    return "".join(traceback.format_exception(type(error), error, error.__traceback__))
