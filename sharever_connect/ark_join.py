"""Preflight and evidence for joining a hosted ARK: Survival Evolved world from this PC."""

import os
from dataclasses import dataclass
from enum import Enum

import psutil

from .game_discovery import ASE_CLIENT
from .ark_worlds import session_name
from .server_preparation import BRANCH

STEAM_LAUNCH = f"steam://rungameid/{ASE_CLIENT}"
# How long Connect watches for the player to appear after Join (Steam start + choosing the world).
JOIN_WAIT = 300
STEAM_WAIT = 300   # this much longer when Steam itself has to start first
# Sharever Network's mirror adds this to a friend's world name in ARK's LAN list.
MIRROR_TAG = " [Sharever]"


class ClientState(Enum):
    CLOSED = "closed"
    STARTING = "starting"
    OPEN = "open"


class JoinStage(Enum):
    CHECKING = ("checking", "Checking the world and your ARK install…")
    WORLD_CHANGED = ("world_changed", "The world stopped or changed. Wait until it’s ready, then try again.")
    SERVER_NOT_READY = ("server_not_ready", "The world isn’t ready yet. Try again in a moment.")
    QUERY_UNVERIFIED = ("query_unverified", "The world isn’t answering yet. Try again in a moment.")
    SOCKETS_UNVERIFIED = ("sockets_unverified", "Couldn’t check the world’s connection. Try again in a moment.")
    CONTENT_UNVERIFIED = ("content_unverified", "Couldn’t check which mods the world runs. Try again in a moment.")
    NOT_AUTHORIZED = ("not_authorized", "Sign in to Sharever again to join this world.")
    FIREWALL_UNVERIFIED = ("firewall_unverified", "Windows couldn’t confirm this world’s firewall rules. Try again.")
    CLIENT_NOT_FOUND = ("client_not_found", "Install ARK: Survival Evolved in Steam, then choose Scan again.")
    CLIENT_AWAY = ("client_away", "ARK is on a drive that isn’t connected. Plug it in, and Connect goes on by itself.")
    CLIENT_INCOMPATIBLE = ("client_incompatible", "Your ARK is a beta version. In Steam, open ARK’s Properties → "
                                                  "Betas and choose None. Once ARK has updated, try again.")
    STEAM_UNAVAILABLE = ("steam_unavailable", "Couldn’t open Steam. Open it yourself and try again.")
    # Steam was asked to open ARK (or it is already open); the player picks the world in ARK.
    IN_GAME = ("in_game", "In ARK, choose Join ARK and pick {session} from the LAN list. The first join can take a "
                          "few minutes.")
    # The same, but Steam itself wasn't open: on a slower PC its own start takes minutes, and nothing shows meanwhile.
    STEAM_STARTING = ("steam_starting", "Steam wasn’t open, so it starts first and then opens ARK. If Steam asks you to "
                                        "sign in, do that. Then choose Join ARK and pick {session} from the LAN list.")
    # ARK is open but the player isn't in after JOIN_WAIT: nothing is wrong, and Connect keeps looking.
    STILL_LOADING = ("still_loading", "Waiting for you to join. With many mods, ARK can load for 10 minutes or "
                                      "more. In its menu, pick {session} from the LAN list.")
    GAME_CLOSED = ("game_closed", "ARK closed before you joined. Press Join again. If it closes again, restart this "
                                  "PC and let Steam check ARK’s files.")
    ARK_NOT_OPEN = ("ark_not_open", "ARK didn’t open. Open it from Steam, then press Join again.")
    # ARK was already open when Join was pressed (0.5.2): first the friend's world has to be reachable from this PC,
    # then ARK's next Refresh lists it. Its session filter can't be preset: ARK writes its settings when it closes.
    OPEN_CONNECTING = ("open_connecting", "Connecting this PC to the world. ARK can stay open.")
    IN_OPEN_ARK = ("in_open_ark", "In ARK’s main menu, choose Join ARK. Set Session Filter to LAN, press Refresh "
                                  "and pick {session}.")
    NO_LAN_PORT = ("no_lan_port", "Close ARK, then press Join. It can’t show this world while it’s open.")
    JOIN_UNCONFIRMED = ("join_unconfirmed", "Connect couldn’t confirm that you joined. If ARK shows a connection "
                                            "message, close it and press Join again.")
    JOINED = ("joined", "You’re in!")
    CANCELLED = ("cancelled", "Stopped checking this join.")
    # A friend's world, reached through Sharever Network.
    NETWORK_UNAVAILABLE = ("network_unavailable", "Couldn’t reach your friend’s PC. A router or firewall may be in "
                                                  "the way. Try again.")
    CONNECTED = ("connected", "You’re in!")

    @property
    def message(self):
        return self.value[1].replace("{session}", "the world")

    def text(self, target=None):
        """The message with the world's server name filled in when known."""
        if target is not None and "{session}" in self.value[1]:
            return self.value[1].replace("{session}", f"“{target.listed_name}”")
        return self.message


@dataclass(frozen=True)
class JoinTarget:
    world: str
    session: str
    map_id: str
    game_port: int
    query_port: int
    note: str = ""  # non-blocking build difference, shown with the connection details
    # A friend's world on another PC, mirrored here by Sharever Network. ``world`` is then the
    # Sharever world id, and the ports are the host's.
    remote: bool = False
    running_name: str = ""   # a friend's world renamed while it runs: the name it was started under, when known

    def __post_init__(self):
        ports = (self.game_port, self.query_port)
        if (not self.world or not self.session or not self.map_id
                or not all(type(port) is int and 1024 <= port <= 65535 for port in ports)
                or self.game_port >= 65535 or self.query_port in (self.game_port, self.game_port + 1)):
            raise ValueError("Invalid join target")

    @property
    def listed_name(self):
        """The name ARK shows in its LAN list: the mirror of a friend's world is tagged " [Sharever]"."""
        if not self.remote:
            return self.session   # what this PC's server was started with
        return f"{session_name(self.running_name or self.session, self.world.replace('-', ''))}{MIRROR_TAG}"

    @property
    def remote_ports(self):
        return (self.game_port, self.game_port + 1, self.query_port)

    @property
    def details(self):
        details = (f"{self.listed_name} · {self.map_id}\n"
                   f"Game {self.game_port} UDP · Steam query {self.query_port} UDP")
        if self.remote:
            details += "\nThrough Sharever Network"
        return f"{details}\n{self.note}" if self.note else details


def check_client(inventory):
    clients = tuple(item for item in inventory.installations if item.kind == "client" and item.app_id == ASE_CLIENT)
    if not clients:
        return JoinStage.CLIENT_AWAY if getattr(inventory, "away", ()) else JoinStage.CLIENT_NOT_FOUND
    # A different public build is only a warning (ark_worlds.build_note); another branch cannot join.
    if not any(item.branch == BRANCH for item in clients):
        return JoinStage.CLIENT_INCOMPATIBLE
    return None


def ark_client_state():
    names = {(process.info.get("name") or "").casefold()
             for process in psutil.process_iter(["name"], ad_value=None)}
    if "shootergame.exe" in names:
        return ClientState.OPEN
    if "shootergame_be.exe" in names:
        return ClientState.STARTING
    return ClientState.CLOSED


def steam_running():
    """Whether the Steam client runs on this PC; True when Windows doesn't say (then nothing is said about it)."""
    try:
        return any((process.info.get("name") or "").casefold() == "steam.exe"
                   for process in psutil.process_iter(["name"], ad_value=None))
    except (OSError, psutil.Error):
        return True


def show_ark():
    """Bring the open ARK game to the front. Only its window: ARK is never closed, started or typed into."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    ids = {process.pid for process in psutil.process_iter(["name"], ad_value=None)
           if (process.info.get("name") or "").casefold() == "shootergame.exe"}
    if not ids:
        return False
    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def inspect(window, _):
        window, owner = wintypes.HWND(window), wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value in ids and user32.IsWindowVisible(window):
            found.append(window)
        return not found

    user32.EnumWindows(inspect, 0)
    if not found:
        return False
    if user32.IsIconic(found[0]):
        user32.ShowWindowAsync(found[0], 9)   # SW_RESTORE
    return bool(user32.SetForegroundWindow(found[0]))


def active_steam_account():
    """Optional Steam identity for comparing, never displayed or persisted."""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            account, kind = winreg.QueryValueEx(key, "ActiveUser")
    except OSError:
        return None
    if kind == winreg.REG_DWORD and type(account) is int and 0 < account < 2**32:
        return 0x0110000100000000 + account
    return None
