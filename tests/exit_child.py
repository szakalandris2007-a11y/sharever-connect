"""The real app (``sharever_connect.__main__.main``) in a process of its own, for test_exit_abort: a temporary
profile, no network, no registry, no Sharever Network engine, no games found, the lid left alone.

    python -m tests.exit_child <profile folder> <trouble> <quit>

trouble: none, drawing (one of Connect's own pictures fails, twice), other (a function that opens a painter
without ``ends_painters`` fails, twice) or once (the same, once).
quit: tray (what "Quit Sharever Connect" ends in), session (Windows' own end-of-session messages, sent to this
process's window; the Windows platform then runs on a desktop of its own, which nobody sees) or quit (plain).
"""

import ctypes
import os
import socket
import sys
from pathlib import Path

HOME = Path(sys.argv[1])
TROUBLE, QUIT = sys.argv[2:4]
NO_DESKTOP = 77


def own_desktop():
    """Every window of this process opens on a new desktop that is never shown."""
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.SetThreadDesktop.argtypes = (wintypes.HANDLE,)
    desktop = user32.CreateDesktopW(f"sharever-exit-test-{os.getpid()}", None, None, 0, 0x10000000, None)
    if not desktop or not user32.SetThreadDesktop(desktop):
        os._exit(NO_DESKTOP)


def refuse(*_args, **_kwargs):
    raise OSError("no network in this test")


for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE"):
    folder = HOME / name
    folder.mkdir(parents=True, exist_ok=True)
    os.environ[name] = str(folder)
if QUIT == "session":
    os.environ["QT_QPA_PLATFORM"] = "windows"
    own_desktop()
else:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
socket.create_connection = socket.getaddrinfo = socket.socket.connect = refuse

from PySide6.QtCore import QTimer   # noqa: E402
from PySide6.QtGui import QImage, QPainter   # noqa: E402
from PySide6.QtNetwork import QNetworkProxy   # noqa: E402
from PySide6.QtWidgets import QApplication   # noqa: E402

from sharever_connect import __main__ as connect   # noqa: E402
from sharever_connect import app_identity, components, game_discovery, keep_awake, preparation_panel   # noqa: E402
from sharever_connect.window import MainWindow   # noqa: E402

QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.HttpProxy, "127.0.0.1", 9))
app_identity.register = lambda *_args, **_kwargs: True
app_identity.set_process_identity = lambda *_args, **_kwargs: True
keep_awake.LidControl.present = lambda self: False
keep_awake.LidControl.read = lambda self: None
keep_awake.LidControl.write = lambda self, *_args: False
game_discovery.discover = preparation_panel.discover = lambda **_kwargs: game_discovery.Discovery((), (), ())
connect.network_factory = lambda *_args, **_kwargs: None
connect.crew_source = lambda *_args, **_kwargs: None
connect.network_firewall = lambda: None
MainWindow.check_signin = lambda self: None


def window():
    return next(widget for widget in QApplication.topLevelWidgets() if isinstance(widget, MainWindow))


def drawing():
    """A picture of Connect's own that fails half way, as SwapSlide's did in build26."""
    def draw(self, _painter):
        raise ValueError("a broken drawing")

    components.MapArt.draw = draw
    art = components.MapArt("TheIsland", parent=window().centralWidget())
    art.setGeometry(10, 10, 60, 40)
    art.show()


def other():
    ground = QImage(200, 100, QImage.Format.Format_RGB32)
    painter = QPainter(ground)
    painter.fillRect(0, 0, 10, 10, 0)
    raise ValueError("a broken drawing")


def leave():
    print("leaving", flush=True)
    if QUIT == "tray":
        window().finish_exit()
    elif QUIT == "session":
        from ctypes import wintypes
        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        hwnd = int(window().winId())
        send(hwnd, 0x0011, 0, 1)   # WM_QUERYENDSESSION and WM_ENDSESSION, ENDSESSION_CLOSEAPP: an installer
        send(hwnd, 0x0016, 1, 1)
    else:
        QApplication.quit()


def begin():
    trouble = {"none": None, "drawing": drawing, "other": other, "once": other}[TROUBLE]
    if trouble is not None:
        QTimer.singleShot(0, trouble)
        if TROUBLE != "once":
            QTimer.singleShot(300, trouble)
    QTimer.singleShot(700, leave)


run = QApplication.exec


def execute(*_args):
    QTimer.singleShot(1500, begin)
    code = run()
    print("loop ended", code, flush=True)
    return code


QApplication.exec = execute
code = connect.main()
print("main returned", code, flush=True)
raise SystemExit(code)
