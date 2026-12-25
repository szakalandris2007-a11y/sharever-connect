"""Settings and world profiles on the Mods page (Mods 0.5.0): the lists that hold settings, not only mods.

* A mod list holds mods in load order. A world profile holds mods, settings and a map. A settings profile holds
  settings only. Settings are two INI texts (GameUserSettings.ini and Game.ini) and, for a world profile, a map.
* SettingsCard shows a profile's settings on its own screen, editable for its owner.
* UseProfileInWorld shows what changes in a world before anything is changed (a preview read with worlds/get),
  then writes the world's settings and INI lines with one worlds/update at that revision (profile_in_world says which
  is which: ARK's ordinary settings are the world's own, as on its Settings tab). A world profile also sets the world's
  mods and links the world to it (worlds/modlist); a settings profile links nothing.
* share_profile turns a profile from this PC's library (profiles_view) into one on sharever.app, after Connect's
  own check: passwords, RCON settings and web addresses never leave the PC.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from ..components import MONO_FAMILY, Dialog, IconTile, button, card, label, set_shown
from ..mods_api import INI_MAX, ModEntry, ModsError, Settings, settings_problem
from ..pack_keeper import world_loses
from ..plain_buttons import QCheckBox
from .builder_changes import CAN_GO, ask_world_removal, goes_words
from .mods_dialogs import NO_WORLDS, SYNC_CHOICES, use_words
from .wild_respawn import NEXT_START_BOX, STAY, once_for
from .mods_parts import (ChoiceRow, KIND_ICONS, NoteLine, change_count, change_words, ini_changes, kind_words, plural,
                         refusal_words)

FILES = (("ini", "GameUserSettings.ini"), ("gameIni", "Game.ini"))
NOT_YET = "Worlds can’t take settings lines from Sharever yet. Mod lists work now."
NOT_LIVE = "Shared lists aren’t on Sharever yet. Profiles stay on this PC until they are."
BODY_NAMES = {"ini": "iniOverrides", "gameIni": "gameIniOverrides"}   # FILES' names, and a world's
KEEP_NOTE = "If you keep them, only the profile’s settings go into the world."
MODS_STAY = "Mods stay as they are."
CHANGED_MEANWHILE = "The world changed meanwhile, so nothing was set yet. Look at what changes now, then press"
SAME_SETTINGS = "Settings: no change. The world has these values already."
SHOWN_CHANGES = 8   # lines of one file's changes a preview lists; the rest is a count


def size_words(text):
    used = len((text or "").encode("utf-8"))
    return f"{max(1, round(used / 1024)) if used else 0} KB of {INI_MAX // 1024} KB"


ANY_MAP = "Any map"
ANY_MAP_LINE = "No map set: this profile works on any map."
UNKNOWN_MAP = "Unknown map ({id})"
UNKNOWN_MAP_LINE = "Connect doesn’t know this map, so it can’t check it. Choose a map, or keep it as it is."
CHANGE_MAP = "Change map"
VIEW_INI = "View as INI"
VIEW_FORM = "Back to settings"
NOTHING_SET = "No settings changed: everything stays at the game’s default."
SHOWN_SET = 12   # settings a read-only profile lists by name; the rest is a count


def map_names_by_id():
    """{map id: name} for every map New world offers, in its order."""
    from ..ark_worlds import MAPS
    from ..map_tiles import map_names
    ids = {value[0]: key for key, value in MAPS.items()}
    return {ids[name]: name for name in map_names() if name in ids}


def map_words(map_id):
    """What a profile's map is called: "Any map" for none, the map's name, or "Unknown map (<id>)"."""
    if not map_id:
        return ANY_MAP
    return map_names_by_id().get(map_id) or UNKNOWN_MAP.format(id=map_id)


class MapChoice(QWidget):
    """A profile's map: its name, and for its owner the map picker New world has (pictures with names), "Any
    map" first because a profile needs no map. It holds sharever.app's map id (Ragnarok, ScorchedEarth_P); an id
    Connect doesn't know (an import's) stays, named "Unknown map (<id>)" with a warning line."""

    changed = Signal()

    def __init__(self, editable=False):
        super().__init__()
        self.map_id = ""
        self.editable = editable
        self.grid = None
        self.tiles = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.name = label(ANY_MAP, "row-title")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        line.addWidget(self.name)
        self.change = button(CHANGE_MAP, self.toggle, "link", "Worlds")
        self.change.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        line.addWidget(self.change)
        line.addStretch(1)
        column.addLayout(line)
        set_shown(self.change, editable)
        self.note = label(ANY_MAP_LINE, "small", wrap=True)
        column.addWidget(self.note)
        self.warning = label("", "warning-small", wrap=True)
        self.warning.setTextFormat(Qt.TextFormat.PlainText)
        self.warning.hide()
        column.addWidget(self.warning)
        self.holder = QVBoxLayout()
        self.holder.setContentsMargins(0, 0, 0, 0)
        column.addLayout(self.holder)
        self.setAccessibleName("The profile’s map")
        self.show_map()

    def text(self):
        """The map id, "" for any map."""
        return self.map_id

    def setText(self, map_id):   # noqa: N802 - what the text field it replaces was called with
        self.pick(str(map_id or "").strip())

    def set_map(self, map_id):
        """Shown without saying it changed (a profile just read)."""
        self.map_id = str(map_id or "").strip()
        self.show_map()

    def known(self):
        return not self.map_id or self.map_id in map_names_by_id()

    def show_map(self):
        self.name.setText(map_words(self.map_id))
        set_shown(self.note, not self.map_id)
        self.warning.setText("" if self.known() else UNKNOWN_MAP_LINE)
        set_shown(self.warning, not self.known())
        for map_id, tile in self.tiles.items():
            if tile.isChecked() != (map_id == self.map_id):
                tile.blockSignals(True)
                tile.setAutoExclusive(False)
                tile.setChecked(map_id == self.map_id)
                tile.setAutoExclusive(True)
                tile.blockSignals(False)

    def picking(self):
        return self.grid is not None and not self.grid.isHidden()

    def toggle(self):
        if not self.editable:
            return
        if self.grid is None:
            from ..map_tiles import MapGrid, MapTile
            for map_id, name in (("", ANY_MAP), *map_names_by_id().items()):
                tile = MapTile(name)
                if not map_id:
                    tile.chip = "Optional"
                    tile.setAccessibleName(f"{ANY_MAP}, no map set")
                tile.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                tile.toggled.connect(lambda on, m=map_id: on and self.pick(m))
                self.tiles[map_id] = tile
            self.grid = MapGrid(self.tiles.values())
            self.holder.addWidget(self.grid)
            self.show_map()
        else:
            self.grid.setVisible(self.grid.isHidden())
        self.change.setText("Close the maps" if self.picking() else CHANGE_MAP)

    def pick(self, map_id):
        if map_id == self.map_id:
            return
        self.map_id = map_id
        self.show_map()
        self.changed.emit()


def value_text(value):
    """A typed setting value as its INI text."""
    if isinstance(value, bool):
        return "True" if value else "False"
    return f"{value:g}" if isinstance(value, float) else str(value)


def read_settings(ini, game_ini):
    """The catalog settings two INI texts set: ({key: typed value}, how many other lines they hold)."""
    from ..ark_catalog import catalog, typed_value
    from ..ark_profiles import GAME, GUS, ImportProblem, read_ini
    known = catalog().settings
    values, others = {}, 0
    for text, file_name in ((ini, GUS), (game_ini, GAME)):
        if not (text or "").strip():
            continue
        try:
            profile = read_ini(text, file_name=file_name)
        except ImportProblem:
            continue
        others += len(profile.other) + len(profile.resources) + sum(len(pairs) for _name, pairs in profile.sections)
        for key, word in profile.settings:
            try:
                values[key] = typed_value(known[key], word)
            except (KeyError, ValueError):
                others += 1
    return values, others


def content_lines(text):
    """The lines of INI ``text`` that say something, in order: no blank lines, and no section without lines."""
    lines = []
    for line in filter(None, map(str.strip, str(text or "").splitlines())):
        if lines and all(item.startswith("[") and item.endswith("]") for item in (line, lines[-1])):
            lines.pop()   # the section before this one held nothing
        lines.append(line)
    if lines and lines[-1].startswith("[") and lines[-1].endswith("]"):
        lines.pop()
    return lines


class SettingsCard(QFrame):
    """A profile's settings: its map (a world profile) and what it sets. Its owner changes them in the settings
    editor New world has (groups, sliders, the game's default); anyone else reads what it sets. "View as INI"
    shows the two INI texts the profile really holds: they are what is saved, the editor writes into them."""

    changed = Signal()

    def __init__(self, kind, settings=None, editable=False):
        super().__init__()
        self.kind = kind
        self.editable = editable
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(IconTile(KIND_ICONS["settings"], 28), 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(label("Settings", "row-title"), 1)
        self.view_ini = button(VIEW_INI, self.toggle_ini, "link", "file")
        self.view_ini.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        head.addWidget(self.view_ini, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(head)
        self.map = MapChoice(editable)
        self.map.changed.connect(self.map_picked)
        self.map_label = label("Map", "small")
        column.addWidget(self.map_label)
        column.addWidget(self.map)
        set_shown(self.map_label, kind == "world")
        set_shown(self.map, kind == "world")
        # What it sets: the editor (its owner) or the lines by name (anyone else)
        self.editor = None
        self.known = {}          # {key: typed value} the INI texts hold, as the editor shows them
        self.loaded = {}         # {"ini", "gameIni": the text the profile held when it was loaded}
        self.saved = {}          # {key: typed value} the profile held when it was loaded: where a reset goes back
        self.form = QWidget()
        self.form_layout = QVBoxLayout(self.form)
        self.form_layout.setContentsMargins(0, 4, 0, 0)
        self.form_layout.setSpacing(4)
        # build27: PvE and Steam Family Sharing are no rows of the editor: their switches write the same lines.
        self.switches = None
        if editable:
            from .settings_editor import SwitchRows
            self.switches = SwitchRows("this profile", can_leave_out=True)
            self.switches.edited.connect(self.switch_edited)
            self.switches.named.connect(lambda key: self.write_switch(key, self.switch_value(key, {}), False))
            self.form_layout.addWidget(self.switches)
        self.summary = label("", "small", wrap=True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.form_layout.addWidget(self.summary)
        column.addWidget(self.form)
        self.ini_box = QWidget()
        box = QVBoxLayout(self.ini_box)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        self.texts, self.sizes = {}, {}
        face = QFont(MONO_FAMILY)
        face.setPixelSize(12)
        for key, file_name in FILES:
            line = QHBoxLayout()
            line.addWidget(label(file_name, "small"), 1)
            self.sizes[key] = label("", "small")
            line.addWidget(self.sizes[key])
            box.addLayout(line)
            text = QPlainTextEdit()
            text.setReadOnly(not editable)
            text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # no focus ring before a click
            text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            text.setFont(face)
            text.setFixedHeight(150)
            text.setPlaceholderText("[ServerSettings]\nXPMultiplier=2.0" if key == "ini" else
                                    "[/script/shootergame.shootergamemode]\nBabyMatureSpeedMultiplier=10.0")
            text.setAccessibleName(f"{file_name}{'' if editable else ', read-only'}")
            text.textChanged.connect(self.typed)
            self.texts[key] = text
            box.addWidget(text)
        column.addWidget(self.ini_box)
        self.ini_box.hide()
        self.set_settings(settings)

    # The two views ------------------------------------------------------------------------------------------
    def ini_shown(self):
        return not self.ini_box.isHidden()

    def toggle_ini(self):
        self.show_ini(not self.ini_shown())

    def show_ini(self, on):
        """The INI texts (``on``) or the settings by name; the editor takes what was typed meanwhile."""
        self.ini_box.setVisible(bool(on))
        self.form.setVisible(not on)
        self.view_ini.setText(VIEW_FORM if on else VIEW_INI)
        if not on:
            self.show_form()

    def show_form(self):
        """The editor (or the read-only lines) saying what the INI texts hold now."""
        values, others = read_settings(self.texts["ini"].toPlainText(), self.texts["gameIni"].toPlainText())
        if self.editable:
            from ..ark_catalog import engram_in_text
            from .settings_board import SettingsEditor
            from .settings_editor import REMOVED
            # The editor starts from what the profile held when it was loaded (a row's reset goes back to the
            # saved value, it never takes the saved line away); what the texts hold now are its edits.
            edits = {key: value for key, value in values.items()
                     if key not in self.saved or self.saved[key] != value}
            edits.update((key, REMOVED) for key in self.saved if key not in values)
            engram = engram_in_text(self.texts["gameIni"].toPlainText())
            map_id = self.map.text() or None
            self.known = dict(values)
            self.show_switches(values)
            if self.editor is None:
                self.editor = SettingsEditor(map_id, self.saved, edits, engram=engram, removal="send")
                self.editor.changed.connect(self.edited)
                self.editor.engram_changed.connect(self.engram_edited)
                self.form_layout.addWidget(self.editor)
            elif (self.editor.base, self.editor.edits, self.editor.map_id, self.editor.engram) != \
                    (self.saved, edits, map_id, engram):
                self.editor.blockSignals(True)
                self.editor.load(self.saved, edits, map_id, engram)
                self.editor.blockSignals(False)
            words = f"{plural(others, 'other INI line')} too: see View as INI." if others else ""
        else:
            from ..ark_catalog import catalog
            from ..ark_profiles import setting_words
            known = catalog().settings
            lines = [f"{known[key].label or key}: {setting_words(known[key], value_text(value))}"
                     for key, value in list(values.items())[:SHOWN_SET]]
            if len(values) > SHOWN_SET:
                lines.append(f"and {plural(len(values) - SHOWN_SET, 'more setting')}")
            if others:
                lines.append(f"{plural(others, 'other INI line')}: see View as INI.")
            words = "\n".join(lines) or NOTHING_SET
        self.summary.setText(words)
        set_shown(self.summary, bool(words))

    def highlight_settings(self, keys):
        """Mod Doctor's Open setting: this card comes into view with the settings ``keys`` name lit for a moment:
        PvE and Steam Family Sharing at their switches, any other in the editor (settings_editor.SettingsEditor
        .highlight_settings, which says so when it doesn't have one). Nothing changes. A profile that is someone
        else's has no editor: the card shows what it sets, unlit. Returns the keys it lit."""
        from PySide6.QtCore import QTimer
        from .settings_editor import HIGHLIGHT_MS, reveal
        if self.ini_shown():
            self.show_ini(False)
        if self.editor is None or self.switches is None:
            QTimer.singleShot(0, self, lambda: reveal(self, 24))
            return ()
        rows, rest = self.switches.highlight(keys)
        lit = tuple(row.key for row in rows)
        if rest or not rows:
            lit += tuple(self.editor.highlight_settings(rest))
        if rows:   # after the editor's own scroll
            QTimer.singleShot(0, self, lambda: reveal(rows[0]))
            QTimer.singleShot(HIGHLIGHT_MS, self, self.switches.dim)
        return lit

    @staticmethod
    def switch_value(key, values):
        """A switch as the INI texts have it: the line's value, else what a new world gets (not the
        game's own default: PvE looked off in a profile that said nothing, and its new world had it on)."""
        from .settings_editor import new_world_value
        return bool(values[key]) if key in values else new_world_value(key)

    def show_switches(self, values):
        self.switches.show_values({key: self.switch_value(key, values) for key in self.switches.toggles})
        self.switches.show_left_out([key for key in self.switches.toggles if key not in values])

    def switch_edited(self, key, on):
        """A switch was pressed: its line is written into the INI text it belongs to, as the editor writes a
        row's. Back at what a new world gets, a line the loaded profile didn't hold is taken out again."""
        self.write_switch(key, on, key not in self.saved and bool(on) == self.switch_value(key, {}))

    def write_switch(self, key, on, unset):
        """The switch's line with ``on`` written into its INI text, or taken out (``unset``)."""
        from ..ark_profiles import GAME, with_section, without_key
        from .settings_editor import REMOVED, switch_settings
        setting = switch_settings().get(key)
        if setting is None or not self.editable:
            return
        field = self.texts["gameIni" if setting.file == GAME else "ini"]
        text = field.toPlainText()
        new = without_key(text, setting.section, key) if unset else \
            with_section(text, setting.section, {key: value_text(bool(on))})
        if new == text:
            return
        field.blockSignals(True)
        field.setPlainText(self.as_loaded(field, new))
        field.blockSignals(False)
        # The editor holds every edit, also of settings it has no row for: it is told, so its next change
        # doesn't take this line for one that was removed.
        if unset:
            self.known.pop(key, None)
        else:
            self.known[key] = bool(on)
        self.show_switches(self.known)
        if self.editor is not None:
            if unset or self.saved.get(key, REMOVED) == bool(on):
                self.editor.edits.pop(key, None)
            else:
                self.editor.edits[key] = bool(on)
        self.show_sizes()
        self.changed.emit()

    def as_loaded(self, field, text):
        """``text``, or the text the profile was loaded with when both hold the same lines: a setting changed and
        put back leaves no empty section and no new last line behind, so nothing is left to save."""
        loaded = self.loaded.get("ini" if field is self.texts["ini"] else "gameIni", "")
        return loaded if content_lines(text) == content_lines(loaded) else text

    def edited(self, edits):
        """The editor moved a setting: its line is written into (or taken out of) the INI text it belongs to."""
        from ..ark_catalog import catalog
        from ..ark_profiles import GAME, with_section, without_key
        from .settings_editor import REMOVED
        known = catalog().settings
        changed = False
        # What the profile holds now: its loaded values, the editor's edits over them, less the emptied ones.
        edits = {key: value for key, value in {**self.saved, **edits}.items() if value is not REMOVED}
        for key in sorted(set(edits) | set(self.known)):
            if edits.get(key) == self.known.get(key) and (key in edits) == (key in self.known):
                continue
            setting = known.get(key)
            if setting is None:
                continue
            field = self.texts["gameIni" if setting.file == GAME else "ini"]
            text = field.toPlainText()
            new = with_section(text, setting.section, {key: value_text(edits[key])}) if key in edits else \
                without_key(text, setting.section, key)
            if new != text:
                field.blockSignals(True)
                field.setPlainText(self.as_loaded(field, new))
                field.blockSignals(False)
                changed = True
        self.known = dict(edits)
        if changed:
            self.show_sizes()
            self.changed.emit()

    def engram_edited(self, points):
        """The editor's engram points per level: they are Game.ini lines (one per level), so they are written
        into the Game.ini text, in place of the lines it held."""
        from ..ark_catalog import text_with_engram
        field = self.texts["gameIni"]
        text = field.toPlainText()
        try:
            new = text_with_engram(text, points)
        except ValueError:   # never from the editor's own row: nothing is written
            return
        if new == text:
            return
        field.blockSignals(True)
        field.setPlainText(new)
        field.blockSignals(False)
        self.show_sizes()
        self.changed.emit()

    def map_picked(self):
        if self.editor is not None:   # settings only one map has come and go, edits stay
            self.editor.set_map(self.map.text() or None)
        self.changed.emit()

    def set_settings(self, settings, loaded=True):
        """Show ``settings``. ``loaded``: they are what the profile holds on sharever.app (where the editor's
        resets go back to); False for settings not saved yet, put back over the loaded ones."""
        for widget in self.texts.values():
            widget.blockSignals(True)
        self.map.set_map((settings.map_id if settings is not None else None) or "")
        self.texts["ini"].setPlainText((settings.ini if settings is not None else None) or "")
        self.texts["gameIni"].setPlainText((settings.game_ini if settings is not None else None) or "")
        for widget in self.texts.values():
            widget.blockSignals(False)
        if loaded:
            self.loaded = {key: widget.toPlainText() for key, widget in self.texts.items()}
            self.saved = read_settings(self.texts["ini"].toPlainText(), self.texts["gameIni"].toPlainText())[0]
        self.show_sizes()
        if not self.ini_shown():
            self.show_form()

    def typed(self):
        self.show_sizes()
        if not self.ini_shown():   # written from outside the INI view (a mod's form): the editor follows
            self.show_form()
        self.changed.emit()

    def show_sizes(self):
        for key, text in self.texts.items():
            self.sizes[key].setText(size_words(text.toPlainText()))

    def value(self):
        """The settings as shown (a world profile's map only when one is chosen)."""
        map_id = self.map.text().strip() if self.kind == "world" else ""
        return Settings(self.texts["ini"].toPlainText(), self.texts["gameIni"].toPlainText(), map_id or None)


def when_words(kind):
    """When a profile's change applies. Only one that sets the world's mods says friends download them."""
    if kind == "world":
        return "From the world’s next start. Friends download new mods when they join."
    return "From the world’s next start."


def same_settings(first, second):
    def norm(settings):
        settings = settings or Settings()
        return settings.ini or "", settings.game_ini or "", settings.map_id or ""
    return norm(first) == norm(second)


def clear_layout(layout):
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()


class UseProfileInWorld(Dialog):
    """A settings or world profile in one of your worlds: which world, a preview of what changes in it (read from
    the world now), then the change. Nothing changes before Use."""

    def __init__(self, parent, model, full, toast, done=None, world_id=None, sync=None, new_world=None):
        """``world_id`` and ``sync``: the world (and its link's way) chosen already (What changed's Apply).
        ``new_world(profile)``: opens New world with the profile in (build26): then "New world with this list" is
        the first choice, and the only one while you have no world."""
        from .mods_dialogs import NEW_WORLD_LINE, NEW_WORLD_ROW
        worlds = model.worlds()
        can_make = callable(new_world)
        super().__init__(parent, f"Use {full.name} in a world", confirm="Use in a world",
                         cancel="Cancel" if worlds or can_make else None,
                         header_icon=KIND_ICONS.get(full.kind, "Worlds"), close_x=not worlds and not can_make)
        self.model, self.full, self.toast, self.after = model, full, toast, done
        self.worlds = worlds
        self.new_world, self.new_row = new_world, None
        self.world_rows, self.sync_rows = {}, {}
        self.reply = None           # the chosen world as read for the preview
        self.reading = 0            # which read may answer: a double press on a world reads it twice
        self.off_rows = {}          # {"gameIniOverrides": its "Remove the world’s 131 lines" row}
        self.read_for, self.wanted = None, set()   # the world read last, and the rows ticked for it: a new read of
        self.answered = None                       # the same world keeps them, and the answer about the same mods
        self.changed_meanwhile = False
        self.planned = None         # (the reply, the texts to clear, the plan): a long profile is read once
        self.map_change = False
        self.sync = "follow"
        self.busy = False
        self.confirm_button.setEnabled(False)
        if not worlds and not can_make:
            self.body.addWidget(label(NO_WORLDS, "muted", wrap=True))
            return
        self.body.addWidget(label("WORLD", "eyebrow"))
        if can_make:
            self.new_row = ChoiceRow(NEW_WORLD_ROW, NEW_WORLD_LINE)
            self.new_row.picked.connect(self.pick_new)
            self.body.addWidget(self.new_row)
        if not worlds:
            self.new_row.setChecked(True)
            self.confirm_button.setText(NEW_WORLD_ROW)
            self.confirm_button.setEnabled(True)
            return
        # Its own names: the loop once wrote over ``world_id``, so the last world was always the one picked
        for shown_id, name in worlds[:8]:
            row = ChoiceRow(name)
            row.picked.connect(self.read_preview)
            self.world_rows[shown_id] = row
            self.body.addWidget(row)
        self.sets_mods = full.kind == "world" and bool(full.mods)   # without mods it never touches the world's
        if self.sets_mods:
            self.body.addSpacing(4)
            self.body.addWidget(label("NEW VERSIONS", "eyebrow"))
            for key, title, detail in SYNC_CHOICES:
                row = ChoiceRow(title, detail.format(revision=full.revision))
                row.setAutoExclusive(False)
                row.picked.connect(lambda key=key: self.pick_sync(key))
                self.sync_rows[key] = row
                self.body.addWidget(row)
            # someone else's profile starts on Keep this version (as mods_dialogs.UseInWorld)
            self.pick_sync(sync if sync in self.sync_rows
                           else "follow" if getattr(full, "mine", True) is not False else "pinned")
        self.what, box = card(spacing=6, margins=(16, 12, 16, 12))
        box.addWidget(label("What changes", "row-title"))
        self.lines = QVBoxLayout()
        self.lines.setSpacing(4)
        box.addLayout(self.lines)
        self.when_line = NoteLine("Clock", when_words("world" if self.sets_mods else "settings"))
        box.addWidget(self.when_line)
        self.body.addWidget(self.what)
        self.what.hide()
        self.offers = QVBoxLayout()
        self.offers.setSpacing(6)
        self.body.addLayout(self.offers)
        # The same tick as on the world's Creatures: shown when the profile changes which wild creatures come. It is
        # on by default, so it stands with the buttons: a long file's changes scroll above it.
        self.stay_line = NoteLine("Paw", "")
        self.respawn = None         # respawn(on) for the chosen world, None when this PC isn't its host
        self.respawn_box = QCheckBox(NEXT_START_BOX)
        self.respawn_box.setToolTip("Tamed creatures are never touched.")
        self.respawn_box.setChecked(True)
        self.respawn_box.hide()
        self.status = NoteLine("Alert", "")   # why it was refused: seen where Use is pressed, whatever scrolls
        self.above_buttons(self.stay_line, self.respawn_box, self.status)
        features = getattr(getattr(getattr(model, "ctx", None), "social", None), "features", None)
        self.blocked = getattr(features, "overrides", True) is False
        if self.blocked:
            self.status.set("Info", NOT_YET, "warning")
            return
        if world_id in self.world_rows:
            self.world_rows[world_id].setChecked(True)
            self.read_preview()
        elif len(worlds) == 1 and self.new_row is None:
            next(iter(self.world_rows.values())).setChecked(True)
            self.read_preview()

    def above_buttons(self, *widgets):
        """Keep ``widgets`` just above the buttons, never in the part that scrolls."""
        outer = self.layout()
        outer.takeAt(outer.count() - 1)   # the buttons' row, back below as the last line of the foot
        foot = QVBoxLayout()
        foot.setSpacing(10)
        for widget in widgets:
            foot.addWidget(widget)
        foot.addLayout(self.actions)
        outer.addLayout(foot)
        self.footer = foot

    def pick_sync(self, key):
        for name, row in self.sync_rows.items():
            row.setChecked(name == key)
        self.sync = key

    def making(self):
        """New world with this list is the choice."""
        return self.new_row is not None and self.new_row.isChecked()

    def pick_new(self):
        self.reply = None
        if getattr(self, "what", None) is not None:
            self.what.hide()
            clear_layout(self.offers)
            self.off_rows = {}
            self.stay_line.hide()
            self.respawn_box.hide()
            self.status.set("Info", "")
        from .mods_dialogs import NEW_WORLD_ROW
        self.confirm_button.setText(NEW_WORLD_ROW)
        self.confirm_button.setEnabled(True)
        self.fit_later()

    def chosen(self):
        for world_id, row in self.world_rows.items():
            if row.isChecked():
                return world_id, dict(self.worlds)[world_id]
        return None

    def read_preview(self):
        chosen = self.chosen()
        if self.off_rows:
            self.wanted = {name for name, row in self.off_rows.items() if row.isChecked()}
        self.stay_line.hide()
        self.respawn_box.hide()
        if chosen is None or chosen[0] != self.read_for:
            self.wanted, self.answered, self.changed_meanwhile = set(), None, False
            self.respawn_box.setChecked(True)
        self.read_for = chosen[0] if chosen is not None else None
        self.reply = None
        clear_layout(self.offers)
        self.off_rows = {}
        self.confirm_button.setEnabled(False)
        if chosen is None or self.blocked:
            return
        self.confirm_button.setText(use_words(chosen))
        self.status.set("Info", "Reading the world…", "secondary")
        world_id = chosen[0]
        self.reading += 1
        mine = self.reading
        self.model.read_world(
            world_id, lambda reply: self.show_preview(world_id, reply) if mine == self.reading else None,
            lambda words: self.refused(world_id, words) if mine == self.reading else None)

    def refused(self, world_id, words):
        if self.chosen() is None or self.chosen()[0] != world_id:
            return
        self.status.set("Alert", words, "warning")
        self.fit_later()

    def preview_lines(self, reply, problem=None):
        """[(glyph, words)] of what changes in the world ``reply`` (worlds/get) describes. A line the host would
        refuse (``problem``, ini_safety.profile_problem's, and any password, key or web address line) is marked
        Refused, by its key only: never listed as a change, and its value never shown."""
        from ..ini_safety import is_secret, plain_key
        from ..profile_in_world import words
        full, settings = self.full, self.full.settings or Settings()
        bad_file, bad_key = (problem[0], plain_key(problem[2]).casefold()) if problem else ("", "")
        found = []
        if self.sets_mods:
            now = reply.get("mods") if isinstance(reply.get("mods"), list) else []
            after = plural(len(full.mods), "mod")
            found.append(("Puzzle", f"Mods: the same {after}." if [str(mod.get("id")) for mod in now if isinstance(
                mod, dict)] == [str(mod.id) for mod in full.mods] else f"Mods: {after} instead of {len(now)}."))
            goes = world_loses(now, full.mods)
            if goes:
                found.append(("Alert", f"{plural(len(goes), 'mod')} would go: {goes_words(goes)}. {CAN_GO}"))
        else:
            found.append(("Puzzle", MODS_STAY))
        if full.kind == "world":
            self.map_change = bool(settings.map_id and reply.get("mapId") != settings.map_id)
            if self.map_change:
                found.append(("Globe", f"Map: {reply.get('mapId') or 'none'} → {settings.map_id}. The world plays "
                                       "this map from its next start."))
        plan = self.plan(reply)
        if plan.changes:
            found.append(("Settings", f"Settings: {plural(len(plan.changes), 'change')}."))
            found.append(("swap", "\n".join(f"{name}: {words(now)} → {words(value)}"
                                            for name, now, value in plan.changes)))
        elif plan.settings:
            found.append(("Check", SAME_SETTINGS))
        found += [("Alert", f"{name} stays at {words(now)}: the profile’s value isn’t one it takes.")
                  for name, now in plan.kept]
        own_stay = False
        for key, file_name in FILES:
            old, new = plan.old[BODY_NAMES[key]], plan.new[BODY_NAMES[key]]
            changes = ini_changes(old, new)
            if not new.strip():   # no lines for a file: the world's own stay, unless the player takes them out here
                if not self.takes_out(key):
                    own_stay = own_stay or bool(changes)
                    continue
                found.append(("Alert", f"{file_name}: {plural(change_count(changes), 'line')} would go."))
            elif not changes:
                continue
            else:
                found.append(("Settings", f"{file_name}: {plural(change_count(changes), 'change')}. The profile’s "
                                          "lines replace the world’s own."))
            for line_key, before, after in changes[:SHOWN_CHANGES]:
                if after is None and is_secret(line_key, before):   # it goes: by its name only
                    found.append(("swap", f"Removed: {line_key}"))
                    continue
                if is_secret(line_key, after) or is_secret(line_key, before) \
                        or file_name == bad_file and plain_key(line_key).casefold() == bad_key:
                    found.append(("Alert", f"Refused: {line_key}"))
                    continue
                said, what = change_words(line_key, before, after)
                found.append(("swap", f"{what}: {said}"))
            if len(changes) > SHOWN_CHANGES:
                found.append(("swap", f"and {change_count(changes[SHOWN_CHANGES:])} more"))
        self.changes_nothing = not self.sets_mods and not plan.changes and not getattr(self, "map_change", False) \
            and not any(ini_changes(plan.old[name], plan.new[name]) and (plan.new[name].strip() or self.takes_out(key))
                        for key, name in BODY_NAMES.items())
        if own_stay:
            found.append(("Check", "The world’s other settings stay."))
        if self.changes_nothing and not plan.settings:   # else SAME_SETTINGS said it
            found.append(("Info", "This profile has nothing to change here."))
        return found

    def plan(self, reply):
        """What the profile changes in the world ``reply`` describes, with what is chosen now: the same as is sent."""
        from ..profile_in_world import plan
        from .mods_page import world_after
        names = [name for name, row in self.off_rows.items() if row.isChecked()]
        if self.planned is None or self.planned[0] is not reply or self.planned[1] != names:
            settings = self.full.settings or Settings()
            self.planned = reply, names, plan(settings.ini, settings.game_ini, world_after(reply, self.full), names)
        return self.planned[2]

    def takes_out(self, key):
        """The player chose to remove the world's own lines of a file the profile has none for."""
        row = self.off_rows.get(BODY_NAMES[key])
        return row is not None and row.isChecked()

    def offer_removal(self, reply):
        """One row for each file the world has lines in and the profile has none: how a set of lines used before
        (a spawn filter) is switched off again. Never chosen by itself."""
        clear_layout(self.offers)
        self.off_rows = {}
        plan = self.plan(reply)
        for key, file_name in FILES:
            count = change_count(ini_changes(plan.old[BODY_NAMES[key]], ""))
            if not count or plan.new[BODY_NAMES[key]].strip():
                continue
            row = ChoiceRow(f"Remove the world’s {plural(count, 'line')} from {file_name}",
                            "All of the world’s own lines in this file go, not only a profile’s. It applies at the "
                            "next start.", fact=True)
            row.setAutoExclusive(False)
            row.setChecked(BODY_NAMES[key] in self.wanted)
            row.picked.connect(self.show_lines)
            self.off_rows[BODY_NAMES[key]] = row
            self.offers.addWidget(row)
            row.show()   # as in show_lines

    def show_preview(self, world_id, reply):
        if self.chosen() is None or self.chosen()[0] != world_id:
            return
        if self.sets_mods and not isinstance(reply.get("mods"), list):   # what it would lose isn't known
            return self.refused(world_id, "Connect couldn’t read the world’s mods. Try again.")
        self.reply = reply
        self.offer_removal(reply)
        self.show_lines()

    def show_lines(self):
        """What changes, with what is chosen now."""
        reply = self.reply
        if reply is None:
            return
        clear_layout(self.lines)
        from ..ini_safety import profile_problem
        settings = self.full.settings
        problem = profile_problem(settings.ini or "", settings.game_ini or "") if settings is not None else None
        for glyph, words in self.preview_lines(reply, problem):
            line = NoteLine(glyph, words, "warning" if glyph == "Alert" else "secondary")
            self.lines.addWidget(line)
            line.show()   # now, not at Qt's next turn: ``fit`` below counts only what shows
        self.what.show()
        creatures = self.plan(reply).creatures
        self.stay_line.set("Paw", STAY if creatures else "")
        self.respawn = once_for(self.model.ctx, self.chosen()[0], self.toast) if creatures else None
        self.respawn_box.setVisible(self.respawn is not None)
        self.status.set("Alert", f"{CHANGED_MEANWHILE} {self.confirm_button.text()} again."
                        if self.changed_meanwhile else "", "warning")
        # (Not ``self.refused``: that is the method a world's read refusal calls.)
        self.refusing = problem is not None   # the host would refuse it: it never goes into the world
        if problem is not None:
            from .mods_parts import world_refusal
            self.status.set("Alert", world_refusal(problem, preview=True), "warning")
        self.confirm_button.setEnabled(not self.busy and not self.refusing and not self.changes_nothing)
        self.fit_later()

    def fit_later(self):
        if self.isVisible():
            self.fit()

    def accept(self):
        if self.making():
            Dialog.accept(self)
            self.new_world(self.full)
            return
        chosen = self.chosen()
        if not self.worlds:
            return super().accept()
        if chosen is None or self.reply is None or self.busy or self.blocked or getattr(self, "refusing", False):
            return
        world_id, name = chosen
        # As shown now: nothing that arrives while the question is open changes what the answer is about.
        reply, map_change = self.reply, self.map_change
        take_out = [key for key, row in self.off_rows.items() if row.isChecked()]
        goes = world_loses(reply.get("mods"), self.full.mods) if self.sets_mods else {}
        settings = self.full.settings or Settings()
        note = KEEP_NOTE if (settings.ini or "").strip() or (settings.game_ini or "").strip() else ""
        if goes and self.answered is not None and self.answered[0] == goes:
            answer = self.answered[1]   # the world changed meanwhile, but not the mods this was about
        else:
            answer = ask_world_removal(self, name, goes, note) if goes else "all"
        if not answer:
            return
        self.answered, self.changed_meanwhile = (goes, answer) if goes else None, False
        keep = answer == "keep"
        self.busy = True
        self.confirm_button.setEnabled(False)
        respawn = self.respawn if self.respawn_box.isChecked() else None
        wild = "" if not self.plan(reply).creatures else f" {STAY}" if respawn is None else \
            " Wild creatures respawn then."

        def applied():
            if respawn is not None:
                respawn(True)

        def finished(_answer):
            self.busy = False
            if keep:
                follows = self.sync == "follow" and reply.get("modlistId") == self.full.id
                self.toast("Settings set", f"{name} uses the settings of {self.full.name} and keeps its mods. "
                                           f"They apply at the next start.{wild}"
                           + (" The world still follows this profile, so its next start asks about the mods again."
                              if follows else ""))
            else:
                self.toast("Profile set" if self.sets_mods else "Settings set", f"{name} uses {self.full.name}. "
                           + ("It applies" if self.sets_mods else "They apply") + f" at the next start.{wild}")
            Dialog.accept(self)
            if self.after:
                self.after(world_id)

        def failed(words):
            self.busy = False
            self.status.set("Alert", words, "warning")
            from .mods_page import WORLD_CHANGED
            if words == WORLD_CHANGED:
                self.changed_meanwhile = True
                self.read_preview()   # a new preview first: never written over what changed meanwhile
            else:
                self.confirm_button.setEnabled(True)
            self.fit_later()

        self.model.use_profile_in_world(world_id, self.full, reply["revision"], finished, failed, sync=self.sync,
                                        map_change=map_change, keep_mods=keep, take_out=take_out, world=reply,
                                        applied=applied)


# Sharing a profile from this PC's library ------------------------------------------------------------------------
def share_parts(profile):
    """(kind, mods as ModEntry, Settings or None) a library profile becomes on sharever.app."""
    from ..ark_profiles import shared_parts
    kind = profile.kind
    mods, ini, game, map_id = shared_parts(profile, kind)
    entries = tuple(ModEntry(mod_id, (title or "")[:120], bool(on)) for mod_id, title, on in mods)
    return kind, entries, (None if kind == "mods" else Settings(ini, game, map_id))


def share_problem(profile):
    """Words for why ``profile`` can't be shared, checked on this PC (never sent), or None."""
    kind, entries, settings = share_parts(profile)
    problem = settings_problem(kind, entries, settings)
    if problem is None:
        return None
    error = ModsError("invalid_request", 400, field=problem[0], reason=problem[1])
    error.key = problem[2]
    return refusal_words(error)


def share_profile(parent, ctx, profile, toast, name="", model=None):
    """Share a profile from this PC on sharever.app: Connect checks it first, makes a private list of its kind,
    then opens Share (who sees it, its code). False when it didn't start."""
    from .mods_dialogs import ShareDialog
    from .mods_page import ModsModel
    model = model or ModsModel(ctx)
    title = (name or profile.name or kind_words(profile.kind))[:80]
    if not model.live or model.api is None:
        toast("Not on Sharever yet", NOT_LIVE)
        return False
    words = share_problem(profile)
    if words:
        toast(f"{title} can’t be shared", words)
        return False
    kind, entries, settings = share_parts(profile)

    def made(full):
        toast("Shared to My lists", f"{full.name}: choose who sees it.")
        ShareDialog(parent, model, full, toast).exec()

    def failed(error):
        toast(f"{title} can’t be shared", refusal_words(error) or model.words(error))

    return model.create_list(title, entries, made, failed, kind=kind, settings=settings)


class KindLine(QWidget):
    """A list's kind as an icon and a word (a list's own screen)."""

    def __init__(self, kind):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.tile = IconTile(KIND_ICONS.get(kind, "Puzzle"), 28)
        self.words = label(kind_words(kind), "small")
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.words, 0, Qt.AlignmentFlag.AlignVCenter)
        self.kind = kind

    def set_kind(self, kind):
        if kind != self.kind:
            self.kind = kind
            from ..components import icon
            self.tile.setPixmap(icon(KIND_ICONS.get(kind, "Puzzle"), "accentHighlight", 14).pixmap(14, 14))
            self.words.setText(kind_words(kind))


__all__ = ["KindLine", "SettingsCard", "UseProfileInWorld", "same_settings", "share_problem", "share_profile"]
