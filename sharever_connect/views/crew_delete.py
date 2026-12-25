"""Delete a crew (0.5.3): Friends, Crews, the crew's ⋯ menu, for its owner only.

sharever.app then takes everyone out of the crew. Its worlds stay with whoever made them, and only their maker sees
them from then on, so a newest save that only a member's PC has can't be fetched any more. The dialog looks that up
first (``look``, off the UI thread) and offers to get the save. While a world of the crew runs, nothing is deleted.
"""

from dataclasses import dataclass

from PySide6.QtCore import QTimer

from .. import save_guard
from ..social import SocialError
from ..background import read_later
from ..components import SMALL, Dialog, button, label
from .save_first import listed, quiet, set_kind

RUNS = ("running", "live", "starting", "preparing", "stopping")
MEMBER, UNKNOWN = "member", "unknown"   # where a newest save is that none of your own PCs surely has
LOOK_LIMIT = 8000    # ms the dialog waits for sharever.app before it says that it couldn't check
AGAIN = 15000        # ms between looks while a world of the crew runs (one worlds/list each)
LIST_FULL = 200      # worlds/list names at most this many worlds: a full one may leave some out
DELETE, ANYWAY, GET = "Delete crew", "Delete anyway", "Get the save first"
LOOKING = "Checking where the newest saves are…"
CANT_LOOK = "Connect couldn’t check whether a world of this crew is running, or where its newest save is."
YOURS_STAY = "Its members can’t see or start your worlds any more. Your worlds and saves stay with you."
NO_WORLDS = "The crew goes for all its members."


@dataclass(frozen=True)
class Found:
    """What sharever.app says about the crew's worlds now, each as (world id, name)."""

    own: tuple = ()
    others: tuple = ()
    running: tuple = ()
    risky: tuple = ()      # (world id, name, MEMBER or UNKNOWN), of your own worlds only


def status_of(row):
    """What the world does now. A PC that only starts it shows in effectiveStatus: status still says "stopped" then.
    One that ran stays running until its PC says that it stopped: effectiveStatus turns "stuck" when the answer to Stop
    got lost, and ARK may run on there."""
    status = row.get("status")
    return status if status in ("running", "live", "stopping") else row.get("effectiveStatus") or status


def crew_worlds(client, crew):
    """[(world id, name, worlds/list's row)] of the crew's worlds now. Asks sharever.app: off the UI thread. Raises
    when a world of the crew is missing from a list with gaps: whether it runs isn't known then. One that surely runs
    is enough to know, so the list counts then."""
    reply = client.parity("worlds/list")
    rows = {str(row.get("worldId") or "").lower(): row for row in reply["worlds"]}
    whole = getattr(reply, "whole", True) is not False and len(reply["worlds"]) < LIST_FULL
    named = [str(world_id).lower() for world_id, _name in crew.worlds]

    def belongs(world_id, row):   # the list is newer than the crew: a world taken out of it meanwhile isn't its any more
        return str(row["crewId"] or "").lower() == crew.crew_id if "crewId" in row else world_id in named

    found = [(world_id, row.get("name") or "", row) for world_id, row in rows.items() if belongs(world_id, row)]
    if not whole and any(world_id not in rows for world_id in named) \
            and not any(status_of(row) in RUNS for _world_id, _name, row in found):
        raise SocialError("bad_answer")
    return found


def starts_here(copies, world_id):
    """True while this PC starts the world: until it is the host, sharever.app still calls the world stopped."""
    starting = getattr(copies, "starting", None)
    if getattr(copies, "fetching", None) is not None:   # it only gets a save; a Start pressed meanwhile waits for that
        queued = getattr(copies, "queued", None)
        starting = queued[0] if queued else None
    return isinstance(starting, str) and starting.lower() == world_id


def running(worlds, copies):
    return tuple((world_id, name) for world_id, name, row in worlds if status_of(row) in RUNS
                 or save_guard.running_here(copies, world_id) or starts_here(copies, world_id))


def runs_now(client, copies, crew, unsure=False):
    """Asked right before deleting. ``unsure``: the player was told that sharever.app didn't say and deletes anyway;
    when it still doesn't, only this PC's own word holds the crew back."""
    try:
        worlds = crew_worlds(client, crew)
    except SocialError as error:
        if not unsure or error.code in ("unauthorized", "rate_limited"):
            raise
        worlds = [(str(world_id).lower(), name, {}) for world_id, name in crew.worlds]
    return bool(running(worlds, copies))


def where_newest(client, copies, world_id, row):
    """MEMBER or UNKNOWN when your own PCs may not have the world's newest save, else None."""
    try:
        reply = client.parity("worlds/snapshots", {"worldId": world_id})
        rows = [item for item in reply["snapshots"] if isinstance(item, dict)]
    except Exception:   # noqa: BLE001 - not known is said as not known
        return UNKNOWN
    if not rows and row.get("status") in (None, "", "not_started"):
        return None   # never saved
    last = save_guard._last_source(rows)
    if last is None:
        return UNKNOWN
    has = getattr(copies, "has_save", None)
    try:
        if callable(has) and has(world_id, last["sha256"]) is True:
            return None   # on this PC
    except Exception:   # noqa: BLE001 - what sharever.app lists decides
        pass
    same = [item for item in rows if str(item.get("sha256") or "").lower() == str(last["sha256"]).lower()]
    held = [save_guard._yours(item) for item in same if save_guard._available(item) is not False]
    if True in held or not held or reply.get("latestSaveHeld") is False:
        return None   # on a PC of yours, or on none at all: then the crew can't bring it back either
    return MEMBER if False in held else UNKNOWN


def look(client, copies, crew):
    worlds = crew_worlds(client, crew)
    own = [item for item in worlds if item[2].get("role") == "owner"]
    runs = running(worlds, copies)
    risky = () if runs else [(world_id, name, where_newest(client, copies, world_id, row)) for world_id, name, row in own]
    return Found(tuple(item[:2] for item in own), tuple(item[:2] for item in worlds if item not in own),
                 runs, tuple(item for item in risky if item[2]))


class DeleteCrewDialog(Dialog):
    """``reader()`` gives a Found, off the UI thread. ``outcome``: "delete", or "get" with ``get_world`` to fetch."""

    WIDTH = SMALL

    def __init__(self, parent, name, reader):
        super().__init__(parent, f"Delete {name}?", YOURS_STAY, confirm=DELETE, destructive=True)
        self.reader, self.outcome, self.get_world = reader, "", None
        self.found, self.known, self.missed = None, False, 0
        self.others = label("", "small", wrap=True)
        self.warning = label("", "warning-small", wrap=True)
        self.status = label(LOOKING, "small", wrap=True)
        for line in (self.others, self.warning, self.status):
            self.body.addWidget(line)
        self.get_button = quiet(button(GET, self.get, "primary", "Download"))
        self.get_button.setProperty("scale", "large")
        self.actions.addWidget(self.get_button)
        self.again = QTimer(self)
        self.again.setSingleShot(True)
        self.again.timeout.connect(self.read)
        self.show_found()
        self.read()
        QTimer.singleShot(LOOK_LIMIT, self, self.late)

    def read(self):
        read_later(self, "crew", self.reader, self.tell, lambda _error: self.tell(None))

    def late(self):
        if not self.known:
            self.tell(None)   # the answer still counts when it comes

    def tell(self, found):
        self.missed = self.missed + 1 if found is None else 0
        if self.missed == 1 and self.found is not None and self.found.running:
            found = self.found   # one look without an answer: what ran a moment ago still counts
        self.known, self.found = True, found
        self.show_found()
        if found is not None and found.running:
            self.again.start(AGAIN)

    def show_found(self):
        found = self.found or Found()
        runs, risky = found.running, found.risky
        own = {world_id for world_id, _name in found.own}
        if self.found is not None:
            self.detail.setText(YOURS_STAY if own else NO_WORLDS)
        names = [name for _id, name in found.others]
        back = "goes back to its maker" if len(names) == 1 else "go back to their makers"
        self.others.setText(f"{listed(names)} {back}.")
        self.others.setVisible(bool(names))
        said = []
        if runs:
            mine = [name for world_id, name in runs if world_id in own]
            theirs = [name for world_id, name in runs if world_id not in own]
            said += [f"Save and stop {listed(mine)} first."] * bool(mine)
            said += [f"Wait until {listed(theirs)} {'has' if len(theirs) == 1 else 'have'} stopped."] * bool(theirs)
        else:
            member = [name for _id, name, where in risky if where == MEMBER]
            unknown = [name for _id, name, where in risky if where == UNKNOWN]
            said += [f"The newest save of {listed(member)} is on a member’s PC. Once the crew is deleted, you can’t "
                     "get it any more."] * bool(member)
            said += [f"Connect can’t tell whether one of your PCs has the newest save of {listed(unknown)}."] \
                * bool(unknown)
            said += [CANT_LOOK] * (self.known and self.found is None)
        self.warning.setText(" ".join(said))
        self.warning.setVisible(bool(said))
        self.status.setVisible(not self.known)
        self.get_button.setVisible(bool(risky) and not runs)
        careful = self.known and not runs and (bool(risky) or self.found is None)
        self.confirm_button.setText(ANYWAY if careful else DELETE)
        set_kind(self.confirm_button, "ghost" if risky and not runs else "danger")
        self.confirm_button.setEnabled(self.known and not runs)

    def get(self):
        self.outcome, self.get_world = "get", self.found.risky[0][:2]
        super().accept()

    def accept(self):
        if self.confirm_button.isEnabled():   # Enter can't get round a running world
            self.outcome = "delete"
            super().accept()
