"""Windows presentation preferences and same-user application activation."""

import ctypes
import hashlib
import os
import time

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class InstanceUnavailable(Exception):
    pass


class InstanceNotResponding(InstanceUnavailable):
    """Another Connect process holds the instance lock but did not answer activation."""


class SingleInstance(QObject):
    activate = Signal()

    def __init__(self, runtime):
        super().__init__()
        self.lock = QLockFile(str(runtime / "connect.lock"))
        self.lock.setStaleLockTime(0)
        address = os.path.normcase(str(runtime.resolve())).encode("utf-8")
        self.name = f"Sharever.Connect.{hashlib.sha256(address).hexdigest()[:32]}"
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._receive)

    def start(self):
        deadline = time.monotonic() + 2
        while True:
            if self.lock.tryLock(0):
                if self.server.listen(self.name):
                    return True
                self.lock.unlock()
                raise InstanceUnavailable
            if self.lock.error() != QLockFile.LockError.LockFailedError:
                raise InstanceUnavailable
            socket = QLocalSocket()
            socket.connectToServer(self.name)
            if socket.waitForConnected(120):
                return False
            if time.monotonic() >= deadline:
                raise InstanceNotResponding
            time.sleep(0.04)

    def _receive(self):
        while self.server.hasPendingConnections():
            peer = self.server.nextPendingConnection()
            peer.abort()
            peer.deleteLater()
        self.activate.emit()

    def close(self):
        self.server.close()
        if self.lock.isLocked():
            self.lock.unlock()


def system_reduces_motion():
    if os.name != "nt":
        return False
    enabled = ctypes.c_int()
    result = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    return bool(result and not enabled.value)


# SHQueryUserNotificationState: a full-screen app (a game, borderless too), Direct3D full screen, or a
# presentation is in front. Windows asks apps not to notify then.
BUSY_STATES = (2, 3, 4)


def full_screen_in_front():
    """Whether a full-screen program (or a presentation) is in front, None when Windows doesn't say."""
    if os.name != "nt":
        return None
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return None
    except (AttributeError, OSError):
        return None
    return state.value in BUSY_STATES


def game_in_front():
    """True while a full-screen game (or a presentation) is in front: no Windows notice pops up over it."""
    return full_screen_in_front() is True


def set_dark_caption(window):
    if os.name != "nt":
        return
    hwnd = ctypes.c_void_p(int(window.winId()))
    setter = ctypes.windll.dwmapi.DwmSetWindowAttribute
    enabled = ctypes.c_int(1)
    if setter(hwnd, 20, ctypes.byref(enabled), ctypes.sizeof(enabled)) != 0:
        setter(hwnd, 19, ctypes.byref(enabled), ctypes.sizeof(enabled))
