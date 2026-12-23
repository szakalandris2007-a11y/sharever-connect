"""Sharever Connect test suite; `python -m unittest` from the repository root runs it."""

import os

# The Games and News feed never goes to the network from tests.
os.environ.setdefault("SHAREVER_FEED_FETCH", "0")

# Tests run inside python.exe: a real tray notification would reach Windows as "Python" (and the
# test fixtures' worlds, like "Island Crew", would show up on the developer's desktop). Record them
# instead; a test that checks one replaces showMessage on its own window.
SYSTEM_NOTIFICATIONS = []

try:
    from PySide6.QtWidgets import QSystemTrayIcon
except ImportError:  # pragma: no cover - the suite needs PySide6 anyway
    QSystemTrayIcon = None
else:
    def _recorded(self, title, body="", *args, **kwargs):
        SYSTEM_NOTIFICATIONS.append((title, body))

    QSystemTrayIcon.showMessage = _recorded

# Start on this PC asks first when free memory is low (a modal dialog). The test PC's own memory never
# decides a test: the check reads only memory a test hands it.
from sharever_connect import ark_hosting as _ark_hosting  # noqa: E402

_memory_precheck = _ark_hosting.memory_precheck
_ark_hosting.memory_precheck = lambda memory=None: _memory_precheck(memory) if memory is not None else None

# Tests never read this PC's real ARK install for the map check: no client found means "Can't check".
from sharever_connect import map_access as _map_access  # noqa: E402

_map_access.find_client = lambda: (None, None)

# New world lists the profiles saved on this PC (build26). Tests never read the real ones under %LOCALAPPDATA%:
# without a state folder of the test's own (ctx.paths.state, or a test's own ``library``) there is no library.
from sharever_connect.views import create_world as _create_world  # noqa: E402

_real_library = _create_world.CreateWorldView.library
_create_world.CreateWorldView.library = lambda self: (
    _real_library(self) if getattr(getattr(self.ctx, "paths", None), "state", None) is not None else None)

# Motion: the tests decide it, not the PC they run on. Windows' "Show animations" setting is off on GitHub's
# runners (and on some PCs), which made every animation finish at once there and the motion tests fail. A test
# that checks reduced motion says so itself (the app's reduceMotion property, or by patching this function).
import sharever_connect.platform as _platform  # noqa: E402

_platform.system_reduces_motion = lambda: False

# No test reaches the internet: a connection or name lookup for anything but this PC fails as if offline (the
# app handles that), so a forgotten fake can't slow a frame test with real TLS work or depend on Steam being up.
import ipaddress as _ipaddress  # noqa: E402
import socket as _socket  # noqa: E402

_LOCAL_NAMES = {"localhost", "localhost.localdomain", ""}


def _local_host(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host is None or str(host).lower() in _LOCAL_NAMES:
        return True
    try:
        return _ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def _guard(address):
    host = address[0] if isinstance(address, tuple) and address else None
    if isinstance(address, tuple) and not _local_host(host):
        raise OSError(f"tests don't reach the network ({host})")


_real_connect, _real_connect_ex = _socket.socket.connect, _socket.socket.connect_ex
_real_getaddrinfo = _socket.getaddrinfo


def _connect(self, address):
    _guard(address)
    return _real_connect(self, address)


def _connect_ex(self, address):
    _guard(address)
    return _real_connect_ex(self, address)


def _getaddrinfo(host, *args, **kwargs):
    if not _local_host(host):
        raise _socket.gaierror(f"tests don't reach the network ({host})")
    return _real_getaddrinfo(host, *args, **kwargs)


_socket.socket.connect, _socket.socket.connect_ex = _connect, _connect_ex
_socket.getaddrinfo = _getaddrinfo
