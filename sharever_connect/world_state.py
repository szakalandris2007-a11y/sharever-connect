"""A world's state as its page shows it (Worlds plan rev35, "A világ útja"; boards 12-20, 21-22).

The server sends eleven status names; the page turns them into nine, the same words everywhere, each with at
most ONE main button. A friend's world that isn't running and that you can't start has no button: the line says
whom you wait for. Pure: the page gives it what it knows (``Facts``) and draws the ``Header`` it gets back.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .words import pc_words

NO_HOST, NOT_READY, READY, WAITING, STARTING, RUNNING_HERE, RUNNING_ELSEWHERE, STOPPING, ATTENTION = (
    "no_host", "not_ready", "ready", "waiting", "starting", "running_here", "running_elsewhere", "stopping",
    "attention")
NOT_RUNNING = "not_running"     # a friend's world you can't start: the exception to "one main button"
UNSURE = "unsure"               # sharever.app hasn't answered for a while: what it said last is no fact any more
STATES = (NO_HOST, NOT_READY, READY, WAITING, STARTING, RUNNING_HERE, RUNNING_ELSEWHERE, STOPPING, ATTENTION,
          NOT_RUNNING, UNSURE)

# The server's status names (web_worlds.STATUS_WORDS) by the state they become.
SERVER = {"draft": NO_HOST, "not_started": READY, "stopped": READY, "preparing": STARTING, "starting": STARTING,
          "running": RUNNING_HERE, "live": RUNNING_HERE, "stopping": STOPPING, "host_offline": ATTENTION,
          "needs_attention": ATTENTION, "error": ATTENTION, "outcome_unknown": ATTENTION, "stuck": ATTENTION,
          "unknown": UNSURE}

TONES = {NO_HOST: "neutral", NOT_READY: "neutral", READY: "neutral", WAITING: "warning", STARTING: "warning",
         RUNNING_HERE: "success", RUNNING_ELSEWHERE: "success", STOPPING: "warning", ATTENTION: "error", NOT_RUNNING: "neutral",
         UNSURE: "neutral"}
BUTTONS = {NO_HOST: ("Host on this PC", "Pcs"), NOT_READY: ("Get this PC ready", "Download"),
           READY: ("Start", "Play"), STARTING: ("Cancel", ""), RUNNING_HERE: ("Save and stop", "Stop"),
           RUNNING_ELSEWHERE: ("Join", "Play"), ATTENTION: ("Check and repair", "Refresh")}
STARTING_HERE = "Starting on this PC…"
NO_ANSWER = "Connect can’t reach Sharever right now."
START_STEPS = ("Checking this PC", "Getting the newest save", "Starting the game server", "Opening it to your friends")


@dataclass(frozen=True)
class Facts:
    """What the page knows about one world. Strings stay "" and numbers None when unknown."""
    status: str = ""                  # the server's status name
    mine: bool = True                 # you own it
    role: str = "owner"               # "owner", "admin" or "player"
    crew: str = ""                    # the crew's name for a crew world, else ""
    owner: str = ""                   # the owner's display name (a friend's world)
    host_here: bool = False           # this PC hosts it (or runs it now)
    host: str = ""                    # the host PC's owner, for "On Bence's PC"
    files_ready: bool = True          # the game server files are on this PC
    download: str = ""                # "18.4 GB to download, about 12 minutes"
    save_on: str = ""                 # "here", "other" or "" (no save yet)
    save_pc: str = ""                 # whose PC has the newest save ("Bence")
    save_pc_on: bool = True           # that PC is on
    playing: int | None = None
    running_for: str = ""             # "1 h 12 min"
    last_saved: str = ""              # "4 minutes ago"
    step: int = 0                     # Starting: 1-4
    attention: str = ""               # Needs attention: one sentence about why
    can_start_here: bool = True       # owner's PCs, or any crew PC
    ran_there: bool = False           # unknown now: another PC ran it when Connect last heard


LEAVE_CREW = "Leave crew…"   # a world you are in through a crew is left with the crew


@dataclass(frozen=True)
class MenuItem:
    text: str
    icon: str
    enabled: bool = True
    why: str = ""                     # under a greyed item: the reason
    danger: bool = False


@dataclass(frozen=True)
class Header:
    state: str
    label: str
    tone: str
    line: str                         # the one sentence under the name
    button: str = ""                  # the one main button's words, "" for none
    icon: str = ""
    waiting: str = ""                 # no button: whom or what the world waits for
    menu: tuple = field(default_factory=tuple)


def state_of(facts):
    """One of STATES for ``facts``."""
    state = SERVER.get(facts.status, READY)
    if state == RUNNING_HERE and not facts.host_here:
        return RUNNING_ELSEWHERE
    if state == READY:
        if not facts.can_start_here:
            return NOT_RUNNING
        if facts.save_on == "other" and not facts.save_pc_on:
            return WAITING            # never from an older save
        if not facts.files_ready:
            return NOT_READY
    return state


def _possessive(name):
    return pc_words(name) if name else "another PC"


def header(facts):
    state = state_of(facts)
    who = facts.save_pc or facts.host
    if state == NO_HOST:
        label, line = "No host PC yet", "Host it here and it runs on this PC."
    elif state == NOT_READY:
        label = "Not ready on this PC yet"
        line = "The game server files aren’t on this PC yet." + (f" {facts.download}." if facts.download else "")
    elif state == READY:
        label = "Ready"
        line = "Newest save on this PC" if facts.save_on == "here" else ""
    elif state == WAITING:
        label = "Waiting for save"
        line = (f"The newest save is on {_possessive(who)}, and that PC is off. Connect never starts from an older "
                "save.")
    elif state == STARTING:
        label = "Starting"
        step = min(max(facts.step, 1), len(START_STEPS))
        line = STARTING_HERE if facts.host_here else f"On {_possessive(facts.host)} · {START_STEPS[step - 1]}"
    elif state in (RUNNING_HERE, RUNNING_ELSEWHERE):
        label = "Running"   # the same word wherever it runs (25 Dec); whose PC it is stands on the line
        parts = ["On this PC" if state == RUNNING_HERE else f"On {_possessive(facts.host)}",
                 "" if facts.playing is None else f"{facts.playing} playing" if facts.playing else "nobody playing",
                 f"running for {facts.running_for}" if facts.running_for else "",
                 f"last saved {facts.last_saved}" if facts.last_saved and state == RUNNING_HERE else ""]
        line = " · ".join(part for part in parts if part)
    elif state == STOPPING:
        label = "Saving and stopping"
        line = "" if facts.host_here or not facts.host else f"On {_possessive(facts.host)}"
    elif state == ATTENTION:
        label = "Needs attention"
        line = facts.attention or "Connect couldn’t check the server. Your world files are safe and can be recovered."
    elif state == UNSURE:
        label = "Not known right now"
        line = f"{NO_ANSWER} It last ran on {_possessive(facts.host)}." if facts.ran_there else NO_ANSWER
    else:   # NOT_RUNNING
        label = "Not running"
        owner = facts.owner or "the owner"
        line = f"Only {_possessive(owner).replace(' PC', ' PCs')} can start this world. You can join as soon as it runs."
    button, icon = BUTTONS.get(state, ("", ""))
    waiting = ""
    if state == WAITING:
        waiting = f"You can start it as soon as {_possessive(who)} is on."
    elif state == NOT_RUNNING:
        waiting = f"Waiting for {facts.owner or 'the owner'} to start it."
    return Header(state, label, TONES[state], line, button, icon, waiting, tuple(menu(facts, state)))


def menu(facts, state=None):
    """The ⋯ menu (board 22): only what fits this world on this PC."""
    state = state or state_of(facts)
    running = state in (STARTING, RUNNING_HERE, RUNNING_ELSEWHERE, STOPPING)
    if not facts.mine:
        if facts.crew:
            return [MenuItem(LEAVE_CREW, "SignOut"), MenuItem(f"Open {facts.crew}", "Users")]
        return [MenuItem("Leave world", "SignOut")]
    items = [MenuItem("Rename", "Document")]
    if facts.save_on == "other":
        items.append(MenuItem("Bring the save to this PC", "Download", not running and facts.save_pc_on,
                              "" if facts.save_pc_on else f"{_possessive(facts.save_pc)} is off."))
    else:
        items.append(MenuItem("Send save to…", "Upload", not running and facts.save_on == "here",
                              "" if facts.save_on == "here" or running else "There’s no save yet."))
    items.append(MenuItem("Delete world…", "Trash", not running, "Stop the world first." if running else "",
                          danger=True))
    return items


def right_now(facts, since="", joinable=True):
    """Overview's first card (boards 12-20): (value, line). ``joinable``: Join can be pressed now."""
    state = state_of(facts)
    owner = facts.owner or "the owner"
    if state == NO_HOST:
        return "No host PC", "Pick this PC as the host to get it ready."
    if state == NOT_READY:
        return "Not ready on this PC", "Needed once per PC. After that, Start takes seconds."
    if state == READY:
        return "Not running", "Start it when you want to play."
    if state == WAITING:
        return "Not running", "Waiting for the newest save."
    if state == STARTING:
        return "Starting", header(facts).line
    if state == RUNNING_HERE:
        return "Running on this PC", f"Since {since}." if since else "Your friends can join now."
    if state == RUNNING_ELSEWHERE:
        parts = [f"Since {since}." if since else "", "Join and ARK opens by itself." if joinable else ""]
        return f"Running on {_possessive(facts.host)}", " ".join(part for part in parts if part)
    if state == STOPPING:
        return "Saving and stopping", "It can start again in a moment."
    if state == ATTENTION:
        return "Needs attention", "The world can start again after the check."
    if state == UNSURE:
        return "Not known right now", header(facts).line
    return "Not running", f"Waiting for {owner} to start it."


def facts_from_web(world, *, save_on="", save_pc="", save_pc_on=True, files_ready=True):
    """Facts for a sharever.app world (web_worlds.effective(world) already applied)."""
    role = world.get("role") or ""
    crew = world.get("crewName") or ""
    mine = role == "owner"
    status = world.get("status") or ""
    if status in ("starting", "preparing") and "startingHere" in world:
        host_here = bool(world.get("startingHere"))
    else:
        host_here = bool(world.get("hostIsThisDevice"))
    playing = world.get("players")
    step = world.get("step") if isinstance(world.get("step"), str) else ""
    number = {"claim": 1, "prepare": 2, "applyconfig": 3, "start": 3}.get(
        step.rsplit(".", 1)[-1].replace("_", "").lower(), 1)
    return Facts(status=status, mine=mine, role=role, crew=crew, owner=world.get("ownerName") or "",
                 host_here=host_here, host=world.get("startingName") or world.get("hostName") or "",
                 files_ready=files_ready, save_on=save_on, save_pc=save_pc, save_pc_on=save_pc_on,
                 playing=playing if isinstance(playing, int) and not isinstance(playing, bool) else None,
                 step=number, attention=world.get("statusNote") or "",
                 ran_there=status == "unknown" and world.get("siteStatus") in ("running", "starting", "preparing"),
                 can_start_here=role != "viewer" and (mine or bool(crew or world.get("crewId"))))
