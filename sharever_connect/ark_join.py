"""Preflight and evidence for joining a hosted ARK: Survival Evolved world from this PC."""

import os
from dataclasses import dataclass
from enum import Enum

import psutil

from .game_discovery import ASE_CLIENT
from .server_preparation import BRANCH

STEAM_LAUNCH = f"steam://rungameid/{ASE_CLIENT}"
# How long Connect watches for the player to appear after Join (Steam start + choosing the world).
JOIN_WAIT = 300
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
    QUERY_UNVERIFIED = ("query_unverified", "ARK didn’t answer as this world yet. Give it a moment and try again.")
    SOCKETS_UNVERIFIED = ("sockets_unverified", "Couldn’t check the world’s network connection. Try again in a "
                                                "moment, or look it up in Help.")
    CONTENT_UNVERIFIED = ("content_unverified", "Couldn’t check which mods the world is running. Try again in a "
                                                "moment, or look it up in Help.")
    NOT_AUTHORIZED = ("not_authorized", "Link this PC to Sharever again to join this world from Connect.")
    FIREWALL_UNVERIFIED = ("firewall_unverified", "Windows couldn’t confirm the firewall rules for this world. Try again or check Help.")
    CLIENT_NOT_FOUND = ("client_not_found", "Install ARK: Survival Evolved in Steam, then choose Scan again.")
    CLIENT_INCOMPATIBLE = ("client_incompatible", "Your ARK is a beta (test) version. In Steam, open ARK’s "
                                                  "Properties → Betas, choose None, let ARK update, then try again.")
    STEAM_UNAVAILABLE = ("steam_unavailable", "Couldn’t open Steam. Open it yourself and try again.")
    # Steam was asked to open ARK (or it is already open); the player picks the world in ARK.
    IN_GAME = ("in_game", "In ARK, choose Join ARK and pick {session} from the LAN list. "
                          "The first join can take a few minutes while ARK loads. It hasn’t frozen.")
    JOIN_UNCONFIRMED = ("join_unconfirmed", "Couldn’t confirm you joined. Check ARK for a connection message.")
    JOINED = ("joined", "You’re in! The world saw your Steam account join.")
    CANCELLED = ("cancelled", "Stopped checking this join.")
    # A friend's world, reached through Sharever Network.
    NETWORK_UNAVAILABLE = ("network_unavailable", "Couldn’t reach your friend’s PC. Their router or firewall may "
                                                  "be blocking the connection. Try again, or look it up in Help.")
    CONNECTED = ("connected", "You’re in! You’re playing on your friend’s world.")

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

    def __post_init__(self):
        ports = (self.game_port, self.query_port)
        if (not self.world or not self.session or not self.map_id
                or not all(type(port) is int and 1024 <= port <= 65535 for port in ports)
                or self.game_port >= 65535 or self.query_port in (self.game_port, self.game_port + 1)):
            raise ValueError("Invalid join target")

    @property
    def listed_name(self):
        """The name ARK shows in its LAN list: the mirror of a friend's world is tagged " [Sharever]"."""
        return f"{self.session}{MIRROR_TAG}" if self.remote else self.session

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
        return JoinStage.CLIENT_NOT_FOUND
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
