"""Windows ARK process ownership and socket ownership checks."""

import ctypes
import os
import socket
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import psutil

_STEAM_LAN_QUERY_PORTS = range(27015, 27021)
# ARK's default game port. Friends' LAN lists and port forwards expect it.
PREFERRED_GAME_PORT = 7777
# The RCON control listener may only be bound to these addresses; the
# firewall's control rule blocks it from every other machine.
_CONTROL_ADDRESSES = {"127.0.0.1", "0.0.0.0", "::1", "::"}


def _named_servers():
    for process in psutil.process_iter(("name",), ad_value=None):
        if (process.info["name"] or "").casefold() == "shootergameserver.exe":
            yield process


def _same_path(actual, expected):
    return bool(actual and Path(actual).resolve() == expected)


def uses_executable(executable):
    expected = executable.resolve()
    for process in _named_servers():
        try:
            if _same_path(process.exe(), expected):
                return True
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            # Its path cannot be ruled out. Refuse concurrent mutation or launch.
            return True
    return False


def owned_process(executable, arguments, pid=None, created=None):
    expected = executable.resolve()
    candidates = (psutil.Process(pid),) if pid is not None else _named_servers()
    for process in candidates:
        try:
            with process.oneshot():
                if created is not None and process.create_time() != created:
                    continue
                if not _same_path(process.exe(), expected):
                    continue
                command = process.cmdline()
                if not command or command[1:] != arguments or not process.is_running():
                    continue
                return process
        except psutil.NoSuchProcess:
            continue
    return None


def sockets_owned(process, ports, *, require_rcon=False):
    """Only accept listener ownership from Windows, never from a query response.

    The game and query ports may be bound on all interfaces (friends join
    them). The control (RCON) port must be listening, bound only to loopback
    or the wildcard address; Connect's firewall rule blocks it from other machines.
    """
    listeners = process.net_connections(kind="inet")
    udp = {connection.laddr.port for connection in listeners
           if connection.type == socket.SOCK_DGRAM and connection.laddr
           and connection.laddr.ip in ("127.0.0.1", "0.0.0.0")}
    if not require_rcon:
        return {ports.game, ports.query}.issubset(udp)
    rcon = {connection.laddr.ip for connection in listeners
            if connection.type == socket.SOCK_STREAM and connection.laddr
            and connection.status == psutil.CONN_LISTEN and connection.laddr.port == ports.rcon}
    return bool(rcon) and rcon.issubset(_CONTROL_ADDRESSES)


SERVER_PROCESS = "ShooterGameServer.exe"  # the name Task Manager shows for a running ARK server


def server_console(process, slot, show):
    """Show (and bring forward) or hide the console window ARK opened for this world's server.

    Some ARK builds create their own console despite CREATE_NO_WINDOW. Returns True when the
    server has such a window.
    """
    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    @callback
    def inspect(window, _):
        window = wintypes.HWND(window)
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value != process.pid or (not show and not user32.IsWindowVisible(window)):
            return True
        kind = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(window, kind, len(kind))
        if kind.value != "ConsoleWindowClass":
            return True
        title = ctypes.create_unicode_buffer(1024)
        user32.GetWindowTextW(window, title, len(title))
        if f"[AltSaveDir={slot}]" in title.value and SERVER_PROCESS in title.value:
            found.append(window)
            if show:
                user32.ShowWindowAsync(window, 9)  # SW_RESTORE
                user32.SetForegroundWindow(window)
            else:
                user32.ShowWindowAsync(window, 0)  # SW_HIDE
        return True

    user32.EnumWindows(inspect, 0)
    return bool(found)


def hide_server_console(process, slot):
    return server_console(process, slot, False)


def take_ports():
    """Hold conservative wildcard reservations until immediately before Windows launch.

    Prefers ARK's usual ports (game 7777/7778, query 27015-27020) and falls back
    to free ports when another program already uses them.
    """
    from contextlib import ExitStack

    reservations = ExitStack()

    def reserve(kind, port=0):
        sock = reservations.enter_context(socket.socket(socket.AF_INET, kind))
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("0.0.0.0", port))
        return sock.getsockname()[1]

    try:
        for attempt in range(24):
            try:
                game = reserve(socket.SOCK_DGRAM, PREFERRED_GAME_PORT if attempt == 0 else 0)
            except OSError:
                continue
            if game >= 65535:
                continue
            try:
                reserve(socket.SOCK_DGRAM, game + 1)
            except OSError:
                continue
            # Steam's LAN browser discovers the usual query ports without a favorite.
            for candidate in _STEAM_LAN_QUERY_PORTS:
                try:
                    query = reserve(socket.SOCK_DGRAM, candidate)
                except OSError:
                    continue
                break
            else:
                query = reserve(socket.SOCK_DGRAM)
            rcon = reserve(socket.SOCK_STREAM)
            return reservations, game, query, rcon
        raise OSError("No available adjacent local game ports.")
    except BaseException:
        reservations.close()
        raise


@contextmanager
def watch_exit(process):
    """Keep the Windows process handle open across the graceful exit command."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x00101000, False, process.pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = wintypes.HANDLE(handle)
    try:
        if not process.is_running():
            raise psutil.NoSuchProcess(process.pid)

        def wait(seconds):
            result = kernel.WaitForSingleObject(handle, int(seconds * 1000))
            if result == 258:
                raise psutil.TimeoutExpired(seconds, pid=process.pid)
            code = wintypes.DWORD()
            if result or not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                raise ctypes.WinError(ctypes.get_last_error())
            return code.value

        yield wait
    finally:
        kernel.CloseHandle(handle)
