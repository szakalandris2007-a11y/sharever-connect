"""Join starts only when every mod is really ready (0.5.6).

ARK can't join a server whose mods it doesn't have in the same versions, and it often times out when it has to get
them while joining. So before Join, Connect looks at everything again (join_check). What surely isn't ready stops
Join, and the question offers the one thing that helps. Only when Connect can't tell is there a way through, a
quiet line of its own: the main button, Enter, Esc and the X never join.
"""

import logging

from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog

from ..ark_join import STEAM_LAUNCH
from ..quick_look import do_soon
from ..client_mods import DOWNLOAD, REPAIR
from ..components import Dialog, button
from ..mod_sync import RESTART, RESTARTS, TODO
from .join_check import look_again

log = logging.getLogger(__name__)

STEAM_DOWNLOADS = "steam://open/downloads"
CLEAR = "clear"            # every mod matches: Join starts, nothing is asked
HOST = "host"              # the host has to restart the world
GET = "get"                # not in the player's Steam yet
LOADING = "loading"        # Steam is still downloading
FIX = "repair"             # ARK's own copy is damaged
ARK = "ark"                # ARK still has to install them
UNSURE = "unsure"          # sharever.app or the host gave no answer just now
WITHOUT = "Join without this check"
TELL = "Connect tells you when it’s ready."


class JoinQuestion(Dialog):
    """``exec()`` is Accepted for the button that helps. ``joins`` is only true after the quiet line was pressed."""

    def __init__(self, parent, title, detail, confirm, cancel="Close", unsure=False):
        super().__init__(parent, title, detail, confirm=confirm, cancel=cancel, header_icon="Puzzle")
        self.joins = False
        self.without = None
        if unsure:
            self.without = button(WITHOUT, self.join_without, "link")
            self.without.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.without.setAutoDefault(False)
            self.body.addWidget(self.without, 0, Qt.AlignmentFlag.AlignLeft)

    def join_without(self):
        self.joins = True
        self.done(QDialog.DialogCode.Rejected)


def names_of(steps):
    from .mods_ready import names_text
    return names_text([step.title or f"Mod {step.id}" for step in steps])


def standing(model, world_id):
    """(what stands in the way of Join, the mods it is about) from what is known now."""
    read = model.lists.get(world_id)
    ready = model.sync.readiness(world_id)
    sure = model.knows_for_join(world_id)
    if ready is None:
        # no mods at all, or not looked at yet
        return (CLEAR if read is not None and not read[0] and model.is_fresh(world_id) else UNSURE), ()
    restarts = [step for step in ready.steps if step.action == RESTART]
    if ready.kind == RESTARTS or restarts:
        return HOST, restarts
    todo = [step for step in ready.steps if step.action in TODO]
    if todo:
        known = {item.id for item in getattr(model.world(world_id), "not_in_steam", ())}
        absent = [step for step in todo if step.id in known]
        broken = [step for step in todo if step.why == REPAIR]
        loading = [step for step in todo if step.why == DOWNLOAD]
        for what, steps in ((GET, absent), (FIX, broken), (LOADING, loading)):
            if steps:
                return what, steps
        return ARK, todo
    return (CLEAR if sure else UNSURE), ()


def words(what, steps, name, ark_open, own=False, collection=False):
    """(title, detail, main button) of the question. ``collection``: the world has a Steam collection."""
    count = f"{len(steps)} mod" + ("" if len(steps) == 1 else "s")
    it, them = ("it", "it") if len(steps) == 1 else ("them", "each of them")
    if what == HOST:
        verb = "was" if len(steps) == 1 else "were"
        return ("The world has to restart first",
                f"{names_of(steps)} {verb} updated on Steam after {name} started, and ARK only joins with the same "
                "version. " + ("Restart the world" if own else "Ask the host to restart the world") + ", then press Join.", "OK")
    if what == GET and collection and len(steps) > 1:
        return (f"{count} aren’t in your Steam yet",
                f"{names_of(steps)}. Connect opens the world’s collection in Steam, where you press Subscribe to all. "
                f"{TELL}", "Get all in Steam")
    if what == GET:
        return (f"{count} {'isn’t' if len(steps) == 1 else 'aren’t'} in your Steam yet",
                f"{names_of(steps)}. Connect opens {them} in Steam, where you press Subscribe. {TELL}",
                "Get them in Steam" if len(steps) > 1 else "Get it in Steam")
    if what == LOADING:
        return (f"Steam is still downloading {count}", f"{names_of(steps)}. If Steam’s Downloads don’t move, open "
                                                       f"ARK. {TELL}", "Show downloads")
    if what == FIX:
        return (f"{count} to repair", f"ARK’s copy of {names_of(steps)} is damaged. "
                + (f"Close ARK first, then press Join again to repair {it}." if ark_open else
                   f"Repair removes it, and ARK installs {it} again from Steam."), "OK" if ark_open else "Repair")
    if what == ARK:
        return (f"ARK still has to install {count}", f"{names_of(steps)}. "
                + ("ARK does that by itself: stay in its main menu." if ark_open else
                   "Open ARK and stay in its main menu until it’s done.") + f" {TELL}",
                "OK" if ark_open else "Open ARK")
    return ("Connect couldn’t check the mods", f"Connect can’t see yet which mods {name} runs. Right after a start "
                                               "it can take a minute.", "Check again")


def _open(address):
    """Steam opens; a slow PC takes its time for it, and the window doesn't wait (quick_look)."""
    return do_soon(lambda: bool(QDesktopServices.openUrl(QUrl(address))), lambda _opened: None) is not False


def may_join(ctx, world_id, name, parent, look=look_again, question=JoinQuestion, open_address=_open):
    """True when Join may start."""
    model = ctx.client_mods
    if model.sync is None or not model.available() or (model.looked and model.engine is None):
        return True   # no ARK on this PC, or no Sharever link: Join itself says so
    while True:
        look(ctx, world_id)
        what, steps = standing(model, world_id)
        if what == CLEAR:
            return True
        ark_open = bool(getattr(getattr(ctx, "hosting", None), "ark_client_open", False))
        title, detail, main = words(what, steps, name, ark_open, world_id in model.hosted,
                                    bool(model.collections.get(world_id)))
        # Not ready by an older look is still worth saying, but then it isn't sure
        unsure = what == UNSURE or not model.knows_for_join(world_id)
        box = question(parent, title, detail, main, None if main == "OK" else "Close", unsure)
        accepted = box.exec() == QDialog.DialogCode.Accepted
        log.info("Join waits: %s, %d mods (code M77)", what, len(steps))
        if box.joins:
            log.info("Joining without the mod check, by the player's own press (code M80)")
            return True
        if what == UNSURE:
            if accepted:
                continue
            return False
        if what != HOST:
            tell_when_ready(ctx, world_id, name)
        if accepted and what == GET:
            model.download(world_id)
        elif accepted and what == LOADING:
            open_address(STEAM_DOWNLOADS)
        elif accepted and what == FIX and not ark_open:
            model.repair(world_id, [step.id for step in steps])
        elif accepted and what == ARK and not ark_open:
            open_address(STEAM_LAUNCH)
        if what != HOST:
            model.steam.follow()
        return False


# "Connect tells you when it's ready" ------------------------------------------------------------------------------
class ReadyWatch(QObject):
    """One per window: the world the player wanted to join, until its mods are ready. Says it once."""

    def __init__(self, ctx, model):
        super().__init__(model)
        self.ctx, self.model = ctx, model
        self.world_id, self.name = None, ""
        model.changed.connect(self.look)

    def look(self):
        if self.world_id is None or self.model.steam.key is not None:
            return
        ready = self.model.sync.readiness(self.world_id)
        if ready is None or any(step.action in TODO or step.action == RESTART for step in ready.steps):
            return
        world_id, self.world_id = self.world_id, None
        log.info("The mods of a world that waited are ready: %s (code M81)", str(world_id)[:8])
        toast = getattr(getattr(self.ctx, "window", None), "toast", None)
        if callable(toast):
            toast(f"Mods ready for {self.name}", "Press Join on the world.", "success")


def tell_when_ready(ctx, world_id, name):
    model = ctx.client_mods
    watch = getattr(model, "ready_watch", None)
    if watch is None:
        watch = model.ready_watch = ReadyWatch(ctx, model)
    watch.world_id, watch.name = world_id, name
