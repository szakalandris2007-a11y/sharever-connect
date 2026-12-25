"""Each world on a shared ARK install owns its own server configuration.

Web worlds (from sharever.app) and local worlds share one dedicated-server install, and ARK
reads one GameUserSettings.ini and one Game.ini from it. Saves are already separate per world
(AltSaveDirectoryName). This module keeps a copy of each world's INIs, bans and in-game admins
under ``install/configs`` and swaps the right set onto disk, atomically, when a world is about to
start or be configured:

* ``active.json`` names the owner of the INIs that are on disk now.
* Switching first stores the on-disk INIs as the current owner's copy and as a timestamped
  backup, then stages the target's copy, journals the switch, writes both files and reads them
  back. An interrupted switch is completed on the next call.
* A local world with no copy yet starts from the install's original (pre-Studio) settings.
* A web world with no copy starts from empty files when it is being configured, and is refused at
  start: the website applies its revision again.
* Up to 0.5.2 every web world shared one set, "studio". The world 0.5.2 applied last gets a copy of it
  (``_take_over``). Every other world that existed here before the update begins with a copy of its own lines,
  without bans, admins, keys and what sharever.app wrote (``_existed``, ``_baseline``). Worlds that are new here
  begin with nothing of it. The shared set and studio/applied.json stay as they were.
* 0.5.2 can be installed again: it finds a local world's name in ``active.json`` and ``switch.json``
  (``_plain_name``), so it keeps a web world's files apart and goes on from the shared set. What it did is
  taken in when this version runs again (``_back_from_05``, ``_take_over``).

Which lines of a set sharever.app wrote is in the world's applied record (studio/applied-<world id>.json).
A set has an id ("set" in its records); an applied record counts only for the set it was made on, so a
set that arrived with a save never gets another set's lines taken out (``prior``).

Callers hold the install lock and have checked that ARK is not running from the install.
Workshop mods are never removed; only the INIs change.
"""

import codecs
import json
import logging
import os
import re
import time
import uuid
import zlib
from base64 import b64decode, b64encode
from pathlib import Path
from types import SimpleNamespace

from .ark_studio import _atomic, _digest, _json, _raw
from .ark_studio_config import FILES, SAFE_INI_SIZE, Ini, decode_ini, row_class
from .ark_worlds import read_record, write_record
from .preparation_io import PrepareError
from .server_preparation import _check_path, _require_space

STUDIO = "studio"      # the one set all web worlds shared up to 0.5.2: this version never changes it
SHARED = "shared"
# Set ids: begun as the shared set, with a copy of the own lines in it, empty.
SHARED_SET, COPIED_SET, NEW_SET = "shared", "copied", "new"
BACKUPS_KEPT = 10
# Bans and in-game admins belong to the world too (contract v2.3). ARK reads both from the install.
BANS, ADMINS = "BanList.txt", "AllowedCheaterSteamIDs.txt"
ACCESS = {BANS: "ShooterGame/Binaries/Win64", ADMINS: "ShooterGame/Saved"}
NAMES = (*FILES, BANS, ADMINS)
_OWNER = re.compile(r"studio|shared|(?:local|web)-[0-9a-f]{32}")
_WEB = re.compile(r"web-[0-9a-f]{32}")
_SAVE = re.compile(r"save-[0-9a-f]{64}-([0-9]{1,16})-([0-9]{1,16})")   # the set id of lines that came with a save


def local_owner(key):
    owner = f"local-{key}"
    if not _OWNER.fullmatch(owner):
        raise PrepareError("Couldn’t find that world on this PC.")
    return owner


def web_owner(world):
    """The owner name of a web world's own set. ``world``: its sharever.app id, or its key on this PC."""
    try:
        return f"web-{uuid.UUID(world).hex}"
    except (ValueError, TypeError, AttributeError):
        raise PrepareError("Couldn’t find that world on this PC.") from None


def _plain_name(owner):
    """``owner`` as 0.5.2 can read it. It refuses every start on a name it doesn't know, and "studio" would mix this
    world with the shared set: as a local world's its files are kept apart."""
    return f"local-{owner.removeprefix('web-')}" if _WEB.fullmatch(owner) else owner


class WorldConfigs:
    def __init__(self, install):
        self.install = Path(install)
        self.config = self.install / "server/ShooterGame/Saved/Config/WindowsServer"
        server = self.install / "server"
        self.paths = [self.config / name for name in FILES] + [server / ACCESS[name] / name for name in (BANS, ADMINS)]
        self.root = self.install / "configs"
        self.active_path = self.root / "active.json"
        self.switch_path = self.root / "switch.json"
        self.staged = self.root / "switch"
        self.backups = self.root / "backups"
        self.state = self.install / "studio"
        self.shared_worlds_path = self.root / "shared-worlds.json"

    # -- reading -------------------------------------------------------------------------------

    def _disk(self):
        return [_raw(path) for path in self.paths]

    def owner(self):
        """The owner of the on-disk INIs. Installs from before this module are attributed once."""
        return self._active()[0]

    def set_id(self):
        """The id of the set that is on disk now (None for sets from before ids)."""
        return self._active()[1]

    def _active(self):
        """(owner, set id) of what is on disk now."""
        record = read_record(self.active_path)
        if record is not None:
            owner = self._named(record, "owner") if isinstance(record, dict) else None
            if (not isinstance(owner, str) or record.get("version") != 1 or not _OWNER.fullmatch(owner)):
                raise PrepareError("Connect couldn’t read which world’s settings are in use. Restart Connect and "
                                   "try again.")
            if "set" not in record and "web" not in record and _WEB.fullmatch(owner):   # 0.5.2 finished a switch
                record = read_record(self._copy_dir(owner) / "copy.json", {})
            return owner, record.get("set")
        disk = list(map(_digest, self._disk()[:len(FILES)]))
        for path in sorted(self.state.glob("applied-*.json")) if self.state.is_dir() else ():
            applied = _json(path)
            if applied.get("fingerprints") == disk:
                return web_owner(applied["plan"]["scope"][0]), applied.get("set")
        applied = self._legacy()
        return (STUDIO if applied and applied.get("fingerprints") == disk else SHARED), None

    def _named(self, record, field):
        """The owner a record names (see _plain_name): in "web" for a web world, unless 0.5.2 wrote it since."""
        owner = record.get("web", record.get(field))
        web = f"web-{owner.removeprefix('local-')}" if isinstance(owner, str) and owner.startswith("local-") else None
        return web if web is not None and _WEB.fullmatch(web) and self._copy_dir(web).is_dir() else owner

    def _copy_dir(self, owner):
        return self.root / owner

    def stored(self, owner):
        """The owner's verified copy as a list of bytes-or-None, or None when there is no copy."""
        found = self._stored_set(owner)
        return found[0] if found is not None else None

    def _stored_set(self, owner):
        """(files, set id) of the owner's verified copy, or None. A replacement that was interrupted after it was
        complete (next.json) counts already, read from where its files are."""
        directory = self._copy_dir(owner)
        record = read_record(directory / "next.json")
        staged = record is not None
        if record is None:
            record = read_record(directory / "copy.json")
        if record is None:
            return None
        digests = record["files"]
        if len(digests) not in (len(FILES), len(NAMES)):
            raise PrepareError("A saved copy of this world’s settings is damaged. Connect left it alone.")
        files = []
        for name, digest in zip(NAMES, [*digests, *[None] * (len(NAMES) - len(digests))]):
            data = _raw(directory / name)
            if staged and _digest(data) != digest:
                data = _raw(directory / "next" / name)
            if _digest(data) != digest:
                raise PrepareError(f"The saved {name} for this world is damaged. Connect left it alone.")
            files.append(data)
        return files, record.get("set")

    def own_set(self, owner):
        """(files, set id) of ``owner``'s set as it would start: from disk while it is there, else its copy, else
        what a web world would begin from. None when it has nothing on this PC."""
        if self.owner() == owner:
            return self._disk(), self.set_id()
        found = self._stored_set(owner)
        if found is None and _WEB.fullmatch(owner):
            files, identity = self._baseline(owner, self.owner())
            found = (files, identity) if identity != NEW_SET else None
        return found

    # -- the set all web worlds shared up to 0.5.2 --------------------------------------------

    def _legacy(self):
        """The last record of the shared set (studio/applied.json): 0.5.2's, never written here."""
        record = _json(self.state / "applied.json")
        return record if isinstance(record, dict) else None

    def _legacy_key(self):
        """The key of the web world whose settings were last applied to the shared set, or None."""
        try:
            return uuid.UUID(self._legacy()["plan"]["scope"][0]).hex
        except (KeyError, TypeError, IndexError, ValueError, AttributeError):
            return None

    def _shared_set(self, current):
        return self._disk() if current == STUDIO else self.stored(STUDIO)

    def _seen_here(self):
        """The keys of every world with a trace on this PC: prepared, arrived, played or kept here."""
        found = {self._legacy_key()}
        names = []
        for folder, pattern in ((self.state, "prepared-*.json"), (self.state, "travelled-*.json"),
                                (self.install / "server/ShooterGame/Saved", "Sharever-*"),
                                (self.install / "worlds", "*")):
            if folder.is_dir():
                names += [path.name for path in folder.glob(pattern)]
        for name in names:
            name = re.sub(r"^(?:prepared-|travelled-|Sharever-)|\.json$", "", name)
            if re.fullmatch(r"[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", name):
                found.add(uuid.UUID(name).hex)
        return sorted(found - {None})

    def _existed(self, key):
        """True for a web world that ran with the shared set's lines before the update: it left a trace here, or this
        PC was its last host in the first list of worlds. Until that list came nobody can tell, and it counts too: a
        line too many is seen and can be removed, a lost one isn't noticed."""
        note = read_record(self.shared_worlds_path, {})
        return "listed" not in note or key in note["listed"] or key in note.get("worlds", ())

    def note_listed(self, world_ids):
        """sharever.app's first list of worlds after the update came. ``world_ids``: those this PC hosted last. Holds
        the lock."""
        if "listed" not in read_record(self.shared_worlds_path, {}):
            self._settle()
            write_record(self.shared_worlds_path, {
                **read_record(self.shared_worlds_path),
                "listed": sorted({web_owner(world_id).removeprefix("web-") for world_id in world_ids})})

    def _take_over(self):
        """The shared set belongs to the world 0.5.2 applied last: that world's set becomes a copy of it. Done after
        the update, and again whenever 0.5.2 ran here in between (its record isn't the noted one any more). Every
        step can be done twice; the note comes last."""
        note, now = read_record(self.shared_worlds_path), _digest(_raw(self.state / "applied.json", limit=8 * 1024**2))
        if note is not None and "applied" in note and note["applied"] == now:
            return
        older = note is not None and "applied" not in note   # from a test build, whose worlds have their sets already
        current, key, seen = self.owner(), self._legacy_key(), self._seen_here()
        owner, files = f"web-{key}", self._shared_set(current)
        if key is not None and files is not None and not (older and (current == owner or self._copy_dir(owner).is_dir())):
            before = self._stored_set(owner) if note is not None else None
            if before is not None:
                self._backup(owner, before[0])
                logging.getLogger("sharever_connect.world_config").warning(
                    "An older Connect started a world here since: that world goes on with those settings files")
            if current == STUDIO:
                self._write_copy(self._copy_dir(STUDIO), files)
            self._write_copy(self._copy_dir(owner), files, self._mark(SHARED_SET))
            _atomic(self.applied_path(owner), json.dumps({**self._legacy(), "set": SHARED_SET, "taken": True}).encode())
            if current == STUDIO:   # its server may still be running since before the update: the files don't change
                self._set_active(owner, SHARED_SET)
        note = note or {}
        admins = _steam_ids(files[NAMES.index(ADMINS)]) if files is not None and not older else []
        fresh = [world for world in seen if world != key and world not in note.get("worlds", ())] if admins else []
        mixed = [folder.name.removeprefix("web-") for folder in self.root.glob("web-*") if folder.name != owner
                 and SHARED_SET in (read_record(folder / "copy.json", {}).get("set"),
                                    self.set_id() if folder.name == current else None)] if older else note.get("mixed", [])
        self.root.mkdir(parents=True, exist_ok=True)
        write_record(self.shared_worlds_path, {
            "version": 1, "applied": now, "mixed": mixed, "worlds": sorted({*note.get("worlds", ()), *seen}),
            "admins": list(dict.fromkeys([*note.get("admins", ()), *admins]))[:ACCESS_LIMIT],
            "owed": [*note.get("owed", ()), *fresh], "kept": note.get("kept", []),
            **({"listed": note["listed"]} if "listed" in note else {})})

    def _back_from_05(self):
        """When 0.5.2 switched away from a web world, it kept its files under _plain_name: they are its newest."""
        for folder in self.root.glob("local-*"):
            owner = f"web-{folder.name.removeprefix('local-')}"
            if not self._copy_dir(owner).is_dir():
                continue
            if self.owner() != owner:        # else what is on disk is newer still
                try:
                    found = self._stored_set(folder.name)
                except PrepareError:
                    logging.getLogger("sharever_connect.world_config").warning(
                        "Settings files an older Connect kept for a world are damaged: the world's own copy counts")
                    continue
                if found is None:
                    continue
                identity = read_record(self._copy_dir(owner) / "copy.json", {}).get("set")
                self._write_copy(self._copy_dir(owner), found[0], self._mark(identity))
            (folder / "copy.json").unlink(missing_ok=True)
            _clear(folder / "next")
            _clear(folder)

    def owed_admins(self, owner):
        """Who was on the shared admin list, while ``owner``'s creator may still have a right from it (the list went
        to another world, and whose world this is wasn't known yet: admin_sources.keep_creator). Else empty."""
        key, note = owner.removeprefix("web-"), read_record(self.shared_worlds_path)
        if note is not None:
            return note.get("admins", []) if key in note.get("owed", ()) else []
        files = self._shared_set(self.owner())
        owed = files is not None and key != self._legacy_key() and key in self._seen_here()
        return _steam_ids(files[NAMES.index(ADMINS)]) if owed else []

    def settle_admins(self, owner, kept=False):
        """What the shared admin list owed ``owner`` is given (``kept``), or its creator chose anew."""
        key, note = owner.removeprefix("web-"), read_record(self.shared_worlds_path)
        if note is not None and key in note.get("owed", ()):
            write_record(self.shared_worlds_path, {
                **note, "owed": [world for world in note["owed"] if world != key],
                "kept": [*note.get("kept", ()), *([key] if kept else ())]})

    def begins_shared(self, owner):
        """True until a web world's first start here with a set of its own, while its lists are still what it took
        over from the shared set. An import that stopped halfway and is tried again finds the same answer."""
        found, record = self.own_set(owner), _json(self.applied_path(owner))
        if found is None or record is not None and not record.get("taken"):
            return False
        note = read_record(self.shared_worlds_path, {})
        return found[1] == SHARED_SET or owner.removeprefix("web-") in note.get("kept", ())

    # -- which lines sharever.app wrote -------------------------------------------------------

    def applied_path(self, owner):
        return self.state / f"applied-{uuid.UUID(hex=owner.removeprefix('web-'))}.json"

    def applied(self, owner):
        """The record of what sharever.app last applied to a web world here: its own, or, until it is taken over,
        the shared set's when that was this world's. None when there is none."""
        record = _json(self.applied_path(owner))
        if record is None and self._legacy_key() == owner.removeprefix("web-"):
            record = {**self._legacy(), "set": SHARED_SET}
        return record

    def prior(self, owner, identity):
        """What sharever.app's lines replaced in the set ``identity`` of a web world, per file (overlay's
        ``prior``): empty for a set nothing was applied to yet."""
        record = _json(self.applied_path(owner))
        if record is None or record.get("set") != identity:
            record = self._legacy() if identity == SHARED_SET else None
        return (record or {}).get("changes") or [[], []]

    # -- whose own lines a set holds ------------------------------------------------------------
    # Not every host passes the world's own lines on (0.5.2 doesn't, and very long ones are left out). A set
    # therefore says since which host epoch it holds every host's lines, and a save takes that along. A PC whose own
    # lines are from before that adds what is missing; else a line that isn't in the save was taken out on purpose.

    def lines_known(self, owner, identity):
        """(since, until): the host epochs whose own lines set ``identity`` holds, or None when it holds nobody's."""
        record = self.applied(owner)
        if record is not None and record.get("set") == identity:
            until = record["plan"]["scope"][2]
            return record.get("since", until), until
        found = _SAVE.fullmatch(identity or "")
        return (int(found[1]), int(found[2])) if found else None

    def lines_since(self, owner, identity, epoch):
        """``since`` for the set as host epoch ``epoch`` uses it: that epoch itself when a save came without its
        host's lines meanwhile."""
        from . import travel, world_handoff
        known, key = self.lines_known(owner, identity), owner.removeprefix("web-")
        imported = world_handoff.last_import(SimpleNamespace(install=self.install, key=key)) or (0, 0)
        came = max(imported[0], travel.arrived_epoch(self.install, uuid.UUID(hex=key)))
        return epoch if known is None or came > known[1] else known[0]

    def mixed(self, owner, identity):
        """True for a set a test build made from another world's shared set: the keys in it are maybe that world's."""
        note = read_record(self.shared_worlds_path, {})
        return identity == SHARED_SET and owner.removeprefix("web-") in note.get("mixed", ())

    # -- writing -------------------------------------------------------------------------------

    def _write_copy(self, directory, files, extra=None):
        """Keep ``files`` as the copy in ``directory``. A crash or a full disk at any step leaves either the copy
        that was there or the new one, whole: the new files are staged and proven first, then next.json makes them
        the copy, then they take the places of the old ones."""
        _check_path(directory)
        staged = directory / "next"
        staged.mkdir(parents=True, exist_ok=True)
        self._settle_copy(directory)
        staged.mkdir(exist_ok=True)
        for name, data in zip(NAMES, files, strict=True):
            _atomic(staged / name, data)
            if _digest(_raw(staged / name)) != _digest(data):
                raise PrepareError("Connect couldn’t confirm a copy of the world settings. Try again.")
        write_record(directory / "next.json", {"version": 1, "files": list(map(_digest, files)), **(extra or {})})
        self._settle_copy(directory)

    def _settle_copy(self, directory):
        """Finish a replacement of the copy that next.json completed."""
        record = read_record(directory / "next.json")
        if record is None:
            return
        for name, digest in zip(NAMES, record["files"], strict=True):
            if _digest(_raw(directory / name)) == digest:
                continue
            data = _raw(directory / "next" / name)
            if _digest(data) != digest:
                raise PrepareError(f"The saved {name} for this world is damaged. Connect left it alone.")
            _atomic(directory / name, data)
        write_record(directory / "copy.json", record)
        (directory / "next.json").unlink()
        _clear(directory / "next")

    def _backup(self, owner, files):
        if all(data is None for data in files):
            return
        now = time.time_ns()
        # Names sort in time order; the suffix keeps two switches in one tick apart.
        name = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now // 10**9))}-{now % 10**9:09d}-{owner}-{uuid.uuid4().hex[:6]}"
        self._write_copy(self.backups / name, files, {"owner": owner})
        kept = sorted((item for item in self.backups.iterdir() if item.is_dir()), key=lambda item: item.name)
        for old in kept[:-BACKUPS_KEPT]:
            _clear(old / "next")   # there only when Connect was interrupted
            _clear(old)

    def _set_active(self, owner, identity=None):
        self.root.mkdir(parents=True, exist_ok=True)
        write_record(self.active_path, {"version": 1, "owner": _plain_name(owner), **self._web(owner),
                                        **self._mark(identity)})

    def _recover(self):
        record = read_record(self.switch_path)
        if record is None:
            return
        target = self._named(record, "to")
        if not isinstance(target, str) or not _OWNER.fullmatch(target):
            raise PrepareError("Connect couldn’t finish switching to this world’s settings. Restart Connect and try "
                               "again.")
        files = self._staged_files(record["files"])
        self._finish(target, files, record.get("set"))

    def _staged_files(self, digests):
        files = []
        for name, digest in zip(NAMES, digests, strict=True):
            data = _raw(self.staged / name)
            if _digest(data) != digest:
                raise PrepareError(f"The new {name} wasn’t written correctly, so your settings stay as they were.")
            files.append(data)
        return files

    def _finish(self, target, files, identity=None):
        for path, data in zip(self.paths, files, strict=True):
            _check_path(path.parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic(path, data)
        if list(map(_digest, self._disk())) != list(map(_digest, files)):
            raise PrepareError("Connect couldn’t confirm the world settings were saved correctly. Try again.")
        self._set_active(target, identity)
        self.switch_path.unlink()
        for name in NAMES:
            (self.staged / name).unlink(missing_ok=True)

    def _baseline(self, target, current):
        """(files, set id) a world with no copy yet starts from. The web world the shared set was last for: that set
        as it is. Another one from before the update: the own lines in it, which every web world here ran with. Any
        other web world: nothing (the website defines it). A local world: the install's original settings."""
        if _WEB.fullmatch(target):
            key, files = target.removeprefix("web-"), self._shared_set(current)
            if files is not None and key == self._legacy_key():
                return files, SHARED_SET
            lines = self._shared_lines(files) if files is not None and self._existed(key) else [None, None]
            return [*lines, None, None], COPIED_SET if any(lines) else NEW_SET
        if current == SHARED:
            return self._disk(), None
        return self.stored(SHARED) or [None] * len(NAMES), None

    def _shared_lines(self, files):
        """The own lines of the shared set, as the two INIs of another world."""
        prior = (self._legacy() or {}).get("changes") or [[], []]
        try:
            return [_encoded(own_text(decode_ini(data or b"")[0], entries))
                    for data, entries in zip(files[:len(FILES)], prior, strict=True)]
        except (ValueError, PrepareError):
            logging.getLogger("sharever_connect.world_config").warning(
                "The settings files all worlds shared can't be read: another world starts without their lines")
            return [None, None]

    def _settle(self):
        """Before any change: finish what was interrupted, and take in what an older Connect left. The files on disk
        only change when something was interrupted, and then no server runs."""
        _check_path(self.root)
        if os.path.lexists(self.state / "ini-pending.json"):
            from .ark_studio import StudioEngine
            StudioEngine(self.install)._recover_config()
        self._recover()
        self._back_from_05()
        self._take_over()

    def activate(self, target, *, empty_ok=False):
        """Put ``target``'s INIs on disk. Returns True when the files changed."""
        if not _OWNER.fullmatch(target) or target in (SHARED, STUDIO):
            raise PrepareError("Couldn’t find that world on this PC.")
        if os.path.lexists(self.install / "studio/ini-pending.json"):
            raise PrepareError("Connect was interrupted while setting up this world. Start it again.")
        self._settle()
        current = self.owner()
        if current == target:
            if not self.active_path.exists():
                self._set_active(target, self.set_id())
            return False
        found = self._stored_set(target)
        if found is None:
            found = self._baseline(target, current)
            if found[1] in (COPIED_SET, NEW_SET) and not empty_ok:
                raise PrepareError("This world’s settings aren’t on this PC yet. Start the world again.")
        self._switch(current, target, *found)
        return True

    def _switch(self, current, target, files, identity):
        """Keep what is on disk as ``current``'s copy and a backup, then put ``files`` there as ``target``'s."""
        disk = self._disk()
        _require_space(self.install, 16 * 1024**2 + 4 * sum(len(data or b"") for data in (*disk, *files)))
        if current != target:
            self._write_copy(self._copy_dir(current), disk, self._mark(self.set_id()))
        self._backup(current, disk)
        # Stage, journal, then write: an interruption is completed from the staged copy.
        self.staged.mkdir(parents=True, exist_ok=True)
        for name, data in zip(NAMES, files, strict=True):
            _atomic(self.staged / name, data)
        self._staged_files(list(map(_digest, files)))
        if _WEB.fullmatch(target):   # its set's id stays known, whatever 0.5.2 does to active.json
            self._write_copy(self._copy_dir(target), files, self._mark(identity))
        write_record(self.switch_path, {"version": 1, "to": _plain_name(target), **self._web(target),
                                        "files": list(map(_digest, files)), **self._mark(identity)})
        self._finish(target, files, identity)

    @staticmethod
    def _web(owner):
        return {"web": owner} if _WEB.fullmatch(owner) else {}

    @staticmethod
    def _mark(identity):
        return {"set": identity} if identity else {}

    def replace_ini(self, owner, pair, identity):
        """Make ``pair`` (GameUserSettings.ini, Game.ini) a web world's own from now on, as set ``identity``; its
        bans and admins stay. What it had is kept as a backup. The world must not be running."""
        if not _WEB.fullmatch(owner):
            raise PrepareError("Couldn’t find that world on this PC.")
        self._settle()
        found = self.own_set(owner)
        files = [*pair, *(found[0][len(FILES):] if found is not None else [None, None])]
        current = self.owner()
        if current == owner:
            self._switch(current, owner, files, identity)
            return
        if found is not None:
            self._backup(owner, found[0])
        self._write_copy(self._copy_dir(owner), files, self._mark(identity))

    # -- one world's access lists -------------------------------------------------------------

    def read_access(self, owner, name):
        """``owner``'s BanList.txt or AllowedCheaterSteamIDs.txt (bytes or None): from disk while
        its settings are on disk, otherwise from its copy."""
        index = NAMES.index(name)
        if index < len(FILES) or not _OWNER.fullmatch(owner):
            raise ValueError("Not an access list.")
        if self.switch_path.exists():
            raise PrepareError("Connect is switching world settings on this install. Try again in a moment.")
        found = self.own_set(owner)
        return found[0][index] if found is not None else None

    def write_access(self, owner, name, data):
        """Replace one of ``owner``'s access lists, on disk or in its copy (caller holds the lock)."""
        index = NAMES.index(name)
        if index < len(FILES) or not _OWNER.fullmatch(owner) or owner in (SHARED, STUDIO):
            raise ValueError("Not an access list.")
        self._settle()
        if self.owner() == owner:
            path = self.paths[index]
            _check_path(path.parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic(path, data)
            if _digest(_raw(path)) != _digest(data):
                raise PrepareError("Connect couldn’t confirm the world’s player list was saved. Try again.")
            if not self.active_path.exists():
                self._set_active(owner, self.set_id())
            return
        files, identity = self._stored_set(owner) or self._baseline(owner, self.owner())
        files = [*files[:index], data, *files[index + 1:]]
        self._write_copy(self._copy_dir(owner), files, self._mark(identity))


def _clear(folder):
    """Remove a folder of this module's own staged or old files. One that is in use stays for the next time."""
    try:
        for item in folder.iterdir():
            item.unlink()
        folder.rmdir()
    except OSError:
        pass


# A world's own lines, for the next host ---------------------------------------------------------------------
# sharever.app holds the settings it manages and every host applies them. The rest of a world's INIs (what mods
# and players wrote there) belongs to the world too and moves with its save, as text: what sharever.app wrote is
# taken out first (each host gets that from sharever.app itself), and passwords, keys, web addresses and what the
# host PC sets itself never leave. The receiving PC runs the same check on what arrives.
OWN_VERSION = 1


def _plain(line):
    return line.key.lstrip("+-.!").strip().casefold()


def _stays(line):
    """True for a line that never leaves its PC: a password, key, token or web address."""
    from .ini_safety import WEB, is_secret
    return is_secret(line.key, line.value) or WEB.search(line.value) is not None


def _host_line(line):
    """True for what each host sets itself, or a value no host would take (ark_studio_config._validate_raw)."""
    from .ark_studio_config import _PROTECTED, _VERSION, _structured
    if _plain(line) in _PROTECTED or _plain(line) == "activemods" or line.identity == _VERSION:
        return True
    if re.search(r"[\0\x1a]", line.raw):
        return True
    if line.value.lstrip().startswith("("):
        try:
            _structured(line.value)
        except PrepareError:
            return True
    return False


def own_text(text, prior=()):
    """``text`` (one INI) reduced to the world's own lines: ``prior``'s entries (sharever.app's lines) go back to
    what they replaced, and lines that stay on their PC, comments and empty sections are left out."""
    from .ark_studio_config import _ORDERED
    doc = Ini(text or "")
    for section, key, before, after in prior:
        identity = (section.casefold(), key.casefold())
        rows = [doc.lines[index] for index in doc.find(identity)]
        extra = []
        if len(rows) > 1 and identity[1] not in _ORDERED:
            # Rows a mod or the player added to a list sharever.app writes as well: theirs, not its.
            sent = {value.strip() for value in after}
            kinds = {row_class(value) for value in after} - {None}
            back = {Ini(raw).lines[0].value.strip() for raw in before}
            extra = [row for row in rows if row.value.strip() not in sent | back and row_class(row.value) not in kinds]
        doc.remove(identity)
        for row in [Ini(raw).lines[0] for raw in before] + extra:
            doc.put(section, row.key, row.value, raw=row.raw)
    out, section = [], ""
    for line in doc.lines:
        if not line.key or _stays(line) or _host_line(line):
            continue
        if line.section != section:
            section = line.section
            out.append(f"[{section}]")
        out.append(line.raw.strip())
    return "".join(f"{line}\r\n" for line in out)


def own_settings(world):
    """A web world's own INI lines for its save package: {"version", "gus", "game"} (compressed text) and "since"
    (WorldConfigs.lines_since), or None for a world with nothing here, a local world, or files that can't be read
    (logged: a save never waits for them)."""
    if not world.studio:
        return None
    try:
        configs, owner = WorldConfigs(world.install), world_owner(world)
        if configs.switch_path.exists():
            raise PrepareError("Connect is switching world settings on this install.")
        found = configs.own_set(owner)
        if found is None:
            return None
        files, identity = found
        since = configs.lines_since(owner, identity, 0)
        texts = [own_text(decode_ini(data or b"")[0], entries)
                 for data, entries in zip(files[:len(FILES)], configs.prior(owner, identity), strict=True)]
    except (OSError, ValueError, KeyError, TypeError, IndexError, PrepareError) as error:
        logging.getLogger("sharever_connect.world_config").warning(
            "The world's own INI lines couldn't be read: its save goes without them (%s)", type(error).__name__)
        return None
    return {"version": OWN_VERSION, **({"since": since} if since else {}),
            **{name: b64encode(zlib.compress(text.encode("utf-8"), 9)).decode("ascii")
               for name, text in zip(("gus", "game"), texts)}}


def clean_own(value):
    """(GameUserSettings text, Game text) of a package's own INI lines, checked line by line, or None when they
    are absent or unreadable (the save itself is still good)."""
    if not isinstance(value, dict) or value.get("version") != OWN_VERSION:
        return None
    texts = []
    try:
        for name in ("gus", "game"):
            packed = zlib.decompressobj()
            data = packed.decompress(b64decode(value[name], validate=True), SAFE_INI_SIZE)
            if not packed.eof:
                return None
            texts.append(own_text(data.decode("utf-8")))
    except (ValueError, KeyError, TypeError, zlib.error, PrepareError):
        return None
    return tuple(texts)


def own_since(value, host_epoch):
    """Since which host epoch a package's own INI lines are every host's; only its last host's when it doesn't say."""
    since = value.get("since") if isinstance(value, dict) else None
    return since if type(since) is int and 1 <= since <= host_epoch else host_epoch


def _add_missing(doc, mine):
    """Add the own lines of ``mine`` that ``doc`` has nothing for: whole keys, and rows of a list about something
    else. Where both have a value, ``doc``'s stays."""
    from .ark_studio_config import _ORDERED, SETTINGS
    groups = {}
    for line in mine.lines:
        if line.key:
            groups.setdefault(line.identity, []).append(line)
    for identity, rows in groups.items():
        here = doc.values(identity)
        if here:
            if identity[1] in _ORDERED or SETTINGS.get(identity[1], {}).get("repeatable") is False:
                continue
            kinds, values = {row_class(value) for value in here}, {value.strip() for value in here}
            listed = len(rows) > 1 or len(here) > 1 or identity[1][0] in "+-.!"
            rows = [row for row in rows if (row_class(row.value) not in kinds if row_class(row.value) is not None
                                            else listed and row.value.strip() not in values)]
        for row in rows:
            doc.put(row.section, row.key, row.value, raw=row.raw)


def _encoded(text):
    """INI text as ARK reads it, or None (no file) when there is nothing in it."""
    if not text:
        return None
    return text.encode("ascii") if text.isascii() else codecs.BOM_UTF16_LE + text.encode("utf-16-le")


def receive_settings(world, package, access=None):
    """A save of a web world arrived: the INI lines it brought become this PC's set of that world (caller holds
    the lock). What this PC had is kept as a backup, and its lines that never travel (keys, passwords) stay in.
    Own lines from here that never reached the hosts in between are added (WorldConfigs.lines_known).
    Left alone when the package brought none, was taken in already, or was made here. True when they went in.
    ``access``: its bans and admins, written first when they are still to come in with the lines."""
    own = getattr(package, "own_ini", None)
    if own is None or not world.studio:
        return False
    configs, owner = WorldConfigs(world.install), world_owner(world)
    configs._settle()   # first: after an interrupted switch another world's file may be on disk
    applied, found = configs.applied(owner), configs.own_set(owner)
    if found is not None and (found[1] or "").startswith(f"save-{package.sha256}"):
        return False
    if applied is not None and applied["plan"]["scope"][2] >= package.host_epoch:
        return False       # this PC hosted then, or since: its own set is that one or newer
    if access is not None:
        from . import admin_sources
        admin_sources.importing(world, access.get("admins", ()), getattr(package, "admins_from_site", None))
        restore_access(world, access)
    pair, since = [], getattr(package, "own_since", None) or package.host_epoch
    mixed = found is not None and configs.mixed(owner, found[1])
    known = configs.lines_known(owner, found[1]) if found is not None else None
    missed = found is not None and (known is None or known[1] < since)
    for index, text in enumerate(own):
        doc = Ini(text)
        mine = Ini(decode_ini(found[0][index] or b"")[0]) if found is not None else Ini("")
        if missed:
            _add_missing(doc, Ini(own_text(mine.text(), configs.prior(owner, found[1])[index])))
        for line in () if mixed else mine.lines:
            if (line.key and _stays(line) and not doc.find(line.identity)
                    and _plain(line) not in ("serverpassword", "serveradminpassword", "rconenabled", "rconport")):
                doc.put(line.section, line.key, line.value, raw=line.raw)
        pair.append(_encoded(doc.text()))
    if missed and known is not None and known[1] == since - 1:   # nobody hosted in between: no gap is left
        since = known[0]
    configs.replace_ini(owner, pair, f"save-{package.sha256}-{since}-{package.host_epoch}")
    return True


ACCESS_LIMIT = 1000
_STEAM_ID = re.compile(r"(?<![0-9])7656119[0-9]{10}(?![0-9])")


def world_owner(world):
    return web_owner(world.key) if world.studio else local_owner(world.key)


def _steam_ids(data):
    if not data:
        return []
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", "replace")
    else:
        text = data.decode("utf-8-sig", "replace")
    return list(dict.fromkeys(_STEAM_ID.findall(text)))[:ACCESS_LIMIT]


def access_lists(world):
    """The world's bans and in-game admins as Steam ID lists, for a handover package."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    return {"bans": _steam_ids(configs.read_access(owner, BANS)),
            "admins": _steam_ids(configs.read_access(owner, ADMINS))}


def world_settings_text(world, index=0):
    """The world's own GameUserSettings.ini (``index`` 1: Game.ini) as text, read only: from disk while its
    settings are on disk, else its copy (a local world never started: the install's original). None when
    unreadable."""
    try:
        configs, owner = WorldConfigs(world.install), world_owner(world)
        if configs.switch_path.exists():
            return None
        found = configs.own_set(owner)
        if found is None and not world.studio:
            found = configs._baseline(owner, configs.owner())
        raw = found[0][index] if found is not None else None
        if raw is None:
            return ""
        if len(raw) > SAFE_INI_SIZE:
            return None
        return decode_ini(raw)[0]
    except Exception:  # noqa: BLE001  display only: a damaged copy is reported where it is used
        return None


def restore_access(world, access, shared=False):
    """Write a handover package's bans and admins as the world's own lists (caller holds the lock).

    ``shared``: the package is from 0.5.2 or older, whose lists were its PC's for all web worlds. They can't say
    that someone was taken off this one, so until its first start here since then the world keeps who came to it
    from this PC's shared list."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    configs._settle()
    kept = {}
    if shared and world.studio and configs.begins_shared(owner):
        kept = access_lists(world)
    for name, key in ((BANS, "bans"), (ADMINS, "admins")):
        ids = list(dict.fromkeys([*kept.get(key, []), *access.get(key, [])]))[:ACCESS_LIMIT]
        configs.write_access(owner, name, id_lines(ids))


def id_lines(ids):
    """Steam IDs as ARK's one-per-line list file, or None (no file) for an empty list."""
    return "".join(f"{value}\r\n" for value in ids).encode("ascii") if ids else None
