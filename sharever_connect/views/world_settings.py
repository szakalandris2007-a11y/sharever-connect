"""A world's Settings tab: the settings board (Simple, All, Changed and one search) on a world's own values,
checked as you type and kept by one Save changes.

The world's settings live on sharever.app: the tab reads them with ``worlds/get`` and saves only what you
changed with ``worlds/update`` at the world's revision (the site merges the keys it gets and refuses a stale
revision, so two people never undo each other). Passwords are never sent from here. Owners and admins can
save; anyone else sees the values. Changes apply the next time the world starts.
"""

import shiboken6
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import battleye, level_lines, matching
from ..ark_catalog import catalog, engram_in_text, text_with_engram
from ..components import button, label, set_shown
from ..parity import SECRET_KEYS
from ..social_qt import NOT_CONNECTED
from .parts import TabHead
from .server_password import KNOWN, TITLE as PASSWORD
from .settings_board import PICTURE, SIDE, SettingsBoard
from .settings_editor import NEEDS_UPDATE, REMOVED, start_value

READ_ONLY = "Only the world’s owner can change its settings."   # owner-only on sharever.app since 20 Dec
STALE = ("Someone else changed this world meanwhile. Your changes are kept: press Save changes again.")
GAME_INI = "gameIniOverrides"   # where a world's raw Game.ini lines live on sharever.app
INI_LIMIT = 200000              # characters it holds (parity.INI_OVERRIDE_MAX)
NO_LINES_YET = "Sharever’s server can’t store these lines for this world yet."
FOLD_OPENS_MS = 320   # a category has folded open by now: where Mod Doctor's Open setting scrolls to its row
_CATALOG = None
# Emptying a saved setting sends null for it (worlds/update takes the key away). Until sharever.app's database
# takes nulls it answers 400 {field "config", reason "database_check"}: then none is sent for the rest of the run.
NULLS = {"refused": False}


SERVER = "Server"   # the group of simple_settings whose card has the server password
COUNTS = "A change counts from the world’s next start."


def applies(count):
    """After "1 setting changed." or "3 changes to save."."""
    return f"{'It applies' if count == 1 else 'They apply'} the next time the world starts."


def shared_catalog():
    """The catalog, read once (it parses three JSON files)."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = catalog()
    return _CATALOG


class WorldSettingsTab(SettingsBoard):
    """``source`` is ("web", summary). ``call(path, body, then, action)`` reaches sharever.app;
    ``toast(title, body, tone)`` says how it went. ``password(**look)`` makes the server password's row
    (server_password.PasswordRow), or None when this PC can't host the world. ``respawn()`` makes the place of its
    respawn rows (wild_respawn.RespawnPlace)."""

    saved = Signal()
    waiting = Signal()   # what waits for Save changes was shown again (views/unsaved.py)

    def __init__(self, source, call, toast, running=False, password=lambda **_look: None,
                 respawn=None):
        super().__init__()
        self.password, self.password_row, self.password_found = password, None, None
        self.respawn, self.respawn_place = respawn, None
        self.source, self.call, self.toast, self.running = source, call, toast, running
        self.world_id = str(source[1].get("worldId") or "")
        self.kept = set()   # settings whose reset the site refused: their rows say why the value stayed
        # Engram points per level are raw Game.ini lines, not a setting: the world's own text, what it holds
        # now, and the change waiting for Save (None: no change).
        self.game_ini, self.lines_storable = "", False
        self.launch = None   # the world's start options (battleye); None: sharever.app didn't say, so no switch
        self.engram_start, self.engram_edit = [], None
        self.revision = None
        self.can_edit = False
        self.removal = "send"
        self.saving = False   # a save is on its way: Save stays off until its reply
        self.outdated = False   # its values changed from another page: the rows are made again when it shows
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
        self.title = TabHead("Settings", COUNTS)
        column.addWidget(self.title)
        self.status = label("Loading this world’s settings…", "small", wrap=True)
        column.addWidget(self.status)
        self.retry = button("Try again", self.load, "secondary")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)

        self.make_board(column)
        self.import_button = self.title.add(button("Import", self.choose_import, "secondary", "Upload"))
        self.import_button.setAccessibleName("Import settings")
        self.import_button.hide()
        self.head_holder.hide()   # until the world's settings are here
        self.simple.hide()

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

    def place_views(self):
        """On the tab's own line, like every other tab's buttons."""
        self.title.add(self.views).hide()

    def groups(self):
        """What concerns the server first: who may come in, and how many."""
        return sorted(super().groups(), key=lambda group: group[0] != SERVER)

    def more_rows(self, title):
        if title != SERVER:
            return ()
        self.password_row = self.password(picture=PICTURE, margins=(SIDE, 12, SIDE, 12))
        return (self.password_row,) if self.password_row is not None else ()

    def last_rows(self, title):
        if title != SERVER or self.respawn is None:
            return ()
        self.respawn_place = self.respawn()
        return () if self.respawn_place is None else (self.respawn_place,)

    def found_first(self, needle):
        """The server password isn't one of ARK's settings; the search finds it all the same."""
        if not (self.password_row is not None and matching.rank(needle, PASSWORD, KNOWN) is not None):
            return []
        if self.password_found is None:
            self.password_found = self.password(picture=PICTURE, margins=(0, 12, 0, 12))
        self.password_found.renew()
        return [self.password_found]

    def show_search(self):
        super().show_search()
        if self.password_row is not None and not self.search.text().strip():
            self.password_row.renew()   # changed in what the search found

    # Reading -----------------------------------------------------------------------------------
    def load(self):
        self.retry.hide()
        self.say("Loading this world’s settings…")
        if not self.world_id or not self.call("worlds/get", {"worldId": self.world_id}, self.loaded,
                                              "read this world’s settings"):
            self.failed("")

    def say(self, words):
        """What the tab has to say above the board: nothing, most of the time."""
        self.status.setText(words)
        self.status.setVisible(bool(words))

    def failed(self, error):
        self.say(f"Connect couldn’t read this world’s settings. {error}".strip())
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
        self.read_launch(reply.get("launch"))
        self.engram_edit = None
        self.read_lines(reply.get(GAME_INI) or "")
        self.build()

    def read_lines(self, text):
        """The world's Game.ini lines, and what of them the board shows: engram points and the highest levels."""
        self.game_ini, self.engram_start = text, engram_in_text(text)
        for key in level_lines.KEYS:
            self.base.pop(key, None)
        if self.lines_storable:
            self.base.update(level_lines.in_text(text))

    def read_launch(self, launch):
        """BattlEye is a start option, not a setting; the board shows it like one."""
        self.launch = launch if isinstance(launch, dict) else None
        self.base.pop(battleye.KEY, None)
        if self.launch is not None:
            self.base[battleye.KEY] = battleye.in_launch(self.launch)

    def settings(self):
        return [item for item in shared_catalog().form(self.map_id) if item.key not in SECRET_KEYS] \
            + (list(level_lines.SETTINGS.values()) if self.lines_storable else []) \
            + ([battleye.SETTING] if self.launch is not None else [])

    def build(self):
        """The board for a world just read."""
        self.removal = "refused" if NULLS["refused"] else "send"
        self.build_board()
        self.say("" if self.can_edit else READ_ONLY)   # a save's toast says when it applies
        self.import_button.setVisible(self.can_edit)
        self.views.show()
        self.head_holder.show()
        self.simple.setVisible(self.view == "simple" and not self.search.text().strip())
        self.show_changes()
        if self.wanted == PASSWORD:
            self.show_password()
        elif self.wanted is not None:   # Mod Doctor's Open setting came before the settings were read
            self.highlight_settings(self.wanted)

    def show_password(self):
        """The search's Server password: this tab with only that row, once the world's settings are read."""
        if not self.folds:
            self.wanted = PASSWORD
        else:
            self.wanted = None
            self.search_for(PASSWORD)

    wanted = None   # the settings to light once the tab has read the world (highlight_settings), or PASSWORD

    def highlight_settings(self, keys):
        """Mod Doctor's Open setting (SettingsBoard's). Before the world's settings are read the keys wait for them:
        None then, and while Review import is open over the tab."""
        if not self.folds:
            self.wanted = tuple(keys or ())
            return None
        self.wanted = None
        return None if self.reviewing is not None else super().highlight_settings(keys)

    def renew(self):
        """The board after a save, Discard or an import: in place, so nothing on screen folds or jumps."""
        self.removal = "refused" if NULLS["refused"] else "send"
        self.resync()
        for key in self.kept:
            if key in self.rows:
                self.rows[key].show_hint(NEEDS_UPDATE)
        self.show_changes()

    def row_made(self, row):
        if row.setting.key in self.kept:
            row.show_hint(NEEDS_UPDATE)
        taken = row.take   # a refused value shows its reason under the row and holds Save back

        def take(value, taken=taken):
            taken(value)
            self.show_changes()

        row.take = take

    def engram_points(self):
        return self.engram_start, self.engram_edit

    def engram_made(self, row):
        changed = row.changed_now   # an unfinished table shows what is missing and holds Save back

        def changed_now(changed=changed):
            changed()
            self.show_changes()

        row.changed_now = changed_now
        row.setEnabled(self.can_edit and self.lines_storable)
        if self.can_edit and not self.lines_storable:
            row.summary.setText(NO_LINES_YET)

    def take_engram(self, points):
        self.engram_edit = None if list(points) == self.engram_start else list(points)
        self.show_counts()
        self.show_changes()

    # Import (plan M1) --------------------------------------------------------------------------
    def choose_import(self):
        """One Import: a settings file, or settings copied from somewhere."""
        from ..popover import PopMenu
        menu = PopMenu(self.import_button, "importSettings")
        menu.addAction("From a file…").triggered.connect(lambda _=False: self.import_file())
        menu.addAction("From copied text…").triggered.connect(lambda _=False: self.paste_settings())
        self.import_menu = menu
        menu.open()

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
                                      for key, value in values.items()
                                      if key not in SECRET_KEYS and key not in (*level_lines.KEYS, battleye.KEY)))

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
                            note="Only settings go here. Mods go on the Mods tab.")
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
        from .settings_editor import switch_settings
        known = {item.key: item for item in self.settings()}
        known.update(switch_settings())   # an import's PvE and Steam Family Sharing go to their switches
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
        self.renew()
        if self.view == "changed":
            self.show_search()
        if taken:
            self.toast("Settings imported", f"{taken} change{'' if taken == 1 else 's'} to save. {applies(taken)}",
                       "success")

    def back_one(self):
        """The mouse's back button on this tab: out of Review import, or out of a search."""
        if self.reviewing is not None:
            self.leave_review()
            return True
        return self.leave_search()

    # Changing ----------------------------------------------------------------------------------
    def after_take(self):
        self.show_changes()

    def problems(self):
        rows = [*self.rows.values(), *self.simple_made, *([self.engram_row] if self.engram_row is not None else [])]
        return [row for row in rows if not row.problem.isHidden()]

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
        set_shown(self.bar, self.can_edit and (self.changed() or self.saving))   # nothing to save: nothing to press
        self.waiting.emit()

    def change_count(self):
        return len(self.edits) + (self.engram_edit is not None)

    def changed(self):
        """Something here waits for Save changes, also a value its row refuses."""
        return bool(self.change_count() or self.problems())

    def stale(self):
        """The last save met a newer version of the world: Save changes has to be pressed again."""
        return self.status.text() == STALE

    def discard_changes(self):
        self.edits, self.kept, self.engram_edit = {}, set(), None
        self.renew()

    def save_changes(self):
        from ..ini_safety import save_problem
        from .mods_parts import world_refusal
        lines = self.engram_edit if self.lines_storable else None
        levels = {key: None if value is REMOVED else value for key, value in self.edits.items()
                  if key in level_lines.KEYS}
        if self.saving or not self.can_edit or not (self.edits or lines is not None) or self.problems():
            return
        if not isinstance(self.revision, int) or isinstance(self.revision, bool):
            self.say("Connect couldn’t tell this world’s version. Try again.")
            self.load()
            return
        sent = dict(self.edits)
        launch = None
        if battleye.KEY in sent and self.launch is not None:   # put back (REMOVED): without it, like a new world
            launch = battleye.launch_with(self.launch, sent[battleye.KEY] is True)
        # An emptied field goes as null: sharever.app takes the stored key away.
        changes = {key: None if value is REMOVED else value for key, value in sent.items()
                   if key not in SECRET_KEYS and key not in levels and key != battleye.KEY}
        for key, value in levels.items():
            cap = level_lines.CAPS[key]
            if value is not None and (cap in self.base or changes.get(cap) is not None):
                changes[cap] = level_lines.cap(key, value)   # typed, it would win over the line and hold them back
        body = {"worldId": self.world_id, "expectedRevision": self.revision}
        if changes or lines is None and not levels and launch is None:
            body["settings"] = changes
        if launch is not None:
            body["launch"] = launch
        text = None
        if lines is not None or levels:
            # The world's Game.ini lines with the engram and the level lines replaced, in order: never settings.
            text = self.game_ini if lines is None else text_with_engram(self.game_ini, lines)
            text = level_lines.text_with(text, levels) if levels else text
            problem = save_problem(self.game_ini, text, False)
            if problem is not None:
                self.toast("Settings weren’t saved", world_refusal(("Game.ini", *problem)), "error")
                return
            if len(text) > INI_LIMIT:
                self.toast("Settings weren’t saved", "This world’s Game.ini lines would be too long.", "error")
                return
            body[GAME_INI] = text
        self.saving = True
        self.show_changes()
        if not self.call("worlds/update", body, lambda reply, error, code=None: self.saved_reply(
                changes, reply, error, code, sent, (lines, text), launch), "save this world’s settings"):
            self.saving = False
            self.toast("Settings weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()

    def saved_reply(self, changes, reply, error, code=None, sent=None, lines=(None, None), launch=None):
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
                self.renew()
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
        if launch is not None:
            self.read_launch(launch)
        if lines[1] is not None:
            self.read_lines(lines[1])
            if lines[0] is not None and self.engram_edit == lines[0]:
                self.engram_edit = None
        self.renew()
        count = len(sent if sent is not None else changes) + (lines[0] is not None)
        self.toast("Settings saved", f"{count} setting{'' if count == 1 else 's'} changed. {applies(count)}", "success")
        self.saved.emit()

    def world_updated(self, body, reply):
        """A worlds/update from another page (Use in a world, the Mods tab): its values show here, and what the
        player changed here and didn't save yet stays."""
        if self.saving or self.revision is None or not isinstance(body, dict) \
                or str(body.get("worldId") or "").lower() != self.world_id.lower():
            return   # a save of this tab answers in saved_reply
        settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
        self.base.update({key: value for key, value in settings.items() if value is not None})
        for key, value in settings.items():
            if value is None:
                self.base.pop(key, None)
        moved = body.get("mapId") not in (None, "", self.map_id)
        self.map_id = body.get("mapId") or self.map_id
        if isinstance(body.get(GAME_INI), str):
            self.read_lines(body[GAME_INI])
        if self.launch is not None and isinstance(body.get("launch"), dict):
            self.read_launch(body["launch"])
        revision = reply.get("revision") if isinstance(reply, dict) else None
        if type(revision) is int and body.get("expectedRevision") == self.revision:
            self.revision = revision   # else something changed that this tab never read: its Save reads again
        self.edits = {key: value for key, value in self.edits.items() if self.base.get(key, REMOVED) != value}
        if moved:   # another map has other settings: the board is made again
            self.build()
        elif settings or GAME_INI in body or "launch" in body:
            self.outdated = True
            if self.isVisible():
                self.showEvent(None)
        self.show_changes()   # fewer may wait now

    def showEvent(self, event):   # noqa: N802 - Qt's name
        if event is not None:
            super().showEvent(event)
            if self.password_row is not None:
                self.password_row.renew()   # it can be set in the world's menu too
        if self.outdated:   # changed from another page while this one was out of sight
            self.outdated = False
            self.renew()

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
                if GAME_INI in reply:
                    # The newest lines with it: an engram change is written into them. With the lines read
                    # before, the next save took back what was changed meanwhile (the world's creatures).
                    self.read_lines(reply.get(GAME_INI) or "")
                if self.launch is not None and "launch" in reply:
                    self.read_launch(reply["launch"])
                self.say(STALE)
            self.show_changes()

        if not self.call("worlds/get", {"worldId": self.world_id}, got, "read this world"):
            self.toast("Settings weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()
