"""Settings > Account and PCs (main-7, C2-C8): the rows, and the dialogs they open. What the rows do lives in
account_settings.AccountSettings; this file only draws it. Every dialog opens without blocking (``open``), so the
app keeps running behind it, and every one keeps the keyboard path: Enter is the main button, Esc closes."""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .. import ACCOUNT_PATH, error_registry
from ..account_settings import MOVING, PASSWORD_TIP, RUNNING, SIGN_OUT_WORDS
from ..components import Dialog, SettingRow, button, icon_pixmap, label
from .signin import keep_code

ERROR_COLOR = "#F87171"
# A change refused before it went (the same one still on its way, or not signed in any more).
NOT_SENT = "Connect couldn’t send that right now. Try again in a moment."


def error_label():
    words = label("", "small", wrap=True)
    words.setStyleSheet(f"color: {ERROR_COLOR};")
    words.setAccessibleName("Error")
    words.hide()
    return words


def show_error(words, error):
    """An error under a field (or the dialog's own line): words and code, read out by screen readers."""
    if error is None:
        words.hide()
        words.setText("")
        return
    text = keep_code(error.line())
    words.setText(text)
    words.setAccessibleDescription(text)
    words.show()


def field_box(title, widget, helper=""):
    box = QWidget()
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(6)
    head = QHBoxLayout()
    head.setSpacing(8)
    name = label(title, "row-title")
    name.setBuddy(widget)
    head.addWidget(name, 1)
    column.addLayout(head)
    column.addWidget(widget)
    box.head = head
    box.helper = label(helper, "small", wrap=True)
    box.helper.setVisible(bool(helper))
    column.addWidget(box.helper)
    box.error = error_label()
    column.addWidget(box.error)
    return box


def line(name, text="", password=False):
    if password:
        from .signin import PasswordField
        widget = PasswordField()
        widget.setProperty("signin", False)
    else:
        widget = QLineEdit(text)
    widget.setAccessibleName(name)
    widget.setMinimumHeight(40)
    return widget


class FormDialog(Dialog):
    """A dialog with fields: the main button sends once (it waits while sending), an error lands under its field
    and puts the focus there, success closes the dialog (or shows its words)."""

    def __init__(self, parent, title, detail, confirm, icon_name):
        super().__init__(parent, title, detail, confirm=confirm, header_icon=icon_name)
        self.fields = {}
        self.confirm_words = confirm
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.send)
        self.line = label("", "small", wrap=True)
        self.line.hide()
        self.note = error_label()

    def add(self, key, title, widget, helper=""):
        box = field_box(title, widget, helper)
        self.fields[key] = (widget, box)
        self.body.addWidget(box)
        widget.textEdited.connect(lambda *_: self.clear(key))
        return box

    def finish_body(self):
        self.body.addWidget(self.note)
        self.body.addWidget(self.line)

    def clear(self, key):
        box = self.fields[key][1]
        show_error(box.error, None)
        box.helper.setVisible(bool(box.helper.text()))
        show_error(self.note, None)

    def busy(self, sending):
        self.confirm_button.setEnabled(not sending)
        for widget, _ in self.fields.values():
            widget.setReadOnly(sending)

    def failed(self, error):
        """The error under its field (and the focus there), or on the dialog's own line."""
        self.busy(False)
        if error is None:
            return
        target = self.fields.get(error.field) or self.fields.get({"current_password": "current",
                                                                  "new_password": "new"}.get(error.field, ""))
        if target is not None:
            widget, box = target
            show_error(box.error, error)
            box.helper.hide()   # the error says it; the helper doesn't repeat it
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
            widget.selectAll()
        else:
            show_error(self.note, error)

    def said(self, words):
        self.line.setText(words)
        self.line.setVisible(bool(words))

    def sent(self, went):
        """After a send: the settings refused it without an answer (the same change still on its way, or signed
        out meanwhile), so nothing will call back. The dialog must not stay greyed out."""
        if not went and shiboken6.isValid(self) and not self.confirm_button.isEnabled():
            self.busy(False)
            self.said(NOT_SENT)

    def text(self, key):
        return self.fields[key][0].text()

    def send(self):
        raise NotImplementedError

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.confirm_button.isEnabled():
                self.send()
            return
        super().keyPressEvent(event)

    def done(self, result):
        for widget, _ in self.fields.values():
            if widget.echoMode() == QLineEdit.EchoMode.Password:
                widget.clear()   # a password never outlives its dialog
        super().done(result)


class NameDialog(FormDialog):
    def __init__(self, parent, settings):
        super().__init__(parent, "Change your display name", "What your friends see.", "Save", "User")
        self.settings = settings
        self.add("name", "Display name", line("Display name", settings.display_name()), "1 to 40 characters.")
        self.fields["name"][0].setMaxLength(40)
        self.finish_body()

    def send(self):
        self.busy(True)
        self.sent(self.settings.save_display_name(self.text("name"), self.answered))

    def answered(self, error):
        if error is None:
            self.accept()
        else:
            self.failed(error)


class UsernameDialog(FormDialog):
    def __init__(self, parent, settings):
        super().__init__(parent, "Change your username", "Friends find you by this name.", "Save", "User")
        self.settings = settings
        widget = line("Username", settings.handle())
        widget.setMaxLength(20)
        widget.textEdited.connect(self.lower)
        self.add("username", "Username", widget, "3 to 20 characters: lowercase letters, numbers and _")
        self.finish_body()

    def lower(self, words):
        widget = self.fields["username"][0]
        if words != words.lower():
            at = widget.cursorPosition()
            widget.setText(words.lower())
            widget.setCursorPosition(at)

    def send(self):
        self.busy(True)
        self.sent(self.settings.save_username(self.text("username"), self.answered))

    def answered(self, error):
        if error is None:
            self.accept()
        else:
            self.failed(error)


class PasswordDialog(FormDialog):
    """C2. In round 1 Connect doesn't know the account's e-mail, so it asks for it (typed once, kept in memory)."""

    def __init__(self, parent, settings):
        super().__init__(parent, "Change your password", "", "Change password", "Key")
        self.settings = settings
        self.add("email", "E-mail", line("E-mail", settings.email))
        current = self.add("current", "Current password", line("Current password", password=True))
        self.forgot = button("Forgot password?", self.forgot_password, "link")
        self.forgot.setStyleSheet("color: #FF5A5F; font-weight: 600;")
        current.head.addWidget(self.forgot)
        self.add("new", "New password", line("New password", password=True), "At least 8 characters.")
        tip = label(PASSWORD_TIP, "small", wrap=True)
        self.body.addWidget(tip)
        self.finish_body()
        self.fields["current_password"] = self.fields["current"]
        self.fields["new_password"] = self.fields["new"]

    def forgot_password(self):
        self.settings.send_reset(self.text("email"), self.reset_answered)

    def reset_answered(self, error, words):
        if error is not None:
            self.failed(error)
        else:
            self.said(words)

    def send(self):
        self.busy(True)
        self.sent(self.settings.change_password(self.text("email"), self.text("current"), self.text("new"),
                                                self.answered))

    def answered(self, error, words):
        if error is not None:
            self.failed(error)
            return
        self.busy(False)
        for key in ("current", "new"):
            self.fields[key][0].clear()
        self.said(words)
        self.confirm_button.setText("Done")
        self.confirm_words = "Done"
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.accept)


class EmailDialog(FormDialog):
    """C3: the change goes through a link sent to the new address."""

    def __init__(self, parent, settings):
        super().__init__(parent, "Change your e-mail", "Connect sends a link to the new address. Your e-mail changes "
                                                       "when you open that link.", "Send link", "Mail")
        self.settings = settings
        self.add("email", "E-mail you use now", line("E-mail you use now", settings.email))
        self.add("password", "Password", line("Password", password=True))
        self.add("new_email", "New e-mail", line("New e-mail"))
        self.finish_body()

    def send(self):
        self.busy(True)
        self.sent(self.settings.change_email(self.text("email"), self.text("password"), self.text("new_email"),
                                             self.answered))

    def answered(self, error, words):
        if error is not None:
            self.failed(error)
            return
        self.busy(False)
        self.fields["password"][0].clear()
        self.said(words)
        self.confirm_button.setText("Done")
        self.confirm_words = "Done"
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.accept)


def seen_text(pc):
    if pc.this_pc or pc.online:
        return "Online now"
    if not pc.last_seen:
        return "Not online yet"
    from ..device_protocol import ProtocolError, timestamp
    from .state import ago
    try:
        when = ago(timestamp(pc.last_seen))
        return f"Last online {when[:1].lower() + when[1:] if when[:2] != 'PC' else when}"
    except (ProtocolError, TypeError, ValueError):   # an odd time from the site: no time rather than an error
        return "Offline"


class PCsDialog(Dialog):
    """C4: each PC with its name, This PC, when it was last online and its Connect version; Remove on the others."""

    def __init__(self, parent, settings):
        super().__init__(parent, "PCs on this account", "", confirm="Done", cancel=None, header_icon="Pcs")
        self.settings = settings
        self.list = QFrame()
        self.list.setObjectName("plain")
        self.rows = QVBoxLayout(self.list)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.body.addWidget(self.list)
        self.used = label("", "small", wrap=True)
        self.body.addWidget(self.used)
        self.error = error_label()
        self.body.addWidget(self.error)
        self.removes = {}
        self.fill()

    def fill(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.removes = {}
        for pc in self.settings.pcs or ():
            name = pc.name + ("  ·  This PC" if pc.this_pc else "")
            detail = f"{seen_text(pc)} · Connect {pc.version}" if pc.version else seen_text(pc)
            row = SettingRow(name, detail)
            row.setAccessibleName(f"{pc.name}{', this PC' if pc.this_pc else ''}. {detail}")
            if not pc.this_pc:
                remove = button("Remove", lambda _=False, item=pc: self.ask_remove(item))
                remove.setAccessibleName(f"Remove {pc.name}")
                row.add(remove)
                self.removes[pc.device_id] = remove
            self.rows.addWidget(row)
        self.used.setText(self.settings.used_line())

    def ask_remove(self, pc):
        title, words, warning, action = self.settings.remove_question(pc)
        ask = Dialog(self, title, words, confirm=action, cancel="Keep it", destructive=True, header_icon="Pcs")
        if warning:
            box = QFrame()
            box.setObjectName("warningBox")
            row = QHBoxLayout(box)
            row.setContentsMargins(14, 12, 14, 12)
            mark = QLabel()
            mark.setPixmap(icon_pixmap("Alert", ERROR_COLOR, 15))
            row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(label(warning, "small", wrap=True), 1)
            box.setStyleSheet("QFrame#warningBox { border: 1px solid rgba(229, 32, 46, 0.45); border-radius: 10px; "
                              "background: rgba(229, 32, 46, 0.07); }")
            ask.body.addWidget(box)
        ask.accepted.connect(lambda: self.settings.remove_pc(pc, self.removed))
        self.asking = ask
        ask.open()

    def removed(self, error):
        show_error(self.error, error)
        self.fill()


class SignOutDialog(Dialog):
    """C6: the four cases, and C5's "Couldn't sign this PC out" (SV-AUTH-051)."""

    def __init__(self, parent, settings, go_to_world):
        self.settings = settings
        self.go_to_world = go_to_world
        case, world = settings.sign_out_case()
        self.case = case
        if case == RUNNING:
            error = settings.running_error()
            row = error_registry.entry(error.code)
            super().__init__(parent, row.title.rstrip("."), keep_code(f"{row.body} ({error.code})"),
                             confirm=error.action, header_icon="Worlds")
            self.world = world
        elif case == MOVING:
            title, words, action = SIGN_OUT_WORDS[MOVING]
            super().__init__(parent, title, words, confirm=action, header_icon="Save")
        else:
            title, words, action = SIGN_OUT_WORDS[case]
            super().__init__(parent, title, words, confirm=action, header_icon="SignOut")
        self.error = error_label()
        self.body.addWidget(self.error)
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.main)
        self.unreachable = False

    def main(self):
        if self.case in (RUNNING, MOVING):
            self.accept()
            self.go_to_world()
            return
        if self.unreachable:
            self.settings.sign_out_here()
            self.accept()
            return
        self.confirm_button.setEnabled(False)
        if not self.settings.sign_out(self.answered):
            # Refused without an answer: a world started or a save copy began since the dialog opened (or a
            # sign-out is already on its way). Say why instead of leaving a dead button.
            self.confirm_button.setEnabled(True)
            case, _world = self.settings.sign_out_case()
            show_error(self.error, self.settings.running_error() if case in (RUNNING, MOVING) else None)
            if case not in (RUNNING, MOVING):
                self.error.setText(NOT_SENT)
                self.error.show()

    def answered(self, error):
        if not shiboken6.isValid(self):
            return
        self.confirm_button.setEnabled(True)
        if error is None:
            self.accept()
            return
        if error.code == "SV-AUTH-051":
            self.unreachable = True
            self.heading.setText("Couldn’t sign this PC out")
            self.detail.setText(keep_code(error.line()))
            self.detail.show()
            self.confirm_button.setText(error.action)
            show_error(self.error, None)
            self.fit()
            return
        show_error(self.error, error)


class AccountRows:
    """The rows of the Account and PCs group (main-7)."""

    def __init__(self, ctx, settings):
        self.ctx, self.settings = ctx, settings
        window = lambda: ctx.window   # noqa: E731
        self.window = window
        self.name = SettingRow("Display name", "", button("Change…", self.change_name))
        self.username = SettingRow("Username", "")
        self.copy = self.username.add(button("Copy", self.copy_username))
        self.change_username = self.username.add(button("Change…", self.open_username))
        self.change_username.setAccessibleName("Change username")
        self.copy.setAccessibleName("Copy username")
        self.email = SettingRow("E-mail", "Connect asks for your password first",
                                button("Change…", self.change_email))
        self.password = SettingRow("Password", "Connect asks for your current password first",
                                   button("Change…", self.change_password))
        self.pcs = SettingRow("PCs on this account", "", button("Manage", self.manage_pcs))
        self.sign_out = SettingRow("Sign out", "Signs this PC out. Your worlds and saves stay where they are.",
                                   button("Sign out", self.ask_sign_out))
        delete = button("Delete account…", lambda: ctx.open_web(ACCOUNT_PATH), "quiet-danger")
        self.delete = SettingRow("Delete account", "Deletes your Sharever account for good. Opens sharever.app.",
                                 delete)
        for row, words in ((self.name, "Change display name"), (self.email, "Change e-mail"),
                           (self.password, "Change password"), (self.pcs, "Manage PCs on this account"),
                           (self.sign_out, "Sign out of Sharever on this PC"), (self.delete, "Delete account")):
            control = row.controls.itemAt(row.controls.count() - 1).widget()
            control.setAccessibleName(words)
        self.rows = [self.name, self.username, self.email, self.password, self.pcs, self.sign_out, self.delete]
        for row, glyph in zip(self.rows, ("User", "Friends", "Mail", "Lock", "Pcs", "SignOut", "Alert")):
            row.lead(glyph, "error" if row is self.delete else "accentHighlight")
        self.dialog = None
        previous = settings.on_change
        settings.on_change = lambda: (previous(), self.refresh())
        self.refresh()

    def refresh(self):
        settings = self.settings
        name, handle = settings.display_name(), settings.handle()
        self.name.set_detail(f"{name} · What your friends see" if name else "What your friends see")
        self.username.set_detail(f"{handle} · Friends can find you by this name" if handle
                                 else "Friends can find you by this name")
        self.copy.setEnabled(bool(handle))
        self.pcs.set_detail(settings.pcs_line() if settings.pcs is not None else
                            keep_code(settings.pcs_error.line()) if settings.pcs_error else "Your PCs and their status")

    def _open(self, dialog):
        self.dialog = dialog
        dialog.finished.connect(lambda *_: setattr(self, "dialog", None))
        dialog.open()
        return dialog

    def change_name(self):
        return self._open(NameDialog(self.window(), self.settings))

    def open_username(self):
        return self._open(UsernameDialog(self.window(), self.settings))

    def copy_username(self):
        QGuiApplication.clipboard().setText(self.settings.handle())
        self.ctx.toast("Username copied", tone="success")

    def change_email(self):
        return self._open(EmailDialog(self.window(), self.settings))

    def change_password(self):
        return self._open(PasswordDialog(self.window(), self.settings))

    def manage_pcs(self):
        self.settings.load()
        return self._open(PCsDialog(self.window(), self.settings))

    def ask_sign_out(self):
        return self._open(SignOutDialog(self.window(), self.settings, self.go_to_world))

    def go_to_world(self):
        from .common import HOSTING
        self.ctx.open_view(HOSTING)


def new_pc_toast(ctx, words, pc, review):
    """C7: on this PC, when another one joined the account. The words are the plan's: "A new PC was added to
    your account: <name>. Not you? Remove it." """
    ctx.toast(words, "", "info", [("Review PCs", review), ("Yes, that’s my PC", lambda: None)])
