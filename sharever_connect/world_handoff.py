"""A world in one file, for moving it to another host: the ".sharever-world" handover package.

The package is a zip archive (stored, not compressed, so it is written and checked at disk speed):

    handoff.json      what the package holds (below)
    saves/<name>      the save files of one verified snapshot (world_saves), unchanged

handoff.json::

    {"format": "sharever-world", "version": 1,
     "worldId": <Sharever world id>, "hostEpoch": <int >= 1>, "seq": <snapshot seq>,
     "map": ..., "title": ..., "sessionName": ... | null, "studio": bool,
     "settings": {"AllowSharedConnections": bool},
     "access": {"bans": [<Steam ID>, ...], "admins": [<Steam ID>, ...]},   (optional; v2.3)
     "createdAt": <snapshot time>, "serverBuild": ... | null,
     "files": [{"name", "size", "sha256", "mtimeNs"}, ...]}

The package's own SHA-256 is computed over the exact archive bytes. It is what sharever.app records
(snapshots/report) and what the target checks before it opens the archive. Reading a package checks
that hash and size, every member's name, size and SHA-256, and refuses anything extra.

The snapshot ``seq`` travels with the world, so the ordering stays monotonic from host to host:
importing refuses a package whose seq is not newer than every seq this PC already used for the
world (no forks), keeps the current local files first as a "pre-import" snapshot, and stores the
received files as a "handoff" snapshot under the package's seq.
"""

import hashlib
import json
import logging
import os
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import admin_sources, mod_saves, travel, world_access, world_config, world_saves
from .ark_local_protocol import STEAM_ID
from .ark_worlds import MAPS, current_map_file, save_stamp, valid_session_name
from .preparation_io import PrepareError
from .server_preparation import _check_path

FORMAT = "sharever-world"
VERSION = 1
SUFFIX = ".sharever-world"
METADATA = "handoff.json"
SAVES = "saves/"
MAX_FILES = 512
MAX_METADATA = 256 * 1024
MAX_BYTES = 64 * 1024**3   # snapshots/report's sizeBytes limit
_CHUNK = 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}")


class HandoffError(PrepareError):
    """A package is damaged, incomplete or doesn't belong here. The message is user-facing."""


class StaleHandoff(HandoffError):
    """This PC already has the same or a newer save of the world."""


@dataclass(frozen=True)
class Package:
    path: Path
    sha256: str          # of the exact archive bytes
    size: int            # archive bytes
    world_id: str        # canonical lowercase UUID text
    host_epoch: int
    seq: int
    map: str
    title: str
    session_name: str | None
    studio: bool
    allow_shared_connections: bool
    created_at: str
    server_build: str | None
    files: tuple         # ((name, size, sha256, mtime_ns), ...)
    access: dict | None = None   # {"bans": [...], "admins": [...]}: the world's own lists, or None
    play: dict | None = None     # world_access.travelling(): players, PvE, gamma, damage, passwordProtected
    secret: dict | None = None   # world_access.secret(): the server password and when it was set, or None
    mods: tuple | None = None    # ((Workshop id, version), ...) the host ran the world with (0.4.8), or None
    ini_lines: dict | None = None  # travel.carried_lines of the host's applied INIs: a cross-check, or None
    mod_saves: tuple | None = None  # ((name, bytes), ...) mods' own settings saves (mod_saves), or None
    own_ini: tuple | None = None # (GameUserSettings, Game) text of the world's own INI lines (world_config), or None
    kind: str | None = None      # "checkpoint": a crew checkpoint taken during play (2.14), never a final save
    admins_from_site: bool | None = None   # the admins are sharever.app's list (True), the host's own, or unknown
    own_since: int | None = None # own_ini holds every host's lines since this host epoch (world_config)

    @property
    def key(self):
        return uuid.UUID(self.world_id).hex


def file_digest(path, *, limit=MAX_BYTES):
    """(sha256, size) of a file, reading it once."""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as source:
        while block := source.read(_CHUNK):
            size += len(block)
            if size > limit:
                raise HandoffError("The world file is larger than Sharever allows.")
            digest.update(block)
    return digest.hexdigest(), size


def export_package(world, snapshot, folder, *, world_id, host_epoch, play=None, secret=None, mods=None,
                   ini_lines=None, kind=None):
    """Write ``snapshot`` of ``world`` into ``folder`` as one package. Returns the verified Package.

    The snapshot is checked against its manifest first; the archive is written to a ``.partial``
    file, fsynced, read back and verified in full, then renamed into place.

    One snapshot makes one package (0.4.8): when its package is in ``folder`` already and intact, that
    one is returned, never packed again, so the SHA-256 reported for it stays true. The archive's bytes
    depend only on the snapshot and the metadata (fixed timestamps), never on when it was packed.

    ``kind`` "checkpoint": a crew checkpoint taken during play (2.14). It says so in the package, so a receiving
    PC keeps it apart from the world's final saves. Older Connect versions ignore the key.
    """
    world_id = str(uuid.UUID(world_id))
    if uuid.UUID(world_id).hex != world.key:
        raise HandoffError("This copy belongs to a different world.")
    if type(host_epoch) is not int or not 1 <= host_epoch < 2**53:
        raise HandoffError("This world copy doesn’t match the current host. Try again.")
    if getattr(snapshot, "held", False) is True:   # it looks damaged: never packed until its owner clears it
        raise HandoffError("The newest save looks damaged and isn’t shared. Check Backups.")
    world_saves.verify(snapshot)
    folder = Path(folder)
    _check_path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{world_id}-e{host_epoch}-s{snapshot.seq}{SUFFIX}"
    staged = target.with_name(target.name + ".partial")
    _check_path(target)
    _check_path(staged)
    if target.is_file():
        try:
            existing = read_package(target)
        except HandoffError:
            existing = None
        if (existing is not None and existing.world_id == world_id and existing.host_epoch == host_epoch
                and existing.seq == snapshot.seq and existing.kind == _kind(kind)
                and [(n.casefold(), s, d) for n, s, d, _ in existing.files]
                == [(n.casefold(), s, d) for n, s, d, _ in snapshot.files]):
            return existing
    metadata = {
        "format": FORMAT, "version": VERSION, "worldId": world_id, "hostEpoch": host_epoch, "seq": snapshot.seq,
        "map": world.map, "title": world.title, "sessionName": world.session_name, "studio": world.studio,
        "settings": {"AllowSharedConnections": world.allow_steam_family_sharing},
        "createdAt": snapshot.created_at, "serverBuild": snapshot.server_build,
        **({"kind": "checkpoint"} if _kind(kind) else {}),
        # Bans and in-game admins move with the world. Older Connect versions ignore this key.
        "access": world_config.access_lists(world),
        # Whether those admins are sharever.app's list or this PC's own. Older Connect versions ignore this key.
        "adminsFromSite": admin_sources.from_server(world),
        **({"play": {k: v for k, v in play.items() if k not in ("crashProtection", "wildRespawn")}}
           if play is not None else {}),
        # Crash protection goes beside "play": older Connect versions refuse a "play" with keys they don't know.
        **({"crashProtection": play["crashProtection"]}
           if isinstance(play, dict) and type(play.get("crashProtection")) is bool else {}),
        # The planned respawn of wild creatures (wild_wipe_host), beside "play" for the same reason.
        **({"wildRespawn": play["wildRespawn"]} if isinstance(play, dict) and "wildRespawn" in play else {}),
        # The server password goes to the crew with the world (0.4.6). Older Connect versions ignore it.
        **({"serverPassword": secret} if world_access.valid_secret(secret) else {}),
        # The mods' Workshop versions the host ran it with (0.4.8): the next host compares. Older versions ignore it.
        **({"mods": travel.clean_mods(mods)} if travel.clean_mods(mods) is not None else {}),
        # The mod sections and per-class rows the host applied (20 Dec): the next host compares. Older versions
        # ignore it.
        **({"iniLines": travel.clean_ini_lines(ini_lines)} if travel.clean_ini_lines(ini_lines) else {}),
        # Mods' own settings saves (Awesome SpyGlass!), world state kept outside the world's folder by ARK.
        **({"modSaves": mod_saves.for_package(world)} if mod_saves.for_package(world) else {}),
        # The world's own INI lines (what mods and players wrote; sharever.app has the rest). Older versions ignore
        # them.
        **({"ownIni": own} if (own := world_config.own_settings(world)) else {}),
        "files": [{"name": name, "size": size, "sha256": digest, "mtimeNs": mtime}
                  for name, size, digest, mtime in snapshot.files],
    }
    packed = json.dumps(metadata, ensure_ascii=True, separators=(",", ":"))
    if len(packed) > MAX_METADATA and metadata.pop("iniLines", None) is not None:
        # Long INIs (loot tables, stack sizes) can pass what any PC reads. The lines are only a cross-check: the
        # save goes without them, never the other way round (0.5.0: such a world’s last save never left its PC).
        logging.getLogger("sharever_connect.world_handoff").warning(
            "The world’s INI lines are too long to compare on the next PC: its save goes without them")
        packed = json.dumps(metadata, ensure_ascii=True, separators=(",", ":"))
    if len(packed) > MAX_METADATA and metadata.pop("ownIni", None) is not None:
        logging.getLogger("sharever_connect.world_handoff").warning(
            "The world’s own INI lines are too long to move with its save: they stay on this PC")
        packed = json.dumps(metadata, ensure_ascii=True, separators=(",", ":"))
    staged.unlink(missing_ok=True)
    try:
        with staged.open("xb") as raw:
            with zipfile.ZipFile(raw, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                archive.writestr(_entry(METADATA), packed)
                for name, size, digest, _ in snapshot.files:
                    source = snapshot.path / name
                    _check_path(source)
                    copied = hashlib.sha256()
                    length = 0
                    with source.open("rb") as reader, archive.open(_entry(SAVES + name, size), "w",
                                                                   force_zip64=True) as writer:
                        while block := reader.read(_CHUNK):
                            length += len(block)
                            copied.update(block)
                            writer.write(block)
                    if length != size or copied.hexdigest() != digest:
                        raise HandoffError("The world was saved again while Connect was copying it. Try again.")
            raw.flush()
            os.fsync(raw.fileno())
        digest, size = file_digest(staged)
        read_package(staged, sha256=digest, size=size)  # read back what is on disk
        target.unlink(missing_ok=True)
        staged.rename(target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return read_package(target, sha256=digest, size=size)


def _entry(name, size=0):
    """A zip member with fixed metadata: the same snapshot always packs to the same bytes."""
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 0
    info.external_attr = 0
    info.file_size = size
    return info


def _metadata(data):
    try:
        metadata = json.loads(data, object_pairs_hook=_unique)
        files = tuple((item["name"], item["size"], item["sha256"], item["mtimeNs"]) for item in metadata["files"])
        settings = metadata["settings"]
        world_id = str(uuid.UUID(metadata["worldId"]))
        fields = (metadata["format"], metadata["version"], metadata["hostEpoch"], metadata["seq"], metadata["map"],
                  metadata["title"], metadata["sessionName"], metadata["studio"], metadata["createdAt"],
                  metadata["serverBuild"], settings["AllowSharedConnections"])
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HandoffError("This world copy is damaged. Try again.") from None
    (kind, version, epoch, seq, map_name, title, session, studio, created, build, shared) = fields
    refused = world_saves.refused_names([name for name, *_ in files])
    if refused:
        # The whole package is refused before anything is written (security review L2).
        logging.getLogger("sharever_connect.world_handoff").warning(
            "World copy refused (code %s): %d file name(s) a save can't have: %s", world_saves.NAME_REFUSED,
            len(refused), ", ".join(repr(str(name)[:40]) for name in refused[:5]))
        raise HandoffError("This world copy holds a file that isn’t a save file, so Connect didn’t use it. "
                           f"(code {world_saves.NAME_REFUSED})")
    if (kind != FORMAT or version != VERSION or metadata["worldId"] != world_id
            or type(epoch) is not int or not 1 <= epoch < 2**53 or type(seq) is not int or not 1 <= seq < 2**53
            or map_name not in MAPS or not isinstance(title, str) or not 1 <= len(title) <= 64
            or session is not None and not valid_session_name(session)
            or type(studio) is not bool or type(shared) is not bool
            or not isinstance(created, str) or len(created) > 40
            or build is not None and (not isinstance(build, str) or len(build) > 40)
            or not 1 <= len(files) <= MAX_FILES
            or len({name.casefold() for name, *_ in files}) != len(files)
            or not all(world_saves._plain_name(name) and type(size) is int and 0 < size <= MAX_BYTES
                       and isinstance(digest, str) and _SHA.fullmatch(digest) and type(mtime) is int
                       for name, size, digest, mtime in files)):
        raise HandoffError("This world copy is damaged. Try again.")
    access = metadata.get("access")
    if access is not None and not (
            isinstance(access, dict) and access.keys() <= {"bans", "admins"}
            and all(isinstance(ids, list) and len(ids) <= world_config.ACCESS_LIMIT and len(set(ids)) == len(ids)
                    and all(isinstance(value, str) and STEAM_ID.fullmatch(value) for value in ids)
                    for ids in access.values())):
        raise HandoffError("This world copy is damaged. Try again.")
    if "play" in metadata and not world_access.valid_travelling(metadata["play"]):
        raise HandoffError("This world copy is damaged. Try again.")
    expected = map_name.casefold() + ".ark"
    if not any(name.casefold() == expected for name, *_ in files):
        raise HandoffError("This world copy doesn’t contain the world’s map.")
    return metadata, files


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate key")
    return value


def read_package(path, *, sha256=None, size=None):
    """Open and fully verify a package. ``sha256``/``size``: what the sender reported (checked first)."""
    path = Path(path)
    _check_path(path)
    try:
        digest, length = file_digest(path)
    except OSError:
        raise HandoffError("The world copy couldn’t be read. Try again.") from None
    if sha256 is not None and digest != sha256 or size is not None and length != size:
        raise HandoffError("The world copy didn’t arrive intact. Try again.")
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            names = [member.filename for member in members]
            if len(names) != len(set(names)) or METADATA not in names:
                raise HandoffError("This world copy is damaged. Try again.")
            info = archive.getinfo(METADATA)
            if info.file_size > MAX_METADATA:
                raise HandoffError("This world copy is damaged. Try again.")
            metadata, files = _metadata(archive.read(METADATA))
            expected = {SAVES + name: (size_, digest_) for name, size_, digest_, _ in files}
            if set(names) != {METADATA, *expected}:
                raise HandoffError("This world copy contains unexpected files, so Connect didn’t use it.")
            for member in members:
                if member.flag_bits & 0x1 or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise HandoffError("This world copy is damaged. Try again.")
                if member.filename == METADATA:
                    continue
                want_size, want_digest = expected[member.filename]
                if member.file_size != want_size:
                    raise HandoffError("This world copy is damaged. Try again.")
                check = hashlib.sha256()
                copied = 0
                with archive.open(member) as reader:
                    while block := reader.read(_CHUNK):
                        copied += len(block)
                        if copied > want_size:
                            raise HandoffError("This world copy is damaged. Try again.")
                        check.update(block)
                if copied != want_size or check.hexdigest() != want_digest:
                    raise HandoffError("This world copy is damaged. Try again.")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError, ValueError):
        raise HandoffError("This world copy is damaged. Try again.") from None
    return Package(path, digest, length, metadata["worldId"], metadata["hostEpoch"], metadata["seq"],
                   metadata["map"], metadata["title"], metadata["sessionName"], metadata["studio"],
                   metadata["settings"]["AllowSharedConnections"], metadata["createdAt"], metadata["serverBuild"],
                   files, metadata.get("access"), _play(metadata),
                   metadata.get("serverPassword") if world_access.valid_secret(metadata.get("serverPassword")) else None,
                   _mods(metadata.get("mods")), travel.clean_ini_lines(metadata.get("iniLines")),
                   mod_saves.clean(metadata.get("modSaves")), world_config.clean_own(metadata.get("ownIni")),
                   _kind(metadata.get("kind")),
                   metadata["adminsFromSite"] if type(metadata.get("adminsFromSite")) is bool else None,
                   world_config.own_since(metadata.get("ownIni"), metadata["hostEpoch"]))


def _kind(value):
    """"checkpoint" for a crew checkpoint package, None for any other (a final save, as always)."""
    return "checkpoint" if value == "checkpoint" else None


def _play(metadata):
    """The package's "play" with Crash protection (absent: on, as before it existed) and the planned respawn of wild
    creatures folded back in."""
    play = metadata.get("play")
    if play is None:
        return None
    return {**play, "crashProtection": metadata.get("crashProtection") is not False,
            **({"wildRespawn": metadata["wildRespawn"]} if "wildRespawn" in metadata else {})}


def _package_mods(world, package):
    """The mods the sending host ran the save with, as save_mods notes them beside it (None: unknown)."""
    from . import save_mods
    try:
        return save_mods.from_package(world, getattr(package, "mods", None))
    except Exception:   # noqa: BLE001  noting them never stops a handover
        return None


def _mods(items):
    mods = travel.clean_mods(items)
    return None if mods is None else tuple((item["id"], item["version"]) for item in mods)


def holds(world, package):
    """True when the world's save files on disk are exactly ``package``'s (a Package or a Snapshot)."""
    return _holds(world, package)


def log_adopt(world, package):
    """One line in the world's history: this PC's own files are ``package`` (no import was needed)."""
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    _check_path(history)
    with history.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"event": "adopt", "package_seq": package.seq, "host_epoch": package.host_epoch,
                              "sha256": package.sha256,
                              "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")},
                             separators=(",", ":")) + "\n")
        log.flush()
        os.fsync(log.fileno())


def _holds(world, snapshot):
    """True when the world's save files are exactly ``snapshot``'s."""
    try:
        current = save_stamp(world)
    except OSError:
        return False
    if {name.casefold() for name, *_ in current} != {name.casefold() for name, *_ in snapshot.files}:
        return False
    return all(world_saves._hash(world.directory / name) == digest for name, _, digest, _ in snapshot.files)


def _begun(world, snapshot):
    """True when only the first files of ``snapshot`` got into the world's folder: each one there is exactly the
    snapshot's, and the map isn't among them. Such a folder can't be kept as a save (it has no map), and every try
    after a first import that stopped there was refused with "The world hasn't been saved yet"."""
    try:
        current = save_stamp(world)
        digests = {name.casefold(): digest for name, _, digest, _ in snapshot.files}
        return bool(current) and current_map_file(world, current) is None and all(
            digests.get(name.casefold()) == world_saves._hash(world.directory / name) for name, *_ in current)
    except OSError:
        return False


def _resume(world, package, server_build):
    """Finish an import of ``package`` that an earlier try left half done (the disk filled, Connect
    closed): its files were received here, but the world wasn't listed yet. Returns the handoff
    Snapshot, or None when this package wasn't received before.

    Only resumes when nothing happened to the world since: its files are either still the copy kept
    just before that import, or already the received ones, all of them or, without a map, the first few.
    Never puts an older save back."""
    items = world_saves.snapshots(world)
    wanted = sorted((name.casefold(), size, digest) for name, size, digest, _ in package.files)
    received = [item for item in items if item.reason == "handoff"
                and sorted((name.casefold(), size, digest) for name, size, digest, _ in item.files) == wanted]
    if not received:
        return None
    received = received[-1]             # its seq here can differ from the package's (see install_package)
    if any(item.seq > received.seq for item in items):
        return None                     # the world went on here after that import
    if _holds(world, received):
        return received
    if _begun(world, received):
        return world_saves.restore(world, received.seq, server_build=server_build, kept=None)
    before = [item for item in items if item.seq < received.seq]
    kept = before[-1] if before else None
    if kept is not None and kept.reason == "pre-import" and _holds(world, kept):
        return world_saves.restore(world, received.seq, server_build=server_build, kept=kept)
    if kept is None and not save_stamp(world):
        return world_saves.restore(world, received.seq, server_build=server_build, kept=None)
    return None


def _log_import(world, package, seq, kept_seq):
    """One line in the world's history: which package (host epoch, seq) is this PC's save now."""
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    _check_path(history)
    with history.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"event": "import", "seq": seq, "package_seq": package.seq,
                              "host_epoch": package.host_epoch,
                              "sha256": package.sha256, "pre_import_seq": kept_seq,
                              "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")},
                             separators=(",", ":")) + "\n")
        log.flush()
        os.fsync(log.fileno())


def last_import(world):
    """(host epoch, package seq) of the newest package imported into ``world`` on this PC, or None."""
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    newest = None
    try:
        lines = history.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("event") != "import":
            continue
        epoch, seq = item.get("host_epoch"), item.get("package_seq", item.get("seq"))
        if type(epoch) is int and type(seq) is int and (newest is None or (epoch, seq) > newest):
            newest = (epoch, seq)
    return newest


def newest_taken(world):
    """(host epoch, package seq) of the newest package this world's folder ever had: imported, or found to be its own
    files already (adopted). None when it never had one. Reads its history only."""
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    newest = None
    try:
        lines = history.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("event") not in ("import", "adopt"):
            continue
        epoch, seq = item.get("host_epoch"), item.get("package_seq", item.get("seq"))
        if type(epoch) is int and type(seq) is int and (newest is None or (epoch, seq) > newest):
            newest = (epoch, seq)
    return newest


def install_package(world, package, *, server_build=None, latest=False):
    """Make ``package`` the current save of ``world`` (stopped; the caller holds the install lock).

    Refuses a package that isn't newer than the last one imported here, by host epoch and then seq
    (seq numbers count per PC, so only within one host epoch, which is one host). Whether it is newer
    than what this PC hosted itself is the caller's check, by host epoch (ArkHosting.import_handover).
    Keeps the current files first as a "pre-import" snapshot, stores the package as a "handoff"
    snapshot under a seq higher than any used here (the package's own when it is), then puts those
    files in place (world_saves.restore). Returns the handoff Snapshot.
    """
    if world.map != package.map:
        raise HandoffError("This world copy is for a different map.")
    resumed = _resume(world, package, server_build)
    if resumed is not None:
        previous = last_import(world)
        if previous is None or previous < (package.host_epoch, package.seq):
            _log_import(world, package, resumed.seq, None)   # the try that stopped halfway never got here
        return resumed
    previous = last_import(world)
    if latest and previous is not None and (package.host_epoch, package.seq) < previous:
        # Named the latest, yet older than a save already imported here (handover safety, 20 Dec): the newer
        # one stays. Taking it would be a throwback.
        raise StaleHandoff("This PC already has a newer save of this world.")
    if not latest and previous is not None and (package.host_epoch, package.seq) <= previous:
        # ``latest``: sharever.app names this package the world's latest save, so it goes in whatever came
        # before (that stays as the "pre-import" snapshot).
        raise StaleHandoff("This PC already has the same or a newer save of this world.")
    current = save_stamp(world)
    kept = None
    if current:
        kept, _ = world_saves.take(world, "pre-import", server_build=server_build, stamp=current, thin=False)
    seq = max(package.seq, world_saves.last_seq(world) + 1)   # A→B→A: never reuse a number used here
    with zipfile.ZipFile(package.path) as archive:
        snapshot = world_saves.receive(
            world, seq, package.files, lambda name: archive.open(SAVES + name),
            reason="handoff", server_build=package.server_build, created_at=package.created_at,
            mods=_package_mods(world, package))
    world_saves.restore(world, seq, server_build=server_build, kept=kept)
    mod_saves.from_package(world, getattr(package, "mod_saves", None))
    _log_import(world, package, seq, kept.seq if kept else None)
    if current_map_file(world, save_stamp(world)) is None:
        raise HandoffError("The received world files didn’t pass Connect’s check. Try again.")
    return snapshot
