"""Runs sharever-netd for the trial: hands it the friends' codes and tells what it says.

It waits with this PC's code until connect(); it stops when its stdin closes, and puts its network card and firewall
rule away itself."""

import base64
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

PORT = 51899                     # its own, so it runs beside Connect
STOP_MS = 6000


def read_code(text):
    """(name, public key, the code) of a friend's code, or None."""
    text = "".join(text.split())
    if not text.startswith("SHN1.") or len(text) > 8192:
        return None
    raw = text[5:]
    try:
        value = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4), altchars="-_", validate=True))
        name, key = value["n"], value["k"]
        if value["v"] != 1 or len(base64.b64decode(key, validate=True)) != 32 or not isinstance(name, str):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return name.strip()[:64] or "Friend", key, text


class Engine(QObject):
    code = Signal(str)           # this PC's code, ready to give
    status = Signal(dict)        # netd's status, once a second while connected
    door = Signal(int, bool)     # a friend tried this TCP port and got no answer; whether a game listens there
    silent = Signal(str, bool)   # nothing comes from this address; whether someone with an old code knocks
    stopped = Signal(str)        # it ended by itself; its last words

    def __init__(self, program, home, extra=()):
        super().__init__()
        self.program, self.home, self.extra = str(program), Path(home), tuple(extra)
        self.process, self.rest, self.words, self.waiting = None, b"", "", None
        self.ready = self.again = False
        self.log = []

    def start(self):
        if self.process is not None:
            self.again = True    # the last one is still putting its card away
            return
        self.again = self.ready = False
        self.rest, self.words = b"", ""
        process = self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("SHAREVER_NETWORK_HOME", str(self.home))
        process.setProcessEnvironment(env)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(self.read)
        process.finished.connect(self.ended)
        process.errorOccurred.connect(self.failed)
        process.start(self.program, ["up", "--report", "--port", str(PORT), *self.extra])

    def connect_to(self, codes):
        self.waiting = tuple(codes)
        self.hand_over()

    def hand_over(self):
        if self.ready and self.waiting and self.process is not None:
            self.process.write(("\n".join(self.waiting) + "\n\n").encode())
            self.waiting = None
            self.ready = False

    def stop(self, again=False):
        """End it; ``again``: a new one waits with a fresh code right after."""
        self.waiting, self.again, self.ready = None, again, False
        process = self.process
        if process is None:
            if again:
                self.start()
            return
        process.closeWriteChannel()
        QTimer.singleShot(STOP_MS, process, process.kill)

    def close(self):
        """The app ends: wait until the network card is put away."""
        self.stop()
        process, self.process = self.process, None
        if process is not None:
            process.blockSignals(True)
            if not process.waitForFinished(STOP_MS):
                process.kill()
                process.waitForFinished(1000)
            self.keep_log()

    def read(self):
        if self.process is None:
            return
        self.rest += bytes(self.process.readAllStandardOutput())
        *lines, self.rest = self.rest.split(b"\n")
        for line in lines:
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("@@"):
                if line and not line.startswith("SHN1."):   # its words, for a look when something fails; never a code
                    self.log = [*self.log[-299:], line]
                if line.startswith("Error:"):
                    self.words = line[6:].strip()
                continue
            try:
                (what, value), = json.loads(line[2:]).items()
            except ValueError:
                continue
            if what == "code":
                self.ready = True
                self.code.emit(value)
                self.hand_over()
            elif what == "status":
                self.status.emit(value)
            elif what == "door":
                self.door.emit(value["port"], value["listening"])
            elif what == "silent":
                self.silent.emit(value["address"], value["wrongCode"])

    def keep_log(self):
        try:
            (self.home / "log.txt").write_text("\n".join(self.log), "utf-8")
        except OSError:
            pass

    def failed(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.words = "sharever-netd.exe is missing."
            self.ended()

    def ended(self, *_):
        process, self.process = self.process, None
        if process is None:
            return
        process.deleteLater()
        self.keep_log()
        if self.again:
            self.start()
        else:
            self.stopped.emit(self.words)


def folder():
    """Where the trial's own files are: beside the exe."""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent


def home():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Sharever LAN proba"
