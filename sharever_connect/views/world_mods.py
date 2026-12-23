"""A world's Mods tab (build13 feedback): add Steam Workshop mods by ID or link, put them in load order, turn
them off or remove them, up to 200, and keep the list with Save changes.

The list lives on sharever.app: read with ``worlds/get`` and saved whole with ``worlds/update`` at the world's
revision (the site replaces the mod list it gets and refuses a stale revision). Owners and admins can save;
anyone else sees the list. The list applies the next time the world starts, when the host PC downloads any
new mod.
"""

import logging

import shiboken6
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from ..components import button, label, set_shown
from ..social_qt import NOT_CONNECTED
from .mod_picker import MOD_LIMIT, ModPicker, size_words

log = logging.getLogger("sharever.world_mods")

READ_ONLY = "Only the world’s owner can change its mods."   # owner-only on sharever.app since 20 Dec
STALE = ("Someone else changed this world meanwhile. Connect loaded its newest version and kept your list: "
         "press Save changes again.")
APPLIES = "Changes apply the next time the world starts. The host PC downloads new mods then."
MANY = 30   # from here, a warning that starting and joining take longer
ORDER = "Top loads first."
LISTS_NOT_LIVE = "Mod lists aren’t on sharever.app yet. They turn on by themselves when it has them."
SETTINGS_APPLY = "They apply the next time the world starts."
SETTINGS_STALE = "Someone else changed this world meanwhile. Open Mod settings again."


def header_text(mods, sizes):
    """Board M18: "11 mods · 6.3 GB for each player", the size only when every mod that is on has a known size."""
    used = [mod for mod in mods if mod[2]]
    if not mods:
        return "No mods"
    count = f"{len(used)} mod{'' if len(used) == 1 else 's'}" + ("" if len(used) == len(mods) else " on")
    known = [sizes.get(mod[0]) for mod in used]
    if used and all(size and size > 0 for size in known):
        return f"{count} · {size_words(sum(known))} for each player"
    return count


def warnings(mods):
    """Plain warnings about a mod list: ((id, title, on), ...) -> [text]."""
    found = []
    used = [mod for mod in mods if mod[2]]
    if len(used) >= MANY:
        found.append(f"{len(used)} mods on: the world takes longer to start, and friends download them all the "
                     "first time they join.")
    if mods and not used:
        found.append("Every mod is turned off: the world runs as plain ARK.")
    if len(mods) >= MOD_LIMIT:
        found.append(f"That’s the most a world can have ({MOD_LIMIT}).")
    return found


class WorldModsTab(QWidget):
    saved = Signal()

    def __init__(self, source, call, toast, lookup=None):
        super().__init__()
        self.source, self.call, self.toast = source, call, toast
        self.world_id = str(source[1].get("worldId") or "")
        self.start, self.revision, self.can_edit = (), None, False
        self.ctx = getattr(getattr(call, "__self__", None), "ctx", None)
        self.sizes = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        # Board M18's header: how many mods and what each player downloads, Save as mod list and Add mods
        self.header = QWidget()
        head = QHBoxLayout(self.header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.count = label("", "panel-title", wrap=True)
        self.status = label("Loading this world’s mods…", "small", wrap=True)
        words.addWidget(self.count)
        words.addWidget(self.status)
        head.addLayout(words, 1)
        self.save_list = button("Save as mod list", self.save_as_list, "secondary", "Save")
        self.add_mods = button("Add mods", self.focus_add, "primary", "Plus")
        for control in (self.save_list, self.add_mods):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.hide()
            head.addWidget(control, 0, Qt.AlignmentFlag.AlignTop)
        column.addWidget(self.header)
        self.retry = button("Try again", self.load, "secondary")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        # quick26: Mod settings on every row. A mod Connect has a form for saves into the world's own
        # GameUserSettings lines (worlds/update iniOverrides); any other opens the sheet that asks for a form.
        self.ini = ""                 # the world's iniOverrides, as last read or saved
        self.picker = ModPicker(lookup, details=self.open_details, mod_settings=True)
        self.picker.settings_asked.connect(self.mod_settings)
        self.picker.hide()
        self.picker.changed.connect(lambda _mods: self.show_changes())
        column.addWidget(self.picker)
        # Mods part B hook: Mod Doctor on this world's mods; its fixes become unsaved changes here
        from .mods_doctor import open_for_world_tab
        self.doctor = button("Check mods", lambda checked=False: open_for_world_tab(self), "secondary", "Sparkle")
        self.doctor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.doctor.hide()
        self.picker.changed.connect(lambda mods: self.doctor.setVisible(bool(mods)))
        column.addWidget(self.doctor, 0, Qt.AlignmentFlag.AlignLeft)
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
        self.status.setText("Loading this world’s mods…")
        if not self.world_id or not self.call("worlds/get", {"worldId": self.world_id}, self.loaded,
                                              "read this world’s mods"):
            self.failed("")

    def failed(self, error):
        self.status.setText(f"Connect couldn’t read this world’s mods. {error}".strip())
        self.retry.show()

    def loaded(self, reply, error, _code=None):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        mods = reply.get("mods") if isinstance(reply, dict) else None
        if error or not isinstance(mods, list):
            self.failed(error or "")
            return
        from ..parity import mod_title   # "Workshop mod <id>" stands for a name not known yet
        self.start = tuple((str(m.get("id")), mod_title(m.get("id"), m.get("label")), bool(m.get("enabled", True)))
                           for m in mods if isinstance(m, dict) and str(m.get("id") or "").isdigit())
        self.revision = reply.get("revision")
        self.ini = reply.get("iniOverrides") if isinstance(reply.get("iniOverrides"), str) else ""
        self.can_edit = bool(reply.get("canEdit")) and reply.get("role") == "owner"
        self.picker.set_mods(self.start)
        self.picker.setEnabled(self.can_edit)
        self.picker.show()
        self.status.setText(f"{ORDER} {APPLIES}" if self.can_edit else READ_ONLY)
        self.bar.setVisible(self.can_edit)
        set_shown(self.count, True)
        set_shown(self.save_list, bool(self.start))
        set_shown(self.add_mods, self.can_edit)
        missing = [mod[0] for mod in self.start if not mod[1]]
        if missing:
            self.picker.ask_names(missing)
        self.show_changes()
        self.show_facts()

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
        self.count.setText(header_text(self.picker.value(), sizes))

    # Mod settings (quick26) ----------------------------------------------------------------------------------
    def stores_lines(self):
        """Sharever's server keeps a world's INI lines (server_features: overrides)."""
        features = getattr(getattr(self.ctx, "social", None), "features", None)
        return bool(getattr(features, "overrides", False))

    def mod_settings(self, mod_id):
        """A row's Mod settings. No form for the mod, or a server that can't keep a world's lines yet: the sheet
        that asks for it. Else the mod's form over the world's own lines, saved at once with worlds/update at
        the world's revision (its mods are not part of that save: unsaved mod changes stay unsaved)."""
        from ..ark_profiles import changed_values, section_values, with_section
        from ..mods_api import ModEntry
        from .mods_list_settings import (WORLD_CANT_STORE, Asker, add_request_more, info_for, request_settings)
        asker = Asker(self, self.ctx, "world", self.toast)
        title = next((title for number, title, _on in self.picker.value() if number == mod_id), "")
        entry = ModEntry(str(mod_id), title or "")
        info = info_for(mod_id)
        if info is None:
            return request_settings(asker, entry)
        if not self.stores_lines() or not isinstance(self.revision, int) or isinstance(self.revision, bool):
            return request_settings(asker, entry, WORLD_CANT_STORE)
        if not self.can_edit or self.saving:
            return False
        from .profiles_view import ModFieldsDialog
        values = section_values(self.ini, info.section)
        dialog = ModFieldsDialog(self.window(), info, values, True)
        add_request_more(dialog, asker, info)
        if self.ask(dialog) != QDialog.DialogCode.Accepted:
            return False
        new = dialog.result_values()
        if new == values:
            return False
        # only what the form changed: every other line (a repeated key, one the form doesn't know) stays
        text = with_section(self.ini, info.section, changed_values(values, new))
        from ..ini_safety import ini_problem
        from ..parity import INI_OVERRIDE_MAX
        if ini_problem(text, True) is not None or len(text) > INI_OVERRIDE_MAX:
            self.toast("Mod settings weren’t saved", "This world’s extra lines can’t take them as they are.", "error")
            return False
        body = {"worldId": self.world_id, "expectedRevision": self.revision, "iniOverrides": text}

        def saved(reply, error, code=None):
            if not shiboken6.isValid(self):
                return
            if error:
                if code == "stale_revision":
                    self.toast("Mod settings weren’t saved", SETTINGS_STALE, "error")
                    self.read_lines()
                else:
                    self.toast("Mod settings weren’t saved", READ_ONLY if code == "forbidden" else error, "error")
                return
            revision = reply.get("revision") if isinstance(reply, dict) else None
            self.revision = revision if isinstance(revision, int) else None
            self.ini = text
            self.toast("Mod settings saved", f"{info.name}. {SETTINGS_APPLY}", "success")
            self.show_changes()

        if not self.call("worlds/update", body, saved, "save this world’s mod settings"):
            self.toast("Mod settings weren’t saved", NOT_CONNECTED, "error")
            return False
        return True

    def read_lines(self):
        """The world's revision and lines again (after a stale save); the mods on screen stay as they are."""
        def got(reply, error, _code=None):
            if not shiboken6.isValid(self) or error or not isinstance(reply, dict):
                return
            if not isinstance(reply.get("revision"), int) or isinstance(reply.get("revision"), bool):
                return   # lines without their revision are never kept: a save would send them at the old one
            self.revision = reply["revision"]
            self.ini = reply.get("iniOverrides") if isinstance(reply.get("iniOverrides"), str) else ""
            self.show_changes()

        self.call("worlds/get", {"worldId": self.world_id}, got, "read this world")

    def focus_add(self):
        """Add mods: the Workshop search (or the paste field) of this tab, ready to type."""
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

    def changed(self):
        now = tuple((mod_id, on) for mod_id, _title, on in self.picker.value())
        return now != tuple((mod_id, on) for mod_id, _title, on in self.start)

    saving = False   # a save is on its way: Save stays off until its reply

    def show_changes(self):
        mods = self.picker.value()
        self.count.setText(header_text(mods, self.sizes))
        set_shown(self.save_list, bool(mods) and self.revision is not None)
        found = warnings(mods)
        self.warning.setText(" ".join(found))
        self.warning.setVisible(bool(found))
        dirty = self.changed()
        self.changes.setText("Saving…" if self.saving else "Changes not saved yet" if dirty else "")
        self.save.setEnabled(self.can_edit and dirty and not self.saving)
        self.discard.setEnabled(dirty and not self.saving)

    def discard_changes(self):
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
        mods = self.picker.value()
        self.saving = True
        self.show_changes()
        body = {"worldId": self.world_id, "expectedRevision": self.revision, "mods": self.body()}
        if not self.call("worlds/update", body, lambda reply, error, code=None: self.saved_reply(mods, reply, error,
                                                                                                code),
                         "save this world’s mods"):
            self.saving = False
            self.toast("Mods weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()

    def saved_reply(self, mods, reply, error, code=None):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        self.saving = False
        if error:
            if code == "stale_revision":   # the model passes sharever.app's code, never the HTTP status
                self.refresh_revision()
                return
            self.toast("Mods weren’t saved", READ_ONLY if code == "forbidden" else error, "error")
            self.show_changes()
            return
        revision = reply.get("revision") if isinstance(reply, dict) else None
        self.revision = revision if isinstance(revision, int) else None
        self.start = tuple(mods)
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
            if error or not isinstance(revision, int) or isinstance(revision, bool):
                self.toast("Mods weren’t saved", error or "Connect couldn’t read the world. Try again.", "error")
            else:
                self.revision = revision
                self.ini = reply.get("iniOverrides") if isinstance(reply.get("iniOverrides"), str) else ""
                self.status.setText(STALE)
            self.show_changes()

        if not self.call("worlds/get", {"worldId": self.world_id}, got, "read this world"):
            self.toast("Mods weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()
