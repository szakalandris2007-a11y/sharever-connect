"""Share this world's setup (a world page's More menu): its mods, its settings, or the whole world, saved to the
account's lists as the kind that fits and then shared like any other list.

* Mods only becomes a mod list; Settings only a settings profile; Mods + settings + map a world profile.
* The world is read once (worlds/get), turned into a profile the way an import is (passwords, RCON settings and
  web addresses never leave the PC), checked here, then saved with modlists/save as a new private list.
* Share opens on it at once: who sees it, its code, and Publish to Community.

Nothing about the world changes, and nothing is saved before a choice is made.
"""

import json
import logging

from PySide6.QtCore import Qt

from ..components import Dialog, label
from .mods_parts import ChoiceRow, kind_words, refusal_words

log = logging.getLogger(__name__)

MENU_WORDS = "Share this world’s setup"
TITLE = "Share this world’s setup"
LINE = "It is saved to My lists, under Mods. Then you choose who sees it."
CHOICES = (("mods", "Mods only", "A mod list: this world’s mods, in load order."),
           ("settings", "Settings only", "A settings profile: this world’s game settings, no mods."),
           ("world", "Mods + settings + map", "A world profile: everything for a world like this one."))
NOT_LIVE = "Shared lists aren’t on Sharever yet."
NOT_READ = "Connect couldn’t read this world’s setup."
NO_MODS = "This world has no mods to share."


class SetupDialog(Dialog):
    """Which part of the world to share: three choices, each with one plain line."""

    def __init__(self, parent, name):
        super().__init__(parent, TITLE, confirm="Save and share", cancel="Cancel", header_icon="share", why=LINE)
        what = label(str(name), "small")
        what.setTextFormat(Qt.TextFormat.PlainText)
        self.body.addWidget(what)
        self.kind = "world"
        self.rows = {}
        for key, title, detail in CHOICES:
            row = ChoiceRow(title, detail)
            row.picked.connect(lambda key=key: self.pick(key))
            self.rows[key] = row
            self.body.addWidget(row)
        self.confirm_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pick("world")

    def pick(self, key):
        self.kind = key
        for name, row in self.rows.items():
            row.setChecked(name == key)


def world_profile(reply, kind, name):
    """The world sharever.app answered with (worlds/get) as an ark_profiles.Profile of ``kind``."""
    from dataclasses import replace
    from ..ark_profiles import FORMAT, VERSION, read_world_file
    doc = {"format": FORMAT, "version": VERSION, "game": "ark_se", "kind": "world", "name": str(name or "")[:60],
           "mapId": reply.get("mapId"), "settings": reply.get("settings") if isinstance(reply.get("settings"), dict)
           else {}, "iniOverrides": reply.get("iniOverrides") or "",
           "gameIniOverrides": reply.get("gameIniOverrides") or "",
           "mods": [mod for mod in reply.get("mods") or () if isinstance(mod, dict)]}
    return replace(read_world_file(json.dumps(doc), str(name or "")), kind=kind)


def save_setup(parent, model, toast, reply, kind, name, share=None):
    """``reply`` (worlds/get) saved as a new list of ``kind``, then Share opened on it. False when it didn't start."""
    from ..ark_profiles import ImportProblem
    from .mods_kinds import share_parts, share_problem
    title = str(name or kind_words(kind))[:80]
    if kind != "settings" and not isinstance(reply.get("mods"), list):
        toast("The setup wasn’t shared", NOT_READ, "error")
        return False
    try:
        profile = world_profile(reply, kind, title)
    except ImportProblem:
        toast("The setup wasn’t shared", NOT_READ, "error")
        return False
    if kind == "mods" and not profile.mods:
        toast("The setup wasn’t shared", NO_MODS)
        return False
    words = share_problem(profile)
    if words:
        toast("The setup wasn’t shared", words)
        return False
    _kind, entries, settings = share_parts(profile)

    def made(full):
        toast(f"{kind_words(full.kind)} saved", f"{full.name} is in My lists, under Mods.", "success")
        if share is not None:
            return share(full)
        from .mods_dialogs import ShareDialog
        ShareDialog(parent, model, full, toast).exec()

    def failed(error):
        toast("The setup wasn’t shared", refusal_words(error) or model.words(error), "error")

    return model.create_list(title, entries, made, failed, kind=kind, settings=settings)


def share_setup(parent, ctx, call, toast, world_id, name, model=None, share=None):
    """The whole step: ask which part, read the world, save it as that kind, open Share."""
    from .mods_page import ModsModel
    model = model or ModsModel(ctx)
    if not model.live or model.api is None:
        toast("Not on Sharever yet", NOT_LIVE)
        return False
    dialog = SetupDialog(parent, name)
    if dialog.exec() != Dialog.DialogCode.Accepted:
        return False
    kind = dialog.kind

    def got(reply, error, _code=None):
        if error or not isinstance(reply, dict):
            toast("The setup wasn’t shared", f"{NOT_READ} {error or ''}".strip(), "error")
            return
        save_setup(parent, model, toast, reply, kind, name, share)

    return bool(call("worlds/get", {"worldId": world_id}, got, "read this world’s setup"))


def add_to_menu(menu, page):
    """ "Share this world’s setup" in a world page's More menu, for a world on sharever.app."""
    from ..components import icon
    from .world_menu import name_of, web_id
    source = page.source()
    world_id = web_id(source) if source is not None else ""
    if not world_id:
        return None
    action = menu.addAction(icon("Share", "secondary", 16), MENU_WORDS)
    action.triggered.connect(lambda checked=False: share_setup(
        page.window(), page.ctx, page.world_menu.call, page.world_menu.toast, world_id, name_of(source)))
    return action
