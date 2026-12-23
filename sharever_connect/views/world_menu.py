"""The world page's ⋯ menu (Worlds plan rev35, boards 21-23 and 45): Rename, the one save action that fits this
PC, Delete world; Leave world on someone else's world.

What it offers comes from world_state.menu, so it never offers what the world's state rules out: Delete waits
until the world is stopped ("Stop the world first."), and nothing here stops a world. Rename, Delete and Leave go
to sharever.app (worlds/update, worlds/delete, worlds/leave); a world kept only on this PC uses Connect's own
"Remove from this PC" dialog. Every destructive step asks first.
"""

import logging

from PySide6.QtWidgets import QLineEdit

from .. import world_state
from ..components import Dialog, dialog, label

log = logging.getLogger(__name__)

NAME_LIMIT = 60   # sharever.app's own limit (parity.py), the same as New world's
RENAME_TEXT = "Everyone who plays here sees the new name. Saves, settings and mods stay as they are."
LOCAL_RENAME = "Only worlds on sharever.app can be renamed from Connect."
STOP_FIRST = "Stop the world first."
DELETE_ROWS = (("On Sharever", "The world disappears for everyone in it."),
               ("On this PC", "Its save and settings stay on this PC."),
               ("On other PCs", "Copies of the save stay there until their owners remove them."))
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
                "Delete world": "delete", "Leave world": "leave"}.get(item.text, "crew")
        if name in ("send", "bring") and not found.crew:
            continue   # save copies travel between a crew's PCs only
        if name == "rename" and not web_id(source):
            from dataclasses import replace
            item = replace(item, enabled=False, why=LOCAL_RENAME)
        entries.append((item, name))
    return entries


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
        self.body.addWidget(label(RENAME_TEXT, "small", wrap=True))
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


class DeleteWebDialog(Dialog):
    def __init__(self, parent, name):
        super().__init__(parent, f"Delete {name}?", "", confirm="Delete world", destructive=True)
        for title, words in DELETE_ROWS:
            self.body.addWidget(label(f"{title}: {words}", "small", wrap=True))
        self.body.addWidget(label(CONFIRM_LABEL, "row-title"))
        self.field = QLineEdit()
        self.field.setAccessibleName(CONFIRM_LABEL)
        self.field.setPlaceholderText(name)
        self.body.addWidget(self.field)
        self.expected = name
        self.field.textChanged.connect(lambda _text: self.confirm_button.setEnabled(self.matches()))
        self.confirm_button.setEnabled(False)

    def matches(self):
        return self.field.text().strip() == self.expected.strip()


class LeaveDialog(Dialog):
    def __init__(self, parent, name, owner):
        super().__init__(parent, f"Leave {name}?",
                         f"The world disappears from your Worlds list. {owner or 'Its owner'} can invite you again.",
                         confirm="Leave world", destructive=True)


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
        dialog = RenameDialog(self.page.window(), name_of(source))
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
        dialog = DeleteWebDialog(self.page.window(), name_of(source))
        if dialog.exec() != Dialog.DialogCode.Accepted or not dialog.matches():
            return

        def deleted(_reply, error, _code=None):
            if error:
                self.toast("The world wasn’t deleted", error, "error")
                return
            self.toast("World deleted", f"{name_of(source)} is gone from Sharever. Its save stays on this PC.",
                       "success")
            self.reload(back=True)

        self.call("worlds/delete", {"worldId": web_id(source), "confirmName": dialog.field.text().strip()},
                  deleted, "delete this world")

    # Leave
    def leave(self, source):
        kind, world = source
        if kind != "web" or world.get("crewName"):
            return   # a crew world is left by leaving the crew
        if LeaveDialog(self.page.window(), name_of(source), world.get("ownerName") or "").exec() \
                != Dialog.DialogCode.Accepted:
            return

        # 0.5.0: never while this PC has, or may have, its newest save (leave_guard reads the disk: off this thread)
        from .. import leave_guard
        crew, world_id = getattr(self.ctx, "crew", None), web_id(source)

        def checked(state, error=None):
            if error is None and state == leave_guard.FREE:
                self.call("worlds/leave", {"worldId": world_id}, left, "leave this world")
            else:
                self.stay(name_of(source), STOP_HERE if state == leave_guard.RUNNING else leave_guard.HOW_SHARED)

        def left(_reply, error, _code=None):
            if error:
                self.toast("You’re still in this world", error, "error")
                return
            self.toast("You left the world", name_of(source), "success")
            self.reload(back=True)

        if callable(getattr(crew, "spawn", None)):
            crew.spawn(lambda: leave_guard.status(crew, world_id), checked)
        else:
            checked(leave_guard.MAYBE)

    def stay(self, name, why):
        """Leaving was refused: a message with one OK, not a toast that is gone in a moment."""
        dialog(self.page.window(), f"You’re still in {name}", why)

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

    def crew(self, source):
        from .common import FRIENDS
        self.ctx.open_view(FRIENDS)
