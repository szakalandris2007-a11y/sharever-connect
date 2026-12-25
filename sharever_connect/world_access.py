"""Who may join a world and how it plays: its server password, player limit and, for worlds made on
this PC, PvE, gamma and damage numbers. Kept only on its host PC.

The file (world-access.dpapi, next to the hosting record) is encrypted for this Windows user. The
password goes to ARK on the server's command line at start and nowhere else: never logged, never
sent to sharever.app. sharever.app only learns *whether* a web world has one (passwordProtected).

From 0.4.6 a crew world's password is the owner's to set, and it moves with the world to the crew
(secret(): the "serverPassword" of a save package, carried PC to PC over Sharever Network's encrypted
link, kept in this encrypted file on arrival). Each change carries the time it was set, so an older
password never replaces a newer one. Connect 0.4.5 and older ignore it and ask for the password.
"""

import math

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

PASSWORD = re.compile(r"[A-Za-z0-9_.-]{4,32}", re.ASCII)
PASSWORD_RULE = "4 to 32 letters, numbers, dots, dashes or underscores."
MAX_PLAYERS = (1, 70)          # what ARK SE and Game Studio allow
DEFAULT_LOCAL_PLAYERS = 4      # what local worlds always started with
FILE_NAME = "world-access.dpapi"
UNREADABLE = "Connect couldn’t read this PC’s world passwords. Set the password again on the world’s Settings tab."


@dataclass(frozen=True)
class Access:
    password: str = ""
    max_players: int | None = None   # None: the default (4 for local worlds, Game Studio's for web worlds)
    # Local worlds only. None leaves the world's own GameUserSettings.ini as it is (worlds made before 0.3.7).
    pve: bool | None = None          # ServerPVE
    gamma: bool | None = None        # players may use the gamma command (EnablePvPGamma / not DisablePvEGamma)
    damage: bool | None = None       # ShowFloatingDamageText: damage numbers float up from what you hit
    # Moved here from a host where it had a password that didn't come along: it can't start without one.
    needs_password: bool = False
    password_set_at: float = 0.0     # when the owner set the password (0: before 0.4.6, or never)
    # Crash protection (ark_hosting.PROTECTED_SAVE_SECONDS): a save every 5 minutes while people play. On unless
    # the owner turned it off; records and packages from before it read as on. Moves with the world ("play").
    crash_protection: bool = True
    # A sharever.app world's password was added or removed on this PC since it last ran here: sharever.app still says
    # what it was before (world_truth). No setting of its own, so two Access with the same ones stay equal.
    password_unsent: bool = field(default=False, compare=False)

    @property
    def protected(self):
        return bool(self.password)


def valid_password(value):
    return isinstance(value, str) and PASSWORD.fullmatch(value) is not None


def valid_players(value):
    return value is None or (type(value) is int and MAX_PLAYERS[0] <= value <= MAX_PLAYERS[1])


def _switch(value):
    return value is None or type(value) is bool


# How a new world made on this PC plays: together, not against each other, gamma allowed, damage shown.
NEW_LOCAL_WORLD = Access(pve=True, gamma=True, damage=True)


def play_settings(access):
    """The ServerSettings lines Connect writes at start for ``access`` (only those it sets)."""
    values = {}
    if access.pve is not None:
        values["ServerPVE"] = str(access.pve)
    if access.gamma is not None:
        values["EnablePvPGamma"] = str(access.gamma)
        values["DisablePvEGamma"] = str(not access.gamma)
    if access.damage is not None:
        values["ShowFloatingDamageText"] = str(access.damage)
    return values


def file_password(path):
    """The ServerPassword in a GameUserSettings.ini, "" when it has none."""
    from .ark_studio_config import Ini, decode_ini
    try:
        with open(path, "rb") as source:
            values = Ini(decode_ini(source.read(1024 * 1024))[0]).values(("serversettings", "serverpassword"))
    except FileNotFoundError:
        return ""
    return next((value.strip() for value in values if value.strip()), "")


def ini_max_players(ini_text):
    """[/Script/Engine.GameSession] MaxPlayers from a GameUserSettings.ini text, or None."""
    section = ""
    for line in (ini_text or "").splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
        elif section == "/script/engine.gamesession" and line.casefold().startswith("maxplayers="):
            value = line.split("=", 1)[1].strip()
            return int(value) if value.isdigit() and 0 < int(value) <= 1000 else None
    return None


NEEDS_PASSWORD = ("This world had a server password on its last host, and it didn’t come along. Enter it on "
                  "the world’s Settings tab before starting.")


def secret(access):
    """The password as it moves with a crew world (package "serverPassword"), or None when there is none to
    pass on. An empty value with a time is a password the owner removed."""
    if not access.password and not access.password_set_at:
        return None
    return {"value": access.password, "setAt": float(access.password_set_at)}


def valid_secret(value):
    return (isinstance(value, dict) and value.keys() == {"value", "setAt"}
            and (value["value"] == "" or valid_password(value["value"]))
            and type(value["setAt"]) in (int, float) and math.isfinite(value["setAt"]) and value["setAt"] >= 0)


def travelling(access):
    """What moves with the world to another PC (handover package "play"): never the password itself.
    "crashProtection" travels beside "play" in the package (world_handoff), since older Connect versions refuse
    a "play" with keys they don't know."""
    return {"maxPlayers": access.max_players, "pve": access.pve, "gamma": access.gamma, "damage": access.damage,
            "passwordProtected": access.protected or access.needs_password,
            "crashProtection": access.crash_protection is not False}


PLAY_KEYS = frozenset({"maxPlayers", "pve", "gamma", "damage", "passwordProtected"})


def valid_travelling(play):
    return (isinstance(play, dict)
            and play.keys() in (PLAY_KEYS, PLAY_KEYS | {"crashProtection"})
            and valid_players(play["maxPlayers"]) and all(map(_switch, (play["pve"], play["gamma"], play["damage"])))
            and type(play["passwordProtected"]) is bool and type(play.get("crashProtection", True)) is bool)


def arrived(mine, play, carried=None):
    """This PC's Access for a world that arrives with ``play`` (and the password it ``carried``): the
    newer of the carried password and the one this PC had; without one, a protected world waits for it."""
    password, set_at = mine.password, mine.password_set_at
    if valid_secret(carried) and carried["setAt"] >= set_at:
        password, set_at = carried["value"], float(carried["setAt"])
    protected = play["passwordProtected"] if not valid_secret(carried) else bool(password)
    return Access(password, play["maxPlayers"], play["pve"], play["gamma"], play["damage"],
                  needs_password=protected and not password, password_set_at=set_at,
                  crash_protection=play.get("crashProtection") is not False)


def _true(value):
    return value.strip().strip('"').casefold() == "true"


def read_play(ini_text):
    """(pve, gamma, damage) as ARK runs a world with this GameUserSettings.ini text (ARK's defaults
    where a line is missing). None for text that couldn't be read."""
    if ini_text is None:
        return None
    found, section = {}, ""
    for line in ini_text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
        elif section == "serversettings" and "=" in line and not line.startswith((";", "#")):
            key, value = line.split("=", 1)
            found.setdefault(key.strip().casefold(), value)
    pve = _true(found.get("serverpve", "False"))
    gamma = (not _true(found.get("disablepvegamma", "False"))) if pve else _true(found.get("enablepvpgamma", "False"))
    return pve, gamma, _true(found.get("showfloatingdamagetext", "False"))


class WorldAccess:
    def __init__(self, path, protection):
        self.path = Path(path)
        self.protection = protection
        self.lock = Lock()

    def _load(self):
        """{key: Access}. ``self.recovered`` says the file once replaced an unreadable one: then a world with no
        entry may have had a password that was lost, so it asks for one before it starts again."""
        self.recovered = False
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        document = json.loads(self.protection.unprotect(data).decode("utf-8"))
        if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("worlds"), dict):
            raise ValueError("Connect couldn’t read this PC’s world passwords file. Set the password again on "
                             "the world’s Settings tab.")
        self.recovered = document.get("recovered") is True
        worlds = {}
        for key, item in document["worlds"].items():
            if not re.fullmatch(r"[a-f0-9]{32}", key) or not isinstance(item, dict):
                continue
            password, players = item.get("password", ""), item.get("maxPlayers")
            switches = item.get("pve"), item.get("gamma"), item.get("damage")
            waiting = item.get("needsPassword", False)
            set_at = item.get("passwordSetAt", 0.0)
            protection = item.get("crashProtection", True)
            if ((password and not valid_password(password)) or not valid_players(players)
                    or not all(map(_switch, switches)) or type(waiting) is not bool
                    or type(set_at) not in (int, float) or not math.isfinite(set_at) or set_at < 0
                    or type(protection) is not bool):
                continue
            worlds[key] = Access(password or "", players, *switches, needs_password=waiting,
                                 password_set_at=float(set_at), crash_protection=protection,
                                 password_unsent=item.get("passwordUnsent") is True)
        return worlds

    def get(self, key):
        """This world's Access (the defaults when none is set). Raises ValueError when the file can't be
        read: a world with a password must not start without it."""
        with self.lock:
            try:
                worlds = self._load()
                return worlds.get(key, Access(needs_password=True) if self.recovered else Access())
            except Exception as error:  # noqa: BLE001  unreadable, or DPAPI refused
                raise ValueError(UNREADABLE) from error

    def knows(self, password):
        """True when ``password`` is one of this PC's worlds'."""
        with self.lock:
            try:
                return any(item.password == password for item in self._load().values())
            except Exception:  # noqa: BLE001  unreadable: not known
                return False

    def set(self, key, access):
        if not re.fullmatch(r"[a-f0-9]{32}", key or ""):
            raise ValueError("Unknown world.")
        if (access.password and not valid_password(access.password)) or not valid_players(access.max_players):
            raise ValueError(PASSWORD_RULE)
        if (not all(map(_switch, (access.pve, access.gamma, access.damage))) or type(access.needs_password) is not bool
                or type(access.password_set_at) not in (int, float) or not access.password_set_at >= 0
                or type(access.crash_protection) is not bool):
            raise ValueError("Invalid world settings.")
        with self.lock:
            try:
                worlds = self._load()
                recovered = self.recovered
            except Exception:  # noqa: BLE001  unreadable: keep it aside, and every other world asks again
                worlds, recovered = {}, True
                try:
                    self.path.replace(self.path.with_name(self.path.name + ".unreadable"))
                except OSError:
                    pass
            if access == Access() and not access.password_unsent and not recovered:
                worlds.pop(key, None)
            else:
                worlds[key] = access
            document = {"version": 1, "recovered": recovered, "worlds": {
                key: {"password": item.password, "maxPlayers": item.max_players, "pve": item.pve, "gamma": item.gamma,
                      "damage": item.damage, "needsPassword": item.needs_password,
                      "passwordSetAt": item.password_set_at, "crashProtection": item.crash_protection,
                      "passwordUnsent": item.password_unsent}
                for key, item in worlds.items()}}
            data = self.protection.protect(json.dumps(document).encode("utf-8"))
            staged = self.path.with_name(self.path.name + ".tmp")
            staged.write_bytes(data)
            staged.replace(self.path)
