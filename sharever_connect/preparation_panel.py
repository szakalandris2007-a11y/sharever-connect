"""Local discovery and explicit hosting preparation on the Worlds page."""

import json
import logging
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QMessageBox, QProgressBar

from .components import Toggle, button, dialog, label
from .game_discovery import discover
from .pages import surface
from .preparation_io import PrepareError, check_cancel, trouble
from .storage_move import Note
from .server_preparation import (GIB, MIN_FREE, Progress, lock_policy, prepare_server, seed_source,
                                 windows_supported)


log = logging.getLogger("sharever_connect.preparation")
CLOSE_WAIT = 20   # seconds
EARLIER_KEPT = 8  # server folders used before the one in use that Settings' file remembers
FILE_LIMIT = 16_384   # bytes of Settings' file that are read back: a longer one would be taken for none at all


def remembered(earlier, before, now):
    """``earlier`` with the folder used ``before`` put first, when the one in use ``now`` is another. Each folder
    once, never the one in use, the newest EARLIER_KEPT."""
    folders = ([Path(before)] if before is not None else []) + [Path(folder) for folder in earlier]
    kept = []
    for folder in folders:
        if folder != Path(now) and folder not in kept:
            kept.append(folder)
    return kept[:EARLIER_KEPT]


class PreparationJobs(QObject):
    discovered = Signal(int, object)
    updated = Signal(object)
    finished = Signal(object, str)
    stored = Signal(bool, str)   # the server folder was moved, or its server files deleted: (done, words)
    availability_changed = Signal()

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.settings_path = paths.state / "game-folders.json"
        self.move_note = Note(paths.state / "storage-move.json")
        self.root = self.default_root = paths.root / "hosting"
        self.manual = []
        # The server folders used before this one, newest first (0.5.8): worlds deleted while one of them was in use
        # keep their backups there, and Recently deleted still lists them. Only names: nothing in them is touched.
        self.earlier = []
        # On by default: many players borrow ARK through Steam Family Sharing, and without it
        # ARK refuses them with "Shared accounts can not play on this server". Can be turned off.
        self.allow_steam_family_sharing = True
        self.inventory = None
        self.busy = False
        self.checking = False  # the job is Check server files, not a first download
        self.dropped = False   # the last download stopped because Steam's connection dropped: resume after a wake
        self.can_prepare = lambda: True
        self.closed = False
        self.generation = 0
        self.cancel = threading.Event()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-prep")
        try:
            with self.settings_path.open("rb") as source:
                data = source.read(FILE_LIMIT + 1)
            if len(data) <= FILE_LIMIT:
                settings = json.loads(data)
                if isinstance(settings, dict) and settings.get("version") in (1, 2):
                    manual = settings.get("manual", [])
                    if isinstance(manual, list):
                        self.manual = [Path(p) for p in manual[:16] if isinstance(p, str) and Path(p).is_absolute()]
                    root = settings.get("hosting")
                    if isinstance(root, str) and Path(root).is_absolute():
                        self.root = Path(root)
                    earlier = settings.get("earlier", [])   # a file of 0.5.7 has none
                    if isinstance(earlier, list):
                        self.earlier = remembered([Path(p) for p in earlier[:EARLIER_KEPT]
                                                   if isinstance(p, str) and Path(p).is_absolute()], None, self.root)
                    # Version 1 always stored the old off-by-default value, so only a version 2 choice counts.
                    if settings.get("version") == 2:
                        self.allow_steam_family_sharing = settings.get("allowSteamFamilySharing") is not False
        except (OSError, ValueError):
            pass
        self.kept_root = self.root   # the server folder as the file has it: what a change of it leaves behind

    def save_paths(self):
        """Write Settings' folders. A server folder that is another one than at the last write leaves the one before in
        ``earlier``, whoever changed it (Settings, the download question, a move)."""
        self.earlier = remembered(self.earlier, getattr(self, "kept_root", None), self.root)
        settings = {"version": 2, "manual": [str(path) for path in self.manual], "hosting": str(self.root),
                    "allowSteamFamilySharing": self.allow_steam_family_sharing,
                    "earlier": [str(path) for path in self.earlier]}
        while settings["earlier"] and len(json.dumps(settings).encode("utf-8")) > FILE_LIMIT:
            settings["earlier"].pop()   # very long paths: the oldest name goes, never the whole file
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.settings_path.parent, delete=False, mode="w", encoding="utf-8") as file:
                temporary = Path(file.name)
                json.dump(settings, file)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.settings_path)
            self.kept_root = self.root
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def deleted_roots(self):
        """The folders Recently deleted looks in besides the worlds' own: the one in use, the ones used before, and
        the one Connect starts with. Looked at, never written to."""
        return [self.root, *self.earlier, self.default_root]

    def refresh(self, quiet=False):
        """Look for the games on this PC. ``quiet``: what is known stays shown until the answer is there."""
        if self.closed or self.busy:
            return
        self.generation += 1
        request = self.generation
        if not quiet:
            self.inventory = None
        root, manual = self.root, tuple(self.manual)

        def find():
            try:
                self.discovered.emit(request, discover(managed=root, manual=manual))
            except (OSError, ValueError, RuntimeError):
                self.discovered.emit(request, None)

        self.worker.submit(find)

    def resume_after_wake(self):
        """The PC woke up: a download that stopped because Steam's connection dropped goes on by itself."""
        if self.dropped and not self.busy:
            self.dropped = False
            if getattr(self, "checking", False):
                self.start(check=True)
            else:
                self.start()
            return self.busy
        return False

    def start(self, check=False):
        """Download the server files, or with ``check`` have Steam check and update the ones that are here:
        that never touches a world, a save or ARK's settings."""
        if self.closed or self.busy or self.inventory is None or not self.can_prepare():
            return
        self.busy, self.checking = True, check
        self.availability_changed.emit()
        self.cancel.clear()
        root, inventory, protected = self.root, self.inventory, self.protected()
        allow_steam_family_sharing = None if check else self.allow_steam_family_sharing

        def run():
            try:
                # A mod download that uses the folder is waited for (and said), not a failure.
                # Said on the page, with Cancel beside it: it may take as long as that download does.
                with lock_policy("the check of the server files" if check else "the server files’ download", wait=True,
                                 timeout=float("inf"),
                                 cancel=lambda: check_cancel(self.cancel),
                                 report=lambda words: self.updated.emit(Progress(words))):
                    result = prepare_server(root, protected=protected,
                                            allow_steam_family_sharing=allow_steam_family_sharing, cancel=self.cancel,
                                            report=self.updated.emit, seed=seed_source(inventory))
            except PrepareError as error:
                self.dropped = getattr(error, "kind", None) in ("network", "steam")
                self.finished.emit(None, str(error))
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                log.warning("The server files couldn't be %s (%s)", "checked" if check else "downloaded",
                            type(error).__name__, exc_info=(type(error), error, error.__traceback__))
                self.finished.emit(None, trouble(error, "Connect couldn’t check the server files." if check else
                                                 "The server files didn’t download."))
            else:
                self.dropped = False
                self.finished.emit(result, "")

        self.running = self.worker.submit(run)

    def protected(self):
        """Folders Connect never puts server files into: Steam's, and every game and server that isn't its own."""
        owned = {self.root / "server", self.root / "steamcmd"}
        return (*self.inventory.steam_roots, *self.inventory.libraries,
                *(item.root for item in self.inventory.installations
                  if item.root not in owned or item.kind not in ("Sharever-managed server", "tool")))

    def close(self):
        self.closed = True
        self.cancel.set()
        # Downloads stop at the cancel within seconds; a Microsoft setup is left to finish on its own. Closing
        # never waits longer than CLOSE_WAIT for either (the window used to freeze while one ran).
        self.worker.shutdown(wait=False, cancel_futures=True)
        running = getattr(self, "running", None)
        if running is not None:
            from concurrent.futures import wait as wait_for
            if wait_for([running], timeout=CLOSE_WAIT).not_done:
                log.warning("Closing while a preparation step still runs (code P02)")


def preparation_panel(jobs, parent):
    panel, layout = surface()
    layout.addWidget(label("On this PC", "section"))
    inventory_text = label("Checking Steam and your game folders…", "muted", wrap=True)
    layout.addWidget(inventory_text)
    result_text = label("", "row-title", wrap=True)
    result_text.hide()
    layout.addWidget(result_text)
    progress = QProgressBar()
    progress.setAccessibleName("ARK server preparation progress")
    progress.hide()
    layout.addWidget(progress)
    actions = QHBoxLayout()
    layout.addLayout(actions)
    details_group, details_layout = surface()
    paths = label("", "small", wrap=True)
    details_layout.addWidget(paths)
    sharing = Toggle("Allow Steam Family Sharing")
    sharing.setChecked(jobs.allow_steam_family_sharing)
    sharing.setToolTip("Apply this setting to the managed ARK SE server when you prepare its files.")
    sharing_row = QHBoxLayout()
    sharing_label = label("Allow Steam Family Sharing", "row-title", wrap=True)
    sharing_label.setBuddy(sharing)
    sharing_row.addWidget(sharing_label, 1)
    sharing_row.addWidget(sharing)
    details_layout.addLayout(sharing_row)
    selection = QHBoxLayout()
    details_layout.addLayout(selection)
    details_group.hide()
    layout.addWidget(details_group)
    detail_stage = ""

    def show_paths():
        rows = [f"Managed folder: {jobs.root}"]
        if jobs.inventory is not None:
            rows.append(f"Steam libraries found: {len(jobs.inventory.libraries)}")
            for item in jobs.inventory.installations:
                build = f" · build {item.build}" if item.build else ""
                branch = f" · {item.branch}" if item.branch else ""
                rows.append(f"{item.name} ({item.kind}){build}{branch}\n{item.root}")
        if detail_stage:
            rows.append(detail_stage)
        paths.setText("\n\n".join(rows))

    def found(request, inventory):
        if request != jobs.generation:
            return
        jobs.inventory = inventory
        if inventory is None:
            inventory_text.setText("Connect couldn’t scan these folders. Try again or choose a folder.")
        elif inventory.installations:
            kinds = {(item.name, item.kind) for item in inventory.installations}
            inventory_text.setText("Found " + ", ".join(sorted(name if kind != "Sharever-managed server"
                                                               else "Sharever-managed ARK SE" for name, kind in kinds)) + ".")
        else:
            inventory_text.setText("No ARK installations found. You can choose a folder if your game is installed elsewhere.")
        update_availability()
        show_paths()

    def scan():
        prepare.setEnabled(False)
        inventory_text.setText("Checking Steam and your game folders…")
        jobs.refresh()

    def save_paths():
        try:
            jobs.save_paths()
        except OSError:
            dialog(parent, "Couldn’t save your changes",
                   "They work until Connect closes. To keep them, check that Connect can write to your Windows user "
                   "folder.",
                   warning=True)

    def change_sharing(enabled):
        jobs.allow_steam_family_sharing = enabled
        save_paths()

    def save_and_refresh():
        save_paths()
        scan()

    def choose_installation():
        selected = QFileDialog.getExistingDirectory(parent, "Choose a Steam, SteamCMD, or ARK folder")
        if selected:
            jobs.manual = ([Path(selected)] + [p for p in jobs.manual if p != Path(selected)])[:16]
            save_and_refresh()

    def choose_storage():
        selected = QFileDialog.getExistingDirectory(parent, "Choose where managed server files should be stored")
        if selected:
            jobs.root = Path(selected) / "Sharever Connect Servers"
            save_and_refresh()

    def confirm():
        if jobs.busy or not jobs.can_prepare():
            return
        root = jobs.root
        try:
            free = shutil.disk_usage(root if root.is_dir() else root.parent).free
            available = f"{free / GIB:.0f} GiB free on this drive."
        except OSError:
            available = "Connect couldn’t check the free space on this drive."
        sharing_status = "on" if jobs.allow_steam_family_sharing else "off"
        message = (
            f"Connect will prepare the Steam public build of the ARK: Survival Evolved dedicated server. "
            f"Allow about {MIN_FREE // GIB} GiB of free space. {available}\n\n"
            f"Folder: {root}\n\n"
            f"Steam Family Sharing: {sharing_status}.\n\n"
            "Connect will download from Valve and install any missing Microsoft runtimes. "
            "Windows may ask you to approve those installers. Your game and saves stay in their current folders."
        )
        answer = QMessageBox.question(parent, "Prepare ARK SE server files?", message,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes and jobs.can_prepare():
            set_busy(True)
            update(Progress("Checking storage"))
            jobs.start()

    def update_availability():
        prepare.setEnabled(jobs.inventory is not None and not jobs.busy and jobs.can_prepare() and windows_supported())

    def set_busy(active):
        prepare.setEnabled(not active and jobs.inventory is not None and jobs.can_prepare() and windows_supported())
        for control in (scan_button, browse, storage, sharing):
            control.setEnabled(not active)
        stop.setVisible(active)
        stop.setEnabled(active)
        progress.setVisible(active)

    def cancel():
        stop.setEnabled(False)
        result_text.setText("Cancelling, usually within a few seconds…")
        jobs.cancel.set()

    def update(current):
        nonlocal detail_stage
        if not jobs.cancel.is_set():
            result_text.setText(current.stage)
            result_text.show()
        if current.total:
            progress.setRange(0, 1000)
            progress.setValue(max(0, min(1000, 1000 * (current.done or 0) // current.total)))
            unit, size = ("GiB", GIB) if current.total >= GIB else ("MiB", 1024**2)
            progress.setFormat(f"%p%  ·  {(current.done or 0) / size:.1f} / {current.total / size:.1f} {unit}")
        else:
            progress.setRange(0, 0)
        if current.detail:
            detail_stage = current.detail
            show_paths()

    def finished(prepared, error):
        jobs.busy = False
        jobs.availability_changed.emit()
        set_busy(False)
        if prepared:
            result_text.setText("Server files verified.")
            result_text.show()
            scan()
        else:
            result_text.setText(error)
            result_text.show()

    prepare = button("Prepare ARK SE", confirm, "primary")
    prepare.setToolTip("Download dedicated server files for hosting" if windows_supported()
                       else "Hosting needs Windows 10 or 11, 64-bit.")
    prepare.setEnabled(False)
    stop = button("Cancel preparation", cancel)
    stop.hide()
    actions.addWidget(prepare)
    actions.addWidget(stop)
    details = button("Show details", None, "ghost")
    details.setCheckable(True)
    details.toggled.connect(details_group.setVisible)
    details.toggled.connect(lambda expanded: details.setText("Hide details" if expanded else "Show details"))
    actions.addWidget(details)
    sharing.toggled.connect(change_sharing)
    actions.addStretch()
    scan_button = button("Scan again", scan, "ghost")
    browse = button("Find installation…", choose_installation, "ghost")
    storage = button("Choose storage…", choose_storage, "ghost")
    for action in (scan_button, browse, storage):
        selection.addWidget(action)
    selection.addStretch()
    jobs.discovered.connect(found, Qt.ConnectionType.QueuedConnection)
    jobs.updated.connect(update, Qt.ConnectionType.QueuedConnection)
    jobs.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
    jobs.availability_changed.connect(update_availability)
    QTimer.singleShot(0, jobs, scan)
    return panel
