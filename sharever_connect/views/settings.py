"""Settings: account, behavior, hosting storage, and a quiet way to remove everything."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QGridLayout, QLabel, QVBoxLayout, QWidget

from ..components import Dialog, SettingRow, Toggle, button, card, group, label, line_edit
from ..device_protocol import AGENT_VERSION
from ..pages import header, page
from .common import SUPPORT, LinkCard
from .state import size_text
from .ui_state import AUTO_STOP_CHOICES

KIND_ORDER = ("program", "server", "app_data", "credentials", "journal", "firewall", "autostart")


class RemoveDialog(Dialog):
    """Lists what will be removed with real sizes. Saves are kept unless the person opts in."""

    WORD = "REMOVE"

    def __init__(self, parent, uninstall, environment):
        super().__init__(parent, "Remove Sharever Connect?",
                         "This removes everything Connect added to this PC. Your Sharever account stays.",
                         confirm="Remove everything", destructive=True)
        self.uninstall = uninstall
        self.environment = environment
        self.list = QFrame()
        self.list.setObjectName("card")
        self.rows = QVBoxLayout(self.list)
        self.rows.setContentsMargins(14, 8, 14, 8)
        self.rows.setSpacing(6)
        self.body.addWidget(self.list)
        self.delete_saves = QCheckBox("Also delete my world saves and server files")
        self.delete_saves.setChecked(False)
        self.body.addWidget(self.delete_saves)
        self.saves_note = label("", "small", wrap=True)
        self.body.addWidget(self.saves_note)
        prompt = label(f"Type {self.WORD} to confirm", "caption")
        self.typed = line_edit(self.WORD)
        self.typed.setAccessibleName(f"Type {self.WORD} to confirm")
        prompt.setBuddy(self.typed)
        self.body.addWidget(prompt)
        self.body.addWidget(self.typed)
        self.confirm_button.setEnabled(False)
        self.cancel_button.setDefault(True)
        self.typed.textChanged.connect(self.check)
        self.delete_saves.toggled.connect(self.describe)
        self.describe()

    def check(self):
        self.confirm_button.setEnabled(self.typed.text().strip().upper() == self.WORD)

    def describe(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        keep = not self.delete_saves.isChecked()
        try:
            items = self.uninstall.plan(keep, env=self.environment)
        except Exception:
            items = []
        items = sorted(items, key=lambda item: KIND_ORDER.index(item.kind) if item.kind in KIND_ORDER else 99)
        total = 0
        kept = []
        for item in items:
            if not item.will_remove:
                kept.append(item)
                continue
            total += item.size_bytes
            line = QWidget()
            grid = QGridLayout(line)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.addWidget(label(item.label, "body", wrap=True), 0, 0)
            amount = label(size_text(item.size_bytes) if item.size_bytes else "", "mono")
            amount.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(amount, 0, 1)
            grid.setColumnStretch(0, 1)
            self.rows.addWidget(line)
        if not items:
            self.rows.addWidget(label("Connect couldn’t list what it installed. Nothing will be removed.", "small",
                                      wrap=True))
            self.confirm_button.setEnabled(False)
        self.rows.addWidget(label(f"About {size_text(total)} will be freed.", "small"))
        if keep and kept:
            self.saves_note.setText("Kept: your world saves and server files in " +
                                    "; ".join(item.path for item in kept) + ". You can back them up or delete them later.")
        elif not keep:
            self.saves_note.setText("World saves can’t be recovered after this.")
            self.saves_note.setProperty("role", "error")
        else:
            self.saves_note.setText("")
        if keep:
            self.saves_note.setProperty("role", "small")
        self.saves_note.style().unpolish(self.saves_note)
        self.saves_note.style().polish(self.saves_note)
        self.saves_note.setVisible(bool(self.saves_note.text()))


def remove_connect(parent, hosting_active, finish_exit):
    from .. import uninstall

    environment = uninstall.WindowsEnvironment(hosting_active=hosting_active)
    if environment.hosting_running():
        Dialog(parent, "Stop your world first",
               "A world is running or Connect can’t confirm that it stopped. "
               "Use Save and stop on the Hosting page, then try again.", confirm="OK", cancel=None).exec()
        return
    chooser = RemoveDialog(parent, uninstall, environment)
    if chooser.exec() != Dialog.DialogCode.Accepted:
        return
    results = uninstall.run(not chooser.delete_saves.isChecked(), env=environment)
    marks = {True: "Done", None: "Finishes after Connect closes", False: "Not done"}
    blocked = bool(results) and results[0].step == "hosting" and results[0].ok is False
    failed = any(result.ok is False for result in results)
    report = Dialog(parent, "Removal stopped" if blocked else
                    ("Sharever Connect was partly removed" if failed else "Sharever Connect is being removed"),
                    "" if failed or blocked else "Connect will close now and finish removing itself.",
                    confirm="Close" if not blocked else "OK", cancel=None)
    for result in results:
        report.body.addWidget(label(f"{marks[result.ok]} · {result.detail}", "small", wrap=True))
    report.exec()
    if not blocked:
        finish_exit()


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

        if ctx.device is not None:
            account = QWidget()
            account_layout = QVBoxLayout(account)
            account_layout.setContentsMargins(0, 0, 0, 0)
            account_layout.setSpacing(8)
            account_layout.addWidget(label("Account", "group"))
            account_layout.addWidget(LinkCard(ctx, compact=True))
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
            layout.addWidget(group("Hosting", hosting_rows))
            prep.changed.connect(self.refresh)

        about = [SettingRow(f"Sharever Connect {AGENT_VERSION}", "Free and community-driven · Windows",
                            button("Release notes", lambda: ctx.open_web("/releases"), "ghost", "External"))]
        about.append(SettingRow("Support Sharever", "Totally optional. Everything stays free",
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

    def _auto_stop_row(self, ui):
        self.auto_stop = Toggle("Stop the server when nobody has played for a while")
        self.auto_stop.setChecked(ui.auto_stop)
        self.auto_stop_time = QComboBox()
        self.auto_stop_time.setAccessibleName("Time with nobody playing before the server stops")
        for minutes in AUTO_STOP_CHOICES:
            self.auto_stop_time.addItem(f"{minutes} min" if minutes < 60 else
                                        f"{minutes // 60} hour{'s' if minutes > 60 else ''}", minutes)
        self.auto_stop_time.setCurrentIndex(AUTO_STOP_CHOICES.index(ui.auto_stop_minutes))
        self.auto_stop_time.setEnabled(ui.auto_stop)
        self.auto_stop.toggled.connect(self.set_auto_stop)
        self.auto_stop_time.currentIndexChanged.connect(
            lambda index: ui.set(auto_stop_minutes=self.auto_stop_time.itemData(index)))
        row_widget = SettingRow("Stop the server when nobody has played for",
                                "Connect saves first, and warns you 2 minutes before it stops", self.auto_stop_time)
        row_widget.add(self.auto_stop)
        row_widget.title.setBuddy(self.auto_stop)
        return row_widget

    def set_auto_stop(self, value):
        self.ctx.ui.set(auto_stop=value)
        self.auto_stop_time.setEnabled(value)

    def set_notifications(self, value):
        self.ctx.ui.set(notifications=value)
        self.players.setEnabled(value)

    def remove_everything(self):
        hosting = self.ctx.hosting
        window = self.ctx.window
        remove_connect(self.window(), hosting.active if hosting is not None else (lambda: False),
                       window.finish_exit)

    def refresh(self):
        prep = self.ctx.preparation
        if prep is None:
            return
        self.storage.set_detail(prep.storage_text())
        self.storage.setEnabled(not prep.busy)
        self.game.set_detail(prep.inventory_text())
        blocked = self.sharing.blockSignals(True)
        self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
        self.sharing.blockSignals(blocked)
