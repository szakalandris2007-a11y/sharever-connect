"""Profiles on screen (plan M1, 20 Dec): import, the one review screen, the library, mod settings and View as INI.

Everything here works on ark_profiles.Profile; New world turns its draft into one and back (create_world). The
dialogs never write a world themselves: they return what the player chose, and the draft takes it, with Undo.
"""

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from .. import ark_profiles as profiles
from .settings_editor import NUMBERS
from ..components import Dialog, IconTile, OneLine, Reveal, Toggle, button, divider, label, repolish

IMPORT_TITLE = "Import settings"
IMPORT_LINE = "Drop or pick a ZIP, Game.ini, GameUserSettings.ini or a sharever world file."
PASTE_TITLE = "Paste settings"
PASTE_HINT = "Paste INI lines, an ActiveMods line, or Workshop IDs and links."
REVIEW_TITLE = "Review import"
REVIEW_LINE = "Nothing changes until you press Use."
FILE_FILTER = "Settings (*.zip *.ini *.json *.sharever.world *.txt);;All files (*)"
SAVE_TITLE = "Save as a profile"
VIEW_TITLE = "View as INI"
VIEW_LINE = "Read-only. These are the lines this world’s settings make."
NO_PROFILES = "No saved profiles yet. Save one from New world, or import a file."
LIBRARY_TITLE = "Profiles on this PC"   # build26: picked under New world's "Use one of my lists"; managed here
FILE_LIMIT = 8 * 1024 ** 2


def read_file(path):
    """A Profile from a file on disk, or raises ImportProblem / OSError."""
    from pathlib import Path
    path = Path(path)
    if path.stat().st_size > FILE_LIMIT:
        raise profiles.ImportProblem("That file is too big for settings.")
    return profiles.read(path.name, path.read_bytes())


def choose_file(parent):
    """The file the player picks, or "" (Windows' own picker; nothing is read until they choose)."""
    path, _filter = QFileDialog.getOpenFileName(parent, IMPORT_TITLE, "", FILE_FILTER)
    return path


class UseSkip(QWidget):
    """Use | Skip for one group: two halves of one control; Use is lit while the group is kept."""

    toggled = Signal(bool)

    def __init__(self, kept=True):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.use = button("Use", lambda: self.set_kept(True), "secondary")
        self.skip = button("Skip", lambda: self.set_kept(False), "ghost")
        for half in (self.use, self.skip):
            half.setProperty("scale", "small")
            row.addWidget(half)
        self.kept = None
        self.set_kept(kept, quiet=True)

    def set_kept(self, kept, quiet=False):
        if kept == self.kept:
            return
        self.kept = kept
        self.use.setProperty("kind", "primary" if kept else "secondary")
        self.skip.setProperty("kind", "secondary" if not kept else "ghost")
        repolish(self.use)
        repolish(self.skip)
        if not quiet:
            self.toggled.emit(kept)


class GroupRow(QWidget):
    """One review group: its icon, title and summary, Use/Skip, and its values (folded under a click)."""

    def __init__(self, group, kept=True):
        super().__init__()
        self.group = group
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 6, 0, 6)
        column.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(IconTile(group.icon, 36), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.title = OneLine(group.title, "row-title")
        words.addWidget(self.title)
        self.summary = OneLine(group.summary, "small")
        words.addWidget(self.summary)
        top.addLayout(words, 1)
        self.more = button("Show", self.toggle, "ghost")
        self.more.setProperty("scale", "small")
        self.more.setAccessibleName(f"Show {group.title}’s values")
        top.addWidget(self.more, 0, Qt.AlignmentFlag.AlignVCenter)
        self.choice = UseSkip(kept)
        top.addWidget(self.choice, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(top)
        self.values = QWidget()
        lines = QVBoxLayout(self.values)
        lines.setContentsMargins(48, 0, 0, 0)
        lines.setSpacing(2)
        for row in group.rows[:60]:
            text = f"{row.label}: {row.value}" + (f"  (now {row.now})" if row.now and row.differs else "")
            item = label(("● " if row.changed and not group.key.startswith(("mods", "map")) else "") + text,
                         "small", wrap=True)
            lines.addWidget(item)
        if len(group.rows) > 60:
            lines.addWidget(label(f"and {len(group.rows) - 60} more", "small"))
        if group.note:
            lines.addWidget(label(group.note, "small", wrap=True))
        self.values.hide()
        column.addWidget(self.values)

    def toggle(self):
        """Show or hide the values with the shared fold motion (Reveal): the rows below glide both ways. A bare
        setVisible here made closing jump: the page settled over several passes, with stale pixels between."""
        motion = Reveal.of(self.values)
        shown = self.values.isHidden() or not motion.target
        motion.set_open(shown)
        self.more.setText("Hide" if shown else "Show")
        self.more.setAccessibleName(f"{'Hide' if shown else 'Show'} {self.group.title}’s values")


SECTIONS = (("Mods and order", ("map", "mods")), ("Gameplay", ("general:", "resources")),
            ("Mod settings", ("section:",)), ("Other lines", ("other",)))


class ReviewPanel(QWidget):
    """The one review (boards P05, P08, P09): a page of its own inside a flow, not a window. Every group of an
    import with Use or Skip, what was left out, and one line on what the world gets. The page that shows it
    owns Back and Use: ``changed`` says when the kept groups change, so it can relabel its Use button."""

    changed = Signal()

    def __init__(self, imported, current, features_available=False, only=None, note=""):
        """``only``: the group key prefixes this place can take (a world's Settings tab: settings only), with
        ``note`` saying where the rest goes."""
        super().__init__()
        self.imported = imported
        self.current = current
        self.features_available = features_available
        self.extra_note = note
        self.groups = [g for g in profiles.review(imported, current) if only is None or g.key.startswith(only)]
        self.rows = []
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        source = QHBoxLayout()
        source.setSpacing(12)
        source.addWidget(IconTile("Document", 36), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(OneLine(imported.source or "Pasted settings", "row-title"))
        words.addWidget(label(REVIEW_LINE, "small", wrap=True))
        source.addLayout(words, 1)
        column.addLayout(source)
        for title, prefixes in SECTIONS:
            groups = [g for g in self.groups if g.key.startswith(prefixes)]
            if not groups:
                continue
            column.addWidget(label(title.upper(), "eyebrow"))
            for index, group in enumerate(groups):
                if index:
                    column.addWidget(divider())
                row = GroupRow(group)
                row.choice.toggled.connect(lambda _on: self.update_words())
                self.rows.append(row)
                column.addWidget(row)
        notes = self.notes()
        if notes:
            column.addWidget(label("GOOD TO KNOW", "eyebrow"))
            for note in notes:
                column.addWidget(label(note, "small", wrap=True))
        self.words = label("", "small", wrap=True)
        column.addWidget(self.words)
        self.update_words()

    def notes(self):
        out = []
        left = sorted({what for what, _why in self.imported.left_out})
        if left:
            more = len(left) - 6
            out.append("Left out, the host PC keeps these: " + ", ".join(left[:6]) +
                       (f" and {more} more" if more > 0 else "") + ".")
        else:
            out.append("Nothing private was found in the files.")
        if self.extra_note:
            out.append(self.extra_note)
        return out

    def keep(self):
        return {row.group.key for row in self.rows if row.choice.kept}

    def use_text(self):
        kept = self.keep()
        return "Use everything" if len(kept) == len(self.rows) else "Use selected"

    def update_words(self):
        kept = self.keep()
        counts = profiles.apply(profiles.Profile(), self.imported, kept).counts()
        parts = []
        if counts["settings"]:
            parts.append(f"{counts['settings']} setting" + ("" if counts["settings"] == 1 else "s"))
        if counts["mods"]:
            parts.append(f"{counts['mods']} mod" + ("" if counts["mods"] == 1 else "s"))
        if "map" in kept and self.imported.map_id:
            parts.append("the map")
        held = counts["fields"] or counts["resources"] or counts["other"]
        line = "Uses " + " and ".join(parts) + "." if parts else "Nothing is used yet."
        if held and not self.features_available:
            line += " Mod settings, resource rates and other lines: " + profiles.GATED
        self.words.setText(line)
        self.changed.emit()


class PasteDialog(Dialog):
    def __init__(self, parent):
        super().__init__(parent, PASTE_TITLE, PASTE_HINT, confirm="Read", cancel="Cancel", header_icon="Copy")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("ActiveMods=839162288,1681125667\nXPMultiplier=2.0")
        self.text.setFixedHeight(180)
        self.text.setAccessibleName("Settings to paste")
        clip = QGuiApplication.clipboard().text() if QGuiApplication.clipboard() is not None else ""
        if clip and profiles.INI_LINE.search(clip[:200_000]) or profiles.workshop_ids(clip[:2000]):
            self.text.setPlainText(clip[:200_000])
        self.body.addWidget(self.text)


PC_LINE = "Saved on this PC. Export it to share it."
ACCOUNT_LINE = "Saved to My lists, under Mods. Share or publish it from there."


class SaveDialog(Dialog):
    """Name a profile and pick what it keeps: the mod list, the settings, or the whole world."""

    def __init__(self, parent, name="", line=PC_LINE):
        super().__init__(parent, SAVE_TITLE, line, confirm="Save", cancel="Cancel", header_icon="save")
        from ..components import line_edit
        self.name = line_edit("Profile name")
        self.name.setMaxLength(profiles.NAME_LIMIT)
        self.name.setText(name)
        self.name.setAccessibleName("Profile name")
        self.body.addWidget(self.name)
        self.kinds = {}
        row = QHBoxLayout()
        row.setSpacing(8)
        for kind, words in profiles.KINDS.items():
            choice = button(words, lambda _=False, k=kind: self.pick(k), "secondary")
            choice.setCheckable(True)
            self.kinds[kind] = choice
            row.addWidget(choice)
        row.addStretch(1)
        self.body.addLayout(row)
        self.kind_help = label("", "small", wrap=True)   # what the picked kind keeps, in one line
        self.body.addWidget(self.kind_help)
        self.kind = None
        self.pick("world")

    def pick(self, kind):
        from .mods_parts import KIND_HELP
        self.kind = kind
        self.kind_help.setText(KIND_HELP.get(kind, ""))
        for key, choice in self.kinds.items():
            choice.setChecked(key == kind)
            choice.setProperty("kind", "primary" if key == kind else "secondary")
            repolish(choice)


class ViewIniDialog(Dialog):
    WIDTH = 640
    MAX_WIDTH = 720

    def __init__(self, parent, profile):
        super().__init__(parent, VIEW_TITLE, VIEW_LINE, confirm="Close", cancel=None, header_icon="file")
        self.texts = {}
        for file_name in (profiles.GUS, profiles.GAME):
            self.body.addWidget(label(file_name, "row-title"))
            text = QPlainTextEdit()
            text.setReadOnly(True)
            text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # no focus ring before a click
            text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            text.setPlainText(profiles.ini_text(profile, file_name) or "; Nothing set here.")
            font = QFont("Consolas")
            font.setPixelSize(12)
            text.setFont(font)
            text.setFixedHeight(170)
            text.setAccessibleName(f"{file_name}, read-only")
            self.texts[file_name] = text
            self.body.addWidget(text)


class LibraryDialog(Dialog):
    """Saved profiles: Use one, export it, or delete it."""

    WIDTH = 560

    def __init__(self, parent, library, share=None):
        """``share(profile, name)``: Share puts a profile on sharever.app (Mods, My lists); no Share without it."""
        super().__init__(parent, LIBRARY_TITLE, "Profiles saved on this PC.", confirm="Close", cancel=None,
                         header_icon="save")
        self.library = library
        self.share = share
        self.chosen = None
        self.list = QVBoxLayout()
        self.list.setSpacing(0)
        self.body.addLayout(self.list)
        self.fill()

    def fill(self):
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        entries = self.library.entries()
        if not entries:
            self.list.addWidget(label(NO_PROFILES, "small", wrap=True))
        for index, (path, profile) in enumerate(entries):
            if index:
                self.list.addWidget(divider())
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 6, 0, 6)
            line.setSpacing(8)
            words = QVBoxLayout()
            words.setSpacing(1)
            words.addWidget(OneLine(profile.name or path.stem, "row-title"))
            counts = profile.counts()
            words.addWidget(OneLine(f"{profiles.KINDS[profile.kind]} · {counts['settings']} settings · "
                                    f"{counts['mods']} mods", "small"))
            line.addLayout(words, 1)
            use = button("Use", lambda _=False, p=profile: self.use(p), "primary")
            use.setProperty("scale", "small")
            line.addWidget(use)
            if self.share is not None:
                shared = button("Share", lambda _=False, p=profile, n=profile.name or path.stem: self.share(p, n),
                                "secondary", "share")
                shared.setProperty("scale", "small")
                shared.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                shared.setAccessibleName(f"Share {profile.name or path.stem} on sharever.app")
                line.addWidget(shared)
            export = button("Export…", lambda _=False, p=path: self.export(p), "secondary")
            export.setProperty("scale", "small")
            line.addWidget(export)
            delete = button("", lambda _=False, p=path, n=profile.name: self.delete(p, n), "ghost", "Close")
            delete.setAccessibleName(f"Delete {profile.name or path.stem}")
            line.addWidget(delete)
            self.list.addWidget(row)

    def use(self, profile):
        self.chosen = profile
        self.accept()

    def export(self, path):
        target, _filter = QFileDialog.getSaveFileName(self, "Export profile", path.name, "sharever world (*.sharever.world)")
        if target:
            import shutil
            shutil.copyfile(path, target)

    def delete(self, path, name):
        from ..components import confirm
        if confirm(self, f"Delete {name or 'this profile'}?", "It’s removed from this PC. Worlds made with it "
                   "keep their settings.", "Delete", destructive=True):
            self.library.delete(path)
            self.fill()


class ModFieldsDialog(Dialog):
    """One mod's settings as switches and numbers, from the descriptor. Saves into the profile only."""

    WIDTH = 560
    MAX_WIDTH = 640

    def __init__(self, parent, info, values, features_available=False):
        detail = "These values came with your profile. The mod’s own defaults aren’t known, so Connect doesn’t " \
                 "guess them."
        super().__init__(parent, info.name, detail, confirm="Save", cancel="Discard", header_icon="puzzle")
        self.info = info
        self.values = dict(values)
        self.controls = {}
        if not features_available:
            self.body.addWidget(label(profiles.GATED, "small", wrap=True))
        if info.in_game_note:
            self.body.addWidget(label(info.in_game_note, "small", wrap=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        box = QVBoxLayout(inner)
        box.setContentsMargins(0, 0, 8, 0)
        box.setSpacing(0)
        for index, field in enumerate(info.fields):
            if index:
                box.addWidget(divider())
            row = QHBoxLayout()
            row.setContentsMargins(0, 6, 0, 6)
            words = QVBoxLayout()
            words.setSpacing(1)
            words.addWidget(label(field.label, "row-title", wrap=True))
            if field.hint:
                words.addWidget(label(field.hint, "small", wrap=True))
            row.addLayout(words, 1)
            text = self.values.get(field.key)
            if field.type == "bool":
                control = Toggle(field.label)
                control.setChecked(profiles.switch_shows(field, text) if text is not None else self._start(field))
            else:
                control = QSpinBox()
                control.setLocale(NUMBERS)
                control.setGroupSeparatorShown(False)
                control.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # no focus ring before a click
                control.setFixedWidth(120)
                control.setRange(field.low, 2_000_000_000)
                control.setValue(int(float(text)) if text not in (None, "") else int(field.default or 0))
                control.setAccessibleName(field.label)
                if field.unit == "seconds":
                    control.setSuffix(" s")
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            self.controls[field.key] = control
            holder = QWidget()
            holder.setLayout(row)
            box.addWidget(holder)
        box.addStretch(1)
        scroll.setWidget(inner)
        scroll.setMinimumHeight(min(420, 64 * len(info.fields) + 20))
        self.body.addWidget(scroll)

    def result_values(self):
        """{key: text} for every field, an existing line in its own form (only lines the player touched or
        that were there change; untouched new fields stay absent)."""
        out = dict(self.values)
        for field in self.info.fields:
            control = self.controls[field.key]
            old = self.values.get(field.key)
            value = control.isChecked() if field.type == "bool" else control.value()
            new = profiles.written(field, value, old)
            if old is None and new == profiles.written(field, self._start(field)):
                continue   # never write a default the player didn't set
            out[field.key] = new
        return out

    def _start(self, field):
        if field.type == "bool":
            return (not field.default) if field.invert and field.default is not None else bool(field.default)
        return int(field.default or 0)
