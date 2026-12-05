"""Worlds: every world kept on this PC, with one clear action each."""

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..components import Dialog, Pill, Toggle, button, card, confirm, divider, icon, label, row
from ..pages import header, page
from .common import HOSTING, SETTINGS, map_badge
from .network import CrewWorldsCard
from .state import ago, first_start_text, map_name, size_text

REASONS = {
    "manual": "Saved by you",
    "automatic": "Automatic",
    "autosave": "ARK autosave",
    "pre-stop": "When the world stopped",
    "pre-restore": "Before a restore",
}


def backup_time(snapshot):
    """Epoch seconds from a snapshot's UTC "created_at", or None."""
    try:
        return datetime.fromisoformat(snapshot.created_at.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


class BackupsDialog(Dialog):
    """Verified copies of one world's saves, newest first, each with Restore."""

    def __init__(self, parent, ctx, world):
        super().__init__(parent, f"Backups of {world.title}",
                         "Verified copies Connect keeps of this world’s saves.", confirm="Close", cancel=None)
        self.ctx = ctx
        self.world = world
        self.setMinimumWidth(520)
        self.restores = []
        hosting = ctx.hosting
        reason = self.blocked_reason()
        items = hosting.snapshots(world.key) if hosting is not None else []
        listing = QFrame()
        listing.setObjectName("card")
        rows = QVBoxLayout(listing)
        rows.setContentsMargins(14, 6, 14, 6)
        rows.setSpacing(0)
        for index, item in enumerate(items[:30]):
            if index:
                rows.addWidget(divider())
            line = QWidget()
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 9, 0, 9)
            layout.setSpacing(12)
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(ago(backup_time(item)) if backup_time(item) else f"Backup #{item.seq}", "row-title"))
            words.addWidget(label(f"{REASONS.get(item.reason, 'Backup')} · {size_text(item.size_bytes)}", "small"))
            layout.addLayout(words, 1)
            restore = button("Restore", lambda checked=False, seq=item.seq: self.restore(seq), "secondary")
            restore.setAccessibleName(f"Restore backup {item.seq}")
            restore.setEnabled(not reason)
            restore.setToolTip(reason or "Put this copy back. Your current world is backed up first.")
            self.restores.append(restore)
            layout.addWidget(restore)
            rows.addWidget(line)
        if not items:
            rows.addWidget(label("No backups yet. Connect keeps one each time the world is saved.", "small", wrap=True))
        self.body.addWidget(listing)
        self.reason = label(reason, "small", wrap=True)
        self.reason.setVisible(bool(reason and items))
        self.body.addWidget(self.reason)

    def blocked_reason(self):
        hosting = self.ctx.hosting
        if hosting is None:
            return "Backups aren’t available in this build."
        if hosting.busy:
            return "Connect is finishing another step."
        active = hosting.active()
        if active is None:
            return "Connect is still checking whether a world is running."
        if active:
            return "Stop the world first. Backups can’t be restored while a world runs."
        return ""

    def restore(self, seq):
        if self.blocked_reason():
            return
        if not confirm(self, "Restore this backup?",
                       "Your current world will be backed up first, so you can undo this.", "Restore"):
            return
        if self.ctx.hosting.restore(self.world.key, seq):
            self.ctx.toast("Restoring the backup", "Your current world is backed up first.", "info")
            self.accept()


class NewWorldDialog(Dialog):
    def __init__(self, parent, hosting, preparation):
        super().__init__(parent, "Start a new world",
                         "Your world runs on this PC and its saves stay here. "
                         "Windows may ask once to allow the firewall rules for it.",
                         confirm="Start world")
        self.maps = QComboBox()
        self.maps.setAccessibleName("Map")
        for key in hosting.engine.available_maps(preparation.jobs.root):
            self.maps.addItem(map_name(key), key)
        map_label = label("Map", "row-title")
        map_label.setBuddy(self.maps)
        self.body.addWidget(map_label)
        self.body.addWidget(self.maps)
        self.sharing = Toggle("Allow Steam Family Sharing")
        self.sharing.setChecked(preparation.jobs.allow_steam_family_sharing)
        self.sharing.setToolTip("Lets players who borrow ARK through Steam Family Sharing join this world")
        text = label("Allow Steam Family Sharing", "row-title")
        text.setBuddy(self.sharing)
        self.body.addLayout(row(text, None, self.sharing))
        first = first_start_text(hosting, preparation.jobs.root)
        if first:
            self.body.addWidget(label(first + ". Later starts are usually quicker.", "small", wrap=True))
        self.confirm_button.setEnabled(self.maps.count() > 0)
        if not self.maps.count():
            self.detail.setText("No maps are available yet. Download the server files first.")


class WorldsView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, _, actions = header(layout, "Worlds", "Your worlds on this PC. Their saves stay right here.")
        web = button("Website", lambda: ctx.open_web("/app/worlds"), "ghost", "External")
        web.setToolTip("Create and edit worlds on sharever.app")
        actions.addWidget(web)
        self.new = button("New world", self.new_world, "primary", "Plus")
        actions.addWidget(self.new)

        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        layout.addWidget(self.problem)

        self.list_card, self.list_layout = card(spacing=0, margins=(0, 0, 0, 0))
        layout.addWidget(self.list_card)

        self.empty, empty_layout = card(spacing=8, margins=(26, 26, 26, 26))
        mark = label("", "body")
        mark.setPixmap(icon("Worlds", "accent", 26).pixmap(26, 26))
        empty_layout.addWidget(mark)
        empty_layout.addWidget(label("No worlds yet", "section"))
        self.empty_text = label("", "muted", wrap=True)
        empty_layout.addWidget(self.empty_text)
        layout.addWidget(self.empty)

        self.friends = None
        if ctx.hosting is not None:
            self.friends = CrewWorldsCard(ctx, "Friends’ worlds")
            layout.addWidget(self.friends)

        self.files, files_layout = card(spacing=0, margins=(18, 14, 18, 14))
        files_row = QHBoxLayout()
        files_row.setSpacing(12)
        storage_icon = label("", "body")
        storage_icon.setPixmap(icon("Storage", "secondary", 18).pixmap(18, 18))
        files_row.addWidget(storage_icon)
        self.files_text = label("", "muted", wrap=True)
        files_row.addWidget(self.files_text, 1)
        self.files_action = button("Get this PC ready", lambda: ctx.open_view(HOSTING), "secondary")
        files_row.addWidget(self.files_action)
        files_row.addWidget(button("Storage settings", lambda: ctx.open_view(SETTINGS), "link"))
        files_layout.addLayout(files_row)
        layout.addWidget(self.files)

        note = label("Worlds you start from sharever.app run on this PC automatically while it is linked.",
                     "small", wrap=True)
        layout.addWidget(note)
        layout.addStretch()

        self.signature = None
        if ctx.hosting is not None:
            ctx.hosting.changed.connect(self.refresh)
            ctx.hosting.completed.connect(self.completed)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
        self.refresh()

    def completed(self, worlds, error, action):
        self.problem.setText(error)
        self.problem.setVisible(bool(error))

    def blocked_reason(self):
        ctx = self.ctx
        if ctx.hosting is None or ctx.preparation is None:
            return "Hosting isn’t available in this build."
        if ctx.preparation.busy:
            return "Wait for the server files to finish downloading."
        if not ctx.preparation.ready:
            return "Download the server files first."
        if ctx.hosting.busy:
            return "Connect is finishing another step."
        active = ctx.hosting.active()
        if active is None:
            return "Connect is still checking whether a world is running."
        if active:
            return "Stop the running world first. One world can run at a time."
        return ""

    def new_world(self):
        ctx = self.ctx
        reason = self.blocked_reason()
        if reason:
            if ctx.preparation is not None and not ctx.preparation.ready:
                ctx.open_view(HOSTING)
            return
        chooser = NewWorldDialog(self.window(), ctx.hosting, ctx.preparation)
        if chooser.exec() == Dialog.DialogCode.Accepted and chooser.maps.currentData():
            self.problem.hide()
            if ctx.hosting.start(None, chooser.maps.currentData(),
                                 allow_steam_family_sharing=chooser.sharing.isChecked()):
                ctx.open_view(HOSTING)

    def host(self, world):
        ctx = self.ctx
        if self.blocked_reason():
            return
        self.problem.hide()
        if ctx.hosting.start(world.key, None, allow_steam_family_sharing=world.allow_steam_family_sharing):
            ctx.open_view(HOSTING)

    def refresh(self, *_):
        ctx = self.ctx
        hosting = ctx.hosting
        worlds = tuple(hosting.worlds) if hosting is not None else ()
        evidence = hosting.evidence if hosting is not None else None
        current = evidence.world if evidence is not None and evidence.process_running else None
        reason = self.blocked_reason()
        signature = (tuple((w.key, w.title, w.map, w.has_verified_save, w.allow_steam_family_sharing) for w in worlds),
                     current, evidence.phase if evidence else None, reason)
        prep = ctx.preparation
        self.new.setEnabled(hosting is not None and (not reason or (prep is not None and not prep.ready)))
        self.new.setToolTip(reason or "Start a fresh world on this PC")
        if prep is not None:
            if prep.busy:
                self.files_text.setText("Downloading ARK server files…")
                self.files_action.setText("View progress")
            elif prep.ready:
                self.files_text.setText("ARK server files are ready on this PC.")
                self.files_action.setVisible(False)
            else:
                self.files_text.setText("To host a world, download the ARK server files once (about 40 GB free space).")
                self.files_action.setText("Get this PC ready")
            self.files_action.setVisible(not prep.ready or prep.busy)
        else:
            self.files.hide()
        self.empty_text.setText(
            "Create one here or on the website. It shows up here once this PC hosts it."
            if prep is None or prep.ready else
            "Download the server files first. Then start a world and invite your crew.")
        if self.friends is not None:
            self.friends.refresh()
        self.list_card.setVisible(bool(worlds))
        self.empty.setVisible(not worlds)
        if signature == self.signature:
            return
        self.signature = signature
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        word = ctx.view.status()[:2] if ctx.view is not None else ("Stopped", "neutral")
        for index, world in enumerate(worlds):
            if index:
                self.list_layout.addWidget(divider())
            self.list_layout.addWidget(self.world_row(world, world.key == current, word, reason))

    def world_row(self, world, is_current, word, reason):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        layout.addWidget(map_badge(world.map, 44))
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(world.title, "row-title"))
        details = [map_name(world.map), "Verified save" if world.has_verified_save else "Not saved yet"]
        if world.allow_steam_family_sharing:
            details.append("Family Sharing on")
        words.addWidget(label(" · ".join(details), "small"))
        layout.addLayout(words, 1)
        if is_current:
            layout.addWidget(Pill(*word), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Open", lambda: self.ctx.open_view(HOSTING), "secondary")
            action.setToolTip("See who’s playing, saves and server details")
        else:
            layout.addWidget(Pill("Stopped", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Host", lambda checked=False, w=world: self.host(w), "primary", "Play")
            action.setEnabled(not reason)
            action.setToolTip(reason or f"Start {world.title} on this PC")
        action.setAccessibleName(f"{action.text()} {world.title}")
        action.setMinimumWidth(96)
        backups = button("Backups…", lambda checked=False, w=world: self.show_backups(w), "ghost")
        backups.setAccessibleName(f"Backups of {world.title}")
        backups.setToolTip("See and restore verified copies of this world")
        layout.addWidget(backups)
        layout.addWidget(action)
        return line

    def show_backups(self, world):
        BackupsDialog(self.window(), self.ctx, world).exec()
