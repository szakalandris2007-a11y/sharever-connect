"""Settings: what this PC does. Your profile, PCs, worlds and crews live on sharever.app."""

import sys
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..theme import Select
from ..crash_guard import guarded
from ..components import (BrokenPart, COLORS, AccordionRow, FoldCard, SettingRow, Toggle, button, dialog, divider, hint, icon,
                          section)
from ..device_protocol import AGENT_VERSION
from ..device_session import ConnectionState
from ..pages import Columns, header, page
from .common import LinkCard
from . import shutdown
from .support import SOURCE_URL, SUPPORT_LINKS
from .mods import ModsSection
from .state import size_text
from .removal import RemovalJob, RemoveDialog, remove_connect
from .ui_state import AUTO_STOP_CHOICES

__all__ = ["RemovalJob", "RemoveDialog", "SettingsView", "remove_connect"]


def rows_body(rows):
    """An AccordionRow's body: setting rows with thin dividers, their words lined up with the row's title."""
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    for index, item in enumerate(rows):
        if index and not item.property("subrow"):
            layout.addWidget(divider())
        layout.addWidget(item)
    return body


def group_row(glyph, title, detail, rows, expanded=False):
    row = AccordionRow(glyph, title, detail, rows_body(rows), expanded)
    row.body.setContentsMargins(54, 0, 0, 10)   # the rows' own 16 px brings their words under the title
    return row

# Where the bundled third-party license texts may sit. The MSI installs packaging/Third-party licenses
# as INSTALLDIR\Third-party licenses; the other names are accepted too. A folder wins over a single file.
LICENSE_FOLDERS = ("Third-party licenses", "licenses")
LICENSE_FILES = ("THIRD_PARTY_NOTICES.txt", "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES")
LICENSES_MISSING = ("License texts weren’t found in this install. Reinstall Connect to get them back, or read them "
                    "on GitHub.")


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


REMOVE_TIP = ("Uninstalls Connect and removes everything it added to this PC: its settings, this PC’s sign-in, "
              "the firewall rules and Sharever Network. It asks before removing any world saves or the ARK server "
              "files. Your worlds on sharever.app aren’t affected.")
FAMILY_TIP = ("On by default. When on, friends who borrow ARK from someone else’s Steam library through Steam "
              "Family Sharing can join your worlds. When off, only players who own ARK themselves can join. This "
              "applies to worlds made on this PC; worlds from sharever.app use the setting chosen there.")
AUTO_STOP_TIP = ("Off by default. When on, Connect stops your world once nobody has played for the time you pick "
                 "(30 minutes unless you change it). The timer starts when the last player leaves. Connect warns "
                 "you 2 minutes before stopping, "
                 "then saves the world (about 10–30 seconds) and stops it. If anyone joins in the meantime, the stop "
                 "is cancelled.")
OPT_OUT_TIP = ("By default, your PCs can host your crew’s worlds. Turn this on if you don’t want that, for "
               "example on a slow laptop. Crew worlds will then only run on other crew members’ PCs. You can still "
               "join and play as usual. This applies to every PC linked to your account.")


def update_summary(updates):
    """App and updates' one line: "Sharever Connect 0.4.9 · Up to date", or what is happening to an update."""
    current = f"Sharever Connect {updates.current}"
    if updates.update is not None:
        state = updates.state
        if state == "downloading":
            return f"{current} · Downloading {updates.update.version}… {int(updates.progress * 100)}%"
        if state == "ready":
            return f"{current} · {updates.update.version} is ready to install"
        if state == "failed":
            return f"{current} · {updates.update.version} didn’t download"
        return f"{current} · Update available ({updates.update.version})"
    return f"{current} · " + {"checking": "Checking for updates…", "current": "Up to date",
                              "unpublished": "Up to date", "failed": "Couldn’t check for updates"}.get(
        updates.checked, "Free and community-driven")


class SettingsView(QWidget):
    def __init__(self, ctx, preferences, change_preference, state_error):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, _, actions = header(layout, "Settings",
                               "Everything about this PC and your account, in clear groups.")
        self.controls = {}
        ui = ctx.ui
        prep = ctx.preparation

        # Round 2: one column of seven folding groups, all closed when Settings first opens. Each group's header
        # sums up what is inside; every setting inside is a plain row (title, one grey line, control on the right).
        this_pc = []        # Hosting on this PC
        storage_rows = []   # Storage and games
        mods_rows = []      # Mods on this PC
        notify_rows = []    # Notifications
        about_rows = []     # About and removal
        tray = Toggle("Keep running when the window is closed")
        tray.setChecked(preferences.keep_in_tray)
        tray.toggled.connect(lambda value: change_preference("keep_in_tray", value))
        self.controls["keep_in_tray"] = tray
        this_pc.append(SettingRow("Keep running when the window is closed",
                                  "On by default. When on, closing the window keeps Connect in the notification area, "
                                  "so your worlds keep running.", tray))
        if ui is not None and ctx.hosting is not None and self._has_lid():
            this_pc.append(self._lid_row(ui))
        if prep is not None:
            if ui is not None and ctx.hosting is not None:
                this_pc.append(self._auto_stop_row(ui))
                this_pc.append(self._shutdown_row(ui))   # a sub-row: no divider above it
                this_pc.append(self._server_window_row(ui))
            self.sharing = Toggle("Steam Family Sharing")
            self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
            self.sharing.toggled.connect(lambda value: prep.set_sharing(value, self.window()))
            sharing_row = SettingRow("Steam Family Sharing", "On by default. When on, friends who borrow ARK "
                                                             "through Steam can join.",
                                     self.sharing)
            # Its help line explains the row: no "?" (Mossort review). The longer words are the control's tip.
            self.sharing.setToolTip(FAMILY_TIP)
            this_pc.append(sharing_row)   # it is about who can join (round 2 review)
            self.storage = SettingRow("Server storage", "", button("Change…", lambda: prep.choose_storage(self.window())))
            self.storage.add(hint("The ARK server files take up about 36 GB. Moving them to another folder "
                                  "copies everything once, which takes about 5–15 minutes on an SSD."))
            self.game = SettingRow("ARK: Survival Evolved", "")
            self.game.add(button("Scan again", prep.scan, "ghost"))
            self.game.add(button("Locate…", lambda: prep.choose_installation(self.window())))
            storage_rows.extend([self.storage, self.game])
            prep.changed.connect(self.refresh)
        self.mods = None
        if ctx.client_mods is not None:
            self.mods = ModsSection(ctx)
            mods_rows.extend(self.mods.rows)

        # Account: this PC's link, and what your account lets your PCs do. With the sign-in (step 7) the group
        # is the account itself (main-7): name, username, e-mail, password, PCs, sign out, delete.
        account = []
        self.account_rows = None
        if getattr(ctx, "account", None) is not None:
            from .account import AccountRows
            self.account_rows = AccountRows(ctx, ctx.account)
            account.extend(self.account_rows.rows)
            previous = ctx.account.on_change
            ctx.account.on_change = lambda: (previous(), self.refresh_summaries())
        elif ctx.device is not None and getattr(ctx.window, "signin_auth", None) is None:
            link = LinkCard(ctx, compact=True)   # without the sign-in screens (tests, tools): the old link card
            link.setObjectName("plain")   # a row of the card, not a card of its own
            self.account_row = link
            account.append(link)
        if ctx.social is not None and prep is not None:   # hosting crew worlds: only a PC that can host
            this_pc.append(self._crew_host_row())
        if self.account_rows is None:
            web = LinkRow("External", "Account on sharever.app", "Your profile, presence and linked PCs", "Open",
                          lambda: ctx.open_web("/app/settings"))
            web.button.setAccessibleName("Account on sharever.app")   # the row says it; the button just opens it
            web.button.setToolTip("Your profile, presence and linked PCs")
            account.append(web)

        # App: this version and its updates, notifications, and Connect itself.
        # The version and its update live on the group's header: its summary says the version and whether it's
        # up to date, and its buttons check (or, once one is offered, update). No row repeats the version.
        self.update_summary = ""
        self.update_button = button("Update now", self.start_update, "primary")
        self.update_button.setAccessibleName("Update Sharever Connect")
        # On the group's header row: opens the update card (a click on it never folds the group).
        self.check_button = button("Check for updates", self.check_updates, "secondary", "Refresh")
        self.check_button.setToolTip("Checks sharever.app for a newer version of Sharever Connect.")
        self.update_actions = QWidget(self)   # never a window of its own before its group holds it
        actions_line = QHBoxLayout(self.update_actions)
        actions_line.setContentsMargins(0, 0, 0, 0)
        actions_line.setSpacing(8)
        actions_line.addWidget(self.update_button)
        actions_line.addWidget(self.check_button)
        if ctx.updates is not None:
            ctx.updates.changed.connect(self.refresh_update)
        self.refresh_update()
        app = []
        if ui is not None:
            self.notifications = Toggle("Notifications")
            self.notifications.setChecked(ui.notifications)
            self.players = Toggle("Notify when players join or leave")
            self.players.setChecked(ui.notify_players)
            self.players.setEnabled(ui.notifications)
            self.notifications.toggled.connect(self.set_notifications)
            self.players.toggled.connect(lambda value: ui.set(notify_players=value))
            self.holiday = Toggle("Show holiday messages")
            self.holiday.setChecked(ui.holiday_messages)
            self.holiday.toggled.connect(self.set_holiday)
            notify_rows += [SettingRow("Notifications", "On by default. When on, Windows tells you when a world is ready, "
                                                "saved or has a problem (never over a game).", self.notifications),
                    SettingRow("Notify when players join or leave",
                               "On by default. When on, you’re told when someone joins or leaves your world.",
                               self.players),
                    SettingRow("Show holiday messages",
                               "On by default. When on, Connect shows a short message from Sharever over the holidays.",
                               self.holiday)]
            if sys.platform == "win32":
                self.title_bar = Toggle("Try the new title bar")
                self.title_bar.setChecked(bool(getattr(ui, "custom_title_bar", False)))
                self.title_bar.toggled.connect(lambda value: ui.set(custom_title_bar=value))
                app.append(SettingRow("Try the new title bar",
                                      "Off by default. When on, Connect’s top bar becomes the window’s title bar. "
                                      "Applies the next time Connect starts.", self.title_bar))
            app.append(SettingRow("Setup guide", "Sign in, find ARK, get the server files and invite your "
                                                 "friends",
                                  button("Open", lambda: ctx.window.open_guide(0), "secondary")))
        app.append(SettingRow("What's new", "What changed in each version",
                              button("Open", lambda: ctx.open_web("/releases"), "secondary", "External")))
        self.open_source = open_source_rows(self.open_url)
        about_rows.extend(self.open_source)
        self.about_row = self.open_source[0]
        self.remove = button("Remove Sharever Connect…", self.remove_everything, "quiet-danger")
        self.remove.setAccessibleName("Remove Sharever Connect from this PC")
        remove_row = SettingRow("Remove Connect from this PC", "Uninstall Connect and what it added. Connect asks "
                                                               "before removing any world saves.", self.remove)
        self.remove.setToolTip(REMOVE_TIP)
        about_rows.append(remove_row)

        groups = (
            ("pc", "Hosting on this PC", this_pc, None),
            ("drive", "Storage and games", storage_rows, None),
            ("puzzle", "Mods on this PC", mods_rows, None),
            ("bell", "Notifications", notify_rows, None),
            ("user", "Account and PCs", account, None),
            ("update", "App and updates", app, self.update_actions),
            ("info", "About and removal", about_rows, None),
        )
        self.groups = {}
        holder = QWidget()
        stack = QVBoxLayout(holder)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(12)   # a list of groups, closer than the page's cards
        for glyph, title, rows, extra in groups:
            if not rows:
                continue
            group = guarded(f"The {title} group", lambda: FoldCard(glyph, title, rows=rows, extra=extra),
                            lambda: FoldCard(glyph, title, rows=[BrokenPart(title)]))
            self.groups[title] = group
            stack.addWidget(group)
        layout.addWidget(holder)
        self.cards = tuple(self.groups.values())
        for toggle in [getattr(self, name, None) for name in ("auto_stop", "notifications", "players", "holiday",
                                                               "server_window", "sharing")] + [tray]:
            if toggle is not None:
                toggle.toggled.connect(lambda *_: self.refresh_summaries())
        if getattr(self, "auto_stop_time", None) is not None:
            self.auto_stop_time.currentIndexChanged.connect(lambda *_: self.refresh_summaries())
        if self.mods is not None and self.mods.model() is not None:
            self.mods.model().changed.connect(self.refresh_summaries)
        if ctx.device is not None and hasattr(ctx.device, "changed"):
            ctx.device.changed.connect(lambda *_: self.refresh_summaries())
        layout.addWidget(state_error)
        layout.addStretch()
        self.refresh()
        self.refresh_summaries()

    def showEvent(self, event):
        super().showEvent(event)
        if self.mods is not None:
            self.mods.load()
        if self.account_rows is not None:
            self.ctx.account.load()

    def open_url(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            dialog(self.window(), "Couldn’t open your browser", f"Open {url} in your browser.", warning=True)

    def _auto_stop_row(self, ui):
        self.auto_stop = Toggle("Stop when nobody’s playing")
        self.auto_stop.setChecked(ui.auto_stop)
        self.auto_stop_time = Select()
        self.auto_stop_time.setAccessibleName("Time with nobody playing before the server stops")
        for minutes in AUTO_STOP_CHOICES:
            self.auto_stop_time.addItem(f"after {minutes} min", minutes)
        self.auto_stop_time.setCurrentIndex(AUTO_STOP_CHOICES.index(ui.auto_stop_minutes))
        self.auto_stop_time.setEnabled(ui.auto_stop)
        self.auto_stop.toggled.connect(self.set_auto_stop)
        self.auto_stop_time.currentIndexChanged.connect(
            lambda index: ui.set(auto_stop_minutes=self.auto_stop_time.itemData(index)))
        row_widget = SettingRow("Stop when nobody’s playing",
                                "Off by default. When on, Connect warns you 2 minutes before, then saves and stops "
                                "the world.", self.auto_stop_time)
        row_widget.add(self.auto_stop)
        self.auto_stop.setToolTip(AUTO_STOP_TIP)
        row_widget.title.setBuddy(self.auto_stop)
        return row_widget

    def _server_window_row(self, ui):
        self.server_window = Toggle("Show the game server window")
        self.server_window.setChecked(bool(getattr(ui, "server_window", False)))
        self.server_window.toggled.connect(lambda value: ui.set(server_window=value))
        row_widget = SettingRow("Show the game server window",
                                "Off by default. When on, the game's server window opens on this PC (it doesn't take "
                                "the focus) instead of staying hidden. Turn it on if worlds get stuck loading on this PC. Applies "
                                "from the next Start.", self.server_window)
        row_widget.title.setBuddy(self.server_window)
        return row_widget

    @staticmethod
    def _has_lid():
        try:
            from ..keep_awake import LidControl
            return LidControl().present()
        except Exception:   # noqa: BLE001
            return False

    def _lid_row(self, ui):
        self.lid = Toggle("Keep running when the lid is closed while hosting")
        self.lid.setChecked(getattr(ui, "lid_while_hosting", "ask") == "yes")
        self.lid.toggled.connect(lambda value: ui.set(lid_while_hosting="yes" if value else "no"))
        row_widget = SettingRow("Keep running when the lid is closed while hosting",
                                "While a world runs here, closing the lid doesn’t put this laptop to sleep, so "
                                "your friends can keep playing. Your own lid setting comes back when hosting ends.",
                                self.lid)
        row_widget.title.setBuddy(self.lid)
        return row_widget

    def _crew_host_row(self):
        """Account-wide (contract 2.7): keep your crew's worlds from starting on your PCs."""
        self.crew_host = Toggle("Don’t host on my PCs")
        self.crew_host.toggled.connect(self.set_crew_host_opt_out)
        self.crew_host_row = SettingRow("Don’t host on my PCs",
                                        "Off by default. When on, crew worlds run only on other crew members’ PCs.",
                                        self.crew_host)
        self.crew_host.setToolTip(OPT_OUT_TIP)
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
            "Off by default. When on, Windows shuts down after Connect saves and stops your world. You get a "
            "60-second warning and can cancel it.", self.shutdown_pc)
        self.shutdown_row.layout().setContentsMargins(40, 0, 16, 12)
        self.shutdown_row.setProperty("subrow", True)
        self.sync_shutdown(ui.auto_stop)
        return self.shutdown_row

    def sync_shutdown(self, auto_stop):
        self.shutdown_row.setEnabled(auto_stop)
        # Dimmed by colour, not an opacity effect: an effect inside a section that opens and closes left
        # stale frames behind on the see-through page.
        self.shutdown_row.setProperty("dimmed", not auto_stop)
        muted = "" if auto_stop else f"color: {COLORS['muted']};"
        self.shutdown_row.title.setStyleSheet(muted)
        self.shutdown_row.detail.setStyleSheet(muted)
        tip = "" if auto_stop else "Turn on “Stop when nobody’s playing” first."
        self.shutdown_row.setToolTip(tip)
        self.shutdown_pc.setToolTip(tip)

    def set_auto_stop(self, value):
        self.ctx.ui.set(auto_stop=value)
        self.auto_stop_time.setEnabled(value)
        if hasattr(self, "shutdown_row"):
            self.sync_shutdown(value)

    def set_holiday(self, value):
        self.ctx.ui.set(holiday_messages=value)   # Home shows it again (or not) the next time it opens

    def set_notifications(self, value):
        self.ctx.ui.set(notifications=value)
        self.players.setEnabled(value)

    def start_update(self):
        window = getattr(self.ctx, "window", None)
        if window is not None and hasattr(window, "start_update"):
            window.start_update()

    def check_updates(self):
        """The header's "Check for updates": the same centred card as ☰ → Check for updates."""
        window = getattr(self.ctx, "window", None)
        if window is not None and hasattr(window, "check_updates"):
            window.check_updates()
            return
        updates = self.ctx.updates
        if updates is not None and not updates.check() and updates.checked != "checking":
            self.update_summary = f"Sharever Connect {AGENT_VERSION} · Update checks are off in this copy"
            self.refresh_summaries()

    def refresh_update(self):
        updates = self.ctx.updates
        state = updates.state if updates is not None else "none"
        if updates is not None:
            self.update_summary = update_summary(updates)
        else:
            self.update_summary = f"Sharever Connect {AGENT_VERSION}"
        self.update_button.setVisible(state in ("available", "downloading", "ready", "failed"))
        self.check_button.setVisible(updates is not None)
        self.check_button.setEnabled(updates is not None and updates.checked != "checking")
        self.update_button.setEnabled(state != "downloading")
        self.update_button.setText({"ready": "Install update", "downloading": "Downloading…",
                                    "failed": "Try again"}.get(state, "Update now"))
        self.update_button.setToolTip("Save and stop your world first. Connect then closes, installs the "
                                      "update and opens again, in about a minute.")
        self.refresh_summaries()

    def refresh_summaries(self):
        """Each group's one line, from what its rows say now. Each line is worked out on its own: one that fails
        (odd data from the system or the site) stays empty and is logged, and the others still show."""
        groups = getattr(self, "groups", None)
        if not groups:
            return
        for title, line in self.summary_lines():
            if title not in groups:
                continue
            text = guarded(f"The {title} summary", line, lambda: "")
            groups[title].set_summary(text if isinstance(text, str) else "")

    def summary_lines(self):
        ui = self.ctx.ui

        def hosting():
            parts = []
            tray = self.controls.get("keep_in_tray")
            if tray is not None:
                parts.append("Keeps running when closed" if tray.isChecked() else "Quits when closed")
            if getattr(self, "auto_stop", None) is not None:
                parts.append(f"stops {self.auto_stop_time.currentText()} with nobody playing"
                             if self.auto_stop.isChecked() else "never stops on its own")
            return " · ".join(parts)

        def storage():
            prep = self.ctx.preparation
            if prep is None:
                return ""
            free = prep.free_bytes_shown() if hasattr(prep, "free_bytes_shown") else None
            place = f"{size_text(free)} free" if free is not None else "server files on this PC"
            return f"{(self.game.detail.text() or 'ARK').rstrip('.')} · {place}"

        def mods():
            return self.mods.summary.detail.text() if self.mods is not None else ""

        def notifications():
            if ui is None or not hasattr(self, "notifications"):
                return ""
            if not self.notifications.isChecked():
                return "Off"
            return "On · players joining or leaving " + ("on" if self.players.isChecked() else "off")

        def account():
            if self.account_rows is not None:
                return self.ctx.account.summary()
            try:
                headline, detail, _ = self.ctx.device.summary()
                return f"{headline} · {detail}"
            except Exception:   # noqa: BLE001 - a summary is never worth an error
                return "Your profile and PCs on sharever.app"

        return (("Hosting on this PC", hosting), ("Storage and games", storage), ("Mods on this PC", mods),
                ("Notifications", notifications), ("Account and PCs", account),
                ("App and updates", lambda: self.update_summary),
                ("About and removal", lambda: "Source code · open-source licenses · remove Connect"))

    def remove_everything(self):
        hosting = self.ctx.hosting
        window = self.ctx.window
        remove_connect(self.window(), hosting.active if hosting is not None else (lambda: False),
                       window.finish_exit, ctx=self.ctx)

    def refresh(self):
        prep = self.ctx.preparation
        if prep is None:
            return
        # A folder path has no spaces to wrap at: let it break after each "\" so a long one can't push the
        # whole page wider than the window.
        self.storage.set_detail(prep.storage_text().replace("\\", "\\\u200b"))
        self.storage.setEnabled(not prep.busy)
        self.game.set_detail(prep.inventory_text())
        blocked = self.sharing.blockSignals(True)
        self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
        self.sharing.blockSignals(blocked)
        self.refresh_summaries()
