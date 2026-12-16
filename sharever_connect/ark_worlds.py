"""Local ARK world ownership, install validation, and durable records."""

import hashlib
import json
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from .ark_studio_config import CATALOG
from .game_discovery import APPS, ASE_CLIENT, ASE_SERVER, discover, managed_marker_matches
from .preparation_io import PrepareError, replace_file
from .server_preparation import BRANCH, RECEIPT, SteamBuild, _check_path, verified_executable

_MAP_PACKAGES = {
    "TheIsland": "Maps/TheIslandSubMaps/TheIsland.umap",
    "ScorchedEarth_P": "Maps/ScorchedEarth/ScorchedEarth_P.umap",
    "Aberration_P": "Maps/Aberration/Aberration_P.umap",
    "Extinction": "Maps/Extinction/Extinction.umap",
    "Genesis": "Maps/Genesis/Genesis.umap",
    "Gen2": "Maps/Genesis2/Gen2.umap",
    "TheCenter": "Mods/TheCenter/TheCenter.umap",
    "Ragnarok": "Mods/Ragnarok/Ragnarok.umap",
    "Valguero_P": "Mods/Valguero/Valguero_P.umap",
    "CrystalIsles": "Mods/CrystalIsles/CrystalIsles.umap",
    "LostIsland": "Mods/LostIsland/LostIsland.umap",
    "Fjordur": "Mods/FjordurOfficial/Fjordur.umap",
}
MAPS = {item["id"]: (item["name"], _MAP_PACKAGES[item["id"]]) for item in CATALOG["maps"]}
# The last builds physically tested together on Windows (diagnostics only).
# Hosting never requires them: Steam's public branch moves on without notice.
LAST_TESTED_SERVER = SteamBuild("21241282", "6366771435093287465", 0, 0)
LAST_TESTED_CLIENT = "21291776"
LAST_TESTED_IMAGE = "6470c61c2329dc5139b663aa1112ece3f5c7d22648bcf13151a336661d06c336"


SESSION_NAME_LIMIT = 63
# ARK reads its options as "?Key=Value"; quotes and backslashes break Windows argument quoting.
_SESSION_UNSAFE = frozenset('?"\\')


def valid_session_name(name):
    return (isinstance(name, str) and 1 <= len(name) <= SESSION_NAME_LIMIT and name == name.strip()
            and "  " not in name and all(" " <= character <= "~" and character not in _SESSION_UNSAFE
                                         for character in name))


def session_name(title, key):
    """The world's name in ARK's server list: its title in plain printable ASCII, else a stable key-based name."""
    plain = unicodedata.normalize("NFKD", title if isinstance(title, str) else "")
    plain = "".join(character for character in plain if not unicodedata.combining(character))
    plain = "".join(character if " " <= character <= "~" and character not in _SESSION_UNSAFE else " "
                    for character in plain)
    name = " ".join(plain.split())[:SESSION_NAME_LIMIT].strip()
    return name if valid_session_name(name) else "Sharever-" + key[:12]


@dataclass(frozen=True)
class World:
    key: str
    map: str
    title: str
    install: str
    has_verified_save: bool = False
    allow_steam_family_sharing: bool = False
    studio: bool = False
    managed_epoch: int | None = None
    # Persisted on first start so friends see the same name in ARK's list every time.
    session_name: str | None = None

    @property
    def server(self):
        return Path(self.install) / "server"

    @property
    def slot(self):
        return "Sharever-" + self.key

    @property
    def directory(self):
        return self.server / "ShooterGame/Saved" / self.slot

    @property
    def executable(self):
        return self.server / APPS[ASE_SERVER][1]

    @classmethod
    def read(cls, record):
        world = cls(**record)
        if (not re.fullmatch(r"[a-f0-9]{32}", world.key) or world.map not in MAPS
                or not isinstance(world.title, str) or not 1 <= len(world.title) <= 64
                or type(world.has_verified_save) is not bool
                or type(world.allow_steam_family_sharing) is not bool
                or type(world.studio) is not bool
                or world.managed_epoch is not None and (
                    not world.studio or type(world.managed_epoch) is not int or not 1 <= world.managed_epoch < 2**53)
                or world.session_name is not None and not valid_session_name(world.session_name)
                or not Path(world.install).is_absolute() or world.install.startswith("\\")):
            raise ValueError("Invalid local world.")
        return world


def read_record(path, default=None, checked=False):
    """``checked``: the caller checked the path itself just now (its parents once for many records)."""
    if not checked:
        _check_path(path)
    try:
        with path.open("rb") as source:
            data = source.read(64 * 1024 + 1)
    except FileNotFoundError:
        return default
    if len(data) > 64 * 1024:
        raise ValueError("The hosting record is too large.")
    return json.loads(data)


def write_record(path, data):
    _check_path(path)
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            staged = Path(file.name)
            json.dump(data, file, ensure_ascii=True)
            file.flush()
            os.fsync(file.fileno())
        replace_file(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def map_available(server, map_name):
    return map_name in MAPS and (server / "ShooterGame/Content" / MAPS[map_name][1]).is_file()


def _receipt(root):
    receipt = read_record(root / RECEIPT, {})
    if (not isinstance(receipt, dict) or receipt.get("version") != 1
            or receipt.get("appId") != ASE_SERVER or receipt.get("branch") != BRANCH
            or not isinstance(receipt.get("buildId"), str) or not receipt["buildId"].isdigit()
            or not isinstance(receipt.get("depotManifest"), str) or not receipt["depotManifest"].isdigit()
            or not isinstance(receipt.get("executableSha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", receipt["executableSha256"])):
        raise PrepareError("Download the ARK server files first: press Get this PC ready on Home.")
    return SteamBuild(receipt["buildId"], receipt["depotManifest"], 0, 0), receipt["executableSha256"]


def prepared_build(root):
    """The Steam build and depot manifest recorded when this managed server was prepared."""
    return _receipt(Path(root))[0]


def server_build(root):
    """The prepared Steam build id, or None when the install has no valid receipt."""
    try:
        return prepared_build(root).build
    except (OSError, ValueError, PrepareError):
        return None


def build_note(root, *, manual=()):
    """A visible, non-blocking note when the ARK game and this server differ in Steam build."""
    server = server_build(root)
    if server is None:
        return ""
    try:
        clients = [game for game in discover(managed=Path(root), manual=manual).installations
                   if game.app_id == ASE_CLIENT and game.branch == BRANCH]
    except (OSError, ValueError):
        return ""
    builds = sorted({game.build for game in clients if game.build})
    if not builds or server in builds:
        return ""
    return (f"Your ARK game (Steam build {', '.join(builds)}) and this server (build {server}) differ. "
            "If ARK won’t join, update ARK in Steam, then press Get this PC ready on Home again.")


def long_path(path):
    """``path`` in its long form: an 8.3 short name (C:\\Users\\ANDRS~1, common with long or accented user
    names) names the same folder as its long name. Parts that don't exist are kept as given."""
    path = Path(path)
    if os.name != "nt":
        return path
    import ctypes
    rest = []
    at = path
    while True:
        buffer = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetLongPathNameW(str(at), buffer, len(buffer))
        if 0 < size < len(buffer):
            return Path(buffer.value, *reversed(rest))
        if at.parent == at:
            return path
        rest.append(at.name)
        at = at.parent


def same_folder(first, second):
    """True when two paths name the same place on this PC (8.3 short names and letter case aside)."""
    return os.path.normcase(str(long_path(first))) == os.path.normcase(str(long_path(second)))


def check_install(root, map_name, *, manual=()):
    _check_path(root)
    if not same_folder(root.resolve(), long_path(root)):
        raise PrepareError("Choose the direct path of the Sharever-managed installation before starting.")
    if not managed_marker_matches(root):
        raise PrepareError("Download the ARK server files first: press Get this PC ready on Home.")
    receipt_build, expected_image = _receipt(root)
    server = root / "server"
    # The install must still be exactly what preparation verified: a complete
    # public-branch Steam install of the receipt's build, depot manifest and executable.
    executable = verified_executable(server, receipt_build)
    with executable.open("rb") as data:
        digest = hashlib.file_digest(data, "sha256").hexdigest()
    if digest != expected_image:
        raise PrepareError("The ARK server files changed since Connect checked them. Press Get this PC ready on "
                           "Home again, then start the world.")
    if not map_available(server, map_name):
        raise PrepareError("Steam didn’t download the files for this map. Press Get this PC ready on Home again.")
    return executable


def own_world_directory(world, *, allow_create):
    directory = world.directory
    _check_path(directory)
    marker = directory / "sharever-world.json"
    expected = {"version": 1, "id": world.key, "map": world.map}
    if read_record(marker) == expected:
        return
    if marker.exists() or not allow_create or (directory.exists() and any(directory.iterdir())):
        raise PrepareError("The world folder could not be verified. Its files need to be reviewed before starting.")
    directory.mkdir(parents=True, exist_ok=True)
    write_record(marker, expected)


def save_stamp(world):
    """Observe all world/profile/tribe files without opening or rewriting saves."""
    own_world_directory(world, allow_create=False)
    files = []
    for path in world.directory.iterdir():
        if (path.name.casefold() != world.map.casefold() + ".ark"
                and path.suffix.casefold() not in (".arkprofile", ".arktribe")):
            continue
        _check_path(path)
        info = path.stat()
        if not path.is_file() or info.st_size <= 0:
            raise OSError("ARK is still writing a save file. Try again in a few seconds.")
        files.append((path.name, info.st_size, info.st_mtime_ns, info.st_ino))
    return tuple(sorted(files))


def check_disk(world, stamp):
    required = max(512 * 1024**2, sum(item[1] for item in stamp) * 3)
    if shutil.disk_usage(world.directory).free < required:
        raise PrepareError("Free some storage on the server drive before saving or starting this world.")


def current_map_file(world, stamp):
    expected = world.map.casefold() + ".ark"
    return next((entry for entry in stamp if entry[0].casefold() == expected), None)
