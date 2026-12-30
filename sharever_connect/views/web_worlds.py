"""Worlds on sharever.app, for the one list on Worlds (contract 2.8, appParity).

Connect is a channel to the website: it shows every world the player can see on sharever.app with
the site's own status, starts them on this PC (never on another one) and joins the ones that run elsewhere.
Making and changing worlds (settings, mods, members, privacy, backups, delete) happens on
sharever.app. The list loads when Worlds opens or Connect's window comes back to the front, then every
LIST_GAP seconds while Worlds is on screen (BUSY_GAP while a world starts or stops somewhere), and
right after this PC's own Start or Stop. The site allows 30 calls a minute; this stays well under.

A start is one PC's at a time. From contract 2.11 sharever.app says so in the list: effectiveStatus is
"starting" from the click on (claim, then prepare, apply settings and start), with startingOn (which PC)
and step, so every other PC shows "Starting", on whose PC and which step, and no Start. A 2.10
site says it only when a Start is refused (conflict, reason busy): Worlds then shows the same for HOLD_BUSY.
"""

import copy
import logging
import time
import uuid
from dataclasses import replace

from PySide6.QtCore import QObject, Signal

from .. import save_guard
from ..components import button, confirm, plain_tip, tip_words
from ..crew_hosting import (FINAL_SAVE_RETRY, FINAL_SAVE_WAIT, LOST, PUSH_WINDOW, copy_stamp, gap_words, lost_play,
                            saved_ago, saved_stamp)
from ..deleting import UNDER_WAY
from ..words import pc_words
from ..who_plays import stale
from ..world_state import NO_ANSWER, NOT_RUNNING, READY, TONES
from ..world_truth import NOT_KNOWN
from .state import DRIVE_WORDS, OFFLINE_HOST, OFFLINE_JOIN, appearing_offline
from .common import HOST_TITLE, on_world_page
from .moments import BUSY, CHECKING_HERE
from .world_dialog import world_picture
from .common import HOSTING as HOSTING_PAGE   # where "Get this PC ready" downloads the server files

LIST_GAP = 10          # seconds between automatic reloads of the list while Worlds is on screen
LIVE_GAP = 30          # ... while sharever.app tells Connect of every change (live.py)
AWAY_GAP, AWAY_LIVE_GAP = 60, 100   # ... while another page is open: Home, Friends and the bell go by this list too
QUIET_MOST = 60        # a list that stays the same is told on this often
BUSY_GAP = 5           # ... while a world starts or stops somewhere
LOAD_DEADLINE = 60     # a list read with no answer this long is given up, so the list never stops loading
FOCUS_GAP = 3          # a reload when the window comes back, unless the list is this fresh
STATUS_TONES = {"running": "success", "starting": "warning", "preparing": "warning", "stopping": "warning",
                "stuck": "warning",
                "error": "error", "needs_attention": "error", "host_offline": "error"}
STATUS_WORDS = {"not_started": "Not started yet", "preparing": "Preparing", "starting": "Starting",
                "running": "Running", "stopping": "Stopping", "stopped": "Stopped", "error": "Needs attention",
                "needs_attention": "Needs attention", "host_offline": "Host PC offline",
                "stuck": "Stuck", "unknown": NOT_KNOWN}
EDITORS = ("owner", "admin")
STEP_WORDS = {"claim": "Getting ready", "prepare": "Preparing files and mods", "applyconfig": "Applying settings",
              "start": "Starting the server"}
HOLD_BUSY = 120        # seconds a 2.10 site's "it's starting elsewhere" refusal keeps Start off here
WAIT_FOR_PC_RETRY = 30  # seconds between claims while the player waits for the last host's final save (2.13)
WAIT_FOR_PC_LIMIT = 10 * 60   # then the choice comes back: continue from the last save sharever.app knows, or wait
STARTING = ("starting", "preparing")


def uuid_text(key):
    """A world's key on this PC as sharever.app's id for it, or ""."""
    try:
        return str(uuid.UUID(hex=str(key)))
    except ValueError:
        return ""


def step_text(step):
    """The words for a 2.11 start step ("world.prepare" -> "Preparing files and mods"); "" when unknown."""
    if not isinstance(step, str) or not step:
        return ""
    return STEP_WORDS.get(step.rsplit(".", 1)[-1].replace("_", "").lower(), "")


def effective(world, me=None):
    """The world as Worlds shows it: a 2.11 effectiveStatus replaces status (the site's own stays in
    siteStatus), and startingOn says whose PC starts it (startingName, startingHere)."""
    out = dict(world)
    status = world.get("effectiveStatus")
    if isinstance(status, str) and status and status != world.get("status"):
        out["siteStatus"], out["status"] = world.get("status"), status
    on = world.get("startingOn")
    if out.get("status") == "stuck":
        # 2.13: a start that never finished holds the world; startingOn names the PC that holds it.
        holder = on.get("name") if isinstance(on, dict) and isinstance(on.get("name"), str) else None
        lock = dict(world.get("startLock")) if isinstance(world.get("startLock"), dict) else {}
        lock.setdefault("reason", "unfinished_start")
        if not lock.get("reason") or lock.get("reason") == "starting":
            lock["reason"] = "unfinished_start"
        if holder and not lock.get("deviceName"):
            lock["deviceName"] = holder
        out["startLock"] = lock
        return out
    failure = world.get("lastStartFailure")
    if says_cancelled(out.get("statusNote")) or isinstance(failure, dict) and says_cancelled(failure.get("reason")):
        out = after_cancel(out)   # the player's own Cancel, also after Connect was opened again (25 Dec: Home said
        # "Needs attention" with no Start)
    if (out.get("status") in ("error", "needs_attention") and not world.get("startLock")
            and not isinstance(on, dict)
            and (isinstance(failure, dict) or not world.get("hostIsThisDevice"))):
        # A start that failed earlier (here too: Start always comes back), with nothing running or held now (0.4.9:
        # test5 stayed a red "Needs attention" on every PC after the laptop's start failed). Calm and true: stopped,
        # why, and what to do.
        # The site's own status stays in siteStatus; the row returns to the site's words once it changes.
        out["siteStatus"], out["status"] = out["status"], "stopped"
        why = last_start_failure_text(world) or "The last start didn’t finish"
        out["statusNote"] = f"{why}. Nothing is running now; press Start to try again."
    if out.get("status") in STARTING and isinstance(on, dict):
        device, name = on.get("deviceId"), on.get("name")
        out["startingName"] = name if isinstance(name, str) and name else None
        out["startingHere"] = bool(device) and (device == me or (device == world.get("hostDeviceId")
                                                                 and bool(world.get("hostIsThisDevice"))))
    return out


def says_cancelled(note):
    """True when sharever.app's words about a world are the ones a cancelled start left there."""
    from ..command_execution import USER_STOPPED, USER_STOPPED_EARLIER, USER_STOPPED_LOADED
    return isinstance(note, str) and any(words in note for words in (USER_STOPPED, USER_STOPPED_LOADED,
                                                                     *USER_STOPPED_EARLIER))


def after_cancel(world):
    """``world`` whose last start the player cancelled: it just isn't running, whatever the site made of it."""
    out = {**world, "statusNote": None, "lastStartFailure": None}
    if world.get("status") in ("error", "needs_attention"):
        out["siteStatus"], out["status"] = world["status"], "stopped"
    return out


def starts_here(world):
    """True when this PC is the one starting (or running) the world."""
    if world.get("status") in STARTING and "startingHere" in world:
        return bool(world["startingHere"])
    return bool(world.get("hostIsThisDevice"))


def status_text(world):
    """What the site says about a world, in the website's words."""
    status = world.get("status") or ""
    word = world.get("statusLabel") if not world.get("siteStatus") else None
    word = word or STATUS_WORDS.get(status, status.replace("_", " ").capitalize() or "Unknown")
    host = world.get("hostName")
    if status in STARTING:
        step = step_text(world.get("step"))
        host = world.get("startingName") or host
        where = "on this PC" if starts_here(world) else f"on {pc_words(host)}" if host else ""
        return " · ".join(part for part in (f"Starting {where}".strip(), step) if part)
    if status in ("running", "stopping"):
        verb = "Running" if status == "running" else "Stopping"
        if world.get("hostIsThisDevice"):
            return f"{verb} on this PC"
        if host:
            return f"{verb} on {pc_words(host)}"
    return word


def short_name(name, limit=16):
    name = " ".join(str(name or "").split())
    return name if len(name) <= limit else name[:limit - 1].rstrip() + "…"


def pill_text(world):
    """The status pill's words: the same for a world on this PC and on a friend's ("Starting", "Running"). Whose PC
    it is stands on the line under the name (``where_line``)."""
    return {"starting": "Starting", "preparing": "Starting", "running": "Running",
            "stopping": "Saving and stopping"}.get(world.get("status") or "") or status_text(world)


def where_line(world):
    """Whose PC starts, runs or stops the world, and what a start is doing: "On Anna’s PC · Preparing files and
    mods"; "" when it doesn't run, or its PC isn't known."""
    status = world.get("status") or ""
    if status not in RUNNING:
        return ""
    host = (world.get("startingName") if status in STARTING else None) or world.get("hostName")
    where = "On this PC" if starts_here(world) else f"On {pc_words(short_name(host))}" if host else ""
    return " · ".join(part for part in (where, step_text(world.get("step")) if status in STARTING else "") if part)


def step_line(world):
    """What a start under way is doing ("Preparing files and mods…"), for the row; "" otherwise."""
    if world.get("status") not in STARTING:
        return ""
    step = step_text(world.get("step"))
    return f"{step}…" if step else ""


log = logging.getLogger("sharever_connect.worlds")

# A start that stops says why with a code, also in events.jsonl (never a bare "didn't finish").
START_CODES = {"busy": "S01", "not_ready": "S02", "no_copy": "S03", "cancelled": "S04", "copy": "S05",
               "interrupted": "S06", "needs_latest_save": "S07", "host_offline": "R20", "forbidden": "S08",
               "starting_elsewhere": "S10", "running_elsewhere": "S11", "fenced": "S12"}


def coded(error, code):
    """``error`` with "(code …)" at the end unless it has one; a missing reason gets a plain one."""
    text = str(error or "").strip() or "Connect couldn’t finish this start."
    if "(code " in text:
        return text
    return f"{text} (code {START_CODES.get(code, 'S09')})"


FAILED_STEPS = {}   # error code -> start step it stopped at (start_steps.FILES = 0: getting ready, the save)


def last_start_failure_text(world):
    """2.12 lastStartFailure: "Last start didn’t finish on Laptop (preparing files and mods)", or "" (Start
    stays on)."""
    failure = world.get("lastStartFailure")
    if not isinstance(failure, dict) or world.get("status") in RUNNING:
        return ""
    name, step = failure.get("name"), failure.get("step")
    if not isinstance(name, str) or not name.strip() or not isinstance(step, str) or not step.strip():
        return ""
    name = " ".join(name.split())[:40]   # the PC's own name, as the crew named it ("Laptop", "Gaming PC")
    words = step_text(step).lower() or " ".join(step.replace("_", " ").split())[:40]
    return f"Last start didn’t finish on {name} ({words})"


def elsewhere_text(world):
    """Why Start isn't offered while another PC runs, starts or stops the world ("" when none does)."""
    if world.get("status") not in RUNNING or starts_here(world):
        return ""
    if world.get("status") in STARTING:
        return starting_text(world)
    host = world.get("hostName")
    where = pc_words(host)
    if world.get("status") == "stopping":
        return f"It’s stopping on {where}. You can start it here once it has stopped and saved."
    return f"It’s running on {where}. Only one PC can host a world at a time."


RUNNING = ("running", "starting", "preparing", "stopping")


def starting_text(world):
    """Why Start is off while another PC starts the world."""
    host = world.get("startingName") or world.get("hostName")
    step = step_text(world.get("step"))
    who = f"{host} is starting it on their PC right now" if host else "Another PC is starting it right now"
    return (f"{who}{f' ({step.lower()})' if step else ''}. You can join as soon as it’s running.")


ONE_AT_A_TIME = "Save and stop the world running on this PC first."


def host_blocked_reason(ctx, moments=True):
    """Why this PC can't host a world right now ("" when it can). ``moments`` False: only what lasts (moments.py)."""
    hosting, prep = getattr(ctx, "hosting", None), getattr(ctx, "preparation", None)
    if hosting is None or prep is None:
        return "Hosting isn’t available in this build."
    if prep.busy:
        doing = prep.doing() if hasattr(prep, "doing") else "Downloading"
        return ("Wait until the ARK server files are downloaded." if doing == "Downloading" else
                f"Connect is {doing.lower()} the ARK server files on this PC. Try again once it’s done.")
    if not prep.ready:
        words = DRIVE_WORDS.get(getattr(prep, "drive_state", ""))
        if words:
            return words
        return "Download the ARK server files on this PC first: press Get this PC ready on Worlds."
    session = getattr(getattr(ctx, "social", None), "session", None)
    if appearing_offline(ctx):
        return OFFLINE_HOST
    if getattr(session, "host_opt_out", None) is True:
        return f"Hosting on your PCs is turned off. Turn on “{HOST_TITLE}” in Settings first."
    if hosting.busy and moments:
        return BUSY
    active = hosting.active()
    if active is None and moments:
        return CHECKING_HERE
    if active:
        return ONE_AT_A_TIME
    return ""


STILL_CONNECTING = ("Connect is still connecting to Sharever, so it can’t get the world’s newest save yet. Try again in a "
                    "few seconds.")


# 0.5.2: Join stays on while ARK is open. It connects this PC, and ARK's next Refresh lists the world. Before (0.4.9) it
# waited until ARK closed, so a friend already in ARK looked for the world there in vain.
ARK_OPEN_JOIN = ("ARK is already open and stays open. Join connects this PC and shows how to find the world.")
OTHER_VISIT = "You’re in another world. Leave it first, then join this one."
# canJoin false says only that sharever.app won't let this account join now, never why (21 Dec: for a day the
# server sent false for every world), so the words don't guess a cause such as not being added.
NO_JOIN = "Sharever doesn’t let you join this world right now."
SAVES_UNCHECKED = ("Sharever couldn’t say which save is the newest, so the world wasn’t started. Your saves are "
                   "safe. Try again in a few minutes.")
CANT_NOTE_BACK = "Connect couldn’t note the save to go back to. Nothing was changed."
NOT_YET_REACHED = "Connect can’t reach this world yet. It tries again by itself."
HOST_AWAY = ("The host PC isn’t reachable yet. Join turns on by itself, usually within a minute of the start.")


def joinable(ctx, world_id):
    """The CrewWorld to join for ``world_id`` from Sharever Network's joinable list, or None while it can't be
    joined (not announced yet, no ports)."""
    model = getattr(ctx, "crew_worlds", None)
    wanted = str(world_id or "").lower()
    for world in (model.worlds() if model is not None else ()):
        if world.world_id.lower() == wanted:
            return world if world.target() is not None else None
    return None


def join_summary(worlds):
    """What worlds/list says about hosts and joining, counted, with no ids or names: "3 worlds, 1 running,
    hostOnline 1/2/0, canJoin 1/2/0" (true/false/missing). Logged when it changes (21 Dec: for a day the site
    sent false for both everywhere, and the log couldn't show it)."""
    def counts(key):
        values = [world.get(key) for world in worlds]
        return f"{values.count(True)}/{values.count(False)}/{len(values) - values.count(True) - values.count(False)}"
    running = sum(1 for world in worlds if world.get("status") == "running")
    return (f"{len(worlds)} world{'' if len(worlds) == 1 else 's'}, {running} running, "
            f"hostOnline {counts('hostOnline')}, canJoin {counts('canJoin')}")


def has_copy(ctx, world_id):
    """True when this PC keeps a crew copy of the world (so it can continue it here)."""
    crew = getattr(ctx, "crew", None)
    try:
        return bool(crew is not None and crew.available and crew.copy_for(world_id))
    except Exception:
        return False


def lost_words(ctx, world_id):
    """What continuing from this PC's copy loses, as plainly as Connect knows it: the age of this PC's copy
    against the newest save sharever.app lists (worlds/snapshots)."""
    crew = getattr(ctx, "crew", None)
    try:
        copy = crew.copy_for(world_id) or {}
        known = (getattr(crew, "known", {}) or {}).get(str(world_id).lower()) or {}
    except Exception:   # noqa: BLE001 - the words fall back to the plain warning
        copy, known = {}, {}
    latest = known.get("latest") or {}
    mine, newest = saved_stamp(copy.get("savedAt")), saved_stamp(latest.get("savedAt"))
    final = "Everyone loses that progress, and it can’t be undone."
    if mine is None or newest is None or newest <= mine:
        return f"Anything played after your copy was made is lost. {final}"
    where = pc_words(known.get("host"), "another crew PC")
    return (f"Your copy is from {saved_ago(copy.get('savedAt'))}. The newest save, on {where}, is "
            f"{gap_words(newest - mine)} newer. {final}")


ASK_OLDER = "Ask the world’s owner to continue from an older save."
# No PC has any save of the world any more (25 Dec review: its only save was deleted for good, and Start said "isn't
# available" for ever). Its owner or an admin may begin it again; nobody else, and never while a PC still has a save.
NEW_WORLD_LINE = "Its saved progress isn’t on any PC any more. This can’t be undone."
ASK_NEW = "Ask the world’s owner to start it as a new world."
CANT_CONTINUE = ("This PC can’t host this world, so it can’t continue it either. Ask the world’s owner to "
                 "start it.")


def lost_text(latest, copy):
    """Why the newest save can't be used, what this PC could go on from, and what everyone would lose. ``latest``:
    newest_save's answer with "held" False; ``copy``: CrewHosting.older_copy."""
    when = saved_ago(latest.get("savedAt"))
    words = [f"{LOST}{f' (saved {when})' if when else ''}: it left the world or doesn’t have that save any more."]
    if copy is None:
        words.append("This PC has no older save of the world.")
    else:
        mine, lost = saved_ago(copy.get("savedAt")), lost_play(latest, copy)
        words.append(f"The save on this PC is {f'from {mine}' if mine else 'older'}. Going on from it loses {lost or 'everything played after it, and Connect can’t tell how much that is'}, "
                     "for everyone.")
    other = latest.get("other")
    if other is not None and (copy is None or (other["hostEpoch"], saved_stamp(other["savedAt"]) or 0)
                              > (copy.get("hostEpoch") or 0, copy_stamp(latest, copy) or 0)):
        when = saved_ago(other["savedAt"])
        words.append(f"Another PC still has {'an older save' if copy is None else 'a newer one'}"
                     f"{f' from {when}' if when else ''}. Continue on that PC{'' if copy is None else ' to lose less'}.")
    return " ".join(words)


def can_continue(ctx):
    """True when this PC can fetch a crew world's newest save from the crew (contract 2.7)."""
    crew = getattr(ctx, "crew", None)
    return bool(crew is not None and getattr(crew, "available", False) is True and getattr(crew, "can_pull", False) is True)


ASK_HOST = "Viewers can’t host this world. Ask the owner to start it."
ASK_FRIEND = "Ask the owner to start it."   # an invited player: the page's line says whose PCs can
STUCK_MINOR = 13        # from 2.13 it says itself when a start never finished: no guess for a PC that was just first
EFFECTIVE_MINOR = 11    # from contract 2.11 sharever.app's list says when a world is starting, and on whose PC


def role_text(world, host_opt_out=False):
    """Who you are in a world, in plain words: a crew member who may host it isn't "a player".
    ``host_opt_out``: this player keeps crew worlds off their PCs (Settings)."""
    role = world.get("role") or ""
    if role in EDITORS or role == "viewer":
        return role.capitalize()
    if world.get("crewName"):
        if host_opt_out is True:
            return "Crew member · doesn’t host (your setting)"
        return "Crew member · can host" if world.get("canHost") is not False else "Crew member"
    return role.capitalize() or "Member"


def lock_holder(world, lock=None):
    """Whose PC holds a world's start lock, as words ("Laptop’s PC", or "another PC")."""
    name = (lock or {}).get("deviceName") if isinstance(lock, dict) else None
    name = name if isinstance(name, str) and name.strip() else (world.get("startingName") or world.get("hostName"))
    return pc_words(short_name(name)) if name else "another PC"


def stuck_text(world, lock=None):
    """Why a world can't start while a start that never finished holds it (TEST2, 0.4.8)."""
    if (lock or {}).get("detail") == "final_save_unconfirmed":
        where = lock_holder(world, lock)
        return (f"The last save from {where} never reached Sharever. Clear and start here goes on from the save on "
                f"this PC; what was played on {where} after it is lost. To keep that, open Connect on {where} "
                "instead.")
    if world.get("hostIsThisDevice") and not (lock or {}).get("deviceName"):
        # This PC's own start never finished (Connect closed mid-start): Connect reports it within a minute.
        return ("The last start on this PC didn’t finish. Nothing was lost. You can start again within a minute.")
    where = lock_holder(world, lock)
    text = (f"A start on {where} didn’t finish. Nothing was lost. Open Connect on {where}: it clears this within a "
            "minute.")
    if world.get("role") in EDITORS:
        text += " If that PC is gone for good, use Report a problem (F8)."
    return text


def start_lock(world):
    """sharever.app's start lock on a world ({"reason", "deviceName", "clearable"}), or None (contract 2.13)."""
    lock = world.get("startLock")
    return lock if isinstance(lock, dict) and lock.get("reason") else None


def recently_saved(latest, within, now=None):
    """True when ``latest`` (worlds/snapshots' newest save) was saved less than ``within`` seconds ago."""
    from datetime import datetime
    try:
        when = datetime.fromisoformat(str((latest or {}).get("savedAt")).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return False
    return 0 <= (now if now is not None else time.time()) - when <= within + 120


def newest_save(reply):
    """{"sha256", "sizeBytes", "hostEpoch"} of the newest save a host made, from worlds/snapshots, or None. The
    newest one stays the newest, also when nobody has it anymore: "held" is what sharever.app says about that
    (latestSaveHeld), and is left out when it doesn't say. With "held" False, "times" has when each listed save was
    made, and "other" the newest older one that a PC still has."""
    items = [item for item in (reply or {}).get("snapshots") or () if isinstance(item, dict)
             and item.get("sha256") and isinstance(item.get("sizeBytes"), int) and isinstance(item.get("hostEpoch"), int)]
    sources = [item for item in items if item.get("role") in (None, "source")] or items
    if not sources:
        return None
    best = max(sources, key=lambda item: (item["hostEpoch"], str(item.get("createdAt") or "")))
    found = {"sha256": best["sha256"], "sizeBytes": best["sizeBytes"], "hostEpoch": best["hostEpoch"],
             "savedAt": best.get("createdAt"), "snapshotId": best.get("snapshotId")}
    held = reply.get("latestSaveHeld")
    if isinstance(held, bool):
        found["held"] = held
    if held is False:
        # Whether a PC still has any listed save of it, on or off right now ("available" is about the save, not the PC).
        found["anywhere"] = any(item.get("available") is True for item in (reply or {}).get("snapshots") or ()
                                if isinstance(item, dict))
        found["times"] = {str(item["sha256"]).lower(): item.get("createdAt") for item in reversed(items)}
        found["other"] = max(({"savedAt": item.get("createdAt"), "hostEpoch": item["hostEpoch"]} for item in items
                              if item.get("available") is True and item["sha256"] != best["sha256"]),
                             key=lambda item: (item["hostEpoch"], str(item["savedAt"] or "")), default=None)
    return found


def ever_saved(reply, world):
    """True when some PC has saved the world: sharever.app lists any save of it, or it has run before."""
    if any(isinstance(item, dict) for item in (reply or {}).get("snapshots") or ()):
        return True
    return (world or {}).get("status") not in (None, "", "not_started")


def crew_copies(reply):
    """SHA-256s of the crew copies sharever.app lists for a world (crew PCs report them in the heartbeat)."""
    return {str(item.get("sha256")).lower() for item in (reply or {}).get("snapshots") or ()
            if isinstance(item, dict) and item.get("role") == "crew_replica" and item.get("sha256")}


def can_host(world):
    """Viewers never host, nor does anyone in a world that belongs to no crew but isn't theirs (an invited player, a
    manager): sharever.app only lets them play, and the page says "Only the owner’s PCs can start this world"
    (world_state). For everyone else sharever.app decides when the claim arrives."""
    role = world.get("role")
    return role != "viewer" and not (role in ("player", "admin") and not world.get("crewName")
                                     and not world.get("crewId"))


def start_plan(ctx, world, moments=True):
    """How Start works for a web world, as (mode, reason why it can't now or ""). A world starts on this PC only,
    whoever hosted it last:

    * "here": this PC becomes the host. It gets the newest save first, and sharever.app lets one PC do it;
    * "request": this PC is the host already, so sharever.app only has to start it;
    * "ask": this player's PCs can't host it;
    * None while it starts, runs or stops."""
    status = world.get("status") or ""
    if status in RUNNING:
        return None, ""
    lock = start_lock(world)
    if lock is not None and lock.get("reason") != "starting":
        return "stuck", stuck_text(world, lock)
    if not can_host(world):
        return "ask", ASK_HOST if world.get("role") == "viewer" else ASK_FRIEND
    # A crew member starts through a claim, also on the PC that hosts it. After a start that failed sharever.app before
    # its 0092 refuses that one as "already running", for good, and takes the host PC's own request (25 Dec).
    failed = world.get("siteStatus", status) in ("error", "needs_attention")
    if world.get("hostIsThisDevice") and (world.get("role") in EDITORS or failed):
        # The player chose Offline: sharever.app refuses that start, so it is said here instead of a card that says
        # "Starting" first (24 Dec walk).
        return "request", OFFLINE_HOST if appearing_offline(ctx) else ""
    last = world.get("hostDeviceId") and status != "host_offline" and world.get("hostOnline") is not False   # 2.10
    if last and not world.get("hostIsThisDevice") and not (has_copy(ctx, world.get("worldId")) or can_continue(ctx)):
        return "here", host_blocked_reason(ctx, moments) or STILL_CONNECTING   # never from an older save
    return "here", host_blocked_reason(ctx, moments)


def go_online(ctx):
    """Online again, the same as in the account menu: what a Start refused with OFFLINE_HOST needs first."""
    change = getattr(getattr(ctx, "window", None), "change_appear_offline", None)
    if callable(change):
        change(False)


def offline_header(heading, action):
    """world_state's Header for a world this PC can't start while the player appears offline: never "Ready"."""
    if heading.state != READY or action is None or not action.property("offline"):
        return heading
    return replace(heading, label="Not running", tone=TONES[NOT_RUNNING], line=OFFLINE_HOST)


class WebWorlds(QObject):
    """The sharever.app world list and its Start / Stop. ``host`` is the page that owns the dialogs."""

    changed = Signal()

    def __init__(self, ctx, host):
        super().__init__(host)
        self.ctx = ctx
        self.host = host
        self.worlds = []
        self.site = {}              # world id -> the world as sharever.app listed it
        self.error = ""
        self.loaded_at = 0.0
        self.answered_at = None     # when sharever.app last answered, whatever was asked for again since then
        self.was_unsure = False     # what the rows were last drawn as (look)
        self.loading = False
        self.starting = set()       # world ids with a start (or stop) on its way
        self.backs = {}             # world id -> {"seq", "createdAt"}: the save its start here goes back to first
        self.fetching = set()       # world ids whose latest save Connect is getting ("Get latest save")
        self.start_failure = None   # {"world", "name", "step", "reason", "at"}: the last start here that stopped
        for name in ("world_updated", "world_read"):   # from any page: the world's own, Mods, a followed list
            told = getattr(self.social, name, None)
            if hasattr(told, "connect"):
                told.connect(getattr(self, name))
        self.made = {}              # world id -> "createdAt" as its worlds/get said it, for a list without one
        self.learned = {}           # world id -> facts changed from here that no list read since then has shown yet
        self.started_here = None    # (name, monotonic time, phase then, world id) of the last start this PC hosts:
                                    # Worlds shows its steps from the click on
        self.held = {}              # world id -> (who starts it, monotonic deadline): a 2.10 site refused a Start
                                    # because another PC is starting it (HOLD_BUSY)
        self.blocked = None         # {"worldId", "title", "text", "actions"}: why the last Start couldn't go ahead,
                                    # shown on one card (never with a progress card or a toast besides)
        self.awaiting = {}          # world id -> {"name", "auto"}: Start waits for the newest save, which is on a
                                    # crew PC that isn't online; Start stays on (pressing it asks that PC again)
        self.found = {}             # world id -> a save of it found on this PC that sharever.app doesn't know
                                    # this PC holds (found_saves.scan): offered as "Use the save on this PC…"
        self.waits = {}             # world id -> {"since", "kind", "world", "token", "crew"}: Start waits for the
                                    # final save of the PC that hosted it last (2.12/2.13) and asks again by itself
        self.quiet = set()          # world ids whose wait the player (or a start elsewhere) ended: no failure card
        self.waited_out = set()     # world ids whose wait for the last host ran WAIT_FOR_PC_LIMIT: the choice again

    def site_minor(self):
        minor = getattr(getattr(self.ctx, "device", None), "site_minor", 0)
        return minor if type(minor) is int else 0

    def block(self, world, title, text, actions=()):
        """One card that says why a Start can't go ahead and what to do; it replaces any earlier one."""
        self.blocked = {"worldId": str(world.get("worldId") or "").lower(), "title": title, "text": text,
                        "actions": tuple(actions), "name": world.get("name") or ""}

    def unblock(self):
        if self.blocked is not None:
            self.awaiting.pop(self.blocked.get("worldId"), None)
            if self.blocked.get("wait"):
                self.stop_wait(self.blocked["wait"])   # Close on a wait's card ends the wait: nothing runs unseen
        self.blocked = None
        self.draw()

    def await_save(self, world, name, reason):
        """The newest save is on a crew PC that isn't online: nothing failed, nothing started. One calm card
        says where the save is and what to do: Try again once that PC is online, or have it start as soon as a save sent to this PC is in (0.4.8 showed a red "Starting TEST2
        didn't finish" at Getting ready)."""
        world_id = str(world.get("worldId") or "").lower()
        entry = self.awaiting.setdefault(world_id, {"name": name, "auto": False})
        entry["backTo"] = world.get("backTo")

        def toggle(w=world):
            item = self.awaiting.get(world_id)
            if item is not None:
                item["auto"] = not item["auto"]
                self.await_save(w, name, reason)
                self.draw()

        first = (("Don’t start it by itself", toggle, "secondary") if entry["auto"] else
                 ("Start it when the save arrives", toggle, "secondary"))
        then = (f"{name} starts here as soon as the save is in (for example after Send save to… on that PC)."
                if entry["auto"] else "Try again once that PC is online with Sharever Connect.")
        self.block(world, f"Waiting for the newest save of {name}",
                   f"{reason} {then} Nothing was lost.",
                   (first, ("Try again", lambda w=world: self.start(w), "secondary")))   # no link out to sharever.app (build12)

    def lost(self, world_id, latest):
        """True when no PC in the world has its newest save (``latest``) anymore, this one included."""
        return (isinstance(latest, dict) and latest.get("held") is False
                and self.ctx.crew.lost(str(world_id).lower(), latest))

    def continue_older(self, world, name, latest):
        """Start was pressed, and no PC has the newest save anymore. The owner or an admin may go on from the older
        save on this PC, knowing what that loses; nothing starts without that choice. Otherwise one card says why."""
        world_id = str(world.get("worldId") or "").lower()
        copy = self.ctx.crew.older_copy(world_id)
        text, may = lost_text(latest, copy), world.get("role") in EDITORS
        if may and world.get("backTo") is not None and not host_blocked_reason(self.ctx):   # it leaves that save anyway
            self.start({**world, "hostDeviceId": None, "hostIsThisDevice": False}, continue_from_last=True,
                       agreed=latest["sha256"])
            return
        if may and copy is not None and not host_blocked_reason(self.ctx):
            if confirm(self.window(), f"Continue {name} from an older save?",
                       f"{text} Once the world is saved again, this can’t be undone.", "Continue from this save",
                       picture=world_picture(world.get("mapId"))):
                self.start({**world, "hostDeviceId": None, "hostIsThisDevice": False}, continue_from_last=True,
                           agreed=latest["sha256"])
                return
            text += " Nothing was started. Press Start to choose again."
        elif copy is None and latest.get("anywhere") is False and latest.get("other") is None:
            # sharever.app lists no PC with any save of it, and none is here. A PC that is only off still counts as
            # having its save, so this is never asked then.
            if may and not host_blocked_reason(self.ctx):
                if confirm(self.window(), f"Start {name} as a new world?", NEW_WORLD_LINE, "Start new world",
                           destructive=True):
                    self.start({**world, "hostDeviceId": None, "hostIsThisDevice": False}, continue_from_last=True,
                               agreed=latest["sha256"])
                    return
                text += " Nothing was started. Press Start to choose again."
            elif not may:
                text += f" {ASK_NEW}"
        elif not may:
            text += f" {ASK_OLDER}"
        self.awaiting[world_id] = {"name": name, "auto": False, "lost": latest["sha256"]}
        self.block(world, f"The newest save of {name} isn’t available", text)
        self.draw()

    def find_saves(self):
        """Saves of listed worlds that sit on this PC while sharever.app lists no PC holding them here (after
        Connect was installed again, 0.4.8 TEST2). Only owners and admins may continue a world from one."""
        from .. import found_saves

        crew = getattr(self.ctx, "crew", None)
        install = getattr(crew, "install", None)
        try:
            root = install() if callable(install) else None
        except Exception:   # noqa: BLE001  no server files: nothing to find
            root = None
        engine = getattr(getattr(self.ctx, "hosting", None), "engine", None)
        known = tuple((getattr(engine, "worlds", None) or {}).keys())

        def scan():
            try:
                return found_saves.scan(root, known)
            except Exception:   # noqa: BLE001  never in the way of the list
                return {}

        # It walks ARK's Saved folder and reads every marker: on a thread (20 Dec: it ran on the UI thread after
        # every list read, every 10 s, and held whatever moved on screen).
        from ..background import read_later
        read_later(self, "found saves", scan, self.saves_found)

    def saves_found(self, scanned):
        before = self.found
        self.found = {}
        for world_id, item in scanned.items():
            world = self.site.get(world_id)
            if (world is None or world.get("status") in RUNNING or world.get("role") not in EDITORS
                    or world.get("hostIsThisDevice") or self.newest_held(world_id) is True
                    or (world.get("hostDeviceId") and world.get("hostOnline") is not False)):
                continue
            self.found[world_id] = item
        if self.found != before:
            self.changed.emit()

    def use_found(self, world):
        from .. import found_saves

        world_id = str(world.get("worldId") or "").lower()
        item = self.found.get(world_id)
        if item is None:
            return
        name = world.get("name") or "this world"
        gone = (f" {LOST}. Connect can’t tell how much was played after the save here. That part is lost for everyone."
                if self.newest_held(world_id) is False else "")
        if confirm(self.window(), f"Continue {name} from the save on this PC?",
                   f"Connect found a save of {name} on this PC ({found_saves.describe(item)}), and Sharever lists no "
                   f"newer one. This PC can go on from it and become the host. Nothing is deleted.{gone}",
                   "Continue from this save", picture=world_picture(world.get("mapId"))):
            self.start(world, continue_from_last=True)

    def check_awaiting(self):
        """After each list: a save that arrived ends the wait (and starts the world when asked to); a world
        that runs or is gone ends it too."""
        crew = getattr(self.ctx, "crew", None)
        for world_id, entry in list(self.awaiting.items()):
            world = self.site.get(world_id)
            if world is None or world.get("status") in RUNNING:
                self.awaiting.pop(world_id, None)
                if (self.blocked or {}).get("worldId") == world_id:
                    self.blocked = None
                continue
            latest = ((getattr(crew, "known", None) or {}).get(world_id) or {}).get("latest")
            if entry.get("lost") and latest and (latest.get("held") is not False or latest["sha256"] != entry["lost"]):
                self.awaiting.pop(world_id, None)   # its PC is back, or there is a newer save: the usual way again
                if (self.blocked or {}).get("worldId") == world_id:
                    self.blocked = None
                continue
            has_save = getattr(crew, "has_save", None)
            if not latest or not callable(has_save) or not has_save(world_id, latest.get("sha256")):
                continue
            self.awaiting.pop(world_id, None)
            if (self.blocked or {}).get("worldId") == world_id:
                self.blocked = None
            name = entry.get("name") or world.get("name") or "the world"
            if entry.get("backTo") is not None:
                world = {**world, "backTo": entry["backTo"]}
            if entry.get("auto"):
                self.start(world, by_itself=True)
            else:
                self.ctx.toast(f"The newest save of {name} is here", "You can start it on this PC now.", "success",
                               ("Start", lambda w=world: self.start(w)))

    def block_stuck(self, world, name, lock=None):
        """The start lock of a start that never finished (TEST2): what holds it and how it clears."""
        lock = lock or start_lock(world)

        def retry(w=world):
            self.unblock()
            self.start(w)

        def recover(w=world):
            self.unblock()
            self.clear_and_start(w)

        first = (("Clear and start here…", recover, "primary") if (lock or {}).get("clearable") is True
                 else ("Try again", retry, "primary"))
        checkpoint = self.checkpoint_line(world, lock)
        if (lock or {}).get("detail") == "final_save_unconfirmed":
            # 2.13: the PC that hosted it last never confirmed its final save. Continue from the last save
            # sharever.app knows (Clear and start here, continueFromLastSave), or wait for that PC.
            where = lock_holder(world, lock)

            def wait(w=world):
                self.unblock()
                self.wait_for_pc(w, name)

            self.block(world, f"The last save of {name} hasn’t arrived", stuck_text(world, lock) + checkpoint,
                       (first, (f"Wait for {where}", wait, "secondary")))
            return
        self.block(world, f"{name} is stuck on an unfinished start", stuck_text(world, lock) + checkpoint,
                   (first,))   # no link out to sharever.app (build12)

    def checkpoints_on(self):
        """True while sharever.app takes crew checkpoints (2.14)."""
        from ..crew_checkpoints import enabled
        return enabled(getattr(self.ctx, "device", None))

    def checkpoint_line(self, world, lock=None):
        """" Last checkpoint: 14:30, 25 minutes before the host went quiet." for a world Clear and start here may
        continue, only with what sharever.app sent (2.14); "" otherwise."""
        if (lock or {}).get("clearable") is not True or not self.checkpoints_on():
            return ""
        from ..crew_checkpoints import line, read
        text = line(read(world))
        return " " + text if text else ""

    # Waiting for the final save of the PC that hosted a world last (contract 2.12/2.13) ------------------------

    def wait_who(self, world_id, world=None):
        """The PC sharever.app waits for, in plain words ("Anna’s PC"), or "the PC that hosted it last"."""
        refusal = (getattr(self.social, "claim_refusals", None) or {}).get(str(world_id).lower()) or {}
        who = refusal.get("waitingFor") or refusal.get("deviceName")
        if not who and world is not None:
            who = (start_lock(world) or {}).get("deviceName") or world.get("hostName")
        return pc_words(short_name(who)) if who else "the PC that hosted it last"

    def show_wait(self, world_id):
        """One card while Start waits: who for, that it asks again by itself, and Stop waiting."""
        entry = self.waits.get(world_id)
        if entry is None:
            return
        world = self.site.get(world_id) or entry["world"]
        name = world.get("name") or "the world"
        who = self.wait_who(world_id, world)
        if entry["kind"] == "saving":
            title = f"Waiting for {who} to finish saving"
            text = (f"{name} just stopped on {who}. It starts here once that last save is in. Connect asks again "
                    f"every {FINAL_SAVE_RETRY} seconds.")
        else:
            title = f"Waiting for {who}"
            text = (f"{name} starts here once {who} sends its last save. Open Connect on {who} if it’s off. Connect "
                    f"keeps asking for up to {WAIT_FOR_PC_LIMIT // 60} minutes.")
        self.block(world, title, text, (("Stop waiting", lambda w=world_id: self.stop_wait(w), "secondary"),))
        self.blocked["wait"] = world_id

    def final_wait(self, world_id, text):
        """CrewHosting.on_wait: the crew's claim waits for a final save (``text``), or stopped waiting (None)."""
        world_id = str(world_id).lower()
        if text is None:
            self.waits.pop(world_id, None)
            if (self.blocked or {}).get("wait") == world_id:
                self.blocked = None
            self.draw()
            return
        if world_id not in self.waits:
            world = self.site.get(world_id) or {"worldId": world_id}
            self.waits[world_id] = {"since": time.monotonic(), "kind": "saving", "world": world, "token": None,
                                    "crew": True}
        self.show_wait(world_id)
        self.draw()

    def wait_for_pc(self, world, name=None):
        """The player chose to wait for the PC whose final save never arrived: ask again every
        WAIT_FOR_PC_RETRY seconds, for up to WAIT_FOR_PC_LIMIT, then offer the choice again."""
        world_id = str(world.get("worldId") or "").lower()
        if not world_id:
            return
        self.waits[world_id] = {"since": time.monotonic(), "kind": "pc", "world": world, "token": None,
                                "crew": False}
        self.show_wait(world_id)
        self.schedule_wait(world_id, WAIT_FOR_PC_RETRY)
        self.draw()

    def schedule_wait(self, world_id, seconds):
        """Ask again in ``seconds``, never sooner than 15 s (sharever.app's rule for this wait)."""
        entry = self.waits.get(world_id)
        if entry is None:
            return
        token = entry["token"] = object()
        later = getattr(self, "later", None)   # tests: run it when they say
        if callable(later):
            later(max(15, seconds), lambda: self.retry_wait(world_id, token))
            return
        from PySide6.QtCore import QTimer
        QTimer.singleShot(int(max(15, seconds) * 1000), self, lambda: self.retry_wait(world_id, token))

    def retry_wait(self, world_id, token):
        entry = self.waits.get(world_id)
        if entry is None or entry.get("token") is not token:
            return   # stopped, or the page was left, meanwhile
        world = self.site.get(world_id) or entry["world"]
        if entry["kind"] == "pc":
            world = {**world, "startLock": None, "hostDeviceId": None,   # the lock is what Connect waits out
                     "backTo": entry["world"].get("backTo")}
        else:
            world = entry["world"]
        self.start(world, False, followed=True)
        if self.waits.get(world_id) is entry and entry.get("token") is token and world_id not in {
                str(item).lower() for item in self.starting}:
            self.stop_wait(world_id, quietly=False)   # Start couldn't go out (it said why): the wait ends

    def stop_wait(self, world_id, quietly=True):
        """End a wait: Stop waiting, the page was left, or the world started on another PC."""
        world_id = str(world_id).lower()
        entry = self.waits.pop(world_id, None)
        if entry is None:
            return False
        crew = getattr(self.ctx, "crew", None)
        if entry.get("crew") and crew is not None and getattr(crew, "cancel", None) and crew.cancel(world_id):
            if quietly:
                self.quiet.add(world_id)   # its "cancelled" answer ends the start without a failure card
        if (self.blocked or {}).get("wait") == world_id:
            self.blocked = None
        log.info("Start %s: stopped waiting for the last host’s final save", world_id)
        self.draw()
        return True

    def left_page(self):
        """Worlds is no longer on screen: every wait for a final save ends (Start asks again when pressed)."""
        for world_id in list(self.waits):
            self.stop_wait(world_id)

    def check_waits(self):
        """After each list: a world that now starts or runs on another PC ends the wait for it."""
        for world_id in list(self.waits):
            listed = self.site.get(world_id)
            if listed is None:
                self.stop_wait(world_id)
                continue
            shown = effective(listed, self.me())
            if shown.get("status") in ("running", "starting", "preparing") and not starts_here(shown):
                self.stop_wait(world_id)

    def clear_and_start(self, world):
        """A start lock sharever.app says may be cleared (its holder is gone or stopped): after a yes, this PC
        claims the world with continue, which clears the lock (contract 2.13)."""
        name = world.get("name") or "the world"
        lock = start_lock(world) or {}
        where = lock_holder(world, lock)
        text = (f"The last save from {where} may be missing. This goes on from the save on this PC; what was played "
                f"on {where} after it is lost." if lock.get("detail") == "final_save_unconfirmed"
                else f"The start on {where} never finished. This PC starts the world from the newest save Sharever "
                     f"knows. If {where} played on after it, that part is lost.")
        if confirm(self.window(), f"Clear the lock and start {name} here?", text, "Clear and start here"):
            crew = getattr(self.ctx, "crew", None)
            if callable(getattr(crew, "use_checkpoint", None)):
                from ..crew_checkpoints import read
                # 2.14: continue from the crew checkpoint on this PC when it is newer than its last final save
                crew.use_checkpoint(world.get("worldId") or "", read(world) if self.checkpoints_on() else None)
            self.start({**world, "startLock": None, "hostDeviceId": None}, continue_from_last=True)

    def me(self):
        """This PC's device id, as sharever.app knows it (None before it's linked)."""
        device = getattr(self.ctx, "device", None)
        try:
            return getattr(device, "command_identity", None)
        except Exception:   # noqa: BLE001
            return None

    def shown(self, worlds):
        """The list as Worlds shows it: 2.11 fields applied, and a 2.10 busy refusal held for a while."""
        me, now, out = self.me(), time.monotonic(), []
        for world in worlds:
            world = effective(world, me)
            key = str(world.get("worldId") or "").lower()
            if world.get("status") in STARTING and "startingHere" not in world and world.get("hostIsThisDevice"):
                # A site without startingOn: "this PC hosts it" names the last host, not who starts it now.
                # It starts here only when this PC asked, or its server is coming up (0.4.8).
                world = {**world, "startingHere": self.starting_here(world)}
            held = self.held.get(key)
            if held is not None and (now >= held[1] or world.get("status") in RUNNING):
                self.held.pop(key, None)
                held = None
            if held is not None:
                world = {**world, "siteStatus": world.get("status"), "status": "starting",
                         "startingName": held[0], "startingHere": False}
            out.append(self.as_known(world))
        return out

    def unsure(self):
        """True when sharever.app hasn't answered for so long that what it said of other PCs may be over."""
        return stale(None if self.answered_at is None else time.monotonic() - self.answered_at)

    def as_known(self, world):
        """``world`` while its row can still be believed; else what it did last is no fact any more. This PC knows
        by itself what it runs, what only it can run, and the world it is in."""
        if not self.unsure() or starts_here(world) and (world.get("status") in RUNNING or not (world.get("crewId") or world.get("crewName"))):
            return world
        from .network import in_world
        if world.get("status") in ("draft", "not_started") or in_world(self.ctx, world.get("worldId")):
            return world
        return {**world, "siteStatus": world.get("status"), "status": "unknown", "statusNote": None, "canJoin": False,
                "players": None}

    def look(self):
        """The age of this list, looked at every few seconds on every page (who_plays.Follow)."""
        unsure = self.unsure()
        if unsure or self.was_unsure:
            self.was_unsure = unsure
            now = self.shown(self.site.values())
            if now != self.worlds:
                self.worlds = now
                self.changed.emit()
        # The first read is the live line's, or Worlds' own. One that failed isn't asked for again at every look.
        if self.loaded_at and time.monotonic() - getattr(self, "loading_since", 0.0) >= LIST_GAP:
            self.refresh(load=True, gap=FOCUS_GAP if unsure else AWAY_LIVE_GAP if self.live() else AWAY_GAP)

    def asked_here(self):
        """World ids whose Start was pressed here, until sharever.app answers."""
        found = []
        for world_id in self.starting - self.fetching:   # also a Stop, and Get latest save, on their way
            world = self.by_id().get(str(world_id).lower())
            if world is not None and world.get("status") not in RUNNING:
                found.append(world_id)
        return found

    def starting_here(self, world):
        started = self.started_here
        if started is not None:
            from .worlds import start_key
            asked = start_key(started[3]) if len(started) > 3 else ""   # by its id: it may be renamed meanwhile
            if (asked == start_key(world.get("worldId"))) if asked else started[0] == (world.get("name") or "this world"):
                return True
        evidence = getattr(getattr(self.ctx, "hosting", None), "evidence", None)
        try:
            key = uuid.UUID(str(world.get("worldId"))).hex
        except ValueError:
            key = None
        running = bool(getattr(evidence, "process_running", False)) and getattr(evidence, "world", None) == key
        return running or world.get("worldId") in self.starting

    def hold(self, world, name=None):
        """A Start was refused because another PC is starting the world: show it as starting there."""
        key = str(world.get("worldId") or "").lower()
        self.held[key] = (name or world.get("startingName") or world.get("hostName"), time.monotonic() + HOLD_BUSY)
        self.worlds = self.shown([self.site.get(str(w.get("worldId") or "").lower(), w) for w in self.worlds])

    @property
    def social(self):
        return getattr(self.ctx, "social", None)

    @property
    def available(self):
        social = self.social
        return bool(social is not None and getattr(social, "available", False) and getattr(social, "parity", False))

    @property
    def listed(self):
        """True while the rows may be shown: also while only the link is down, or everybody else's worlds would be gone
        from Worlds with it. ``as_known`` keeps them honest."""
        return self.available or bool(self.worlds) and getattr(self.social, "lost", False) is True

    def window(self):
        return self.host.window() if self.host is not None else None

    def refresh(self, load=False, gap=None):
        """With ``load`` (the page opened or is on screen), load when it's due."""
        if gap is None:
            changing = any(world.get("status") in ("starting", "preparing", "stopping") for world in self.worlds)
            live = self.live()
            gap = (LIST_GAP if live else BUSY_GAP) if changing or self.starting else LIVE_GAP if live else LIST_GAP
        stuck = self.reading and time.monotonic() - getattr(self, "loading_since", 0.0) > LOAD_DEADLINE
        if (load and self.available and (not self.reading or stuck) and time.monotonic() - self.loaded_at >= gap
                and self.room()):
            self.load(quiet=True)

    live = staticmethod(lambda: False)   # live.attach: whether the live line is proven

    def read_again(self):
        """sharever.app says a world changed: read the list now, whichever page is open, so Worlds is never old when
        it opens. False while a read is under way: that one may have missed the change."""
        if not self.available:
            return None
        return None if self.room() and self.load(quiet=True) else False

    def room(self):
        """Whether a read nobody pressed for may go now (SocialClient.room)."""
        room = getattr(self.social, "room", None)
        return room("parity") is not False if callable(room) else True

    @property
    def loading(self):
        """A read the page may show. One nobody pressed for, with a list on screen, goes unseen."""
        return self.reading and not self.unasked

    @loading.setter
    def loading(self, on):
        self.reading, self.unasked = on, False

    reading = unasked = False
    told_at = 0.0

    def told_state(self):
        """What the page shows of this list: when a quiet read leaves it as it was, nobody hears of it."""
        return copy.deepcopy((self.worlds, self.error, self.blocked, sorted(self.awaiting), sorted(self.waits),
                              sorted(self.starting)))

    def load(self, quiet=False):
        """``quiet``: nobody pressed for it. It says ``changed`` only when something did (or once in QUIET_MOST
        seconds, for what else goes by this list, like the mods)."""
        quiet = quiet is True and bool(self.worlds) and not self.error
        if self.reading and time.monotonic() - getattr(self, "loading_since", 0.0) > LOAD_DEADLINE:
            log.warning("worlds/list had no answer in %s s; reading it again", LOAD_DEADLINE)
            self.loading = False   # a lost answer must not stop the list (and who is online) for good
        if not self.available or self.reading:
            if self.unasked and not quiet:   # Refresh was pressed during a quiet read: now it shows
                self.unasked = False
                self.changed.emit()
            return False
        token = object()
        self.load_token = token
        asked_with, asked_at = dict(self.learned), time.monotonic()

        def done(reply, error, code):
            if getattr(self, "load_token", None) is not token:
                return   # a read given up on: a newer one is on its way
            unseen, before = self.unasked, self.told_state()
            self.loading = False
            back = False
            if error:
                self.error = error
            else:
                back, self.error = bool(self.error), ""
                self.loaded_at = self.answered_at = time.monotonic()
                self.was_unsure = False
                site = [world for world in (reply.get("worlds") or []) if isinstance(world, dict)]
                there = getattr(self.ctx, "world_back", None)
                if callable(there):   # one that was deleted may be back, brought back on another PC
                    there([world.get("worldId") for world in site if world.get("worldId")], asked_at)
                # What was changed from here after this was asked for isn't in the answer yet (learn).
                self.learned = {key: facts for key, facts in self.learned.items() if asked_with.get(key) is not facts}
                site = [self.with_made({**world, **self.learned.get(str(world.get("worldId") or "").lower(), {})})
                        for world in site]
                known, self.site = self.site, {str(world.get("worldId") or "").lower(): world for world in site}
                self.worlds = self.shown(site)
                # A list with a world left out (worlds_whole) says nothing about the ones it doesn't name.
                gone = ([world.get("worldId") for key, world in known.items() if key not in self.site]
                        if getattr(self.social, "worlds_whole", True) is not False else [])
                from ..social_qt import is_gone
                client_mods = getattr(self.ctx, "client_mods", None)
                gone += [world_id for world_id in getattr(client_mods, "lists", None) or ()   # missed by a cut list
                         if world_id not in gone and is_gone(self.social, world_id)]
                if self.blocked is not None and is_gone(self.social, self.blocked.get("worldId")):
                    self.blocked = None   # why it couldn't start: nothing to start any more
                drop = getattr(client_mods, "drop_worlds", None)
                if gone and callable(drop):
                    drop(gone)   # deleted, or left: its mods aren't asked for any more
                self.tell_names()
                summary = join_summary(site)
                if summary != getattr(self, "_join_summary", None):
                    self._join_summary = summary
                    log.info("worlds/list: %s", summary)
                self.check_awaiting()
                self.check_waits()
                self.find_saves()
            if not unseen or time.monotonic() - self.told_at >= QUIET_MOST or self.told_state() != before:
                self.told_at = time.monotonic()
                self.changed.emit()
            mods = getattr(self.ctx, "client_mods", None)
            if back and mods is not None and callable(getattr(mods, "catch_up", None)):
                mods.catch_up()   # sharever.app answers again: world mod lists older than 5 minutes are read

        self.loading, self.unasked = True, quiet
        self.loading_since = time.monotonic()
        if not self.social.call("worlds/list", {}, done, "load your worlds"):
            self.loading = False
            return False
        if not quiet:
            self.changed.emit()
        return True

    def forget(self, world_id):
        """This world was just deleted: its card goes now. A list asked for before that may still name it, so it isn't
        waited for: the list is read again."""
        key = str(world_id or "").lower()
        self.site.pop(key, None)
        self.learned.pop(key, None)
        self.worlds = [world for world in self.worlds if str(world.get("worldId") or "").lower() != key]
        drop = getattr(getattr(self.ctx, "client_mods", None), "drop_worlds", None)
        if callable(drop):
            drop([world_id])   # its mods aren't asked for any more
        self.load_token, self.loading = None, False
        self.changed.emit()
        self.load()

    def world_updated(self, body, reply):
        from ..world_truth import facts_sent
        self.learn(body.get("worldId"), facts_sent(body, reply))

    def world_read(self, body, reply):
        """A world's own answer knows when it was made: kept for a list that doesn't say it."""
        from ..world_truth import made_at
        key, made = str(body.get("worldId") or "").lower(), reply.get("createdAt") if isinstance(reply, dict) else None
        if made_at(made) is None or self.made.get(key) == made:
            return
        self.made[key] = made
        if key in self.site and self.with_made(self.site[key]) is not self.site[key]:
            self.site[key] = self.with_made(self.site[key])
            self.worlds = self.shown([self.site.get(str(w.get("worldId") or "").lower(), w) for w in self.worlds])
            self.changed.emit()

    def with_made(self, world):
        from ..world_truth import made_at
        made = self.made.get(str(world.get("worldId") or "").lower())
        return {**world, "createdAt": made} if made and made_at(world.get("createdAt")) is None else world

    def learn(self, world_id, facts):
        """sharever.app just took a change made here (world_truth.facts_sent): every page shows it now, and the list
        is read again to make sure."""
        key = str(world_id or "").lower()
        if not facts:
            return
        if key not in self.site:   # no list yet: this PC's record still takes the name
            self.tell_names({key: {"worldId": world_id, **facts}})
            return
        self.learned[key] = {**self.learned.get(key, {}), **facts}
        self.site[key] = {**self.site[key], **facts}
        self.worlds = self.shown([self.site.get(str(w.get("worldId") or "").lower(), w) for w in self.worlds])
        self.tell_names()
        self.changed.emit()
        self.load()

    def tell_names(self, site=None):
        """This PC's own records of these worlds go by their names on sharever.app from now on."""
        hosting, ui = getattr(self.ctx, "hosting", None), getattr(self.ctx, "ui", None)
        site, last = self.site if site is None else site, getattr(ui, "last_world", None)
        if last:   # Home's "Your last world" is kept as a name
            from ..world_truth import named
            for world in tuple(getattr(hosting, "web_worlds", ()) or ()):
                now = named(world, site.get(uuid_text(world.key))).title
                if now != world.title and " ".join(world.title.split())[:80] == last:
                    ui.set(last_world=" ".join(now.split())[:80])
                    break
        if callable(note := getattr(hosting, "note_names", None)):
            note(tuple(site.values()))

    def by_id(self):
        return {str(world.get("worldId") or "").lower(): world for world in self.worlds}

    def draw(self):
        self.changed.emit()

    def play_button(self, world):
        """Start (or Stop) for a web world, whether or not it has ever run on this PC."""
        name, world_id = world.get("name") or "this world", world.get("worldId")
        status = world.get("status") or ""
        waiting = world_id in self.starting
        if status == "unknown":
            return None   # neither Start nor Join is known to work: it says why, and the button comes back by itself
        if status == "running" and not world.get("hostIsThisDevice"):
            # Someone else's PC hosts it: the one thing to do here is join.
            return self.join_button(world)
        if status == "running":
            action = button("Stopping…" if waiting else "Stop", lambda checked=False, w=world: self.stop(w), "secondary")
            action.setEnabled(not waiting)
            action.setToolTip(plain_tip(f"Save and stop {name}"))
        elif status in RUNNING:
            if starts_here(world) and world.get("hostIsThisDevice"):
                return None    # Hosting and the step card show it
            if starts_here(world):
                action = button("Starting…", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip(plain_tip(f"This PC is starting {name}."))
            else:
                # Another PC starts or stops it: the button says so, as on that PC, and turns into Join.
                action = button("Stopping…" if status == "stopping" else "Starting…", lambda checked=False: None,
                                "secondary")
                action.setEnabled(False)
                action.setToolTip(plain_tip(elsewhere_text(world)))
        elif str(world_id or "").lower() in self.found and world_id not in self.starting:
            action = button("Use the save on this PC…", lambda checked=False, w=world: self.use_found(w),
                            "primary", "Play")
            action.setToolTip(plain_tip(f"Connect found a save of {name} on this PC. Continue the world from it "
                                        "here."))
        else:
            mode, reason = start_plan(self.ctx, world, moments=False)   # a press says what is over in a moment
            if reason == OFFLINE_HOST and not waiting:   # Start would only be refused: the way out instead
                action = button("Go online", lambda checked=False: go_online(self.ctx), "primary", "Globe")
                action.setToolTip(OFFLINE_HOST)
                action.setAccessibleName(f"Go online to start {name}")
                action.setProperty("web", True)
                action.setProperty("offline", True)
                return action
            clearable = mode == "stuck" and (start_lock(world) or {}).get("clearable") is True
            action = button("Starting…" if waiting else "Clear and start here…" if clearable else "Start",
                            lambda checked=False, w=world: self.start(w), "primary", "Play")
            other = reason == ONE_AT_A_TIME   # it lasts: said beside a button that is off, as for a world of this PC only
            action.setEnabled(not waiting and not other and (mode not in ("ask", "stuck") or clearable))
            if other:
                action.setProperty("why", reason)
            action.setToolTip(plain_tip(reason or (
                f"Starts {name} on this PC." if world.get("hostIsThisDevice") or not world.get("hostDeviceId") else
                f"Gets the newest save, then starts {name} on this PC.")))
            if not self.available and getattr(self.social, "lost", False) is True:
                action.setEnabled(False)
                action.setToolTip(plain_tip(f"{NO_ANSWER} Start works again by itself."))
        action.setAccessibleName(f"{action.text()} {name}")
        action.setProperty("web", True)   # a sharever.app row's action, told apart from this PC's own worlds
        return action

    def join_button(self, world):
        """Join for a world running on another PC, through Sharever Network; Leave while this PC is in it."""
        from .network import in_world, join_friend, leave_or_cancel
        name = world.get("name") or "this world"
        if in_world(self.ctx, world.get("worldId")):
            action = button("Leave", lambda checked=False: leave_or_cancel(self.ctx, self.window()), "secondary",
                            "SignOut")
            action.setToolTip(plain_tip(f"Leave {name}. It keeps running for the others."))
            action.setAccessibleName(f"Leave {name}")
            self._note_join(world, "J09 in this world, or joining it: Leave")
            return action
        crew = joinable(self.ctx, world.get("worldId"))
        hosting = getattr(self.ctx, "hosting", None)
        joining = bool(getattr(hosting, "joining", False))
        network = getattr(hosting, "network", None)
        visiting = str(getattr(network, "guest_world", None) or "").lower()
        here = bool(visiting) and visiting == str(world.get("worldId") or "").lower()
        if joining and here:
            joining = False   # already in this world: Join runs the same steps again in its session (0.4.9)
        ark_open = getattr(hosting, "ark_client_open", False) is True
        action = button("Join", lambda checked=False, c=crew: c is not None and join_friend(self.ctx, c),
                        "primary", "Play")
        offline = appearing_offline(self.ctx)
        # 2.10: canJoin is False also while the host PC hasn't reached Sharever Network yet (its announce is
        # older than 2 minutes). Only a player with no role in the world is refused; the owner, admins and crew
        # wait for the host (0.4.8: the owner was told to "ask its owner to add you").
        member = bool(world.get("role"))
        refused = world.get("canJoin") is False and not member
        host_away = world.get("canJoin") is False and member and crew is None
        elsewhere = ark_open and bool(visiting) and not here   # an open game may be playing there
        action.setEnabled(crew is not None and not joining and not offline and not refused and not elsewhere)
        action.setToolTip(OFFLINE_JOIN if offline else NO_JOIN if refused else
                          HOST_AWAY if host_away else
                          OTHER_VISIT if (joining or elsewhere) and crew is not None else
                          ARK_OPEN_JOIN if ark_open and crew is not None else
                          "Opens ARK and joins this world. The first join can take a few minutes." if crew is not None else
                          NOT_YET_REACHED)
        action.setAccessibleName(f"Join {name}")
        if not action.isEnabled():
            action.setProperty("why", tip_words(action.toolTip()))
        self._note_join(world, ("J08 joinable, ARK is open on this PC" if ark_open else "J01 joinable")
                        if action.isEnabled() else
                        "J02 offline" if offline else "J03 refused by Sharever" if refused else
                        "J04 another join or visit under way" if joining or elsewhere else
                        "J05 host not reachable through Sharever Network yet (canJoin false)" if host_away else
                        "J06 no ports from Sharever Network yet")
        return action

    def can_join(self, world):
        """True when the world's Join can be pressed now (the same rules as its button)."""
        action = self.join_button(world)
        return action.isEnabled() and action.text() == "Join"

    def _note_join(self, world, state):
        """Why Join is (not) on, logged once per change (0.4.9: a disabled Join left no trace)."""
        notes = self.__dict__.setdefault("_join_notes", {})
        world_id = str(world.get("worldId") or "")
        if notes.get(world_id) != state:
            notes[world_id] = state
            log.info("Join for %s: %s", world_id[:8], state)

    def can_stop(self, world):
        """Only the PC that runs the world stops it: sharever.app refuses it from any other."""
        return world.get("status") == "running" and bool(world.get("hostIsThisDevice"))

    def start(self, world, continue_from_last=False, followed=False, agreed=None, by_itself=False):
        """Start a web world. ``followed``: the Mods Follow step before it is done (mods_follow.before_start), and
        the checks the player already answered aren't asked again. ``agreed``: the newest save (SHA-256) no PC has
        anymore, which the player chose to go on without (continue_older). ``by_itself``: the start the player asked
        for once the save is here; a mod download in its way is stopped without a question nobody may be there for.

        ``world["backTo"]``: the save on this PC ({"seq", "createdAt"}) its creator goes back to with this start
        (worlds.restore_backup). It stays with the world through every wait and Try again; another Start has none."""
        social, world_id = self.social, world.get("worldId")
        back = world.get("backTo")
        name = world.get("name") or "the world"
        if social is None or not world_id or (world_id in self.starting and not continue_from_last):
            return
        deleting = getattr(self.ctx, "deleting", None)
        if deleting is not None and deleting.holds_start(world_id) is True:
            self.ctx.toast(f"Couldn’t start {name}", UNDER_WAY, "warning")
            return
        mode, reason = start_plan(self.ctx, world)
        if mode == "request" and not reason and self.save_waits(world_id):
            mode, reason = "here", host_blocked_reason(self.ctx)   # its save isn't in: the usual start gets one or asks
        if mode == "request" and not reason and not self.save_here(world):
            # Deleted from this PC for good, and this PC still is its host: a plain start made it anew, empty, and that
            # became its newest save (25 Dec review). The usual start gets the newest one from the crew first.
            crew = getattr(self.ctx, "crew", None)
            mode, reason = "here", host_blocked_reason(self.ctx) or (
                "" if getattr(crew, "available", False) else STILL_CONNECTING)
        if mode is None:
            return
        if mode == "stuck":
            if (start_lock(world) or {}).get("clearable") is True:
                self.clear_and_start(world)
            else:
                self.block_stuck(world, name)
                self.draw()
            return
        if (self.blocked or {}).get("wait") != str(world_id).lower():
            self.blocked = None   # a wait's own card stays while it asks again
        if reason:
            way_out = [("Go online", lambda: go_online(self.ctx))] if reason == OFFLINE_HOST else []
            self.ctx.toast(f"{name} can’t start on this PC yet" if mode == "here" else f"Couldn’t start {name}",
                           reason, "warning", *way_out)
            return
        if back is not None and not getattr(getattr(self.ctx, "crew", None), "available", False):
            self.ctx.toast(f"Couldn’t start {name} yet", STILL_CONNECTING, "warning")   # it takes the crew's way
            return
        if mode == "here" and not continue_from_last and not followed:
            from ..ark_hosting import memory_gib, memory_precheck
            from .free_memory import may_start, server_folders
            learned = getattr(getattr(getattr(self.ctx, "hosting", None), "engine", None), "world_memory", None)
            needs = learned.known(world_id) if learned is not None else None
            check = memory_precheck(world=needs)
            known = memory_gib()
            if known is not None:
                log.info("Start %s here: %.1f GB of %.0f GB memory free", world_id, known[1], known[0])
            if not may_start(self.window(), check, lambda: memory_precheck(world=needs), confirm,
                             server_folders(self.ctx)):
                log.info("Start %s here: not started, little free memory (the player chose to wait)", world_id)
                return
            # The player on this PC plays too: say so when this PC's ARK lacks the map (0.4.9). Hosting
            # itself never needs the DLC, so Start stays possible.
            from ..map_access import MISSING, check_map
            state, words = check_map(world.get("mapId") or "", world.get("name") or "This world")
            if state == MISSING and not confirm(
                    self.window(), "This PC’s ARK doesn’t have this map",
                    words.replace("to join. Hosting works without it.", "to play it on this PC.") +
                    " The server starts anyway; friends who have the map can join.", "Start anyway"):
                log.info("Start %s here: not started, the map isn't on this PC (the player chose to wait)", world_id)
                return
        if not followed:
            from .start_guard import allow_start, make_way
            if by_itself:   # nobody is there to answer
                make_way(self.ctx, world_id)
            elif not allow_start(self.ctx, self.window(), world_id, name):
                log.info("Start %s: not started, a mod download goes on first (the player chose to wait)", world_id)
                return

        route = {"crew": False}   # True when CrewHosting claims (it waits for a final save itself)

        def finish(error, code=None):
            if error:
                log.warning("Start %s (%s): %s – %s", world_id, mode, code or "error", error)
            else:
                log.info("Start %s (%s): sharever.app accepted it", world_id, mode)
            self.starting.discard(world_id)
            if error:
                self.backs.pop(str(world_id).lower(), None)
            if self.settle_wait(world, name, error, code, route["crew"]):
                return
            if agreed and code == "needs_latest_save":   # sharever.app didn't take it: who may decide, no second try
                self.block(world, f"{name} can’t continue from this save", f"{ASK_OLDER} Nothing was started.")
                self.draw()
                return
            if agreed and code == "forbidden":
                error = CANT_CONTINUE
            if not error:
                # sharever.app accepted the start: only now the start card shows its steps (never before).
                hosting = getattr(self.ctx, "hosting", None)
                phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
                self.started_here = (name, time.monotonic(), phase, world_id)
            if error and mode == "here" and code not in ("starting_elsewhere", "running_elsewhere", "not_ready",
                                                         "fenced", "stuck_clearable", "stuck_unconfirmed",
                                                         "needs_latest_save", "busy", "final_save_pending"):
                # The start card says where it stopped and why, with Try again (never "Asking…" for minutes).
                self.started_here = None
                self.start_failure = {"world": world, "name": name, "step": FAILED_STEPS.get(code, 0),
                                      "reason": coded(error, code), "at": time.time(), "code": code}
            if code == "forbidden" and mode == "request":
                # Another PC became its host meanwhile: this PC takes it over the usual way, newest save first.
                self.start({**world, "hostIsThisDevice": False}, continue_from_last, followed=True, by_itself=by_itself)
                return
            if (code == "needs_latest_save" and not continue_from_last and has_copy(self.ctx, world_id)
                  and world.get("role") in ("owner", "admin")   # sharever.app lets only them (20 Dec)
                  and self.newest_held(world_id) is not True):   # a PC has the newest save: wait for that one
                if back is not None:   # the player leaves the newest save anyway, and said so
                    self.start(world, continue_from_last=True)
                    return
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If that PC stays off, you can go on from the copy on this PC. {lost_words(self.ctx, world_id)}",
                           "Continue from my copy", picture=world_picture(world.get("mapId"))):
                    self.start(world, continue_from_last=True)
                    return
            if code == "needs_latest_save" and continue_from_last and str(world_id).lower() in self.found:
                self.ctx.toast(f"{name} can’t continue from this PC’s save yet",
                               "Sharever doesn’t accept this save yet. It stays safe on this PC: don’t delete it.", "warning")
                self.loaded_at = 0.0
                self.load()
                return
            if code == "needs_latest_save" and error:
                # The newest save is on a crew PC that isn't online: a wait, not a failed start (no red card).
                self.started_here = None
                self.await_save(world, name, error)
                self.loaded_at = 0.0
                self.load()
                return
            listed = effective(self.site.get(str(world_id).lower(), world), self.me())
            if back is not None:
                listed = {**listed, "backTo": back}
            if code in ("stuck_clearable", "stuck_unconfirmed"):
                lock = {**(start_lock(listed) or {"reason": "unfinished_start"}), "clearable": True}
                if code == "stuck_unconfirmed":
                    lock["detail"] = "final_save_unconfirmed"
                refused = (getattr(self.social, "claim_refusals", None) or {}).get(str(world_id).lower()) or {}
                if refused.get("deviceName") and not lock.get("deviceName"):
                    lock["deviceName"] = refused["deviceName"]   # the PC sharever.app names (2.13 deviceName)
                listed = {**listed, "startLock": lock}
                self.block_stuck(listed, name, lock)
                if code == "stuck_unconfirmed" and str(world_id).lower() in self.waited_out:
                    self.waited_out.discard(str(world_id).lower())
                    self.blocked["text"] = (f"No word from {lock_holder(listed, lock)} in "
                                            f"{WAIT_FOR_PC_LIMIT // 60} minutes. " + self.blocked["text"])
            elif code == "fenced" or (code == "starting_elsewhere" and EFFECTIVE_MINOR <= self.site_minor() < STUCK_MINOR
                                    and listed.get("status") not in RUNNING):
                # sharever.app says nothing starts the world, yet refuses it: a start that never finished
                # holds it (TEST2). One card says so, and how it clears; nothing pretends to start.
                self.block_stuck(listed, name)
            elif code == "starting_elsewhere":
                # Another PC clicked Start first: sharever.app lets only one PC start a world.
                if listed.get("status") not in RUNNING:
                    self.hold(world)   # a 2.10 site doesn't list it as starting yet
                    listed = {**listed, "startingName": self.held[str(world_id).lower()][0]}
                who = listed.get("startingName") or listed.get("hostName")
                self.block(listed, f"{pc_words(short_name(who))} is starting {name}" if who else
                           f"{name} is starting on another PC",
                           "You can join as soon as it’s running.")
            elif code == "running_elsewhere":
                self.block(listed, f"{name} is already running", error or "It runs on another PC. Join it instead.")
            elif code == "not_ready":
                self.ctx.toast(f"{name} can’t start on this PC yet", "Connect needs the ARK server files first: "
                               "about 36 GB, usually 10–15 minutes.", "warning",
                               ("Get this PC ready", lambda: self.ctx.open_view(HOSTING_PAGE)))
            elif code == "not_found":   # deleted, or left, while its card was still here: the card goes, so say it
                self.start_failure = None
                self.ctx.toast(f"{name} isn’t on Sharever any more", "It was deleted, or you’re not in it any more. "
                               "Its saves on this PC stay.", "warning")
            elif error and self.start_failure is not None and self.start_failure.get("world") is world:
                pass   # the start card already says where it stopped and why, with Try again: no toast besides
            elif code == "busy" and error:
                self.ctx.toast(f"{name} waits a moment", error, "info", ("Try again", lambda w=world: self.start(w)))
            elif code == "interrupted":
                self.ctx.toast(f"Couldn’t start {name} yet", error, "warning",
                               ("Try again", lambda w=world: self.start(w)))
            elif error:
                self.ctx.toast(f"Couldn’t start {name}", coded(error, code), "error")
            elif on_world_page(self.ctx):
                pass   # its page shows each step
            else:
                self.ctx.toast(f"Starting {name} on this PC", "Sharever is getting this PC ready. The world’s "
                               "page shows each step.", "success")
            self.loaded_at = 0.0
            if not self.load():
                self.draw()   # a read is under way already: the answer to this start shows now all the same

        # Mods Follow: on the PC that hosts it, a followed list's newer revision becomes the world's mods first
        # (views/mods_follow.py). The world starts either way; the button says "Starting…" meanwhile.
        if not followed:
            from .mods_follow import before_start

            def then():
                self.starting.discard(world_id)
                self.start(world, continue_from_last, followed=True, agreed=agreed)

            self.starting.add(world_id)
            if before_start(self, self.ctx, world, mode, then):
                self.draw()
                return
            self.starting.discard(world_id)
        self.start_failure = None
        self.backs.pop(str(world_id).lower(), None)
        if back is not None:
            self.backs[str(world_id).lower()] = back
        if getattr(getattr(self.ctx, "hosting", None), "start_failure", None) is not None:
            self.ctx.hosting.start_failure = None   # the last start's reason stays until this one, not longer
        from .firewall_first import ask_first
        ask_first(self.ctx, self.window())
        # No progress card yet: it shows once sharever.app has accepted the start (finish), so a PC that
        # can't host the world never shows "Getting ready" (TEST2, 0.4.8). The button says "Starting…".
        crew = getattr(self.ctx, "crew", None)
        if mode == "here" and crew is not None and getattr(crew, "available", False):
            # One click: sharever.app names the newest save, a crew PC sends it when this PC lacks it
            # (its progress shows on Start), Connect checks it and brings it in, then claims the host.
            route["crew"] = True
            if hasattr(crew, "on_wait"):
                crew.on_wait = self.final_wait   # "Waiting for Anna’s PC to finish saving" with Stop waiting
            self.starting.add(world_id)
            self.draw()

            def go(latest):
                answered = []
                started = crew.start_here(world_id, lambda epoch, error, code: answered.append(1) or finish(error, code),
                                          continue_from_last=continue_from_last, need_copy=False, latest=latest,
                                          **({} if back is None else {"back_to": back["seq"]}))
                if not started and not answered:
                    # Another world is on its way in: say so instead of leaving the button on "Starting…".
                    self.starting.discard(world_id)
                    self.backs.pop(str(world_id).lower(), None)
                    self.ctx.toast(f"Couldn’t start {name} yet", "Connect is already starting another world here. "
                                   "Try again once it’s running.", "info")
                self.draw()

            def unchecked():
                # Handover safety (20 Dec, the owner: "nothing may be lost, no throwback"): without sharever.app's
                # list of saves, this PC can't know its copy is the newest, so nothing is put in place.
                log.warning("Start %s here: the list of saves couldn't be read; not started", world_id)
                self.starting.discard(world_id)
                self.backs.pop(str(world_id).lower(), None)
                self.ctx.toast(f"Couldn’t start {name} yet", SAVES_UNCHECKED, "warning",
                               ("Try again", lambda w=world: self.start(w)))
                self.draw()

            def listed(reply, error, code):
                if error:
                    if continue_from_last and not agreed:
                        go(None)   # the player chose this PC's copy, knowing newer play elsewhere is lost
                    else:
                        unchecked()
                    return
                latest = newest_save(reply)
                remember = getattr(crew, "remember", None)
                if callable(remember):
                    remember(world_id, latest, world.get("hostName"), ever_saved(reply, world),
                             online=world.get("hostOnline"))
                lost = self.lost(world_id, latest)
                if latest is None and (reply or {}).get("snapshots") and world.get("hostIsThisDevice") \
                        and not self.save_here(world):
                    unchecked()   # it has saves, but none sharever.app can name: never an empty world over them
                    return
                if agreed and not (lost and latest["sha256"] == agreed):
                    self.starting.discard(world_id)
                    self.start(world, followed=True)   # its PC came back, or there is a newer save: the usual way
                elif lost and not agreed and str(world_id).lower() not in self.found:   # that one was asked about already
                    self.starting.discard(world_id)
                    self.continue_older(world, name, latest)
                else:
                    go(None if continue_from_last else latest)

            if not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
                listed(None, "not sent", None)
            return
        if mode == "here":
            sent = social.claim_host(world_id, continue_from_last,
                                     lambda epoch, error, code, latest=None: finish(error, code))
        else:
            def ask():
                return social.request_world_code(world_id, "start", lambda result, error, code: finish(error, code))

            try:
                sent = ask() if back is None else crew.request_back(world_id, back["seq"], ask)
            except OSError:
                log.warning("Start %s: the save to go back to couldn't be noted; not started", world_id)
                self.backs.pop(str(world_id).lower(), None)
                self.ctx.toast(f"Couldn’t start {name} yet", CANT_NOTE_BACK, "warning",
                               ("Try again", lambda w=world: self.start(w)))
                return
        if not sent:
            self.ctx.toast("Try again in a moment", "Sign in to Sharever first.", "info")
            return
        self.starting.add(world_id)
        self.draw()

    def save_here(self, world):
        """False when a start on this PC, its host, would begin the world anew although it was played before."""
        from .worlds import never_saved
        look = getattr(getattr(self.ctx, "hosting", None), "keeps_save_of", None)
        return never_saved(world) or not callable(look) or look(world.get("worldId")) is not False

    def save_waits(self, world_id):
        """True when the save the player chose for an earlier start never came in here (ArkHosting.bring_expected)."""
        crew = getattr(self.ctx, "crew", None)
        expected = getattr(getattr(crew, "engine", None), "expected_save", None)
        return getattr(crew, "available", False) is True and callable(expected) and expected(world_id) is not None

    def newest_held(self, world_id):
        """Whether a PC in the world has its newest save, as sharever.app said last. None when it didn't say."""
        known = (getattr(getattr(self.ctx, "crew", None), "known", None) or {}).get(str(world_id).lower()) or {}
        return (known.get("latest") or {}).get("held")

    def settle_wait(self, world, name, error, code, by_crew):
        """A claim's answer and the wait for a final save (2.12/2.13). True when it's handled here: the wait goes
        on (asked again by itself), or it ended quietly. Any other answer ends the wait and goes on as usual."""
        world_id = str(world.get("worldId") or "").lower()
        if world_id in self.quiet:
            self.quiet.discard(world_id)
            if code == "cancelled":
                self.draw()
                return True   # Stop waiting, the page was left, or it started elsewhere: nothing to report
        now, entry = time.monotonic(), self.waits.get(world_id)
        if code == "final_save_pending" and error:
            if not by_crew:   # CrewHosting asks again by itself; a claim straight to sharever.app does it here
                if entry is None or entry["kind"] != "saving":
                    entry = self.waits[world_id] = {"since": now, "kind": "saving", "world": world, "token": None,
                                                    "crew": False}
                if now - entry["since"] < FINAL_SAVE_WAIT:
                    self.show_wait(world_id)
                    self.schedule_wait(world_id, FINAL_SAVE_RETRY)
                    self.draw()
                    return True
            self.waits.pop(world_id, None)
            who = self.wait_who(world_id, world)

            def retry(w=world):
                self.unblock()
                self.start(w)

            self.block(world, f"{who} hasn’t finished saving {name}",
                       f"Connect waited {FINAL_SAVE_WAIT // 60} minutes. Open Connect on {who}, then try again.",
                       (("Try again", retry, "primary"),))
            self.draw()
            return True
        if code == "stuck_unconfirmed" and entry is not None and entry["kind"] == "pc":
            if now - entry["since"] < WAIT_FOR_PC_LIMIT:
                self.show_wait(world_id)
                self.schedule_wait(world_id, WAIT_FOR_PC_RETRY)
                self.draw()
                return True
            self.waited_out.add(world_id)   # the choice comes back, saying how long Connect waited
        self.waits.pop(world_id, None)
        if (self.blocked or {}).get("wait") == world_id:
            self.blocked = None
        return False

    def can_get_latest(self, world):
        """"Get latest save" fits a stopped crew world that another PC hosted last."""
        return bool(world.get("crewName") and world.get("status") not in RUNNING and not world.get("hostIsThisDevice")
                    and world.get("hostDeviceId") and can_continue(self.ctx) and can_host(world))

    def get_latest(self, world, done=None):
        """Bring the world's newest save to this PC from a crew PC, before anyone presses Start.

        sharever.app lists the world's saves (worlds/snapshots); the newest one its host made is the
        latest save. ``done()`` runs once it's over, whatever happened."""
        social, crew, world_id = self.social, getattr(self.ctx, "crew", None), world.get("worldId")
        name = world.get("name") or "the world"
        if social is None or crew is None or not world_id or world_id in self.starting:
            return False

        def finish(title, text, tone):
            self.starting.discard(world_id)
            self.fetching.discard(world_id)
            if title:
                self.ctx.toast(title, text, tone)
            self.draw()
            if done is not None:
                done()

        def fetched(error, code):
            if code == "here":
                finish(f"You already have the latest save of {name}", "You can start it here.", "success")
            elif code == "fetched":
                finish(f"Got the latest save of {name}", "You can start it here now.", "success")
            else:
                finish(f"Couldn’t get the latest save of {name}", error or "Try again in a moment.", "warning")

        def listed(reply, error, code):
            if error:
                finish(f"Couldn’t check the saves of {name}", error, "warning")
                return
            latest = newest_save(reply)
            remember = getattr(crew, "remember", None)
            if latest is not None and callable(remember):
                remember(world_id, latest, world.get("hostName"), ever_saved(reply, world), online=world.get("hostOnline"))
            if latest is None:
                finish(f"{name} has no save yet", "It hasn’t been saved anywhere yet, so it starts fresh the first "
                       "time it runs.", "info")
            elif self.lost(world_id, latest):
                finish(f"The newest save of {name} isn’t available", lost_text(latest, crew.older_copy(world_id)), "warning")
            elif not crew.fetch_latest(world_id, latest, fetched):
                finish("Try again in a moment", "Connect is already getting a save or starting a world.", "info")

        self.starting.add(world_id)
        self.fetching.add(world_id)
        if not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
            self.starting.discard(world_id)
            self.fetching.discard(world_id)
            return False
        self.draw()
        return True

    def sync_candidates(self):
        """Crew worlds another PC hosts or hosted last: this PC keeps a copy of their latest save."""
        return [world for world in self.worlds if world.get("crewName") and not world.get("hostIsThisDevice")
                # no host anymore (its PC left the world), but it was played: where its save is still matters
                and (world.get("hostDeviceId") or world.get("status") not in (None, "", "not_started"))
                and can_host(world) and world.get("worldId")
                and world.get("worldId") not in self.starting]

    def sync_copies(self, done=None):
        """Bring every crew world's latest save to this PC in the background, one world after the other,
        without a word unless something changed (sharever.app lists the saves; a crew PC sends the file).

        Sharever Network doesn't push crew copies on its own, so without this a crew PC only got the
        save when someone pressed Start there."""
        social, crew = self.social, getattr(self.ctx, "crew", None)
        if social is None or not self.available or not can_continue(self.ctx) or crew.starting is not None:
            return False
        if getattr(self, "syncing", False):
            return False   # a round is under way (the looks after a stop come close together)
        queue = list(self.sync_candidates())
        self.syncing = True

        def step():
            if not queue or crew.starting is not None:
                self.syncing = False
                self.draw()
                if done is not None:
                    done()
                return
            world = queue.pop(0)
            world_id = world["worldId"]

            def listed(reply, error, code):
                latest = None if error else newest_save(reply)
                remember = getattr(crew, "remember", None)
                if not error and callable(remember):
                    remember(world_id, latest, world.get("hostName"), ever_saved(reply, world),
                             online=world.get("hostOnline"))
                if latest is not None and crew.has_save(world_id, latest["sha256"]):
                    # Here already (e.g. it came with Start here): make sure sharever.app knows this PC has it.
                    copied = getattr(crew, "copied", None)
                    if callable(copied):
                        copied(world_id, latest)   # once: save_reports skips a save it reported already
                if latest is None or crew.has_save(world_id, latest["sha256"]):
                    step()
                    return
                # Each round asks Sharever Network whether a PC sends this save to this PC now (the send at
                # Save and stop, or Send save to… chosen there), whatever the save's age or sharever.app's
                # online flag: a send waits for nobody (K2, 0.4.9). Nothing is requested: no background pulls.
                if not crew.fetch_latest(world_id, latest, lambda error, code: (self.draw(), step()),
                                         request=False, quiet=True):
                    step()
                else:
                    self.draw()

            if not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
                step()

        step()
        return True

    def check_seeds(self, done=None):
        """The host side of a stopped world's last save: once sharever.app lists a crew copy of it, this PC
        stops offering it (replication.Seed). A newer save made on another PC ends it too."""
        social, crew = self.social, getattr(self.ctx, "crew", None)
        sender = getattr(crew, "sender", None)
        seeds = list(getattr(sender, "seeds", {}).values()) if sender is not None else []
        if social is None or not self.available or not seeds:
            return False

        def step():
            if not seeds:
                self.draw()
                if done is not None:
                    done()
                return
            seed = seeds.pop(0)

            def listed(reply, error, code):
                if not error:
                    copies = crew_copies(reply)
                    latest = newest_save(reply)
                    mine = sender.latest.get(seed.world_id) or {}
                    rows = (reply or {}).get("snapshots")
                    has, theirs = (save_guard.confirmation(crew, seed, rows)
                                   if seed.sha256.lower() in copies else (False, False))
                    said = (getattr(sender, "done", None) or {}).get(seed.world_id) == seed.sha256
                    lost = (getattr(sender, "lost", None) or {}).get(seed.world_id) == seed.sha256
                    if has and (not said or lost):
                        # once: the seed stays, held for requests
                        sender.confirmed(seed.world_id, seed.sha256, **({"theirs": True} if theirs else {}))
                        name = (self.by_id().get(seed.world_id) or {}).get("name")
                        self.ctx.toast(f"Your crew has the last save of {name or 'your world'} ✓",
                                       "Any crew PC can start it now and continue where you stopped.", "success")
                    elif latest is not None and latest["hostEpoch"] > int(mine.get("hostEpoch") or 0):
                        sender.drop(seed.world_id)   # someone continued it elsewhere since
                    elif said:
                        # "crew has a copy ✓" is said from the answer that confirmed it: every later answer is held
                        # against it, so the line never outlives the copy (that PC left, or has another save since).
                        now = save_guard.crew_copy_now([row for row in rows if isinstance(row, dict)]
                                                       if isinstance(rows, list) else None, seed.sha256)
                        seen = getattr(getattr(crew, "log", None), "crew_seen", None)
                        if now is not None and not now[0] and not has:
                            if callable(getattr(sender, "not_there_now", None)):
                                sender.not_there_now(seed.world_id, seed.sha256)
                        elif has and callable(seen):
                            seen(seed.world_id, seed.sha256)
                step()

            if not social.call("worlds/snapshots", {"worldId": seed.world_id}, listed, "check this world’s saves"):
                step()

        step()
        return True

    def stop(self, world):
        social, world_id = self.social, world.get("worldId")
        name = world.get("name") or "the world"
        if social is None or not world_id or world_id in self.starting:
            return
        if not confirm(self.window(), f"Stop {name}?", "Connect saves it first. Everyone playing will be disconnected.",
                       "Save and stop", picture=world_picture(world.get("mapId"))):
            return

        def done(result, error):
            self.starting.discard(world_id)
            if error:
                self.ctx.toast(f"Couldn’t stop {name}", error, "error")
            else:
                self.ctx.toast(f"Stopping {name}", "Connect saves it first, then stops it.", "info")
            self.loaded_at = 0.0
            self.load()

        if social.request_world(world_id, "stop", done):
            self.starting.add(world_id)
            self.draw()

