"""ARK mods on this PC: the line under a friend's world, the check before Join, and Settings → ARK mods."""

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..client_mods import BY_CONNECT, BY_GAME, BY_STEAM
from ..client_mods_qt import SERVER, count_text, server_offer, server_status, size_text
from ..components import Dialog, Meter, SettingRow, button, hint, label, set_shown

MODS_TIP = ("ARK needs the same mods as the world. If they’re missing, ARK downloads them when you join, which can "
            "take a long time or fail. Connect can download them before you join. It gets them from the Steam "
            "Workshop and puts them in ARK’s Mods folder. It never does this while ARK is open. How fast they "
            "download depends on Steam: the speed you see is what Steam sends.")
SERVER_TIP = ("This PC hosts this world. Its server needs the same mods, and the first Start downloads them, "
              "which can take a while. Get ready now downloads them ahead, into the ARK server files on this PC. "
              "Nothing starts and nothing changes in the world: the mods are only used when you press Start. "
              "They come from Steam, so how fast they download depends on Steam.")
NO_ARK = "ARK: Survival Evolved wasn’t found on this PC, so there’s no Mods folder yet."
FOLDER_TIP = "Opens ARK’s Mods folder (ShooterGame\\Content\\Mods) in File Explorer."
STATE_WORDS = {"ready": "on this PC", "update": "update available", "missing": "not on this PC yet"}
SOURCE_WORDS = {BY_CONNECT: "Added by Connect", BY_STEAM: "From your Steam subscriptions", BY_GAME: "comes with ARK"}


class ModsLine(QWidget):
    """Under a friend's world: "3 mods ready ✓", the Download now / Later offer, or the progress bar."""

    def __init__(self, ctx, world_id, name):
        super().__init__()
        self.ctx, self.world_id, self.name = ctx, world_id, name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        self.status = label("", "small", wrap=True)
        layout.addWidget(self.status)
        self.offer = label("", "muted", wrap=True)
        layout.addWidget(self.offer)
        self.meter = Meter(warn_above=None)
        layout.addWidget(self.meter)
        self.error = label("", "error", wrap=True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.download = button("Download now", self.start, "secondary", "Download")
        self.download.setAccessibleName(f"Download the mods for {name}")
        self.later = button("Later", self.dismiss, "ghost")
        self.later.setToolTip("Hide this for now. You can still download the mods from here before you join.")
        self.stop = button("Cancel", self.cancel, "ghost")
        self.stop.setToolTip("Stop the download. Mods that already finished stay on this PC.")
        for widget in (self.download, self.later, self.stop):
            actions.addWidget(widget)
        self.tip = hint(MODS_TIP)
        actions.addWidget(self.tip)
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def start(self):
        model = self.model()
        if model is not None:
            model.download(self.world_id)

    def dismiss(self):
        model = self.model()
        if model is not None:
            model.later(self.world_id)

    def cancel(self):
        model = self.model()
        if model is not None:
            model.cancel()

    def refresh(self):
        model = self.model()
        mods = model.world(self.world_id) if model is not None else None
        set_shown(self, mods is not None)
        if mods is None:
            return
        busy = mods.job is not None
        queued = model.queued(self.world_id)
        offer = model.should_offer(self.world_id) and not mods.error
        self.status.setText("Waiting for the other download to finish…" if queued else mods.status())
        self.status.setProperty("role", "small")
        self.offer.setText(mods.offer(self.name) if offer else "")
        self.offer.setVisible(offer)
        self.meter.setVisible(busy)
        self.meter.set_value(mods.job.fraction if busy else None)
        self.error.setText(mods.error)
        self.error.setVisible(bool(mods.error) and not busy)
        needed = bool(mods.needed)
        self.download.setVisible(needed and not busy and not queued)
        self.download.setText("Try again" if mods.error else "Download now")
        self.later.setVisible(offer)
        self.stop.setVisible(busy or queued)
        self.tip.setVisible(needed or busy or queued)
        self.status.setToolTip("\n".join(f"{item.title or 'Workshop item ' + item.id}: {STATE_WORDS[item.state]}"
                                         for item in mods.states))
        self.setAccessibleName(f"Mods for {self.name}: {self.status.text()}")


class ServerLine(QWidget):
    """Under a world this PC hosts: get the server's mods (and server files) before the first Start."""

    def __init__(self, ctx, world_id, name):
        super().__init__()
        self.ctx, self.world_id, self.name = ctx, world_id, name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        self.status = label("", "small", wrap=True)
        layout.addWidget(self.status)
        self.offer = label("", "muted", wrap=True)
        layout.addWidget(self.offer)
        self.meter = Meter(warn_above=None)
        layout.addWidget(self.meter)
        self.error = label("", "error", wrap=True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.ready = button("Get ready now", self.start, "secondary", "Download")
        self.ready.setAccessibleName(f"Get the server ready for {name}")
        self.later = button("Later", self.dismiss, "ghost")
        self.later.setToolTip("Hide this for now. Start still downloads what’s missing.")
        self.stop = button("Cancel", self.cancel, "ghost")
        self.stop.setToolTip("Stop the download. Mods that already finished stay on this PC.")
        self.tip = hint(SERVER_TIP)
        for widget in (self.ready, self.later, self.stop, self.tip):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def start(self):
        model = self.model()
        if model is None:
            return
        if not model.server_files_ready():
            from .common import HOSTING
            self.ctx.open_view(HOSTING)   # the server files come first; the mods are offered right after
            return
        model.download(self.world_id, SERVER)

    def dismiss(self):
        model = self.model()
        if model is not None:
            model.later(self.world_id, SERVER)

    def cancel(self):
        model = self.model()
        if model is not None:
            model.cancel()

    def refresh(self):
        model = self.model()
        mods = model.server(self.world_id) if model is not None else None
        set_shown(self, mods is not None)
        if mods is None:
            return
        busy = mods.job is not None
        queued = model.queued(self.world_id, SERVER)
        files = model.server_files_ready()
        offer = model.should_offer(self.world_id, SERVER)
        self.status.setText("Waiting for the other download to finish…" if queued else server_status(mods))
        self.offer.setText(server_offer(mods, files) if offer else "")
        self.offer.setVisible(offer)
        self.meter.setVisible(busy)
        self.meter.set_value(mods.job.fraction if busy else None)
        self.error.setText(mods.error)
        self.error.setVisible(bool(mods.error) and not busy)
        needed = bool(mods.needed)
        self.ready.setVisible(needed and not busy and not queued)
        self.ready.setText("Try again" if mods.error else "Get ready now")
        self.later.setVisible(offer)
        self.stop.setVisible(busy or queued)
        self.tip.setVisible(needed or busy or queued)
        self.setAccessibleName(f"Server for {self.name}: {self.status.text()}")


def check_before_join(ctx, world_id, name, parent):
    """True when Join may go ahead. When mods are missing or downloading, ask first."""
    model = getattr(ctx, "client_mods", None)
    mods = model.world(world_id) if model is not None else None
    if mods is None or not mods.needed:
        return True
    if mods.job is not None:
        box = Dialog(parent, "The mods are still downloading",
                     f"{mods.status()}. If you join now, ARK downloads the rest itself, which can take a long time "
                     "or fail. You can join as soon as the download finishes.", confirm="Join anyway", cancel="Wait")
        return box.exec() == Dialog.DialogCode.Accepted
    size = size_text(mods.size)
    what = count_text(len(mods.needed)) + (f" ({size})" if size else "")
    box = Dialog(parent, f"{name} needs {what} you don’t have yet",
                 "If you join now, ARK downloads them when you connect, which can take a long time or fail. "
                 "Connect can download them first. Then press Join again.",
                 confirm="Download first", cancel="Join anyway")
    if box.exec() == Dialog.DialogCode.Accepted:
        model.download(world_id)
        return False
    return True


class ModsSection:
    """Settings → ARK mods: what's in ARK's Mods folder, its size, which world uses it, and the folder."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.summary = SettingRow("Mods on this PC", "Looking at ARK’s Mods folder…")
        self.open_button = button("Open mods folder", self.open, "ghost", "Folder")
        self.open_button.setToolTip(FOLDER_TIP)
        self.summary.add(self.open_button)
        self.summary.add(hint(MODS_TIP))
        self.list = QWidget()
        self.list_layout = QVBoxLayout(self.list)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        self.rows = [self.summary, self.list]
        self.shown = None
        model = self.model()
        if model is not None:
            model.changed.connect(self.refresh)

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def open(self):
        model = self.model()
        if model is None or not model.open_folder():
            self.summary.detail.setText(NO_ARK)

    def load(self):
        """Read the folder again (sizes take a moment). Called when Settings opens."""
        model = self.model()
        if model is not None:
            model.read_inventory()

    def refresh(self):
        model = self.model()
        if model is None:
            self.summary.detail.setText("Mods aren’t available in this build.")
            self.open_button.setEnabled(False)
            return
        items = model.inventory
        if items is None:
            return
        if model.folder() is None:
            self.summary.detail.setText(NO_ARK)
            self.open_button.setEnabled(False)
        else:
            total = sum(size for _, size, _ in items)
            self.summary.detail.setText(f"{count_text(len(items))} · {size_text(total) or '0 MB'} on disk" if items
                                        else "No mods yet. Mods a friend’s world needs appear here once downloaded.")
            self.open_button.setEnabled(True)
        lines = tuple((number, size, source, model.title(number), tuple(model.used_by(number)))
                      for number, size, source in items)
        if lines == self.shown:
            return
        self.shown = lines
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for number, size, source, title, used in lines[:200]:
            if source == BY_GAME:   # part of ARK: its name and where it comes from say it all
                row = SettingRow(f"{title} · {SOURCE_WORDS[BY_GAME]}", size_text(size) or "0 MB")
                row.setAccessibleName(f"Mod {title}, comes with ARK")
                self.list_layout.addWidget(row)
                continue
            parts = [size_text(size) or "0 MB", SOURCE_WORDS.get(source, "Added outside Connect")]
            parts.append(("Used by " + ", ".join(used[:3])) if used else "Not used by your worlds")
            row = SettingRow(title or f"Workshop item {number}", " · ".join(parts))
            row.setAccessibleName(f"Mod {title or number}")
            self.list_layout.addWidget(row)
