"""Settings: account, behavior, hosting storage, and a quiet way to remove everything."""

import sys
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QGraphicsOpacityEffect, QLabel, QVBoxLayout, QWidget

from ..components import SettingRow, Toggle, button, dialog, group, icon, label
from ..device_protocol import AGENT_VERSION
from ..pages import header, page
from .account_card import AccountCard
from .common import SUPPORT, LinkCard
from . import shutdown
from .support import SOURCE_URL, SUPPORT_LINKS
from .removal import RemovalJob, RemoveDialog, remove_connect
from .ui_state import AUTO_STOP_CHOICES

__all__ = ["RemovalJob", "RemoveDialog", "SettingsView", "remove_connect"]

# Where the bundled third-party license texts may sit. The MSI installs packaging/Third-party licenses
# as INSTALLDIR\Third-party licenses; the other names are accepted too. A folder wins over a single file.
LICENSE_FOLDERS = ("Third-party licenses", "licenses")
LICENSE_FILES = ("THIRD_PARTY_NOTICES.txt", "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES")
LICENSES_MISSING = "License texts weren’t found in this install."


def license_roots():
    """Folders to look in: next to the installed app, or the repository and its packaging folder in development."""
    if getattr(sys, "frozen", False):
        return [Path(sys.executable).resolve().parent]
    repo = Path(__file__).resolve().parents[2]
    return [repo, repo / "packaging"]


def find_licenses(roots=None):
    """The license folder or notices file to open, or None. Never raises."""
    try:
        roots = license_roots() if roots is None else roots
    except Exception:
        return None
    for names, check in ((LICENSE_FOLDERS, Path.is_dir), (LICENSE_FILES, Path.is_file)):
        for root in roots:
            for name in names:
                try:
                    candidate = Path(root) / name
                    if check(candidate):
                        return candidate
                except (OSError, ValueError):
                    continue
    return None


def open_licenses(path):
    """A folder opens in Explorer, a file in its default app. Returns False when Windows wouldn't."""
    try:
        return bool(path) and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    except Exception:
        return False


class LinkRow(SettingRow):
    """A setting row with a leading line icon and one quiet button on the right."""

    GLYPH = 18

    def __init__(self, glyph, title, detail, action_text, action, action_icon="External"):
        super().__init__(title, detail)
        self.glyph = QLabel()
        self.glyph.setPixmap(icon(glyph, "secondary", self.GLYPH).pixmap(self.GLYPH, self.GLYPH))
        self.glyph.setFixedWidth(self.GLYPH)
        self.layout().insertWidget(0, self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        self.button = self.add(button(action_text, action, "ghost", action_icon))

    def fit_words(self):
        # Like SettingRow's, less the icon's room on the left.
        layout = self.layout()
        margins = layout.contentsMargins()
        controls = self.controls.sizeHint().width()
        width = (self.width() - margins.left() - margins.right() - self.GLYPH - layout.spacing()
                 - (controls + layout.spacing() if controls else 0))
        changed = False
        for text in (self.title, self.detail):
            needed = text.heightForWidth(width) if width > 0 and text.text() else 0
            if needed > 0 and needed != text.minimumHeight():
                text.setMinimumHeight(needed)
                changed = True
        if changed:
            self.updateGeometry()


def open_source_rows(open_url, licenses=None):
    """Source code, GitHub Sponsors and the license texts, for About.

    The addresses are the Support page's own (one source of truth). ``licenses`` is where the license
    texts are; by default they are looked for now."""
    sponsors_url = SUPPORT_LINKS["github"]
    source = LinkRow("Code", "Source code", "Open source under GPL-3.0", "View on GitHub",
                     lambda: open_url(SOURCE_URL))
    source.button.setToolTip(SOURCE_URL)
    source.button.setAccessibleName("View the source code on GitHub in your browser")
    sponsor = LinkRow("Heart", "Support Sharever", "Sponsoring is a thank-you only. Everyone gets the same Sharever.",
                      "GitHub Sponsors", lambda: open_url(sponsors_url))
    sponsor.button.setToolTip(sponsors_url)
    sponsor.button.setAccessibleName("Open GitHub Sponsors in your browser")
    found = find_licenses() if licenses is None else licenses
    single_file = found is not None and found.name in LICENSE_FILES
    notices = LinkRow("Document", "Open-source licenses", "License texts of the software Connect is built with",
                      "Open", lambda: open_licenses(found), "External" if single_file else "Folder")
    notices.button.setAccessibleName("Open the open-source license texts")
    notices.licenses = found
    if found is None:
        notices.setEnabled(False)
        notices.setToolTip(LICENSES_MISSING)
        notices.button.setToolTip(LICENSES_MISSING)
    return [source, sponsor, notices]


class SettingsView(QWidget):
    def __init__(self, ctx, preferences, change_preference, state_error):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        header(layout, "Settings")
        self.controls = {}
        self.account_card = None

        if ctx.device is not None:
            account = QWidget()
            account_layout = QVBoxLayout(account)
            account_layout.setContentsMargins(0, 0, 0, 0)
            account_layout.setSpacing(8)
            account_layout.addWidget(label("Account", "group"))
            account_layout.addWidget(LinkCard(ctx, compact=True))
            self.account_card = AccountCard(ctx)
            account_layout.addWidget(self.account_card)
            layout.addWidget(account)

        general = []
        tray = Toggle("Keep running when the window is closed")
        tray.setChecked(preferences.keep_in_tray)
        tray.toggled.connect(lambda value: change_preference("keep_in_tray", value))
        self.controls["keep_in_tray"] = tray
        general.append(SettingRow("Keep running when the window is closed",
                                  "Connect stays in the notification area so worlds keep running", tray))
        ui = ctx.ui
        if ui is not None:
            self.notifications = Toggle("Notifications")
            self.notifications.setChecked(ui.notifications)
            self.players = Toggle("Notify when players join or leave")
            self.players.setChecked(ui.notify_players)
            self.players.setEnabled(ui.notifications)
            self.notifications.toggled.connect(self.set_notifications)
            self.players.toggled.connect(lambda value: ui.set(notify_players=value))
            general.append(SettingRow("Notifications",
                                      "World ready, saves and problems. Shown by Windows when Connect is in the background", self.notifications))
            general.append(SettingRow("Notify when players join or leave", "", self.players))
        layout.addWidget(group("General", general))

        prep = ctx.preparation
        if prep is not None:
            self.storage = SettingRow("Server storage", "", button("Change…", lambda: prep.choose_storage(self.window())))
            self.sharing = Toggle("Steam Family Sharing")
            self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
            self.sharing.toggled.connect(lambda value: prep.set_sharing(value, self.window()))
            sharing_row = SettingRow("Steam Family Sharing",
                                     "Lets players who borrow ARK through Steam Family Sharing join new worlds",
                                     self.sharing)
            self.game = SettingRow("ARK installation", "")
            self.game.add(button("Scan again", prep.scan, "ghost"))
            self.game.add(button("Locate…", lambda: prep.choose_installation(self.window())))
            hosting_rows = [self.storage, sharing_row, self.game]
            if ctx.ui is not None and ctx.hosting is not None:
                hosting_rows.append(self._auto_stop_row(ctx.ui))
                hosting_rows.append(self._shutdown_row(ctx.ui))   # a sub-row: no divider above it
            if ctx.social is not None:
                hosting_rows.append(self._crew_host_row())
            layout.addWidget(group("Hosting", hosting_rows))
            prep.changed.connect(self.refresh)

        self.version_row = SettingRow(f"Sharever Connect {AGENT_VERSION}", "Free and community-driven · Windows",
                                      button("Release notes", lambda: ctx.open_web("/releases"), "ghost", "External"))
        self.update_button = button("Update now", self.start_update, "primary")
        self.update_button.setAccessibleName("Update Sharever Connect")
        self.version_row.add(self.update_button)
        self.check_button = button("Check for updates", self.check_updates, "secondary")
        self.check_button.setToolTip("Ask sharever.app whether a newer Sharever Connect is out")
        self.version_row.add(self.check_button)
        about = [self.version_row]
        if ctx.updates is not None:
            ctx.updates.changed.connect(self.refresh_update)
        self.refresh_update()
        self.open_source = open_source_rows(self.open_url)
        about.extend(self.open_source)
        about.append(SettingRow("All ways to support", "Patreon, Buy Me a Coffee and GitHub Sponsors",
                                button("Support Sharever", lambda: ctx.open_view(SUPPORT), "ghost", "Heart")))
        if ctx.ui is not None:
            about.append(SettingRow("Setup guide", "Link this PC, find ARK, get the server files and invite your crew",
                                    button("Open setup guide", lambda: ctx.window.open_guide(0), "secondary")))
        remove_row = QWidget()
        remove_layout = QVBoxLayout(remove_row)
        remove_layout.setContentsMargins(16, 12, 16, 12)
        self.remove = button("Remove Sharever Connect…", self.remove_everything, "quiet-danger")
        self.remove.setAccessibleName("Remove Sharever Connect from this PC")
        self.remove.setToolTip("Uninstall Connect and remove what it added to this PC")
        remove_layout.addWidget(self.remove, 0, Qt.AlignmentFlag.AlignLeft)
        about.append(remove_row)
        layout.addWidget(group("About", about))
        layout.addWidget(state_error)
        layout.addStretch()
        self.refresh()

    def open_url(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            dialog(self.window(), "Couldn’t open your browser", f"Open {url} in your browser.", warning=True)

    def _auto_stop_row(self, ui):
        self.auto_stop = Toggle("Stop when nobody’s playing")
        self.auto_stop.setChecked(ui.auto_stop)
        self.auto_stop_time = QComboBox()
        self.auto_stop_time.setAccessibleName("Time with nobody playing before the server stops")
        for minutes in AUTO_STOP_CHOICES:
            self.auto_stop_time.addItem(f"after {minutes} min", minutes)
        self.auto_stop_time.setCurrentIndex(AUTO_STOP_CHOICES.index(ui.auto_stop_minutes))
        self.auto_stop_time.setEnabled(ui.auto_stop)
        self.auto_stop.toggled.connect(self.set_auto_stop)
        self.auto_stop_time.currentIndexChanged.connect(
            lambda index: ui.set(auto_stop_minutes=self.auto_stop_time.itemData(index)))
        row_widget = SettingRow("Stop when nobody’s playing",
                                "Connect saves first, and warns you 2 minutes before it stops", self.auto_stop_time)
        row_widget.add(self.auto_stop)
        row_widget.title.setBuddy(self.auto_stop)
        return row_widget

    def _crew_host_row(self):
        """Account-wide (contract 2.7): keep your crew's worlds from starting on your PCs."""
        self.crew_host = Toggle("Don’t host on my PCs")
        self.crew_host.toggled.connect(self.set_crew_host_opt_out)
        self.crew_host_row = SettingRow("Don’t host on my PCs",
                                        "Your crew’s worlds won’t start on your PCs. You still get to play, "
                                        "and you can turn hosting back on anytime.", self.crew_host)
        self.crew_host_row.title.setBuddy(self.crew_host)
        self.crew_host_busy = False
        if self.ctx.device is not None and hasattr(self.ctx.device, "changed"):
            self.ctx.device.changed.connect(lambda *_: self.refresh_crew_host())
        self.refresh_crew_host()
        return self.crew_host_row

    def refresh_crew_host(self):
        social = self.ctx.social
        usable = bool(social is not None and social.available and getattr(social, "crew", False))
        self.crew_host_row.setVisible(usable)
        if usable and not self.crew_host_busy:
            self.crew_host.blockSignals(True)
            self.crew_host.setChecked(getattr(social.session, "host_opt_out", None) is True)
            self.crew_host.blockSignals(False)

    def set_crew_host_opt_out(self, value):
        social = self.ctx.social
        if social is None or self.crew_host_busy:
            return

        def done(result, error):
            self.crew_host_busy = False
            self.crew_host.setEnabled(True)
            if error:
                self.ctx.toast("Couldn’t change hosting", error, "error")
            elif type(result) is bool:
                social.session.host_opt_out = result
            self.refresh_crew_host()

        self.crew_host_busy = True
        self.crew_host.setEnabled(False)
        if not social.set_host_opt_out(value, done):
            self.crew_host_busy = False
            self.crew_host.setEnabled(True)
            self.refresh_crew_host()

    def _shutdown_row(self, ui):
        """Indented under auto-stop: only meaningful once the idle stop is on."""
        self.shutdown_pc = Toggle("Then shut down this PC")
        self.shutdown_pc.setChecked(shutdown.enabled(ui))
        self.shutdown_pc.toggled.connect(lambda value: shutdown.set_enabled(ui, value))
        self.shutdown_row = SettingRow(
            "Then shut down this PC",
            "Connect saves and stops your world first. Then Windows shuts down after a 60-second warning "
            "you can cancel.", self.shutdown_pc)
        self.shutdown_row.layout().setContentsMargins(40, 0, 16, 12)
        self.shutdown_row.setProperty("subrow", True)
        self.shutdown_fade = QGraphicsOpacityEffect(self.shutdown_row)
        self.shutdown_row.setGraphicsEffect(self.shutdown_fade)
        self.sync_shutdown(ui.auto_stop)
        return self.shutdown_row

    def sync_shutdown(self, auto_stop):
        self.shutdown_row.setEnabled(auto_stop)
        self.shutdown_fade.setOpacity(1.0 if auto_stop else 0.45)
        tip = "" if auto_stop else "Turn on the auto-stop first."
        self.shutdown_row.setToolTip(tip)
        self.shutdown_pc.setToolTip(tip)

    def set_auto_stop(self, value):
        self.ctx.ui.set(auto_stop=value)
        self.auto_stop_time.setEnabled(value)
        if hasattr(self, "shutdown_row"):
            self.sync_shutdown(value)

    def set_notifications(self, value):
        self.ctx.ui.set(notifications=value)
        self.players.setEnabled(value)

    def start_update(self):
        window = getattr(self.ctx, "window", None)
        if window is not None and hasattr(window, "start_update"):
            window.start_update()

    def check_updates(self):
        updates = self.ctx.updates
        if updates is not None and not updates.check() and updates.checked != "checking":
            self.version_row.set_detail("Update checks are off in this copy of Connect.")

    def refresh_update(self):
        updates = self.ctx.updates
        state = updates.state if updates is not None else "none"
        if updates is not None:
            title, detail = updates.summary()
            self.version_row.title.setText(title)
            self.version_row.set_detail(detail)
        self.update_button.setVisible(state in ("available", "downloading", "ready", "failed"))
        self.check_button.setVisible(updates is not None and not self.update_button.isVisibleTo(self)
                                     and state not in ("available", "downloading", "ready", "failed"))
        self.check_button.setEnabled(updates is not None and updates.checked != "checking")
        self.update_button.setEnabled(state != "downloading")
        self.update_button.setText({"ready": "Install update", "downloading": "Downloading…",
                                    "failed": "Try again"}.get(state, "Update now"))
        self.update_button.setToolTip("Connect closes, installs the update and opens again. "
                                      "Save and stop your world first.")

    def remove_everything(self):
        hosting = self.ctx.hosting
        window = self.ctx.window
        remove_connect(self.window(), hosting.active if hosting is not None else (lambda: False),
                       window.finish_exit)

    def showEvent(self, event):
        super().showEvent(event)
        if self.account_card is not None:
            self.account_card.refresh(load=True)

    def refresh(self):
        if self.account_card is not None:
            self.account_card.refresh()
        prep = self.ctx.preparation
        if prep is None:
            return
        self.storage.set_detail(prep.storage_text())
        self.storage.setEnabled(not prep.busy)
        self.game.set_detail(prep.inventory_text())
        blocked = self.sharing.blockSignals(True)
        self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
        self.sharing.blockSignals(blocked)
