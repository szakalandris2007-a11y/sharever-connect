"""Help's three guides, made for this PC (21 Dec, the owner: "personalize them so they really help").

Each guide knows from Connect's own state what is already done: its card says so ("Done ✓", "Server files: about
36 GB to download", the world's name, how many friends), done guides go to the end, and a click walks the player
through the steps that are left on the real controls (tour.Tour.open_walk). A step checks itself off when the
player has done it. Nothing here presses anything for them.

build18 (the owner): "Invite your friends" goes the way this PC's worlds really take invites (an account world's
People tab, a crew's invite code, or New world when the only world lives on this PC), and "Start your first
world" ends with two steps: click your world, then press Start on its page.
"""

from dataclasses import dataclass

from .common import FRIENDS, HOME, HOSTING, WORLDS
from .tour import WalkStep

FILES_SIZE = "about 36 GB"   # server_preparation's own estimate (server 22 GB + download 10 GB + room)
DONE_TAG = "Done ✓"
FRIENDS_CHOICE = "Me and friends I invite"   # create_world.FRIENDS_CHOICE's title


@dataclass(frozen=True)
class Guide:
    key: str
    emblem: str
    title: str
    caption: str       # what's left, in this PC's words, or what was done
    steps_left: int
    steps: int
    walk: tuple        # WalkStep, ...

    @property
    def done(self):
        return self.steps_left == 0

    @property
    def tag(self):
        if self.done:
            return DONE_TAG
        if self.steps_left == self.steps:
            return f"Guide · {self.steps} steps"
        return f"Guide · {self.steps_left} of {self.steps} steps left"


@dataclass(frozen=True)
class Route:
    """Where "Invite your friends" sends the player: "account" (a world in the account they own or run: its
    People tab), "crew" (a crew world: the crew's invite code on Friends → Crews), "local" (a world on this PC
    only, which takes no invites: New world) or "none" (no world yet: New world)."""
    kind: str
    world: str = ""        # the world's name
    world_id: str = ""     # an account world's id
    crew: object = None    # social.Crew, when Connect has it


# This PC's state --------------------------------------------------------------------------------------------
def _views(ctx):
    return getattr(getattr(ctx, "window", None), "views", None) or ()


def _worlds(ctx):
    hosting = getattr(ctx, "hosting", None)
    return tuple(getattr(hosting, "worlds", None) or ()) if hosting is not None else ()


def _web(ctx):
    """The account's worlds Worlds holds (sharever.app summaries)."""
    views = _views(ctx)
    try:
        return [w for w in (views[WORLDS].web.worlds or ()) if isinstance(w, dict)]
    except Exception:   # noqa: BLE001 - no Worlds list yet
        return []


def _owned_web(ctx):
    return [w for w in _web(ctx) if w.get("role") == "owner"]


def _first_world(ctx):
    worlds = _worlds(ctx)
    if worlds:
        return getattr(worlds[0], "title", "")
    owned = _owned_web(ctx)
    return str(owned[0].get("name") or "") if owned else ""


def _has_world(ctx):
    return bool(_worlds(ctx)) or bool(_owned_web(ctx))


def _friends(ctx):
    social = getattr(ctx, "social", None)
    friends = getattr(getattr(social, "friends", None), "friends", None)
    return len(friends) if friends else 0


def _crews(ctx):
    return tuple(getattr(getattr(ctx, "social", None), "crews", None) or ())


def _hosted(ctx, ui):
    hosting = getattr(ctx, "hosting", None)
    running = getattr(getattr(hosting, "evidence", None), "process_running", None) is True
    return bool(getattr(ui, "hosted", False)) or running


def _invited(ui):
    return bool(getattr(ui, "invited", False))


def crew_world(summary):
    return summary.get("privacy") == "crew" or bool(summary.get("crewId") or summary.get("crewName"))


def invite_route(ctx):
    """Route: the way this PC's worlds take invites, the most direct first."""
    web = _web(ctx)
    for world in web:
        if world.get("role") in ("owner", "admin") and world.get("worldId") and not crew_world(world):
            return Route("account", str(world.get("name") or "your world"), str(world["worldId"]))
    crews = _crews(ctx)
    for world in web:
        if crew_world(world):
            crew = next((c for c in crews if world.get("crewId") and c.crew_id == world.get("crewId")), None) \
                or next((c for c in crews if world.get("crewName") and c.name == world.get("crewName")), None)
            return Route("crew", str(world.get("name") or ""), crew=crew)
    crew = next((c for c in crews if c.worlds), None)
    if crew is not None:
        return Route("crew", str(crew.worlds[0][1] or ""), crew=crew)
    name = _first_world(ctx)
    return Route("local" if name else "none", name)


# Pages and cards ---------------------------------------------------------------------------------------------
def _own(source):
    kind, world = source
    return kind == "local" or (isinstance(world, dict) and world.get("role") in ("owner", None))


def _web_id(world_id):
    return lambda source: source[0] == "web" and str(source[1].get("worldId") or "").lower() == world_id.lower()


def world_card(window, match, title=""):
    """The Worlds card (its clickable part) of the first world ``match(source)`` takes, ``title``'s first."""
    views = getattr(window, "views", ())
    worlds = views[WORLDS] if len(views) > WORLDS else None
    if worlds is None or not hasattr(worlds, "rows_by_key"):
        return None
    found = []
    for holder in worlds.rows_by_key().values():
        source = getattr(holder, "source", None)
        if isinstance(source, tuple) and len(source) == 2 and match(source):
            found.append(holder)
    found.sort(key=lambda h: (not getattr(h, "line", h).isVisible(), getattr(h, "inspect", ("",))[0] != title))
    if not found:
        return None
    holder = found[0]
    line = getattr(holder, "line", None)
    return line if line is not None and line.isVisible() else holder


def open_card(window, match, title="", tab=None):
    """What a click on the lit card does: the world's page, on ``tab``."""
    spot = world_card(window, match, title)
    while spot is not None and getattr(spot, "key", None) is None:
        spot = spot.parentWidget()
    views = getattr(window, "views", ())
    if spot is None or len(views) <= HOSTING:
        return
    views[WORLDS].select(spot.key)
    if tab is not None and hasattr(views[HOSTING], "show_tab"):
        views[HOSTING].show_tab(tab)


def on_page(window, match, tab=None):
    """True while the world's page shows a world ``match`` takes (on ``tab``)."""
    views = getattr(window, "views", ())
    stack = getattr(window, "stack", None)
    if stack is None or len(views) <= HOSTING or stack.currentIndex() != HOSTING:
        return False
    page = views[HOSTING]
    source = page.source() if hasattr(page, "source") else None
    return source is not None and match(source) and (tab is None or getattr(page, "tab", None) == tab)


def _friends_view(window):
    views = getattr(window, "views", ())
    return views[FRIENDS] if len(views) > FRIENDS else None


# The guides ---------------------------------------------------------------------------------------------------
def setup_guide(ctx, ui):
    prep = getattr(ctx, "preparation", None)
    found = prep is None or prep.client_found() is True
    ready = prep is None or bool(prep.ready)
    busy = prep is not None and bool(prep.busy)
    walk = (
        WalkStep("ready", HOME, "Find ARK", "Connect looks for ARK: Survival Evolved from Steam on this PC. "
                 "Install it from Steam if it isn't there yet.", done=lambda: prep is None or prep.client_found() is True),
        WalkStep("ready", HOME, "Get the server files",
                 f"Press Get ready on this card: Connect downloads the ARK server files ({FILES_SIZE}).",
                 done=lambda: prep is None or bool(prep.ready) or bool(prep.busy)),
        WalkStep("ready", HOME, "Ready to host", "Green here means this PC can host your worlds.",
                 done=lambda: prep is None or bool(prep.ready)),
    )
    left = (0 if found else 1) + (0 if ready or busy else 1) + (0 if ready else 1)
    if ready:
        caption = "This PC can host ARK worlds."
    elif busy:
        caption = "Server files are downloading now."
    elif not found:
        caption = "ARK wasn’t found on this PC yet."
    else:
        caption = f"Server files: {FILES_SIZE} to download."
    return Guide("setup", "icon:rocket", "Set up this PC", caption, left, 3, walk)


def world_guide(ctx, ui):
    name = _first_world(ctx)
    has_world = _has_world(ctx)
    hosted = _hosted(ctx, ui)
    window = getattr(ctx, "window", None)
    walk = (
        WalkStep("guide-worlds", WORLDS, "Worlds", "Your worlds and the ones friends share with you live here."),
        # No world yet: the guide waits here (hold) until there is one.
        WalkStep("new-world", WORLDS, "Make a world", "Press New world, pick a map and how you want to play.",
                 done=lambda: _has_world(ctx), hold=True),
        WalkStep("guide-world-card", WORLDS, "Click your world",
                 f"Click {name} to open its page." if name else "Click your world to open its page.",
                 done=lambda: on_page(window, _own) or _hosted(ctx, ui),
                 press=lambda w: open_card(w, _own, _first_world(ctx))),
        WalkStep("guide-world-start", None, "Press Start",
                 "Press Start on the world’s page. This PC runs the world, and friends can join it.",
                 done=lambda: _hosted(ctx, ui), press=press_start),
    )
    left = 0 if hosted else (2 if has_world else 3)
    if hosted:
        caption = f"{name} has run on this PC." if name else "A world has run on this PC."
    elif has_world:
        caption = f"Start {name} when you’re ready." if name else "Start your world when you’re ready."
    else:
        caption = "Pick a map and press Start."
    return Guide("world", "icon:play", "Start your first world", caption, left, len(walk), walk)


def _invite_steps(ctx, ui, route):
    window = getattr(ctx, "window", None)
    if route.kind == "account":
        match = _web_id(route.world_id)
        return (
            WalkStep("guide-invite-world", WORLDS, f"Open {route.world}",
                     f"Click {route.world}. Its People tab opens.",
                     done=lambda: on_page(window, match, "people") or _invited(ui),
                     press=lambda w: open_card(w, match, route.world, "people")),
            WalkStep("guide-invite", None, "Invite them",
                     f"Press Invite next to a friend. Then they can join {route.world}.",
                     done=lambda: _invited(ui)),
        )
    if route.kind == "crew":
        crew = route.crew
        crew_name = getattr(crew, "name", "") or "your crew"
        world = f" {route.world}" if route.world else " the crew’s worlds"
        steps = [WalkStep("guide-crews", FRIENDS, "Open Crews", f"{crew_name} and its members are here.",
                          done=lambda: (getattr(_friends_view(window), "tab", "") == "crews"
                                        and getattr(window, "stack", None) is not None
                                        and window.stack.currentIndex() == FRIENDS) or _invited(ui))]
        owner = next((m.label for m in getattr(crew, "members", ()) if getattr(m, "role", "") == "owner"), "")
        if crew is None or getattr(crew, "role", "") == "owner":
            steps.append(WalkStep("guide-crew-code", FRIENDS, "Copy the invite code",
                                  f"Send it to your friend. Everyone in {crew_name} can join{world}.",
                                  done=lambda: _invited(ui)))
        else:
            steps.append(WalkStep("guide-crew-code", FRIENDS, "Ask for the invite code",
                                  f"Only {owner or 'the crew’s owner'} can invite people to {crew_name}. "
                                  "Ask them for its invite code.", done=lambda: _invited(ui)))
        return tuple(steps)
    if route.kind == "local":
        text = (f"{route.world} lives only on this PC, so nobody can be invited to it. Press New world and pick "
                f"{FRIENDS_CHOICE}.")
        return (WalkStep("new-world", WORLDS, "Make a world to share", text,
                         done=lambda: invite_route(ctx).kind == "account" or _invited(ui)),)
    return (WalkStep("new-world", WORLDS, "Make a world", f"Press New world, pick {FRIENDS_CHOICE} and tick "
                     "who can join.", done=lambda: invite_route(ctx).kind == "account" or _invited(ui)),)


def invite_guide(ctx, ui):
    friends = _friends(ctx)
    invited = _invited(ui)
    route = invite_route(ctx)
    walk = (
        WalkStep("guide-friends", FRIENDS, "Friends", "Everyone you play with is here."),
        WalkStep("guide-add-friend", FRIENDS, "Add a friend", "Press Add friend and type their Sharever username.",
                 done=lambda: _friends(ctx) > 0),
    ) + _invite_steps(ctx, ui, route)
    left = 0 if invited else (len(walk) - 2 + (0 if friends else 1))
    if invited:
        caption = "Friends have played with you."
    elif route.kind == "local":
        caption = f"{route.world} lives only on this PC. Make a world friends can join."
    elif friends:
        target = route.world or (getattr(route.crew, "name", "") if route.kind == "crew" else "")
        caption = f"You have {friends} friend{'s' if friends != 1 else ''}. Invite one to " + \
            (f"{target}." if target else "a world.")
    else:
        caption = "Add a friend by their username, then invite them."
    return Guide("invite", "icon:userplus", "Invite your friends", caption, left, len(walk), walk)


def guides(ctx, ui):
    """The three guides, the one with the fewest steps left first among those not done; done ones last."""
    found = [setup_guide(ctx, ui), world_guide(ctx, ui), invite_guide(ctx, ui)]
    order = {"setup": 0, "world": 1, "invite": 2}
    return sorted(found, key=lambda g: (g.done, order[g.key]))


# What a step lights up ---------------------------------------------------------------------------------------
def _visible_button(root, text):
    from PySide6.QtWidgets import QPushButton
    if root is None:
        return None
    return next((b for b in root.findChildren(QPushButton) if b.text() == text and b.isVisible()), None)


def _world_page(window):
    views = getattr(window, "views", ())
    stack = getattr(window, "stack", None)
    if len(views) <= HOSTING or stack is None or stack.currentIndex() != HOSTING:
        return None
    return views[HOSTING]


def _start_spot(window):
    """The world page's Start (its main button), else its header; on Worlds, your world's card."""
    page = _world_page(window)
    if page is not None:
        for control in (getattr(page, "main", None), getattr(page, "banner", None)):
            if control is not None and control.isVisible():
                return control
    return world_card(window, _own) or getattr(window, "nav", {}).get(WORLDS)


def press_start(window):
    """A click on the lit Start presses it; on Worlds (the page isn't open yet) it opens your world's page."""
    page = _world_page(window)
    if page is None:
        open_card(window, _own, _first_world(getattr(window, "ctx", None)))
        return
    main = getattr(page, "main", None)
    if main is not None and main.isVisible() and main.isEnabled():
        main.click()


def _invite_spot(window):
    """The People tab's first Invite, else its invite card, else the People tab itself."""
    page = _world_page(window)
    if page is None:
        return world_card(window, lambda s: s[0] == "web") or getattr(window, "nav", {}).get(WORLDS)
    people = getattr(page, "people_tab", None)
    invite = _visible_button(people, "Invite")
    if invite is not None:
        return invite
    frame = getattr(people, "invite_frame", None)
    if frame is not None and frame.isVisible():
        return frame
    tab = getattr(getattr(page, "tabs", None), "tabs", {}).get("people")
    return tab if tab is not None and tab.isVisible() else getattr(page, "banner", None)


def _crew_spot(window, key):
    friends = _friends_view(window)
    tabs = getattr(getattr(friends, "tabs", None), "tabs", {})
    crews_tab = tabs.get("crews")
    if key == "guide-crews":
        return crews_tab or getattr(window, "nav", {}).get(FRIENDS)
    panel = getattr(friends, "crews_panel", None)
    if panel is None or not panel.isVisible():
        return crews_tab or getattr(window, "nav", {}).get(FRIENDS)
    copy = _visible_button(panel, "Copy invite code")
    if copy is not None:
        return copy
    from PySide6.QtWidgets import QWidget
    header = next((w for w in panel.findChildren(QWidget) if w.isVisible()
                   and getattr(w, "crew_header", None) is not None), None)
    return getattr(header, "crew_header", None) or crews_tab


def find(window, key):
    """The control a guide's step lights up."""
    from .tour import target
    views = getattr(window, "views", ())
    if key == "guide-worlds":
        return getattr(window, "nav", {}).get(WORLDS)
    if key == "guide-friends":
        return getattr(window, "nav", {}).get(FRIENDS)
    if key == "guide-add-friend":
        friends = views[FRIENDS] if len(views) > FRIENDS else None
        add = getattr(friends, "add", None)
        return add if add is not None and add.isVisible() else getattr(window, "nav", {}).get(FRIENDS)
    if key == "guide-world-card":
        ctx = getattr(window, "ctx", None)
        return world_card(window, _own, _first_world(ctx)) or getattr(window, "nav", {}).get(WORLDS)
    if key == "guide-world-start":
        return _start_spot(window)
    if key == "guide-invite-world":
        ctx = getattr(window, "ctx", None)
        route = invite_route(ctx)
        spot = world_card(window, _web_id(route.world_id), route.world) if route.kind == "account" else None
        return spot or getattr(window, "nav", {}).get(WORLDS)
    if key == "guide-invite":
        return _invite_spot(window)
    if key in ("guide-crews", "guide-crew-code"):
        return _crew_spot(window, key)
    if key in ("new-world", "world-action") and hasattr(window, "worlds_spot"):
        return window.worlds_spot(key)
    return target(window, key)
