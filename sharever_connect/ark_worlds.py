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


# ARK's list takes ASCII only. Letters that aren't a Latin letter with a mark are written out here.
_LETTERS = {"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i",
            "’": "'", "‘": "'", "′": "'", "–": "-", "—": "-", "‑": "-", "−": "-", "ъ": "", "ь": ""}
_LETTERS.update(zip("абвгдеёжзийклмнопрстуфхцчшщыэюяіїєґўјљњћџ",
                    "a b v g d e yo zh z i y k l m n o p r s t u f kh ts ch sh shch y e yu ya i yi ye g u j lj nj c "
                    "dz".split(), strict=True))
_LETTERS.update(zip("αβγδεζηθικλμνξοπρσςτυφχψω",
                    "a v g d e z i th i k l m n x o p r s s t y f ch ps o".split(), strict=True))


def _spelled(text):
    """``text`` with what ``_LETTERS`` knows written in Latin letters."""
    out = []
    for character in text:
        small = character.lower()
        found = _LETTERS.get(small)
        if found is None:   # a letter with a mark: the letter under it ("й" is its own letter)
            base = "".join(c for c in unicodedata.normalize("NFKD", character) if not unicodedata.combining(c))
            found = "".join(_LETTERS.get(c.lower(), c) if c == c.lower() else _LETTERS.get(c.lower(), c).capitalize()
                            for c in base)
        elif character != small:
            found = found.capitalize()
        out.append(found)
    return "".join(out)


def session_name(title, key):
    """The world's name in ARK's server list, which takes plain ASCII only: its title without marks and with Greek
    and Cyrillic letters written in Latin ones. A title in other letters gets a stable name from its key, never the
    few characters that would be left of it."""
    spelled = _spelled(unicodedata.normalize("NFC", title) if isinstance(title, str) else "")
    kept = "".join(character if " " <= character <= "~" and character not in _SESSION_UNSAFE else " "
                   for character in spelled)
    lost = sum(character.isalpha() for character in spelled if character > "~")
    name = " ".join(kept.split())[:SESSION_NAME_LIMIT].strip()
    if lost and sum(character.isalpha() for character in name) < 3:
        name = ""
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
    # The name ARK lists it under: from its title at the last start (session_name), so a rename counts from the next one.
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


# More than 64 worlds with the longest names and folders can take (about 140 KB): a record that can be written can
# always be read back.
RECORD_LIMIT = 512 * 1024


def read_record(path, default=None, checked=False):
    """``checked``: the caller checked the path itself just now (its parents once for many records)."""
    if not checked:
        _check_path(path)
    try:
        with path.open("rb") as source:
            data = source.read(RECORD_LIMIT + 1)
    except FileNotFoundError:
        return default
    if len(data) > RECORD_LIMIT:
        raise ValueError("The hosting record is too large.")
    return json.loads(data)


def write_record(path, data):
    _check_path(path)
    text, staged = json.dumps(data, ensure_ascii=True), None
    if len(text) > RECORD_LIMIT:   # read_record would refuse it: the one before stays
        raise ValueError("The hosting record is too large.")
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            staged = Path(file.name)
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        replace_file(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


# Where server files that are here already are checked and updated: every message that needs it names this place,
# and a failed start that shows one has a button that opens it (views.worlds).
CHECK_TITLE = "Check server files"
CHECK_PLACE = f"Settings → More settings → {CHECK_TITLE}"
FILES_CHANGED = f"The ARK server files changed since Connect checked them. Go to {CHECK_PLACE}, then start the world again."
MAP_MISSING = f"The files for this map are missing from the ARK server. Go to {CHECK_PLACE}, then start the world again."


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
        raise PrepareError("Download the ARK server files first: press Get this PC ready on Worlds.")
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
    return (f"Your ARK (Steam build {', '.join(builds)}) and this server (build {server}) differ. If ARK won’t join, "
            f"update it in Steam. If that doesn’t help, stop the world and go to {CHECK_PLACE}.")


def long_path(path):
    """``path`` in its long form: an 8.3 short name (C:\\Users\\KOVCS~1, common with long or accented user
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
        raise PrepareError("Download the ARK server files first: press Get this PC ready on Worlds.")
    receipt_build, expected_image = _receipt(root)
    server = root / "server"
    # The install must still be exactly what preparation verified: a complete
    # public-branch Steam install of the receipt's build, depot manifest and executable.
    try:
        executable = verified_executable(server, receipt_build)
    except PrepareError as error:   # Steam or someone else changed them after the check
        raise PrepareError(FILES_CHANGED) from error
    with executable.open("rb") as data:
        digest = hashlib.file_digest(data, "sha256").hexdigest()
    if digest != expected_image:
        raise PrepareError(FILES_CHANGED)
    if not map_available(server, map_name):
        raise PrepareError(MAP_MISSING)
    return executable


# A world folder without its own marker, or one that can't be made. The plain sentence is for everything that isn't a
# start (Send save, Remove from this PC, the Saves list, a save coming in): until 0.5.8 each of them also said "so
# it didn’t start the world", though nothing was being started. A start still says it (ark_hosting.says_not_started).
FOLDER_UNCHECKED = "Connect couldn’t check the world’s folder."
NOT_STARTED = "Connect couldn’t check the world’s folder, so it didn’t start the world."


def own_world_directory(world, *, allow_create):
    directory = world.directory
    _check_path(directory)
    marker = directory / "sharever-world.json"
    expected = {"version": 1, "id": world.key, "map": world.map}
    if read_record(marker) == expected:
        return
    if marker.exists() or not allow_create or (directory.exists() and any(directory.iterdir())):
        raise PrepareError(FOLDER_UNCHECKED)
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
        raise PrepareError("Not enough free space on the server drive. Free some up, then try again.")


def current_map_file(world, stamp):
    expected = world.map.casefold() + ".ark"
    return next((entry for entry in stamp if entry[0].casefold() == expected), None)
