"""Profiles on screen (plan M1, 20 Dec): import, the one review screen, the library and mod settings.

Everything here works on ark_profiles.Profile; New world turns its draft into one and back (create_world). The
dialogs never write a world themselves: they return what the player chose, and the draft takes it, with Undo.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from .. import ark_profiles as profiles
from .mod_form import ModFieldsDialog   # noqa: F401 - one mod's settings, opened from here too
from ..components import MEDIUM, Dialog, IconTile, OneLine, Reveal, button, divider, label, repolish

IMPORT_TITLE = "Import settings"
IMPORT_LINE = "Drop or pick a ZIP, Game.ini, GameUserSettings.ini or a sharever world file."
PASTE_TITLE = "Paste settings"
PASTE_HINT = "Paste INI lines, an ActiveMods line, or Workshop IDs and links."
REVIEW_TITLE = "Review import"
FILE_FILTER = "Settings (*.zip *.ini *.json *.sharever.world *.txt);;All files (*)"
NO_PROFILES = "No profiles on this PC any more. Your lists are under Mods."
LIBRARY_TITLE = "Profiles on this PC"   # managed here; picked only in New world's "Start from one of your lists"
LIBRARY_LINE = "To use one, pick it in New world."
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


def choose_files(parent):
    """[path] of the ZIP or INI files the player picks together (a server's two INI files are one import)."""
    paths, _filter = QFileDialog.getOpenFileNames(parent, IMPORT_TITLE, "", FILE_FILTER)
    return list(paths)


def clipboard_settings():
    """The clipboard's text when it looks like settings or Workshop mods, else "" (never anything else he copied)."""
    clipboard = QGuiApplication.clipboard()
    text = clipboard.text()[:200_000] if clipboard is not None else ""
    return text if profiles.INI_LINE.search(text) or profiles.workshop_ids(text[:2000]) else ""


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
            text = (f"{row.value} {row.label}" if group.key == "mods" else f"{row.label}: {row.value}") + (f"  (now {row.now})" if row.now and row.differs else "")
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
        super().__init__(parent, PASTE_TITLE, confirm="Read", cancel="Cancel", header_icon="Copy", why=PASTE_HINT)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("ActiveMods=839162288,1681125667\nXPMultiplier=2.0")
        self.text.setFixedHeight(180)
        self.text.setAccessibleName("Settings to paste")
        self.text.setPlainText(clipboard_settings())
        self.body.addWidget(self.text)


class LibraryDialog(Dialog):
    """The profiles saved on this PC: share, export or delete one. No Use (build27): New world's card is the one
    place to pick from."""

    WIDTH = MEDIUM

    def __init__(self, parent, library, share=None):
        """``share(profile, name)``: Share puts a profile on sharever.app (Mods, My lists); no Share without it."""
        super().__init__(parent, LIBRARY_TITLE, confirm="Close", cancel=None, header_icon="save", why=LIBRARY_LINE)
        self.library = library
        self.share = share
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
            words.addWidget(label(profile.name or path.stem, "row-title", wrap=True))
            counts = profile.counts()
            words.addWidget(OneLine(f"{profiles.KINDS[profile.kind]} · {counts['settings']} settings · "
                                    f"{counts['mods']} mods", "small"))
            line.addLayout(words, 1)
            if self.share is not None:
                shared = button("Share", lambda _=False, p=profile, n=profile.name or path.stem: self.share(p, n),
                                "secondary", "share")
                shared.setProperty("scale", "small")
                shared.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                shared.setAccessibleName(f"Share {profile.name or path.stem} on Sharever")
                line.addWidget(shared)
            export = button("Export…", lambda _=False, p=path: self.export(p), "secondary")
            export.setProperty("scale", "small")
            line.addWidget(export)
            delete = button("Delete", lambda _=False, p=path, n=profile.name: self.delete(p, n), "ghost", "trash")
            delete.setProperty("scale", "small")
            delete.setAccessibleName(f"Delete {profile.name or path.stem}")
            line.addWidget(delete)
            self.list.addWidget(row)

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
