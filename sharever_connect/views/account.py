"""Settings > Account and PCs: the rows (name, backup, PCs, sign out, delete) and the dialogs they open. What the rows
do lives in account_settings.AccountSettings; this file only draws it. Every dialog opens without blocking (``open``),
so the app keeps running behind it; Enter is the main button, Esc closes."""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .. import error_registry
from ..account_service import CHANGE, DELETE
from ..account_settings import LAST, MOVING, RUNNING, SIGN_OUT_WORDS, UNKNOWN
from ..components import Dialog, SettingRow, button, icon_pixmap, label
from .signin import NameField, keep_code
from ..layouts import widget_at
from ..signin_flow import CODE_DIGITS, tidy_name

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


def line(name, hint=""):
    widget = QLineEdit()
    widget.setAccessibleName(name)
    widget.setPlaceholderText(hint)
    widget.setMinimumHeight(40)
    return widget


def code_line(name):
    """The code from an e-mail."""
    widget = line(name, f"{CODE_DIGITS} digits")
    widget.setMaxLength(CODE_DIGITS + 4)   # "1234 5678" pasted from the e-mail fits; only its digits are sent
    return widget


def digits(words):
    return "".join(ch for ch in words if ch.isdigit())


def name_line(text=""):
    widget = NameField(on_page=False)
    widget.setPlaceholderText("")
    widget.setText(text)
    widget.setMinimumHeight(40)
    return widget


class FormDialog(Dialog):
    """A dialog with fields: the main button sends once (it waits while sending), an error lands under its field
    and puts the focus there, success closes the dialog (or shows its words)."""

    def __init__(self, parent, title, detail, confirm, icon_name, why=""):
        super().__init__(parent, title, detail, confirm=confirm, header_icon=icon_name, why=why)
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
        target = self.fields.get(error.field)
        if target is not None and not target[1].isHidden():
            widget, box = target
            show_error(box.error, error)
            box.helper.hide()   # the error says it; the helper doesn't repeat it
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
            widget.selectAll()
        else:
            show_error(self.note, error)

    def show_fields(self, *keys):
        """Only these fields: a dialog with steps asks one thing at a time."""
        for key, (widget, box) in self.fields.items():
            box.setVisible(key in keys)
        if keys:
            self.fields[keys[0]][0].setFocus(Qt.FocusReason.OtherFocusReason)

    def step(self, confirm, *keys, detail=None):
        """The next step: its button, its fields and its line."""
        self.busy(False)
        self.confirm_button.setText(confirm)
        show_error(self.note, None)
        self.show_fields(*keys)
        if detail is not None:
            self.detail.setText(detail)
            self.detail.setVisible(bool(detail))
        self.fit()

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


class NameDialog(FormDialog):
    def __init__(self, parent, settings):
        super().__init__(parent, "Change your name", "", "Save", "User")
        self.settings = settings
        self.add("name", "Name", name_line(tidy_name(settings.display_name())))
        self.finish_body()

    def send(self):
        self.busy(True)
        self.sent(self.settings.save_name(self.text("name"), self.answered))

    def answered(self, error):
        if error is None:
            self.accept()
        else:
            self.failed(error)


class BackupDialog(FormDialog):
    """The backup e-mail: the address, then the code sent to it. An address that is there already says yes first, with
    a code of its own, so nobody at an open PC can quietly take the account over."""

    def __init__(self, parent, settings, saved=lambda: None):
        self.changing = (settings.backup or {}).get("kind") == "email"
        hint = (settings.backup or {}).get("hint") or "your e-mail"
        super().__init__(parent, "Change your backup e-mail" if self.changing else "Add a backup e-mail",
                         f"First, a code goes to {hint}." if self.changing else "", "Send code", "Mail",
                         why="" if self.changing else
                         "It opens your account if this PC is lost. Used for nothing else.")
        self.settings, self.saved = settings, saved
        self.add("old", f"Code sent to {hint}", code_line("Code sent to the e-mail you have now"))
        self.add("email", "New e-mail" if self.changing else "E-mail", line("E-mail", "you@example.com"))
        self.add("code", "Code", code_line("Code"))
        self.finish_body()
        self.at = "ask" if self.changing else "email"
        self.show_fields(*(() if self.changing else ("email",)))

    def send(self):
        self.busy(True)
        if self.at == "ask":
            went = self.settings.send_code(CHANGE, self.answered)
        elif self.at == "email":
            went = self.settings.backup_start(self.text("email"), digits(self.text("old")) or None, self.answered)
        else:
            went = self.settings.backup_confirm(digits(self.text("code")), self.answered)
        self.sent(went)

    def answered(self, error):
        if not shiboken6.isValid(self):
            return
        if error is not None:
            self.failed(error)
            if self.at == "email" and error.field == "code" and self.changing:   # the old address's code
                box = self.fields["old"]
                show_error(self.note, None)
                show_error(box[1].error, error)
                box[0].setFocus(Qt.FocusReason.OtherFocusReason)
            return
        if self.at == "ask":
            self.at = "email"
            self.step("Send code", "old", "email", detail="")
        elif self.at == "email":
            self.at = "code"
            self.step("Save", "code", detail=f"Type the code sent to {self.text('email').strip()}.")
        else:
            self.accept()
            self.saved()


class AddPcDialog(FormDialog):
    """Let another PC in: the code it shows, then its name and a plain yes. The code opens the whole account, so the
    second step says so."""

    def __init__(self, parent, settings, added=lambda name: None):
        super().__init__(parent, "Add a PC", "On the other PC: Already have an account? › Use your other PC.",
                         "Continue", "Pcs")
        self.settings, self.added, self.name = settings, added, ""
        code = line("The code on the other PC", "K7QM-3XWP")
        code.textEdited.connect(lambda words: self.upper(code, words))
        self.add("code", "The code it shows", code)
        self.finish_body()

    @staticmethod
    def upper(widget, words):
        if words != words.upper():
            at = widget.cursorPosition()
            widget.setText(words.upper())
            widget.setCursorPosition(at)

    def send(self):
        self.busy(True)
        if self.name:
            self.sent(self.settings.add_pc(self.text("code"), self.approved))
        else:
            self.sent(self.settings.find_pc(self.text("code"), self.found))

    def found(self, name, error):
        if not shiboken6.isValid(self):
            return
        if error is not None:
            self.failed(error)
            return
        self.name = name
        self.heading.setText(f"Add {name}?")
        self.step("Add this PC", detail="It gets your whole account. Only add a PC that is yours and shows this "
                                        "code. Nobody from Sharever ever asks for it.")

    def approved(self, error):
        if not shiboken6.isValid(self):
            return
        if error is None:
            self.accept()
            self.added(self.name)
            return
        self.name = ""   # the code ran out meanwhile: from the start, with the error under it
        self.heading.setText("Add a PC")
        self.step("Continue", "code", detail="On the other PC: Already have an account? › Use your other PC.")
        self.failed(error)


class DeleteDialog(FormDialog):
    """The account's end: its name typed out, and a code from its e-mail when it has one."""

    def __init__(self, parent, settings):
        name = settings.handle()
        super().__init__(parent, "Delete your account?", "Your worlds, crews and friends on Sharever go for good. "
                                                         "Saves on your PCs stay.", "Delete account", "Alert")
        self.settings = settings
        self.coded = not settings.needs_code()
        self.add("name", f"Type {name} to delete it", name_line())
        self.add("code", "Code from your e-mail", code_line("Code from your e-mail"))
        self.finish_body()
        self.confirm_button.setProperty("kind", "danger")
        self.confirm_button.setText("Delete account" if self.coded else "Send code")
        self.show_fields("name")

    def send(self):
        if tidy_name(self.text("name")).lower() != self.settings.handle():
            self.settings.delete_account(self.text("name"), None, self.failed)   # says what is wrong, sends nothing
            return
        self.busy(True)
        if not self.coded:
            self.sent(self.settings.send_code(DELETE, self.code_sent))
        else:
            self.sent(self.settings.delete_account(self.text("name"), digits(self.text("code")), self.answered))

    def code_sent(self, error):
        if not shiboken6.isValid(self):
            return
        if error is not None:
            self.failed(error)
            return
        self.coded = True
        self.step("Delete account", "code", detail="Type the code from your e-mail. This can’t be undone.")

    def answered(self, error):
        if not shiboken6.isValid(self):
            return
        if error is not None:
            self.failed(error)
        else:
            self.accept()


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
        self.add_button = button("Add a PC", self.add_pc)
        self.add_button.setVisible(settings.names is not False)
        self.body.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.used = label("", "small", wrap=True)
        self.body.addWidget(self.used)
        self.error = error_label()
        self.body.addWidget(self.error)
        self.removes = {}
        self.fill()

    def add_pc(self):
        self.asking = AddPcDialog(self, self.settings, self.added)
        self.asking.open()
        return self.asking

    def added(self, name):
        self.used.setText(f"{name} is in. It shows here in a moment.")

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
    """C6: the cases, and C5's "Couldn't sign this PC out" (SV-AUTH-051)."""

    def __init__(self, parent, settings, go_to_world, add_backup=None):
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
            super().__init__(parent, title, words, confirm=action, header_icon="SignOut", destructive=case in (LAST, UNKNOWN))
        if case == LAST and add_backup is not None:   # the way out that loses nothing
            self.keep = button("Add a backup e-mail", lambda: (self.reject(), add_backup()), "primary")
            self.body.addWidget(self.keep, 0, Qt.AlignmentFlag.AlignLeft)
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
    """The rows of the Account and PCs group."""

    def __init__(self, ctx, settings):
        self.ctx, self.settings = ctx, settings
        self.window = lambda: ctx.window
        self.name = SettingRow("Name", "", button("Change…", self.change_name))
        self.backup_button = button("Add…", self.change_backup)
        self.backup = SettingRow("Backup e-mail", "", self.backup_button)
        self.pcs = SettingRow("PCs", "", button("Manage", self.manage_pcs))
        self.sign_out = SettingRow("Sign out", "", button("Sign out", self.ask_sign_out))
        self.delete = SettingRow("Delete account", "", button("Delete…", self.ask_delete, "quiet-danger"))
        for row, words in ((self.name, "Change your name"), (self.backup, "Backup e-mail"),
                           (self.pcs, "Manage PCs on this account"), (self.sign_out, "Sign out on this PC"),
                           (self.delete, "Delete account")):
            widget_at(row.controls, row.controls.count() - 1).setAccessibleName(words)
        self.rows = [self.name, self.backup, self.pcs, self.sign_out, self.delete]
        for row, glyph in zip(self.rows, ("User", "Mail", "Pcs", "SignOut", "Alert")):
            row.lead(glyph, "error" if row is self.delete else "accentHighlight")
        self.dialog = None
        previous = settings.on_change
        settings.on_change = lambda: (previous(), self.refresh())
        settings.offer_backup = self.offer_backup
        self.refresh()

    def refresh(self):
        settings = self.settings
        name, handle = settings.display_name(), settings.handle()
        self.name.set_detail(name if name.lower() == handle or not handle else f"{name} · Friends type {handle}")
        backup = settings.backup or {}
        kind, hint = backup.get("kind"), backup.get("hint") or ""
        self.backup.set_detail("None. Lose this PC and the account is gone." if settings.only_key() else
                               "None. Your other PC can let you back in." if kind == "none" else
                               f"Google · {hint}" if kind == "google" else hint)
        self.backup_button.setText("Change…" if kind == "email" else "Add…")
        self.backup_button.setVisible(kind in ("none", "email"))
        self.backup.setVisible(settings.names is not False)
        self.pcs.set_detail(settings.pcs_line() if settings.pcs is not None else
                            keep_code(settings.pcs_error.line()) if settings.pcs_error else "")

    def _open(self, dialog):
        self.dialog = dialog
        dialog.finished.connect(lambda *_: setattr(self, "dialog", None))
        dialog.open()
        return dialog

    def offer_backup(self):
        """Once, when there is a world to lose: a notice the bell keeps. Settings has the row for later."""
        ui = getattr(self.ctx.window, "ui", None)
        notifier = getattr(self.ctx, "notifier", None)
        if ui is None or notifier is None or ui.backup_offered:
            return
        ui.set(backup_offered=True)
        from .common import SETTINGS
        from .notify import Note
        notifier.emit(Note("backup", "Add a backup e-mail?", "Only this PC opens your account. Lose it, and your "
                                                             "worlds on Sharever are gone.",
                           "info", "Add e-mail", self.change_backup, SETTINGS, feedback=True, lifetime=20_000))

    def change_name(self):
        return self._open(NameDialog(self.window(), self.settings))

    def change_backup(self):
        return self._open(BackupDialog(self.window(), self.settings,
                                       lambda: self.ctx.toast("Backup e-mail saved", tone="success")))

    def manage_pcs(self):
        self.settings.load()
        return self._open(PCsDialog(self.window(), self.settings))

    def ask_sign_out(self):
        return self._open(SignOutDialog(self.window(), self.settings, self.go_to_world, self.change_backup))

    def ask_delete(self):
        if self.settings.names is False:   # not in the app yet: the account's page on sharever.app
            return self.settings.delete_on_site()
        return self._open(DeleteDialog(self.window(), self.settings))

    def go_to_world(self):
        from .common import HOSTING
        self.ctx.open_view(HOSTING)


def new_pc_toast(ctx, words, pc, review):
    """C7: on this PC, when another one joined the account. The words are the plan's: "A new PC was added to
    your account: <name>. Not you? Remove it." """
    ctx.toast(words, "", "info", [("Review PCs", review), ("Yes, that’s my PC", lambda: None)])
