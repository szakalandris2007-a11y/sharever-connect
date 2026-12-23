"""A world's Settings tab (build13 feedback): every setting of the world, in foldable categories, with a search,
checked as you type and kept by one Save changes.

The world's settings live on sharever.app: the tab reads them with ``worlds/get`` and saves only what you
changed with ``worlds/update`` at the world's revision (the site merges the keys it gets and refuses a stale
revision, so two people never undo each other). Passwords are never sent from here. Owners and admins can
save; anyone else sees the values. Changes apply the next time the world starts.
"""

import shiboken6
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..ark_catalog import CATEGORIES, catalog, engram_in_text, text_with_engram
from ..components import Collapsible, button, label
from ..parity import SECRET_KEYS
from ..social_qt import NOT_CONNECTED
from .settings_editor import (ENGRAM_CATEGORY, LEFT_OUT, NEEDS_UPDATE, PREBUILD_ROWS, REMOVED, SEARCH_DELAY_MS,
                              SEARCH_LIMIT, EngramRow, SettingEditRow, engram_matches, search_settings,
                              start_value)

READ_ONLY = "Only the world’s owner can change its settings."   # owner-only on sharever.app since 20 Dec
STALE = ("Someone else changed this world meanwhile. Connect loaded its newest version and kept your changes: "
         "press Save changes again.")
APPLIES = "They apply the next time the world starts."
GAME_INI = "gameIniOverrides"   # where a world's raw Game.ini lines live on sharever.app
INI_LIMIT = 200000              # characters it holds (parity.INI_OVERRIDE_MAX)
NO_LINES_YET = "Sharever’s server can’t store these lines for this world yet."
_CATALOG = None
# Emptying a saved setting sends null for it (worlds/update takes the key away). Until sharever.app's database
# takes nulls it answers 400 {field "config", reason "database_check"}: then none is sent for the rest of the run.
NULLS = {"refused": False}


def shared_catalog():
    """The catalog, read once (it parses three JSON files)."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = catalog()
    return _CATALOG


class WorldSettingsTab(QWidget):
    """``source`` is ("web", summary). ``call(path, body, then, action)`` reaches sharever.app;
    ``toast(title, body, tone)`` says how it went."""

    saved = Signal()

    def __init__(self, source, call, toast, running=False):
        super().__init__()
        self.source, self.call, self.toast, self.running = source, call, toast, running
        self.world_id = str(source[1].get("worldId") or "")
        self.base, self.edits, self.rows = {}, {}, {}
        self.kept = set()   # settings whose reset the site refused: their rows say why the value stayed
        # Engram points per level are raw Game.ini lines, not a setting: the world's own text, what it holds
        # now, and the change waiting for Save (None: no change).
        self.game_ini, self.lines_storable = "", False
        self.engram_start, self.engram_edit, self.engram_row = [], None, None
        self.revision = None
        self.can_edit = False
        self.saving = False   # a save is on its way: Save stays off until its reply
        self.map_id = source[1].get("mapId")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # The tab itself, and Review import as its sub-page (plan M1): one shows at a time, with a fade.
        self.main = QWidget()
        outer.addWidget(self.main)
        self.sub = QWidget()
        self.sub_box = QVBoxLayout(self.sub)
        self.sub_box.setContentsMargins(0, 0, 0, 0)
        self.sub_box.setSpacing(14)
        self.sub.hide()
        outer.addWidget(self.sub)
        self.reviewing = None
        column = QVBoxLayout(self.main)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.status = label("Loading this world’s settings…", "small", wrap=True)
        column.addWidget(self.status)
        self.import_row = QWidget()
        imports = QHBoxLayout(self.import_row)
        imports.setContentsMargins(0, 0, 0, 0)
        imports.setSpacing(8)
        imports.addWidget(label("Settings from another server", "row-title"), 1)
        self.import_button = button("Import settings…", self.import_file, "secondary", "Upload")
        self.paste_button = button("Paste", self.paste_settings, "secondary", "Copy")
        imports.addWidget(self.import_button)
        imports.addWidget(self.paste_button)
        self.import_row.hide()
        column.addWidget(self.import_row)
        self.retry = button("Try again", self.load, "secondary")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search all settings")
        self.search.setAccessibleName("Search all settings")
        self.search.setClearButtonEnabled(True)
        self.search.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEARCH_DELAY_MS)
        self.timer.timeout.connect(self.show_search)
        self.search.textChanged.connect(lambda _text: self.timer.start())
        column.addWidget(self.search)
        self.found_note = label("", "small")
        self.found_note.hide()
        column.addWidget(self.found_note)
        self.found = QWidget()
        self.found_layout = QVBoxLayout(self.found)
        self.found_layout.setContentsMargins(0, 0, 0, 0)
        self.found_layout.setSpacing(0)
        self.found.hide()
        column.addWidget(self.found)
        self.folds_holder = QWidget()
        self.folds_layout = QVBoxLayout(self.folds_holder)
        self.folds_layout.setContentsMargins(0, 0, 0, 0)
        self.folds_layout.setSpacing(12)
        column.addWidget(self.folds_holder)
        self.folds = {}       # category -> (Collapsible, its body layout, built?)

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
        self.load()

    # Reading -----------------------------------------------------------------------------------
    def load(self):
        self.retry.hide()
        self.status.setText("Loading this world’s settings…")
        if not self.world_id or not self.call("worlds/get", {"worldId": self.world_id}, self.loaded,
                                              "read this world’s settings"):
            self.failed("")

    def failed(self, error):
        self.status.setText(f"Connect couldn’t read this world’s settings. {error}".strip())
        self.retry.show()

    def loaded(self, reply, error, _code=None):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        if error or not isinstance(reply, dict) or not isinstance(reply.get("settings"), dict):
            self.failed(error or "")
            return
        self.base = dict(reply["settings"])
        self.revision = reply.get("revision")
        self.can_edit = bool(reply.get("canEdit")) and reply.get("role") == "owner"
        self.map_id = reply.get("mapId") or self.map_id
        self.edits = {}
        # The field is only in the reply once sharever.app stores INI lines (server_features); until then the
        # engram editor shows and says so, and nothing is sent.
        self.lines_storable = GAME_INI in reply
        self.game_ini = reply.get(GAME_INI) or ""
        self.engram_start, self.engram_edit = engram_in_text(self.game_ini), None
        self.build()

    def settings(self):
        return [item for item in shared_catalog().form(self.map_id) if item.key not in LEFT_OUT
                and item.key not in SECRET_KEYS]

    def build(self):
        for row in self.rows.values():
            row.hide()
            row.deleteLater()
        self.rows = {}
        if self.engram_row is not None:
            self.engram_row.hide()
            self.engram_row.deleteLater()
            self.engram_row = None
        while self.folds_layout.count():
            widget = self.folds_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.folds = {}
        settings = self.settings()
        for name in CATEGORIES:
            count = sum(1 for item in settings if item.category == name) + (name == ENGRAM_CATEGORY)
            if not count:
                continue
            body = QWidget()
            body_layout = QVBoxLayout(body)
            body_layout.setSpacing(0)
            fold = Collapsible(f"{name} · {count}".replace("&", "&&"), body)   # "&" would be a shortcut mark
            fold.header.setAccessibleName(f"{name} · {count}")
            fold.toggled.connect(lambda opened, n=name: opened and self.fill_category(n))
            self.folds_layout.addWidget(fold)
            self.folds[name] = [fold, body_layout, False]
        self.status.setText(APPLIES if self.can_edit else READ_ONLY)
        self.import_row.setVisible(self.can_edit)
        self.search.show()
        self.bar.setVisible(self.can_edit)
        self.show_changes()
        self.prebuild()

    def prebuild(self):
        """Build the rows a few at a time while nothing moves, so a category folds open without first building
        its rows (72 for Stats) in the fold's first frame. Rows wait hidden until their fold takes them."""
        from ..frame_clock import when_idle
        generation = self._generation = getattr(self, "_generation", 0) + 1

        def step():
            if generation != self._generation or not shiboken6.isValid(self):
                return
            missing = [item for item in self.settings() if item.key not in self.rows][:PREBUILD_ROWS]
            if not missing:
                return
            for item in missing:
                self.row(item)
            QTimer.singleShot(0, lambda: when_idle(("world settings prebuild", id(self)), step))

        QTimer.singleShot(0, lambda: when_idle(("world settings prebuild", id(self)), step))

    def row(self, setting):
        row = self.rows.get(setting.key)
        if row is None:
            row = SettingEditRow(setting, start_value(setting, self.base), self.edits.get(setting.key), self,
                                 unset=setting.key not in self.base,
                                 removal="refused" if NULLS["refused"] else "send")
            if setting.key in self.kept:
                row.show_hint(NEEDS_UPDATE)
            row.hide()
            row.edited.connect(self.take)
            taken = row.take   # a refused value shows its reason under the row and holds Save back

            def take(value, taken=taken):
                taken(value)
                self.show_changes()

            row.take = take
            row.setEnabled(self.can_edit)
            self.rows[setting.key] = row
        return row

    def engram_editor(self):
        """Engram points per level: its own row, built once; off when the world can't keep its lines."""
        if self.engram_row is None:
            row = self.engram_row = EngramRow(self.engram_start, self.engram_edit, self)
            row.hide()
            row.edited.connect(self.take_engram)
            changed = row.changed_now   # an unfinished table shows what is missing and holds Save back

            def changed_now(changed=changed):
                changed()
                self.show_changes()

            row.changed_now = changed_now
            row.setEnabled(self.can_edit and self.lines_storable)
            if self.can_edit and not self.lines_storable:
                row.summary.setText(NO_LINES_YET)
        return self.engram_row

    def take_engram(self, points):
        self.engram_edit = None if list(points) == self.engram_start else list(points)
        self.show_changes()

    def fill_category(self, name):
        fold = self.folds.get(name)
        if fold is None or fold[2]:
            return
        fold[2] = True
        body, margins = fold[1].parentWidget(), fold[1].contentsMargins()
        inner = body.contentsMargins()   # the fold's own padding round its body
        width = ((body.width() if body.width() > 100 else self.folds_holder.width()) - inner.left() - inner.right()
                 - margins.left() - margins.right())
        for setting in self.settings():
            if setting.category == name:
                row = self.row(setting)
                row.fit_width(width)   # its heights for this width before the fold measures it
                fold[1].addWidget(row)
                row.setVisible(True)
        if name == ENGRAM_CATEGORY:
            row = self.engram_editor()
            fold[1].addWidget(row)
            row.setVisible(True)

    def show_search(self):
        needle = self.search.text().strip().casefold()
        searching = bool(needle)
        # The rows of the search before leave first, also those whose category was never opened: they stayed on top
        # of the new matches (23 Dec). Then rows go back to their own categories (those built).
        while self.found_layout.count():
            row = self.found_layout.takeAt(0).widget()
            if row is not None:
                row.hide()
        for name, fold in self.folds.items():
            if fold[2]:
                for setting in self.settings():
                    if setting.category == name and setting.key in self.rows:
                        fold[1].addWidget(self.rows[setting.key])
                        self.rows[setting.key].show()
                if name == ENGRAM_CATEGORY and self.engram_row is not None:
                    fold[1].addWidget(self.engram_row)
                    self.engram_row.show()
        self.folds_holder.setVisible(not searching)
        self.found.setVisible(searching)
        self.found_note.setVisible(searching)
        if not searching:
            return
        matches = search_settings(self.settings(), needle)
        engram = engram_matches(needle)
        count = len(matches) + engram
        self.found_note.setText("Nothing matches that." if not count else
                                f"{count} match{'' if count == 1 else 'es'}" +
                                (f", the first {SEARCH_LIMIT} shown" if len(matches) > SEARCH_LIMIT else ""))
        for setting in matches[:SEARCH_LIMIT]:
            row = self.row(setting)
            self.found_layout.addWidget(row)
            row.show()
        if engram:
            row = self.engram_editor()
            self.found_layout.addWidget(row)
            row.show()

    # Import (plan M1) --------------------------------------------------------------------------
    def import_file(self):
        from .profiles_view import choose_file
        path = choose_file(self.window())
        if path:
            self.import_path(path)

    def import_path(self, path):
        from ..ark_profiles import ImportProblem
        from .profiles_view import read_file
        try:
            imported = read_file(path)
        except (ImportProblem, OSError) as error:
            self.toast("Couldn’t import that", str(error) if isinstance(error, ImportProblem)
                       else "Connect couldn’t read that file.", "error")
            return
        self.review(imported)

    def paste_settings(self):
        from ..ark_profiles import ImportProblem, read
        from ..components import Dialog
        from .profiles_view import PasteDialog
        dialog = PasteDialog(self.window())
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        try:
            imported = read("", dialog.text.toPlainText())
        except ImportProblem as error:
            self.toast("Couldn’t import that", str(error), "error")
            return
        self.review(imported)

    def current_profile(self):
        from ..ark_profiles import Profile
        values = dict(self.base)
        values.update(self.edits)
        values = {key: value for key, value in values.items() if value is not REMOVED}
        return Profile(settings=tuple((key, ("True" if value else "False") if isinstance(value, bool) else str(value))
                                      for key, value in values.items() if key not in SECRET_KEYS))

    def review(self, imported):
        """Review import as this tab's sub-page: Back returns, Use turns the kept settings into changes to save
        (nothing goes to the server until Save changes)."""
        from ..components import slide_in
        from .profiles_view import REVIEW_TITLE, ReviewPanel
        if not self.can_edit:
            return
        self.leave_review(animate=False)
        back = button("Settings", self.leave_review, "link", "Back")
        back.setAccessibleName("Back to Settings")
        self.sub_box.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        self.sub_box.addWidget(label(REVIEW_TITLE, "panel-title"))
        panel = ReviewPanel(imported, self.current_profile(), only=("general:",),
                            note="This tab takes settings only. Mods go on the Mods tab; mod settings and "
                                 "resource rates come with a new world.")
        self.sub_box.addWidget(panel)
        bar = QHBoxLayout()
        bar.addStretch(1)
        cancel = button("Back", self.leave_review, "secondary")
        use = button(panel.use_text(), lambda: self.leave_review(use=True), "primary")
        for control in (cancel, use):
            control.setProperty("scale", "large")
            bar.addWidget(control)

        def relabel():
            use.setText(panel.use_text())
            use.setEnabled(bool(panel.keep()))
        panel.changed.connect(relabel)
        relabel()
        holder = QWidget()
        holder.setLayout(bar)
        self.sub_box.addWidget(holder)
        self.sub_box.addStretch(1)   # the page sits at the top; spare height stays below it
        self.reviewing = panel
        self.main.hide()
        self.sub.show()
        slide_in(self, 0)

    def leave_review(self, use=False, animate=True):
        from ..components import slide_in
        panel, self.reviewing = self.reviewing, None
        if panel is None:
            return
        if use:
            self.take_import(panel)
        while self.sub_box.count():
            widget = self.sub_box.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.sub.hide()
        self.main.show()
        if animate:
            slide_in(self, 0)

    def take_import(self, panel):
        from ..ark_catalog import typed_value
        from ..ark_profiles import apply
        chosen = apply(self.current_profile(), panel.imported, panel.keep())
        known = {item.key: item for item in self.settings()}
        taken = 0
        for key, text in dict(chosen.settings).items():
            setting = known.get(key)
            if setting is None:
                continue
            try:
                value = typed_value(setting, text)
            except ValueError:
                continue
            if start_value(setting, self.base) == value:
                self.edits.pop(key, None)
            elif self.edits.get(key) != value:
                self.edits[key] = value
                taken += 1
        self.build()
        if taken:
            self.toast("Settings imported", f"{taken} change{'' if taken == 1 else 's'} to save. {APPLIES}",
                       "success")

    def back_one(self):
        """The mouse's back button on this tab: out of Review import first."""
        if self.reviewing is not None:
            self.leave_review()
            return True
        return False

    # Changing ----------------------------------------------------------------------------------
    def take(self, key, value):
        if value is None:
            self.edits.pop(key, None)
        else:
            self.edits[key] = value
        self.show_changes()

    def problems(self):
        rows = [*self.rows.values(), *([self.engram_row] if self.engram_row is not None else [])]
        return [row for row in rows if row.problem.isVisibleTo(row)]

    def show_changes(self):
        count = len(self.edits) + (self.engram_edit is not None)
        wrong = self.problems()
        if wrong:
            self.changes.setText("Fix the marked setting before saving." if len(wrong) == 1
                                 else f"Fix the {len(wrong)} marked settings before saving.")
        else:
            self.changes.setText("" if not count else f"{count} change{'' if count == 1 else 's'} not saved yet")
        if self.saving:
            self.changes.setText("Saving…")
        self.save.setEnabled(self.can_edit and bool(count) and not wrong and not self.saving)
        self.discard.setEnabled((bool(count) or bool(wrong)) and not self.saving)

    def discard_changes(self):
        for row in self.rows.values():
            row.problem.hide()
        self.edits = {}
        self.kept = set()
        self.engram_edit = None
        self.build()

    def save_changes(self):
        lines = self.engram_edit if self.lines_storable else None
        if self.saving or not self.can_edit or not (self.edits or lines is not None) or self.problems():
            return
        if not isinstance(self.revision, int) or isinstance(self.revision, bool):
            self.status.setText("Connect couldn’t tell this world’s version. Try again.")
            self.load()
            return
        sent = dict(self.edits)
        # An emptied field goes as null: sharever.app takes the stored key away.
        changes = {key: None if value is REMOVED else value for key, value in sent.items()
                   if key not in SECRET_KEYS}
        body = {"worldId": self.world_id, "expectedRevision": self.revision}
        if changes or lines is None:
            body["settings"] = changes
        text = None
        if lines is not None:
            # The world's Game.ini lines with the engram lines replaced, in level order: never a setting.
            text = text_with_engram(self.game_ini, lines)
            if len(text) > INI_LIMIT:
                self.toast("Settings weren’t saved", "This world’s Game.ini lines would be too long.", "error")
                return
            body[GAME_INI] = text
        self.saving = True
        self.show_changes()
        if not self.call("worlds/update", body, lambda reply, error, code=None: self.saved_reply(
                changes, reply, error, code, sent, (lines, text)), "save this world’s settings"):
            self.saving = False
            self.toast("Settings weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()

    def saved_reply(self, changes, reply, error, code=None, sent=None, lines=(None, None)):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        self.saving = False
        if error:
            if code == "stale_revision":   # the model passes sharever.app's code, never the HTTP status
                self.refresh_revision()
                return
            if code == "database_check" and any(value is None for value in changes.values()):
                # The site can't take a setting away yet: those values stay, their rows say so, and no null
                # is sent again this run. Nothing was saved: the other changes wait for Save changes.
                NULLS["refused"] = True
                self.kept = {key for key, value in changes.items() if value is None}
                for key in self.kept:
                    if self.edits.get(key) is REMOVED:
                        self.edits.pop(key)
                self.build()
                self.toast("Settings weren’t saved", NEEDS_UPDATE, "error")
                return
            self.toast("Settings weren’t saved", READ_ONLY if code == "forbidden" else error, "error")
            self.show_changes()
            return
        revision = reply.get("revision") if isinstance(reply, dict) else None
        self.revision = revision if isinstance(revision, int) else None
        self.base.update({key: value for key, value in changes.items() if value is not None})
        for key, value in changes.items():
            if value is None:
                self.base.pop(key, None)
        self.kept = set()
        # Only what was sent is done: a setting changed again while it saved stays a change to save.
        for key, value in (sent if sent is not None else dict(self.edits)).items():
            if self.edits.get(key) == value:
                self.edits.pop(key)
        if lines[0] is not None:
            self.game_ini, self.engram_start = lines[1], list(lines[0])
            if self.engram_edit == lines[0]:
                self.engram_edit = None
        self.build()
        count = len(changes) + (lines[0] is not None)
        self.toast("Settings saved", f"{count} setting{'' if count == 1 else 's'} changed. {APPLIES}", "success")
        self.saved.emit()

    def refresh_revision(self):
        def got(reply, error, _code=None):
            if not shiboken6.isValid(self):
                return
            revision = reply.get("revision") if isinstance(reply, dict) else None
            if error or not isinstance(revision, int):
                self.toast("Settings weren’t saved", error or "Connect couldn’t read the world. Try again.",
                           "error")
            else:
                self.revision = revision
                self.status.setText(STALE)
            self.show_changes()

        if not self.call("worlds/get", {"worldId": self.world_id}, got, "read this world"):
            self.toast("Settings weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()
