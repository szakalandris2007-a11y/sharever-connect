"""The by-hand save actions of a crew world in Worlds → More (final8).

Only what fits on this PC shows: Send save to… where this PC has the world's newest save, Get newest save
where it hasn't, Check save, Restore previous save when a kept copy can bring the newest save back, Cancel
while a copy or send of it runs, and Reset status. Each one goes the same checked, logged, cancelable way as
the automatic steps, and never two at once for one world.
"""

from ..components import confirm
from ..frame_clock import when_idle
from ..popover import refuse
from .. import save_guard, save_tools

RESET_TEXT = ("Clears what this PC remembers of this world’s copies and steps, then reads everything again.\n\nSaves "
              "and backups stay, and no server stops.")


def busy(crew, world_id):
    """True while a copy, Start or send of ``world_id`` runs on this PC (a second action would collide)."""
    world_id = str(world_id).lower()
    sender = getattr(crew, "sender", None)
    sending = getattr(sender, "sending", None)
    return bool((crew.starting is not None and str(crew.starting).lower() == world_id)
                or (callable(sending) and sending(world_id) is not None))


def busy_words(crew, world_id):
    """Why the save actions wait while ``busy``, or ""."""
    if not busy(crew, world_id):
        return ""
    if crew.starting is not None and str(crew.starting).lower() == str(world_id).lower():
        return "This PC is getting or starting this world right now."
    return "This PC is sending a save of this world right now."


def holds_newest(crew, world_id):
    """True when this PC has a package of its own of the world to send (the newest it made as host)."""
    sender = getattr(crew, "sender", None)
    mine = (getattr(sender, "latest", None) or {}).get(str(world_id).lower())
    if not mine or not callable(getattr(sender, "package_for", None)):
        return False
    gone = getattr(sender, "_gone", None)
    return sender.package_for(world_id, mine.get("sha256")) is not None and not (callable(gone) and gone(world_id))


def only_newest_here(crew, world_id):
    """True when this PC has a package of a crew world to send and no crew PC has confirmed having it. False says
    nothing about a save that isn't packed or can't be read: leaving and deleting ask save_guard.newest instead."""
    world_id = str(world_id or "").lower()
    if crew is None or not world_id:
        return False
    try:
        if not holds_newest(crew, world_id):
            return False
        mine = ((getattr(crew.sender, "latest", None) or {}).get(world_id) or {}).get("sha256")
        return not save_guard.crew_has(crew, world_id, mine)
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
    why = busy_words(crew, world_id)
    if why:
        menu.addAction("Cancel the copy").triggered.connect(lambda checked=False: cancel(page, world_id, name))
    if holds_newest(crew, world_id) and not save_tools.running_here(crew.engine, world_id):
        send = menu.addAction("Send save to…")
        send.setToolTip("Send this PC’s newest save of the world to the crew PCs you choose.")
        refuse(send, why)
        send.triggered.connect(lambda checked=False: send_to(page, world_id, name))
    elif page.web.can_get_latest(world):
        latest = (crew.known.get(world_id) or {}).get("latest")
        if not (latest and crew.has_save(world_id, latest.get("sha256"))):
            get = menu.addAction("Get newest save")
            get.setToolTip("Asks the PC with the newest save to send it here. Doesn’t start the world.")
            refuse(get, why)
            get.triggered.connect(lambda checked=False, w=world: page.web.get_latest(w))
    check = menu.addAction("Check save")
    check.setToolTip("Checks whether this PC’s copy is the newest save.")
    refuse(check, why)
    check.triggered.connect(lambda checked=False: check_save(page, world_id, name))
    latest = (crew.known.get(world_id) or {}).get("latest")
    if save_tools.restorable(crew, world_id, latest) is not None:
        back = menu.addAction("Restore previous save…")
        refuse(back, why)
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


def _answered(page, *words):
    """Show what a save action found: the pages first, then the notice, and neither while something still moves (28 Dec:
    the menu was closing when Check save's answer came, and one frame took 88 ms)."""
    def show():
        page.web.draw()
        page.ctx.toast(*words)

    when_idle(("save action answered", id(page)), show)


def _latest(page, world_id, then):
    """worlds/snapshots → newest save, then ``then(latest or None, error text or None)`` on the UI thread."""
    from .web_worlds import newest_save
    social = page.web.social
    if social is None:
        then(None, "Sign in to Sharever first.")
        return

    def listed(reply, error, code):
        then(None if error else newest_save(reply), error)

    if not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
        then(None, "Connect couldn’t ask Sharever right now. Try again in a moment.")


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
            _answered(page, f"Check save · {name}", f"{verdict.text} (code {verdict.code})", tone)

        crew.spawn(lambda: save_tools.check_save(crew, world_id, latest), done)

    _latest(page, world_id, got)


def restore(page, world_id, name):
    crew = page.ctx.crew
    if not confirm(page.window(), f"Restore the previous save of {name}?",
                   "Puts the newest save back from a copy kept on this PC. Nothing is deleted.", "Restore"):
        return

    def got(latest, error):
        if error:
            page.ctx.toast(f"Couldn’t restore the save of {name}", error, "warning")
            return

        def done(result, failure):
            ok, text, code = result if failure is None else (False, "Connect couldn’t read the files.", "C13")
            _answered(page, f"Restore previous save · {name}", f"{text} (code {code})", "success" if ok else "warning")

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
