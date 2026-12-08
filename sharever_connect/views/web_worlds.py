"""Worlds on sharever.app, for the one list on Worlds (contract 2.8, appParity).

Connect is a channel to the website: it shows every world the player can see on sharever.app with
the site's own status ("Running on Anna's PC", "Host PC offline"), and starts, stops and joins them.
Making and changing worlds (settings, mods, members, privacy, backups, delete) happens on
sharever.app. The list loads when Worlds opens, at most every LIST_GAP seconds (the site allows 30
calls a minute), or on Refresh.
"""

import time

from PySide6.QtCore import QObject, Signal

from ..components import button, confirm
from .state import OFFLINE_HOST, OFFLINE_JOIN, appearing_offline

LIST_GAP = 30          # seconds between automatic reloads of the list
STATUS_TONES = {"running": "success", "starting": "warning", "preparing": "warning", "stopping": "warning",
                "error": "error", "needs_attention": "error", "host_offline": "error"}
STATUS_WORDS = {"not_started": "Not started yet", "preparing": "Preparing", "starting": "Starting",
                "running": "Running", "stopping": "Stopping", "stopped": "Stopped", "error": "Needs attention",
                "needs_attention": "Needs attention", "host_offline": "Host PC offline"}
EDITORS = ("owner", "admin")


def status_text(world):
    """What the site says about a world, in the website's words."""
    status = world.get("status") or ""
    word = world.get("statusLabel") or STATUS_WORDS.get(status, status.replace("_", " ").capitalize() or "Unknown")
    host = world.get("hostName")
    if status == "running":
        if world.get("hostIsThisDevice"):
            return "Running on this PC"
        if host:
            return f"Running on {host}’s PC"
    return word


RUNNING = ("running", "starting", "preparing", "stopping")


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
        self.error = ""
        self.loaded_at = 0.0
        self.loading = False
        self.starting = set()       # world ids with a start (or stop) on its way
        self.started_here = None    # (name, monotonic time) of the last start this PC hosts: Worlds shows its steps

    @property
    def social(self):
        return getattr(self.ctx, "social", None)

    @property
    def available(self):
        social = self.social
        return bool(social is not None and getattr(social, "available", False) and getattr(social, "parity", False))

    def window(self):
        return self.host.window()

    def refresh(self, load=False):
        """With ``load`` (the page opened), load when it's due."""
        if load and self.available and not self.loading and time.monotonic() - self.loaded_at > LIST_GAP:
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
                self.worlds = list(reply.get("worlds") or [])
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
            return None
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
                           f"{error} If the host’s PC has been off for a while, you can continue from your copy "
                           "instead. If the old host comes back online, anything played there after your copy was "
                           "made may be lost.",
                           "Continue from my copy"):
                    self.start(world, continue_from_last=True)
                    return
            if error:
                self.ctx.toast(f"Couldn’t start {name}", error, "error")
            elif mode == "here":
                self.ctx.toast(f"Starting {name} on this PC", "sharever.app is getting this PC ready. You’ll "
                               "see it on Hosting once it’s running.", "success")
            else:
                self.ctx.toast(f"Starting {name}", "sharever.app starts it on its host PC.", "info")
            self.loaded_at = 0.0
            self.load()

        if mode == "here":
            self.started_here = (name, time.monotonic())
        crew = getattr(self.ctx, "crew", None)
        if mode == "here" and crew is not None and getattr(crew, "available", False):
            # The crew path brings in this PC's copy, or gets the latest save from the crew when
            # sharever.app asks for it (needs_latest_save), then claims the host.
            self.starting.add(world_id)
            self.draw()
            answered = []
            started = crew.start_here(world_id, lambda epoch, error, code: answered.append(1) or finish(error, code),
                                      continue_from_last=continue_from_last, need_copy=False)
            if not started and not answered:
                # Another world is on its way in: say so instead of leaving the button on "Starting…".
                self.starting.discard(world_id)
                self.ctx.toast(f"Couldn’t start {name} yet", "Connect is already starting another world here. "
                               "Try again once it’s running.", "info")
                self.draw()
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

