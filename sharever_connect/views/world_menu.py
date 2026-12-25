"""The world page's ⋯ menu (Worlds plan rev35, boards 21-23 and 45): Rename, the one save action that fits this
PC, Delete world; Leave world on someone else's world.

What it offers comes from world_state.menu, so it never offers what the world's state rules out: Delete waits
until the world is stopped ("Stop the world first."), and nothing here stops a world. Rename, Delete and Leave go
to sharever.app (worlds/update, worlds/delete, worlds/leave); a world kept only on this PC is the Worlds page's.
Delete and Leave are one press with Undo (undo.py) when nothing can be lost: the world can come back for 7 days
(world_trash.py) and its newest save is kept. Otherwise they ask first, as before.
"""

import logging

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QButtonGroup, QLineEdit

from .. import save_guard, world_state
from ..components import Activity, Dialog, label
from ..deleting import runs
from ..world_trash import KEPT_DAYS, trash
from .mods_parts import ChoiceRow
from .moments import BUSY, CHECKING
from .save_first import (DECIDE, STAY, STAY_WORLD, DeleteGuard, LeaveGuard, all_safe, decide_first, leave_or_ask,
                         open_running, stay)
from .undo import later, world_ref
from .world_dialog import about_world

log = logging.getLogger(__name__)

NAME_LIMIT = 60   # sharever.app's own limit (parity.py), the same as New world's
LOCAL_RENAME = "Only worlds on Sharever can be renamed from Connect."
STOP_FIRST = "Stop the world first."
DELETE_TEXT = "Removes the world for everyone. This can’t be undone. The save on this PC stays."
DELETE_ALL_TEXT = "Removes the world for everyone. This can’t be undone."
DELETE_KEPT_TEXT = f"Removes the world for everyone. You can bring it back for {KEPT_DAYS} days."
FREE_WITHIN = 60   # s a delete waits for a step of Connect that is under way
EVERYWHERE = ("Everywhere", "Gone for everyone and from your list. Its save here is backed up first.")
ONLY_HERE = ("Only from this PC", "It stays in your Worlds list. Its save here is backed up first.")
STARTS_HERE = "It’s starting on this PC. Wait until it runs, then stop it."
BEING_SENT = "Its save is being sent right now. Delete it once the save has arrived."
CONFIRM_LABEL = "Type the world’s name to confirm"


# Which world, and what fits -----------------------------------------------------------------------
def web_id(source):
    """The sharever.app world id for a card's source, or ""."""
    kind, world = source
    if kind == "web":
        return str(world.get("worldId") or "")
    from .worlds import web_world_id
    return web_world_id(world) or "" if getattr(world, "studio", False) else ""


def name_of(source):
    kind, world = source
    return (world.get("name") or "World") if kind == "web" else world.title


def facts(source, word, ctx):
    """world_state.Facts with where the newest save is, from the crew copies this PC knows."""
    from .world_tabs import facts_for
    base = facts_for(source, word)
    kind, world = source
    if kind != "web" or not world.get("crewName"):
        return base
    from dataclasses import replace
    from .save_menu import holds_newest
    crew = getattr(ctx, "crew", None)
    world_id = web_id(source).lower()
    try:
        here = crew is not None and holds_newest(crew, world_id)
    except Exception:   # noqa: BLE001 - a copy being written right now: no save action this time
        return base
    return replace(base, save_on="here" if here else "other", save_pc=world.get("hostName") or "")


def items(source, word, ctx):
    """[(MenuItem, action name)]: what the ⋯ menu shows for this world on this PC."""
    found = facts(source, word, ctx)
    entries = []
    for item in world_state.menu(found):
        name = {"Rename": "rename", "Bring the save to this PC": "bring", "Send save to…": "send",
                "Delete world…": "delete", "Leave world": "leave",
                world_state.LEAVE_CREW: "leave_crew"}.get(item.text, "crew")
        if name in ("send", "bring") and not found.crew:
            continue   # save copies travel between a crew's PCs only
        if name == "rename" and not web_id(source):
            from dataclasses import replace
            item = replace(item, enabled=False, why=LOCAL_RENAME)
        if name == "leave_crew":
            crew = crew_of(ctx, source)
            if crew is None or crew.role == "owner":
                continue   # your own crew isn't left, and one Connect hasn't read yet can't be
        if name == "leave" and item.enabled and pending_leave(ctx, source)[0]:
            from dataclasses import replace
            item = replace(item, text=DECIDE)   # the leave waits for the save: the way back, and the way out
        if name == "delete":
            from dataclasses import replace
            item = replace(item, text="Delete world")
            if trash(ctx).live and copy_here(ctx, web_id(source)) is not None:
                entries.append((world_state.MenuItem("Remove from this PC", "Storage", item.enabled, item.why),
                                "remove_here"))
        entries.append((item, name))
    return entries


def copy_here(ctx, world_id):
    """This PC's copy of a world of the account (ark_worlds.World), or None."""
    from .worlds import uuid_key
    hosting = getattr(ctx, "hosting", None)
    key = uuid_key(world_id)
    return next((world for world in (*(getattr(hosting, "worlds", None) or ()),
                                     *(getattr(hosting, "web_worlds", None) or ())) if world.key == key), None)


def once_free(owner, held, go, refused, until=None):
    """``go()`` as soon as ``held()`` has nothing against it. A step of Connect that is under way is waited for;
    anything else, or one that takes too long, ends in ``refused(why)``."""
    import time
    until = time.monotonic() + FREE_WITHIN if until is None else until
    why = held()
    if not why:
        go()
    elif why in (BUSY, CHECKING) and time.monotonic() < until:
        QTimer.singleShot(1000, owner, lambda: once_free(owner, held, go, refused, until))
    else:
        refused(why)


def kept_save(where, world_id):
    """Whether deleting the world everywhere surely keeps its newest save: it is safe elsewhere, or it is on this PC,
    where it is backed up first."""
    found = (where or {}).get(str(world_id).lower())
    return found is not None and (found.safe or found.state in (save_guard.HERE, save_guard.UNSENDABLE)
                                  or found.state == save_guard.PACKING and found.why != save_guard.READING)


def crew_of(ctx, source):
    """The crew (social.Crew) a crew world belongs to, as sharever.app lists it, or None."""
    world = source[1] if source[0] == "web" else {}
    crews = getattr(getattr(ctx, "social", None), "crews", None)
    crews = crews if isinstance(crews, (list, tuple)) else ()
    world_id, crew_id, name = web_id(source).lower(), world.get("crewId"), world.get("crewName")
    if crew_id or getattr(getattr(ctx, "social", None), "crews_whole", True) is False:
        name = None   # its crew isn't in the list, or one couldn't be read: another may have the same name
    for fits in (lambda crew: crew_id and str(crew.crew_id).lower() == str(crew_id).lower(),
                 lambda crew: any(str(w).lower() == world_id for w, _name in crew.worlds),
                 lambda crew: name and crew.name == name):
        found = [crew for crew in crews if fits(crew)]
        if len(found) == 1:   # two crews of one name: never the wrong one
            return found[0]
    return None


def pending_leave(ctx, source):
    """(key, entry) of this world's leave that waits for its save to go back, or (None, None)."""
    leaving = getattr(ctx, "leaving", None)
    world_id = web_id(source)
    if leaving is None or not world_id:
        return None, None
    try:
        key, entry = leaving.for_world(world_id)
    except Exception:   # noqa: BLE001 - no waiting leave shown rather than a broken menu
        return None, None
    return (key, entry) if key and entry.get("kind") == "world" else (None, None)


def running(source, word):
    """True while the world starts, runs (here or elsewhere) or stops: nothing destructive then."""
    from .world_tabs import facts_for
    return world_state.state_of(facts_for(source, word)) in (
        world_state.STARTING, world_state.RUNNING_HERE, world_state.RUNNING_ELSEWHERE, world_state.STOPPING)


STOP_HERE = "This world runs on this PC. Choose Save and stop first."   # Leave while it runs here (0.5.0)


# Dialogs --------------------------------------------------------------------------------------------
class RenameDialog(Dialog):
    def __init__(self, parent, name):
        super().__init__(parent, "Rename this world", "", confirm="Rename", header_icon="Document")
        self.body.addWidget(label("World name", "row-title"))
        self.field = QLineEdit(name)
        self.field.setMaxLength(NAME_LIMIT)
        self.field.setAccessibleName("World name")
        self.field.selectAll()
        self.body.addWidget(self.field)
        self.problem = label("", "field-error", wrap=True)   # the same rules as New world's name
        self.problem.hide()
        self.body.addWidget(self.problem)
        self.original = name
        self.field.textChanged.connect(self.check)
        self.check()

    def name(self):
        return " ".join(self.field.text().split())

    def check(self, *_):
        from .create_world import name_problem
        name = self.name()
        problem = name_problem(name) if name else ""   # an empty field just waits: Rename stays off
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.confirm_button.setEnabled(bool(name) and name != self.original and not problem)


class DeleteWebDialog(DeleteGuard):
    """Delete the world in the account, for everyone. The name is typed first. Unless the world's newest save is
    known to be safe elsewhere (``only_here``) it says so and offers Send the save first or Keep a copy on this PC
    beside Delete anyway. ``where``: what save_guard.check found. ``running``: Delete is off ("Save and stop the
    world first."); nothing here stops it.

    ``here`` (0.5.4): this PC has a copy too, so the player picks: Everywhere, or Only from this PC (``choice``: "all"
    or "here"). ``begin(tell)`` deletes it everywhere while the window stays open: it returns why it can't begin, or "",
    and tells how it goes (deleting.Deletions). Closing the window meanwhile stops nothing."""

    def __init__(self, parent, name, ctx=None, world_id="", only_here=False, running=False, where=None, here=False,
                 begin=None):
        self.only_here = bool(only_here)
        self.choice, self.begin, self.working, self.over, self.done_words = "all", begin, False, False, ""
        super().__init__(parent, f"Delete {name}?", "" if here else DELETE_TEXT if begin is None else DELETE_ALL_TEXT,
                         confirm="Delete anyway" if self.only_here else "Delete world", destructive=True)
        about_world(self, ctx=ctx, world_id=world_id)
        if begin is not None and not here and trash(ctx).live:
            self.detail.setText(DELETE_KEPT_TEXT)
        self.choices = []
        if here:
            self.group = QButtonGroup(self)
            for key, (words, what) in (("all", EVERYWHERE), ("here", ONLY_HERE)):
                pick = ChoiceRow(words, what, fact=True)   # what would be gone is seen before the press
                pick.setText(words)
                pick.setChecked(key == "all")
                pick.toggled.connect(lambda on, key=key: on and self.pick(key))
                self.group.addButton(pick)
                self.body.addWidget(pick)
                self.choices.append(pick)
        self.confirm_label = label(CONFIRM_LABEL, "row-title")
        self.body.addWidget(self.confirm_label)
        self.field = QLineEdit()
        self.field.setAccessibleName(CONFIRM_LABEL)
        self.field.setPlaceholderText(name)
        self.body.addWidget(self.field)
        self.expected = name
        self.field.textChanged.connect(lambda _text: self.update_buttons())
        if self.only_here:
            self.add_delete_guard(ctx, [(world_id, name)], "Delete world", where)
        self.status = label("", "small", wrap=True)
        self.problem = label("", "warning-small", wrap=True)
        self.activity = Activity("Deleting the world")
        for part in (self.status, self.activity, self.problem):
            part.hide()
            self.body.addWidget(part)
        if running:
            self.block_running()
        self.update_buttons()

    def pick(self, key):
        self.choice = key
        for part in (self.confirm_label, self.field):
            part.setVisible(key == "all")
        self.show_problem("")
        self.update_buttons()

    def matches(self):
        return self.field.text().strip() == self.expected.strip()

    def allowed(self):
        return not self.working and (self.choice == "here" or self.matches())

    # Everywhere, while the window is open
    def accept(self):
        if self.running or not self.allowed():
            return
        if self.begin is None or self.choice == "here":
            super().accept()
            return
        self.outcome = "plain" if self.clear else "anyway"
        self.go()

    def guarded(self, how):   # the save was sent, or a copy is kept: the delete goes on
        if self.begin is None or self.choice == "here":
            super().guarded(how)
            return
        if self.working:
            return   # Delete anyway was pressed meanwhile: it is on its way already
        if not self.matches():   # never without the typed name
            self.update_buttons()
            return
        self.outcome = how
        self.go()

    def update_buttons(self):
        super().update_buttons()
        held = self.working or self.guard is not None and self.guard.working   # what was confirmed stays as it was
        for part in (*self.choices, self.field):
            part.setEnabled(not held)

    def go(self):
        self.show_problem("")
        self.set_working(True)
        why = self.begin(self.tell)
        if why:
            self.tell("failed", why)

    def tell(self, state, words):
        """How it goes (deleting.Deletions). False once the window is closed: it is said elsewhere then."""
        if self.over:
            return False
        if state == "working":
            self.status.setText(words)
            self.status.setVisible(bool(words))
            self.update_buttons()
        elif state == "failed":
            self.set_working(False)
            self.show_problem(words)
        else:
            self.done_words = words
            Dialog.accept(self)
        return True

    def set_working(self, on):
        self.working = on
        self.activity.setVisible(on)
        self.cancel_button.setText("Close" if on else "Cancel")   # closing it stops nothing
        if not on:
            self.status.hide()
        self.update_buttons()

    def show_problem(self, words):
        self.problem.setText(words)
        self.problem.setVisible(bool(words))
        self.update_buttons()

    def done(self, result):
        self.over = True
        super().done(result)


def delete_both(ctx, window, web, world_id, name, blocked, after=lambda: None):
    """Delete a world of the player's account in one go (0.5.4). ``web``: the Worlds page's list. With a copy of the
    world on this PC too the window gives the choice, wherever it was opened from. ``blocked()``: why it can't be deleted
    now, or "". ``after()``: once it is gone everywhere."""
    from .crew_delete import starts_here
    from .worlds import delete_blocked_reason, uuid_key
    world_id = str(world_id).lower()
    key = uuid_key(world_id)
    worlds, crew = [(world_id, name)], getattr(ctx, "crew", None)

    def row():
        site = getattr(web, "site", None)
        return (site.get(world_id) if isinstance(site, dict) else None) or {}

    def local():
        """This PC's copy, looked up each time: right after Connect starts its worlds aren't read yet."""
        here = (*(getattr(ctx.hosting, "worlds", None) or ()), *(getattr(ctx.hosting, "web_worlds", None) or ()))
        return next((world for world in here if world.key == key), None)   # a world of the account is in web_worlds

    def here_held():
        copy = local()
        return delete_blocked_reason(ctx, copy, False) if copy is not None else ""

    def held():
        if runs(row()):
            return STOP_FIRST
        if starts_here(crew, world_id):   # sharever.app still calls it stopped while its newest save comes in
            return STARTS_HERE
        return blocked() or here_held() or (BEING_SENT if save_guard.transferring(crew, world_id) else "")

    def soon(listed):
        """One press, then Undo: it can come back for 7 days, and its newest save is kept."""
        waiting = later(ctx)

        def send(entry):
            def refused(why):
                entry.finish(False)
                ctx.toast(f"{listed} wasn’t deleted", why, "warning")

            def tell(state, words):
                if state == "failed":
                    refused(words)
                elif state == "done":
                    entry.finish(True)
                    trash(ctx).read(now=True)
                return True

            def go():
                why = ctx.deleting.start(world_id, key, row().get("name") or listed, row(), tell)
                if why:
                    refused(why)

            once_free(waiting, held, go, refused)

        waiting.add([world_ref(world_id)], f"{listed} deleted", f"You can bring it back for {KEPT_DAYS} days.", send)
        after()

    def ask(where):
        listed = row().get("name") or name   # as sharever.app has it now: worlds/delete takes only that name
        why = held()
        if trash(ctx).live and kept_save(where, world_id) and (not why or why in (BUSY, CHECKING)):
            soon(listed)
            return
        dialog = DeleteWebDialog(window, listed, ctx, world_id, not all_safe(where, worlds), where=where,
                                 running=bool(blocked()) or runs(row()), here=local() is not None, begin=lambda tell: held()
                                 or ctx.deleting.start(world_id, key, listed, row(), tell))
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        toast = getattr(ctx, "toast", lambda *_words: None)
        if dialog.choice == "all":
            toast("World deleted", dialog.done_words, "success")
            after()
        elif held():
            toast(f"{listed} wasn’t deleted", held(), "warning")
        elif local() is not None and ctx.hosting.delete_world(key):
            toast(f"Deleting {listed} from this PC", "Its save is backed up first.", "info")

    decide_first(ctx, worlds, ask)


class LeaveDialog(LeaveGuard):
    """Leave someone else's world. Unless its newest save is known to be safe elsewhere (``guarded``) it also offers to
    send the save or keep a copy, with the same press (LeaveGuard)."""

    def __init__(self, parent, name, owner, ctx=None, world_id="", guarded=False, running=False, where=None):
        super().__init__(parent, f"Leave {name}?",
                         f"The world disappears from your Worlds list. {owner or 'Its owner'} can invite you again.",
                         confirm="Leave world", cancel=STAY, destructive=True)
        about_world(self, ctx=ctx, world_id=world_id)
        if guarded:
            self.add_leave_guard(ctx, [(world_id, name)], "Leave world", where)
        if running:
            self.block_running((world_id, name))


# Actions ----------------------------------------------------------------------------------------------
class WorldMenu:
    """The ⋯ menu's actions for one world page. ``page`` is the WorldPage (ctx, its card, window)."""

    def __init__(self, page):
        self.page = page

    @property
    def ctx(self):
        return self.page.ctx

    def word(self):
        return getattr(self.page.card, "inspect", ("", "", ""))[2]

    def worlds_view(self):
        return self.page.worlds_view()

    def toast(self, title, body="", tone="info"):
        toast = getattr(self.ctx, "toast", None)
        if callable(toast):
            toast(title, body, tone)

    def call(self, path, body, then, action):
        social = getattr(self.ctx, "social", None)
        if social is None or not getattr(social, "available", True) or not hasattr(social, "call"):
            self.toast("Sign in to Sharever first", "Connect needs your account to change this world.", "error")
            return False
        return social.call(path, body, then, action)

    def reload(self, back=False):
        view = self.worlds_view()
        web = getattr(view, "web", None)
        if web is not None and hasattr(web, "refresh"):
            web.refresh(load=True)
        if back:
            from .common import WORLDS
            self.ctx.open_view(WORLDS)

    def run(self, name):
        source = self.page.source()
        if source is None:
            return
        getattr(self, name)(source)

    # Rename
    def rename(self, source):
        world_id = web_id(source)
        if not world_id:
            return
        dialog = about_world(RenameDialog(self.page.window(), name_of(source)), ctx=self.ctx, world_id=world_id)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        new = dialog.name()
        from .create_world import name_problem
        if not new or name_problem(new):   # Enter can't get round the dialog's own check
            return
        revision = source[1].get("revision") if source[0] == "web" else None

        def updated(_reply, error, _code=None):
            if error:
                self.toast("The world wasn’t renamed", error, "error")
                return
            self.toast("World renamed", f"It’s called {new} now.", "success")
            self.reload()

        def update(at):
            self.call("worlds/update", {"worldId": world_id, "expectedRevision": at, "name": new}, updated,
                      "rename this world")

        if isinstance(revision, int) and not isinstance(revision, bool):
            update(revision)
            return

        def got(reply, error, _code=None):   # the world's newest revision first: a rename never undoes another change
            at = reply.get("revision") if isinstance(reply, dict) else None
            if error or not isinstance(at, int):
                self.toast("The world wasn’t renamed", error or "Connect couldn’t read the world. Try again.",
                           "error")
                return
            update(at)

        self.call("worlds/get", {"worldId": world_id}, got, "read this world")

    # Delete
    def delete(self, source):
        if running(source, self.word()):
            self.toast("The world is running", STOP_FIRST, "error")   # never stopped from here
            return
        kind, world = source
        if kind == "local":
            view = self.worlds_view()
            if view is not None and hasattr(view, "delete_world"):
                view.delete_world(world)   # its own confirm dialog ("Remove from this PC")
            return
        if getattr(self.ctx, "deleting", None) is not None:
            view = self.worlds_view()
            delete_both(self.ctx, self.page.window(), getattr(view, "web", None), web_id(source), name_of(source),
                        lambda: STOP_FIRST if running(source, self.word()) else "", lambda: self.reload(back=True))
            return
        # Never refused over the newest save (build27): unless it is known to be safe elsewhere the dialog offers
        # Send the save first or Keep a copy beside Delete anyway, and comes back accepted only once that is done or
        # chosen.
        worlds = [(web_id(source), name_of(source))]
        decide_first(self.ctx, worlds, lambda where: self.ask_delete(source, worlds, where))

    def listed_name(self, source):
        """The world's name as sharever.app has it now, to the letter: it may be renamed since the menu opened, and
        worlds/delete takes only that name."""
        web = getattr(self.worlds_view(), "web", None)
        site = getattr(web, "site", None)
        listed = site.get(web_id(source).lower()) if isinstance(site, dict) else None
        return (listed or {}).get("name") or name_of(source)

    def ask_delete(self, source, worlds, where):
        name = self.listed_name(source)
        dialog = DeleteWebDialog(self.page.window(), name, self.ctx, worlds[0][0],
                                 not all_safe(where, worlds), where=where)
        if dialog.exec() != Dialog.DialogCode.Accepted or not dialog.matches():
            return
        if running(source, self.word()):   # it started while the dialog was open
            self.toast("The world is running", STOP_FIRST, "error")
            return

        def deleted(_reply, error, _code=None):
            if error:
                self.toast("The world wasn’t deleted", error, "error")
                return
            self.toast("World deleted", f"{name} is gone from Sharever. Its save stays on this PC.",
                       "success")
            self.reload(back=True)

        self.call("worlds/delete", {"worldId": web_id(source), "confirmName": dialog.field.text().strip()},
                  deleted, "delete this world")

    # Leave
    def leave(self, source):
        kind, world = source
        if kind != "web" or world.get("crewName"):
            return   # a crew world is left by leaving the crew
        world_id, name, owner = web_id(source), name_of(source), world.get("ownerName") or ""
        key, _entry = pending_leave(self.ctx, source)
        if key:   # the leave waits for the save already: show it, with Stay in the world
            if stay(self.page.window(), self.ctx, key, name, STAY_WORLD):
                self.reload()
            return
        # A world someone else owns can only be left. With its newest save on this PC the dialog offers it back first.
        decide_first(self.ctx, [(world_id, name)], lambda where: self.ask_leave(world_id, name, owner, where))

    def leave_soon(self, world_id, name, owner):
        """One press, then Undo: its newest save is safe elsewhere."""
        def send(entry):
            def left(_reply, error, _code=None):
                entry.finish(not error)
                if error:
                    self.toast("You’re still in this world", error, "error")
                else:
                    self.reload()

            def again():   # a newer save, or the world started, since then
                entry.finish(False)
                decide_first(self.ctx, [(world_id, name)], lambda now: self.ask_leave(world_id, name, owner, now))

            leave_or_ask(self.ctx, [(world_id, name)], {},
                         lambda: self.call("worlds/leave", {"worldId": world_id}, left, "leave this world") is not False
                         or entry.finish(False), again)

        later(self.ctx).add([world_ref(world_id)], f"You left {name}", f"{owner or 'Its owner'} can invite you again.",
                            send, at_quit=True)
        self.reload(back=True)

    def remove_here(self, source):
        """Only this PC's copy of a world of your account."""
        view, copy = self.worlds_view(), copy_here(self.ctx, web_id(source))
        if copy is not None and view is not None and hasattr(view, "remove_here"):
            view.remove_here(copy)

    def ask_leave(self, world_id, name, owner, where):
        worlds = [(world_id, name)]
        if all_safe(where, worlds) and not save_guard.running_here(getattr(self.ctx, "crew", None), world_id):
            self.leave_soon(world_id, name, owner)
            return
        dialog = LeaveDialog(self.page.window(), name, owner, self.ctx, world_id, not all_safe(where, worlds),
                             running=save_guard.running_here(getattr(self.ctx, "crew", None), world_id), where=where)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        if dialog.outcome == "open":
            open_running(self.ctx, self.page.window(), dialog)
            return

        def again():   # a newer save, or the world started, since the dialog said what is here
            decide_first(self.ctx, worlds, lambda now: self.ask_leave(world_id, name, owner, now))

        leave_or_ask(self.ctx, worlds, dialog.accepted_saves(), lambda: self.leave_now(world_id, name), again)

    def leave_now(self, world_id, name):
        def left(_reply, error, _code=None):
            if error:
                self.toast("You’re still in this world", error, "error")
                return
            self.toast("You left the world", name, "success")
            self.reload(back=True)

        self.call("worlds/leave", {"worldId": world_id}, left, "leave this world")

    # Save copies (crew worlds)
    def send(self, source):
        from .save_menu import send_to
        view = self.worlds_view()
        if view is not None:
            send_to(view, web_id(source).lower(), name_of(source))

    def bring(self, source):
        view = self.worlds_view()
        web = getattr(view, "web", None)
        if web is not None and hasattr(web, "get_latest"):
            web.get_latest(source[1])

    def friends_view(self):
        from .common import FRIENDS
        views = getattr(self.page.window(), "views", None) or ()
        return views[FRIENDS] if len(views) > FRIENDS else None

    def leave_crew(self, source):
        """Leave the crew this world is in, with the crew's own dialog, from here."""
        crew, friends = crew_of(self.ctx, source), self.friends_view()
        if crew is not None and friends is not None:
            friends.leave(crew, through=True)

    def crew(self, source):
        from .common import FRIENDS
        self.ctx.open_view(FRIENDS)
        crew, friends = crew_of(self.ctx, source), self.friends_view()
        if crew is not None and friends is not None:
            friends.show_crew(crew.crew_id)
