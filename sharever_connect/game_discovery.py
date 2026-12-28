"""Read-only Windows Steam discovery. Paths found here are never executed."""

import ctypes
import json
import os
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from .steam_vdf import read_vdf

ASE_CLIENT = "346110"
ASA_CLIENT = "2399830"
ASE_SERVER = "376030"
ASA_SERVER = "2430930"
MANAGED_MARKER = "sharever-install.json"
MANAGED_MARK = {"version": 1, "appId": ASE_SERVER, "branch": "public"}
_BIN = Path("ShooterGame/Binaries/Win64")
APPS = {
    ASE_CLIENT: ("ARK: Survival Evolved", _BIN / "ShooterGame.exe"),
    ASA_CLIENT: ("ARK: Survival Ascended", _BIN / "ArkAscended.exe"),
    ASE_SERVER: ("ARK SE dedicated server", _BIN / "ShooterGameServer.exe"),
    ASA_SERVER: ("ARK SA dedicated server", _BIN / "ArkAscendedServer.exe"),
}
_SERVER_FOLDERS = (
    "ARK Survival Evolved Dedicated Server", "ARK Dedicated Server",
    "ARK Survival Ascended Dedicated Server", "ARK Server", "ARKServer", "arkserver",
)
_CLIENT_FOLDERS = ("ARK", "ARK Survival Evolved", "ARK Survival Ascended")


@dataclass(frozen=True)
class Installation:
    name: str
    root: Path
    executable: Path
    kind: str
    app_id: str | None = None
    build: str | None = None
    branch: str | None = None


@dataclass(frozen=True)
class Discovery:
    steam_roots: tuple[Path, ...]
    libraries: tuple[Path, ...]
    installations: tuple[Installation, ...]
    # Where ARK: Survival Evolved is said to be, on a drive that isn't connected now: a Steam library that lists it, or
    # a folder chosen with Locate…. Only filled while no ARK was found.
    away: tuple[Path, ...] = ()


def pe_machine(path):
    try:
        with path.open("rb") as source:
            dos = source.read(64)
            if len(dos) != 64 or dos[:2] != b"MZ":
                return None
            offset = struct.unpack_from("<I", dos, 60)[0]
            if not 64 <= offset <= 1024 * 1024:
                return None
            source.seek(offset)
            header = source.read(26)
            if len(header) != 26 or header[:4] != b"PE\0\0":
                return None
            machine, sections = struct.unpack_from("<HH", header, 4)
            optional_magic = struct.unpack_from("<H", header, 24)[0]
            if sections and (machine, optional_magic) in ((0x14C, 0x10B), (0x8664, 0x20B)):
                return machine
    except OSError:
        pass
    return None


def _unique_existing(paths):
    result = {}
    for path in paths:
        try:
            if not path.is_absolute() or str(path).startswith("\\\\"):
                continue
            if os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
                continue
            if not path.is_dir():
                continue
            resolved = path.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        result.setdefault(os.path.normcase(str(resolved)), resolved)
    return tuple(result.values())


def drive_there(path):
    """Whether the drive of ``path`` is connected now. Windows' own list of drives: the drive itself isn't asked, so a
    sleeping one doesn't hold the answer."""
    letter = Path(path).drive[:1].upper()
    if os.name != "nt" or not letter.isalpha():
        return True
    return bool(drives_now() & (1 << (ord(letter) - 65)))


def drives_now():
    """The drives connected now, as one number that changes when one comes or goes (0 where that isn't known). Costs
    nothing and wakes no drive."""
    return ctypes.windll.kernel32.GetLogicalDrives() if os.name == "nt" else 0


def local_drives():
    if os.name != "nt":
        return ()
    kernel = ctypes.windll.kernel32
    flags = kernel.GetLogicalDrives()
    return tuple(Path(f"{letter}:\\") for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                 if flags & (1 << index) and kernel.GetDriveTypeW(f"{letter}:\\") in (2, 3))


def steam_candidates(drives):
    if os.name != "nt":
        return ()
    import winreg

    candidates = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, r"Software\Valve\Steam", 0, winreg.KEY_READ | view) as key:
                    for attr in ("SteamPath", "InstallPath"):
                        try:
                            value, _ = winreg.QueryValueEx(key, attr)
                            if isinstance(value, str):
                                candidates.append(Path(os.path.expandvars(value)))
                        except OSError:
                            continue
            except OSError:
                continue
    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        if value := os.environ.get(var):
            candidates.append(Path(value) / "Steam")
    candidates.extend(drive / "Steam" for drive in drives)
    return tuple(candidates)


def libraries_at(steam):
    return [steam, *(path for path, _apps in listed_libraries(steam))]


def listed_libraries(steam):
    """[(library folder, {app id: …})] as Steam's own lists have them, also of drives that aren't connected."""
    found = []
    for filename in ("steamapps/libraryfolders.vdf", "config/libraryfolders.vdf"):
        try:
            doc = read_vdf(steam / filename)
        except (OSError, ValueError):
            continue
        libraries = doc.get("libraryfolders", {})
        if isinstance(libraries, dict):
            for key, entry in libraries.items():
                value = entry.get("path") if isinstance(entry, dict) else entry
                if key.isascii() and key.isdecimal() and isinstance(value, str) and "\0" not in value:
                    apps = entry.get("apps") if isinstance(entry, dict) else None
                    found.append((Path(value), apps if isinstance(apps, dict) else {}))
    return found


def read_manifest(steamapps, app_id):
    try:
        state = read_vdf(steamapps / f"appmanifest_{app_id}.acf").get("appstate")
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("appid") != app_id:
        return None
    return state


def managed_marker_matches(root):
    try:
        with (root / MANAGED_MARKER).open("rb") as source:
            data = source.read(16_385)
        return len(data) <= 16_384 and json.loads(data) == MANAGED_MARK
    except (OSError, ValueError):
        return False


def manifest_branch(state):
    for field in ("userconfig", "mountedconfig"):
        config = state.get(field)
        beta = config.get("betakey") if isinstance(config, dict) else None
        if isinstance(beta, str) and beta:
            return beta
    return "public"


def safe_component(value):
    if not isinstance(value, str) or not value or value[-1] in ". ":
        return False
    path = PureWindowsPath(value)
    return (len(path.parts) == 1 and path.name == value and value not in (".", "..")
            and not path.is_reserved() and not any(ord(ch) < 32 or ch in '<>:"/\\|?*' for ch in value))


def _game(root, app_id, state=None, kind=None):
    name, relative = APPS[app_id]
    executable = root / relative
    if pe_machine(executable) != 0x8664:
        return None
    return Installation(name, root.resolve(), executable.resolve(), kind or (
        "client" if app_id in (ASE_CLIENT, ASA_CLIENT) else "existing server"), app_id,
        state.get("buildid") if state else None, manifest_branch(state) if state else None)


def _standalone(root):
    steamcmd = root / "steamcmd.exe"
    if pe_machine(steamcmd) in (0x14C, 0x8664):
        yield Installation("SteamCMD", root.resolve(), steamcmd.resolve(), "tool")
    steamapps = root / "steamapps"
    for app_id in APPS:
        result = _game(root, app_id, read_manifest(steamapps, app_id))
        if result:
            yield result


# The folders the player pointed at with Locate… in Settings, for the looks for ARK that have no Settings at hand: the
# map check before Join and Start (map_access.find_client) and the mods in the player's own Steam (mod_copies). An
# ARK only found that way was found by Settings and by nothing else. The window sets the provider once.
_located = None


def set_located(provider):
    """``provider()``: the folders chosen with Locate… as they are now, or None for none."""
    global _located
    _located = provider


def located():
    """The folders chosen with Locate…, as a tuple for ``discover(manual=…)``. () before the window said where they
    are, and when they can't be read: a look for ARK is never stopped by this."""
    try:
        return tuple(Path(folder) for folder in (_located() if callable(_located) else ()) or ())
    except Exception:   # noqa: BLE001
        return ()


def discover(*, manual=(), managed=None, steam_roots=None, drives=None):
    drives = local_drives() if drives is None else drives
    known = steam_candidates(drives) if steam_roots is None else steam_roots
    selected = _unique_existing(path.parent if path.is_file() else path for path in manual)
    candidates = _unique_existing((*known, *selected))
    steam = tuple(path for path in candidates if (path / "steam.exe").is_file())
    libraries = _unique_existing([*(path for root in candidates for path in libraries_at(root)),
                                  *(drive / "SteamLibrary" for drive in drives)])
    libraries = tuple(path for path in libraries if (path / "steamapps").is_dir()
                      and (path in steam or path not in selected or (path / "steamapps/common").is_dir()))
    results = {}

    def add(item):
        if item:
            results.setdefault(os.path.normcase(str(item.executable)), item)

    for library in libraries:
        steamapps = library / "steamapps"
        for app_id in APPS:
            state = read_manifest(steamapps, app_id)
            if state and safe_component(state.get("installdir")):
                add(_game(steamapps / "common" / state["installdir"], app_id, state))
        for name in (*_SERVER_FOLDERS, *_CLIENT_FOLDERS):
            for item in _standalone(steamapps / "common" / name):
                add(item)
    path_cmd = shutil.which("steamcmd.exe") if steam_roots is None else None
    conventional = [drive / name for drive in drives for name in ("SteamCMD", *_SERVER_FOLDERS)]
    tool_dirs = [*(root / "SteamCMD" for root in libraries), *(root / "tools" / "steamcmd" for root in libraries)]
    if path_cmd:
        tool_dirs.append(Path(path_cmd).parent)
    if managed is not None and managed_marker_matches(managed):
        state = read_manifest(managed / "server" / "steamapps", ASE_SERVER)
        add(_game(managed / "server", ASE_SERVER, state, "Sharever-managed server"))
        tool_dirs.append(managed / "steamcmd")
    for root in _unique_existing((*selected, *conventional, *tool_dirs)):
        for item in _standalone(root):
            add(item)
    away = ()
    if not any(item.app_id == ASE_CLIENT for item in results.values()):
        said = [path for root in candidates for path, apps in listed_libraries(root) if ASE_CLIENT in apps]
        away = tuple(dict.fromkeys(path for path in (*said, *map(Path, manual)) if not drive_there(path)))
    return Discovery(steam, libraries, tuple(results.values()), away)
