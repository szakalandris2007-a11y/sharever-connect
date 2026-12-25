"""A world's Mods tab (build13 feedback): add Steam Workshop mods by ID or link, put them in load order, turn
them off or remove them, up to 200, and keep the list with Save changes.

The list lives on sharever.app: read with ``worlds/get`` and saved whole with ``worlds/update`` at the world's
revision (the site replaces the mod list it gets and refuses a stale revision). Owners and admins can save;
anyone else sees the list. The list applies the next time the world starts, when the host PC downloads any
new mod.
"""

import logging
from types import SimpleNamespace

import shiboken6
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from ..components import button, icon, label, set_shown
from ..popover import PopMenu
from ..social_qt import NOT_CONNECTED
from ..steam_get import collection_id as steam_collection
from .mod_picker import MOD_LIMIT, ModPicker, size_words
from .parts import TabHead

log = logging.getLogger("sharever.world_mods")

READ_ONLY = "Only the world’s owner can change its mods."   # owner-only on sharever.app since 20 Dec
STALE = ("Someone else changed this world meanwhile. Your list is kept: press Save changes again.")
OTHER_MODS = ("Someone else changed this world’s mods meanwhile. Yours aren’t saved. Press Discard to see the new "
              "list.")
APPLIES = "They count from the next start. The host PC downloads new mods then."
MANY = 30   # from here, the "?" says that starting and joining take longer
ORDER = "Number 1 loads first. Drag a mod to another place, or use its More."
LONGER = "With this many, the world takes longer to start, and friends download them all the first time they join."
LISTS_NOT_LIVE = "Mod lists aren’t on Sharever yet. They turn on by themselves when it has them."
SETTINGS_APPLY = "Changes apply the next time the world starts."
SETTINGS_STALE = "Someone else changed this world meanwhile. Open Mod settings again."
SETTINGS_AGAIN = ("Someone else changed this world meanwhile. Your changes are still here: press Save again.")
SETTINGS_OWNER = "Only the world’s owner can change these."
SETTINGS_HIDDEN = "Only the world’s owner can see and change its mod settings."
SETTINGS_FULL = "This world’s extra lines can’t take them as they are."
FROM_NEXT_START = "What you change here counts from the next start."
RUNNING = "This world is running. " + FROM_NEXT_START
PASTED = "Your pasted lines are saved."
NOT_UNDONE = "This world’s lines were changed again after that, so nothing was undone."
UP = ("running", "starting", "preparing", "stopping")


def header_text(mods, sizes):
    """Board M18: "11 mods · 6.3 GB", what each player downloads, the size only when every mod that is on has a known size."""
    used = [mod for mod in mods if mod[2]]
    if not mods:
        return "No mods"
    count = f"{len(used)} mod{'' if len(used) == 1 else 's'}" + ("" if len(used) == len(mods) else " on")
    known = [sizes.get(mod[0]) for mod in used]
    if used and all(size and size > 0 for size in known):
        return f"{count} · {size_words(sum(known))}"
    return count


def about(mods):
    """What the "?" after the number of mods says."""
    return f"{ORDER} {LONGER}" if sum(bool(mod[2]) for mod in mods) >= MANY else ORDER


def warnings(mods):
    """Plain warnings about a mod list: ((id, title, on), ...) -> [text]."""
    found = []
    used = [mod for mod in mods if mod[2]]
    if mods and not used:
        found.append("Every mod is turned off: the world runs as plain ARK.")
    if len(mods) >= MOD_LIMIT:
        found.append(f"That’s the most a world can have ({MOD_LIMIT}).")
    return found


class WorldModsTab(QWidget):
    saved = Signal()
    waiting = Signal()   # what waits for Save changes was shown again (views/unsaved.py)

    def __init__(self, source, call, toast, lookup=None):
        super().__init__()
        self.source, self.call, self.toast = source, call, toast
        self.world_id = str(source[1].get("worldId") or "")
        self.start, self.revision, self.can_edit = (), None, False
        self.ctx = getattr(getattr(call, "__self__", None), "ctx", None)
        self.sizes = {}
        self.details_seen = None      # the Mods model's details the rows' pictures were last looked for with
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        # How many mods and how big, and what can be done with all of them: Check mods, the rest under More
        self.header = TabHead("Mods", ORDER)
        self.count = self.header.fact
        self.order = self.header.title.mark
        self.header.title.show_mark(False)
        self.status = label("Loading this world’s mods…", "small", wrap=True)   # only what is going on, or wrong
        self.save_list = button("Save as mod list", self.save_as_list, "secondary", "Save")
        # 0.5.6: another world's mods with their settings, in one step (views/copy_mods.py)
        self.copy_mods = button("Copy from a world", self.copy_from_world, "secondary", "Puzzle")
        self.copied = ()              # the mods' settings sections that wait for Save changes
        from .mods_doctor import open_for_world_tab
        # Mods part B hook: Mod Doctor on this world's mods; its fixes become unsaved changes here
        self.doctor = button("Check mods", lambda checked=False: open_for_world_tab(self), "secondary", "Sparkle")
        self.link = button("Steam collection", self.collection_link, "secondary", "Link")
        self.paste = button("Paste lines", self.paste_lines, "secondary", "Copy")
        # The files on this PC and Steam's newest versions: the cards' "Newer on Steam" follows
        self.recheck = button("Check for updates", self.check_files, "secondary", "Refresh")
        self.more = button("More", self.show_more, "secondary", "More")
        self.more.setAccessibleName("More for this world’s mods")
        self.rare = QWidget(self)     # what stands under More: buttons of their own, never on the page
        self.rare.hide()
        self.rare_buttons = ((self.recheck, "Refresh"), (self.copy_mods, "Puzzle"), (self.save_list, "Save"), (self.link, "Link"),
                             (self.paste, "Copy"))
        for control, _glyph in self.rare_buttons:
            control.setParent(self.rare)
        for control in (self.save_list, self.copy_mods, self.recheck, self.doctor, self.link, self.paste,
                        self.more):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.hide()
        self.header.add(self.doctor)
        self.header.add(self.more)
        column.addWidget(self.header)
        column.addWidget(self.status)
        self.retry = button("Try again", self.load, "secondary")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        # quick26: Mod settings on every row. A mod Connect has a form for saves into the world's own
        # GameUserSettings lines (worlds/update iniOverrides); any other opens the sheet that asks for a form.
        self.ini = ""                 # the world's iniOverrides, as last read or saved
        self.game_ini = ""            # and its gameIniOverrides
        self.lines_known = True       # the reply had the lines (somebody else's world may leave them out)
        self.settings = None          # the world's settings ({key: value}) as last read, for Mod Doctor
        self.picker = ModPicker(lookup, details=self.open_details, mod_settings=True, headed=True)
        self.picker.client_mods = getattr(self.ctx, "client_mods", None)   # its details know the pictures
        self.picker.settings_asked.connect(self.mod_settings)
        self.picker.hide()
        self.picker.changed.connect(lambda _mods: self.show_changes())
        column.addWidget(self.picker)
        self.picker.changed.connect(lambda mods: self.doctor.setVisible(bool(mods)))
        self.behind = False           # the world has other mods by now than the ones shown as saved here
        self.collection = None        # the world's Steam collection as last read or saved
        self.keeps_collection = False   # sharever.app stores one: the reply has the key, null or not
        # What Paste lines saved last, with Undo: (the two texts before, the two after), until something else is saved
        self.pasted = None
        self.undo_row = QWidget()
        undo = QHBoxLayout(self.undo_row)
        undo.setContentsMargins(0, 0, 0, 0)
        undo.setSpacing(10)
        self.undo_words = label(PASTED, "small", wrap=True)
        undo.addWidget(self.undo_words, 1)
        self.undo = button("Undo", lambda: self.undo_paste(), "secondary", "Refresh")
        self.undo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        undo.addWidget(self.undo)
        self.undo_row.hide()
        column.addWidget(self.undo_row)
        self.warning = label("", "small", wrap=True)
        self.warning.setObjectName("modWarning")
        self.warning.hide()
        column.addWidget(self.warning)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.changes = label("", "small")
        bar.addWidget(self.changes, 1)
        self.discard = button("Discard", self.discard_changes, "secondary")
        self.save = button("Save changes", self.save_changes, "primary")
        bar.addWidget(self.discard)
        bar.addWidget(self.save)
        self.bar = QWidget()
        self.bar.setLayout(bar)
        self.bar.hide()
        column.addWidget(self.bar)
        column.addStretch(1)   # a tall tab keeps its rows together: the room goes below them (M18)
        for signal in (getattr(getattr(self.ctx, "client_mods", None), "changed", None),
                       getattr(getattr(self.ctx, "host_updates", None), "changed", None)):
            if signal is not None and hasattr(signal, "connect"):
                signal.connect(self.show_facts)
        self.load()

    def say_status(self, words=""):
        """What the page has to say about itself right now; nothing on a usual day."""
        self.status.setText(words)
        set_shown(self.status, bool(words))

    def show_more(self):
        self.menu = menu = PopMenu(self.more, name="worldModsMore")
        for control, glyph in self.rare_buttons:
            if not control.isHidden():
                menu.addAction(icon(glyph, "secondary", 16), control.text(), control.click)
        menu.open(align="right")

    def check_files(self):
        """Read this world's list, its mods' files on this PC and Steam's versions again."""
        self.ctx.client_mods.check_now(self.world_id)
        self.toast("Checking the mods", "A mod with a newer version gets marked on its card.")

    def open_details(self, mod_id, title):
        """A mod's Details: its details sheet over the world's page (views/mod_sheet.py)."""
        from ..mods_api import workshop_id
        from ..workshop_search import WorkshopItem
        from .mod_sheet import open_for
        if workshop_id(mod_id) is None:   # it becomes part of a file name and a web address
            return None
        menu = getattr(self.call, "__self__", None)
        return open_for(self, WorkshopItem(mod_id, title), getattr(menu, "ctx", None))

    def load(self):
        self.retry.hide()
        self.count.hide()
        self.header.title.show_mark(False)
        self.say_status("Loading this world’s mods…")
        if not self.world_id or not self.call("worlds/get", {"worldId": self.world_id}, self.loaded,
                                              "read this world’s mods"):
            self.failed("")

    def failed(self, error):
        self.say_status(f"Connect couldn’t read this world’s mods. {error}".strip())
        self.retry.show()

    def loaded(self, reply, error, _code=None):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        mods = reply.get("mods") if isinstance(reply, dict) else None
        if error or not isinstance(mods, list):
            self.failed(error or "")
            return
        self.start, self.behind = self.mods_in(reply), False
        self.revision = reply.get("revision")
        self.keep_lines(reply)
        # build27: what the world sets, for Mod Doctor (it goes with each check of this world's mods)
        self.settings = dict(reply["settings"]) if isinstance(reply.get("settings"), dict) else None
        self.can_edit = bool(reply.get("canEdit")) and reply.get("role") == "owner"
        self.collection = steam_collection(reply.get("collectionId"))
        self.keeps_collection = "collectionId" in reply
        self.show_link()
        set_shown(self.paste, self.can_edit and self.lines_known and self.stores_lines())
        self.copied = ()
        self.picker.set_mods(self.start)
        self.picker.set_read_only(not self.can_edit)
        self.picker.show()
        self.say_status("" if self.can_edit else READ_ONLY)
        set_shown(self.count, True)
        set_shown(self.save_list, bool(self.start))
        set_shown(self.recheck, bool(self.start) and getattr(self.ctx, "client_mods", None) is not None)
        set_shown(self.copy_mods, self.can_edit and bool(self.other_worlds()))
        missing = [mod[0] for mod in self.start if not mod[1]]
        if missing:
            self.picker.ask_names(missing)
        self.show_changes()
        self.show_facts()

    @staticmethod
    def mods_in(reply):
        """The mods of a worlds/get reply as the picker has them, or None when it has none to read."""
        from ..parity import mod_title   # "Workshop mod <id>" stands for a name not known yet
        mods = reply.get("mods") if isinstance(reply, dict) else None
        if not isinstance(mods, list):
            return None
        return tuple((str(m.get("id")), mod_title(m.get("id"), m.get("label")), bool(m.get("enabled", True)))
                     for m in mods if isinstance(m, dict) and str(m.get("id") or "").isdigit())

    def show_link(self):
        """The Steam collection button: its owner's, for a world with saved mods."""
        set_shown(self.link, self.can_edit and bool(self.start) and self.keeps_collection)

    def collection_link(self):
        from ..workshop_search import provider
        from .collection_link import CollectionLink
        if not self.can_edit:
            return

        def send(number, done):
            if not self.call("worlds/collection", {"worldId": self.world_id, "collectionId": number},
                             lambda _reply, error, _code=None: done(error or ""), "save the collection’s link"):
                done("Connect is busy with this world. Try again in a moment.")

        def saved(number):
            if not shiboken6.isValid(self):
                return
            self.collection = number
            model = getattr(self.ctx, "client_mods", None)
            if isinstance(getattr(model, "collections", None), dict):
                model.collections[self.world_id] = number
            self.toast("Link saved" if number else "Link removed",
                       "" if number else "The mods are opened in Steam one by one again.", "success")

        CollectionLink(self.window(), [mod[:2] for mod in self.start], self.collection, provider(), send, saved).exec()

    # Board M18: sizes, "Newer on Steam", and the two header actions ------------------------------------------
    def facts(self):
        """({id: bytes}, {ids with a newer version on Steam}) from what Connect already knows: Steam's download
        sizes (the Mods model's details), else the size of the files Connect installed (its receipts)."""
        model = getattr(self.ctx, "client_mods", None)
        ids = [mod[0] for mod in self.picker.value()]
        details = getattr(model, "details", {}) or {}
        scan = getattr(getattr(model, "sync", None), "scan", None)
        local = getattr(scan, "local", {}) or {}
        sizes = {}
        for mod_id in ids:
            size = getattr(details.get(mod_id), "size", None) or getattr(local.get(mod_id), "size", None)
            if isinstance(size, int) and size > 0:
                sizes[mod_id] = size
        newer = set()
        updates = getattr(self.ctx, "host_updates", None)
        hosted = getattr(updates, "facts", {}).get(self.world_id) if updates is not None else None
        if hosted is not None:
            newer = {item.id for item in hosted.found}
        else:
            from ..client_mods import UPDATE
            states = (getattr(model, "states", {}) or {}).get(self.world_id) or ()
            newer = {item.id for item in states if getattr(item, "state", None) == UPDATE}
        titles = {mod_id: getattr(details.get(mod_id), "title", "") for mod_id in ids}
        return sizes, newer & set(ids), {key: value for key, value in titles.items() if value}

    def show_facts(self, *_):
        if not shiboken6.isValid(self):
            return
        try:
            sizes, newer, titles = self.facts()
        except Exception:   # noqa: BLE001 - nothing known: the rows show what they have
            log.warning("A world's mod sizes couldn't be read")
            sizes, newer, titles = {}, set(), {}
        if titles:
            from ..workshop_search import remember_titles
            remember_titles(titles)
            self.picker.named(titles)
        self.sizes = sizes
        self.picker.set_facts(sizes, newer)
        details = getattr(getattr(self.ctx, "client_mods", None), "details", None)
        if details is not self.details_seen:   # read again: picture addresses may have come. Not at each step of
            self.details_seen = details        # a download, which would try an unreachable Steam all the time
            self.picker.fill_tiles()
        self.count.setText(header_text(self.picker.value(), sizes))

    # Mod settings (quick26) ----------------------------------------------------------------------------------
    def stores_lines(self):
        """Sharever's server keeps a world's INI lines (server_features: overrides)."""
        features = getattr(getattr(self.ctx, "social", None), "features", None)
        return bool(getattr(features, "overrides", False))

    def keep_lines(self, reply):
        """The world's two INI texts from a worlds/get reply."""
        self.ini, self.game_ini = (reply.get(name) if isinstance(reply.get(name), str) else ""
                                   for name in ("iniOverrides", "gameIniOverrides"))
        self.lines_known = "iniOverrides" in reply or "gameIniOverrides" in reply
        self.show_undo()

    def lines(self):
        from ..mod_lines import ModLines
        return ModLines.of_texts(self.ini, self.game_ini)

    def is_up(self):
        """The world runs, or is on its way up or down."""
        web = getattr(getattr(self.ctx, "view", None), "web", None)
        world = web.by_id().get(self.world_id.lower()) if web is not None else None
        return (world or self.source[1]).get("status") in UP

    def mod_settings(self, mod_id):
        """A row's Mod settings. No form for the mod, or a server that can't keep a world's lines yet: the sheet
        that asks for it. Else the mod's form over the world's own lines, saved at once with worlds/update at
        the world's revision (its mods are not part of that save: unsaved mod changes stay unsaved)."""
        from ..mods_api import ModEntry
        from .mod_form import WRITES, ModFieldsDialog
        from .mods_list_settings import (WORLD_CANT_STORE, Asker, add_request_more, info_for, request_settings,
                                         show_note)
        asker = Asker(self, self.ctx, "world", self.toast)
        title = next((title for number, title, _on in self.picker.value() if number == mod_id), "")
        entry = ModEntry(str(mod_id), title or "")
        info = info_for(mod_id)
        if info is None:
            return request_settings(asker, entry)
        mods = [mod[0] for mod in self.picker.value()]
        if not info.fields:
            return show_note(self, info, mods, lambda there: self.mod_settings(there.workshop_id))
        if not self.can_edit and self.revision is not None:   # somebody else's world: only to look at
            form = ModFieldsDialog(self.window(), info, self.lines(), True, read_only=True, mods=mods,
                                   detail=SETTINGS_OWNER if self.lines_known else SETTINGS_HIDDEN)
            self.ask(form)
            return False
        if not self.stores_lines() or not isinstance(self.revision, int) or isinstance(self.revision, bool):
            return request_settings(asker, entry, WORLD_CANT_STORE)
        if not self.can_edit or self.saving:
            return False
        dialog = ModFieldsDialog(self.window(), info, self.lines(), True, mods=mods,
                                 detail=f"{RUNNING if self.is_up() else FROM_NEXT_START} {WRITES}",
                                 saver=lambda changes, form: self.save_lines(info, changes, form))
        add_request_more(dialog, asker, info)
        if self.ask(dialog) != QDialog.DialogCode.Accepted:
            return False
        if dialog.sent:   # saved while the form was open
            return True
        changes = dialog.changes()
        return self.save_lines(info, changes, dialog) if changes else False

    def save_lines(self, info, changes, form):
        """Save what a mod's ``form`` changed. An open form closes once it is saved; when it isn't, it stays open
        with every change and says why. Once it is closed, this page says it."""
        def refused(words, lines=None):
            if not form.refused(words, lines):
                self.toast("Mod settings weren’t saved", SETTINGS_STALE if lines is not None else words, "error")
            return False

        if self.saving or not self.can_edit or not isinstance(self.revision, int) or isinstance(self.revision, bool):
            return refused("Connect is busy with this world. Try again in a moment.")
        # only what the form changed: every other line (a repeated key, one the form doesn't know) stays
        from ..mod_lines import edited_texts
        return self.save_texts(edited_texts((self.ini, self.game_ini), changes), form, refused,
                               ("Mod settings saved", f"{info.name}. {SETTINGS_APPLY}"))

    def save_texts(self, texts, form, refused, said, then=None, checked=False):
        """Save the world's two INI texts with one worlds/update at its revision: only a text that changed goes, and
        never the mods. ``refused(words, lines)`` says why not; ``said``: the message once saved, then ``then()``.
        ``checked``: these texts were looked at already (a paste), or the world had them (Undo)."""
        from ..ini_safety import save_problem
        from ..parity import INI_OVERRIDE_MAX
        from .mods_parts import world_refusal
        body = {"worldId": self.world_id, "expectedRevision": self.revision}
        for name, old, text, gus in zip(("iniOverrides", "gameIniOverrides"), (self.ini, self.game_ini), texts,
                                        (True, False)):
            if text == old:
                continue
            problem = None if checked else save_problem(old, text, gus)
            if problem is not None:
                return refused(world_refusal(("GameUserSettings.ini" if gus else "Game.ini", *problem)))
            if len(text) > INI_OVERRIDE_MAX:
                return refused(SETTINGS_FULL)
            body[name] = text
        if len(body) == 2:   # another place of Connect wrote just that meanwhile
            form.saved_now()
            return True

        def saved(reply, error, code=None):
            if not shiboken6.isValid(self):
                return
            if error:
                if code == "stale_revision":
                    self.read_lines(lambda read: refused(SETTINGS_AGAIN, self.lines()) if read else
                                    refused(SETTINGS_STALE))
                else:
                    refused(READ_ONLY if code == "forbidden" else error)
                return
            revision = reply.get("revision") if isinstance(reply, dict) else None
            self.revision = revision if isinstance(revision, int) else None
            self.ini, self.game_ini = texts
            form.saved_now()
            self.toast(*said, "success")
            self.show_changes()
            if then is not None:
                then()
            self.show_undo()

        if not self.call("worlds/update", body, saved, "save this world’s mod settings"):
            return refused(NOT_CONNECTED)
        return True

    # Paste lines (0.5.4)
    def paste_lines(self):
        """The world's owner pastes settings lines (paste_window). Its mods, also unsaved changes to them, stay."""
        from .paste_window import PasteWindow
        if not self.can_edit or self.saving or not self.stores_lines():
            return
        dialog = PasteWindow(self.window(), lambda: (self.ini, self.game_ini), [mod[0] for mod in self.picker.value()],
                             self.save_paste, RUNNING if self.is_up() else FROM_NEXT_START)
        self.ask(dialog)

    def save_paste(self, paste, window):
        def refused(words, lines=None):
            if not window.refused(words, lines):
                self.toast("Your lines weren’t saved", SETTINGS_STALE if lines is not None else words, "error")
            return False

        if self.saving or not self.can_edit or not isinstance(self.revision, int) or isinstance(self.revision, bool):
            return refused("Connect is busy with this world. Try again in a moment.")
        if paste.before != (self.ini, self.game_ini):   # saved elsewhere on this page meanwhile
            return refused(SETTINGS_AGAIN, self.lines())

        def keep():
            self.pasted = (paste.before, paste.after)

        return self.save_texts(paste.after, window, refused, ("Lines saved", SETTINGS_APPLY), keep, checked=True)

    def show_undo(self):
        """Undo is there as long as the world's lines are the ones Paste lines saved."""
        if self.pasted is not None and (self.ini, self.game_ini) != self.pasted[1]:
            self.pasted = None
        set_shown(self.undo_row, self.pasted is not None and self.can_edit)
        self.undo.setEnabled(self.pasted is not None and not self.saving)

    def undo_paste(self, again=True):
        """The two texts from before the paste, in one worlds/update. ``again``: once more when only the world's
        revision moved on and its lines are still the pasted ones."""
        if self.pasted is None or self.saving:   # the mods are being saved: the world's revision is about to change
            return
        before = self.pasted[0]
        self.undo.setEnabled(False)

        def refused(words, lines=None):
            if lines is not None and self.pasted is not None and again:
                self.undo_paste(again=False)
                return False
            self.toast("Nothing was undone", NOT_UNDONE if self.pasted is None else words, "error")
            self.show_undo()
            return False

        self.save_texts(before, SimpleNamespace(saved_now=lambda: None), refused,
                        ("Lines undone", "This world has its lines from before again."), checked=True)

    def read_lines(self, then=None):
        """The world's revision and lines again (after a stale save), then ``then(whether a save can go on from
        them)``. Its mods too when they changed: with unsaved changes on screen everything stays at the old
        revision instead, so a save never drops another PC's mod unseen (it is refused, and says so)."""
        then = then or (lambda _read: None)

        def got(reply, error, _code=None):
            if not shiboken6.isValid(self):
                return
            mods = self.mods_in(reply)
            if error or mods is None or self.saving or not isinstance(reply.get("revision"), int) \
                    or isinstance(reply.get("revision"), bool):
                then(False)   # lines without their revision are never kept: a save would send them at the old one
                return
            if self.kept(mods) != self.kept(self.start):
                if not self.changed():
                    self.loaded(reply, None)
                    then(self.can_edit)
                    return
                self.behind = True
                self.say_status(OTHER_MODS)
                self.show_changes()
                then(False)
                return
            self.revision = reply["revision"]
            self.keep_lines(reply)
            self.show_changes()
            then(True)

        if not self.call("worlds/get", {"worldId": self.world_id}, got, "read this world"):
            then(False)

    def focus_add(self):
        """The search field of this tab, ready to type (whoever sends the player here to add a mod)."""
        search = getattr(self.picker, "search", None)
        field = getattr(search, "field", None) or self.picker.field
        field.setFocus(Qt.FocusReason.OtherFocusReason)
        parent = self.parentWidget()
        while parent is not None and not hasattr(parent, "ensureWidgetVisible"):
            parent = parent.parentWidget()
        if parent is not None:
            parent.ensureWidgetVisible(field)
        return True

    def save_as_list(self):
        """Save as mod list: these mods, in this order, as a list of the player's (mods_builder's Save dialog and
        modlists/save, as the Builder does). Nothing is sent before the dialog's Save."""
        from ..mods_api import ModEntry
        from .mods_doctor import api_for
        entries = tuple(ModEntry(mod_id, (title or "")[:120], bool(on)) for mod_id, title, on in self.picker.value())
        if not entries:
            return False
        api = api_for(self.ctx)
        if api is None:
            self.toast("The list wasn’t saved", LISTS_NOT_LIVE, "error")
            return False
        from .mods_builder import SaveDialog
        name = str(self.source[1].get("name") or "World mods")
        dialog = SaveDialog(self.window(), name, len(entries))
        if self.ask(dialog) != QDialog.DialogCode.Accepted:
            return False
        chosen = dialog.name.text().strip()[:80]
        from ..background import read_later
        from ..mods_api import ModsError

        def work():
            try:
                return api.save(name=chosen, mods=entries), None
            except ModsError as error:
                return None, error

        def done(answer):
            saved, error = answer
            if error is not None:
                log.info("Saving a world's mods as a list failed: %s", error.code)
                from .mods_doctor import error_words
                self.toast("The list wasn’t saved", error_words(error), "error")
                return
            self.toast("Saved as a mod list", f"{saved.name} is in My lists.", "success")

        read_later(self, "save world mods as list", work, done)
        return True

    @staticmethod
    def ask(dialog):
        return dialog.exec()

    @staticmethod
    def kept(mods):
        """What sharever.app keeps of ``mods``: which, in what order, on or off (names come and go)."""
        return tuple((mod_id, on) for mod_id, _title, on in mods)

    def changed(self):
        return bool(self.copied) or self.kept(self.picker.value()) != self.kept(self.start)

    saving = False   # a save is on its way: Save stays off until its reply

    def show_changes(self):
        mods = self.picker.value()
        self.count.setText(header_text(mods, self.sizes))
        set_shown(self.save_list, bool(mods) and self.revision is not None)
        set_shown(self.more, any(not control.isHidden() for control, _glyph in self.rare_buttons))
        self.header.title.show_mark(self.can_edit and len(mods) > 1)
        self.order.tip_text = about(mods)
        self.order.setAccessibleDescription(self.order.tip_text)
        found = warnings(mods)
        self.warning.setText(" ".join(found))
        self.warning.setVisible(bool(found))
        dirty = self.changed()
        self.changes.setText("Saving…" if self.saving else "Changes not saved yet" if dirty else "")
        set_shown(self.bar, self.can_edit and (dirty or self.saving))   # nothing to save: nothing to press
        self.save.setEnabled(self.can_edit and dirty and not self.saving)
        self.discard.setEnabled(dirty and not self.saving)
        if self.saving:
            self.undo.setEnabled(False)   # the world's revision is about to change
        self.waiting.emit()

    def stale(self):
        """The last save met a newer version of the world: Save changes has to be pressed again."""
        return self.status.text() == STALE

    def world_updated(self, body, reply):
        """A worlds/update from another page or tab (Settings, Use in a world): the newer revision only together with
        what it changed. Mod settings and Paste lines write whole texts, so older lines at the newer revision would
        take back what was just saved. Unsaved changes to the mods stay."""
        revision = reply.get("revision") if isinstance(reply, dict) else None
        if self.saving or type(self.revision) is not int or type(revision) is not int or not isinstance(body, dict) \
                or str(body.get("worldId") or "").lower() != self.world_id.lower() \
                or body.get("expectedRevision") != self.revision:
            return   # a save of this tab answers in saved_reply; after a gap the next save reads the world again
        mods = self.mods_in(body)
        if mods is not None:
            if self.changed():
                return   # these were made on the mods from before: Save meets the newer version, and says so
            self.start = mods
            self.picker.set_mods(mods)
            self.show_link()
        self.revision = revision
        self.ini, self.game_ini = (body[name] if isinstance(body.get(name), str) else now
                                   for name, now in (("iniOverrides", self.ini), ("gameIniOverrides", self.game_ini)))
        if isinstance(body.get("settings"), dict) and self.settings is not None:   # what Mod Doctor is told
            self.settings = {key: value for key, value in {**self.settings, **body["settings"]}.items()
                             if value is not None}
        self.show_undo()
        self.show_changes()

    def other_worlds(self):
        """[(world id, name)] of the worlds this one's mods can be copied from: the ones on the Worlds page."""
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        web = getattr(views[1], "web", None) if views and len(views) > 1 else None
        found = []
        for world in getattr(web, "worlds", ()) or ():
            world_id = str(world.get("worldId") or "") if isinstance(world, dict) else ""
            if world_id and world_id.lower() != self.world_id.lower():
                found.append((world_id, str(world.get("name") or "A world")[:60]))
        return found

    def copy_from_world(self):
        """Another world's mods and their settings, as unsaved changes here."""
        from .copy_mods import CopyFromWorld
        if not self.can_edit or self.saving:
            return False
        from .copy_mods import add_sections
        dialog = CopyFromWorld(self.window(), self.other_worlds(), self.call, self.picker.value(),
                               add_sections(self.ini, self.copied), self.stores_lines())
        if self.ask(dialog) != QDialog.DialogCode.Accepted or not (dialog.fresh or dialog.sections):
            return False
        self.copied += tuple(dialog.sections)
        self.picker.set_mods(self.picker.value() + dialog.fresh)
        missing = [mod[0] for mod in dialog.fresh if not mod[1]]
        if missing:
            self.picker.ask_names(missing)
        self.show_changes()
        return True

    def discard_changes(self):
        if self.behind:   # the world's own mods changed meanwhile: read them, not the ones last shown
            self.load()
            return
        self.copied = ()
        self.picker.set_mods(self.start)
        self.picker.say("")

    def body(self):
        from ..parity import mod_entry   # always with a label: the site refuses a mod without one
        return [mod_entry(mod_id, title, on) for mod_id, title, on in self.picker.value()]

    def save_changes(self):
        if self.saving or not self.can_edit or not self.changed():
            return
        if not isinstance(self.revision, int) or isinstance(self.revision, bool):
            self.load()
            return
        lines = None
        if self.copied:   # the settings that came along: only what the world still lacks, on its newest lines
            from ..ini_safety import ini_problem
            from ..parity import INI_OVERRIDE_MAX
            from .copy_mods import add_sections, lacking
            missing = lacking(self.ini, self.copied)
            lines = add_sections(self.ini, [item for item in self.copied if item[0] in missing])
            if ini_problem(lines, True) is not None or len(lines) > INI_OVERRIDE_MAX:
                self.copied = ()
                self.toast("Mod settings stay behind", "This world’s extra lines can’t take them. Save changes saves "
                           "the mods.", "error")
                self.show_changes()
                return
        self.saved_from = self.revision
        mods = self.picker.value()
        self.saving = True
        self.show_changes()
        body = {"worldId": self.world_id, "expectedRevision": self.revision, "mods": self.body()}
        if lines is not None:
            body["iniOverrides"] = lines
        if not self.call("worlds/update", body, lambda reply, error, code=None: self.saved_reply(mods, reply, error,
                                                                                                code, lines),
                         "save this world’s mods"):
            self.saving = False
            self.toast("Mods weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()
            self.show_undo()

    def saved_reply(self, mods, reply, error, code=None, lines=None):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        self.saving = False
        self.show_undo()
        if error:
            if code == "stale_revision":   # the model passes sharever.app's code, never the HTTP status
                self.refresh_revision()
                return
            self.toast("Mods weren’t saved", READ_ONLY if code == "forbidden" else error, "error")
            self.show_changes()
            return
        revision = reply.get("revision") if isinstance(reply, dict) else None
        self.revision = revision if isinstance(revision, int) else None
        self.start, self.behind = tuple(mods), False
        if lines is not None:
            self.ini, self.copied = lines, ()
        self.say_status()   # not the note about a newer version any more
        self.show_link()   # a world's first mods: now it can have a collection
        self.show_changes()
        used = sum(1 for mod in mods if mod[2])
        self.toast("Mods saved", f"{used} mod{'' if used == 1 else 's'} on. {APPLIES}", "success")
        self.saved.emit()

    def refresh_revision(self):
        """After a stale save: the world's revision again, and with it the lines that belong to that revision
        (Mod settings always builds on the text of the revision it sends). The mods on screen stay."""
        def got(reply, error, _code=None):
            if not shiboken6.isValid(self):
                return
            revision = reply.get("revision") if isinstance(reply, dict) else None
            mods = self.mods_in(reply)
            if error or not isinstance(revision, int) or isinstance(revision, bool) or mods is None:
                self.toast("Mods weren’t saved", error or "Connect couldn’t read the world. Try again.", "error")
            else:
                self.revision = revision
                self.keep_lines(reply)
                self.start, self.behind = mods, False   # Discard goes back to what the world has now
                self.show_link()
                self.say_status(STALE if self.changed() else "")
            self.show_changes()

        if not self.call("worlds/get", {"worldId": self.world_id}, got, "read this world"):
            self.toast("Mods weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()
