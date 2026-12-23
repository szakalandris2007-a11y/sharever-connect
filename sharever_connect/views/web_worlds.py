"""Worlds on sharever.app, for the one list on Worlds (contract 2.8, appParity).

Connect is a channel to the website: it shows every world the player can see on sharever.app with
the site's own status ("Running on Anna's PC", "Host PC offline"), and starts, stops and joins them.
Making and changing worlds (settings, mods, members, privacy, backups, delete) happens on
sharever.app. The list loads when Worlds opens or Connect's window comes back to the front, then every
LIST_GAP seconds while Worlds is on screen (BUSY_GAP while a world starts or stops somewhere), and
right after this PC's own Start or Stop. The site allows 30 calls a minute; this stays well under.

A start is one PC's at a time. From contract 2.11 sharever.app says so in the list: effectiveStatus is
"starting" from the click on (claim, then prepare, apply settings and start), with startingOn (which PC)
and step, so every other PC shows "Starting on Anna’s PC · Preparing files and mods" and no Start. A 2.10
site says it only when a Start is refused (conflict, reason busy): Worlds then shows the same for HOLD_BUSY.
"""

import logging
import time
import uuid

from PySide6.QtCore import QObject, Signal

from ..components import button, confirm, plain_tip, tip_words
from ..crew_hosting import FINAL_SAVE_RETRY, FINAL_SAVE_WAIT, PUSH_WINDOW
from ..words import pc_words
from .state import OFFLINE_HOST, OFFLINE_JOIN, appearing_offline
from .common import HOSTING as HOSTING_PAGE   # where "Get this PC ready" downloads the server files

LIST_GAP = 10          # seconds between automatic reloads of the list while Worlds is on screen
BUSY_GAP = 5           # ... while a world starts or stops somewhere
LOAD_DEADLINE = 60     # a list read with no answer this long is given up, so the list never stops loading
FOCUS_GAP = 3          # a reload when the window comes back, unless the list is this fresh
STATUS_TONES = {"running": "success", "starting": "warning", "preparing": "warning", "stopping": "warning",
                "stuck": "warning",
                "error": "error", "needs_attention": "error", "host_offline": "error"}
STATUS_WORDS = {"not_started": "Not started yet", "preparing": "Preparing", "starting": "Starting",
                "running": "Running", "stopping": "Stopping", "stopped": "Stopped", "error": "Needs attention",
                "needs_attention": "Needs attention", "host_offline": "Host PC offline",
                "stuck": "Stuck"}
EDITORS = ("owner", "admin")
STEP_WORDS = {"claim": "Getting ready", "prepare": "Preparing files and mods", "applyconfig": "Applying settings",
              "start": "Starting the server"}
HOLD_BUSY = 120        # seconds a 2.10 site's "it's starting elsewhere" refusal keeps Start off here
WAIT_FOR_PC_RETRY = 30  # seconds between claims while the player waits for the last host's final save (2.13)
WAIT_FOR_PC_LIMIT = 10 * 60   # then the choice comes back: continue from the last save sharever.app knows, or wait
STARTING = ("starting", "preparing")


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
    if (out.get("status") in ("error", "needs_attention") and not world.get("startLock")
            and not isinstance(on, dict) and not world.get("hostIsThisDevice")):
        # A start that failed earlier, with nothing running or held now (0.4.9: test5 stayed a red "Needs
        # attention" on every PC after the laptop's start failed). Calm and true: stopped, why, and what to do.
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
    """The status pill's words: who and what, short enough for the narrowest window ("Starting on Anna’s PC").
    The step of a start goes on its own line under the name (``step_line``)."""
    status = world.get("status") or ""
    if status in STARTING or status in ("running", "stopping"):
        host = world.get("startingName") if status in STARTING else None
        host = host or world.get("hostName")
        verb = {"running": "Running", "stopping": "Stopping"}.get(status, "Starting")
        if starts_here(world) and (status in STARTING or world.get("hostIsThisDevice")):
            return f"{verb} on this PC"
        if host:
            return f"{verb} on {pc_words(short_name(host))}"
        return verb
    return status_text(world)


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
    return f"It’s running on {where}. Only one PC can host a world at a time: stop it there first to start it here."


RUNNING = ("running", "starting", "preparing", "stopping")


def starting_text(world):
    """Why Start is off while another PC starts the world."""
    host = world.get("startingName") or world.get("hostName")
    step = step_text(world.get("step"))
    who = f"{host} is starting it on their PC right now" if host else "Another PC is starting it right now"
    return (f"{who}{f' ({step.lower()})' if step else ''}. Only one PC can host a world at a time: "
            "you can join as soon as it’s running.")


def host_blocked_reason(ctx):
    """Why this PC can't host a world right now ("" when it can)."""
    hosting, prep = getattr(ctx, "hosting", None), getattr(ctx, "preparation", None)
    if hosting is None or prep is None:
        return "Hosting isn’t available in this build."
    if prep.busy:
        return "Wait for the ARK server files to finish downloading on this PC."
    if not prep.ready:
        return "Download the ARK server files on this PC first: press Get this PC ready on Home."
    session = getattr(getattr(ctx, "social", None), "session", None)
    if appearing_offline(ctx):
        return OFFLINE_HOST
    if getattr(session, "host_opt_out", None) is True:
        return "Hosting on your PCs is turned off. Turn off “Don’t host on my PCs” in Settings first."
    if hosting.busy:
        return "Connect is still busy with another task. Try again in a moment."
    active = hosting.active()
    if active is None:
        return "Connect is still checking whether a world is running on this PC. Try again in a few seconds."
    if active:
        return "Save and stop the world running on this PC first. One world can run at a time."
    return ""


ASK_OWNER = "Only the world’s owner or an admin can start it on its host PC. Ask the owner or host to start it."


# 0.5.2: Join stays on while ARK is open. It connects this PC, and ARK's next Refresh lists the world. Before (0.4.9) it
# waited until ARK closed, so a friend already in ARK looked for the world there in vain.
ARK_OPEN_JOIN = ("ARK is already open: Join connects this PC to the world and shows how to find it in ARK. ARK stays "
                 "open.")
OTHER_VISIT = "You’re in another world through Sharever Network. Leave it first, then join this one."
# canJoin false says only that sharever.app won't let this account join now, never why (21 Dec: for a day the
# server sent false for every world), so the words don't guess a cause such as not being added.
NO_JOIN = "sharever.app doesn’t let you join this world right now. Join turns on by itself when it does."
SAVES_UNCHECKED = ("Connect couldn’t check which save is the newest, so it didn’t start the world from the copy on "
                   "this PC. Nothing changed. Try again in a moment.")
HOST_AWAY = ("The host PC isn’t reachable through Sharever Network yet. Join turns on by itself as soon as it is, "
             "usually within a minute of the world starting.")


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


def gap_words(seconds):
    """"40 minutes", "3 hours", "2 days"."""
    if seconds < 3600:
        count, unit = max(1, round(seconds / 60)), "minute"
    elif seconds < 86400:
        count, unit = round(seconds / 3600), "hour"
    else:
        count, unit = round(seconds / 86400), "day"
    return f"{count} {unit}{'' if count == 1 else 's'}"


def lost_words(ctx, world_id):
    """What continuing from this PC's copy loses, as plainly as Connect knows it: the age of this PC's copy
    against the newest save sharever.app lists (worlds/snapshots)."""
    from datetime import datetime
    from ..crew_hosting import saved_ago
    from ..words import pc_words

    def stamp(value):
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError):
            return None

    crew = getattr(ctx, "crew", None)
    try:
        copy = crew.copy_for(world_id) or {}
        known = (getattr(crew, "known", {}) or {}).get(str(world_id).lower()) or {}
    except Exception:   # noqa: BLE001 - the words fall back to the plain warning
        copy, known = {}, {}
    latest = known.get("latest") or {}
    mine, newest = stamp(copy.get("savedAt")), stamp(latest.get("savedAt"))
    final = "Everyone loses that progress, and it can’t be undone."
    if mine is None or newest is None or newest <= mine:
        return f"Anything played after your copy was made is lost. {final}"
    where = pc_words(known.get("host"), "another crew PC")
    return (f"Your copy is from {saved_ago(copy.get('savedAt'))}. The newest save, on {where}, is "
            f"{gap_words(newest - mine)} newer. {final}")


def can_continue(ctx):
    """True when this PC can fetch a crew world's newest save from the crew (contract 2.7)."""
    crew = getattr(ctx, "crew", None)
    return bool(crew is not None and getattr(crew, "available", False) is True and getattr(crew, "can_pull", False) is True)


ASK_HOST = "Viewers can’t host this world. Ask the owner to start it."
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
        return (f"The newest save from {where} may be missing: its last save never reached sharever.app. "
                f"Clear and start here continues from the save on this PC; anything played on {where} after it is "
                f"lost. Or wait for {where}: open Connect there, and its last save comes along.")
    if world.get("hostIsThisDevice") and not (lock or {}).get("deviceName"):
        # This PC's own start never finished (Connect closed mid-start): Connect reports it within a minute.
        return ("A start on this PC didn’t finish when Connect last closed, and sharever.app still waits for it. "
                "Connect tells sharever.app within a minute, then you can start it again. Nothing was lost.")
    where = lock_holder(world, lock)
    text = (f"A start on {where} didn’t finish, and sharever.app still keeps the world for that PC. Open "
            f"Connect on {where}: Connect 0.4.8 or newer clears this by itself within a minute. Nothing was lost.")
    if world.get("role") in EDITORS:
        text += " If that PC is gone for good, recover the world on sharever.app."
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
    """{"sha256", "sizeBytes", "hostEpoch"} of the newest save a host made, from worlds/snapshots, or None."""
    items = [item for item in (reply or {}).get("snapshots") or () if isinstance(item, dict)
             and item.get("sha256") and isinstance(item.get("sizeBytes"), int) and isinstance(item.get("hostEpoch"), int)]
    sources = [item for item in items if item.get("role") in (None, "source")] or items
    if not sources:
        return None
    best = max(sources, key=lambda item: (item["hostEpoch"], str(item.get("createdAt") or "")))
    return {"sha256": best["sha256"], "sizeBytes": best["sizeBytes"], "hostEpoch": best["hostEpoch"],
            "savedAt": best.get("createdAt"), "snapshotId": best.get("snapshotId")}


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
    """Viewers never host; for everyone else sharever.app decides when the claim arrives."""
    return world.get("role") != "viewer"


def start_plan(ctx, world):
    """How Start works for a web world, as (mode, reason why it can't now or ""):

    * "here": this PC becomes the host (the world has no host yet, its host PC is offline, or a crew
      member continues it while the host PC isn't running it, from a copy here or one from the crew);
    * "request": sharever.app starts it on the host PC it has (owners and admins only);
    * "ask": a crew member without a copy: only the owner or an admin can start it on its host;
    * None while it starts, runs or stops."""
    status = world.get("status") or ""
    if status in RUNNING:
        return None, ""
    lock = start_lock(world)
    if lock is not None and lock.get("reason") != "starting":
        return "stuck", stuck_text(world, lock)
    hosted = world.get("hostIsThisDevice") or (world.get("hostDeviceId") and status != "host_offline"
                                                and world.get("hostOnline") is not False)   # 2.10
    if not can_host(world):
        return "ask", ASK_HOST
    if not hosted:
        return "here", host_blocked_reason(ctx)
    if world.get("role") in EDITORS:
        return "request", ""
    if has_copy(ctx, world.get("worldId")) or can_continue(ctx):
        # A crew PC continues a stopped world here: with its own copy, or with the newest save it gets
        # from an online crew PC first (sharever.app names it with needs_latest_save).
        return "here", host_blocked_reason(ctx)
    return "ask", ASK_OWNER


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
        self.loading = False
        self.starting = set()       # world ids with a start (or stop) on its way
        self.fetching = set()       # world ids whose latest save Connect is getting ("Get latest save")
        self.start_failure = None   # {"world", "name", "step", "reason", "at"}: the last start here that stopped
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
                        "actions": tuple(actions)}

    def unblock(self):
        if self.blocked is not None:
            self.awaiting.pop(self.blocked.get("worldId"), None)
            if self.blocked.get("wait"):
                self.stop_wait(self.blocked["wait"])   # Close on a wait's card ends the wait: nothing runs unseen
        self.blocked = None
        self.draw()

    def await_save(self, world, name, reason):
        """The newest save is on a crew PC that isn't online: nothing failed, nothing started. One calm card
        says where the save is and what to do: press Start again once that PC is online (Start stays on, F2
        0.4.9), or have it start as soon as a save sent to this PC is in (0.4.8 showed a red "Starting TEST2
        didn't finish" at Getting ready)."""
        world_id = str(world.get("worldId") or "").lower()
        entry = self.awaiting.setdefault(world_id, {"name": name, "auto": False})

        def toggle(w=world):
            item = self.awaiting.get(world_id)
            if item is not None:
                item["auto"] = not item["auto"]
                self.await_save(w, name, reason)
                self.draw()

        first = (("Don’t start it by itself", toggle, "secondary") if entry["auto"] else
                 ("Start it when the save arrives", toggle, "secondary"))
        then = (f"{name} starts here as soon as the save is in (for example after Send save to… on that PC)."
                if entry["auto"] else "Press Start again once that PC is online with Sharever Connect.")
        self.block(world, f"Waiting for the newest save of {name}",
                   f"{reason} {then} Nothing was lost.",
                   (first,))   # no link out to sharever.app (build12)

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
                    or world.get("hostIsThisDevice")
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
        if confirm(self.window(), f"Continue {name} from the save on this PC?",
                   f"Connect found a save of {name} on this PC ({found_saves.describe(item)}). sharever.app doesn’t "
                   "list a PC that holds its newest save, so this PC can continue the world from this one and "
                   "become its host. The save is used as it is: nothing is deleted.",
                   "Continue from this save"):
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
            has_save = getattr(crew, "has_save", None)
            if not latest or not callable(has_save) or not has_save(world_id, latest.get("sha256")):
                continue
            self.awaiting.pop(world_id, None)
            if (self.blocked or {}).get("worldId") == world_id:
                self.blocked = None
            name = entry.get("name") or world.get("name") or "the world"
            if entry.get("auto"):
                self.start(world)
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
                       (first, (f"Wait for {where}".replace("&", "&&"), wait, "secondary")))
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
            text = (f"{name} stopped on {who} a moment ago. It starts here once that last save is in, so nothing "
                    f"is lost. Connect asks again every {FINAL_SAVE_RETRY} seconds.")
        else:
            title = f"Waiting for {who}"
            text = (f"{name} starts here once {who} sends its last save. Open Connect on {who} if it’s off. "
                    f"Connect asks again every {WAIT_FOR_PC_RETRY} seconds, for up to {WAIT_FOR_PC_LIMIT // 60} "
                    "minutes.")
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
            world = {**world, "startLock": None, "hostDeviceId": None}   # the lock is what Connect waits out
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
        text = (f"The newest save from {where} may be missing. This continues from the save on this PC; "
                f"anything played on {where} after that is lost." if lock.get("detail") == "final_save_unconfirmed"
                else f"The start on {where} never finished, and that PC isn’t running the world. This PC starts "
                "it from the newest save sharever.app knows. If that PC played on after its last save reached "
                "sharever.app, that part is lost.")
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
            out.append(world)
        return out

    def asked_here(self):
        """World ids whose Start was pressed here and that this PC is to host, until sharever.app answers."""
        found = []
        for world_id in self.starting - self.fetching:   # also a Stop, and Get latest save, on their way
            world = self.by_id().get(str(world_id).lower())
            if world is not None and world.get("status") not in RUNNING and (
                    world.get("hostIsThisDevice") or start_plan(self.ctx, world)[0] == "here"):
                found.append(world_id)
        return found

    def starting_here(self, world):
        if self.started_here is not None and self.started_here[0] == (world.get("name") or "this world"):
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

    def window(self):
        return self.host.window()

    def refresh(self, load=False, gap=None):
        """With ``load`` (the page opened or is on screen), load when it's due."""
        if gap is None:
            changing = any(world.get("status") in ("starting", "preparing", "stopping") for world in self.worlds)
            gap = BUSY_GAP if changing or self.starting else LIST_GAP
        stuck = self.loading and time.monotonic() - getattr(self, "loading_since", 0.0) > LOAD_DEADLINE
        if load and self.available and (not self.loading or stuck) and time.monotonic() - self.loaded_at >= gap:
            self.load()

    def load(self):
        if self.loading and time.monotonic() - getattr(self, "loading_since", 0.0) > LOAD_DEADLINE:
            log.warning("worlds/list had no answer in %s s; reading it again", LOAD_DEADLINE)
            self.loading = False   # a lost answer must not stop the list (and who is online) for good
        if not self.available or self.loading:
            return False
        token = object()
        self.load_token = token

        def done(reply, error, code):
            if getattr(self, "load_token", None) is not token:
                return   # a read given up on: a newer one is on its way
            self.loading = False
            back = False
            if error:
                self.error = error
            else:
                back, self.error = bool(self.error), ""
                self.loaded_at = time.monotonic()
                site = [world for world in (reply.get("worlds") or []) if isinstance(world, dict)]
                self.site = {str(world.get("worldId") or "").lower(): world for world in site}
                self.worlds = self.shown(site)
                summary = join_summary(site)
                if summary != getattr(self, "_join_summary", None):
                    self._join_summary = summary
                    log.info("worlds/list: %s", summary)
                self.check_awaiting()
                self.check_waits()
                self.find_saves()
            self.changed.emit()
            mods = getattr(self.ctx, "client_mods", None)
            if back and mods is not None and callable(getattr(mods, "catch_up", None)):
                mods.catch_up()   # sharever.app answers again: world mod lists older than 5 minutes are read

        self.loading = True
        self.loading_since = time.monotonic()
        if not self.social.call("worlds/list", {}, done, "load your worlds"):
            self.loading = False
            return False
        self.changed.emit()
        return True

    def by_id(self):
        return {str(world.get("worldId") or "").lower(): world for world in self.worlds}

    def draw(self):
        self.changed.emit()

    def play_button(self, world):
        """Start (or Stop) for a web world, whether or not it has ever run on this PC."""
        name, world_id = world.get("name") or "this world", world.get("worldId")
        status = world.get("status") or ""
        waiting = world_id in self.starting
        if status == "running" and not world.get("hostIsThisDevice"):
            # Someone else's PC hosts it: the one thing to do here is join. Stop sits in More for editors.
            return self.join_button(world)
        if status == "running":
            action = button("Stopping…" if waiting else "Stop", lambda checked=False, w=world: self.stop(w), "secondary")
            action.setEnabled(not waiting)
            action.setToolTip(plain_tip(f"Save and stop {name}, wherever it’s running"))
        elif status in RUNNING:
            if starts_here(world) and world.get("hostIsThisDevice"):
                return None    # Hosting and the step card show it
            if starts_here(world):
                action = button("Starting…", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip(plain_tip(f"This PC is starting {name}."))
            else:
                # Another PC starts or stops it: Start is shown but off, with the reason, on every other PC.
                action = button("Start", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip(plain_tip(elsewhere_text(world)))
        elif str(world_id or "").lower() in self.found and world_id not in self.starting:
            action = button("Use the save on this PC…", lambda checked=False, w=world: self.use_found(w),
                            "primary", "Play")
            action.setToolTip(plain_tip(f"Connect found a save of {name} on this PC. Continue the world from it "
                                        "here."))
        else:
            mode, reason = start_plan(self.ctx, world)
            clearable = mode == "stuck" and (start_lock(world) or {}).get("clearable") is True
            action = button("Starting…" if waiting else "Clear and start here…" if clearable else
                            "Start here" if mode == "here" and world.get("hostDeviceId")
                            else "Start", lambda checked=False, w=world: self.start(w), "primary", "Play")
            action.setEnabled(not waiting and (mode not in ("ask", "stuck") or clearable))
            action.setToolTip(plain_tip(reason or (
                "This PC becomes the host and starts the world. Your crew can join as soon as it’s running."
                if mode == "here" else f"sharever.app starts {name} on its host PC.")))
        action.setAccessibleName(f"{action.text()} {name}")
        action.setProperty("web", True)   # a sharever.app row's action, told apart from this PC's own worlds
        return action

    def join_button(self, world):
        """Join for a world running on another PC, through Sharever Network."""
        from .network import join_friend
        name = world.get("name") or "this world"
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
                          "Opens ARK and joins this world "
                                                                               "through Sharever Network, Connect’s "
                                                                               "private link between "
                                                                               "you and your friends. The first "
                                                                               "join can take a few "
                          "minutes while ARK loads." if crew is not None else
                          "Connect can’t reach this world yet. It will try again automatically in a few seconds.")
        action.setAccessibleName(f"Join {name}")
        if not action.isEnabled():
            action.setProperty("why", tip_words(action.toolTip()))
        self._note_join(world, ("J08 joinable, ARK is open on this PC" if ark_open else "J01 joinable")
                        if action.isEnabled() else
                        "J02 offline" if offline else "J03 refused by sharever.app" if refused else
                        "J04 another join or visit under way" if joining or elsewhere else
                        "J05 host not reachable through Sharever Network yet (canJoin false)" if host_away else
                        "J06 no ports from Sharever Network yet")
        return action

    def _note_join(self, world, state):
        """Why Join is (not) on, logged once per change (0.4.9: a disabled Join left no trace)."""
        notes = self.__dict__.setdefault("_join_notes", {})
        world_id = str(world.get("worldId") or "")
        if notes.get(world_id) != state:
            notes[world_id] = state
            log.info("Join for %s: %s", world_id[:8], state)

    def can_stop(self, world):
        """Stop is for editors, or for the PC that runs the world."""
        return world.get("status") == "running" and (world.get("role") in EDITORS or world.get("hostIsThisDevice"))

    def start(self, world, continue_from_last=False, followed=False):
        """Start a web world. ``followed``: the Mods Follow step before it is done (mods_follow.before_start), and
        the checks the player already answered aren't asked again."""
        social, world_id = self.social, world.get("worldId")
        name = world.get("name") or "the world"
        if social is None or not world_id or (world_id in self.starting and not continue_from_last):
            return
        mode, reason = start_plan(self.ctx, world)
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
            self.ctx.toast(f"{name} can’t start on this PC yet" if mode == "here" else f"Couldn’t start {name}",
                           reason, "warning")
            return
        if mode == "here" and not continue_from_last and not followed:
            from ..ark_hosting import memory_gib, memory_precheck
            check = memory_precheck()
            known = memory_gib()
            if known is not None:
                log.info("Start %s here: %.1f GB of %.0f GB memory free", world_id, known[1], known[0])
            if check is not None and not confirm(self.window(), check[0], check[1], "Start anyway"):
                log.info("Start %s here: not started, little free memory (the player chose to wait)", world_id)
                return
            # The player on this PC plays too: say so when this PC's ARK lacks the map (0.4.9). Hosting
            # itself never needs the DLC, so Start stays possible.
            from ..map_access import MISSING, check_map
            state, words = check_map(world.get("mapId") or "", world.get("name") or "This world")
            if state == MISSING and not confirm(
                    self.window(), "This PC’s ARK doesn’t have this map",
                    words.replace("so you can’t join", "so you can’t play it on this PC") +
                    " The server starts anyway; friends who have the map can join.", "Start anyway"):
                log.info("Start %s here: not started, the map isn't on this PC (the player chose to wait)", world_id)
                return

        route = {"crew": False}   # True when CrewHosting claims (it waits for a final save itself)

        def finish(error, code=None):
            if error:
                log.warning("Start %s (%s): %s – %s", world_id, mode, code or "error", error)
            else:
                log.info("Start %s (%s): sharever.app accepted it", world_id, mode)
            self.starting.discard(world_id)
            if self.settle_wait(world, name, error, code, route["crew"]):
                return
            if not error and (mode == "here" or world.get("hostIsThisDevice")):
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
                if has_copy(self.ctx, world_id) and not host_blocked_reason(self.ctx) and confirm(
                        self.window(), f"Start {name} here?", "Only the owner or an admin can start it on its "
                        "host PC. This PC has a copy of it, so it can host the world instead.", "Start here"):
                    self.start({**world, "hostDeviceId": None}, continue_from_last)
                    return
                error = ASK_OWNER
            elif (code == "needs_latest_save" and not continue_from_last and has_copy(self.ctx, world_id)
                  and world.get("role") in ("owner", "admin")):   # sharever.app lets only them (20 Dec)
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If that PC stays off, you can continue from the copy on this PC instead. "
                           f"{lost_words(self.ctx, world_id)}",
                           "Continue from my copy"):
                    self.start(world, continue_from_last=True)
                    return
            if code == "needs_latest_save" and continue_from_last and str(world_id).lower() in self.found:
                self.ctx.toast(f"{name} can’t continue from this PC’s save yet",
                               "sharever.app doesn’t accept a save found on this PC yet. It stays safe here: "
                               "don’t delete it.", "warning")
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
            elif code == "fenced" or (code == "starting_elsewhere" and self.site_minor() >= EFFECTIVE_MINOR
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
                           "Only one PC can host a world at a time. You can join as soon as it’s running.")
            elif code == "running_elsewhere":
                self.block(listed, f"{name} is already running", error or "It runs on another PC. Join it instead.")
            elif code == "not_ready":
                self.ctx.toast(f"{name} can’t start on this PC yet", "Connect needs the ARK server files first: "
                               "about 36 GB, usually 10–15 minutes.", "warning",
                               ("Get this PC ready", lambda: self.ctx.open_view(HOSTING_PAGE)))
            elif error and self.start_failure is not None and self.start_failure.get("world") is world:
                pass   # the start card already says where it stopped and why, with Try again: no toast besides
            elif code == "busy" and error:
                self.ctx.toast(f"{name} waits a moment", error, "info", ("Try again", lambda w=world: self.start(w)))
            elif code == "interrupted":
                self.ctx.toast(f"Couldn’t start {name} yet", error, "warning",
                               ("Try again", lambda w=world: self.start(w)))
            elif error:
                self.ctx.toast(f"Couldn’t start {name}", coded(error, code), "error")
            elif mode == "here":
                self.ctx.toast(f"Starting {name} on this PC", "sharever.app is getting this PC ready. You’ll "
                               "see it on Hosting once it’s running.", "success")
            else:
                self.ctx.toast(f"Starting {name}", "sharever.app starts it on its host PC.", "info")
            self.loaded_at = 0.0
            if not self.load():
                self.draw()   # a read is under way already: the answer to this start shows now all the same

        # Mods Follow: on the PC that hosts it, a followed list's newer revision becomes the world's mods first
        # (views/mods_follow.py). The world starts either way; the button says "Starting…" meanwhile.
        if not followed:
            from .mods_follow import before_start

            def then():
                self.starting.discard(world_id)
                self.start(world, continue_from_last, followed=True)

            self.starting.add(world_id)
            if before_start(self, self.ctx, world, mode, then):
                self.draw()
                return
            self.starting.discard(world_id)
        self.start_failure = None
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
                                          continue_from_last=continue_from_last, need_copy=False, latest=latest)
                if not started and not answered:
                    # Another world is on its way in: say so instead of leaving the button on "Starting…".
                    self.starting.discard(world_id)
                    self.ctx.toast(f"Couldn’t start {name} yet", "Connect is already starting another world here. "
                                   "Try again once it’s running.", "info")
                self.draw()

            def unchecked():
                # Handover safety (20 Dec, the owner: "nothing may be lost, no throwback"): without sharever.app's
                # list of saves, this PC can't know its copy is the newest, so nothing is put in place.
                log.warning("Start %s here: the list of saves couldn't be read; not started", world_id)
                self.starting.discard(world_id)
                self.ctx.toast(f"Couldn’t start {name} yet", SAVES_UNCHECKED, "warning",
                               ("Try again", lambda w=world: self.start(w)))
                self.draw()

            def listed(reply, error, code):
                if error:
                    unchecked()
                    return
                latest = newest_save(reply)
                remember = getattr(crew, "remember", None)
                if callable(remember):
                    remember(world_id, latest, world.get("hostName"), ever_saved(reply, world),
                             online=world.get("hostOnline"))
                go(latest)

            if continue_from_last:
                go(None)   # the player chose this PC's copy, knowing newer play elsewhere is lost
            elif not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
                unchecked()
            return
        if mode == "here":
            sent = social.claim_host(world_id, continue_from_last,
                                     lambda epoch, error, code, latest=None: finish(error, code))
        else:
            sent = social.request_world_code(world_id, "start", lambda result, error, code: finish(error, code))
        if not sent:
            self.ctx.toast("Try again in a moment", "Sign in to your Sharever account first.", "info")
            return
        self.starting.add(world_id)
        self.draw()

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
                and world.get("hostDeviceId") and can_host(world) and world.get("worldId")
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
                    if seed.sha256.lower() in copies and (getattr(sender, "done", None) or {}).get(seed.world_id) != seed.sha256:
                        sender.confirmed(seed.world_id, seed.sha256)   # once: the seed stays, held for requests
                        name = (self.by_id().get(seed.world_id) or {}).get("name")
                        self.ctx.toast(f"Your crew has the last save of {name or 'your world'} ✓",
                                       "Any crew PC can start it now and continue where you stopped.", "success")
                    elif latest is not None and latest["hostEpoch"] > int(mine.get("hostEpoch") or 0):
                        sender.drop(seed.world_id)   # someone continued it elsewhere since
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
                       "Save and stop"):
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

