"""The by-hand save actions of a crew world in Worlds → More (final8).

Only what fits on this PC shows: Send save to… where this PC has the world's newest save, Get newest save
where it hasn't, Check save, Restore previous save when a kept copy can bring the newest save back, Cancel
while a copy or send of it runs, and Reset status. Each one goes the same checked, logged, cancelable way as
the automatic steps, and never two at once for one world.
"""

from ..components import confirm
from .. import save_tools

RESET_TEXT = ("Clears this PC’s local state of this world: a copy or send under way, its steps, waiting notes "
              "and its Sharever Network session. Then it reads everything again from sharever.app and from "
              "disk.\n\nIt never touches a save, a backup or a package, and never stops a server.")


def busy(crew, world_id):
    """True while a copy, Start or send of ``world_id`` runs on this PC (a second action would collide)."""
    world_id = str(world_id).lower()
    sender = getattr(crew, "sender", None)
    sending = getattr(sender, "sending", None)
    return bool((crew.starting is not None and str(crew.starting).lower() == world_id)
                or (callable(sending) and sending(world_id) is not None))


def holds_newest(crew, world_id):
    """True when this PC has a package of its own of the world to send (the newest it made as host)."""
    sender = getattr(crew, "sender", None)
    mine = (getattr(sender, "latest", None) or {}).get(str(world_id).lower())
    if not mine or not callable(getattr(sender, "package_for", None)):
        return False
    gone = getattr(sender, "_gone", None)
    return sender.package_for(world_id, mine.get("sha256")) is not None and not (callable(gone) and gone(world_id))


def only_newest_here(crew, world_id):
    """True when this PC holds the newest save of a crew world and no crew PC has confirmed having it: deleting
    this PC's copy could lose the world's only newest save (21 Dec: one PC must never lose it)."""
    world_id = str(world_id or "").lower()
    if crew is None or not world_id:
        return False
    try:
        if not holds_newest(crew, world_id):
            return False
        mine = ((getattr(crew.sender, "latest", None) or {}).get(world_id) or {}).get("sha256")
        log = getattr(crew, "log", None)
        entry = (getattr(log, "worlds", None) or {}).get(world_id) or {}
        same = bool(mine) and entry.get("sha256") == mine
        confirmed = same and any(step.get("step") == "confirmed" for step in log.steps(world_id))
        return not confirmed
    except Exception:   # noqa: BLE001  unsure: keep the save (offer Send first, never Delete)
        return True


def add_save_actions(menu, page, world, name):
    """Add the actions that fit to ``menu`` (a QMenu). ``page`` is the Worlds page (toast, window, web)."""
    ctx = page.ctx
    crew = getattr(ctx, "crew", None)
    world_id = str(world.get("worldId") or "").lower()
    if crew is None or not world_id:
        return
    menu.addSeparator()
    running = busy(crew, world_id)
    if running:
        menu.addAction("Cancel the copy").triggered.connect(lambda checked=False: cancel(page, world_id, name))
    if holds_newest(crew, world_id) and not save_tools.running_here(crew.engine, world_id):
        send = menu.addAction("Send save to…")
        send.setToolTip("Send this PC’s newest save of the world to the crew PCs you choose.")
        send.setEnabled(not running)
        send.triggered.connect(lambda checked=False: send_to(page, world_id, name))
    elif page.web.can_get_latest(world):
        latest = (crew.known.get(world_id) or {}).get("latest")
        if not (latest and crew.has_save(world_id, latest.get("sha256"))):
            get = menu.addAction("Get newest save")
            get.setToolTip("Ask the PC that has the newest save to send it here, check it and keep it. Doesn’t "
                           "start the world.")
            get.setEnabled(not running)
            get.triggered.connect(lambda checked=False, w=world: page.web.get_latest(w))
    check = menu.addAction("Check save")
    check.setToolTip("Compare this PC’s copy with the newest save sharever.app lists, byte for byte.")
    check.setEnabled(not running)
    check.triggered.connect(lambda checked=False: check_save(page, world_id, name))
    latest = (crew.known.get(world_id) or {}).get("latest")
    if save_tools.restorable(crew, world_id, latest) is not None:
        back = menu.addAction("Restore previous save…")
        back.setEnabled(not running)
        back.triggered.connect(lambda checked=False: restore(page, world_id, name))
    menu.addAction("Reset status…").triggered.connect(lambda checked=False: reset(page, world_id, name))


def send_to(page, world_id, name):
    from .send_save import SendSaveDialog
    SendSaveDialog(page.window(), page.ctx, world_id, name).exec()


def cancel(page, world_id, name):
    crew = page.ctx.crew
    stopped = crew.cancel(world_id)
    sender = getattr(crew, "sender", None)
    if sender is not None and sender.cancel_send(world_id):
        stopped = True
    if stopped:
        page.ctx.toast(f"Cancelled the copy of {name}", "Nothing changed on this PC.", "info")
    page.web.draw()


def _latest(page, world_id, then):
    """worlds/snapshots → newest save, then ``then(latest or None, error text or None)`` on the UI thread."""
    from .web_worlds import newest_save
    social = page.web.social
    if social is None:
        then(None, "Sign in to your Sharever account first.")
        return

    def listed(reply, error, code):
        then(None if error else newest_save(reply), error)

    if not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
        then(None, "Connect couldn’t ask sharever.app right now. Try again in a moment.")


def check_save(page, world_id, name):
    crew = page.ctx.crew

    def got(latest, error):
        if error:
            page.ctx.toast(f"Couldn’t check the save of {name}", error, "warning")
            return

        def done(verdict, failure):
            if failure is not None or verdict is None:
                page.ctx.toast(f"Couldn’t check the save of {name}", "Connect couldn’t read the files. Try again.",
                               "warning")
                return
            tone = {"up_to_date": "success", "damaged": "error"}.get(verdict.state, "info")
            page.ctx.toast(f"Check save · {name}", f"{verdict.text} (code {verdict.code})", tone)
            page.web.draw()

        crew.spawn(lambda: save_tools.check_save(crew, world_id, latest), done)

    _latest(page, world_id, got)


def restore(page, world_id, name):
    crew = page.ctx.crew
    if not confirm(page.window(), f"Restore the previous save of {name}?",
                   "A copy kept on this PC that is exactly the newest save sharever.app lists becomes this PC’s "
                   "copy again. It is checked byte for byte first. Nothing is deleted.", "Restore"):
        return

    def got(latest, error):
        if error:
            page.ctx.toast(f"Couldn’t restore the save of {name}", error, "warning")
            return

        def done(result, failure):
            ok, text, code = result if failure is None else (False, "Connect couldn’t read the files.", "C13")
            page.ctx.toast(f"Restore previous save · {name}", f"{text} (code {code})", "success" if ok else "warning")
            page.web.draw()

        crew.spawn(lambda: save_tools.restore(crew, world_id, latest), done)

    _latest(page, world_id, got)


def reset(page, world_id, name):
    crew = page.ctx.crew
    if not confirm(page.window(), f"Reset the status of {name}?", RESET_TEXT, "Reset status"):
        return
    jobs = getattr(crew, "jobs", None)
    link = getattr(getattr(getattr(crew, "sender", None), "transport", None), "link", None)
    ok, text, code = save_tools.reset_world(crew, world_id, link=link, worker=getattr(jobs, "worker", None),
                                            refresh=lambda: page.web.refresh(load=True))
    page.ctx.toast(f"Reset status · {name}", f"{text} (code {code})", "info" if ok else "warning")
