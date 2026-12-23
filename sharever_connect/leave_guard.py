"""Leaving a world or a crew never takes the newest save away from everyone else (0.5.0).

Once this PC has left, nobody gets a save from it anymore. So leaving is refused while this PC has the world's
newest save, or may have it: whatever can't be found out counts as "may have it". ``status`` reads the disk, so it
runs off the UI thread. It only reads: no save, package or record is ever changed here.
"""

import hashlib
import logging
import uuid
from pathlib import Path

from . import world_saves
from .ark_worlds import World, current_map_file, read_record
from .world_handoff import SUFFIX

log = logging.getLogger("sharever_connect.leave_guard")

FREE = "free"        # leaving loses nothing: the save is with the others, or this PC never had one
RUNNING = "running"  # it runs on this PC
SEND = "send"        # the newest save is packed here, and Send save to… can send it
MAYBE = "maybe"      # this PC may have the newest save, and it can't be sent as it is

HOW = {
    RUNNING: "This world runs on this PC. Choose Save and stop first. Then send its save: open the world, then the "
             "⋯ menu, Send save to….",
    SEND: "This PC has the newest save. Send it first: open the world, then the ⋯ menu, Send save to…. You can leave "
          "once a crew PC has it.",
    MAYBE: "This PC may have the newest save, and nothing shows that a crew PC has it too. Start the world here, "
           "choose Save and stop, then send the save: open the world, then the ⋯ menu, Send save to….",
}
HOW_SHARED = ("This PC may have the newest save, and nothing shows that another PC has it too. Ask the world’s owner "
              "before you leave. Your saves stay on this PC.")


def status(crew, world_id):
    """FREE only when it is sure that leaving ``world_id`` leaves its newest save with the others."""
    try:
        return _status(crew, str(uuid.UUID(str(world_id))))
    except Exception as error:   # noqa: BLE001  not known is never free
        log.warning("Leaving waits: a world's newest save couldn't be looked up (%s)", type(error).__name__)
        return MAYBE


def _status(crew, world_id):
    if crew is None or getattr(crew, "sender", None) is None:
        return MAYBE
    engine, sender, key = crew.engine, crew.sender, uuid.UUID(world_id).hex
    if getattr(engine.run, "world", None) == key:
        return RUNNING
    world, listed = engine.worlds.get(key), True
    if world is None:
        world, listed = _deleted(crew, key), False
    latest = sender.latest.get(world_id)
    epoch = (world.managed_epoch if world is not None else None) or (latest or {}).get("hostEpoch")
    if engine.web_deleted(world_id) or epoch and engine._epoch_retired(world_id, epoch):
        return FREE   # deleted for everyone, or another PC hosts it now
    packages = _packages(Path(sender.folder) / world_id)
    log_ = getattr(crew, "log", None)
    noted = (getattr(log_, "worlds", None) or {}).get(world_id) or {}
    steps = {step.get("step") for step in log_.steps(world_id)} if noted else set()

    if world is None:
        if _folders(crew.install(), key):
            return MAYBE   # saves of a world Connect doesn't list
        items = []
    else:
        items = world_saves.snapshots(world)
        top = _folders(world.install, key)
        if top > (items[-1].seq if items else 0):
            return MAYBE   # a newer save is there and can't be read
        if _received(world, items):
            return FREE    # another PC sent it here, and it wasn't played on this PC since
        if listed and _uncopied(world, items):
            return MAYBE   # ARK's own files are newer than every copy
        if items and (items[-1].held or (world.managed_epoch or 0, _first_seq(items)) > sender.packed.get(world_id, (0, 0))):
            return MAYBE   # its newest save looks damaged, or isn't packed yet
        if not items and world.has_verified_save:
            return MAYBE   # it was saved here, and the files are gone from where they were
    if latest is None:
        # Nothing of it here: free, unless this PC packed a save of it once, or a save is still on its way.
        made = world_id in sender.finals or bool(steps & {"saved", "packaged"})
        return MAYBE if packages or made else FREE
    if any(package > sender.packed.get(world_id, (0, 0)) for package in packages):
        return MAYBE
    if latest.get("sha256") and noted.get("sha256") == latest["sha256"] and "confirmed" in steps:
        return FREE        # a crew PC checked exactly this save
    return SEND if sender.package_for(world_id, latest.get("sha256")) is not None else MAYBE


def _folders(install, key):
    """The highest number of ``key``'s save copies on disk, readable or not; 0 when there are none."""
    folder = Path(install) / "worlds" / key / "snapshots" if install else None
    if folder is None or not folder.is_dir():
        return 0
    return max((int(item.name[:6]) for item in folder.iterdir() if world_saves._FOLDER.fullmatch(item.name)), default=0)


def _deleted(crew, key):
    """The world as it was when it was deleted from this PC (Recently deleted), or None."""
    install = crew.install()
    note = read_record(Path(install) / "worlds" / key / "deleted.json") if install else None
    if not isinstance(note, dict):
        return None
    world = World.read(note["world"])
    return world if world.key == key and Path(world.install) == Path(install) else None


def _packages(folder):
    """(host epoch, seq) of every package kept in ``folder``; one with an odd name counts as newer than any."""
    found = []
    for item in folder.iterdir() if folder.is_dir() else ():
        if item.name.endswith(SUFFIX) and item.is_file():
            try:
                _world, epoch, seq = item.name[:-len(SUFFIX)].rsplit("-", 2)
                found.append((int(epoch.removeprefix("e")), int(seq.removeprefix("s"))))
            except ValueError:
                found.append((float("inf"), 0))
    return found


def _content(files):
    return {(name.casefold(), sha256) for name, _size, sha256, _mtime in files}


def _first_seq(items):
    """The first copy that already held what the newest one holds: deleting a world keeps the same save once more."""
    newest = _content(items[-1].files)
    return min(item.seq for item in items if _content(item.files) == newest)


def _received(world, items):
    """True when the newest copy is one another PC sent ("handoff") and the world never started here since."""
    return world.managed_epoch is None and any(
        item.reason == "handoff" and _content(item.files) == _content(items[-1].files) for item in items)


def _uncopied(world, items):
    """True when ARK's own save files of the stopped world are in no copy (the server closed by itself)."""
    if not world.directory.is_dir():
        return False
    stamp = tuple(entry for entry in world_saves.live_files(world) if entry[1] > 0)
    if current_map_file(world, stamp) is None or any(item.source_matches(stamp) for item in items):
        return False
    live = set()
    for name, *_rest in stamp:
        with (world.directory / name).open("rb") as source:
            live.add((name.casefold(), hashlib.file_digest(source, "sha256").hexdigest()))
    return all(_content(item.files) != live for item in items)


def held_back(crew, worlds):
    """[(name, status)] of the (world id, name) pairs in ``worlds`` that keep this PC from leaving. Reads the disk."""
    found = [(name, status(crew, world_id)) for world_id, name in dict(worlds).items()]
    return [(name, state) for name, state in found if state != FREE]
