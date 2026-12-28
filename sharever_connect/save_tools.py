"""By-hand save tools for a crew world, and the resets for stuck states (final8).

Every automatic step of a save transfer can also be done by hand (Worlds → More):

- Check save: this PC's copy against the latest save sharever.app lists, by SHA-256 and size.
- Restore previous save: an older kept copy becomes this PC's newest again, only when that copy is intact
  and is exactly the latest save sharever.app lists (so it is never older than what sharever.app requires).
- Reset status: clears this PC's local stuck state of one world (steps, a copy or send under way, its copy
  session, waiting texts) and reads everything again. It never touches a save, a backup or a package, and it
  refuses while the world runs on this PC: Save and stop it first.
- Reset Connect state (Diagnostics): the same for every world, then Sharever Network starts anew. Refused
  while a world runs on this PC.

Each result has a short code that is also in events.jsonl with the correlation id of the action.
"""

import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import world_handoff
from .event_log import correlation

log = logging.getLogger("sharever_connect.save_tools")


@dataclass(frozen=True)
class Verdict:
    state: str      # "up_to_date" | "older" | "damaged" | "missing" | "unknown"
    text: str       # plain words for the player
    code: str       # short code, also in events.jsonl


def _logged(verdict, corr, world_id):
    with correlation(corr, world=world_id):
        log.info("Check save: %s (code %s)", verdict.state, verdict.code)
    return verdict


def _own(crew, world_id):
    """(path, sha256, size) of this PC's newest save of the world: its own package as host, or its newest kept
    crew copy, whichever sharever.app would call newer is not decided here: both are checked."""
    out = []
    sender = getattr(crew, "sender", None)
    mine = (getattr(sender, "latest", None) or {}).get(str(world_id).lower())
    if mine:
        path = sender.package_for(world_id, mine.get("sha256"))
        if path is not None:
            out.append((path, mine["sha256"], mine["sizeBytes"]))
    copy = crew.copy_for(world_id)
    if copy:
        out.append((copy["path"], copy["sha256"], copy["size"]))
    return out


def _without_newest(crew, world_id, latest, damaged):
    """The verdict while no PC in the world has the newest save anymore, and this one hasn't either."""
    from .crew_hosting import LOST, lost_play
    older = None if damaged else crew.older_copy(world_id)
    if older is None:
        state, code, text = ("damaged", "C08", "This PC’s copy is damaged.") if damaged else (
            "missing", "C06", "This PC has no copy of this world.")
        return Verdict(state, f"{LOST}. {text} If that PC comes back, its save can be used again.", code)
    lost = lost_play(latest, older)
    return Verdict("older", f"{LOST}. This PC’s copy is older: going on from it loses {lost or 'play, and Connect can’t tell how much'}. "
                            "Start asks you first.", "C07")


def check_save(crew, world_id, latest):
    """This PC's copy of ``world_id`` against ``latest`` ({"sha256", "sizeBytes"} from worlds/snapshots, or
    None). Reads every byte of the files it checks: run it off the UI thread."""
    corr = uuid.uuid4().hex
    world_id = str(world_id).lower()
    copies = _own(crew, world_id)
    if not latest or not latest.get("sha256"):
        if not copies:
            return _logged(Verdict("unknown", "No save of this world is listed on Sharever yet, and this PC "
                                   "has none.", "C01"), corr, world_id)
        return _logged(Verdict("unknown", "Sharever lists no save of this world yet, so there’s nothing to compare "
                                          "with.", "C02"), corr, world_id)
    want = (str(latest["sha256"]).lower(), int(latest.get("sizeBytes") or 0))
    lost = latest.get("held") is False   # no PC in the world has it: Get newest save can't bring it
    if not copies:
        if lost:
            return _logged(_without_newest(crew, world_id, latest, False), corr, world_id)
        return _logged(Verdict("missing", "This PC has no copy of this world. Get newest save brings it here.",
                               "C03"), corr, world_id)
    damaged = False
    for path, sha256, size in copies:
        try:
            digest = world_handoff.file_digest(path)
        except OSError:
            digest = None
        if digest is None or digest != (str(sha256).lower(), size):
            damaged = True
            continue
        if digest == want:
            return _logged(Verdict("up_to_date", "Up to date: this PC has the newest save.",
                                   "C00"), corr, world_id)
    if lost:
        return _logged(_without_newest(crew, world_id, latest, damaged), corr, world_id)
    if damaged:
        return _logged(Verdict("damaged", "Damaged: this PC’s copy isn’t what was saved. Get newest save replaces "
                                          "it.", "C04"), corr, world_id)
    return _logged(Verdict("older", "Another PC has a newer save. Get newest save brings it here.", "C05"), corr, world_id)


def restorable(crew, world_id, latest):
    """The kept crew copy that "Restore previous save" would bring back, or None. Only an older kept copy that
    is exactly the latest save sharever.app lists (``latest``), while this PC's newest copy is another one.
    Cheap: sizes and names only. restore() checks every byte first."""
    if not latest or not latest.get("sha256"):
        return None
    store = crew.store
    copies = getattr(store, "copies", None)
    items = copies(world_id) if callable(copies) else []
    if len(items) < 2 or items[0]["sha256"] == str(latest["sha256"]).lower():
        return None
    for item in items[1:]:
        if item["sha256"] == str(latest["sha256"]).lower() and item["size"] == latest.get("sizeBytes"):
            return item
    return None


def restore(crew, world_id, latest):
    """Make the restorable copy this PC's newest again, after checking every byte. Returns (ok, text, code)."""
    corr = uuid.uuid4().hex
    item = restorable(crew, world_id, latest)
    with correlation(corr, world=world_id):
        if item is None:
            log.info("Restore previous save: nothing to restore (code C10)")
            return False, "There’s no kept copy here that is the newest save, so nothing was changed.", "C10"
        try:
            crew.store.promote(world_id, item["sha256"])
        except world_handoff.HandoffError as error:
            log.warning("Restore previous save failed: %s (code C11)", error)
            return False, f"{error} Nothing was changed.", "C11"
        log.info("Restore previous save: copy %s is this PC's newest again (code C12)", item["sha256"][:12])
        return True, "Restored: this PC’s copy is the newest save again.", "C12"


# Delete forever ---------------------------------------------------------------------------------------------
FORGET_TRIES = 4      # a package on its way out through Sharever Network stays open for a moment after the cancel


def forget_saves(crew, world_id, *, sleep=time.sleep):
    """Delete forever: the packed saves of a world this PC keeps outside the world's folder go too, the ones it made
    for its crew and the ones its crew sent (0.5.9 kept them, unseen, though the question said that this was the last
    copy). Refused while the world runs or a step of it is under way here. True when the removal started."""
    world_id = str(uuid.UUID(str(world_id)))
    if crew is None or running_here(crew.engine, world_id) or (
            crew.starting is not None and str(crew.starting).lower() == world_id):
        return False
    sender = getattr(crew, "sender", None)
    if sender is not None:
        sender.forget(world_id)   # withdrawn in Sharever Network first
    folders = [Path(part.folder) / world_id for part in (sender, getattr(crew, "store", None)) if part is not None]

    def work():
        for folder in folders:
            for turn in range(FORGET_TRIES):
                if _remove_kept(folder):
                    break
                sleep(1)
            else:
                log.warning("Delete forever: a packed save is in use and stays for now")

    crew.spawn(work, lambda result, error: None)
    return True


def _remove_kept(folder):
    """Delete one world's folder of packed saves. False when something of it is still there; a link is left alone."""
    try:
        if not folder.is_dir():
            return True
        for path in (folder, *folder.rglob("*")):
            if path.is_symlink() or os.path.isjunction(path):
                log.warning("Delete forever: the packed saves hold a shortcut to another place, left alone")
                return True
        shutil.rmtree(folder)
    except OSError:
        return False
    log.info("Delete forever: the packed saves of a world are gone from this PC")
    return True


# Resets ---------------------------------------------------------------------------------------------------

def running_here(engine, world_id=None):
    """True while a world (``world_id``, or any) runs on this PC."""
    run = getattr(engine, "run", None)
    if run is None:
        return False
    if world_id is None:
        return True
    return getattr(run, "world", None) == uuid.UUID(str(world_id)).hex


def reset_world(crew, world_id, *, link=None, worker=None, refresh=None):
    """Clear this PC's local stuck state of ``world_id``. Returns (ok, text, code). Never touches a save,
    backup or package; refused while the world runs here."""
    world_id = str(world_id).lower()
    corr = uuid.uuid4().hex
    with correlation(corr, world=world_id):
        if running_here(crew.engine, world_id):
            log.info("Reset status refused: the world runs on this PC (code X01)")
            return False, ("This world is running on this PC. Save and stop it first."), "X01"
        log.info("Reset status started")
        cleared = []
        stopping = False
        if crew.starting is not None and str(crew.starting).lower() == world_id:
            crew.cancel(world_id)
            stopping = True   # asked to stop: it ends at its next step, never mid-write
            cleared.append("asked the copy under way to stop")
        for name in ("failed", "waiting"):
            if getattr(crew, name).pop(world_id, None) is not None:
                cleared.append(name)
        sender = getattr(crew, "sender", None)
        seed = (getattr(sender, "seeds", None) or {}).get(world_id)
        if seed is not None:
            sender.seeds.pop(world_id, None)
            sender._unseed(seed)   # withdraws the offer in Sharever Network; the package stays on disk
            sender.seed(world_id, seed.path, seed.sha256, seed.size, seed.saved_at, push=False)
            cleared.append("the send")
        if crew.log is not None:
            crew.log.forget(world_id)
            cleared.append("steps")
        if link is not None:
            try:
                link.end_copy(world_id)
            except Exception:   # noqa: BLE001
                log.warning("Reset status: the copy session didn't close")
        if worker is not None:
            worker.not_before.pop("commands/reconcile", None)   # ask sharever.app about anything unsettled now
            worker.pending = max(1, getattr(worker, "pending", 0))
        log.info("Reset status done: cleared %s (code X00)", ", ".join(cleared) or "nothing")
        if refresh is not None:
            refresh()
        return True, ("Reset done." +
                      (" The copy under way is stopping; press Start again once it has." if stopping else "")), "X00"


def reset_all(crew, *, link=None, worker=None, refresh=None):
    """Reset Connect state: every world, then Sharever Network starts anew. Returns (ok, text, code)."""
    corr = uuid.uuid4().hex
    with correlation(corr):
        if running_here(crew.engine):
            log.info("Reset Connect state refused: a world runs on this PC (code X11)")
            return False, ("A world is running on this PC. Save and stop it first."), "X11"
        log.info("Reset Connect state started")
        supervisor = getattr(link, "supervisor", None) if link is not None else None
        was = getattr(supervisor, "state", None) if supervisor is not None else None
    worlds = set((getattr(crew.sender, "seeds", None) or {}).keys()) if getattr(crew, "sender", None) else set()
    worlds |= set(crew.failed) | set(crew.waiting)
    if crew.log is not None:
        worlds |= set(crew.log.worlds)
    copying = crew.starting is not None
    if copying:
        worlds.add(str(crew.starting).lower())
    for world_id in sorted(worlds):
        reset_world(crew, world_id, link=link, worker=worker)
    with correlation(corr):
        if link is not None:
            for world in list(getattr(link, "copy_sessions", ())):
                link.end_copy(world)
            restart = getattr(link, "restart", None)
            if callable(restart):
                restart()
        # Say exactly what happened to Sharever Network: it runs only while a world or a copy needs it.
        wanted = getattr(link, "_wanted", None) if link is not None else None
        try:
            needed = bool(wanted()) if callable(wanted) else False
        except Exception:   # noqa: BLE001
            needed = False
        running = was in ("running", "starting", "restarting")
        if link is None:
            network = "Sharever Network isn’t set up on this PC."
        elif needed:
            network = ("Sharever Network was stopped and is starting again." if running else
                       "Sharever Network is starting.")
        else:
            network = ("Sharever Network was stopped; it starts again when a world or a save copy needs it." if running
                       else "Sharever Network wasn’t running; it starts when a world or a save copy needs it.")
        log.info("Reset Connect state done: %d world(s); network was %s, needed now: %s (code X10)",
                 len(worlds), was or "off", needed)
    if refresh is not None:
        refresh()
    count = f"Cleared the copy state of {len(worlds)} world{'s' if len(worlds) != 1 else ''}" if worlds else \
        "No copy state needed clearing"
    stopping = " The copy under way is stopping; press Start again once it has." if copying else ""
    return True, f"Reset. {count}. {network}{stopping} Connect reads every world again.", "X10"
