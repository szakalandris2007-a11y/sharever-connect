"""A change to a world that is starting (0.5.3). sharever.app ends a start as soon as the world's name, mods or
settings change: the start belongs to the world as it was. Before, the change was saved without a word and the
start just never finished. Now Connect asks first, and stops the start itself once the change is saved.

One place for every page: SocialModel.call asks ``allow`` before each worlds/update."""

from ..components import confirm

KEPT = "You kept the start going, so nothing was saved. Save it once the world is ready."
ELSEWHERE = ("starting", "preparing")


def starting_where(view, world_id):
    """"here", "elsewhere" or "" for the start under way of a sharever.app world. A start that was only pressed, which
    sharever.app hasn't accepted yet, doesn't count: a followed list's new version goes in then (views/mods_follow)."""
    from .worlds import uuid_key
    key = uuid_key(world_id)
    if view is None or not key:
        return ""
    if view.start_step() is not None and view.starting_key() == key:
        return "here"
    world = view.web.by_id().get(str(world_id).lower()) or {}
    if world.get("status") in ELSEWHERE and not world.get("hostIsThisDevice"):
        return "elsewhere"
    return ""


def allow_start(ctx, parent, world_id, name, ask=None):
    """Start was pressed for a world on this PC (``world_id`` None: one that lives only here). True: go on. When the
    server mods of another world download, the start pauses that download: said and asked first."""
    look = getattr(getattr(ctx, "client_mods", None), "stops_for_start", None)
    others = look(world_id) if callable(look) else ()
    if isinstance(others, tuple) and others:
        whose = others[0] if len(others) == 1 else f"{others[0]} and {len(others) - 1} more"
        if not (ask or confirm)(parent, "A mod download is running",
                                f"The server mods for {whose} are downloading. Starting {name} pauses that. Continue "
                                "on the Mods page gets the rest.", "Start anyway", cancel="Wait"):
            return False
    make_way(ctx, world_id)
    return True


def make_way(ctx, world_id):
    """The start goes on: the other worlds' server downloads pause (client_mods_qt.pause_for_start)."""
    pause = getattr(getattr(ctx, "client_mods", None), "pause_for_start", None)
    if callable(pause):
        pause(world_id)


class StartGuard:
    def __init__(self, view, ask=confirm):
        self.view, self.ask = view, ask

    def allow(self, body):
        """None: go on. False: the player keeps the start, nothing is sent. Else what to call once it is saved."""
        world_id = body.get("worldId") if isinstance(body, dict) else None
        where = starting_where(self.view, world_id)
        if not where:
            return None
        name = (self.view.web.by_id().get(str(world_id).lower()) or {}).get("name") or "This world"
        on = "" if where == "here" else " on another PC"
        if not self.ask(self.view.window(), f"{name} is starting{on}",
                        "Saving this now stops the start. The last save stays as it is. Then press Start again.", "Save and stop the start"):
            return False
        return self.stop if where == "here" else lambda _world_id: None

    def stop(self, world_id):
        """The change is saved: the start can't finish any more, so it ends now and not some minutes later."""
        if starting_where(self.view, world_id) != "here":
            return
        ctx = self.view.ctx
        if getattr(ctx, "notifier", None) is not None:
            ctx.notifier.expect_stop()
        ctx.hosting.stop_starting()   # asked already; in the middle of a step it ends with that step (command_qt)
        self.view.refresh_steps()
