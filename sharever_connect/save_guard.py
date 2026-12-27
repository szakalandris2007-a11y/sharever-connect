"""A world's newest save is never lost by deleting or leaving (build27).

One function decides, ``newest``: where a world's newest save is, read from this PC's own files and from what the
crew confirmed. The save counts as safe elsewhere only when that is positively known. Whatever can't be read, isn't
packed yet or looks damaged counts as "may be here alone".

- Delete still works, always. It offers the safe way first: send the save to a crew PC that is online (the checked
  send of replication.ReplicaSender), or keep a copy of it in a folder (``keep_copy``).
- Leaving a world or a crew offers the same (views/save_first.LeaveGuard), and never makes anyone stay: the save is
  sent, a copy is kept, or the player leaves without either. Until 0.5.3 a leave could also wait for a PC that takes
  the save. One that still waits is worked on here (``PendingLeaves``, one JSON file in Connect's own data folder).
- "Safe elsewhere" means on someone else's PC. A copy on another PC of the same account doesn't count, and sharever.app
  is asked again right before the leave goes out (``_rows``). What nobody can tell is said and is never "safe".
- A save another PC sent here may be the only one left too: it counts until sharever.app lists it on someone else's PC.
- The save sharever.app lists as the newest is told by its SHA-256: a PC that has exactly that one has the newest,
  whichever sign-in or PC the list names for it.
- Nobody is ever stuck in a world: only a world that runs here has to be stopped first. The save stays on this PC. A
  choice names the exact save it was made for (``Newest.mark``).

Nothing here deletes a save, and nothing here starts, stops or changes a world.
"""

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from sharever_network.backend import OWNED_BY_YOU

log = logging.getLogger(__name__)

LOOK_EVERY = 30                     # seconds between looks for a PC that can take the save
BACKOFF = (30, 60, 120, 300, 900)   # seconds to wait after the 1st, 2nd, ... failed try
CONFIRM_WAIT = 600                  # a send nobody fetches or confirms for this long counts as failed, and is tried again
PACK_PATIENCE = 600                 # a save asked for that still isn't packed after this long can't be packed
WRITE_EVERY = 5                     # seconds between tries to write the list when that failed
STOP_SETTLES = 60                   # seconds a stopped world's last save may take to be copied after it stopped
CHECK_LIMIT = 120                   # a look at the saves that never answered is started anew after this long
ENTRIES_KEPT = 32
ASK_EVERY = 20                      # seconds an answer of sharever.app about a world's copies is used again
SITE_REST = 5                       # seconds nothing is asked after sharever.app didn't answer
PCS_FRESH = 300                     # seconds the account's list of PCs is used again
GONE_EVERY = 300                    # seconds between looks whether a waiting world is still the account's
LONG_WAIT = 24 * 3600               # a leave that waits this long, or failed this often, asks the player what to do
LONG_TRIES = 5
NO_NETWORK = "Sharever Network isn’t available on this PC."
NOT_CONFIRMED = "No crew PC confirmed the save in time."
SEND_STOPPED = "The send stopped before a crew PC confirmed the save."
SEND_FAILED = "The save couldn’t be sent."
RUNNING_HERE = "The world is running on this PC. Save and stop it first."
SITE_BUSY = "Connect couldn’t ask Sharever right now."

# Where the newest save is (``Newest.state``)
NONE, ELSEWHERE, BACK = "none", "elsewhere", "back"   # never had one here; another PC hosts it; a crew PC confirmed it
HERE, PACKING, RUNNING = "here", "packing", "running"   # ready to send; not packed yet; the world runs here
HELD, UNPACKED, UNREADABLE, UNSENDABLE, UNKNOWN = "held", "unpacked", "unreadable", "unsendable", "unknown"
UNSURE, FORKED = "unsure", "forked"   # nobody can tell whether someone else has it; another PC went on without it
SAFE = (NONE, ELSEWHERE, BACK)
STUCK = (HELD, UNPACKED, UNREADABLE, UNSENDABLE, UNKNOWN, UNSURE, FORKED)   # it can't go back by itself: the player decides
WHOLE = (HERE, PACKING, UNSURE)       # one save, packed or not: a choice made for it holds for all three

READING = "Still reading the saves on this PC."
STILL_PACKING = "Still packing the newest save."
PACK_LATER = "The newest save can go once the other world on this PC is stopped."
LOOKS_DAMAGED = "The newest save looks damaged, so Connect doesn’t send it to other PCs."
CANT_READ = "Connect can’t read the newest save on this PC."
CANT_CHECK = "Connect can’t check the saves on this PC right now."
CANT_FIND = "Connect can’t find this world’s saves here. If they’re on another drive, connect it."
NOT_COPIED = ("The world closed before its newest save was ready to send. Start it here, then use Save and stop.")
REMOVED = "The newest save is under Recently deleted on this PC. Bring the world back there first."
NOT_LISTED = "This PC has saves of this world that Connect doesn’t list, so it can’t send them."
PACK_GONE = "The packed save is gone from this PC."
PACK_SLOW = "The newest save still isn’t ready to send after 10 minutes."
CANT_SEND = "Sharever Network isn’t available on this PC, so the save can’t be sent."
CANT_TELL = ("Another PC has this save, but Connect can’t tell whose. To be sure, send it to a crew PC under Save "
             "copies.")
CANT_ASK = "Connect couldn’t ask Sharever whether someone else has this save."
ONLY_COPY = "Connect can’t tell whether anyone else still has this save, or a newer one."
ONLY_YOURS = "Only your own PCs have the newest save."
ONLY_HERE = "Nobody else has the newest save from this PC now."
ON_YOUR_PC = "The newest save is on your other PC. Start Connect there, so it can go to a crew PC."
LAST_LOST = "The newest save is on a PC that’s no longer there, so this PC may have the newest one left."
WENT_ON = ("Another PC went on from an older save. This PC may have the only copy of the newest one.")
_CHUNK = 1024 * 1024


# Where the newest save is ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Newest:
    """Where a world's newest save is, as far as this PC positively knows. ``why``: plain words. ``mark`` names the
    exact save and state ("" when it can't be told which save it is). ``files`` and ``folder``: the newest save's
    own files when they can be copied without a package; ``package``: (path, SHA-256) of its package when that is
    what to copy. ``again``: its package has to be packed anew. ``save`` names the save alone, whatever its state.
    ``asked``: the answer rests on what sharever.app said, so it is asked again right before a leave goes out.
    ``yours``: None, unless the newest save is on another PC of this account and what is here is older or nothing. Then
    True (sharever.app says that PC still has it) or False (it doesn't say)."""

    state: str
    why: str = ""
    mark: str = ""
    folder: Path | None = field(default=None, compare=False)
    files: tuple = field(default=(), compare=False)
    seq: int = 0
    again: bool = False
    package: tuple = field(default=(), compare=False)
    save: str = field(default="", compare=False)
    asked: bool = field(default=False, compare=False)
    yours: bool | None = field(default=None, compare=False)

    @property
    def safe(self):
        return self.state in SAFE

    @property
    def stuck(self):
        return self.state in STUCK

    @property
    def can_copy(self):
        return self.state in (HERE, UNSENDABLE) or (self.stuck or self.state == PACKING) and bool(
            self.files or self.package)

    @property
    def surely_newest(self):
        """The save on this PC is known to be the newest one, not just maybe."""
        return self.state in (HERE, PACKING, UNSENDABLE) and self.why != READING or self.why in (ONLY_HERE, ONLY_YOURS)

    @property
    def counts(self):
        """There is a save on this PC that may be newer than what everyone else has: leaving offers to send or copy it.
        A save on another PC, or one that can't be read here, is only said. While Connect still reads what is on this
        PC, nobody knows whether there is one."""
        return (not self.safe and self.yours is None and self.why != READING
                and (self.can_copy or self.state == PACKING))

    @property
    def comparable(self):
        """This very save can be compared with what everyone else has: it is packed, so its time is known."""
        return self.state in (HERE, UNSENDABLE) or self.state == UNSURE and bool(self.package)

    @property
    def can_give_up(self):
        """The player may leave without it. Only a world running here has to be stopped first."""
        return not self.safe and self.state != RUNNING

    def same(self, other):
        """The very save (and trouble) of ``other``: a choice made for one holds for the other."""
        return self.mark == other.mark if self.mark or other.mark else self.state == other.state


def crew_has(crew, world_id, sha256):
    """True only when the handover log has a "confirmed" step for exactly this save: a crew PC checked its SHA-256
    and sharever.app lists that copy."""
    handovers = getattr(crew, "log", None)
    if handovers is None or not sha256:
        return False
    world_id = str(world_id).lower()
    entry = (getattr(handovers, "worlds", None) or {}).get(world_id) or {}
    return entry.get("sha256") == sha256 and any(step.get("step") == "confirmed" for step in handovers.steps(world_id))


# Whose PC has it -------------------------------------------------------------------------------------------
class Owners:
    """Which PCs belong to this account, as devices/list said: ``pcs``, the ids of all the others of this account
    (removed ones too), or None while that isn't known. Read off the UI thread, used on both."""

    def __init__(self):
        self.pcs, self._of, self._at = None, None, 0.0

    def read(self, social, fresh=False):
        account = _account(social)
        if (self.pcs is not None and self._of == account and not fresh
                and time.monotonic() - self._at < PCS_FRESH):
            return self.pcs
        pcs = None
        try:
            items = social.client.parity("devices/list", {})["devices"]
            if (account == _account(social) and isinstance(items, list)
                    and sum(item.get("isThisDevice") is True for item in items) == 1):   # else it isn't a whole answer
                pcs = frozenset(str(item["deviceId"]).lower() for item in items if item.get("isThisDevice") is not True)
        except Exception as error:   # noqa: BLE001  not known then
            log.info("The account's PCs couldn't be read: %s", type(error).__name__)
        self.pcs, self._of, self._at = pcs, account, time.monotonic()
        return pcs


def _account(social):
    ask = getattr(social, "account", None)
    return ask() if callable(ask) else None


def owners(crew):
    """The ``Owners`` of this CrewHosting."""
    found = getattr(crew, "owners", None)
    if not isinstance(found, Owners):
        found = Owners()
        try:
            crew.owners = found
        except AttributeError:
            pass
    return found


def _social(crew):
    """The SocialModel while sharever.app can be asked, else None."""
    social = getattr(crew, "social", None)
    return social if getattr(social, "available", False) is True else None


def _rows(crew, world_id, ask):
    """What worlds/snapshots lists for the world now, or None when sharever.app can't be asked. Off the UI thread.
    ``ask``: False asks nothing, True may use an answer of the last ASK_EVERY seconds, "now" never does."""
    social = _social(crew)
    if social is None or not ask:
        return None
    gone = getattr(social, "gone_world", None)
    if callable(gone) and gone(world_id) is True:
        return None   # deleted, or this account isn't in it any more: sharever.app would only say so
    account, now = _account(social), time.monotonic()
    kept = crew.__dict__.setdefault("copies_listed", {})
    last = getattr(getattr(crew, "log", None), "steps", lambda _world: ())(world_id)
    stamp = (account, last[-1] if last else None)   # a step since (a confirm, a new send): ask again
    when, before, rows = kept.get(world_id) or (0.0, None, None)
    if before == stamp and rows is not None and ask != "now" and now - when < ASK_EVERY:
        return rows
    if now - kept.get("", -SITE_REST) < SITE_REST:
        return None
    try:
        rows = social.client.parity("worlds/snapshots", {"worldId": world_id})["snapshots"]
        rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else None
    except Exception as error:   # noqa: BLE001
        log.info("sharever.app couldn't be asked who has a save: %s", type(error).__name__)
        rows = None
        if getattr(error, "status", None) is None:
            kept[""] = time.monotonic()   # no connection: the next worlds don't each wait for it
    if account != _account(social):
        return None
    while len(kept) > 64:
        kept.pop(next(iter(kept)))
    kept[world_id] = (time.monotonic(), stamp, rows)
    return rows


def _available(row):
    """True: the row's PC is still in the world and still has exactly this save. False: it isn't, or hasn't. None:
    sharever.app didn't say."""
    value = row.get("available")
    return value if isinstance(value, bool) else None


def elsewhere(rows, sha256):
    """Whether someone else has exactly this save, from worlds/snapshots ``rows`` (one per PC): True (a PC of another
    account that has it now), False (surely nobody), or None (sharever.app didn't say enough)."""
    held = [(_available(row), _yours(row)) for row in rows or ()
            if str(row.get("sha256") or "").lower() == str(sha256).lower()]
    if (True, False) in held:
        return True
    return False if held and all(there is False or (there, yours) == (True, True) for there, yours in held) else None


def _yours(row):
    """True: the row's PC belongs to this account. False: to someone else. None: sharever.app didn't say."""
    value = row.get(OWNED_BY_YOU)
    return value if isinstance(value, bool) else None


THEIRS, YOURS, SOMEONE, NOBODY = "theirs", "yours", "someone", "nobody"


def whose(rows, sha256, roles=("crew_replica",)):
    """Who has exactly this save, from worlds/snapshots ``rows``: THEIRS (someone else's PC, sharever.app says so),
    SOMEONE (a PC, and nobody said whose; ``roles``: the rows that can't be this PC's own word), YOURS, or NOBODY."""
    rows = [row for row in rows or () if str(row.get("sha256") or "").lower() == str(sha256).lower()
            and _available(row) is not False]   # a PC that left, or lost the save, has nothing to go on from
    if any(_yours(row) is False for row in rows):
        return THEIRS
    if any(_yours(row) is None and row.get("role") in roles for row in rows):
        return SOMEONE
    return YOURS if any(_yours(row) for row in rows) else NOBODY


def crew_copy_now(rows, sha256):
    """Who has exactly this save now besides the PC that made it, from the worlds/snapshots ``rows`` just read:
    (crew, yours) = the ids of the PCs of other accounts that sharever.app still counts as having it ("" for one it
    didn't name), and how many crew copies are on this account's own PCs. None while that can't be said: nothing was
    read, or the save isn't the newest one in the list (it has 10 rows, so an older save's copies may be cut off).

    The same rows count as for ``whose``: a PC that left the world, was removed, or has another save since has
    nothing ("available" false)."""
    if rows is None or not sha256:
        return None
    sha256 = str(sha256).lower()
    last = _last_source(rows)
    if last is None or str(last.get("sha256") or "").lower() != sha256:
        return None
    crew, yours = [], 0
    for row in rows:
        if (row.get("role") != "crew_replica" or str(row.get("sha256") or "").lower() != sha256
                or _available(row) is False):
            continue
        if _yours(row) is True:
            yours += 1
            continue
        device = str(row.get("deviceId") or "").lower()
        if not device or device not in crew:
            crew.append(device)
    return tuple(crew), yours


def confirmation(crew, seed, rows):
    """(a crew PC has the save of this replication.Seed, that PC is surely someone else's), from the worlds/snapshots
    ``rows`` read now. On the UI thread, with what is known of the account's PCs already."""
    found = whose(rows, getattr(seed, "sha256", ""))
    if found == THEIRS:
        return True, True
    if found != SOMEONE:
        return False, False   # nobody has it, or only this account's own PCs
    pcs, to = owners(crew).pcs, [str(device).lower() for device in getattr(seed, "to", ())]
    if not to or pcs is None or any(device in pcs for device in to):
        return True, False
    delivered = getattr(getattr(crew, "sender", None), "_delivered", None)
    if callable(delivered) and delivered(seed):
        return True, True   # the whole save went to the chosen PC, and that one isn't this account's
    return getattr(seed, "state", "") not in ("sending", "sent"), False   # still on its way: wait for that PC


def newest(crew, world_id, ask=True):
    """The one decision for leaving and deleting: a ``Newest``. It reads the disk and may ask sharever.app, so it runs
    off the UI thread (``check``). It never raises, and whatever it can't find out is never "safe". ``ask``: see
    ``_rows``."""
    try:
        world_id = str(uuid.UUID(str(world_id)))
        before = getattr(crew, "copies_listed", {}).get(world_id)
        return _newest_row_first(crew, world_id, _newest(crew, world_id, ask), ask, before)
    except Exception as error:   # noqa: BLE001  not known is never safe
        log.info("A world's newest save couldn't be looked up: %s", type(error).__name__)
        return Newest(UNKNOWN if crew is None else UNREADABLE, CANT_CHECK)   # no mark: which save it is isn't known


def must_go_back(crew, world_id):
    """True when leaving now could lose the world's newest save. Reads the disk."""
    return not newest(crew, world_id).safe


def _mark(*parts):
    return hashlib.sha256(repr(parts).encode("utf-8")).hexdigest()[:32]


def _newest(crew, world_id, ask):
    sender = getattr(crew, "sender", None)
    if crew is None or sender is None:
        return Newest(UNKNOWN, CANT_CHECK)
    if sender.recovered is not True or getattr(sender, "reading", False) is True:
        return Newest(PACKING, READING)
    engine, key = crew.engine, uuid.UUID(world_id).hex
    if getattr(getattr(engine, "run", None), "world", None) == key:
        return Newest(RUNNING, RUNNING_HERE)
    if engine.web_deleted(world_id) is True:
        return Newest(ELSEWHERE)   # deleted for everyone: nobody plays on
    world, latest = engine.worlds.get(key), sender.latest.get(world_id) or {}
    epoch = getattr(world, "managed_epoch", None) or latest.get("hostEpoch")
    store = getattr(crew, "store", None)
    sent = store.newest(world_id) if store is not None else None   # the newest save another PC sent here
    newer = sent is not None and sent["hostEpoch"] > (epoch or 0)
    over = newer or bool(epoch and engine._epoch_retired(world_id, epoch))   # another PC hosts the world now
    own = _made_newest(crew, world_id, key, over, ask)
    if own.state in (NONE, ELSEWHERE):   # nothing made here: at most a copy another PC sent
        if sent is None and own.state == NONE:
            return own
        return _sent_newest(crew, world_id, sent, own, ask)
    if not over:
        return own
    if own.state == BACK:   # the others went on from it
        return _sent_newest(crew, world_id, sent, own, ask) if newer else _went_on(crew, world_id, latest, ask)
    package = own.package
    if not package and own.state in (HERE, UNSENDABLE):
        package = _package_of(sender, world_id, latest.get("sha256"))
        rows = _rows(crew, world_id, ask) or ()
        # Nobody made a newer one, as far as sharever.app lists and as far as this PC was sent: this is it.
        if not newer and (_last_source(rows) or {}).get("sha256") == latest.get("sha256"):
            if elsewhere(rows, latest["sha256"]) is True:
                return Newest(ELSEWHERE, asked=True)
            return replace(own, state=UNSURE, why=ONLY_HERE, mark=_mark(UNSURE, own.save), again=False, package=package,
                           asked=True)
    return replace(own, state=FORKED, why=WENT_ON, mark=_mark(FORKED, own.save or own.mark), again=False, package=package)


def _newest_row_first(crew, world_id, where, ask, before):
    """``where``, unless the newest save sharever.app lists is one this PC doesn't have, on this account's own other PC
    and on nobody else's: whoever has the older one here, a leave would take the newest away from everyone.
    ``before``: sharever.app's answer kept before this look."""
    if where.state not in (*SAFE, UNSURE) or crew.engine.web_deleted(world_id) is True:
        return where
    asked = getattr(crew, "copies_listed", {}).get(world_id) is not before   # in this very look: once will do
    rows = _rows(crew, world_id, True if ask and asked else ask)
    if rows is None:
        return where
    where, last, store = replace(where, asked=True), _last_source(rows), getattr(crew, "store", None)
    here = [save for save in (crew.sender.latest.get(world_id), store.newest(world_id) if store is not None else None)
            if save and save.get("sha256")]
    if not here and where.state == UNSURE:
        return where   # files another PC sent, without their package: they may be that very save
    if last is None or any(last["sha256"] == save["sha256"] or _newer_row(rows, save) is None for save in here):
        return where
    who = whose(rows, last["sha256"], ("source", "replica", "crew_replica"))
    if who != YOURS and (who == THEIRS or _yours(last) is not True or _available(last) is False):
        return where   # someone else's, or nobody said whose it is: as before
    save = _mark("yours", last["sha256"])
    there = any(row.get("sha256") == last["sha256"] and _yours(row) and _available(row) for row in rows)
    return Newest(UNSURE, ON_YOUR_PC, _mark(UNSURE, save), save=save, asked=True, yours=there)


def _went_on(crew, world_id, latest, ask):
    """Others went on from this PC's confirmed save. Safe, unless sharever.app says that nobody else has the save they
    made since, nor this one: then this PC may have the newest one left."""
    rows, sha256 = _rows(crew, world_id, ask), latest.get("sha256")
    last = _last_source(rows or ())
    if last is None or elsewhere(rows, last["sha256"]) is not False or whose(rows, sha256) == THEIRS:
        return Newest(ELSEWHERE, asked=rows is not None)
    save = _mark("save", sha256)
    return Newest(UNSURE, ONLY_HERE if last["sha256"] == sha256 else LAST_LOST, _mark(UNSURE, save), package=_package_of(crew.sender, world_id, sha256), save=save,
                  asked=True)


def _package_of(sender, world_id, sha256):
    path = sender.package_for(world_id, sha256) if sha256 else None
    return (path, sha256) if path is not None else ()


def _sent_newest(crew, world_id, sent, own, ask):
    """The newest save here is one another PC sent (``sent``: its package; ``own``: what this PC's own files say). It
    may be the only one left, so it is safe only while sharever.app lists it on someone else's PC, or a newer one."""
    if sent is None and own.state == ELSEWHERE and not own.files:
        return own
    sha256 = (sent or {}).get("sha256")
    package = ()
    if sent is not None and sent["path"].is_file() and sent["path"].stat().st_size == sent["size"]:
        package = (sent["path"], sha256)
    save = _mark("sent", sha256) if sha256 else own.save

    def unsure(why):
        return Newest(UNSURE, why, _mark(UNSURE, save), own.folder, own.files, own.seq, package=package, save=save,
                      asked=True)

    rows = _rows(crew, world_id, ask)
    if rows is None:
        return unsure(CANT_ASK)
    found = whose(rows, sha256, ("source", "replica", "crew_replica")) if sha256 else NOBODY
    after = _newer_row(rows, sent) if sent is not None else None
    there = elsewhere(rows, after["sha256"]) if after is not None else None
    if found == THEIRS or after is not None and (whose(rows, after["sha256"]) == THEIRS
                                                 or there is None and _yours(after) is not True):
        return Newest(ELSEWHERE, asked=True)
    last = _last_source(rows) or {}
    if not sha256 and _yours(last) is False and _available(last) is not False:
        return Newest(ELSEWHERE, asked=True)   # its package is gone, but someone else's PC has the newest save listed
    if after is not None and _available(after) is False:
        return unsure(LAST_LOST)
    return unsure(ONLY_YOURS if found == YOURS or after is not None else ONLY_COPY)


def _last_source(rows):
    """The worlds/snapshots row of the newest save a host made, or None."""
    return max((row for row in rows if row.get("role") in (None, "source") and isinstance(row.get("hostEpoch"), int)
                and row.get("sha256")), key=lambda row: (row["hostEpoch"], str(row.get("createdAt") or "")), default=None)


def _newer_row(rows, sent):
    """The worlds/snapshots row of a save some host made after ``sent``, or None when none surely is newer."""
    last = _last_source(rows)
    if last is None or last["sha256"] == sent["sha256"]:
        return None
    if last["hostEpoch"] != sent["hostEpoch"]:
        return last if last["hostEpoch"] > sent["hostEpoch"] else None
    known = [str(row.get("createdAt") or "") for row in rows if row.get("sha256") == sent["sha256"]]
    return last if known and max(known) < str(last.get("createdAt") or "") else None


def _made_newest(crew, world_id, key, over, ask):
    """The same for the saves made on this PC alone: ELSEWHERE when its newest files are ones another PC sent (their
    files with it). ``over``: another PC hosts the world now, so only what was confirmed before counts."""
    sender, engine = crew.sender, crew.engine
    from . import world_saves
    world, listed = engine.worlds.get(key), True
    unlisted = 0   # the highest seq of saves here that no listed world owns
    if world is None:
        listed = False
        world, unlisted, left = _unlisted(crew, key)
    latest = sender.latest.get(world_id)
    epoch = getattr(world, "managed_epoch", None) or (latest or {}).get("hostEpoch")
    packed = sender.packed.get(world_id) or (0, 0)
    packages = _packages(Path(sender.folder) / world_id)
    if world is None and unlisted:
        return Newest(UNREADABLE, NOT_LISTED, _mark(UNREADABLE, unlisted, packed))

    items = world_saves.snapshots(world) if world is not None else []
    top = world_saves.newest_folder(world_saves.root(world)) if world is not None else 0
    last = items[-1] if items else None
    sha256 = (latest or {}).get("sha256")

    def found(state, why, *extra, source=None, **more):
        folder, files = source or (None, ())
        save = _mark("save", epoch, top, None if top else sha256, *extra)
        mark = _mark(WHOLE, save) if state in WHOLE else _mark(state, epoch, top, packed, sha256, packages, *extra)
        return Newest(state, why, mark, folder, tuple(files), getattr(last, "seq", 0), save=save, **more)

    if top > getattr(last, "seq", 0):
        return found(UNREADABLE, CANT_READ)   # a newer copy is there and can't be read: never an older one instead
    if last is not None and last.held:
        return found(HELD, LOOKS_DAMAGED, source=(last.path, last.files))
    if listed:
        live = _uncopied(world, items)
        if live:   # ARK's own files hold more than any copy (the server closed by itself, or no copy could be made)
            since = sender.wanted.get(world_id)
            if world_id in sender.finals and (since is None or sender.now() - since <= STOP_SETTLES):
                return found(PACKING, STILL_PACKING, live, again=True)   # Save and stop copies it right now
            return found(UNPACKED, NOT_COPIED, live, source=(world.directory, live))
        if last is None and world.has_verified_save:
            return found(UNREADABLE, CANT_FIND)   # it has one, and nothing of it is here (its drive is gone)
    if last is not None:
        own = (last.path, last.files)
        if (listed or left == REMOVED) and _received(world, items):   # another PC sent it, and nobody played on since
            return found(ELSEWHERE, "", source=own)
        if not listed and left == NOT_LISTED:   # whose they are isn't known, so a package here says nothing about them
            return found(UNPACKED, left, source=own)
        needed = (world.managed_epoch or 0, last.seq)
        have = packed if world.managed_epoch is not None else (0, packed[1])
        if have < needed or sha256 is None:
            if not listed:
                return found(UNPACKED, left, source=own)
            if world.managed_epoch is None:
                return found(UNPACKED, NOT_COPIED, source=own)
            return _packing(engine, sender, world_id, found, own)
    if listed and world.key in sender.held:
        return _packing(engine, sender, world_id, found, None)   # cleared just now: packed at the next round
    if not listed and latest is None and world_id in sender.finals:
        return found(UNREADABLE, CANT_FIND)   # it ran here, and nothing of it is here anymore

    # Its package: the exact save a crew PC gets
    if latest is None:
        if packages:
            return found(UNREADABLE, CANT_READ)
        return found(UNREADABLE, CANT_FIND) if _made_here(crew, world_id) else Newest(NONE)
    if any(package[:2] > packed for package in packages):
        return found(UNREADABLE, CANT_READ)
    # The save's own files, for when its package is damaged. An older save's never stand in for it.
    own = (last.path, last.files) if last is not None and packed[1] == last.seq else None
    if over and (_confirmed_once(crew, world_id, sha256)
                 or whose(_rows(crew, world_id, ask), sha256) in (THEIRS, SOMEONE)):
        return Newest(BACK, "", _mark(BACK, sha256))
    if not over and crew_has(crew, world_id, sha256):
        rows = _rows(crew, world_id, ask)
        who = None if rows is None else whose(rows, sha256)
        if who == THEIRS or who == SOMEONE and _surely_theirs(crew, world_id, sha256, latest, ask):
            return Newest(BACK, "", _mark(BACK, sha256), asked=True)
        if who in (None, SOMEONE):
            return found(UNSURE, CANT_ASK if who is None else CANT_TELL, source=own, asked=True,
                         package=_package_of(sender, world_id, sha256))
        # only another PC of this account has it, or nobody anymore: it goes back like one never sent
    if sender.package_for(world_id, sha256) is None:
        if last is not None and listed and world.managed_epoch is not None:
            return _packing(engine, sender, world_id, found, (last.path, last.files))
        return found(UNREADABLE, PACK_GONE, source=own)
    if getattr(sender, "transport", None) is None:
        return found(UNSENDABLE, CANT_SEND)
    return found(HERE, "", source=own)


def _confirmed_once(crew, world_id, sha256):
    """True when another PC ever confirmed exactly this save of this PC."""
    kept = (getattr(getattr(crew, "log", None), "confirmed", None) or {}).get(world_id) or {}
    return crew_has(crew, world_id, sha256) or bool(sha256) and kept.get("sha256") == sha256


def _surely_theirs(crew, world_id, sha256, latest, ask):
    """A PC reported having this save, made here, and sharever.app doesn't say whose PC it is. True when it can only
    be someone else's: it went to a chosen PC that isn't this account's, or the account has no other PC."""
    kept = (getattr(getattr(crew, "log", None), "confirmed", None) or {}).get(world_id) or {}
    if kept.get("sha256") == sha256 and kept.get("theirs") is True:
        return True
    store = getattr(crew, "store", None)
    if store is not None and store.matching(world_id, sha256, latest.get("sizeBytes")) is not None:
        return False   # it came back here once: the report may be this PC's own
    return owners(crew).read(_social(crew), fresh=ask == "now") == frozenset()


def _made_here(crew, world_id):
    """Whether this PC once saved or packed the world and no crew PC confirmed a save of it (its handover log)."""
    kept = getattr(crew, "log", None)
    if kept is None:
        return False
    steps = {step.get("step") for step in kept.steps(world_id)}
    return bool(steps & {"saved", "packaged"}) and "confirmed" not in steps


def _received(world, items):
    """True when the newest copy of a world that never started here since is one another PC sent (a "handoff"), or
    the same files kept again when the world was deleted from this PC."""
    def held(item):
        return {(name.casefold(), sha256) for name, _size, sha256, _mtime in item.files}
    return world.managed_epoch is None and any(item.reason == "handoff" and held(item) == held(items[-1])
                                               for item in items)


def _taken_over(engine, world_id, epoch):
    """True when another PC hosts the world now (this PC's epoch is over), or sharever.app deleted it."""
    return bool((epoch and engine._epoch_retired(world_id, epoch)) or engine.web_deleted(world_id) is True)


def _packing(engine, sender, world_id, found, own):
    """The newest save has no package yet: it is on its way, or it can't be packed (``own``: its own files)."""
    failed = sender.pack_failed.get(world_id)
    if failed:
        return found(UNPACKED, f"Connect couldn’t get the newest save ready to send. {failed}", source=own, again=True)
    if getattr(engine, "run", None) is not None:
        return found(PACKING, PACK_LATER, source=own, again=True)
    since = sender.wanted.get(world_id)
    if since is not None and sender.now() - since > PACK_PATIENCE:
        return found(UNPACKED, PACK_SLOW, source=own, again=True)
    return found(PACKING, STILL_PACKING, source=own, again=True)


def _packages(folder):
    """((host epoch, seq, name, size), ...) of the packages in ``folder``; an odd name counts as (-1, -1)."""
    from .world_handoff import SUFFIX
    if not folder.is_dir():
        return ()
    out = []
    for item in folder.iterdir():
        if not item.name.endswith(SUFFIX) or not item.is_file():
            continue
        try:
            _world, epoch, seq = item.name[:-len(SUFFIX)].rsplit("-", 2)
            rank = (int(epoch.removeprefix("e")), int(seq.removeprefix("s")))
        except ValueError:
            rank = (-1, -1)
        out.append((*rank, item.name, item.stat().st_size))
    return tuple(sorted(out))


def _unlisted(crew, key):
    """(the World or None, highest seq, why it can't go back) of saves this PC still has of a world it doesn't list:
    deleted here (Recently deleted), or left from an earlier installation. Seq 0 when there are none."""
    from . import world_saves
    from .ark_worlds import MAPS, World, read_record
    install = getattr(crew, "install", None)
    root = install() if callable(install) else None
    if root is None:
        return None, 0, ""
    folder = Path(root) / "worlds" / key
    top = world_saves.newest_folder(folder / "snapshots")
    if not top:
        return None, 0, ""
    try:
        note = read_record(folder / "deleted.json")
        if isinstance(note, dict):
            world = World.read(note["world"])
            if world.key == key and Path(world.install) == Path(root):
                return world, top, REMOVED
        newest_one = max((item for item in (folder / "snapshots").iterdir() if item.name.startswith(f"{top:06d}-")
                          and not item.name.endswith(".partial")), key=lambda item: item.name)
        made = json.loads((newest_one / world_saves.MANIFEST).read_text(encoding="utf-8"))
        if made.get("map") in MAPS:
            return World(key, made["map"], "World", str(root), studio=True), top, NOT_LISTED
    except Exception as error:   # noqa: BLE001  they are here, and that is all that is known
        log.info("Saves of a world Connect doesn't list couldn't be read: %s", type(error).__name__)
    return None, top, NOT_LISTED


_LIVE = {}   # (folder, its files' names, sizes and times) -> ((name, size, sha256, mtime), ...)


def _uncopied(world, items):
    """ARK's own save files of a stopped world, as ((name, size, sha256, mtime), ...), when no copy in ``items`` holds
    them: a newer save than any copy (the server closed by itself, or no copy could be made). Else ()."""
    from . import world_saves
    from .ark_worlds import current_map_file
    if not world.directory.is_dir():
        return ()
    stamp = tuple(entry for entry in world_saves.live_files(world) if entry[1] > 0)
    if current_map_file(world, stamp) is None or any(item.source_matches(stamp) for item in items):
        return ()
    key = (str(world.directory), stamp)
    files = _LIVE.get(key)
    if files is None:
        files = tuple((name, size, _digest(world.directory / name)[0], mtime) for name, size, mtime, _inode in stamp)
        while len(_LIVE) >= 8:
            _LIVE.pop(next(iter(_LIVE)), None)
        _LIVE[key] = files
    held = {(name.casefold(), sha256) for name, _size, sha256, _mtime in files}
    if any({(name.casefold(), sha256) for name, _size, sha256, _mtime in item.files} == held for item in items):
        return ()
    return files


# Looking it up off the UI thread --------------------------------------------------------------------------
def _known(crew, world_ids):
    """What the answer rests on besides the disk. It is compared when the answer arrives: one that was overtaken
    meanwhile is never used."""
    sender, engine = getattr(crew, "sender", None), getattr(crew, "engine", None)
    if sender is None or engine is None:
        return None
    worlds = getattr(engine, "worlds", None) or {}
    out = [sender.recovered, getattr(sender, "reading", False), getattr(getattr(engine, "run", None), "world", None)]
    for world_id in world_ids:
        key = str(world_id).replace("-", "")
        world, latest = worlds.get(key), sender.latest.get(world_id) or {}
        epoch = getattr(world, "managed_epoch", None) or latest.get("hostEpoch")
        out.append((world_id, latest.get("sha256"), sender.packed.get(world_id), key in sender.held,
                    world_id in sender.finals, epoch, _taken_over(engine, world_id, epoch)))
    return out


def check(crew, world_ids, then, tries=3, ask=True):
    """``then({world id: Newest})`` on the UI thread, for every one of ``world_ids``. The disk is read off the UI
    thread; an answer overtaken by a new save, a new package or a start is looked up again. A newest save that
    isn't packed yet is queued for packing (replication.ReplicaSender.want). ``ask``: "now" right before a leave goes
    out, so sharever.app is asked again (``_rows``)."""
    world_ids = tuple(dict.fromkeys(str(world_id).lower() for world_id in world_ids))
    spawn = getattr(crew, "spawn", None)
    if crew is None or not callable(spawn):
        then({world_id: Newest(UNKNOWN, CANT_CHECK) for world_id in world_ids})
        return
    try:
        before = _known(crew, world_ids)
    except Exception:   # noqa: BLE001  what can't be compared is never trusted
        before = None

    def done(found, error):
        try:
            after = _known(crew, world_ids)
        except Exception:   # noqa: BLE001
            after = None
        if error is not None or found is None:
            found = {world_id: Newest(UNREADABLE, CANT_CHECK) for world_id in world_ids}
        elif before is None:
            found = {world_id: Newest(UNKNOWN if getattr(crew, "sender", None) is None else UNREADABLE, CANT_CHECK)
                     for world_id in world_ids}
        elif before != after:
            if tries > 1:
                check(crew, world_ids, then, tries - 1, ask)
                return
            found = {world_id: Newest(PACKING, READING) for world_id in world_ids}
        for world_id, where in found.items():
            if where.again:
                try:
                    crew.sender.want(world_id, again=True)
                except Exception:   # noqa: BLE001  it stays "not packed", and the leave stays waiting
                    log.exception("A save couldn't be queued for packing")
        then(found)

    spawn(lambda: {world_id: newest(crew, world_id, ask) for world_id in world_ids}, done)


def check_soon(crew, world_ids, then, later, ask="now"):
    """``check``, with an end: a drive or a connection that never answers counts as "can't be checked" once ``later``
    (a callable that runs its argument after a while) says so. ``then`` is called once."""
    told = []

    def tell(found):
        if not told:
            told.append(True)
            then(found)

    check(crew, world_ids, tell, ask=ask)
    if not told:
        later(lambda: tell({str(world_id).lower(): Newest(UNREADABLE, CANT_CHECK) for world_id in world_ids}))


def _when(text):
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=timezone.utc)


def crew_copy_words(crew, world_id):
    """How far behind the newest save anyone else has is ("The crew’s copy is 40 minutes older."), or "" when that
    isn't surely known. May ask sharever.app: off the UI thread."""
    rows, store = _rows(crew, str(world_id).lower(), True), getattr(crew, "store", None)
    if not rows:
        return ""
    made = {}   # save -> when it was made: its host's own row says it first
    for row in rows:
        at, sha256 = _when(row.get("createdAt")), str(row.get("sha256") or "").lower()
        if at is not None and sha256:
            made[sha256] = min(at, made.get(sha256, at))
    here = [(made.get(save["sha256"]) or _when(save.get("savedAt")), save["sha256"]) for save in (
        crew.sender.latest.get(world_id), store.newest(world_id) if store is not None else None)
        if save and save.get("sha256")]
    here = max((item for item in here if item[0] is not None), default=None)
    held = [row for row in rows if _available(row) is not False]
    if here is None or any(_yours(row) is None for row in held):
        return ""
    theirs = [made.get(str(row.get("sha256") or "").lower()) for row in held if _yours(row) is False]
    if not theirs:
        return "Sharever lists no copy of it with anyone else."
    if None in theirs:
        return ""
    minutes = int((here[0] - max(theirs)).total_seconds() // 60)
    if minutes < 1:
        return ""
    count, unit = ((minutes, "minute") if minutes < 60 else (minutes // 60, "hour") if minutes < 2880
                   else (minutes // 1440, "day"))
    return f"The newest copy anyone else has is {count} {unit}{'' if count == 1 else 's'} older."


# Who can take the save ---------------------------------------------------------------------------------
def choices(members, own=None):
    """The PCs to offer, from HandoverTransport.members: connected ones that may host, by name. Never this account's
    own ones: ``own`` holds their ids (None: not known), and a member may say so itself ("yours")."""
    out = [m for m in members or () if m.get("connected") and m.get("mayHost") is not False and m.get("deviceId")
           and m.get("yours") is not True
           and (m.get("yours") is False or str(m["deviceId"]).lower() not in (own or ()))]
    return sorted(out, key=lambda m: (m.get("name") or "").lower())


def running_here(crew, world_id):
    """True while the world runs on this PC: its newest save isn't written yet."""
    from . import save_tools
    try:
        return bool(save_tools.running_here(getattr(crew, "engine", None), world_id))
    except (TypeError, ValueError, AttributeError):
        return False


def look(crew, world_id, then, alive=lambda: True):
    """Find the PCs connected to the world's network that can take its save, off the UI thread.
    ``then(found)``: the list (empty with nobody online), or None when Sharever Network couldn't be reached."""
    sender = getattr(crew, "sender", None)
    transport = getattr(sender, "transport", None)
    spawn = getattr(crew, "spawn", None)
    if transport is None or spawn is None:
        then(None)
        return
    world_id = str(world_id).lower()

    def work():
        opened = getattr(transport, "open_world", None)
        if callable(opened) and opened(world_id) is False:
            return None
        ready = getattr(transport, "wait_ready", None)
        if callable(ready) and ready(world_id, timeout=30, cancelled=lambda: not alive()) != "ready":
            return None
        members = getattr(transport, "members", None)
        social = _social(crew)
        own = owners(crew).read(social) if social is not None else None
        return choices(members(world_id), own) if callable(members) else []

    def done(members, error):
        closed = getattr(transport, "close_world", None)
        if callable(closed):
            try:
                closed(world_id)   # stays joined a few minutes: the send reuses it
            except Exception:   # noqa: BLE001
                pass
        then(None if error is not None or members is None else members)

    spawn(work, done)


# The checked send ---------------------------------------------------------------------------------------
def start_send(crew, world_id, members=()):
    """Send this PC's newest save of the world to ``members`` (the PCs ``look`` found). "" when it started
    (or one is under way already), else why it couldn't, in plain words."""
    sender = getattr(crew, "sender", None)
    if sender is None or not callable(getattr(sender, "send_to", None)):
        return NO_NETWORK
    world_id = str(world_id).lower()
    sending = getattr(sender, "sending", None)
    if callable(sending) and sending(world_id) is not None:
        return ""
    devices = tuple(m["deviceId"] for m in members if m.get("deviceId"))
    names = tuple(m.get("name") or "" for m in members if m.get("deviceId"))
    return sender.send_to(world_id, devices, names) or ""


def send_progress(crew, world_id):
    """("confirmed" | "sending" | "sent" | "failed" | "stopped", why) of a send under way. "confirmed" only when the
    handover log says a crew PC checked exactly this save (its SHA-256) and sharever.app lists that copy. A package
    that went away meanwhile is "stopped", never "confirmed". Reads no disk."""
    world_id = str(world_id).lower()
    sender = getattr(crew, "sender", None)
    sha256 = ((getattr(sender, "latest", None) or {}).get(world_id) or {}).get("sha256")
    if not sha256:
        return "stopped", SEND_STOPPED
    if crew_has(crew, world_id, sha256):
        return "confirmed", ""
    state_of = getattr(sender, "copy_state", None)
    if not callable(state_of):
        return "stopped", SEND_STOPPED
    try:
        state, text = state_of(world_id)
    except Exception:   # noqa: BLE001  unsure: keep waiting, never count it as received
        return "sending", ""
    if state == "failed":
        return "failed", text or SEND_FAILED
    if state in ("sending", "sent"):
        return state, ""
    return "stopped", SEND_STOPPED


def transferring(crew, world_id):
    """True while a crew PC fetches the save from this PC: a slow connection isn't a failed send."""
    ask = getattr(getattr(crew, "sender", None), "transferring", None)
    try:
        return callable(ask) and ask(str(world_id).lower()) is True
    except Exception:   # noqa: BLE001
        return False


# Keep a copy ----------------------------------------------------------------------------------------------
class CopyFailed(Exception):
    """The copy wasn't kept. The message is for the player."""


def safe_name(name):
    words = "".join(ch for ch in str(name or "") if ch.isalnum() or ch in " -_").strip()
    return " ".join(words.split())[:60] or "World"


def _digest(path):
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as source:
        while block := source.read(_CHUNK):
            size += len(block)
            digest.update(block)
    return digest.hexdigest(), size


def keep_copy(crew, world_id, name, folder, known=None):
    """Copy this PC's newest save of the world into ``folder`` as one zip with the save files: its package, exactly
    as it would be sent, or (a save that can't be packed) its own files. The copy is read back and checked before it
    gets its name. Never an older save: a newer one made meanwhile keeps no copy.
    ``known``: the Newest the player was told about; it may rest on sharever.app's answer, which isn't asked for again
    here. Returns its path; raises CopyFailed. Runs off the UI thread."""
    world_id = str(world_id).lower()
    where = newest(crew, world_id, ask=False)   # whoever has it: this one is copied
    if known is not None and known.can_copy and where.state != RUNNING:
        where = known
    if where.state == RUNNING or where.state == PACKING and not where.files:
        raise CopyFailed(where.why)
    if not where.can_copy and where.state != BACK:
        raise CopyFailed("Connect can’t read the newest save on this PC, so there’s nothing to copy.")
    folder = Path(folder)
    staged = None
    try:
        if not folder.is_dir():
            raise CopyFailed("That folder isn’t there any more. Pick another one.")
        own_files = where.state == PACKING or where.stuck and where.state != UNSENDABLE and not where.package
        if not own_files:
            sha256 = ((getattr(crew.sender, "latest", None) or {}).get(world_id) or {}).get("sha256")
            source, sha256 = where.package or (crew.sender.package_for(world_id, sha256) if sha256 else None, sha256)
            if where.files and (source is None or not Path(source).is_file()):
                own_files = True   # its package is gone: the save's own files, each with its own check
        if not own_files:
            if source is None:
                raise CopyFailed("There’s no save of this world on this PC to copy.")
            size = Path(source).stat().st_size
            _room(folder, size)
            staged = folder / f"{safe_name(name)} save {sha256[:8]}.zip.part"
            digest = hashlib.sha256()
            with open(source, "rb") as reader, open(staged, "wb") as writer:
                while block := reader.read(_CHUNK):
                    digest.update(block)
                    writer.write(block)
                writer.flush()
                os.fsync(writer.fileno())
            if digest.hexdigest() != sha256:
                if not where.files:
                    raise CopyFailed("The save on this PC didn’t pass its check, so no copy was kept.")
                staged.unlink()
                own_files = True   # its package is damaged: the save's own files, each with its own check
            elif _digest(staged) != (sha256, size):
                raise CopyFailed("The copy didn’t pass its check. Try again, or pick another folder.")
        if own_files:
            _room(folder, sum(entry[1] for entry in where.files))
            staged = folder / f"{safe_name(name)} save {uuid.uuid4().hex[:8]}.zip.part"
            sha256 = _zip_files(where, staged)
        after = newest(crew, world_id, ask=False)
        if not after.safe and after.save != where.save:
            raise CopyFailed("The world was saved again meanwhile. Keep a copy of the new save instead.")
        target = folder / f"{safe_name(name)} save {sha256[:8]}.zip"
        os.replace(staged, target)
        staged = None
        return target
    except (OSError, zipfile.BadZipFile) as error:
        log.info("A copy of a save couldn’t be kept: %s", type(error).__name__)
        raise CopyFailed("Connect couldn’t write to that folder. Pick another one.") from error
    finally:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass


def _room(folder, size):
    if shutil.disk_usage(folder).free < size + 32 * 1024**2:
        raise CopyFailed("There isn’t enough free space in that folder. Pick another one.")


def _zip_files(where, target):
    """The save's own files (``where.files``) as one zip, each checked against its SHA-256 while it is read and again
    from the zip. Returns the zip's SHA-256."""
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for name, _size, sha256, _mtime in where.files:
            digest = hashlib.sha256()
            try:
                reader = open(where.folder / name, "rb")
            except OSError as error:
                raise CopyFailed("Connect can’t read the newest save on this PC, so no copy was kept.") from error
            with reader, archive.open(f"saves/{name}", "w", force_zip64=True) as writer:
                while block := reader.read(_CHUNK):
                    digest.update(block)
                    writer.write(block)
            if digest.hexdigest() != sha256:
                raise CopyFailed("The save on this PC didn’t pass its check, so no copy was kept.")
    with open(target, "rb+") as written:
        os.fsync(written.fileno())
    with zipfile.ZipFile(target) as archive:
        for name, _size, sha256, _mtime in where.files:
            digest = hashlib.sha256()
            with archive.open(f"saves/{name}") as reader:
                while block := reader.read(_CHUNK):
                    digest.update(block)
            if digest.hexdigest() != sha256:
                raise CopyFailed("The copy didn’t pass its check. Try again, or pick another folder.")
    return _digest(target)[0]


# Leaves that wait for the save ------------------------------------------------------------------------------
def worlds_gone(social, world_ids):
    """The ones of ``world_ids`` this account surely isn't in anymore: sharever.app doesn't list them, and says so when
    asked for each. Nothing without a clear answer. Off the UI thread."""
    if getattr(social, "available", False) is not True:
        return frozenset()
    account, gone = _account(social), set()
    try:
        listed = {str(world.get("worldId")).lower() for world in social.client.parity("worlds/list", {})["worlds"]}
    except Exception:   # noqa: BLE001
        return frozenset()
    for world_id in world_ids:
        if world_id in listed:
            continue
        try:
            social.client.parity("worlds/get", {"worldId": world_id})
        except Exception as error:   # noqa: BLE001
            if (getattr(error, "code", None), getattr(error, "status", None)) in (("not_found", 404), ("forbidden", 403)):
                gone.add(world_id)
    return frozenset(gone) if account is not None and account == _account(social) else frozenset()


STUCK_LINE = "Leaving · the newest save can’t go back"
LEAVING_LINE = "Leaving this crew"
LONG_WHY = "No crew PC could take the save so far. Connect keeps trying."
CONFIRM_LINE = "Leaving · confirm it again"
CONFIRM_WHY = "Connect doesn’t know which account asked for this. Choose Stay or leave."
CHOOSE = "Choose Stay or leave."
LIST_UNKNOWN = "Waiting for the crew’s list of worlds from Sharever."
GONE = ("It’s gone, or you’re not in it any more, so there’s nothing left to leave.")
REFUSED = "Sharever didn’t accept that, so you’re still in. Try again."
NOT_LISTED_CREW = "You’re not in this crew any more, so there’s nothing left to leave."
FOR_GOOD = {"not_found": GONE, "forbidden": REFUSED, "invalid_request": REFUSED}   # asking again changes nothing


def leave_key(kind, ident, account=""):
    """One leave per world or crew, and per account of this PC."""
    return f"{kind}:{str(ident).lower()}" + (f"@{account}" if account else "")


def waiting_text(entry):
    """What the world shows while its leave waits: who the save goes back to."""
    owner = (entry.get("owner") or "").strip()
    if entry.get("kind") == "crew" or not owner:
        return "Leaving · the save goes back when a crew PC is online"
    return f"Leaving · the save goes back when {owner} or a crew PC is online"


def world_key(value):
    """``value`` as a sharever.app world or crew id, or None when it isn't one."""
    try:
        return str(uuid.UUID(value.strip())) if isinstance(value, str) else None
    except ValueError:
        return None


def _inline(work, done):
    try:
        result, error = work(), None
    except Exception as failure:   # noqa: BLE001
        result, error = None, failure
    done(result, error)


class PendingLeaves:
    """The leaves that wait until this PC's newest save is back with the crew.

    ``crew``: a callable giving the CrewHosting (or None while hosting isn't up). ``call(path, body, then)``:
    one sharever.app call, ``then(reply, error, code)`` on the UI thread; False when it couldn't be asked.
    ``account``: a callable giving the key of the account signed in now (None: nobody). A leave belongs to the
    account that asked for it: another account neither sees it nor leaves with it. Signing in gives this PC a new key
    every time, so a leave of an earlier sign-in can never go out: it is forgotten, and ``on_forgotten()`` says so
    without naming anything. ``crews``: a callable giving the
    account's crews as sharever.app lists them now, or None while that list isn't known. ``spawn(work, done)``: runs
    ``work`` off the UI thread and ``done(result, error)`` on it; it writes the list (default: at once). ``gone(ids)``:
    the worlds of ``ids`` the account surely isn't in anymore (``worlds_gone``); it runs off the UI thread.

    Everything here runs on the UI thread. ``tick`` reads and writes no disk itself: the saves are looked up through
    ``check``, off the UI thread, and an answer that was overtaken meanwhile is never used."""

    def __init__(self, path, crew, call, *, now=time.monotonic, on_change=None, on_left=None, on_dropped=None,
                 account=lambda: None, crews=lambda: None, spawn=_inline, look=look, gone=None, on_forgotten=None,
                 clock=time.time):
        self.path = Path(path) if path is not None else None
        self.crew, self.call, self.now = crew, call, now
        self.on_change, self.on_left, self.on_dropped = on_change, on_left, on_dropped
        self.account, self.crews, self.spawn, self.look = account, crews, spawn, look
        self.gone, self.on_forgotten, self.clock = gone, on_forgotten, clock
        self.entries = {}   # key -> what is kept on disk
        self.live = {}      # key -> this run's state of it (never kept: a restart starts from "waiting")
        self.closed = False
        self._lock = threading.Lock()
        self._asked = self._written = 0   # lists asked to be written; the newest one that is on disk (UI thread)
        self._on_disk = 0                 # the same, inside the lock
        self._writing = False
        self._write_at = 0.0
        self._thens = []                  # [list number, then(ok), told that it failed]
        self._load()

    # On disk
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return
        items = data.get("leaves") if isinstance(data, dict) and data.get("version") == 1 else None
        for item in items if isinstance(items, list) else ():
            entry = self._clean(item)
            if entry is None:
                log.warning("A waiting leave couldn't be read, so it was dropped: nothing is left")
            elif len(self.entries) < ENTRIES_KEPT:
                self.entries[self._key(entry)] = entry

    @staticmethod
    def _key(entry):
        return leave_key(entry["kind"], entry["id"], entry["account"])

    @staticmethod
    def _clean(item):
        """The entry as it can be trusted, or None: a leave that isn't whole is dropped, so the player stays."""
        if not isinstance(item, dict) or item.get("kind") not in ("world", "crew"):
            return None
        ident, listed = world_key(item.get("id")), item.get("worlds")
        if ident is None or not isinstance(listed, list):
            return None
        worlds = []
        for world in listed:
            world_id = world_key(world.get("worldId")) if isinstance(world, dict) else None
            if world_id is None:
                return None
            worlds.append({"worldId": world_id, "name": str(world.get("name") or "")[:120]})
        account, accepted = item.get("account"), item.get("accepted")
        return {**({"without": True} if item.get("without") is True else {}),
                "kind": item["kind"], "id": ident, "name": str(item.get("name") or "")[:120],
                "owner": str(item.get("owner") or "")[:120], "worlds": worlds,
                "account": account if isinstance(account, str) else "",
                "accepted": {w: mark for w, mark in accepted.items() if isinstance(mark, str) and mark}
                if isinstance(accepted, dict) else {},
                "at": item.get("at") if isinstance(item.get("at"), (int, float)) else 0}

    def _save(self, then=None):
        """Write the list as it is now. ``then(True)`` once it is on disk; ``then(False)`` first when a try failed
        (it is tried again in ``tick`` and at close)."""
        self._asked += 1
        if then is not None:
            self._thens.append([self._asked, then, False])
        self._write()

    def _text(self):
        return json.dumps({"version": 1, "leaves": list(self.entries.values())})

    @property
    def unwritten(self):
        """True while the list on disk isn't the one here."""
        return self._written < self._asked

    def _write(self):
        if self.path is None:
            self._wrote(self._asked, True)
            return
        if self._writing:
            return   # the newest list goes right after it
        asked, text = self._asked, self._text()
        self._writing = True

        def done(_result, error):
            self._writing = False
            self._wrote(asked, error is None)

        self.spawn(lambda: self._put(asked, text), done)

    def _put(self, asked, text):
        with self._lock:
            self._put_locked(asked, text)

    def _put_locked(self, asked, text):
        if asked < self._on_disk:
            return   # a newer list is on disk already
        self.path.parent.mkdir(parents=True, exist_ok=True)
        staged = self.path.with_name(self.path.name + ".tmp")
        with open(staged, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(staged, self.path)   # one step: the old list or the new one, never half
        self._on_disk = asked

    def _wrote(self, asked, ok):
        if ok:
            self._written = max(self._written, asked)
        else:
            log.warning("The waiting leaves couldn't be written; Connect tries again")
            self._write_at = self.now() + WRITE_EVERY
        told = []
        for item in list(self._thens):
            if item[0] <= self._written:
                self._thens.remove(item)
                told.append((item[1], True))
            elif not ok and item[0] <= asked and not item[2]:
                item[2] = True
                told.append((item[1], False))
        for then, kept in told:
            try:
                then(kept)
            except Exception:   # noqa: BLE001
                log.exception("A page couldn't show whether a choice was kept")
        if ok and self.unwritten and not self.closed:
            self._write()

    def close(self, wait=2.0):
        """Connect closes: no leave goes out anymore, and a list that isn't on disk yet is written now, waiting at
        most ``wait`` seconds for a write under way."""
        self.closed = True
        if self.path is None or not self.unwritten or not self._lock.acquire(timeout=wait):
            return not self.unwritten
        try:
            self._put_locked(self._asked, self._text())
            self._written = self._asked
        except OSError as error:
            log.warning("The waiting leaves couldn't be written at close: %s", type(error).__name__)
        finally:
            self._lock.release()
        return not self.unwritten

    # What waits
    def _fresh(self):
        return {"state": "waiting", "next": 0.0, "tries": 0, "error": "", "world": None, "since": 0.0, "stuck": "",
                "late": False, "check": None, "once": {}, "sure": False, "gone_at": 0.0}

    def _changed(self):
        if callable(self.on_change):
            try:
                self.on_change()
            except Exception:   # noqa: BLE001  a page that can't redraw never stops a leave
                log.exception("A page couldn’t show a waiting leave")

    def _mine(self, entry):
        """This leave belongs to the account signed in now."""
        return bool(entry["account"]) and entry["account"] == self.account()

    def _seen(self, entry):
        """This account may see it: its own, or one that names no account."""
        return not entry["account"] or self._mine(entry)

    def add(self, kind, ident, name, owner, worlds, accepted=None):
        """Keep a leave until the saves of ``worlds`` ([(worldId, name)]) are back. ``accepted``: {world id: mark}
        of the saves the player chose to leave without. Returns its key."""
        entry = {"kind": kind, "id": str(ident).lower(), "name": str(name or ""), "owner": str(owner or ""),
                 "worlds": [{"worldId": str(w).lower(), "name": str(n or "")} for w, n in worlds],
                 "account": self.account() or "",
                 "accepted": {str(w).lower(): mark for w, mark in (accepted or {}).items() if mark}, "at": self.clock()}
        key = self._key(entry)
        self.entries.pop(key, None)
        while len(self.entries) >= ENTRIES_KEPT:   # the oldest goes: that account just stays in
            oldest = next(iter(self.entries))
            self.entries.pop(oldest)
            self.live.pop(oldest, None)
        self.entries[key] = entry
        self.live[key] = self._fresh()
        self._save()
        self._changed()
        return key

    def cancel(self, key, then=None):
        """"Stay in the world": forget the leave. False when it is gone, or is being sent to sharever.app
        right now. A send under way goes on: the crew gets the save either way. ``then(ok)``: whether the choice is
        on disk; until it is, a restart could bring the leave back."""
        if key not in self.entries or (self.live.get(key) or {}).get("state") == "leaving":
            return False
        self.entries.pop(key, None)
        self.live.pop(key, None)
        self._save(then)
        self._changed()
        return True

    def confirm(self, key):
        """The player confirmed a leave that names no account: it belongs to the one signed in now."""
        entry, account = self.entries.get(key), self.account()
        if entry is None or entry["account"] or not account:
            return False
        self.entries.pop(key)
        self.live.pop(key, None)
        entry = {**entry, "account": account, "accepted": {}}
        self.entries[self._key(entry)] = entry
        self._save()
        self._changed()
        return True

    def leave_without(self, key, accepted):
        """The player chose to leave without the saves in ``accepted`` ({world id: Newest}). It holds for exactly
        those saves (``Newest.same``). A save that can't be told apart counts for the next look only. ``accepted``
        None: Leave without a copy, whatever is here. Then only a world that runs on this PC holds it."""
        entry = self.entries.get(key)
        if entry is None or not self._mine(entry):
            return False
        if accepted is None:
            entry["without"], accepted = True, {}
        chosen = {str(w).lower(): where for w, where in accepted.items() if where.can_give_up}
        entry["accepted"] = {**entry["accepted"], **{w: where.mark for w, where in chosen.items() if where.mark}}
        live = self.live.setdefault(key, self._fresh())
        live.update(next=0.0, once=chosen)
        self._save()
        self.tick()
        return True

    def for_world(self, world_id):
        """(key, entry) of the leave of this account that covers this world, or (None, None)."""
        world_id = str(world_id or "").lower()
        for key, entry in self.entries.items():
            if self._seen(entry) and ((entry["kind"] == "world" and entry["id"] == world_id) or any(
                    world["worldId"] == world_id for world in entry["worlds"])):
                return key, entry
        return None, None

    def for_crew(self, crew_id):
        for account in (self.account() or "", ""):
            key = leave_key("crew", crew_id, account)
            if key in self.entries:
                return key, self.entries[key]
        return None, None

    def about(self, key):
        """[(world id, name)] of every world a waiting leave is about, as far as known now."""
        entry = self.entries[key]
        names = {world["worldId"]: world["name"] for world in entry["worlds"]}
        if entry["kind"] == "world":
            names.setdefault(entry["id"], entry["name"])
        for crew in self.crews() or () if entry["kind"] == "crew" else ():
            if str(crew.crew_id).lower() == entry["id"]:
                names.update({str(world_id).lower(): name for world_id, name in crew.worlds})
        return list(names.items())

    def state(self, key):
        """(state, why): "waiting" | "packing" | "looking" | "sending" | "leaving", and why the last try failed (""
        if none did)."""
        live = self.live.get(key) or {}
        return live.get("state", "waiting"), live.get("error", "")

    def needs_player(self, key):
        """True when this leave can't go on without the player, or didn't for a long time: its save can't go back, no
        crew PC took it so far, or it names no account."""
        entry = self.entries.get(key)
        return entry is not None and self._seen(entry) and (
            not entry["account"] or bool((self.live.get(key) or {}).get("stuck")))

    def words(self, key, world_id=None):
        """The line a waiting leave shows, and under it what is happening or why the last try failed. ``world_id``: for
        that world's own card, which says nothing about the save of another world of the same crew."""
        entry = self.entries.get(key)
        if entry is None or not self._seen(entry):
            return "", ""
        if world_id is not None and entry["account"]:
            waits = (self.live.get(key) or {}).get("waits")
            if waits is not None and str(world_id).lower() not in waits:
                return LEAVING_LINE, ""
        if not entry["account"]:
            return CONFIRM_LINE, CONFIRM_WHY
        state, why = self.state(key)
        stuck = (self.live.get(key) or {}).get("stuck")
        if state == "leaving":
            return waiting_text(entry), "Leaving now."
        if state == "sending" and (not stuck or self.live[key]["late"]):
            return waiting_text(entry), "Sending the save now. The other PC checks it before the leave."
        if stuck:
            return waiting_text(entry) if self.live[key]["late"] else STUCK_LINE, f"{stuck} {CHOOSE}"
        if state == "packing":
            return waiting_text(entry), why
        return waiting_text(entry), f"{why} Connect tries again by itself." if why else ""

    # The work
    def tick(self):
        if self.closed:
            return
        if self.unwritten and not self._writing and self.now() >= self._write_at:
            self._write()
        if not self.entries:
            return
        self._forget_others()
        crew = self.crew() if callable(self.crew) else self.crew
        for key, entry in list(self.entries.items()):
            if not self._mine(entry):
                continue   # nobody is signed in, or it names no account: it never goes out by itself
            live = self.live.setdefault(key, self._fresh())
            try:
                self._step(crew, key, entry, live)
            except Exception:   # noqa: BLE001  one leave never stops the others; it is tried again
                log.exception("A waiting leave couldn’t be worked on")
                self._fail(key, live, "Connect couldn’t check the save.")

    def _forget_others(self):
        """Leaves of an earlier sign-in on this PC: their key never comes back, so they are forgotten, with a word."""
        account = self.account()
        others = [key for key, entry in self.entries.items() if account and entry["account"] not in ("", account)]
        if not others:
            return
        for key in others:
            self.entries.pop(key)
            self.live.pop(key, None)
        self._save()
        log.info("%d waiting leave(s) of an earlier sign-in were forgotten: nothing was left", len(others))
        if callable(self.on_forgotten):
            try:
                self.on_forgotten()
            except Exception:   # noqa: BLE001
                log.exception("A forgotten leave couldn’t be said")
        self._changed()

    def _late(self, entry, live):
        """It waited for a day, or failed several times: the player is asked what to do."""
        return live["tries"] >= LONG_TRIES or bool(entry["at"]) and self.clock() - entry["at"] >= LONG_WAIT

    def _ask_gone(self, key, entry, live, ids):
        """Look whether the account is still in the worlds this leave waits for: one it surely isn't in anymore can't
        get its save back, so the leave doesn't wait for it."""
        live["gone_at"] = self.now() + GONE_EVERY

        def done(gone, error):
            if (error is not None or not gone or self.closed or self.entries.get(key) is not entry
                    or not self._mine(entry) or live["state"] == "leaving"):
                return
            if entry["kind"] == "world" and entry["id"] in gone:
                self._drop(key, entry, GONE)
                return
            kept = [world for world in entry["worlds"] if world["worldId"] not in gone]
            if kept != entry["worlds"]:
                log.info("A waiting leave doesn't wait for a world the account isn't in anymore")
                entry["worlds"] = kept
                live["next"] = 0.0
                self._save()
                self._changed()

        self.spawn(lambda: self.gone(ids), done)

    def _worlds(self, entry):
        """The ids of every world this leave is about: its own and the ones kept with it, and for a crew the worlds
        the crew has now. None while the crew's list isn't known; False when the crew isn't in it."""
        kept = [world["worldId"] for world in entry["worlds"]]
        if entry["kind"] == "world":
            return tuple(dict.fromkeys([entry["id"], *kept]))
        crews = self.crews()
        if crews is None:
            return None
        found = next((crew for crew in crews if str(crew.crew_id).lower() == entry["id"]), None)
        if found is None:
            return False
        return tuple(dict.fromkeys([*kept, *(str(world_id).lower() for world_id, _name in found.worlds)]))

    def _show(self, live, **values):
        if any(live.get(name) != value for name, value in values.items()):
            live.update(values)
            self._changed()

    def _step(self, crew, key, entry, live):
        now = self.now()
        if live["state"] in ("looking", "leaving"):
            return
        if crew is None:
            return   # hosting isn't up yet: nothing is known about the saves, so nothing is left
        if live["check"] is not None and now - live["check"][1] < CHECK_LIMIT:
            return   # the saves are being looked up
        ids = self._worlds(entry)
        if ids is None:
            if live["state"] != "sending":
                self._show(live, state="packing", error=LIST_UNKNOWN)
            return
        if ids is False:
            self._drop(key, entry, NOT_LISTED_CREW)
            return
        if any(running_here(crew, world_id) for world_id in ids):
            self._show(live, state="waiting", error=RUNNING_HERE, stuck="")   # never stopped from here: it waits
            return
        if live["error"] == RUNNING_HERE:
            live["next"] = 0.0
            self._show(live, error="")
        if live["state"] == "waiting" and now < live["next"]:
            return
        token = live["check"] = (object(), now)

        def checked(found):
            if self.live.get(key) is not live or live["check"] is not token:
                return
            live["check"] = None
            if self.closed or self.entries.get(key) is not entry or not self._mine(entry):
                return
            try:
                self._judge(crew, key, entry, live, ids, found)
            except Exception:   # noqa: BLE001
                log.exception("A waiting leave couldn’t be worked on")
                self._fail(key, live, "Connect couldn’t check the save.")

        check(crew, ids, checked, ask="now" if live["sure"] else True)

    def _judge(self, crew, key, entry, live, ids, found):
        """The saves were looked up just now: leave, send the next one, or say what it waits for."""
        now = self.now()
        sure, live["sure"] = live["sure"], False
        if self._worlds(entry) != ids or any(running_here(crew, world_id) for world_id in ids):
            return   # something changed while the disk was read: the next tick looks again
        once, live["once"] = live["once"], {}
        waiting = {world_id: where for world_id, where in found.items() if not where.safe and not (
            where.can_give_up and (entry.get("without") is True
                                   or where.mark and entry["accepted"].get(world_id) == where.mark
                                   or world_id in once and where.same(once[world_id])))}
        if set(found) != set(ids):
            return
        live["waits"] = frozenset(waiting)   # the worlds whose saves it waits for
        if waiting and self.gone is not None and now >= live["gone_at"]:
            self._ask_gone(key, entry, live, tuple(waiting))
            if self.entries.get(key) is not entry or self._worlds(entry) != ids:
                return
        if not waiting:
            if now >= live["next"]:
                if not sure and any(where.asked for where in found.values()):
                    live.update(sure=True, once=once)   # ask sharever.app once more, right before the leave
                    self._step(crew, key, entry, live)
                    return
                live.update(stuck="", without=any(not where.safe for where in found.values()))
                self._leave(key, entry, live)
            return
        stuck = next((waiting[w].why for w in ids if w in waiting and waiting[w].stuck), "")
        live["late"] = not stuck and self._late(entry, live)
        if live["late"]:
            stuck = LONG_WHY
        ready = [world_id for world_id in ids if world_id in waiting and waiting[world_id].state == HERE]
        if live["state"] == "sending":
            if live["world"] not in ready:   # confirmed, or a newer save came: the next look says what is next
                live.update(state="waiting", next=0.0, world=None)
                self._show(live, stuck=stuck)
                return
            self._show(live, stuck=stuck)
            progress, why = send_progress(crew, live["world"])
            if progress in ("failed", "stopped"):
                self._fail(key, live, why)
            elif transferring(crew, live["world"]):
                live["since"] = now   # only the time nobody fetches it counts
            elif now - live["since"] > CONFIRM_WAIT:
                self._fail(key, live, NOT_CONFIRMED)
            return
        if ready:
            if live["state"] == "packing":
                live["error"] = ""
            self._show(live, state="looking", stuck=stuck)
            world_id = ready[0]
            self.look(crew, world_id, lambda pcs, key=key, world_id=world_id: self._found(key, world_id, pcs))
            return
        packing = next((where.why for where in waiting.values() if not where.stuck), "")
        if not packing:
            live["next"] = now + LOOK_EVERY   # only the player, or a change on this PC, gets it going again
        self._show(live, state="packing" if packing else "waiting", error=packing, stuck=stuck)

    def _found(self, key, world_id, found):
        live = self.live.get(key)
        if self.closed or key not in self.entries or live is None or live["state"] != "looking":
            return
        live["state"] = "waiting"
        if not found:   # nobody online (or no network yet): not a failure, just look again soon
            live["next"] = self.now() + LOOK_EVERY
            why = "" if found is not None else "Connect couldn’t connect to Sharever Network."
            if why != live["error"]:
                live["error"] = why
                self._changed()
            return
        crew = self.crew() if callable(self.crew) else self.crew
        try:
            problem = start_send(crew, world_id, found)   # as "Send save to…" does, once per send
        except Exception:   # noqa: BLE001
            log.exception("A save couldn’t be sent before a leave")
            problem = SEND_FAILED
        if problem:
            self._fail(key, live, problem)
            return
        live.update(state="sending", world=world_id, since=self.now(), error="")
        self._changed()

    def _fail(self, key, live, why):
        live["tries"] += 1
        wait = BACKOFF[min(live["tries"], len(BACKOFF)) - 1]
        live.update(state="waiting", next=self.now() + wait, error=why or SEND_FAILED, world=None)
        log.info("A waiting leave is tried again in %d s (try %d)", wait, live["tries"])
        self._changed()

    def _drop(self, key, entry, why):
        """This leave can never go out: it is forgotten, and the player hears why."""
        self.entries.pop(key, None)
        self.live.pop(key, None)
        self._save()
        log.info("A waiting leave was dropped: it can't go out anymore")
        if callable(self.on_dropped):
            try:
                self.on_dropped(entry, why)
            except Exception:   # noqa: BLE001
                log.exception("A dropped leave couldn’t be shown")
        self._changed()

    def _leave(self, key, entry, live):
        """Every save is confirmed back: only now does sharever.app hear of the leave."""
        live["state"] = "leaving"
        if entry["kind"] == "world":
            path, body = "worlds/leave", {"worldId": entry["id"]}
        else:
            path, body = "crews/leave", {"crewId": entry["id"]}

        def then(_reply, error, code=None):
            if self.entries.get(key) is not entry:
                return
            if error and code in FOR_GOOD:
                self._drop(key, entry, FOR_GOOD[code])
                return
            if error:
                self._fail(key, live, str(error))
                return
            self.entries.pop(key, None)
            self.live.pop(key, None)
            self._save()
            if callable(self.on_left):
                try:
                    self.on_left({**entry, "without": live.get("without", False)})
                except Exception:   # noqa: BLE001
                    log.exception("A finished leave couldn’t be shown")
            self._changed()

        try:
            asked = self.call(path, body, then)
        except Exception:   # noqa: BLE001
            log.exception("A leave couldn’t be asked for")
            asked = False
        if asked is False and self.entries.get(key) is entry and live["state"] == "leaving":
            self._fail(key, live, SITE_BUSY)
