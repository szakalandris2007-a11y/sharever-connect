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

import time

from PySide6.QtCore import QObject, Signal

from ..components import button, confirm
from .state import OFFLINE_HOST, OFFLINE_JOIN, appearing_offline
from .common import HOSTING as HOSTING_PAGE   # where "Get this PC ready" downloads the server files

LIST_GAP = 10          # seconds between automatic reloads of the list while Worlds is on screen
BUSY_GAP = 5           # ... while a world starts or stops somewhere
FOCUS_GAP = 3          # a reload when the window comes back, unless the list is this fresh
STATUS_TONES = {"running": "success", "starting": "warning", "preparing": "warning", "stopping": "warning",
                "error": "error", "needs_attention": "error", "host_offline": "error"}
STATUS_WORDS = {"not_started": "Not started yet", "preparing": "Preparing", "starting": "Starting",
                "running": "Running", "stopping": "Stopping", "stopped": "Stopped", "error": "Needs attention",
                "needs_attention": "Needs attention", "host_offline": "Host PC offline"}
EDITORS = ("owner", "admin")
STEP_WORDS = {"claim": "Getting ready", "prepare": "Preparing files and mods", "applyconfig": "Applying settings",
              "start": "Starting the server"}
HOLD_BUSY = 120        # seconds a 2.10 site's "it's starting elsewhere" refusal keeps Start off here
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
        where = "on this PC" if starts_here(world) else f"on {host}’s PC" if host else ""
        return " · ".join(part for part in (f"Starting {where}".strip(), step) if part)
    if status in ("running", "stopping"):
        verb = "Running" if status == "running" else "Stopping"
        if world.get("hostIsThisDevice"):
            return f"{verb} on this PC"
        if host:
            return f"{verb} on {host}’s PC"
    return word


def elsewhere_text(world):
    """Why Start isn't offered while another PC runs, starts or stops the world ("" when none does)."""
    if world.get("status") not in RUNNING or starts_here(world):
        return ""
    if world.get("status") in STARTING:
        return starting_text(world)
    host = world.get("hostName")
    where = f"{host}’s PC" if host else "another PC"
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


NO_JOIN = "sharever.app doesn’t let you join this world. Ask its owner to add you."


def joinable(ctx, world_id):
    """The CrewWorld to join for ``world_id`` from Sharever Network's joinable list, or None while it can't be
    joined (not announced yet, no ports)."""
    model = getattr(ctx, "crew_worlds", None)
    wanted = str(world_id or "").lower()
    for world in (model.worlds() if model is not None else ()):
        if world.world_id.lower() == wanted:
            return world if world.target() is not None else None
    return None


def has_copy(ctx, world_id):
    """True when this PC keeps a crew copy of the world (so it can continue it here)."""
    crew = getattr(ctx, "crew", None)
    try:
        return bool(crew is not None and crew.available and crew.copy_for(world_id))
    except Exception:
        return False


def can_continue(ctx):
    """True when this PC can fetch a crew world's newest save from the crew (contract 2.7)."""
    crew = getattr(ctx, "crew", None)
    return bool(crew is not None and getattr(crew, "available", False) is True and getattr(crew, "can_pull", False) is True)


ASK_HOST = "Viewers can’t host this world. Ask the owner to start it."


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
        self.started_here = None    # (name, monotonic time, phase then) of the last start this PC hosts: Worlds
                                    # shows its steps from the click on
        self.held = {}              # world id -> (who starts it, monotonic deadline): a 2.10 site refused a Start
                                    # because another PC is starting it (HOLD_BUSY)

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
            held = self.held.get(key)
            if held is not None and (now >= held[1] or world.get("status") in RUNNING):
                self.held.pop(key, None)
                held = None
            if held is not None:
                world = {**world, "siteStatus": world.get("status"), "status": "starting",
                         "startingName": held[0], "startingHere": False}
            out.append(world)
        return out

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
        if load and self.available and not self.loading and time.monotonic() - self.loaded_at >= gap:
            self.load()

    def load(self):
        if not self.available or self.loading:
            return False

        def done(reply, error, code):
            self.loading = False
            if error:
                self.error = error
            else:
                self.error = ""
                self.loaded_at = time.monotonic()
                site = [world for world in (reply.get("worlds") or []) if isinstance(world, dict)]
                self.site = {str(world.get("worldId") or "").lower(): world for world in site}
                self.worlds = self.shown(site)
            self.changed.emit()

        self.loading = True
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
            action.setToolTip(f"Save and stop {name}, wherever it’s running")
        elif status in RUNNING:
            if starts_here(world) and world.get("hostIsThisDevice"):
                return None    # Hosting and the step card show it
            if starts_here(world):
                action = button("Starting…", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip(f"This PC is starting {name}.")
            else:
                # Another PC starts or stops it: Start is shown but off, with the reason, on every other PC.
                action = button("Start", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip(elsewhere_text(world))
        else:
            mode, reason = start_plan(self.ctx, world)
            action = button("Starting…" if waiting else "Start here" if mode == "here" and world.get("hostDeviceId")
                            else "Start", lambda checked=False, w=world: self.start(w), "primary", "Play")
            action.setEnabled(not waiting and mode != "ask")
            action.setToolTip(reason or ("This PC becomes the host and starts the world. Your crew can join as "
                                         "soon as it’s running." if mode == "here" else
                                         f"sharever.app starts {name} on its host PC."))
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
        action = button("Join", lambda checked=False, c=crew: c is not None and join_friend(self.ctx, c),
                        "primary", "Play")
        offline = appearing_offline(self.ctx)
        refused = world.get("canJoin") is False        # 2.10: sharever.app says this player can't join it
        action.setEnabled(crew is not None and not joining and not offline and not refused)
        action.setToolTip(OFFLINE_JOIN if offline else NO_JOIN if refused else "Opens ARK and joins this world "
                                                                               "through Sharever Network, Connect’s "
                                                                               "private link between "
                                                                               "you and your friends. The first "
                                                                               "join can take a few "
                          "minutes while ARK loads." if crew is not None else
                          "Connect can’t reach this world yet. It will try again automatically in a few seconds.")
        action.setAccessibleName(f"Join {name}")
        return action

    def can_stop(self, world):
        """Stop is for editors, or for the PC that runs the world."""
        return world.get("status") == "running" and (world.get("role") in EDITORS or world.get("hostIsThisDevice"))

    def start(self, world, continue_from_last=False):
        social, world_id = self.social, world.get("worldId")
        name = world.get("name") or "the world"
        if social is None or not world_id or (world_id in self.starting and not continue_from_last):
            return
        mode, reason = start_plan(self.ctx, world)
        if mode is None:
            return
        if reason:
            self.ctx.toast(f"{name} can’t start on this PC yet" if mode == "here" else f"Couldn’t start {name}",
                           reason, "warning")
            return

        def finish(error, code=None):
            self.starting.discard(world_id)
            if code == "forbidden" and mode == "request":
                if has_copy(self.ctx, world_id) and not host_blocked_reason(self.ctx) and confirm(
                        self.window(), f"Start {name} here?", "Only the owner or an admin can start it on its "
                        "host PC. This PC has a copy of it, so it can host the world instead.", "Start here"):
                    self.start({**world, "hostDeviceId": None}, continue_from_last)
                    return
                error = ASK_OWNER
            elif code == "needs_latest_save" and not continue_from_last and has_copy(self.ctx, world_id):
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If that PC stays off, you can continue from the copy on this PC instead; "
                           "sharever.app allows it once the host has been offline for a while. Anything played "
                           "there after your copy was made is lost then.",
                           "Continue from my copy"):
                    self.start(world, continue_from_last=True)
                    return
            if code == "starting_elsewhere":
                # Another PC clicked Start first: sharever.app lets only one PC start a world.
                self.hold(world)
                who = self.held[str(world_id).lower()][0]
                self.ctx.toast(f"{who} is starting {name} right now" if who else f"{name} is starting on another PC",
                               "Only one PC can host a world at a time. You can join as soon as it’s running.", "info")
            elif code == "running_elsewhere":
                self.ctx.toast(f"{name} is already running", error or "It runs on another PC. Join it instead.", "info")
            elif code == "not_ready":
                self.ctx.toast(f"{name} can’t start on this PC yet", "Connect needs the ARK server files first: "
                               "about 40 GB, usually 10–15 minutes.", "warning",
                               ("Get this PC ready", lambda: self.ctx.open_view(HOSTING_PAGE)))
            elif code == "interrupted":
                self.ctx.toast(f"Couldn’t start {name} yet", error, "warning",
                               ("Try again", lambda w=world: self.start(w)))
            elif error:
                self.ctx.toast(f"Couldn’t start {name}", error, "error")
            elif mode == "here":
                self.ctx.toast(f"Starting {name} on this PC", "sharever.app is getting this PC ready. You’ll "
                               "see it on Hosting once it’s running.", "success")
            else:
                self.ctx.toast(f"Starting {name}", "sharever.app starts it on its host PC.", "info")
            self.loaded_at = 0.0
            self.load()

        if mode == "here" or world.get("hostIsThisDevice"):
            # The step card shows at once, also when sharever.app starts it on this PC as its host.
            hosting = getattr(self.ctx, "hosting", None)
            phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
            self.started_here = (name, time.monotonic(), phase)
        crew = getattr(self.ctx, "crew", None)
        if mode == "here" and crew is not None and getattr(crew, "available", False):
            # One click: sharever.app names the newest save, a crew PC sends it when this PC lacks it
            # (its progress shows on Start), Connect checks it and brings it in, then claims the host.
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

            def listed(reply, error, code):
                latest = None if error else newest_save(reply)
                if not error:
                    remember = getattr(crew, "remember", None)
                    if callable(remember):
                        remember(world_id, latest, world.get("hostName"), ever_saved(reply, world))
                go(latest)   # without the list, sharever.app's needs_latest_save names the save instead

            if continue_from_last or not world.get("hostDeviceId") or not social.call(
                    "worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
                go(None)
            return
        if mode == "here":
            sent = social.claim_host(world_id, continue_from_last,
                                     lambda epoch, error, code, latest=None: finish(error, code))
        else:
            sent = social.request_world_code(world_id, "start", lambda result, error, code: finish(error, code))
        if not sent:
            self.ctx.toast("Try again in a moment", "Link this PC to your Sharever account first.", "info")
            return
        self.starting.add(world_id)
        self.draw()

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
        queue = list(self.sync_candidates())

        def step():
            if not queue or crew.starting is not None:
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
                    remember(world_id, latest, world.get("hostName"), ever_saved(reply, world))
                if latest is not None and crew.has_save(world_id, latest["sha256"]):
                    # Here already (e.g. it came with Start here): make sure sharever.app knows this PC has it.
                    copied = getattr(crew, "copied", None)
                    if callable(copied):
                        copied(world_id, latest)   # once: save_reports skips a save it reported already
                if latest is None or crew.has_save(world_id, latest["sha256"]):
                    step()
                    return
                if not crew.fetch_latest(world_id, latest, lambda error, code: (self.draw(), step())):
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
                    if seed.sha256.lower() in copies:
                        sender.confirmed(seed.world_id, seed.sha256)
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

